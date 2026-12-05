#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 网络双活（加密托管 + 增量同步 + 可迁移）

实现「本地 + 网络加密后托管」：数据以密文形态上传到网络存储方，
多设备一致、可迁移。核心不变式：

- **密文出本地**：只上传 ``raw/<ref[:2]>/<ref[2:]>`` 里的密文（AES-GCM 密文）
  与用主密钥加密的清单 ``manifest.enc``，明文与主密钥永不离开本地。
- **网络存储方永不接触主密钥或分片**：清单含元数据（schema/分类/tags/PII/
  embedding），一律主密钥加密后才上传；密钥恢复走离线 Shamir 分片。
- **增量同步**：``push`` 只上传远端缺失的密文，删除远端多出的条目。
- **可迁移**：``pull`` 在新设备上重建保险箱（下载密文 + 解密清单 + 重建索引）。

审计日志（access_log）属设备本地数据，不参与同步——同步保证「数据」跨设备
一致，审计痕迹保留在各自设备。
"""

import json
import sqlite3
import secrets
from abc import ABC, abstractmethod
from pathlib import Path
from datetime import datetime, timezone
from typing import List, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dsai.core.vault import DataVault

MANIFEST_KEY = "manifest.enc"
DATA_PREFIX = "data/"
MANIFEST_VERSION = 1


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

    # ---- 清单（用主密钥加密） ----
    def _build_manifest(self) -> dict:
        items = []
        for it in self.vault.query():
            items.append({
                "ref": it["ref"],
                "schema": it["schema"],
                "size": it["size"],
                "classification": it["classification"],
                "created": it["created"],
                "tags": it.get("tags", []),
                "summary": it.get("summary", ""),
                "fingerprint": it.get("fingerprint"),
                "pii": it.get("pii", []),
            })
        embeddings = [
            {"ref": ref, "vector": vec, "dim": len(vec)}
            for ref, vec in self.vault.all_embeddings()
        ]
        return {
            "version": MANIFEST_VERSION,
            "created": datetime.now(timezone.utc).isoformat(),
            "items": items,
            "embeddings": embeddings,
        }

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

    # ---- push：增量上传密文 ----
    def push(self) -> dict:
        """增量同步：只上传远端缺失的密文，删除远端多出的条目，最后写清单。

        返回 ``{uploaded, deleted, unchanged, total}``。
        """
        manifest = self._build_manifest()
        local_refs = {it["ref"] for it in manifest["items"]}

        remote_manifest = self._remote_manifest()
        remote_refs = {
            it["ref"] for it in (remote_manifest or {}).get("items", [])
        }

        to_upload = sorted(local_refs - remote_refs)
        for ref in to_upload:
            local_path = self.vault.raw_dir / ref[:2] / ref[2:]
            if not local_path.is_file():
                raise RuntimeError(f"local ciphertext missing: {ref}")
            self.remote.put(self._data_key(ref), local_path.read_bytes())

        to_delete = sorted(remote_refs - local_refs)
        for ref in to_delete:
            self.remote.delete(self._data_key(ref))

        self.remote.put(MANIFEST_KEY, self._encrypt_manifest(manifest))

        return {
            "uploaded": to_upload,
            "deleted": to_delete,
            "unchanged": sorted(local_refs & remote_refs),
            "total": len(local_refs),
        }

    # ---- status：本地 vs 远端 ----
    def status(self) -> dict:
        """比较本地与远端，返回 ``{local_count, remote_count, ahead, behind, synced}``。"""
        manifest = self._build_manifest()
        local_refs = {it["ref"] for it in manifest["items"]}

        remote_manifest = self._remote_manifest()
        remote_refs = {
            it["ref"] for it in (remote_manifest or {}).get("items", [])
        }

        return {
            "local_count": len(local_refs),
            "remote_count": len(remote_refs),
            "ahead": sorted(local_refs - remote_refs),
            "behind": sorted(remote_refs - local_refs),
            "synced": sorted(local_refs & remote_refs),
        }

    # ---- pull：新设备迁移重建 ----
    def pull(self, target_data_dir) -> DataVault:
        """从远端重建保险箱到 ``target_data_dir``，返回新的 DataVault。

        下载密文（缺失部分）+ 解密清单 → 重建索引。密文在本机用主密钥解密，
        网络存储方全程只见密文。
        """
        manifest = self._remote_manifest()
        if manifest is None:
            raise RuntimeError("remote has no manifest (nothing to pull)")

        target = DataVault(Path(target_data_dir), self.master_key)

        for item in manifest.get("items", []):
            ref = item["ref"]
            local_path = target.raw_dir / ref[:2] / ref[2:]
            if not local_path.is_file():
                ciphertext = self.remote.get(self._data_key(ref))
                if ciphertext is None:
                    raise RuntimeError(f"remote ciphertext missing: {ref}")
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_bytes(ciphertext)
            self._insert_item(target, item)

        for emb in manifest.get("embeddings", []):
            self._insert_embedding(target, emb)

        return target

    @staticmethod
    def _insert_item(vault: DataVault, item: dict) -> None:
        conn = sqlite3.connect(str(vault.db_path))
        conn.execute(
            """
            INSERT OR REPLACE INTO items
            (ref, schema, size, classification, created, tags, summary, fingerprint, pii)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["ref"], item["schema"], item["size"], item["classification"],
                item["created"], json.dumps(item.get("tags", [])),
                item.get("summary", ""), item.get("fingerprint"),
                json.dumps(item.get("pii", [])),
            ),
        )
        conn.commit()
        conn.close()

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
