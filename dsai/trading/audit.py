#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 交易审计事件（写入 ``access_log``：REVIEW / LIST / LEASE）

交易全流程的每一步都要能在 ``access_log`` 找到记录（见
``docs/trading-delivery-plan.md`` T3 验收）：

    - ``REVIEW``  合规审查结论（挂牌前 + 成交前，由 ``compliance._audit`` 写）
    - ``LIST``    挂牌（Offer）上架 / 撤回（由 ``market.MarketPlatform`` 写）
    - ``LEASE``   授权凭证（Grant）签发 / 成交（由 ``broker.settle_lease`` 与
                  ``cli._trade_lease`` / ``_trade_fed`` 写）

只写结构化摘要（凭证 ID / 用途 / 条款 / 披露规格 kind 与 digest），
**绝不写明文、载荷字段值或视图内容**。审计写失败静默返回 ``False``——
不能让本地 SQLite 的异常吞掉一笔已经完成（或已经拒绝）的合规结论。
"""

import json
from typing import Any, Dict, Optional

from dsai.trading.constants import (
    AUDIT_REVIEW,
    AUDIT_LIST,
    AUDIT_LEASE,
    AUDIT_ACTIONS,
)


def record_event(vault: Any, ref: str, action: str,
                 payload: Optional[Dict[str, Any]] = None) -> bool:
    """在 ``access_log`` 写一条交易事件；不抛异常，返回是否写入成功。"""
    note = getattr(vault, "note_access", None)
    if note is None or action not in AUDIT_ACTIONS:
        return False
    try:
        note(ref, action, json.dumps(payload or {}, ensure_ascii=False,
                                     default=str))
        return True
    except Exception:
        # 审计失败不应让交易结论丢失；事实表已如实标注「审计可被本机管理员改写」
        return False


__all__ = [
    "AUDIT_REVIEW", "AUDIT_LIST", "AUDIT_LEASE", "AUDIT_ACTIONS",
    "record_event",
]
