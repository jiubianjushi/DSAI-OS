#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 交易前合规审查

交易前对每笔交易做合规检查，**不合规交易被拦截**（决策：合规审查拦截）。

拦截规则（默认拒绝，显式授权）：
    - 明文交易 → 永不（明文不出主权内核）
    - 副本交易（一次性买断）→ 敏感/含 PII 数据必须已脱敏，否则拦截
    - 使用权交易（lease）→ 必须限定用途（analysis/modeling/training），
      且 critical 级数据不开放使用权交易
    - 未知交易类型 → 拦截

复用成熟期安全评估底座（SecurityAssessor 的写入时敏感扫描），
合规审查是「评估 → 建议」升级为「审查 → 拦截」的闸门。
"""

from typing import Any, Dict, List, Optional

from dsai.ai.classifier import SeedClassifier
from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_COPY,
    TRADE_PLAINTEXT,
    TRADE_TYPES,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
    DELIVERABLE_RISKS,
)
from dsai.trading.lease import PURPOSES

# 向后兼容：历史代码/测试从 compliance 导入 TRADE_* 仍可用
_TRADE_TYPES = TRADE_TYPES

__all__ = ["TRADE_LEASE", "TRADE_COPY", "TRADE_PLAINTEXT", "ComplianceReviewer"]


class ComplianceReviewer:
    """交易前合规审查器。"""

    def __init__(self, vault, classifier: Optional[SeedClassifier] = None):
        self.vault = vault
        self._classifier = classifier or SeedClassifier()

    def review(self, ref: str, trade_type: str, *,
               purpose: Optional[str] = None,
               anonymized: bool = False,
               proof: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """审查一笔交易，返回 ``{passed, blocks, warnings, findings}``。

        Args:
            ref: 待交易数据 ref。
            trade_type: ``lease``（使用权）或 ``copy``（副本）。
            purpose: 使用权交易的用途限定（lease 必填）。
            anonymized: 副本是否已脱敏（copy 敏感数据必填 True）。
            proof: 脱敏可逆性证明报告（``Anonymizer`` 产出的 ``SanitizedCopy.proof``）。
                当 ``anonymized=True`` 时用于验证「已脱敏」确有证明支撑，
                而非调用方空口自报；无 proof 时仅告警不拦截（向后兼容）。

        Returns:
            ``passed`` 为 True 表示可通过；否则 ``blocks`` 列出拦截原因。
        """
        meta = self.vault.get_meta(ref)
        blocks: List[str] = []
        warnings: List[str] = []
        findings: List[str] = []

        if meta is None:
            blocks.append(f"数据不存在: {ref}")
            return self._result(blocks, warnings, findings)

        classification = meta.get("classification", "")
        pii = meta.get("pii") or []

        # 0. 明文交易 → 永不
        if trade_type == TRADE_PLAINTEXT:
            blocks.append("明文数据交易被禁止（明文不出主权内核）")
            return self._result(blocks, warnings, findings)

        # 1. 未知交易类型
        if trade_type not in _TRADE_TYPES:
            blocks.append(f"未知交易类型: {trade_type!r}（仅支持 lease / copy）")
            return self._result(blocks, warnings, findings)

        findings.append(f"数据分类: {classification or '(未知)'}")
        if pii:
            findings.append(f"含 {len(pii)} 类敏感信息: {', '.join(sorted(pii))}")

        # 2. 副本交易
        if trade_type == TRADE_COPY:
            if classification in (CLASSIFICATION_CRITICAL, CLASSIFICATION_SENSITIVE) and not anonymized:
                blocks.append(
                    f"{classification} 级数据的副本必须脱敏后才能交易"
                )
            if pii and not anonymized:
                blocks.append("含 PII 的副本必须脱敏后才能交易")
            if classification == CLASSIFICATION_CRITICAL and anonymized:
                warnings.append("critical 级数据脱敏后仍建议人工复核再交付")
            if anonymized:
                findings.append("副本已脱敏（附可逆性证明）")
                # 验证「已脱敏」确有证明支撑（决策 #5：可逆性证明作为合规审查的一部分）
                if proof is None:
                    warnings.append(
                        "脱敏声明未附可逆性证明报告，建议附 SanitizedCopy.proof 复核"
                    )
                else:
                    reversible = proof.get("reversible", True)
                    risk = proof.get("risk_level", "unknown")
                    if reversible or risk not in DELIVERABLE_RISKS:
                        blocks.append(
                            f"脱敏可逆性证明未通过（风险={risk}，可逆={reversible}），"
                            "副本仍可被重标识，拦截交付"
                        )
                    else:
                        findings.append(f"可逆性证明通过（风险={risk}）")

        # 3. 使用权交易（lease）
        if trade_type == TRADE_LEASE:
            if purpose not in PURPOSES:
                blocks.append(
                    f"使用权交易必须限定用途（{', '.join(PURPOSES)}）"
                )
            if classification == CLASSIFICATION_CRITICAL:
                blocks.append("critical 级数据不开放使用权交易")
            if classification == CLASSIFICATION_SENSITIVE:
                warnings.append("sensitive 级数据使用权交易建议设次数上限 + 有效期")
            if pii:
                warnings.append("含 PII 数据建议限制用途为 analysis，避免 modeling/training")
            if purpose in PURPOSES:
                findings.append(f"用途限定: {purpose}")

        return self._result(blocks, warnings, findings)

    def can_trade(self, ref: str, trade_type: str, **kwargs) -> bool:
        """便捷：交易是否可通过合规审查。"""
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
