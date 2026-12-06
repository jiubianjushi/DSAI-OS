#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 交易编排器（跨模块整合层）

交易期各子模块（lease / anonymize / pricing / compliance / market / federated）
各自解决单一职责，但「一次完整交易」需要它们串成端到端闭环。``TradeBroker``
就是这个编排层，长在**卖方本地主权内核**内，负责把：

    合规审查 → 挂牌准备 → 市场撮合 → 清算 → 交付（凭证/副本）

串起来，堵上单模块各自为战时留下的数据流断裂：

    - lease 交易：清算前真正**签发授权凭证**（把对价写入签名 cav），
      清算时回填凭证 ID——「清算」与「授权交付」闭环。
    - copy 交易：挂牌时**生成脱敏副本 + 可逆性证明**，成交时交付该副本——
      「挂牌证明」与「实际交付物」是同一份，而非空口自报。
    - 联邦学习（联合建模）：校验参与方持有效 lease 且用途限定 modeling/training，
      把隐私计算与授权凭证整合（数据使用权交易）。

核心不变式不变：明文永不离开主权内核；市场平台（零知识托管）只见 ref+元数据
+证明摘要；凭证交付/副本交付都在本地执行。
"""

from typing import Any, Dict, List, Optional, Tuple

from dsai.trading.constants import TRADE_LEASE, TRADE_COPY, CURRENCY
from dsai.trading.lease import LeaseManager, PURPOSES, lease_purpose
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer
from dsai.trading.market import Listing, MarketPlatform, Match, Trade


class TradeBroker:
    """卖方本地交易编排器：串起合规审查 → 挂牌 → 清算 → 交付的闭环。

    Args:
        vault: 数据保险箱（提供 get / get_meta，读取原文与元数据）。
        identity: 卖方身份（SovereignIdentity，须已解锁，提供 .did 与 .sign）。
        anonymizer: 脱敏器（可选，默认新建）。
        lease_manager: 授权凭证管理器（可选，默认以 identity 新建）。
        compliance: 合规审查器（可选，默认以 vault 新建）。
        pricing: 定价辅助（可选，默认以 vault 新建）。
    """

    def __init__(self, vault, identity, *,
                 anonymizer: Optional[Anonymizer] = None,
                 lease_manager: Optional[LeaseManager] = None,
                 compliance: Optional[ComplianceReviewer] = None,
                 pricing: Optional[PricingAssistant] = None):
        self.vault = vault
        self.identity = identity
        self._anonymizer = anonymizer or Anonymizer()
        self._lease = lease_manager or LeaseManager(identity)
        self._compliance = compliance or ComplianceReviewer(vault)
        self._pricing = pricing or PricingAssistant(vault)
        # ref -> 已准备的脱敏副本（copy 交易的成交交付物缓存）
        self._prepared: Dict[str, SanitizedCopy] = {}

    @property
    def lease_manager(self) -> LeaseManager:
        """公开访问授权凭证管理器（编排器暴露的依赖组件，供签发/校验复用）。"""
        return self._lease

    # ------------------------------------------------------------------
    # 1. 挂牌前准备：合规审查 + 交付物准备
    # ------------------------------------------------------------------
    def prepare_listing(self, ref: str, trade_type: str, *,
                        suggested_price: Optional[int] = None,
                        purpose: Optional[str] = None,
                        description: str = "",
                        ttl_hours: Optional[int] = None,
                        limit: Optional[int] = None) -> Dict[str, Any]:
        """挂牌前准备：合规审查 → 生成交付物 → 构造 Listing。

        不合规则 ``passed=False``（不产出 Listing）；合规则返回可挂牌的
        Listing，且 copy 交易已生成脱敏副本（缓存待成交交付）。

        Returns:
            ``{passed, review, listing, copy, suggested_price}``。
        """
        meta = self.vault.get_meta(ref)
        if meta is None:
            review = {"passed": False, "blocks": [f"数据不存在: {ref}"],
                      "warnings": [], "findings": []}
            return {"passed": False, "review": review, "listing": None,
                    "copy": None, "suggested_price": suggested_price}

        # copy 交易：生成脱敏副本 + 可逆性证明（挂牌证明与交付物同一份）
        copy: Optional[SanitizedCopy] = None
        proof: Optional[Dict[str, Any]] = None
        anonymized = False
        if trade_type == TRADE_COPY:
            raw = self.vault.get(ref) or b""
            try:
                text = raw.decode("utf-8")
            except (UnicodeDecodeError, AttributeError):
                text = ""
            copy = self._anonymizer.sanitize_text(text, source_ref=ref)
            proof = copy.proof
            anonymized = True

        review = self._compliance.review(
            ref, trade_type, purpose=purpose,
            anonymized=anonymized, proof=proof,
        )
        if not review["passed"]:
            return {"passed": False, "review": review, "listing": None,
                    "copy": copy, "suggested_price": suggested_price}

        # 建议价：AI 辅助（用户可覆盖拍板）
        if suggested_price is None:
            factors = self._pricing.assess_value(meta)
            suggested_price = self._pricing.suggest_price(factors)["suggested"]

        listing = Listing(
            seller_did=self.identity.did,
            data_ref=ref,
            schema=meta.get("schema", ""),
            classification=meta.get("classification", "personal"),
            tags=meta.get("tags") or [],
            size=meta.get("size", 0),
            suggested_price=suggested_price,
            trade_type=trade_type,
            purpose=purpose,
            proof_summary=copy.proof if copy is not None else None,
            description=description,
        )

        if copy is not None:
            self._prepared[ref] = copy

        return {"passed": True, "review": review, "listing": listing,
                "copy": copy, "suggested_price": suggested_price}

    # ------------------------------------------------------------------
    # 2. lease 成交交付：签发凭证 → 清算（闭环）
    # ------------------------------------------------------------------
    def settle_lease(self, platform: MarketPlatform, match: Match, *,
                     ttl_hours: Optional[int] = None,
                     limit: Optional[int] = None) -> Tuple[Any, Trade]:
        """lease 成交：真正签发授权凭证（对价写入签名 cav），再清算回填凭证 ID。

        Returns:
            ``(credential, trade)``——凭证为 Capability，trade 为成交审计。
        """
        if match.trade_type != TRADE_LEASE:
            raise ValueError("settle_lease 仅用于 lease 交易")
        if not match.purpose:
            raise ValueError("lease 交易缺少用途限定，无法签发凭证")

        cred = self._lease.issue(
            match.buyer_did, match.data_ref,
            purpose=match.purpose,
            ttl_hours=ttl_hours, limit=limit,
            consideration={"amount": match.price, "currency": CURRENCY},
        )
        trade = platform.clear(match, credential_id=cred.id())
        return cred, trade

    # ------------------------------------------------------------------
    # 3. copy 成交交付：交付脱敏副本 → 清算（闭环）
    # ------------------------------------------------------------------
    def settle_copy(self, platform: MarketPlatform, match: Match) -> Tuple[SanitizedCopy, Trade]:
        """copy 成交：交付已准备的脱敏副本（与挂牌证明同一份）→ 清算。

        Returns:
            ``(copy, trade)``——copy 为 SanitizedCopy，trade 为成交审计。
        """
        if match.trade_type != TRADE_COPY:
            raise ValueError("settle_copy 仅用于 copy 交易")
        copy = self._prepared.get(match.data_ref)
        if copy is None:
            raise ValueError("无已准备的脱敏副本，请先 prepare_listing")
        if copy.source_ref != match.data_ref:
            raise ValueError("脱敏副本 source_ref 与成交数据 ref 不一致")
        trade = platform.clear(match)
        return copy, trade

    # ------------------------------------------------------------------
    # 4. 联邦学习（联合建模）：lease 用途校验
    # ------------------------------------------------------------------
    def authorize_federation(self, cred,
                             allowed: Tuple[str, ...] = ("modeling", "training")
                             ) -> Dict[str, Any]:
        """校验参与联合建模须持有效 lease，且用途限定 modeling/training。

        把隐私计算（federated）与授权凭证（lease）整合：联邦学习是「数据使用权
        交易」场景，参与方须先取得受限用途的授权，而非无凭据地读取数据。

        Returns:
            ``{authorized, purpose, reason}``。
        """
        purpose = lease_purpose(cred)
        if purpose not in allowed:
            return {
                "authorized": False, "purpose": purpose,
                "reason": f"联合建模须持 {'/'.join(allowed)} 用途 lease，当前 {purpose!r}",
            }
        if not self._lease.verify(cred):
            return {
                "authorized": False, "purpose": purpose,
                "reason": "lease 凭证无效（验签/撤销/过期/次数用尽）",
            }
        return {"authorized": True, "purpose": purpose, "reason": ""}
