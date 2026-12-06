"""DSAI-OS 自愈期 — 同步失败自恢复（决策 #3）测试"""

import os
import json
import sqlite3

import pytest

from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.self_heal import SelfHealEngine
from dsai.core.sync import NetworkSync, FilesystemRemoteStore, MANIFEST_KEY
from dsai.core.sync_recovery import (
    ResilientSync,
    ChunkedStore,
    retry_with_backoff,
    vv_status,
    MAX_RETRIES,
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


def _nosleep(_):
    """注入式 sleep：测试免等待。"""


def _sync(vault, remote, mk, device_id=None):
    return ResilientSync(
        NetworkSync(vault, remote, mk), device_id=device_id, sleep_fn=_nosleep
    )


class TestRetryBackoff:
    """指数退避重试"""

    def test_retries_then_succeeds(self):
        calls = {"n": 0}
        sleeps = []

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise OSError("boom")
            return "ok"

        r = retry_with_backoff(flaky, sleep_fn=sleeps.append)
        assert r == "ok"
        assert calls["n"] == 3

    def test_backoff_grows_exponentially(self):
        sleeps = []

        def always_fail():
            raise OSError("boom")

        with pytest.raises(OSError):
            retry_with_backoff(always_fail, sleep_fn=sleeps.append)
        # 首次 + 5 次重试 = 6 次尝试，5 次 sleep
        assert len(sleeps) == MAX_RETRIES
        # 指数退避：base, 2base, 4base, 8base, 16base
        assert sleeps[0] < sleeps[1] < sleeps[2] < sleeps[3] < sleeps[4]
        assert sleeps[1] == pytest.approx(sleeps[0] * 2)
        assert sleeps[2] == pytest.approx(sleeps[0] * 4)

    def test_exhausts_after_max_retries(self):
        calls = {"n": 0}

        def always_fail():
            calls["n"] += 1
            raise OSError("boom")

        with pytest.raises(OSError):
            retry_with_backoff(always_fail, sleep_fn=_nosleep)
        assert calls["n"] == MAX_RETRIES + 1


class TestVersionVector:
    """版本向量冲突检测三态"""

    def test_ok_equal(self):
        assert vv_status({}, {}) == "ok"

    def test_ok_local_ahead(self):
        assert vv_status({"a": 1}, {}) == "ok"
        assert vv_status({"a": 2}, {"a": 1}) == "ok"

    def test_stale_remote_ahead(self):
        assert vv_status({}, {"a": 1}) == "stale"
        assert vv_status({"a": 1}, {"a": 2}) == "stale"

    def test_conflict_concurrent(self):
        assert vv_status({"a": 1}, {"b": 1}) == "conflict"
        # a 在本地领先、b 在远端领先 → 互相不支配
        assert vv_status({"a": 2}, {"a": 1, "b": 1}) == "conflict"


class TestChunkedStore:
    """分块断点续传"""

    def test_roundtrip_multi_chunk(self, remote):
        store = ChunkedStore(remote, chunk_size=4, sleep_fn=_nosleep)
        data = b"0123456789abcdef"  # 16 字节 → 4 块
        store.upload("obj/x", data)
        assert store.download("obj/x") == data
        assert store.exists("obj/x")

    def test_roundtrip_small_single_chunk(self, remote):
        store = ChunkedStore(remote, chunk_size=1024, sleep_fn=_nosleep)
        data = b"hello"
        store.upload("obj/y", data)
        assert store.download("obj/y") == data

    def test_resume_skips_existing_chunks(self, remote):
        """断点续传：已存在的完整块跳过，只补缺失块。"""
        store = ChunkedStore(remote, chunk_size=4, sleep_fn=_nosleep)
        data = b"0123456789abcdef"
        store.upload("obj/z", data)

        # 删除中间一块，模拟中断后部分块缺失
        remote.delete("obj/z.part000001")

        # 重新上传：只补缺失块，其余跳过（验证 put 调用次数）
        put_calls = []

        class CountingRemote(FilesystemRemoteStore):
            def put(self, key, data):
                put_calls.append(key)
                return super().put(key, data)

        counting = CountingRemote(remote.root)
        store2 = ChunkedStore(counting, chunk_size=4, sleep_fn=_nosleep)
        store2.upload("obj/z", data)

        assert store2.download("obj/z") == data
        # 只重传了缺失的 part000001，其余 3 块 + meta 未重传（meta 仍会写）
        put_keys = [k for k in put_calls if k.startswith("obj/z.part")]
        assert put_keys == ["obj/z.part000001"]

    def test_delete_removes_all_chunks(self, remote):
        store = ChunkedStore(remote, chunk_size=4, sleep_fn=_nosleep)
        store.upload("obj/d", b"01234567")  # 2 块
        assert store.exists("obj/d")
        assert store.delete("obj/d") is True
        assert store.download("obj/d") is None
        assert remote.list_keys("obj/d.part") == []
        assert store.delete("obj/d") is False

    def test_download_missing_raises(self, remote):
        store = ChunkedStore(remote, chunk_size=4, sleep_fn=_nosleep)
        assert store.download("nope") is None

    def test_download_size_mismatch_raises(self, remote):
        """拼接后总长与 meta.size 不符 → 抛异常（防分块截断/损坏）。"""
        store = ChunkedStore(remote, chunk_size=4, sleep_fn=_nosleep)
        store.upload("obj/m", b"01234567")  # 8 字节 → 2 块
        meta_key = ChunkedStore._meta_key("obj/m")
        meta = json.loads(remote.get(meta_key).decode())
        meta["size"] = 999  # 篡改尺寸
        remote.put(meta_key, json.dumps(meta).encode())

        with pytest.raises(RuntimeError, match="尺寸不符"):
            store.download("obj/m")


class TestResilientPush:
    """带自恢复的增量同步"""

    def test_push_uploads_and_records_vv(self, vault, remote, mk):
        refs = _fill(vault, 2)
        sync = _sync(vault, remote, mk)
        r = sync.push_resilient()
        assert sorted(r["uploaded"]) == sorted(refs)
        assert r["total"] == 2
        # manifest 携带版本向量，本设备 counter 已 +1
        manifest = sync._remote_manifest()
        assert manifest["vv"][sync.device_id] == 1

    def test_push_incremental(self, vault, remote, mk):
        _fill(vault, 2)
        sync = _sync(vault, remote, mk)
        sync.push_resilient()
        new_ref = UDI(vault).create(UDIPacket(schema="note", payload=b"new"))
        r = sync.push_resilient()
        assert r["uploaded"] == [new_ref]
        assert len(r["unchanged"]) == 2

    def test_push_blocks_on_stale_remote(self, vault, remote, mk, tmp_path):
        """设备 A 推送后，未 pull 的设备 B 直接 push 应被阻止（stale）。"""
        sync_a = _sync(vault, remote, mk)
        _fill(vault, 1)
        sync_a.push_resilient()

        vault_b = DataVault(tmp_path / "b", mk)
        sync_b = _sync(vault_b, remote, mk)
        _fill(vault_b, 1)

        r = sync_b.push_resilient()
        assert r["blocked"] is True
        assert r["reason"] == "stale"
        # 远端未被 B 覆盖：清单仍只有 A 的 1 条
        assert sync_a._remote_manifest()["device_id"] == sync_a.device_id

    def test_push_failure_rolls_back_manifest(self, vault, remote, mk):
        """push 中途失败 → 远端清单回滚到快照，留痕可查。"""
        sync = _sync(vault, remote, mk)
        _fill(vault, 1)
        sync.push_resilient()  # 成功，清单 1 条

        # 本地新增 1 条但删其密文（模拟本地损坏）
        ref2 = UDI(vault).create(UDIPacket(schema="note", payload=b"new"))
        os.remove(vault.raw_dir / ref2[:2] / ref2[2:])

        with pytest.raises(RuntimeError, match="local ciphertext missing"):
            sync.push_resilient()

        # 远端清单已回滚到 1 条
        manifest = sync._remote_manifest()
        assert len(manifest["items"]) == 1
        # 留痕：sync-rollback
        logs = SelfHealEngine(vault).log()
        assert any(l["rule_id"] == "sync-rollback" for l in logs)


class TestResilientPull:
    """带自恢复的迁移重建"""

    def test_pull_restores_and_merges_vv(self, vault, remote, mk, tmp_path):
        refs = _fill(vault, 2)
        sync_a = _sync(vault, remote, mk)
        sync_a.push_resilient()

        # B 设备拉取：数据一致 + 版本向量合并
        b_dir = tmp_path / "b"
        sync_b = _sync(DataVault(b_dir, mk), remote, mk)
        new_vault = sync_b.pull_resilient(b_dir)
        assert new_vault.get(refs[0]) == "内容 0".encode()
        # B 拉取后（基于重建后的 vault）vv 已合并远端，不再是 stale
        sync_b2 = _sync(new_vault, remote, mk)
        assert sync_b2.status()["vv_status"] == "ok"

    def test_pull_empty_remote_raises(self, vault, remote, mk, tmp_path):
        sync = _sync(vault, remote, mk)
        with pytest.raises(RuntimeError, match="no manifest"):
            sync.pull_resilient(tmp_path / "device2")

    def test_pull_into_self_dir_syncs_vv(self, vault, remote, mk):
        """复用同一实例 pull 到自身 data_dir 时，内存版本向量须同步。"""
        _fill(vault, 2)
        sync = _sync(vault, remote, mk)
        sync.push_resilient()  # 远端 vv = {device_id: 1}

        sync.pull_resilient(vault.data_dir)

        assert sync._vv == {sync.device_id: 1}
        assert sync.status()["vv_status"] == "ok"


class TestResilientStatus:
    def test_status_reports_vv(self, vault, remote, mk, tmp_path):
        _fill(vault, 2)
        sync = _sync(vault, remote, mk)
        s = sync.status()
        assert s["local_count"] == 2
        assert s["remote_count"] == 0
        assert len(s["ahead"]) == 2
        assert s["vv_status"] == "ok"

        sync.push_resilient()
        s2 = sync.status()
        assert s2["remote_count"] == 2
        assert s2["ahead"] == [] and s2["behind"] == []


class TestMultiDeviceRoundtrip:
    """多设备一致（沿用成熟期多设备不变量）"""

    def test_roundtrip_multi_device(self, vault, remote, mk, tmp_path):
        refs = _fill(vault, 3)
        sync_a = _sync(vault, remote, mk)
        sync_a.push_resilient()

        # B 设备从零开始：pull 重建到自己的 data_dir，然后新增并推送
        b_dir = tmp_path / "b"
        sync_b = _sync(DataVault(b_dir, mk), remote, mk)
        vault_b = sync_b.pull_resilient(b_dir)
        assert vault_b.stats()["total_items"] == 3

        new_ref = UDI(vault_b).create(UDIPacket(schema="note", payload=b"from B"))
        sync_b2 = _sync(vault_b, remote, mk)
        r = sync_b2.push_resilient()
        assert r["uploaded"] == [new_ref]

        # A 设备拉取应有 4 条
        a2_dir = tmp_path / "a2"
        sync_a2 = _sync(DataVault(a2_dir, mk), remote, mk)
        vault_a2 = sync_a2.pull_resilient(a2_dir)
        assert vault_a2.stats()["total_items"] == 4
