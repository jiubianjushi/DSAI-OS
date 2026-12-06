#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 网络双活（加密托管 + 合并同步 + 可迁移）

实现「本地 + 网络加密后托管」：数据以密文形态上传到网络存储方，
多设备一致、可迁移。核心不变式：

- **密文出本地**：只上传 ``raw/<ref[:2]>/<ref[2:]>`` 里的密文（AES-GCM 密文）
  与用主密钥加密的清单 ``manifest.enc``，明文与主密钥永不离开本地。
- **网络存储方永不接触主密钥或分片**：清单含元数据（schema/分类/tags/PII/
  embedding），一律主密钥加密后才上传；密钥恢复走离线 Shamir 分片。
- **同步是合并，不是镜像**（v0.6.0 F7）：``push`` / ``pull`` 共同调用
  :mod:`dsai.core.sync_merge` 的同一套规则——条目按 ``rev`` → ``updated_at``
  → ``origin_device`` 逐级定胜负，删除只由墓碑证明。两个方向同一份规则，
  两端才不会来回覆盖。
- **删除的唯一权威是墓碑**：「本地没有」不等于「删了」，所以默认永不因
  缺失而删远端；只有 ``rm`` / ``Shredder`` 写的墓碑能让条目消失。
- **并发写由版本向量把关**：多设备写同一身份时，``ResilientSync`` 判定
  ``stale`` / ``conflict`` 即拒绝覆盖并只报告，不替用户做静默取舍。
- **可迁移**：``pull`` 在新设备上重建保险箱（下载密文 + 解密清单 + 重建索引）。
- **never 档不出站**（v0.6.0 M3）：``egress_policy == "never"`` 的条目既不上传
  密文，也不进清单（清单会带文件名/摘要/PII 标记），连墓碑都不出。

