#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 披露控制：脱敏 + 重标识风险报告

用途已由「生产可售副本」改为「授权交付时的最小披露」：
**不出原始条目字节，只出经披露规格（ViewSpec）筛选后的受限视图**。
k-匿名 + l-多样性 + 差分隐私仍是基线工具；重标识风险报告供授权方与
审查方量化「这份视图被重标识的概率」，**不是「副本可售」的证明**。

两种脱敏模式：
    1. 文本模式（自由文本数据）：复用 SeedClassifier 检测 + 打码 PII
       （身份证/手机号/银行卡/邮箱等）。
    2. 表格模式（结构化数据）：对准标识符列做 k-匿名泛化（全域泛化），
       对敏感列做 l-多样性校验，对数值发布叠 Laplace 差分隐私噪声。

核心不变式：原始明文永不离开主权内核；交付物是按规格生成的视图/结果，
且须附带「可重标识程度」的量化报告（供审查方判断，不替用户做法律认定）。
"""

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from dsai.ai.classifier import SeedClassifier

# 风险分级（从低到高）
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
RISK_CRITICAL = "critical"

_RISK_ORDER = {RISK_LOW: 0, RISK_MEDIUM: 1, RISK_HIGH: 2, RISK_CRITICAL: 3}


@dataclass
class SanitizedCopy:
    """披露控制产物：脱敏后的数据 + 重标识风险报告。"""
    data: bytes
    proof: Dict[str, Any]
    source_ref: str = ""
    masked: bool = False

    @property
    def risk_level(self) -> str:
        return self.proof.get("risk_level", RISK_LOW)

    @property
    def is_reversible(self) -> bool:
        """是否仍可逆（风险高则视为可逆，不可交付）。"""
        return self.proof.get("reversible", True)


def _group_by(records: List[Dict[str, Any]], keys: List[str]) -> List[List[Dict[str, Any]]]:
    """按给定列的值把记录分成等价类（保持输入顺序，稳定分组）。"""
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for r in records:
        sig = json_dumps_key([r.get(k) for k in keys])
        if sig not in buckets:
            buckets[sig] = []
            order.append(sig)
        buckets[sig].append(r)
    return [buckets[sig] for sig in order]


def json_dumps_key(values: List[Any]) -> str:
    """稳定的分组键（列表 → 可哈希字符串）。"""
    import json
    return json.dumps(values, sort_keys=True, default=str)


class Anonymizer:
    """脱敏器：文本 PII 打码 + 表格 k-匿名/l-多样性 + 差分隐私。"""

    def __init__(self, classifier: Optional[SeedClassifier] = None,
                 rng: Optional[random.Random] = None):
        self._classifier = classifier or SeedClassifier()
        self._rng = rng or random.Random()

    # ------------------------------------------------------------------
    # 1. 文本模式：PII 打码
    # ------------------------------------------------------------------
    def mask_text(self, text: str) -> tuple:
        """对自由文本做 PII 打码，返回 ``(masked_text, findings)``。"""
        findings = self._classifier.detect_sensitive(text)
        masked = self._classifier.mask_sensitive(text)
        return masked, findings

    def sanitize_text(self, text: str, source_ref: str = "") -> SanitizedCopy:
        """生成文本脱敏副本，附可逆性证明报告。

        语义：
            - 检出 PII 且已全部打码 → 低风险、不可逆（可交付）。
            - 未检出 PII → 中风险、视为可逆（可能漏检，需人工复核）。
        """
        masked, findings = self.mask_text(text)
        pii_types = sorted({f["type"] for f in findings})

        if findings:
            risk_level = RISK_LOW
            reversible = False
            note = (
                "已对检出的 PII（身份证/手机号/银行卡/邮箱等）做打码，"
                "原始明文未进入副本。"
            )
        else:
            risk_level = RISK_MEDIUM
            reversible = True
            note = "未检出 PII，需人工复核（可能存在漏检）。"

        proof = {
            "mode": "text",
            "pii_masked": len(findings),
            "pii_types": pii_types,
            "residual_identifiers": 0,
            "risk_level": risk_level,
            "reversible": reversible,
            "note": note,
        }
        return SanitizedCopy(
            data=masked.encode("utf-8"),
            proof=proof,
            source_ref=source_ref,
            masked=bool(findings),
        )

    # ------------------------------------------------------------------
    # 2. 表格模式：k-匿名（全域泛化）
    # ------------------------------------------------------------------
    @staticmethod
    def _generalize(value: Any, level: int) -> Any:
        """默认全域泛化：字符串逐级截尾，数值逐级取整（10^level 桶）。"""
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            if level <= 0:
                return value
            keep = max(1, len(value) - level)
            return value[:keep]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if level <= 0:
                return value
            factor = 10 ** level
            return (int(value) // factor) * factor
        return value

    def k_anonymize(self, records: List[Dict[str, Any]], qi: List[str],
                    k: int, max_level: int = 10) -> Dict[str, Any]:
        """对表格数据做 k-匿名（全域泛化 + 不足 k 的等价类抑制）。

        返回 ``{groups, suppressed, k, levels, records}``，其中 ``records``
        为泛化后的记录（含泛化级别元信息），``groups`` 为满足 k-匿名的等价类，
        ``suppressed`` 为被抑制（剔除）的记录。
        """
        if k < 1:
            raise ValueError("k 必须 >= 1")
        recs = [dict(r) for r in records]
        level = 0
        groups = _group_by(recs, qi)
        while True:
            if min((len(g) for g in groups), default=0) >= k:
                break
            if level >= max_level or _all_generalized(recs, qi, level):
                break
            level += 1
            for r in recs:
                for col in qi:
                    r[col] = self._generalize(r[col], level)
            groups = _group_by(recs, qi)

        # 抑制不足 k 的等价类（成员被剔除，不入交付集）
        suppressed = []
        kept_groups = []
        for g in groups:
            if len(g) >= k:
                kept_groups.append(g)
            else:
                suppressed.extend(g)

        return {
            "groups": kept_groups,
            "suppressed": suppressed,
            "k": k,
            "levels": {col: level for col in qi},
            "records": [r for g in kept_groups for r in g],
            "total_input": len(records),
            "total_output": sum(len(g) for g in kept_groups),
        }

    # ------------------------------------------------------------------
    # 3. l-多样性
    # ------------------------------------------------------------------
    @staticmethod
    def l_diversity(groups: List[List[Dict[str, Any]]],
                    sensitive_col: str) -> Dict[str, Any]:
        """计算各等价类敏感列的去重多样性，返回最小 l 与逐组明细。"""
        per_group = []
        for g in groups:
            distinct = len({r.get(sensitive_col) for r in g})
            per_group.append({"size": len(g), "distinct": distinct})
        min_l = min((p["distinct"] for p in per_group), default=0)
        return {"min_l": min_l, "groups": per_group}

    # ------------------------------------------------------------------
    # 4. 差分隐私（Laplace 机制）
    # ------------------------------------------------------------------
    def laplace_noise(self, scale: float) -> float:
        """标准 Laplace 分布采样（逆 CDF 法），用于差分隐私加噪。

        逆 CDF 在 u → ±0.5 时 ``log(0)`` 会溢出；将 u 钳制在开区间内，
        防 ``rng.random()`` 恰好返回 0.0（``u == -0.5``）导致数学域错误。
        """
        u = self._rng.random() - 0.5
        u = max(-0.499999, min(0.499999, u))
        return -scale * math.copysign(1.0, u) * math.log(1.0 - 2.0 * abs(u))

    def privatize(self, value: float, epsilon: float,
                  sensitivity: float = 1.0) -> float:
        """对单个数值做 ε-差分隐私发布（Laplace 机制）。

        Args:
            value: 真实数值。
            epsilon: 隐私预算（越小隐私越强、噪声越大）。
            sensitivity: 全局敏感度（单条记录对结果的最大影响）。
        """
        if epsilon <= 0:
            raise ValueError("epsilon 必须 > 0")
        scale = sensitivity / epsilon
        return value + self.laplace_noise(scale)

    # ------------------------------------------------------------------
    # 5. 可逆性证明报告（重标识风险量化）
    # ------------------------------------------------------------------
    def reidentification_report(self, *, k: int, l: int, epsilon: float,
                                suppressed: int = 0,
                                pii_masked: int = 0) -> Dict[str, Any]:
        """量化重标识风险，产出可逆性证明报告。

        - prosecutor_risk = 1/k（检察官风险：攻击者锁定某目标时命中的概率）
        - l 越小、epsilon 越大 → 风险越高
        - suppressed > 0 表示有记录被抑制（数据有损，但隐私更安全）
        """
        prosecutor_risk = 1.0 / k if k >= 1 else 1.0

        # 风险派生（critical 档：等价类退化为单条且敏感值唯一 → 必然重标识）
        if k < 2 and l < 2:
            level = RISK_CRITICAL
        elif k < 2 or l < 2:
            level = RISK_HIGH
        elif k < 5 or epsilon > 1.0:
            level = RISK_MEDIUM
        else:
            level = RISK_LOW

        # 差分隐私预算越大（噪声越小）→ 越接近原始分布 → 风险略升
        if epsilon > 5.0 and level == RISK_LOW:
            level = RISK_MEDIUM

        return {
            "mode": "tabular",
            "k": k,
            "l": l,
            "epsilon": epsilon,
            "prosecutor_risk": round(prosecutor_risk, 6),
            "suppressed": suppressed,
            "pii_masked": pii_masked,
            "risk_level": level,
            "reversible": level in (RISK_HIGH, RISK_CRITICAL),
            "note": (
                f"k={k}（等价类最小规模）、l={l}（最小敏感多样性）、"
                f"ε={epsilon}（差分隐私预算）；检察官风险 1/k={prosecutor_risk:.4f}。"
            ),
        }


def _all_generalized(records: List[Dict[str, Any]], qi: List[str],
                     level: int) -> bool:
    """判断所有准标识符是否已泛化到「不再变化」的程度。"""
    for r in records:
        for col in qi:
            v = r.get(col)
            if isinstance(v, str) and len(v) > 1:
                return False
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if v > 0:
                    return False
    return True
