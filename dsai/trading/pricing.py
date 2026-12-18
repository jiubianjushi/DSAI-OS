#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 数据价值评估（不是定价）

**本产品不设货币，因此没有「定价」这件事。** 本模块回答的是：
「这条数据在哪些用途上有价值、稀缺度多高、授权出去的风险多大」——
用于决定是否授权、设什么条件（用途/期限/次数），**不是算一个售价**。
AI 只评估不决策，契合「AI 是代理人非决策者」。

价值评估为确定性规则（可复现、可审计），天然不依赖神经网络；可选注入
本地 LLM 以生成更自然的解释文本（仍只解释，不改评估）。

原 `suggest_price`（建议价）已作废 → `value_band`（价值档）；
原 `finalize`（用户拍板成交价）已删除——没有价格可拍板。
"""

import datetime
from typing import Any, Dict, Optional

# 分类 → 敏感度（高敏数据价值更高，但披露规格也必须更严）
_CLASS_SENSITIVITY = {
    "critical": 1.0,
    "sensitive": 0.8,
    "personal": 0.4,
    "public": 0.1,
}

# 权重：稀有度 / 完整度 / 时效性 / 敏感度
_WEIGHTS = {
    "rarity": 0.30,
    "completeness": 0.25,
    "timeliness": 0.20,
    "sensitivity": 0.25,
}

# 价值档：value_score → (下限, 上限, 机器名, 中文标签)
_VALUE_BANDS = [
    (0.0, 0.2, "low", "低"),
    (0.2, 0.5, "medium", "中"),
    (0.5, 0.8, "high", "较高"),
    (0.8, 1.01, "very_high", "高"),
]


class PricingAssistant:
    """数据价值评估器：价值因子 + 价值档 + 可解释（无售价）。

    Args:
        vault: 数据保险箱（可选，用于计算稀有度/完整度，基于库内统计）。
        llm: 本地 LLM（可选，仅用于解释文本的自然语言润色，不改评估）。
    """

    def __init__(self, vault=None, llm=None):
        self.vault = vault
        self.llm = llm

    # ------------------------------------------------------------------
    # 1. 价值评估（确定性规则）
    # ------------------------------------------------------------------
    def assess_value(self, meta: Dict[str, Any]) -> Dict[str, Any]:
        """评估一条数据（元数据）的价值因子，返回各因子 0~1 得分。"""
        factors = {
            "rarity": self._rarity(meta),
            "completeness": self._completeness(meta),
            "timeliness": self._timeliness(meta),
            "sensitivity": self._sensitivity(meta),
        }
        value_score = sum(
            factors[k] * _WEIGHTS[k] for k in _WEIGHTS
        )
        factors["value_score"] = round(value_score, 4)
        return factors

    def _rarity(self, meta: Dict[str, Any]) -> float:
        """稀有度：库内同 schema / 同标签越少越稀有。无库时默认 0.5。"""
        if self.vault is None:
            return 0.5
        schema = meta.get("schema", "")
        tags = meta.get("tags") or []
        total = max(1, self.vault.stats()["total_items"])

        schema_count = sum(
            1 for _ in self.vault.query(schema=schema)
        ) if schema else 0
        schema_rarity = 1.0 - min(1.0, schema_count / total)

        # 标签稀有度：取最稀有的标签
        tag_rarities = []
        for t in tags:
            cnt = sum(1 for _ in self.vault.query(tag=t))
            tag_rarities.append(1.0 - min(1.0, cnt / total))
        tag_rarity = max(tag_rarities, default=0.5)

        return round(0.6 * schema_rarity + 0.4 * tag_rarity, 4)

    @staticmethod
    def _completeness(meta: Dict[str, Any]) -> float:
        """完整度：有摘要 / 有标签 / 数据量足够。"""
        score = 0.0
        if meta.get("summary"):
            score += 0.4
        tags = meta.get("tags") or []
        if len(tags) >= 2:
            score += 0.3
        elif tags:
            score += 0.15
        if meta.get("size", 0) >= 100:
            score += 0.3
        elif meta.get("size", 0) > 0:
            score += 0.1
        return round(min(1.0, score), 4)

    @staticmethod
    def _timeliness(meta: Dict[str, Any]) -> float:
        """时效性：越新越高，按指数衰减（半衰期约 90 天）。"""
        created = meta.get("created")
        if not created:
            return 0.3
        try:
            created_dt = datetime.datetime.fromisoformat(
                created.replace("Z", "+00:00")
            )
            age_days = max(
                0.0,
                (datetime.datetime.now(datetime.timezone.utc) - created_dt).days,
            )
        except (ValueError, TypeError):
            return 0.3
        return round(0.5 ** (age_days / 90.0), 4)

    @staticmethod
    def _sensitivity(meta: Dict[str, Any]) -> float:
        """敏感度（价值代理）：高敏数据价值更高，但披露规格也必须更严。"""
        return _CLASS_SENSITIVITY.get(meta.get("classification"), 0.4)

    # ------------------------------------------------------------------
    # 2. 价值档
    # ------------------------------------------------------------------
    @staticmethod
    def value_band(factors: Dict[str, Any]) -> Dict[str, Any]:
        """由价值得分给出价值档（无售价、无货币）。

        得分定义域为 [0, 1]，先钳制再查档，防越界值落入默认最低档。
        """
        score = factors.get("value_score", 0.0)
        score = max(0.0, min(1.0, float(score)))
        band, label = "low", "低"
        for low, high, key, text in _VALUE_BANDS:
            if low <= score < high:
                band, label = key, text
                break
        return {
            "band": band,
            "band_label": label,
            "value_score": round(score, 4),
        }

    # ------------------------------------------------------------------
    # 3. 可解释
    # ------------------------------------------------------------------
    def explain(self, factors: Dict[str, Any]) -> str:
        """生成人类可读的价值解释（中文）。"""
        band = self.value_band(factors)
        lines = [
            f"价值档 {band['band_label']}（价值得分 {band['value_score']}，0~1）"
            "——只用于决定是否授权与设什么条件，不是售价（本产品不设货币）。",
            f"· 稀有度 {factors['rarity']:.2f}：库内同类数据越少越稀有。",
            f"· 完整度 {factors['completeness']:.2f}：摘要/标签/数据量越全越高。",
            f"· 时效性 {factors['timeliness']:.2f}：越新越高（90 天半衰期衰减）。",
            f"· 敏感度 {factors['sensitivity']:.2f}：高敏数据越不应放细粒度——"
            "sensitive 只出聚合/模型更新。",
        ]
        return "\n".join(lines)
