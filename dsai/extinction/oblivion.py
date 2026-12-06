#!/usr/bin/env python3
"""
DSAI-OS 消亡期 — 遗忘编排器（Oblivion）

把消亡期零散能力（状态机 / 冷归档 / 不可逆销毁）串成端到端「遗忘」闭环，
并落地两个此前单模块无法覆盖的决策：

- **遗忘建议**（DoD「AI 建议可遗忘的数据，可追溯来源」）：规则引擎基于
  冷数据 + 分类价值 + 授权状态生成可解释建议，每条建议携带明确 ``reasons``
  （来源可追溯）；可选注入 ``llm`` 在规则候选上做二次文案生成（best-effort）。
- **销毁前置依赖清理**（决策 #7）：销毁前强制清理「撤销 lease + 下架挂牌 +
  清副本缓存」的**原子事务**——先预检（含「交易中互斥」：存在 matched 挂牌
  则拒绝），再执行，任一预检失败则整体拒绝销毁。
- **端到端遗忘**（决策 #1/#5/#7/#10/#12）：``obliterate`` 按状态分流——
  ``archived`` 走归档包销毁，其余走密文覆写销毁；联邦模型**不纳入遗忘对象**
  （决策 #10：撤销 lease 即退出聚合，无需销毁模型）。

核心不变式：删除不可逆；已外发副本不可追回；销毁前先断掉一切在途依赖。
"""

from typing import Any, Dict, List, Optional

from dsai.extinction.state import (
    LifecycleStage,
    STAGE_ARCHIVED,
    STAGE_DESTROYED,
    COLD_THRESHOLD_DAYS,
)
from dsai.extinction.destroy import Shredder
from dsai.extinction.archive import ColdArchive


