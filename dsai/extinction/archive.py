#!/usr/bin/env python3
"""
DSAI-OS 消亡期 — 冷归档 / 恢复（ColdArchive）

实现消亡期核心（决策 #3 / #12）：

- **冷归档**（决策 #3）：冷数据从活跃保险箱「移出」，打包成归档包
  （AES-256-GCM 加密 + SHA256 checksum），本地冷存储 + 网络冷存储双份。
  归档包内装的是保险箱的**密文**（非明文），即便归档包外流，明文也不泄露。
- **归档可恢复**（决策 #12）：``restore`` 须显式授权，校验 checksum 后解密，
  恢复密文与索引，数据回到 ``active``。
- **销毁连同归档包**（决策 #12）：``destroy_archive`` 删除本地 + 网络冷存储
  的归档包，并写入删除审计 tombstone（指纹留痕，不存原文）。

归档包结构（密文，不含明文元数据）：

    {"version": 1, "checksum": "<sha256(ct)>", "nonce_b64": "...", "ct_b64": "..."}

``ct`` = AESGCM(archive_key, json_payload)，``archive_key = SHA256(master_key + salt)``。
``payload`` = ``{ref, meta, ciphertext_b64, embedding}``——其中 ``ciphertext_b64``
是保险箱原始密文（AES-GCM 密文），归档层再加密一层，双重保护。
"""

import base64
import hashlib
import json
import sqlite3
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dsai.extinction.state import (
    ensure_stage_column,
    STAGE_ACTIVE,
    STAGE_ARCHIVED,
    STAGE_DESTROYED,
)
from dsai.extinction.destroy import ensure_tombstone_table

# 归档密钥派生盐（与主密钥派生，归档包只能用主密钥解密）
_ARCHIVE_SALT = b"dsai-cold-archive-v1"
_ARCHIVE_VERSION = 1
_ARCHIVE_PREFIX = "archive/"


def _archive_key(master_key: bytes) -> bytes:
    """归档密钥 = SHA256(master_key + salt)。"""
    return hashlib.sha256(master_key + _ARCHIVE_SALT).digest()


def _archive_rel_path(ref: str) -> str:
    """归档包在冷存储中的相对路径。"""
    return f"{_ARCHIVE_PREFIX}{ref[:2]}/{ref[2:]}.arc"


