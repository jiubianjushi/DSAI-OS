#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 授权前合规审查

授权前对每笔交易做合规检查，**不合规被拦截**（默认拒绝，显式授权）。

拦截规则（对应 docs/trade-model.md §4.3 分类 × 用途矩阵）：
    - 明文交易 → 永不（明文不出主权内核）
    - 副本交易（copy）→ **一律拒绝**：个人数据不可交易，不设「脱敏后即可卖副本」
    - 使用权交易（lease，唯一可交易类型）：
        - 必须限定用途（analysis / modeling / training）
        - critical 级 → 不开放授权
        - sensitive 级 → 从严档，缺一条即拒：
            `limit ≤ 10`、`ttl ≤ 720h`、用途限 `analysis`
            （`modeling` 禁止；`training` 须逐次确认 → `limit` 必须为 1，
            每次使用都要授权方重新签发 = 一次确认）
          第四项「不出逐条视图（只出 aggregate / model_update）」由
          ``disclosure.judge_view`` 判定（sensitive 无披露规格即拒）
        - 含 PII 的 personal 条目 → 提示（披露视图须排除直接标识符）
    - 未知交易类型 → 拦截

可交易性预检（``preflight``，F06）：
    - 条目不存在 / 已销毁（墓碑在案）→ 不得挂牌
    - 出站策略为 ``never`` → 不得挂牌（连密文都不出本机，更不出授权）
    - 媒体条目（音频/视频）缺 ``media_meta`` → 不得挂牌（时长未校验）
    - 分类由 vault 元数据派生（M2）：调用方申报值只作比对，不一致即拒

审查结论进审计（F12）：每次 ``review`` 在 ``access_log`` 写一条 ``REVIEW``
事件（含结论摘要与 view_digest），不写明文。