class Oblivion:
    """遗忘编排器：遗忘建议 → 依赖清理 → 端到端不可逆遗忘。

    Args:
        vault: DataVault。
        stage: 可选，生命周期状态机（默认新建）。
        shredder: 可选，不可逆销毁器（默认新建）。
        archive: 可选，冷归档器（默认新建）。
    """

    def __init__(self, vault, *, stage: Optional[LifecycleStage] = None,
                 shredder: Optional[Shredder] = None,
                 archive: Optional[ColdArchive] = None):
        self.vault = vault
        self._stage = stage or LifecycleStage(vault)
        self._shredder = shredder or Shredder(vault)
        self._archive = archive or ColdArchive(vault)

    # ------------------------------------------------------------------
    # 遗忘建议（DoD：AI 建议，可追溯来源）
    # ------------------------------------------------------------------
    def suggest(self, *, lease_manager=None, llm=None,
                limit: int = 20) -> List[Dict[str, Any]]:
        """生成可遗忘数据建议，每条携带可追溯的 ``reasons``。

        规则：
            - 仅候选「冷数据」（>180 天未访问，决策 #2）。
            - 有活跃 lease 的数据**排除**（在途授权，不能建议遗忘）。
            - 分类价值低（public/personal）加分；critical 不主动建议。

        Args:
            lease_manager: 可选，LeaseManager，用于排除仍有活跃授权的数据。
            llm: 可选，LocalLLM，对规则候选做文案生成（失败则降级为规则文案）。
            limit: 最多返回条数。

        Returns:
            建议列表，每条 ``{ref, schema, classification, size, score, reasons}``。
        """
        active_refs = set()
        if lease_manager is not None:
            for rec in lease_manager.list_active():
                active_refs.add(rec.get("res", ""))

        # 分类价值权重（低价值更易遗忘）
        value = {"public": 0.9, "personal": 0.6,
                 "sensitive": 0.3, "critical": -1.0}

        suggestions = []
        for cold in self._stage.list_cold():
            ref = cold["ref"]
            if ref in active_refs:
                continue
            cls = cold.get("classification", "personal")
            reasons = [f"连续 {COLD_THRESHOLD_DAYS}+ 天未访问（冷数据）"]
            score = 1.0
            if cls in ("public", "personal"):
                reasons.append(f"低价值分类（{cls}）")
            score += value.get(cls, 0.5)
            if cls == "critical":
                continue  # critical 不主动建议遗忘
            reasons.append("无活跃授权凭证")
            suggestions.append({
                "ref": ref,
                "schema": cold.get("schema"),
                "classification": cls,
                "size": cold.get("size"),
                "score": round(score, 2),
                "reasons": reasons,
            })

        suggestions.sort(key=lambda s: (-s["score"], s["ref"]))
        suggestions = suggestions[:limit]

        # 可选 LLM 文案（best-effort，不改变规则结论）
        if llm is not None:
            for s in suggestions:
                try:
                    s["suggestion"] = llm.summarize(
                        f"建议遗忘 {s['schema']} 数据：{'；'.join(s['reasons'])}",
                        max_sentences=1,
                    )
                except Exception:
                    s["suggestion"] = "；".join(s["reasons"])

        return suggestions

    # ------------------------------------------------------------------
    # 销毁前置依赖清理（决策 #7：原子事务）
    # ------------------------------------------------------------------
    def purge_dependencies(self, ref: str, *, lease_manager=None,
                           broker=None, platform=None) -> Dict[str, Any]:
        """销毁前清理在途依赖（原子：预检 → 执行）。

        清理项：
            - 撤销该 ref 的所有活跃 lease（决策 #10：撤销即退出聚合）。
            - 下架该 ref 的 open 挂牌（已撮合/已成交不可下架 → 「交易中」拒绝）。
            - 清除 broker 缓存的脱敏副本。

        若存在 matched/cleared 挂牌（交易进行中），预检失败 → 抛 ``ValueError``，
        整体拒绝销毁（决策 #6 交易中互斥）。

        Returns:
            ``{revoked_leases, cancelled_listings, cleared_copies}``。
        """
        # ---- 预检：收集待清理项 ----
        to_revoke = []
        if lease_manager is not None:
            for rec in lease_manager.list_active():
                if rec.get("res") == ref:
                    to_revoke.append(rec["id"])

        to_cancel = []
        if platform is not None:
            for lid, listing in list(platform.listings.items()):
                if listing.data_ref != ref:
                    continue
                if listing.status != "open":
                    # 交易进行中（已撮合/已成交），不可安全下架 → 交易中互斥
                    raise ValueError(
                        f"数据 {ref[:16]}… 存在交易中挂牌（{listing.status}），"
                        "禁止销毁（交易中互斥守卫）"
                    )
                to_cancel.append(lid)

        # ---- 执行 ----
        for cred_id in to_revoke:
            lease_manager.revoke(cred_id)
        for lid in to_cancel:
            platform.cancel_listing(lid)
        cleared = False
        if broker is not None and ref in broker._prepared:
            del broker._prepared[ref]
            cleared = True

        return {
            "revoked_leases": to_revoke,
            "cancelled_listings": to_cancel,
            "cleared_copies": cleared,
        }

    # ------------------------------------------------------------------
    # 端到端遗忘（决策 #1/#5/#7/#10/#12）
    # ------------------------------------------------------------------
    def obliterate(self, ref: str, *, reason: str = "",
                   authorized: bool = False, lease_manager=None,
                   broker=None, platform=None) -> Dict[str, Any]:
        """端到端不可逆遗忘：清理依赖 → 分流销毁。

        按当前状态分流：
            - ``archived``：销毁归档包（连同本地/网络冷存储一起，决策 #12）。
            - 其余（active/cold）：覆写销毁密文（3 次覆写 + 网络侧同步）。

        联邦模型**不纳入遗忘对象**（决策 #10）：撤销 lease 即退出聚合。

        Returns:
            ``{ref, dependencies, destroyed, tombstone}``。
        """
        if not authorized:
            raise PermissionError(
                "不可逆遗忘须显式授权（authorized=True，二次确认后）"
            )

        # 1. 前置依赖清理（决策 #7，交易中互斥在此拦截）
        deps = self.purge_dependencies(
            ref, lease_manager=lease_manager, broker=broker, platform=platform,
        )

        # 2. 分流销毁：archived 走归档包销毁，其余走密文覆写销毁
        #    （数据不存在时 Shredder 抛 KeyError，已销毁为终态）
        stage = self._stage.get(ref)
        if stage == STAGE_ARCHIVED:
            result = self._archive.destroy_archive(
                ref, reason=reason, authorized=True,
            )
        else:
            result = self._shredder.destroy(ref, reason=reason, authorized=True)

        return {
            "ref": ref,
            "dependencies": deps,
            "destroyed": result.get("destroyed", True),
            "tombstone": result.get("tombstone"),
        }
