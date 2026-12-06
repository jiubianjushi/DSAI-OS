#!/usr/bin/env python3
"""
DSAI-OS 自愈期 — 同步失败自恢复（决策 #3 落地）

对齐已拍板决策 #3：指数退避重试 5 次 + 分块断点续传 + 版本向量冲突 + 回滚快照。

- **指数退避重试**：远端操作（put/get/list/delete）失败时按 ``base * 2^n``
  退避自动重试，最多 ``MAX_RETRIES``（5）次；``sleep_fn`` 可注入便于测试。
- **分块断点续传**：大对象拆成定长块 ``{key}.partNNNNNN`` 传输，每块独立键，
  已完整块跳过；中断后只补缺失块，不重传已完成部分。
- **版本向量冲突检测**：manifest 携带版本向量（``device_id → counter``），
  检测多设备并发写入。push 前判定 ``ok / stale / conflict``，非 ``ok`` 时
  **不自动覆盖**（高风险，须用户先 pull 或授权合并）。
- **回滚快照**：push 前快照远端清单密文，传输失败时回滚清单到快照状态，
  避免「清单已半更新 / 密文缺失」的中间态。

留痕：同步自恢复属低风险预授权（自动重试 / 断点续传），冲突检测与回滚为
审计事件，一并写入 ``selfheal_log``（复用自愈引擎的留痕体系，规则 ID
``sync-conflict`` / ``sync-rollback``）。

全部「长」在 :class:`~dsai.core.sync.NetworkSync` 之上——复用其清单加密 /
解密与 ``data_key`` 逻辑，仅增强传输健壮性与一致性检测，不改动其语义。
"""

import json
import math
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

from dsai.core.self_heal import RISK_LOW, RISK_HIGH
from dsai.core.sync import NetworkSync, MANIFEST_KEY
from dsai.core.vault import DataVault

# 决策 #3 参数
MAX_RETRIES = 5                # 指数退避最大重试次数
BASE_BACKOFF = 0.05            # 退避基数（秒），第 n 次失败后 sleep base * 2^n
CHUNK_SIZE = 256 * 1024        # 分块断点续传块大小

# selfheal_log 复用规则 ID
RULE_SYNC_CONFLICT = "sync-conflict"
RULE_SYNC_ROLLBACK = "sync-rollback"
RULE_SYNC_PRUNE = "sync-prune"


# ----------------------------------------------------------------------
# 指数退避重试（决策 #3 之一）
# ----------------------------------------------------------------------
def retry_with_backoff(fn, max_retries: int = MAX_RETRIES,
                       base: float = BASE_BACKOFF,
                       sleep_fn: Optional[Callable[[float], None]] = None):
    """失败后按指数退避重试，最多 ``max_retries`` 次（共 ``max_retries+1`` 次尝试）。

    第 ``n`` 次失败（从 0 起）后 sleep ``base * 2**n``；重试耗尽仍失败则抛出
    最后一次异常。``sleep_fn`` 可注入（测试传 ``lambda s: None`` 避免等待）。
    """
    if sleep_fn is None:
        sleep_fn = time.sleep
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception:
            if attempt == max_retries:
                raise
            sleep_fn(base * (2 ** attempt))


# ----------------------------------------------------------------------
# 版本向量（决策 #3 之三：多设备并发冲突检测）
# ----------------------------------------------------------------------
def _vv_dominates(a: Dict[str, int], b: Dict[str, int]) -> bool:
    """``a`` 是否支配 ``b``：a 每个 counter >= b，且至少一个严格 >。"""
    keys = set(a) | set(b)
    greater = False
    for k in keys:
        av = a.get(k, 0)
        bv = b.get(k, 0)
        if av < bv:
            return False
        if av > bv:
            greater = True
    return greater


def _vv_merge(a: Dict[str, int], b: Dict[str, int]) -> Dict[str, int]:
    """版本向量逐项取 max（表示「已看到双方全部状态」）。"""
    keys = set(a) | set(b)
    return {k: max(a.get(k, 0), b.get(k, 0)) for k in keys}