def _snapshot_meta(vault, ref: str) -> Optional[Dict[str, Any]]:
    """抓取完整索引行（含 fingerprint，供归档/恢复），不碰明文。"""
    conn = sqlite3.connect(str(vault.db_path))
    try:
        row = conn.execute(
            """
            SELECT ref, schema, size, classification, created, tags,
                   summary, fingerprint, pii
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
        "schema": row[1],
        "size": row[2],
        "classification": row[3],
        "created": row[4],
        "tags": json.loads(row[5]) if row[5] else [],
        "summary": row[6] or "",
        "fingerprint": row[7],
        "pii": json.loads(row[8]) if row[8] else [],
    }


def _delete_item_row(vault, ref: str) -> None:
    conn = sqlite3.connect(str(vault.db_path))
    try:
        conn.execute("DELETE FROM items WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM embeddings WHERE ref = ?", (ref,))
        conn.commit()
    finally:
        conn.close()


class ColdArchive:
    """冷归档器：密文打包归档（本地 + 网络冷存储双份），可恢复、可销毁。

    Args:
        vault: DataVault（提供 raw_dir / db_path / master_key / get_meta）。
        remote: 可选，网络冷存储方（RemoteStore），提供则归档包双份落盘。
    """

    def __init__(self, vault, remote=None):
        self.vault = vault
        self.remote = remote
        ensure_tombstone_table(vault)
        ensure_stage_column(vault)
        self._local_root = Path(vault.data_dir) / "archive"
        self._local_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 归档包读写（本地）
    # ------------------------------------------------------------------
    def _local_path(self, ref: str) -> Path:
        return self._local_root / ref[:2] / (ref[2:] + ".arc")

    def _encrypt_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """把 payload 加密为归档包对象（AES-GCM + checksum）。"""
        key = _archive_key(self.vault.master_key)
        aesgcm = AESGCM(key)
        nonce = secrets.token_bytes(12)
        ct = aesgcm.encrypt(
            nonce, json.dumps(payload).encode("utf-8"), None
        )
        return {
            "version": _ARCHIVE_VERSION,
            "checksum": hashlib.sha256(ct).hexdigest(),
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ct_b64": base64.b64encode(ct).decode("ascii"),
        }

    def _decrypt_payload(self, arc: Dict[str, Any]) -> Dict[str, Any]:
        """校验 checksum 并解密归档包。"""
        if arc.get("version") != _ARCHIVE_VERSION:
            raise ValueError("归档包版本不兼容")
        ct = base64.b64decode(arc["ct_b64"])
        if hashlib.sha256(ct).hexdigest() != arc.get("checksum"):
            raise ValueError("归档包 checksum 校验失败（可能已损坏或被篡改）")
        key = _archive_key(self.vault.master_key)
        nonce = base64.b64decode(arc["nonce_b64"])
        plain = AESGCM(key).decrypt(nonce, ct, None)
        return json.loads(plain)

    def _write(self, ref: str, arc: Dict[str, Any]) -> None:
        path = self._local_path(ref)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(arc, ensure_ascii=False), encoding="utf-8")
        if self.remote is not None:
            self.remote.put(
                _archive_rel_path(ref),
                json.dumps(arc, ensure_ascii=False).encode("utf-8"),
            )

    def _read(self, ref: str) -> Optional[Dict[str, Any]]:
        path = self._local_path(ref)
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        if self.remote is not None:
            raw = self.remote.get(_archive_rel_path(ref))
            if raw is not None:
                return json.loads(raw)
        return None

    def _delete(self, ref: str) -> None:
        path = self._local_path(ref)
        if path.is_file():
            path.unlink()
        if self.remote is not None:
            self.remote.delete(_archive_rel_path(ref))

    # ------------------------------------------------------------------
    # 归档
    # ------------------------------------------------------------------
    def archive(self, ref: str, *, authorized: bool = False) -> Dict[str, Any]:
        """冷归档：密文打包 → 本地 + 网络冷存储 → 移除活跃密文。

        决策 #5/#12：归档属高风险，须 ``authorized=True``。

        Returns:
            ``{ref, checksum, stage, local, remote}``。
        """
        if not authorized:
            raise PermissionError("冷归档须显式授权（authorized=True）")

        meta = _snapshot_meta(self.vault, ref)
        if meta is None:
            raise KeyError(f"数据不存在: {ref}")

        # 密文文件（非明文）
        cipher_path = self.vault.raw_dir / ref[:2] / ref[2:]
        if not cipher_path.is_file():
            raise RuntimeError(f"密文文件缺失: {ref}（无法归档）")
        ciphertext = cipher_path.read_bytes()

        # embedding（可选，一并归档）
        embedding = self.vault.get_embedding(ref)

        payload = {
            "ref": ref,
            "meta": meta,
            "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
            "embedding": embedding,
        }
        arc = self._encrypt_payload(payload)
        self._write(ref, arc)

        # 移除活跃密文（索引保留，stage 置 archived）
        cipher_path.unlink()
        self._set_stage(ref, STAGE_ARCHIVED)

        return {
            "ref": ref,
            "checksum": arc["checksum"],
            "stage": STAGE_ARCHIVED,
            "local": self._local_path(ref).is_file(),
            "remote": self.remote is not None,
        }

    # ------------------------------------------------------------------
    # 恢复
    # ------------------------------------------------------------------
    def restore(self, ref: str, *, authorized: bool = False) -> Dict[str, Any]:
        """从归档恢复：校验 checksum → 解密 → 恢复密文与索引 → 回到 active。

        决策 #12：恢复须授权。恢复后删除归档包（避免重复副本）。
        """
        if not authorized:
            raise PermissionError("归档恢复须显式授权（authorized=True）")

        arc = self._read(ref)
        if arc is None:
            raise KeyError(f"归档包不存在: {ref}")
        payload = self._decrypt_payload(arc)

        meta = payload["meta"]
        ciphertext = base64.b64decode(payload["ciphertext_b64"])

        # 恢复密文文件
        cipher_path = self.vault.raw_dir / ref[:2] / ref[2:]
        cipher_path.parent.mkdir(parents=True, exist_ok=True)
        cipher_path.write_bytes(ciphertext)

        # 恢复索引
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO items
                (ref, schema, size, classification, created, tags, summary,
                 fingerprint, pii)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    meta["ref"], meta["schema"], meta["size"],
                    meta["classification"], meta["created"],
                    json.dumps(meta.get("tags", [])),
                    meta.get("summary", ""), meta.get("fingerprint"),
                    json.dumps(meta.get("pii", [])),
                ),
            )
            if payload.get("embedding") is not None:
                vec = payload["embedding"]
                conn.execute(
                    "INSERT OR REPLACE INTO embeddings (ref, vector, dim) "
                    "VALUES (?, ?, ?)",
                    (meta["ref"], json.dumps(vec), len(vec)),
                )
            conn.commit()
        finally:
            conn.close()

        # 删除归档包（本地 + 网络），回到 active
        self._delete(ref)
        self._set_stage(ref, STAGE_ACTIVE)

        return {"ref": ref, "stage": STAGE_ACTIVE, "restored": True}

    # ------------------------------------------------------------------
    # 销毁归档（决策 #12：销毁连同归档包一起）
    # ------------------------------------------------------------------
    def destroy_archive(self, ref: str, *, reason: str = "",
                        authorized: bool = False) -> Dict[str, Any]:
        """销毁归档包：写 tombstone → 删除本地/网络归档包 → 清除索引。

        归档态数据无活跃密文，销毁即删除归档包（不可逆，连同归档包一起销毁）。
        """
        if not authorized:
            raise PermissionError("归档销毁须显式授权（authorized=True）")

        arc = self._read(ref)
        if arc is None:
            raise KeyError(f"归档包不存在: {ref}")

        meta = _snapshot_meta(self.vault, ref)
        snap = meta or {"ref": ref, "fingerprint": None, "schema": "",
                        "size": 0, "classification": ""}

        # 1. tombstone（指纹留痕，不存原文）
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO tombstone
                (ref, fingerprint, schema, size, classification, reason, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap["ref"], snap.get("fingerprint"), snap.get("schema"),
                    snap.get("size", 0), snap.get("classification"),
                    reason,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 2. 删除归档包（本地 + 网络冷存储）
        self._delete(ref)

        # 3. 清除索引（数据彻底消失）
        _delete_item_row(self.vault, ref)

        return {"ref": ref, "destroyed": True, "tombstone": snap}

    # ------------------------------------------------------------------
    # 查询 / 状态
    # ------------------------------------------------------------------
    def list_archives(self) -> List[Dict[str, Any]]:
        """列出本地冷存储中的归档包（仅 ref + checksum，不触碰内容）。"""
        result = []
        for p in self._local_root.rglob("*.arc"):
            rel = p.relative_to(self._local_root).as_posix()
            ref = rel.replace("/", "").replace(".arc", "")
            try:
                arc = json.loads(p.read_text(encoding="utf-8"))
                result.append({
                    "ref": ref,
                    "checksum": arc.get("checksum"),
                    "path": str(p),
                })
            except (json.JSONDecodeError, OSError):
                continue
        return sorted(result, key=lambda r: r["ref"])

    def has_archive(self, ref: str) -> bool:
        return self._read(ref) is not None

    # ------------------------------------------------------------------
    # 状态迁移（复用 items.stage）
    # ------------------------------------------------------------------
    def _set_stage(self, ref: str, stage: str) -> None:
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            conn.execute(
                "UPDATE items SET stage = ? WHERE ref = ?", (stage, ref)
            )
            conn.commit()
        finally:
            conn.close()
