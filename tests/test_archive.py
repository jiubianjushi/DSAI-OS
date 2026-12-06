"""DSAI-OS 消亡期 — 冷归档 / 恢复（ColdArchive）测试

覆盖：归档授权守卫 / 密文打包（不存明文）/ 索引保留 + stage=archived /
恢复校验 checksum + 授权 / 销毁归档写 tombstone / 网络冷存储双份。
"""

import json
import os
import sqlite3

import pytest

from dsai.core.vault import DataVault
from dsai.core.sync import FilesystemRemoteStore
from dsai.extinction import ColdArchive, STAGE_ACTIVE, STAGE_ARCHIVED


@pytest.fixture
def mk():
    return os.urandom(32)


@pytest.fixture
def vault(tmp_path, mk):
    return DataVault(tmp_path / "vault", mk)


def _put(vault, schema="note", data=b"archive-me-secret"):
    return vault.put(schema, data)


# ----------------------------------------------------------------------
# 归档
# ----------------------------------------------------------------------
class TestArchive:
    def test_archive_requires_authorization(self, vault):
        ref = _put(vault)
        ca = ColdArchive(vault)
        with pytest.raises(PermissionError):
            ca.archive(ref)

    def test_archive_moves_ciphertext_keeps_index(self, vault):
        ref = _put(vault)
        ca = ColdArchive(vault)
        r = ca.archive(ref, authorized=True)
        assert r["stage"] == STAGE_ARCHIVED
        # 活跃密文已移除，但索引仍在（stage=archived）
        assert not (vault.raw_dir / ref[:2] / ref[2:]).exists()
        assert vault.get_meta(ref) is not None
        # 归档包已落盘
        assert ca.has_archive(ref)
        assert ca.list_archives()[0]["ref"] == ref

    def test_archive_missing_ref_raises(self, vault):
        ca = ColdArchive(vault)
        with pytest.raises(KeyError):
            ca.archive("a" * 64, authorized=True)

    def test_archive_package_has_no_plaintext(self, vault):
        """归档包密文化：不泄露明文与明文元数据。"""
        ref = _put(vault, data=b"TOP-SECRET-PLAINTEXT")
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)

        raw = ca._local_path(ref).read_text(encoding="utf-8")
        # 归档包是 JSON，但内容为密文 + checksum，不含明文
        assert "TOP-SECRET" not in raw
        assert "plaintext" not in raw.lower()
        arc = json.loads(raw)
        assert "ct_b64" in arc and "checksum" in arc


# ----------------------------------------------------------------------
# 恢复
# ----------------------------------------------------------------------
class TestRestore:
    def test_restore_roundtrip(self, vault):
        ref = _put(vault, data=b"roundtrip data")
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)
        assert vault.get(ref) is None  # 归档后活跃数据不可读

        r = ca.restore(ref, authorized=True)
        assert r["stage"] == STAGE_ACTIVE
        assert vault.get(ref) == b"roundtrip data"
        # 恢复后归档包删除（避免重复副本）
        assert not ca.has_archive(ref)

    def test_restore_requires_authorization(self, vault):
        ref = _put(vault)
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)
        with pytest.raises(PermissionError):
            ca.restore(ref)

    def test_restore_missing_archive_raises(self, vault):
        ca = ColdArchive(vault)
        with pytest.raises(KeyError):
            ca.restore("a" * 64, authorized=True)

    def test_restore_rejects_tampered_archive(self, vault):
        """checksum 校验：篡改归档包 → 恢复失败。"""
        ref = _put(vault, data=b"integrity")
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)

        path = ca._local_path(ref)
        arc = json.loads(path.read_text(encoding="utf-8"))
        arc["checksum"] = "0" * 64  # 篡改 checksum
        path.write_text(json.dumps(arc), encoding="utf-8")

        with pytest.raises(ValueError, match="checksum"):
            ca.restore(ref, authorized=True)


# ----------------------------------------------------------------------
# 销毁归档（决策 #12：销毁连同归档包一起）
# ----------------------------------------------------------------------
class TestDestroyArchive:
    def test_destroy_archive_records_tombstone(self, vault):
        ref = _put(vault, data=b"destroy me")
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)

        r = ca.destroy_archive(ref, authorized=True, reason="用户请求")
        assert r["destroyed"] is True
        # 归档包已删，索引已清，数据彻底消失
        assert not ca.has_archive(ref)
        assert vault.get_meta(ref) is None
        # tombstone 留指纹不存原文
        from dsai.extinction.destroy import Shredder
        tombstones = Shredder(vault).tombstones()
        assert any(t["ref"] == ref for t in tombstones)

    def test_destroy_archive_requires_authorization(self, vault):
        ref = _put(vault)
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)
        with pytest.raises(PermissionError):
            ca.destroy_archive(ref)


# ----------------------------------------------------------------------
# 网络冷存储双份（决策 #3）
# ----------------------------------------------------------------------
class TestRemoteColdStorage:
    def test_archive_to_remote(self, vault, tmp_path):
        remote = FilesystemRemoteStore(tmp_path / "cold-remote")
        ca = ColdArchive(vault, remote=remote)
        ref = _put(vault, data=b"remote archive")
        ca.archive(ref, authorized=True)

        # 本地 + 网络双份
        assert ca._local_path(ref).is_file()
        assert remote.exists(f"archive/{ref[:2]}/{ref[2:]}.arc")

        # 从网络恢复（本地归档删掉模拟单点丢失）
        ca._local_path(ref).unlink()
        r = ca.restore(ref, authorized=True)
        assert vault.get(ref) == b"remote archive"
        assert not remote.exists(f"archive/{ref[:2]}/{ref[2:]}.arc")

    def test_destroy_archive_removes_remote_copy(self, vault, tmp_path):
        remote = FilesystemRemoteStore(tmp_path / "cold-remote")
        ca = ColdArchive(vault, remote=remote)
        ref = _put(vault)
        ca.archive(ref, authorized=True)
        ca.destroy_archive(ref, authorized=True)
        assert not remote.exists(f"archive/{ref[:2]}/{ref[2:]}.arc")