def vv_status(local: Dict[str, int], remote: Dict[str, int]) -> str:
    """版本向量关系判定：``ok`` / ``stale`` / ``conflict``。

    - ``ok``：本地支配远端（或相等），可安全 push。
    - ``stale``：远端支配本地，本地落后（push 会覆盖远端更新，应先 pull）。
    - ``conflict``：互相不支配，并发写入（须用户授权合并）。
    """
    if local == remote:
        return "ok"
    if _vv_dominates(local, remote):
        return "ok"
    if _vv_dominates(remote, local):
        return "stale"
    return "conflict"


# ----------------------------------------------------------------------
# 分块断点续传（决策 #3 之二）
# ----------------------------------------------------------------------
class ChunkedStore:
    """把单个逻辑对象分块存到远端，支持断点续传。

    一个对象 ``key`` 落为 ``{key}.meta``（记录块数与总长）+ 若干
    ``{key}.partNNNNNN``。上传时逐块「已存在且内容一致则跳过」，中断后
    只补缺失块；下载时逐块拉取并拼接。
    """

    def __init__(self, remote, chunk_size: int = CHUNK_SIZE,
                 sleep_fn: Optional[Callable[[float], None]] = None,
                 max_retries: int = MAX_RETRIES, base: float = BASE_BACKOFF):
        self.remote = remote
        self.chunk_size = chunk_size
        self.sleep_fn = sleep_fn
        self.max_retries = max_retries
        self.base = base

    def _retry(self, fn):
        return retry_with_backoff(fn, max_retries=self.max_retries,
                                  base=self.base, sleep_fn=self.sleep_fn)

    @staticmethod
    def _meta_key(key: str) -> str:
        return f"{key}.meta"

    @staticmethod
    def _chunk_key(key: str, i: int) -> str:
        return f"{key}.part{i:06d}"

    def upload(self, key: str, data: bytes) -> None:
        """分块上传，已完整块跳过（断点续传）。"""
        n = math.ceil(len(data) / self.chunk_size) if data else 0
        for i in range(n):
            start = i * self.chunk_size
            chunk = data[start:start + self.chunk_size]
            ckey = self._chunk_key(key, i)
            existing = self._retry(lambda: self.remote.get(ckey))
            if existing == chunk:
                continue  # 断点续传：已完整块跳过
            self._retry(lambda: self.remote.put(ckey, chunk))

        # 清理多余块（对象变小后的残留）
        existing_parts = self._retry(
            lambda: self.remote.list_keys(f"{key}.part"))
        for extra in existing_parts:
            try:
                idx = int(extra.rsplit("part", 1)[1])
            except (ValueError, IndexError):
                continue
            if idx >= n:
                self._retry(lambda: self.remote.delete(extra))

        meta = json.dumps({"chunks": n, "size": len(data)}).encode("utf-8")
        self._retry(lambda: self.remote.put(self._meta_key(key), meta))

    def download(self, key: str) -> Optional[bytes]:
        """分块下载并拼接；对象不存在返回 ``None``。"""
        meta_raw = self._retry(lambda: self.remote.get(self._meta_key(key)))
        if meta_raw is None:
            return None
        meta = json.loads(meta_raw.decode("utf-8"))
        parts = []
        for i in range(meta["chunks"]):
            chunk = self._retry(lambda: self.remote.get(self._chunk_key(key, i)))
            if chunk is None:
                raise RuntimeError(f"远端分块缺失: {key}.part{i:06d}")
            parts.append(chunk)
        data = b"".join(parts)
        # 完整性校验：拼接后总长须等于 meta 记录的 size（防分块截断/损坏）
        if len(data) != meta.get("size"):
            raise RuntimeError(
                f"分块尺寸不符: {key} 期望 {meta.get('size')} 实际 {len(data)}"
            )
        return data

    def exists(self, key: str) -> bool:
        return self.remote.exists(self._meta_key(key))

    def delete(self, key: str) -> bool:
        """删除对象全部分块与 meta；对象不存在返回 ``False``。"""
        meta_raw = self.remote.get(self._meta_key(key))
        if meta_raw is None:
            return False
        meta = json.loads(meta_raw.decode("utf-8"))
        for i in range(meta["chunks"]):
            self._retry(lambda: self.remote.delete(self._chunk_key(key, i)))
        self._retry(lambda: self.remote.delete(self._meta_key(key)))
        return True


