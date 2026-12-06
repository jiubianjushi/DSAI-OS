#!/usr/bin/env python3
"""
DSAI-OS 消亡期 — 数据生命周期终点

数据在这里被「安全送终」：冷数据识别 → 遗忘建议 → 冷归档 → 不可逆销毁。
核心不变式：删除不可逆；已外发副本不可追回；审计留指纹不存原文。

子模块：
    state     生命周期状态机（四态）+ 冷数据识别
    destroy   不可逆销毁（Shredder）+ 删除审计 tombstone
    archive   冷归档 / 恢复（ColdArchive，密文打包 + 双份冷存储）
    oblivion  遗忘编排器（建议 + 依赖清理 + 端到端遗忘）
"""

from dsai.extinction.state import (
    LifecycleStage,
    STAGE_ACTIVE,
    STAGE_COLD,
    STAGE_ARCHIVED,
    STAGE_DESTROYED,
    STAGES,
    COLD_THRESHOLD_DAYS,
)
from dsai.extinction.destroy import Shredder
from dsai.extinction.archive import ColdArchive
from dsai.extinction.oblivion import Oblivion

__all__ = [
    "LifecycleStage",
    "STAGE_ACTIVE",
    "STAGE_COLD",
    "STAGE_ARCHIVED",
    "STAGE_DESTROYED",
    "STAGES",
    "COLD_THRESHOLD_DAYS",
    "Shredder",
    "ColdArchive",
    "Oblivion",
]
