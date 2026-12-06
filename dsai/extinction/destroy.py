#!/usr/bin/env python3
"""
DSAI-OS 消亡期 — 不可逆销毁（Shredder）+ 删除审计 tombstone

实现消亡期核心（决策 #1 / #4 / #5 / #11）：

- **不可逆销毁**：复用 ``DataVault.delete`` 的 3 次覆写（本地密文彻底清除），
  销毁前抓取「内容指纹 + 元数据」写入 tombstone（决策 #4：留指纹不存原文）。
- **删除审计 tombstone**（决策 #11）：``ref | fingerprint | schema | size |
  classification | reason | deleted_at``——可证明「删了那条」，又不构成明文留存。
- **网络侧同步销毁**：销毁后 ``push``，远端多出的密文被同步清除
  （决策「网络侧密文同步销毁」）。
- **授权守卫**（决策 #5）：``destroy`` 须 ``authorized=True``（高风险 + 二次确认）。

核心不变式：被删数据不可恢复；但「删除这一行为及对象」以指纹形式留痕可查。
"""

import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from dsai.core.sync import NetworkSync


def ensure_tombstone_table(vault) -> None:
    """建 tombstone 表（删除审计留痕，不存原文）。"""
    conn = sqlite3.connect(str(vault.db_path))
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tombstone (
                ref TEXT PRIMARY KEY,
                fingerprint TEXT,
                schema TEXT,
                size INTEGER,
                classification TEXT,
                reason TEXT,
                deleted_at TEXT
            )
        """)
        conn.commit()
    finally:
        conn.close()


class Shredder:
    """不可逆销毁器：tombstone 审计 → 覆写删除 → 网络侧同步销毁。

    Args:
        vault: DataVault（提供 delete 原语与索引）。
        remote: 可选，网络存储方（RemoteStore）。提供则销毁后 push，
            同步清除远端密文。
        master_key: 可选，与 remote 配套（NetworkSync 需要主密钥）。
    """

    def __init__(self, vault, remote=None, master_key=None):
        self.vault = vault
        ensure_tombstone_table(vault)
        self._sync = None
        if remote is not None:
            if master_key is None:
                raise ValueError("提供 remote 时须同时提供 master_key")
            self._sync = NetworkSync(vault, remote, master_key)

    # ------------------------------------------------------------------
    # 元数据/指纹抓取（销毁前，不存原文）
    # ------------------------------------------------------------------
    def _snapshot(self, ref: str) -> Optional[Dict[str, Any]]:
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            row = conn.execute(
                """
                SELECT ref, fingerprint, schema, size, classification
                FROM items WHERE ref = ?
                """,
                (ref,),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return {
            "ref": row[0],
            "fingerprint": row[1],
            "schema": row[2],
            "size": row[3],
            "classification": row[4],
        }

    # ------------------------------------------------------------------
    # 不可逆销毁
    # ------------------------------------------------------------------
    def destroy(self, ref: str, *, reason: str = "",
                authorized: bool = False) -> Dict[str, Any]:
        """不可逆销毁：tombstone → 覆写删除 → 网络侧同步销毁。

        决策 #5：不可逆销毁是最高风险操作，须 ``authorized=True``
        （由 CLI 层完成二次确认后传入）。返回审计信息。

        Raises:
            PermissionError: 未授权。
            KeyError: 数据不存在。
            RuntimeError: 删除失败（tombstone 已回滚，不留「没删却留痕」）。
        """
        if not authorized:
            raise PermissionError(
                "不可逆销毁须显式授权（authorized=True，二次确认后）"
            )
        snap = self._snapshot(ref)
        if snap is None:
            raise KeyError(f"数据不存在: {ref}")

        # 1. 写入 tombstone（删除前，不存原文）
        self._record_tombstone(snap, reason)
        # 1b. 同步墓碑（v0.6.0 F7）：这是「跨设备删除」的唯一权威。必须在
        # 删行之前写，才能拿到条目最后一版 rev——删除是比任何编辑都新的一次
        # 修改；rev 落后于对端编辑，删掉的东西会在下一次同步里复活。
        self.vault.record_tombstone(ref, reason=reason)

        # 2. 覆写删除（复用 DataVault.delete 的 3 次覆写）
        ok = self.vault.delete(ref, reason=reason)
        if not ok:
            # tombstone 已写但删除失败——回滚，避免「没删却留痕」
            self._remove_tombstone(ref)
            self.vault.clear_tombstone(ref)
            raise RuntimeError(f"删除失败（密文不存在）: {ref}")

        # 3. 网络侧同步销毁（只销毁这一条，不连带清掉其他设备的远端条目）
        sync_info = None
        if self._sync is not None:
            sync_info = self._sync.push(prune_refs={ref})

        return {"ref": ref, "tombstone": snap, "synced": sync_info}

    # ------------------------------------------------------------------
    # tombstone 落库 / 查询
    # ------------------------------------------------------------------
    def _record_tombstone(self, snap: Dict[str, Any], reason: str) -> None:
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO tombstone
                (ref, fingerprint, schema, size, classification, reason, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap["ref"], snap["fingerprint"], snap["schema"],
                    snap["size"], snap["classification"], reason,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _remove_tombstone(self, ref: str) -> None:
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute("DELETE FROM tombstone WHERE ref = ?", (ref,))
            conn.commit()
        finally:
            conn.close()

    def tombstones(self, limit: int = 50) -> List[Dict[str, Any]]:
        """查看删除审计（指纹 + 元数据，不含原文）。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            rows = conn.execute(
                """
                SELECT ref, fingerprint, schema, size, classification,
                       reason, deleted_at
                FROM tombstone ORDER BY deleted_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return [
            {
                "ref": r[0],
                "fingerprint": r[1],
                "schema": r[2],
                "size": r[3],
                "classification": r[4],
                "reason": r[5],
                "deleted_at": r[6],
            }
            for r in rows
        ]