审计日志（access_log）属设备本地数据，不参与同步——同步保证「数据」跨设备
一致（前提是各设备先 ``pull`` 追平），审计痕迹保留在各自设备。
"""

import json
import sqlite3
import secrets
from abc import ABC, abstractmethod
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, List, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dsai.core import sync_merge
from dsai.core.vault import DataVault

MANIFEST_KEY = "manifest.enc"
DATA_PREFIX = "data/"
# v2 起清单带 ``rev`` / ``updated_at`` / ``origin_device`` 与 ``tombstones``。
# v1 清单照常可读：缺的字段按 0 / 空串 / 无墓碑处理，等价于「只追加不覆盖」。
MANIFEST_VERSION = 2


# ----------------------------------------------------------------------
# 网络存储方抽象
# ----------------------------------------------------------------------
class RemoteStore(ABC):
    """网络存储方接口：只接触密文，不接触主密钥/分片。

    真实实现可对接对象存储 / WebDAV / 自建服务；本仓库内置
    ``FilesystemRemoteStore``（本地目录模拟远端，离线 / 测试 / 自托管可用）。
    """

    @abstractmethod
    def put(self, key: str, data: bytes) -> None:
        """上传（覆盖写）一个对象。"""

    @abstractmethod
    def get(self, key: str) -> Optional[bytes]:
        """下载对象，不存在返回 None。"""

    @abstractmethod
    def delete(self, key: str) -> bool:
        """删除对象，返回是否真的删除了。"""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """对象是否存在。"""

    @abstractmethod
    def list_keys(self, prefix: str = "") -> List[str]:
        """列出指定前缀下的所有对象键。"""


class FilesystemRemoteStore(RemoteStore):
    """本地目录模拟的「远端」存储（离线可用，也可作为自托管文件同步的抽象）。"""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        root_resolved = self.root.resolve()
        path = (self.root / key).resolve()
        # 防路径穿越
        if not (str(path) == str(root_resolved) or
                str(path).startswith(str(root_resolved) + "/") or
                str(path).startswith(str(root_resolved) + "\\")):
            raise ValueError(f"invalid remote key: {key}")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def get(self, key: str) -> Optional[bytes]:
        path = self._path(key)
        if not path.is_file():
            return None
        return path.read_bytes()

    def delete(self, key: str) -> bool:
        path = self._path(key)
        if path.is_file():
            path.unlink()
            return True
        return False

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list_keys(self, prefix: str = "") -> List[str]:
        result = []
        for p in self.root.rglob("*"):
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                if rel.startswith(prefix):
                    result.append(rel)
        return sorted(result)


# ----------------------------------------------------------------------
# 网络双活同步
# ----------------------------------------------------------------------
class NetworkSync:
    """把本地保险箱的密文增量同步到网络存储方，或从远端重建保险箱。"""

    def __init__(self, vault: DataVault, remote: RemoteStore, master_key: bytes):
        self.vault = vault
        self.remote = remote
        self.master_key = master_key

    # ---- 本地 / 远端状态 ----
    def _local_items(self) -> Dict[str, dict]:
        return {it["ref"]: it for it in self.vault.query()}

    def _local_tombs(self) -> Dict[str, dict]:
        return self.vault.list_tombstones()

    @staticmethod
    def _never_of(vault: DataVault) -> set:
        return {
            it["ref"] for it in vault.query()
            if (it.get("egress_policy") or "gated") == "never"
        }

    def never_refs(self) -> List[str]:
        """本地 ``never`` 档条目（不上传、不导出）。

        查询用的是全量 ``vault.query()``——清单构建已经把 never 滤掉了，
        这里必须自己看原始表，否则永远拿不到「被挡住的是哪些」。
        """
        return sorted(self._never_of(self.vault))

    @staticmethod
    def _state_from(manifest: Optional[dict]):
        """清单 → ``(items, tombstones)`` 字典；兼容 v1 清单（无墓碑）。"""
        m = manifest or {}
        items = {it["ref"]: it for it in m.get("items", [])}
        tombs = {t["ref"]: t for t in m.get("tombstones", [])}
        return items, tombs

    def _encrypt_manifest(self, manifest: dict) -> bytes:
        aesgcm = AESGCM(self.master_key)
        nonce = secrets.token_bytes(12)
        ciphertext = aesgcm.encrypt(
            nonce, json.dumps(manifest).encode("utf-8"), None
        )
        return nonce + ciphertext

    def _decrypt_manifest(self, data: bytes) -> dict:
        aesgcm = AESGCM(self.master_key)
        nonce, ciphertext = data[:12], data[12:]
        return json.loads(aesgcm.decrypt(nonce, ciphertext, None))

    def _remote_manifest(self) -> Optional[dict]:
        raw = self.remote.get(MANIFEST_KEY)
        if raw is None:
            return None
        return self._decrypt_manifest(raw)

    def _data_key(self, ref: str) -> str:
        return f"{DATA_PREFIX}{ref[:2]}/{ref[2:]}"

    # ---- 合并方案（push / pull / status 共用） ----
    def _plan(self, vault: Optional[DataVault] = None,
              allow_prune: bool = False,
              prune_refs=()) -> dict:
        vault = vault or self.vault
        local_items = {it["ref"]: it for it in vault.query()}
        remote_items, remote_tombs = self._state_from(self._remote_manifest())
        return sync_merge.plan(
            local_items, remote_items, vault.list_tombstones(), remote_tombs,
            never=self._never_of(vault),
            allow_prune=allow_prune, prune_refs=prune_refs,
        )

    def _manifest(self, plan_result: dict) -> dict:
        items = sorted(plan_result["items"].values(), key=lambda d: d["ref"])
        tombs = sorted(plan_result["tombstones"].values(), key=lambda d: d["ref"])
        live = {i["ref"] for i in items}
        embeddings = [
            {"ref": ref, "vector": vec, "dim": len(vec)}
            for ref, vec in self.vault.all_embeddings() if ref in live
        ]
        manifest = {
            "version": MANIFEST_VERSION,
            "created": datetime.now(timezone.utc).isoformat(),
            "items": items,
            "tombstones": tombs,
            "embeddings": embeddings,
        }
        manifest.update(self._manifest_extra())
        return manifest

    def _manifest_extra(self) -> dict:
        """子类（ResilientSync）在这里注入版本向量与设备标识。"""
        return {}

    def _build_manifest(self, include_never: bool = False) -> dict:
        """仅按本地状态出清单（不读远端），供兼容调用与自检使用。"""
        return self._manifest(self._plan())

    # ---- 合并结果的本地落地 ----
    @staticmethod
    def _apply_local(vault: DataVault, plan_result: dict) -> None:
        """把合并结果写回本地库（原样写 rev，绝不 +1）。

        push 也要落地：合并判出「远端版本更新」时，本地不跟着改，就会出现
        「清单是新的、本地是旧的」——下一次 push 再判一次，永远在原地打转。
        """
        for item in plan_result["write_local"]:
            vault.apply_meta(item)
        for ref in plan_result["local_delete"]:
            vault.drop_item(ref)
        for ref in plan_result["tomb_clear"]:
            vault.clear_tombstone(ref)
        for tomb in plan_result["tombstones"].values():
            vault.apply_tombstone(tomb)
        for c in plan_result["conflicts"]:
            vault.record_conflict(c["ref"], c["winner"], c["loser"])

    def _report(self, plan_result: dict) -> dict:
        return {
            "uploaded": plan_result["upload"],
            "deleted": plan_result["remote_delete"],
            "pending_prune": plan_result["pending_prune"],
            "kept": plan_result["kept"],
            "unchanged": plan_result["unchanged"],
            "total": len(plan_result["items"]),
            "egress_blocked": plan_result["egress_blocked"],
            "egress_retracted": plan_result["egress_retracted"],
            "local_deleted": plan_result["local_delete"],
            "resurrected": plan_result["resurrected"],
            "conflicts": plan_result["conflicts"],
            "tombstones": len(plan_result["tombstones"]),
        }

    # ---- push：合并上传 ----
    def push(self, allow_prune: bool = False,
             prune_refs=None) -> dict:
        """增量同步：合并后上传密文，最后写清单。

        ``allow_prune=False``（默认）时**不因「本地没有」删除远端**——没有
        墓碑时无法区分「本地删了」与「本地从未有过」，误删等于替用户销毁
        另一台设备唯一的备份。远端独有条目会并回清单（否则只留密文不留
        索引，``pull`` 恢复不回来），并在 ``pending_prune`` 中报告。

        删除有三条路，都必须显式：
        - 墓碑（``rm`` / ``Shredder`` 写出）：正常路径，跨设备传播删除
        - ``prune_refs={ref, ...}``：只删这几条（消亡期销毁的精确补充）
        - ``allow_prune=True``：按旧行为删掉远端所有本地没有的条目（镜像覆盖）
        """
        plan_result = self._plan(allow_prune=allow_prune,
                                 prune_refs=prune_refs or ())
        return self._execute_push(plan_result, self.remote.put, self.remote.delete)

    def _execute_push(self, plan_result: dict, put, delete) -> dict:
        for ref in plan_result["upload"]:
            local_path = self.vault.raw_dir / ref[:2] / ref[2:]
            if not local_path.is_file():
                raise RuntimeError(f"local ciphertext missing: {ref}")
            put(self._data_key(ref), local_path.read_bytes())
        for ref in plan_result["remote_delete"]:
            delete(self._data_key(ref))

        self._apply_local(self.vault, plan_result)
        put(MANIFEST_KEY, self._encrypt_manifest(self._manifest(plan_result)))
        return self._report(plan_result)

    # ---- status：本地 vs 远端 ----
    def status(self) -> dict:
        """比较本地与远端，返回计数、差异与墓碑/冲突状态。"""
        never = set(self._never_of(self.vault))
        local_items = {it["ref"]: it for it in self.vault.query()}
        remote_items, _ = self._state_from(self._remote_manifest())
        plan_result = self._plan()

        return {
            "local_count": len(local_items),
            "remote_count": len(remote_items),
            "ahead": plan_result["upload"],
            "behind": plan_result["kept"],
            "synced": [r for r in plan_result["items"]
                       if r in local_items and r in remote_items],
            "egress_blocked": sorted(never),
            "remote_has_never": plan_result["egress_retracted"],
            "tombstones": len(plan_result["tombstones"]),
            "conflicts": len(self.vault.list_conflicts()),
        }

    # ---- pull：合并拉取 ----
    def pull(self, target_data_dir, get=None, manifest: Optional[dict] = None) -> DataVault:
        """从远端重建/合并保险箱到 ``target_data_dir``，返回新的 DataVault。

        与 ``push`` 共用同一份合并规则：远端更新的元数据覆盖本地，本地
        更新的保留，墓碑落地为本地移除。密文在本机用主密钥解密，网络
        存储方全程只见密文。

        ``manifest`` 可由调用方传入（``ResilientSync`` 的清单走分块存储，
        与 ``remote.get(MANIFEST_KEY)`` 不是同一份）。
        """
        if manifest is None:
            manifest = self._remote_manifest()
        if manifest is None:
            raise RuntimeError("remote has no manifest (nothing to pull)")

        target = DataVault(Path(target_data_dir), self.master_key)
        fetch = get or self.remote.get
        remote_items, remote_tombs = self._state_from(manifest)
        local_items = {it["ref"]: it for it in target.query()}

        plan_result = sync_merge.plan(
            local_items, remote_items,
            target.list_tombstones(), remote_tombs,
            never=self._never_of(target),
        )

        # 拉取不是「只覆盖已有的」：远端独有的条目在新设备上要真正落库，
        # 否则 pull 完只剩密文文件、库里查不到（M2 之前的老毛病就是这个）。
        writes = {i["ref"]: i for i in plan_result["write_local"]}
        for ref in sorted(plan_result["items"]):
            if ref not in local_items:
                writes[ref] = plan_result["items"][ref]
            local_path = target.raw_dir / ref[:2] / ref[2:]
            if local_path.is_file():
                continue
            ciphertext = fetch(self._data_key(ref))
            if ciphertext is None:
                raise RuntimeError(f"remote ciphertext missing: {ref}")
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(ciphertext)

        plan_result["write_local"] = [writes[k] for k in sorted(writes)]
        self._apply_local(target, plan_result)
        for emb in manifest.get("embeddings", []):
            if emb["ref"] in plan_result["items"]:
                self._insert_embedding(target, emb)
        return target

    @staticmethod
    def _insert_item(vault: DataVault, item: dict) -> None:
        """写一条清单条目（含 name/mime/path 与版本三列）。

        M2 加了 ``name``/``mime``/``path`` 之后这里曾漏写，导致「拉回来的
        文件没有名字、路径全在根」——内容没丢所以测试没喊，但虚拟目录
        在另一台机器上等于不存在。合并落地统一走 ``apply_meta``，不再
        各自拼 SQL。
        """
        vault.apply_meta(item)

    @staticmethod
    def _insert_embedding(vault: DataVault, emb: dict) -> None:
        conn = sqlite3.connect(str(vault.db_path))
        vector = emb["vector"]
        conn.execute(
            "INSERT OR REPLACE INTO embeddings (ref, vector, dim) VALUES (?, ?, ?)",
            (emb["ref"], json.dumps(vector), emb.get("dim", len(vector))),
        )
        conn.commit()
        conn.close()