# ----------------------------------------------------------------------
# 带自恢复的同步（决策 #3 组合落地）
# ----------------------------------------------------------------------
class ResilientSync:
    """在 NetworkSync 之上叠加自恢复能力的同步入口。

    组合 NetworkSync（复用清单加解密、``data_key``），叠加：
    - 指数退避重试（所有远端操作）
    - 分块断点续传（ChunkedStore）
    - 版本向量冲突检测（push 前判定，非 ``ok`` 仅报告不覆盖）
    - 回滚快照（push 前快照清单，失败回滚）

    用法：:

        sync = ResilientSync(NetworkSync(vault, remote, master_key))
        r = sync.push_resilient()          # 冲突时返回 {blocked: True, ...}
        new_vault = sync.pull_resilient(path)
        s = sync.status()                  # 含 vv_status / local_vv / remote_vv
    """

    def __init__(self, sync: NetworkSync, device_id: Optional[str] = None,
                 chunk_size: int = CHUNK_SIZE,
                 sleep_fn: Optional[Callable[[float], None]] = None):
        self.sync = sync
        self.vault = sync.vault
        self.remote = sync.remote
        self.master_key = sync.master_key
        self.sleep_fn = sleep_fn
        self.store = ChunkedStore(self.remote, chunk_size=chunk_size,
                                  sleep_fn=sleep_fn)
        self.device_id = device_id or self._load_or_create_device_id()
        self._vv = self._load_vv()
        self._ensure_log_table()

    # ---- 设备标识 + 版本向量持久化 ----
    def _load_or_create_device_id(self) -> str:
        path = self.vault.data_dir / ".sync_device_id"
        if path.is_file():
            return path.read_text().strip()
        did = secrets.token_hex(16)
        path.write_text(did)
        return did

    def _load_vv(self) -> Dict[str, int]:
        path = self.vault.data_dir / ".sync_vv"
        if path.is_file():
            try:
                return json.loads(path.read_text())
            except (ValueError, TypeError):
                return {}
        return {}

    def _save_vv(self) -> None:
        (self.vault.data_dir / ".sync_vv").write_text(json.dumps(self._vv))

    # ---- 留痕（复用 selfheal_log，决策 #5） ----
    def _ensure_log_table(self):
        conn = sqlite3.connect(str(self.vault.db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS selfheal_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT, rule_name TEXT, risk TEXT,
                action_summary TEXT, affected TEXT, before_state TEXT,
                status TEXT DEFAULT 'applied', timestamp TEXT
            )
        """)
        conn.commit()
        conn.close()

    def _record(self, rule_id: str, name: str, risk: str, summary: str,
                affected: Optional[List[str]] = None,
                before_state: Optional[dict] = None) -> int:
        conn = sqlite3.connect(str(self.vault.db_path))
        cur = conn.execute(
            """
            INSERT INTO selfheal_log
            (rule_id, rule_name, risk, action_summary, affected, before_state,
             status, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, 'applied', ?)
            """,
            (
                rule_id, name, risk, summary,
                json.dumps(affected or []),
                json.dumps(before_state) if before_state else None,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        action_id = cur.lastrowid
        conn.commit()
        conn.close()
        return action_id

    # ---- manifest（注入版本向量） ----
    def _build_manifest(self) -> dict:
        manifest = self.sync._build_manifest()
        manifest["vv"] = dict(self._vv)
        manifest["device_id"] = self.device_id
        return manifest

    def _read_manifest_raw(self) -> Optional[bytes]:
        """读远端清单密文（分块优先，回退整块以兼容旧 NetworkSync 写入）。"""
        raw = self.store.download(MANIFEST_KEY)
        if raw is None:
            raw = self.remote.get(MANIFEST_KEY)
        return raw

    def _remote_manifest(self) -> Optional[dict]:
        raw = self._read_manifest_raw()
        if raw is None:
            return None
        return self.sync._decrypt_manifest(raw)

    def _remote_vv(self) -> Dict[str, int]:
        m = self._remote_manifest()
        return (m or {}).get("vv", {})

    # ---- push：自恢复增量同步 ----
    def push_resilient(self, allow_prune: bool = False,
                       prune_refs=None) -> dict:
        """带自恢复的增量同步。

        流程：版本向量冲突检测 → 合并远端版本向量 → 回滚快照 → 分块上传
        → 删除（仅 ``allow_prune``）→ 版本向量推进。

        远端存在本地未见的更新（``stale``）或并发冲突（``conflict``）时
        **不自动覆盖**，返回 ``{blocked: True, ...}``（高风险，须用户授权）。

        删除门禁（v0.5.2）：``allow_prune=False`` 时**永不删除远端密文**，
        远端独有的条目只计入 ``pending_prune`` 报告。原因是没有墓碑就无法
        区分「本地删了」与「本地从未有过」，任何推断都可能替用户删掉另一台
        设备唯一的备份。墓碑要到 v0.6.0（F7）才有。
        """
        remote_vv = self._remote_vv()
        status = vv_status(self._vv, remote_vv)
        if status in ("stale", "conflict"):
            behind = self._behind_refs()
            self._record(
                RULE_SYNC_CONFLICT, "同步版本冲突", RISK_HIGH,
                f"push 被阻止（{status}）：本地已落后或与远端并发，须先 sync pull 或授权合并",
                affected=behind,
                before_state={"local_vv": self._vv, "remote_vv": remote_vv},
            )
            return {
                "blocked": True,
                "reason": status,
                "local_vv": dict(self._vv),
                "remote_vv": dict(remote_vv),
                "behind": behind,
                "ahead": self._ahead_refs(),
            }

        # 先把远端版本向量并入本地（逐设备取 max），再推进本设备计数。
        # 否则写回清单时会把其他设备的 counter 抹成旧值，让对端误判为 ok。
        self._vv = _vv_merge(self._vv, remote_vv)
        self._vv[self.device_id] = self._vv.get(self.device_id, 0) + 1

        snapshot = self._read_manifest_raw()
        try:
            result = self._push_impl(allow_prune=allow_prune,
                                     prune_refs=prune_refs)
        except Exception as exc:
            # 回滚本设备版本计数 + 远端清单
            self._vv[self.device_id] = self._vv.get(self.device_id, 0) - 1
            if self._vv[self.device_id] <= 0:
                self._vv.pop(self.device_id, None)
            self._restore_manifest(snapshot)
            self._record(
                RULE_SYNC_ROLLBACK, "同步回滚", RISK_LOW,
                f"push 失败已回滚远端清单: {exc}",
                before_state={"had_snapshot": snapshot is not None},
            )
            raise

        if result.get("pending_prune"):
            self._record(
                RULE_SYNC_PRUNE, "远端独有条目保留", RISK_LOW,
                f"未删除远端独有条目 {len(result['pending_prune'])} 条"
                f"（无法判定是否已删除，需 --prune 显式清理）",
                affected=result["pending_prune"],
            )

        self._save_vv()
        return result

    def _refs(self) -> tuple:
        """(本地 refs, 远端 refs)。"""
        local_refs = {it["ref"] for it in self.sync._build_manifest()["items"]}
        remote_refs = {
            it["ref"] for it in (self._remote_manifest() or {}).get("items", [])
        }
        return local_refs, remote_refs

    def _behind_refs(self) -> List[str]:
        local_refs, remote_refs = self._refs()
        return sorted(remote_refs - local_refs)

    def _ahead_refs(self) -> List[str]:
        local_refs, remote_refs = self._refs()
        return sorted(local_refs - remote_refs)

    def _push_impl(self, allow_prune: bool = False,
                   prune_refs=None) -> dict:
        manifest = self._build_manifest()
        local_refs = {it["ref"] for it in manifest["items"]}
        remote_manifest = self._remote_manifest() or {}
        remote_refs = {it["ref"] for it in remote_manifest.get("items", [])}

        to_upload = sorted(local_refs - remote_refs)
        for ref in to_upload:
            local_path = self.vault.raw_dir / ref[:2] / ref[2:]
            if not local_path.is_file():
                raise RuntimeError(f"local ciphertext missing: {ref}")
            self.store.upload(self.sync._data_key(ref), local_path.read_bytes())

        remote_only = sorted(remote_refs - local_refs)
        prune_set = set(prune_refs or ())
        if allow_prune:
            to_delete = remote_only
        else:
            to_delete = [r for r in remote_only if r in prune_set]
        for ref in to_delete:
            self.store.delete(self.sync._data_key(ref))

        deleted_set = set(to_delete)
        kept = [r for r in remote_only if r not in deleted_set]
        if kept:
            # 只留密文不留索引等于没留：pull 按清单遍历，清单里没有就恢复不回来。
            # 因此把远端独有条目原样并入清单，让远端保持「本地 ∪ 远端」的完整备份。
            keep = set(kept)
            remote_items = {it["ref"]: it for it in remote_manifest.get("items", [])}
            manifest["items"] = list(manifest["items"]) + [
                remote_items[r] for r in kept if r in remote_items
            ]
            remote_emb = {e["ref"]: e for e in remote_manifest.get("embeddings", [])}
            manifest["embeddings"] = list(manifest.get("embeddings", [])) + [
                remote_emb[r] for r in kept if r in remote_emb
            ]
        else:
            keep = set()

        self.store.upload(MANIFEST_KEY, self.sync._encrypt_manifest(manifest))

        return {
            "uploaded": to_upload,
            "deleted": to_delete,
            "pending_prune": kept,
            "kept": sorted(keep),
            "unchanged": sorted((local_refs & remote_refs) | keep),
            "total": len(local_refs),
        }

    def _restore_manifest(self, snapshot: Optional[bytes]) -> None:
        if snapshot is None:
            self.store.delete(MANIFEST_KEY)   # 首次 push 失败：无清单可回滚
        else:
            self.store.upload(MANIFEST_KEY, snapshot)

    # ---- pull：自恢复迁移重建 ----
    def pull_resilient(self, target_data_dir) -> DataVault:
        """带自恢复的迁移重建：分块下载 + 重试，并合并远端版本向量。"""
        manifest = self._remote_manifest()
        if manifest is None:
            raise RuntimeError("remote has no manifest (nothing to pull)")

        target = DataVault(Path(target_data_dir), self.master_key)

        for item in manifest.get("items", []):
            ref = item["ref"]
            local_path = target.raw_dir / ref[:2] / ref[2:]
            if not local_path.is_file():
                ciphertext = self.store.download(self.sync._data_key(ref))
                if ciphertext is None:
                    raise RuntimeError(f"remote ciphertext missing: {ref}")
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_bytes(ciphertext)
            self.sync._insert_item(target, item)

        for emb in manifest.get("embeddings", []):
            self.sync._insert_embedding(target, emb)

        # 目标目录写入稳定 device_id + 合并远端版本向量（重建后自洽：
        # 基于 target 的新同步实例不再是 stale，可直接 push）
        did_path = target.data_dir / ".sync_device_id"
        if not did_path.is_file():
            did_path.write_text(secrets.token_hex(16))
        target_vv_path = target.data_dir / ".sync_vv"
        existing = {}
        if target_vv_path.is_file():
            try:
                existing = json.loads(target_vv_path.read_text())
            except (ValueError, TypeError):
                existing = {}
        remote_vv = manifest.get("vv", {})
        merged_vv = _vv_merge(existing, remote_vv)
        target_vv_path.write_text(json.dumps(merged_vv))

        # 若 target 就是当前实例的 vault 目录，同步内存版本向量，保持实例自洽
        # （否则复用同一实例继续 push 会用过期的 vv，误判 stale/conflict）
        if Path(target_data_dir).resolve() == self.vault.data_dir.resolve():
            self._vv = merged_vv
        return target

    # ---- status：含版本向量状态 ----
    def status(self) -> dict:
        never = set(self.sync.never_refs())
        manifest = self._build_manifest()
        local_refs = {it["ref"] for it in manifest["items"]}
        remote_manifest = self._remote_manifest()
        remote_refs = {
            it["ref"] for it in (remote_manifest or {}).get("items", [])
        }
        remote_vv = (remote_manifest or {}).get("vv", {})
        remote_device = (remote_manifest or {}).get("device_id")
        return {
            # 计数含 never 档（本机确实有这么多条目），但 ahead/behind 不含
            "local_count": len(local_refs) + len(never),
            "remote_count": len(remote_refs),
            "ahead": sorted(local_refs - remote_refs),
            "behind": sorted(remote_refs - local_refs),
            "synced": sorted(local_refs & remote_refs),
            "egress_blocked": sorted(never),
            "remote_has_never": sorted(never & remote_refs),
            "vv_status": vv_status(self._vv, remote_vv),
            "local_vv": dict(self._vv),
            "remote_vv": dict(remote_vv),
            # v0.5.2：设备可辨性——同一 DID 下这是第几台机器在写
            "device_id": self.device_id,
            "remote_device_id": remote_device,
            "same_device": remote_device in (None, self.device_id),
        }
