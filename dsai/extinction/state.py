#!/usr/bin/env python3
"""
DSAI-OS 消亡期 — 生命周期状态机 + 冷数据识别

实现消亡期核心（决策 #2 / #6）：

- **四态状态机** ``active → cold → archived → destroyed``（决策 #6）：
  数据从活跃一路走向「已销毁」，``destroyed`` 为不可逆终态。
- **冷数据识别**（决策 #2）：连续 180 天未访问即标记为冷数据，
  锚点取 ``last_access``（缺失时退回 ``created``）。
- **交易中互斥守卫**（决策 #6）：存在 open 挂牌 / 活跃 lease 的数据
  禁止进入消亡——通过可注入的 ``guards`` 回调实现，状态机本身不依赖
  交易期模块（解耦）。

状态存于 ``items.stage`` 列（迁移补齐，默认 ``active``）。状态机只管
「迁移合法性」；「不可逆销毁」由 ``destroy.py`` 的 ``Shredder`` 执行；
「前置依赖清理 + 端到端遗忘」由 ``oblivion.py`` 编排。
"""

import sqlite3
from typing import Any, Dict, List, Optional, Tuple

# 四态（决策 #6）
STAGE_ACTIVE = "active"
STAGE_COLD = "cold"
STAGE_ARCHIVED = "archived"
STAGE_DESTROYED = "destroyed"
STAGES = (STAGE_ACTIVE, STAGE_COLD, STAGE_ARCHIVED, STAGE_DESTROYED)

# 决策 #2：连续 180 天未访问算冷数据
COLD_THRESHOLD_DAYS = 180

# 合法迁移边（决策 #6 状态机）：
#   active   → cold / archived / destroyed（任意态可直跳 destroyed，用户主动遗忘）
#   cold     → archived / destroyed
#   archived → active（恢复）/ destroyed
#   destroyed→ （终态，不可再迁移）
_TRANSITIONS = {
    STAGE_ACTIVE: (STAGE_COLD, STAGE_ARCHIVED, STAGE_DESTROYED),
    STAGE_COLD: (STAGE_ARCHIVED, STAGE_DESTROYED),
    STAGE_ARCHIVED: (STAGE_ACTIVE, STAGE_DESTROYED),
    STAGE_DESTROYED: (),
}

# 需要显式授权才能进入的状态（决策 #5：高风险）
_AUTH_GATED = (STAGE_ARCHIVED, STAGE_DESTROYED)


def ensure_stage_column(vault) -> None:
    """迁移：为 items 表补 ``stage`` 列（默认 active）。"""
    conn = sqlite3.connect(str(vault.db_path))
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(items)")]
        if "stage" not in cols:
            conn.execute(
                "ALTER TABLE items ADD COLUMN stage TEXT DEFAULT 'active'"
            )
            conn.commit()
    finally:
        conn.close()


class LifecycleStage:
    """消亡期四态状态机（决策 #6）。

    Args:
        vault: DataVault（提供 db_path，状态存 items.stage）。
        guards: 可选的可调用对象列表，每个 ``guard(ref) -> (allowed, reason)``，
            用于注入「交易中互斥守卫」等外部约束，任一返回 False 即禁止迁移。
    """

    def __init__(self, vault, guards: Optional[List] = None):
        self.vault = vault
        ensure_stage_column(vault)
        self._guards = list(guards) if guards else []

    # ------------------------------------------------------------------
    # 状态读写
    # ------------------------------------------------------------------
    def get(self, ref: str) -> Optional[str]:
        """读取当前状态（数据不存在返回 None）。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            row = conn.execute(
                "SELECT stage FROM items WHERE ref = ?", (ref,)
            ).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def _set(self, ref: str, stage: str) -> None:
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute(
                "UPDATE items SET stage = ? WHERE ref = ?", (stage, ref)
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 迁移守卫
    # ------------------------------------------------------------------
    def can_transition(self, ref: str, target: str) -> Tuple[bool, str]:
        """校验迁移是否合法（含交易中互斥守卫）。

        Returns:
            ``(allowed, reason)``——allowed=False 时 reason 说明原因。
        """
        if target not in STAGES:
            return False, f"目标状态非法: {target!r}"
        current = self.get(ref)
        if current is None:
            return False, f"数据不存在: {ref}"
        if target not in _TRANSITIONS[current]:
            return False, f"非法迁移: {current} → {target}"
        for guard in self._guards:
            ok, reason = guard(ref)
            if not ok:
                return False, reason
        return True, ""

    def transition(self, ref: str, target: str, *,
                   authorized: bool = False) -> str:
        """执行迁移。

        进入 ``archived``/``destroyed`` 须 ``authorized=True``（决策 #5：
        高风险 + 逐次授权），否则抛 ``PermissionError``。非法迁移抛
        ``ValueError``。返回新状态。
        """
        ok, reason = self.can_transition(ref, target)
        if not ok:
            raise ValueError(reason)
        if target in _AUTH_GATED and not authorized:
            raise PermissionError(
                f"进入 {target} 须显式授权（authorized=True）"
            )
        self._set(ref, target)
        return target

    # ------------------------------------------------------------------
    # 冷数据识别（决策 #2）
    # ------------------------------------------------------------------
    def list_cold(self) -> List[Dict[str, Any]]:
        """列出冷数据（距今超过阈值未被访问，且未销毁）。

        锚点取 ``last_access``，从未访问过的数据退回 ``created``。
        """
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            rows = conn.execute(
                """
                SELECT ref, schema, classification, size, last_access
                FROM items
                WHERE stage != ?
                  AND COALESCE(last_access, created) < datetime('now', ?)
                ORDER BY COALESCE(last_access, created) ASC
                """,
                (STAGE_DESTROYED, f"-{COLD_THRESHOLD_DAYS} days"),
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "ref": r[0],
                "schema": r[1],
                "classification": r[2],
                "size": r[3],
                "last_access": r[4],
            }
            for r in rows
        ]

    def scan(self) -> Dict[str, Any]:
        """扫描冷数据并返回统计（只读，不修改状态）。"""
        cold = self.list_cold()
        return {
            "cold": cold,
            "count": len(cold),
            "threshold_days": COLD_THRESHOLD_DAYS,
        }
