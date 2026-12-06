"""DSAI-OS 成熟期 — 网络双活（加密托管 + 增量同步 + 可迁移）测试"""

import os
import json
import sqlite3

import pytest

from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.sync import (
    NetworkSync,
    FilesystemRemoteStore,
    MANIFEST_KEY,
)


@pytest.fixture
def mk():
    return os.urandom(32)


@pytest.fixture
def vault(tmp_path, mk):
    return DataVault(tmp_path / "local", mk)


@pytest.fixture
def remote(tmp_path):
    return FilesystemRemoteStore(tmp_path / "remote")


def _fill(vault, n=3):
    udi = UDI(vault)
    refs = []
    for i in range(n):
        refs.append(udi.create(UDIPacket(
            schema="note", payload=f"内容 {i}".encode(),
            tags=[f"t{i}"], summary=f"s{i}",
        )))
    return refs


class TestPush:
    """密文托管 + 增量上传"""

    def test_push_uploads_ciphertext_only(self, vault, remote, mk):
        refs = _fill(vault)
        sync = NetworkSync(vault, remote, mk)
        r = sync.push()

        assert sorted(r["uploaded"]) == sorted(refs)
        keys = remote.list_keys()
        assert MANIFEST_KEY in keys
        # 仅密文 + 清单，无其他类型
        assert all(k == MANIFEST_KEY or k.startswith("data/") for k in keys)
        # 密文不含明文
        raw = remote.get(sync._data_key(refs[0]))
        assert b"\xe5\x86\x85\xe5\xae\xb9" not in raw  # "内容" UTF-8

    def test_push_incremental(self, vault, remote, mk):
        refs = _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        new_ref = UDI(vault).create(UDIPacket(schema="note", payload=b"new"))
        r = sync.push()
        assert r["uploaded"] == [new_ref]
        assert len(r["unchanged"]) == 2

    def test_push_keeps_deleted_by_default(self, vault, remote, mk):
        """v0.5.2：默认不删远端，只报告待清理（防止误删对端唯一备份）。"""
        refs = _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        vault.delete(refs[0])
        r = sync.push()
        assert r["deleted"] == []
        assert r["pending_prune"] == [refs[0]]
        assert r["kept"] == [refs[0]]
        assert sync.status()["remote_count"] == 2, "远端备份必须仍在"

    def test_push_removes_deleted_with_prune_refs(self, vault, remote, mk):
        """消亡期销毁：只删指定 ref，不连带清掉其他远端条目。"""
        refs = _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        vault.delete(refs[0])
        r = sync.push(prune_refs={refs[0]})
        assert r["deleted"] == [refs[0]]
        assert r["pending_prune"] == []

    def test_push_allow_prune_mirrors(self, vault, remote, mk):
        """显式镜像覆盖：删掉远端所有本地没有的条目。"""
        refs = _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        vault.delete(refs[0])
        r = sync.push(allow_prune=True)
        assert r["deleted"] == [refs[0]]
        assert sync.status()["remote_count"] == 1


class TestStatus:
    """本地 vs 远端比对"""

    def test_status_synced(self, vault, remote, mk):
        _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()
        s = sync.status()
        assert s["local_count"] == 2
        assert s["remote_count"] == 2
        assert s["ahead"] == [] and s["behind"] == []

    def test_status_ahead(self, vault, remote, mk):
        refs = _fill(vault, 2)
        sync = NetworkSync(vault, remote, mk)
        sync.push()
        UDI(vault).create(UDIPacket(schema="note", payload=b"extra"))
        s = sync.status()
        assert len(s["ahead"]) == 1


class TestPull:
    """新设备迁移重建"""

    def test_pull_restores_data_and_meta(self, vault, remote, mk, tmp_path):
        refs = _fill(vault, 2)
        # 加一条带 PII 的敏感数据
        health_ref = UDI(vault).create(UDIPacket(
            schema="health", payload=b"blood pressure",
            classification="sensitive", pii=["MOBILE"],
        ))
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        new_vault = sync.pull(tmp_path / "device2")
        assert new_vault.get(refs[0]) == "内容 0".encode()
        assert new_vault.get(health_ref) == b"blood pressure"
        meta = new_vault.get_meta(health_ref)
        assert meta["classification"] == "sensitive"
        assert meta["pii"] == ["MOBILE"]

    def test_pull_preserves_fingerprint_for_dedup(self, vault, remote, mk, tmp_path):
        refs = _fill(vault, 1)
        sync = NetworkSync(vault, remote, mk)
        sync.push()

        new_vault = sync.pull(tmp_path / "device2")
        conn = sqlite3.connect(str(new_vault.db_path))
        fp = conn.execute("SELECT fingerprint FROM items WHERE ref = ?", (refs[0],)).fetchone()[0]
        conn.close()
        assert fp is not None

        # 去重连续性：新设备写入相同内容应识别为精确重复
        UDI(new_vault).create(UDIPacket(schema="note", payload="内容 0".encode()))
        dups = new_vault.find_duplicates()
        assert any(d["count"] >= 2 for d in dups["exact"])

    def test_pull_empty_remote_raises(self, vault, remote, mk, tmp_path):
        sync = NetworkSync(vault, remote, mk)
        with pytest.raises(RuntimeError, match="no manifest"):
            sync.pull(tmp_path / "device2")

    def test_roundtrip_multi_device_consistency(self, vault, remote, mk, tmp_path):
        """多设备一致：A 设备推送 → B 设备拉取 → B 再推送，数据一致。"""
        refs = _fill(vault, 3)
        sync_a = NetworkSync(vault, remote, mk)
        sync_a.push()

        vault_b = sync_a.pull(tmp_path / "deviceB")
        assert vault_b.stats()["total_items"] == 3

        # B 设备新增一条并推送
        new_ref = UDI(vault_b).create(UDIPacket(schema="note", payload=b"from B"))
        sync_b = NetworkSync(vault_b, remote, mk)
        r = sync_b.push()
        assert r["uploaded"] == [new_ref]

        # A 设备拉取后应有 4 条
        vault_a2 = sync_b.pull(tmp_path / "deviceA2")
        assert vault_a2.stats()["total_items"] == 4


class TestRemoteStore:
    """FilesystemRemoteStore 基础行为"""

    def test_put_get_exists_delete(self, remote):
        assert remote.put("a/b", b"x") is None
        assert remote.exists("a/b")
        assert remote.get("a/b") == b"x"
        assert remote.delete("a/b") is True
        assert remote.delete("a/b") is False
        assert remote.get("a/b") is None

    def test_list_keys(self, remote):
        remote.put("data/aa/bb", b"1")
        remote.put("manifest.enc", b"2")
        keys = remote.list_keys("data/")
        assert keys == ["data/aa/bb"]
