#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 交易编排器（跨模块整合层）

交易期各子模块（disclosure / compliance / market / lease / pricing）各自解决
单一职责，但「一次完整授权」需要它们串成闭环。``TradeBroker`` 就是这个编排层，
长在**授权方本地主权内核**内，负责把：

    可交易性预检（M2 分类派生）→ 合规审查 → 挂牌 Offer → 条件匹配 →
    选定 → 成交前复审 → 签发带 view 的 Grant → 成交记录 GrantRecord

串起来，堵上单模块各自为战时留下的数据流断裂：

    - 授权（lease，唯一交易类型）：挂牌前预检与审查；成交时**再审查一次**
      （F11 两次审查，不可跳过），签发凭证（条款 / 用途 / 披露规格写入
      签名 cav），再记录成交并回填凭证 ID。
    - 分类由 vault 元数据派生（M2）：调用方申报值只作比对，不一致即拒。
    - 副本交易（copy）**不提供**：个人数据不可交易。
    - 联邦学习（联合建模）：校验参与方持有效授权且用途限定 modeling/training，
      被拒时写 ``refused`` 回执。

核心不变式不变：明文永不离开主权内核；市场只见 ref + 元数据 + 凭证；
授权交付的是按规格生成的视图/结果，不是条目字节。
"""

from typing import Any, Dict, Optional, Tuple

from dsai.trading.constants import TRADE_LEASE
from dsai.trading.disclosure import view_digest
from dsai.trading.lease import (LeaseManager, lease_purpose,
                                necessity_digest, validate_channel,
                                validate_terms)
from dsai.trading.compliance import ComplianceReviewer
from dsai.trading.market import Listing, MarketPlatform, Match
from dsai.trading.audit import AUDIT_LEASE, record_event


class TradeBroker:
    """授权方本地交易编排器：预检 → 审查 → 挂牌 → 匹配 → 签发凭证 → 成交记录。

    Args:
        vault: 数据保险箱（提供 get_meta 等，读取元数据）。
        identity: 授权方身份（SovereignIdentity，须已解锁，提供 .did 与 .sign）。
        lease_manager: 授权凭证管理器（可选，默认以 identity 新建）。
        compliance: 合规审查器（可选，默认以 vault 新建）。
    """

    def __init__(self, vault, identity, *,
                 lease_manager: Optional[LeaseManager] = None,
                 compliance: Optional[ComplianceReviewer] = None):
        self.vault = vault
        self.identity = identity
        self._lease = lease_manager or LeaseManager(identity)
        self._compliance = compliance or ComplianceReviewer(vault)

    @property
    def lease_manager(self) -> LeaseManager:
        """公开访问授权凭证管理器（编排器暴露的依赖组件，供签发/校验复用）。"""
        return self._lease

    # ------------------------------------------------------------------
    # 1. 挂牌前准备：可交易性预检 → 合规审查 → 构造 Offer（无价格）
    # ------------------------------------------------------------------
    def prepare_listing(self, ref: str, trade_type: str, *,
                        purpose: Optional[str] = None,
                        ttl_hours: Optional[int] = None,
                        limit: Optional[int] = None,
                        terms: Optional[Dict[str, Any]] = None,
                        description: str = "",
                        claimed_classification: Optional[str] = None,
                        disclosure: Optional[Dict[str, Any]] = None,
                        constraints: Optional[Dict[str, Any]] = None,
                        view_spec: Optional[Dict[str, Any]] = None,
                        domain: str = "") -> Dict[str, Any]:
        """挂牌前准备：预检（F06）→ 合规审查 → 构造挂牌。

        不合规或不可交易则 ``passed=False``（不产出挂牌）；合规则返回可挂牌的
        Listing。``classification`` 取 vault 派生值（M2），``claimed_classification``
        只作比对（不一致即拒）。``ttl_hours`` / ``limit`` 参与合规审查，同时
        作为 Offer 的约束上限写入 ``constraints``。

        Returns:
            ``{passed, review, preflight, listing}``。
        """
        preflight = self._compliance.preflight(
            ref, claimed_classification=claimed_classification)
        meta = self.vault.get_meta(ref)
        if meta is None or not preflight["tradable"]:
            review = self._compliance.review(
                ref, trade_type, purpose=purpose,
                ttl_hours=ttl_hours, limit=limit,
                view_spec=view_spec,
                claimed_classification=claimed_classification,
            )
            return {"passed": False, "review": review,
                    "preflight": preflight, "listing": None}

        review = self._compliance.review(
            ref, trade_type, purpose=purpose,
            ttl_hours=ttl_hours, limit=limit,
            view_spec=view_spec,
            claimed_classification=claimed_classification,
        )
        if not review["passed"]:
            return {"passed": False, "review": review,
                    "preflight": preflight, "listing": None}

        listing_terms = validate_terms(terms or {"basis": "none"})
        classification = preflight["classification"]

        con = dict(constraints or {})
        con.setdefault("purposes", [purpose] if purpose else [])
        con.setdefault("max_ttl_hours", ttl_hours)
        con.setdefault("max_uses", limit)
        con.setdefault("audiences", [])
        basis = listing_terms.get("basis", "none")
        con.setdefault("attribution_required", basis == "attribution")
        con.setdefault("reciprocal_required", basis == "reciprocal")

        listing = Listing(
            seller_did=self.identity.did,
            data_ref=ref,
            schema=meta.get("schema", ""),
            classification=classification,
            tags=meta.get("tags") or [],
            size=meta.get("size", 0),
            trade_type=trade_type,
            purpose=purpose,
            terms=listing_terms,
            description=description,
            disclosure=dict(disclosure or {}),
            constraints=con,
            domain=domain,
        )
        # 补齐披露/约束默认值（与 MarketPlatform.list 同一口径），
        # 让单独使用 prepare_listing 的调用方也拿到完整 Offer。
        MarketPlatform._normalize_offer(listing)
        return {"passed": True, "review": review,
                "preflight": preflight, "listing": listing}

    # ------------------------------------------------------------------
    # 2. 授权成交：二次审查 → 签发凭证 → 记录成交（闭环）
    # ------------------------------------------------------------------
    def precheck_settlement(self, platform: MarketPlatform, match: Match, *,
                            ttl_hours: Optional[int] = None,
                            limit: Optional[int] = None,
                            view_spec: Optional[Dict[str, Any]] = None,
                            available_rows: Optional[int] = None
                            ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """成交前复审（F11，不可跳过）：返回 ``(review, effective_view)``。

        若未显式给出 ``view_spec``，取需求登记的 ``wanted_view``。单独暴露是
        为了让调用方在把状态推进到 ``matched`` 之前先拿到复审结论（失败就不
        动状态机）。
        """
        effective_view = view_spec
        if effective_view is None:
            order = platform.get_order(match.order_id)
            if order is not None:
                effective_view = order.wanted_view
        review = self._compliance.review(
            match.data_ref, TRADE_LEASE, purpose=match.purpose,
            ttl_hours=ttl_hours, limit=limit,
            view_spec=effective_view, available_rows=available_rows,
        )
        return review, effective_view

    def settle_lease(self, platform: MarketPlatform, match: Match, *,
                     ttl_hours: Optional[int] = None,
                     limit: Optional[int] = None,
                     terms: Optional[Dict[str, Any]] = None,
                     view_spec: Optional[Dict[str, Any]] = None,
                     available_rows: Optional[int] = None,
                     channel: str = "online",
                     necessity: Optional[Dict[str, str]] = None,
                     pre_reviewed: bool = False
                     ) -> Tuple[Any, Any]:
        """授权成交：成交前复审（F11）→ 签发带 view 的 Grant → 记录成交。

        签发前做一次防御性复审：sensitive 的限次/限期/披露规格只能在签发这一刻
        最终确认，即便调用方绕过了 ``prepare_listing`` 也不能签发越限凭证。
        ``pre_reviewed=True`` 表示调用方已通过 ``precheck_settlement`` 复审
        （CLI 用它保证复审失败时不推进状态机），此时复用其判定不再重复审查。

        ``channel``：在线点对点（默认）或离线 bundle；``necessity`` 未给时取
        需求声明的必要性说明（摘要绑进 Grant 签名 cav）。

        Returns:
            ``(credential, deal)``——凭证为 Capability，deal 为成交记录。
        """
        if match.trade_type != TRADE_LEASE:
            raise ValueError("settle_lease 仅用于 lease 授权交易")
        if not match.purpose:
            raise ValueError("lease 交易缺少用途限定，无法签发凭证")
        channel = validate_channel(channel)
        if necessity is None:
            order = platform.get_order(match.order_id)
            if order is not None and order.necessity:
                necessity = order.necessity

        if pre_reviewed:
            effective_view = view_spec
            if effective_view is None:
                order = platform.get_order(match.order_id)
                if order is not None:
                    effective_view = order.wanted_view
        else:
            review, effective_view = self.precheck_settlement(
                platform, match, ttl_hours=ttl_hours, limit=limit,
                view_spec=view_spec, available_rows=available_rows)
            if not review["passed"]:
                raise ValueError(
                    "合规审查未通过，不能签发授权：" + "；".join(review["blocks"])
                )

        deal_terms = validate_terms(
            terms if terms is not None else (match.terms or {"basis": "none"})
        )
        cred = self._lease.issue(
            match.buyer_did, match.data_ref,
            purpose=match.purpose,
            ttl_hours=ttl_hours, limit=limit,
            terms=deal_terms,
            view_spec=effective_view,
            channel=channel,
            necessity=necessity,
        )
        deal = platform.grant_record(
            match, credential_id=cred.id(),
            view_digest_value=(view_digest(effective_view)
                               if effective_view is not None else None),
        )
        necd = necessity_digest(necessity) if necessity is not None else None
        record_event(self.vault, match.data_ref, AUDIT_LEASE, {
            "event": "settle",
            "credential_id": cred.id(),
            "deal_id": deal.deal_id,
            "offer_id": deal.listing_id,
            "demand_id": deal.order_id,
            "aud": match.buyer_did,
            "purpose": match.purpose,
            "terms_basis": (deal.terms or {}).get("basis"),
            "limit": limit,
            "ttl_hours": ttl_hours,
            "channel": channel,
            "necessity_digest": necd,
            "view_kind": (isinstance(effective_view, dict)
                          and effective_view.get("kind")) or None,
            "view_digest": (view_digest(effective_view)
                            if isinstance(effective_view, dict) else None),
        })
        return cred, deal

    # ------------------------------------------------------------------
    # 3. 联邦学习（联合建模）：授权用途校验
    # ------------------------------------------------------------------
    def authorize_federation(self, cred,
                             allowed: Tuple[str, ...] = ("modeling", "training")
                             ) -> Dict[str, Any]:
        """校验参与联合建模须持有效授权，且用途限定 modeling/training。

        把隐私计算（federated）与授权凭证（lease）整合：联邦学习是「授权使用」
        场景，参与方须先取得受限用途的授权。T6 起同一判定扩到跨设备握手
        （``federated.FederationService`` 在请求入口调用本方法）；任何失败都写
        ``refused`` 回执并随结果返回。

        Returns:
            ``{authorized, purpose, reason, receipt}``。
        """
        purpose = lease_purpose(cred)
        if purpose not in allowed:
            reason = f"联合建模须持 {'/'.join(allowed)} 用途授权，当前 {purpose!r}"
            receipt = self._lease.record_refusal(cred, reason=reason)
            return {"authorized": False, "purpose": purpose,
                    "reason": reason, "receipt": receipt}
        if not self._lease.verify(cred, record_refusal=False):
            reason = "授权凭证无效（验签/撤销/过期/次数用尽/缺少 compute 能力）"
            receipt = self._lease.record_refusal(cred, reason=reason)
            return {"authorized": False, "purpose": purpose,
                    "reason": reason, "receipt": receipt}
        return {"authorized": True, "purpose": purpose, "reason": "",
                "receipt": None}
