"""DSAI-OS 消亡期 — 状态机 + 不可逆销毁 测试"""

import os
import sqlite3

import pytest

from dsai.core.vault import DataVault
from dsai.core.sync import NetworkSync, FilesystemRemoteStore
from dsai.extinction import (
    LifecycleStage,
    Shredder,
    STAGE_ACTIVE,
    STAGE_COLD,
    STAGE_ARCHIVED,
    STAGE_DESTROYED,
    COLD_THRESHOLD_DAYS,
)


@pytest.fixture
def mk():
    return os.urandom(32)


@pytest.fixture
def vault(tmp_path, mk):
    return DataVault(tmp_path / "vault", mk)


def _put(vault, schema="note", data=b"hello", days_ago=None):
    """放入数据；如需模拟「N 天前访问」，直接把 last_access 回拨。"""
    ref = vault.put(schema, data)
    if days_ago is not None:
        conn = sqlite3.connect(str(vault.db_path))
        conn.execute(
            "UPDATE items SET last_access = datetime('now', ?) WHERE ref = ?",
            (f"-{days_ago} days", ref),
        )
        conn.commit()
        conn.close()
    return ref


# ----------------------------------------------------------------------
# 状态机
# ----------------------------------------------------------------------
class TestLifecycleStage:
    def test_default_stage_active(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        assert ls.get(ref) == STAGE_ACTIVE

    def test_legal_transitions(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        assert ls.transition(ref, STAGE_COLD) == STAGE_COLD
        assert ls.transition(ref, STAGE_ARCHIVED, authorized=True) == STAGE_ARCHIVED
        assert ls.transition(ref, STAGE_ACTIVE, authorized=True) == STAGE_ACTIVE  # 恢复
        assert ls.transition(ref, STAGE_DESTROYED, authorized=True) == STAGE_DESTROYED

    def test_destroyed_is_terminal(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        ls.transition(ref, STAGE_DESTROYED, authorized=True)
        with pytest.raises(ValueError, match="非法迁移"):
            ls.transition(ref, STAGE_COLD, authorized=True)

    def test_illegal_transition_raises(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        with pytest.raises(ValueError, match="非法迁移"):
            ls.transition(ref, STAGE_ACTIVE)  # active → active 无此边

    def test_archived_requires_authorization(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        with pytest.raises(PermissionError):
            ls.transition(ref, STAGE_ARCHIVED)  # 未授权
        # 授权后成功
        assert ls.transition(ref, STAGE_ARCHIVED, authorized=True) == STAGE_ARCHIVED

    def test_destroyed_requires_authorization(self, vault):
        ref = _put(vault)
        ls = LifecycleStage(vault)
        with pytest.raises(PermissionError):
            ls.transition(ref, STAGE_DESTROYED)

    def test_guard_blocks_transition(self, vault):
        ref = _put(vault)
        # 注入「交易中」守卫：该 ref 有活跃 lease，禁止进入消亡
        def trading_guard(r):
            if r == ref:
                return False, "存在活跃 lease，禁止进入消亡"
            return True, ""

        ls = LifecycleStage(vault, guards=[trading_guard])
        ok, reason = ls.can_transition(ref, STAGE_COLD)
        assert ok is False
        assert "活跃 lease" in reason
        with pytest.raises(ValueError, match="活跃 lease"):
            ls.transition(ref, STAGE_COLD)

    def test_guard_allows_when_no_conflict(self, vault):
        ref = _put(vault)

        def trading_guard(r):
            return True, ""

        ls = LifecycleStage(vault, guards=[trading_guard])
        assert ls.transition(ref, STAGE_COLD) == STAGE_COLD


# ----------------------------------------------------------------------
# 冷数据识别
# ----------------------------------------------------------------------
class TestColdData:
    def test_no_cold_when_recent(self, vault):
        ref = _put(vault, days_ago=1)
        ls = LifecycleStage(vault)
        assert ls.list_cold() == []

    def test_cold_detected_over_threshold(self, vault):
        ref = _put(vault, days_ago=COLD_THRESHOLD_DAYS + 1)
        ls = LifecycleStage(vault)
        cold = ls.list_cold()
        assert len(cold) == 1
        assert cold[0]["ref"] == ref

    def test_cold_uses_created_anchor_when_never_accessed(self, vault):
        # 从未访问（last_access NULL）但创建很久 → 冷
        ref = vault.put("note", b"x")
        conn = sqlite3.connect(str(vault.db_path))
        conn.execute(
            "UPDATE items SET created = datetime('now', ?), last_access = NULL WHERE ref = ?",
            (f"-{COLD_THRESHOLD_DAYS + 5} days", ref),
        )
        conn.commit()
        conn.close()
        ls = LifecycleStage(vault)
        cold = ls.list_cold()
        assert any(c["ref"] == ref for c in cold)

    def test_scan_returns_stats(self, vault):
        _put(vault, days_ago=COLD_THRESHOLD_DAYS + 2)
        ls = LifecycleStage(vault)
        r = ls.scan()
        assert r["count"] == 1
        assert r["threshold_days"] == COLD_THRESHOLD_DAYS


# ----------------------------------------------------------------------
# 不可逆销毁（Shredder）
# ----------------------------------------------------------------------
class TestShredder:
    def test_destroy_requires_authorization(self, vault):
        ref = _put(vault)
        sh = Shredder(vault)
        with pytest.raises(PermissionError):
            sh.destroy(ref)

    def test_destroy_is_irreversible(self, vault):
        ref = _put(vault)
        sh = Shredder(vault)
        r = sh.destroy(ref, authorized=True, reason="用户请求遗忘")
        assert r["ref"] == ref
        # 数据已不可恢复
        assert vault.get(ref) is None
        assert vault.get_meta(ref) is None
        # 密文文件已删除
        assert not (vault.raw_dir / ref[:2] / ref[2:]).exists()

    def test_tombstone_records_fingerprint_not_plaintext(self, vault):
        ref = vault.put("note", b"secret plaintext payload")
        sh = Shredder(vault)
        sh.destroy(ref, authorized=True, reason="测试")

        tombstones = sh.tombstones()
        assert len(tombstones) == 1
        t = tombstones[0]
        assert t["ref"] == ref
        assert t["reason"] == "测试"
        # 审计留指纹 + 元数据，不存原文
        assert t["fingerprint"] and t["fingerprint"] != "secret plaintext payload"
        assert "secret" not in t["fingerprint"]
        assert "plaintext" not in t["fingerprint"]
        # tombstone 表不含 payload 列
        cols = [r[1] for r in sqlite3.connect(str(vault.db_path))
                .execute("PRAGMA table_info(tombstone)")]
        assert "payload" not in cols
        assert "plaintext" not in cols

    def test_destroy_missing_ref_raises(self, vault):
        sh = Shredder(vault)
        with pytest.raises(KeyError):
            sh.destroy("a" * 64, authorized=True)

    def test_tombstone_no_orphan_on_failed_delete(self, vault):
        ref = vault.put("note", b"x")
        # 删掉密文文件但保留索引 → 覆写删除会失败（孤儿索引）
        (vault.raw_dir / ref[:2] / ref[2:]).unlink()
        sh = Shredder(vault)
        with pytest.raises(RuntimeError):
            sh.destroy(ref, authorized=True)
        # tombstone 已回滚，不留「没删却留痕」
        assert sh.tombstones() == []

    def test_remote_sync_destroys_ciphertext(self, vault, mk, tmp_path):
        remote = FilesystemRemoteStore(tmp_path / "remote")
        sync = NetworkSync(vault, remote, mk)
        ref = _put(vault)
        sync.push()  # 先托管到远端
        assert remote.exists(f"data/{ref[:2]}/{ref[2:]}")

        sh = Shredder(vault, remote=remote, master_key=mk)
        r = sh.destroy(ref, authorized=True)
        # 网络侧密文已同步销毁
        assert not remote.exists(f"data/{ref[:2]}/{ref[2:]}")
        assert r["synced"] is not None

    def test_shredder_requires_master_key_with_remote(self, vault, tmp_path):
        remote = FilesystemRemoteStore(tmp_path / "remote")
        with pytest.raises(ValueError, match="master_key"):
            Shredder(vault, remote=remote)