复用成熟期安全评估底座（SecurityAssessor 的写入时敏感扫描），
合规审查是「评估 → 建议」升级为「审查 → 拦截」的闸门。
"""

import json
from typing import Any, Dict, List, Optional

from dsai.ai.classifier import SeedClassifier
from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_PLAINTEXT,
    TRADE_TYPES,
    RETIRED_TRADE_TYPES,
    CLASSIFICATION_PERSONAL,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
    AUDIT_REVIEW,
)
from dsai.trading.disclosure import (
    judge_view,
    view_digest,
    derive_classification,
    claimed_matches,
)
from dsai.trading.lease import PURPOSES
from dsai.trading.audit import record_event

# sensitive 从严档（天花板，用户只能更严）
SENSITIVE_MAX_USES = 10
SENSITIVE_MAX_TTL_HOURS = 720

# 媒体条目（须有 media_meta 才能挂牌）：音频/视频会被 audio.probe 记录时长
_MEDIA_SCHEMAS = ("audio", "video")

# 审查事件（写入 access_log 的 action；唯一定义在 constants.AUDIT_REVIEW）
__all__ = [
    "TRADE_LEASE", "TRADE_PLAINTEXT", "ComplianceReviewer",
    "SENSITIVE_MAX_USES", "SENSITIVE_MAX_TTL_HOURS", "AUDIT_REVIEW",
]


def _is_media_without_meta(meta: Dict[str, Any]) -> bool:
    """媒体条目缺 media_meta：时长未校验，不能挂牌（也会绕过 600s 上限）。"""
    schema = (meta.get("schema") or "").lower()
    mime = (meta.get("mime") or "").lower()
    is_media = schema in _MEDIA_SCHEMAS or mime.startswith(("audio/", "video/"))
    if not is_media:
        return False
    mm = meta.get("media_meta") or {}
    return not (isinstance(mm, dict) and mm)


class ComplianceReviewer:
    """授权前合规审查器（含挂牌前可交易性预检）。"""

    def __init__(self, vault, classifier: Optional[SeedClassifier] = None):
        self.vault = vault
        self._classifier = classifier or SeedClassifier()

    # ------------------------------------------------------------------
    # 可交易性预检（F06 / M2）
    # ------------------------------------------------------------------
    def preflight(self, ref: str,
                  claimed_classification: Optional[str] = None) -> Dict[str, Any]:
        """挂牌前预检：条目还在、不是 never、媒体已校验、分类派生一致。

        Args:
            ref: 待挂牌条目引用。
            claimed_classification: 调用方申报的分类（只作比对，不采信）。

        Returns:
            ``{tradable, classification, blocks}``——``classification`` 为
            vault 元数据派生值（条目不存在时为空串）。
        """
        blocks: List[str] = []
        meta = self.vault.get_meta(ref)
        if meta is None:
            blocks.append(f"数据不存在或已销毁，不能挂牌: {ref}")
            return {"tradable": False, "classification": "", "blocks": blocks}

        # 已销毁（同步墓碑在案）：即使索引行残留也拒绝
        tombstones = {}
        try:
            tombstones = self.vault.list_tombstones() or {}
        except Exception:
            tombstones = {}
        if ref in tombstones:
            blocks.append("条目已销毁（墓碑在案），不能挂牌")

        # never 出站：连密文都不出本机，不能挂牌授权
        if (meta.get("egress_policy") or "gated") == "never":
            blocks.append(
                "出站策略为 never，不能挂牌（先由用户改档为 gated 才能授权出站）")

        # 媒体缺 media_meta
        if _is_media_without_meta(meta):
            blocks.append(
                "媒体条目缺少 media_meta（时长/格式未校验），不能挂牌")

        # 分类由 vault 派生（M2），申报值只作比对
        derived = derive_classification([meta])
        if not claimed_matches(derived, claimed_classification):
            blocks.append(
                f"分类声明与 vault 元数据不一致：申报 {claimed_classification!r}，"
                f"派生 {derived!r}（分类不可申报）"
            )

        return {
            "tradable": not blocks,
            "classification": derived,
            "blocks": blocks,
        }

    # ------------------------------------------------------------------
    # 授权前审查
    # ------------------------------------------------------------------
    def review(self, ref: str, trade_type: str, *,
               purpose: Optional[str] = None,
               ttl_hours: Optional[int] = None,
               limit: Optional[int] = None,
               view_spec: Optional[Dict[str, Any]] = None,
               available_rows: Optional[int] = None,
               claimed_classification: Optional[str] = None,
               record_audit: bool = True) -> Dict[str, Any]:
        """审查一笔交易，返回 ``{passed, blocks, warnings, findings}``。

        Args:
            ref: 待授权数据 ref。
            trade_type: 仅 ``lease`` 可用；``copy`` / ``plaintext`` 一律拒绝。
            purpose: 授权用途（lease 必填，须在 ``PURPOSES`` 内）。
            ttl_hours: 授权有效期（小时）。sensitive 必填且 ≤ 720。
            limit: 授权次数上限。sensitive 必填且 ≤ 10（training 须为 1）。
            view_spec: 披露规格（ViewSpec）。sensitive 必填且只能
                ``aggregate``（analysis）/ ``model_update``（training）；
                其他分类给出时也按披露规格规则校验。
            available_rows: 可用行数（用于 aggregate 的 min_group 不得超行数）。
            claimed_classification: 调用方申报分类（只作比对，不一致即拒）。
            record_audit: 是否把结论写入 access_log 的 REVIEW 事件（默认是）。

        Returns:
            ``passed`` 为 True 表示可通过；否则 ``blocks`` 列出拦截原因。
        """
        meta = self.vault.get_meta(ref)
        blocks: List[str] = []
        warnings: List[str] = []
        findings: List[str] = []

        if meta is None:
            blocks.append(f"数据不存在或已销毁: {ref}")
            return self._finish(
                ref, trade_type, purpose, ttl_hours, limit,
                view_spec, blocks, warnings, findings, record_audit)

        classification = derive_classification([meta])
        pii = meta.get("pii") or []

        # 0. 明文交易 → 永不
        if trade_type == TRADE_PLAINTEXT:
            blocks.append("明文数据交易被禁止（明文不出主权内核）")
            return self._finish(
                ref, trade_type, purpose, ttl_hours, limit,
                view_spec, blocks, warnings, findings, record_audit)

        # 1. 已作废的副本交易 → 一律拒（不是「脱敏后可」）
        if trade_type in RETIRED_TRADE_TYPES:
            blocks.append(
                "副本交易不提供：个人数据不可交易，只做授权使用（lease）"
            )
            return self._finish(
                ref, trade_type, purpose, ttl_hours, limit,
                view_spec, blocks, warnings, findings, record_audit)

        # 2. 未知交易类型
        if trade_type not in TRADE_TYPES:
            blocks.append(
                f"未知交易类型: {trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）"
            )
            return self._finish(
                ref, trade_type, purpose, ttl_hours, limit,
                view_spec, blocks, warnings, findings, record_audit)

        findings.append(f"数据分类: {classification or '(未知)'}")
        if pii:
            findings.append(f"含 {len(pii)} 类敏感信息: {', '.join(sorted(pii))}")

        # 可交易性预检（never / 墓碑 / 媒体缺元数据 / 分类申报不一致）
        pre = self.preflight(ref, claimed_classification=claimed_classification)
        for b in pre["blocks"]:
            if b not in blocks:
                blocks.append(b)

        # 3. 授权使用（lease）——唯一可交易类型
        if purpose not in PURPOSES:
            blocks.append(
                f"授权必须限定用途（{', '.join(PURPOSES)}）"
            )
        if classification == CLASSIFICATION_CRITICAL:
            blocks.append("critical 级数据不开放授权（连授权都不做）")

        if classification == CLASSIFICATION_SENSITIVE:
            self._review_sensitive(
                purpose, ttl_hours, limit, view_spec, available_rows,
                blocks, findings)
        elif view_spec is not None:
            # 其他分类给出披露规格时也校验（更粗可以，越过矩阵/规则不行）
            judged = judge_view(
                view_spec, classification=classification, purpose=purpose,
                available_rows=available_rows)
            if not judged["ok"]:
                for u in judged["unsatisfied"]:
                    blocks.append(f"披露规格不合规: {u['detail']}")
            else:
                findings.append(
                    f"披露规格通过: kind={view_spec.get('kind')} "
                    f"digest={judged['view_digest'][:19]}…")

        if classification == CLASSIFICATION_PERSONAL and pii:
            warnings.append(
                "含 PII：授权交付只得出受限视图（直接标识符不出现、PII 须打码）"
            )

        if purpose in PURPOSES:
            findings.append(f"用途限定: {purpose}")

        return self._finish(
            ref, trade_type, purpose, ttl_hours, limit,
            view_spec, blocks, warnings, findings, record_audit)

    @staticmethod
    def _review_sensitive(purpose: Optional[str],
                          ttl_hours: Optional[int],
                          limit: Optional[int],
                          view_spec: Optional[Dict[str, Any]],
                          available_rows: Optional[int],
                          blocks: List[str], findings: List[str]):
        """sensitive 从严档：缺一条即拒，且只能更严。"""
        if limit is None:
            blocks.append(
                f"sensitive 授权须设次数上限（≤{SENSITIVE_MAX_USES}）")
        elif limit <= 0 or limit > SENSITIVE_MAX_USES:
            blocks.append(
                f"sensitive 授权次数上限须在 1..{SENSITIVE_MAX_USES}（当前 {limit}）")

        if ttl_hours is None:
            blocks.append(
                f"sensitive 授权须设有效期（≤{SENSITIVE_MAX_TTL_HOURS} 小时）")
        elif ttl_hours <= 0 or ttl_hours > SENSITIVE_MAX_TTL_HOURS:
            blocks.append(
                f"sensitive 授权有效期须在 1..{SENSITIVE_MAX_TTL_HOURS} 小时"
                f"（当前 {ttl_hours}）")

        if purpose == "modeling":
            blocks.append("sensitive 数据禁止 modeling 用途（探索性建模无法声明披露上限）")
        elif purpose == "training" and limit != 1:
            blocks.append(
                "sensitive 的 training 须逐次确认：每次使用都要授权方重新签发，"
                "limit 须为 1"
            )

        # 第四项硬条件：不出逐条视图（只 aggregate / model_update，DP 强制）
        if view_spec is None:
            blocks.append(
                "sensitive 授权须给出披露规格（仅 aggregate / model_update，"
                "不出逐条视图）")
        else:
            judged = judge_view(
                view_spec, classification=CLASSIFICATION_SENSITIVE,
                purpose=purpose, available_rows=available_rows)
            if not judged["ok"]:
                for u in judged["unsatisfied"]:
                    blocks.append(f"披露规格不合规: {u['detail']}")
            else:
                findings.append(
                    f"披露规格通过: kind={view_spec.get('kind')} "
                    f"digest={judged['view_digest'][:19]}…")

        findings.append(
            "sensitive 从严档：limit ≤ 10 / ttl ≤ 720h / 仅 analysis"
            "（training 逐次确认）/ 不出逐条视图"
        )

    def _finish(self, ref, trade_type, purpose, ttl_hours, limit,
                view_spec, blocks, warnings, findings,
                record_audit: bool) -> Dict[str, Any]:
        """组装结论并写 REVIEW 审计事件（F12）。"""
        result = self._result(blocks, warnings, findings)
        if record_audit:
            self._audit(ref, trade_type, purpose, ttl_hours, limit,
                        view_spec, result)
        return result

    def _audit(self, ref, trade_type, purpose, ttl_hours, limit,
               view_spec, result: Dict[str, Any]):
        summary: Dict[str, Any] = {
            "trade_type": trade_type,
            "purpose": purpose,
            "ttl_hours": ttl_hours,
            "limit": limit,
            "passed": result["passed"],
            "blocks": result["blocks"],
            "warnings": result["warnings"],
        }
        if isinstance(view_spec, dict):
            summary["view_kind"] = view_spec.get("kind")
            summary["view_digest"] = view_digest(view_spec)
        record_event(self.vault, ref, AUDIT_REVIEW, summary)

    def can_trade(self, ref: str, trade_type: str, **kwargs) -> bool:
        """便捷：交易是否可通过合规审查（默认不写重复审计，避免双记）。"""
        kwargs.setdefault("record_audit", False)
        return self.review(ref, trade_type, **kwargs)["passed"]

    @staticmethod
    def _result(blocks: List[str], warnings: List[str],
                findings: List[str]) -> Dict[str, Any]:
        return {
            "passed": not blocks,
            "blocks": blocks,
            "warnings": warnings,
            "findings": findings,
        }
