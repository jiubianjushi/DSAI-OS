"""DSAI-OS 自愈期 — 规则化自主执行引擎 测试"""

import json
import sqlite3
import pytest

from dsai.core.vault import DataVault
from dsai.core.self_heal import (
    SelfHealEngine,
    RISK_LOW,
    RISK_HIGH,
    _CIPHERTEXT_OVERHEAD,
)


@pytest.fixture
def vault(tmp_path):
    return DataVault(tmp_path / "vault", b"0" * 32)


def _put_orphan_ciphertext(vault, ref="a" * 64):
    """在 raw 目录放一个无索引记录的密文文件（模拟 put 中断残留）。"""
    path = vault.raw_dir / ref[:2] / ref[2:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"orphan-ciphertext")
    return path


class TestCheck:
    """存储一致性自检（只读）"""

    def test_healthy_empty_vault(self, vault):
        r = SelfHealEngine(vault).check()
        assert r["healthy"] is True
        assert r["orphan_ciphertext"] == []
        assert r["orphan_index"] == []
        assert r["size_mismatch"] == []

    def test_orphan_ciphertext_detected(self, vault):
        _put_orphan_ciphertext(vault)
        r = SelfHealEngine(vault).check()
        assert r["healthy"] is False
        assert len(r["orphan_ciphertext"]) == 1
        assert r["orphan_ciphertext"][0]["ref"] == "a" * 64

    def test_orphan_index_detected(self, vault):
        ref = vault.put("note", b"hello")
        # 删除密文文件但保留索引 → 孤儿索引（数据损坏）
        (vault.raw_dir / ref[:2] / ref[2:]).unlink()
        r = SelfHealEngine(vault).check()
        assert r["healthy"] is False
        assert len(r["orphan_index"]) == 1
        assert r["orphan_index"][0]["ref"] == ref

    def test_size_mismatch_detected(self, vault):
        ref = vault.put("note", b"hello world")
        path = vault.raw_dir / ref[:2] / ref[2:]
        # 截断密文 → 长度漂移
        path.write_bytes(b"corrupted")
        r = SelfHealEngine(vault).check()
        assert r["healthy"] is False
        assert len(r["size_mismatch"]) == 1
        assert r["size_mismatch"][0]["ref"] == ref


class TestOrphanCiphertextRule:
    """孤儿密文清理（低风险，可回滚）"""

    def test_run_moves_to_trash(self, vault):
        ref = "a" * 64
        path = _put_orphan_ciphertext(vault, ref)
        engine = SelfHealEngine(vault)

        result = engine.run()
        assert len(result["executed"]) == 1
        assert result["executed"][0]["rule_id"] == "orphan-ciphertext-cleanup"
        assert not path.exists()                       # 已移走
        trash = vault.data_dir / ".trash" / ref[:2] / ref[2:]
        assert trash.exists()                          # 移到回收区

    def test_rollback_restores(self, vault):
        ref = "a" * 64
        _put_orphan_ciphertext(vault, ref)
        engine = SelfHealEngine(vault)
        action_id = engine.run()["executed"][0]["action_id"]

        result = engine.rollback(action_id)
        assert "恢复" in result["summary"]
        assert (vault.raw_dir / ref[:2] / ref[2:]).exists()

    def test_rollback_twice_fails(self, vault):
        _put_orphan_ciphertext(vault)
        engine = SelfHealEngine(vault)
        action_id = engine.run()["executed"][0]["action_id"]
        engine.rollback(action_id)
        with pytest.raises(ValueError):
            engine.rollback(action_id)

    def test_rollback_unknown_id(self, vault):
        with pytest.raises(KeyError):
            SelfHealEngine(vault).rollback(99999)


class TestTagNormalizeRule:
    """标签规范化（低风险，可回滚）"""

    def test_normalize_dedup_sort(self, vault):
        ref = vault.put("note", b"hello", tags=["b", "a", "b", "", "a"])
        engine = SelfHealEngine(vault)

        result = engine.run()
        assert any(e["rule_id"] == "tag-normalize" for e in result["executed"])

        conn = sqlite3.connect(str(vault.db_path))
        tags = json.loads(conn.execute(
            "SELECT tags FROM items WHERE ref = ?", (ref,)
        ).fetchone()[0])
        conn.close()
        assert tags == ["a", "b"]                      # 去重 + 去空 + 排序

    def test_rollback_restores_tags(self, vault):
        ref = vault.put("note", b"hello", tags=["b", "a", "b"])
        engine = SelfHealEngine(vault)
        action_id = next(
            e["action_id"] for e in engine.run()["executed"]
            if e["rule_id"] == "tag-normalize"
        )

        engine.rollback(action_id)
        conn = sqlite3.connect(str(vault.db_path))
        tags = json.loads(conn.execute(
            "SELECT tags FROM items WHERE ref = ?", (ref,)
        ).fetchone()[0])
        conn.close()
        assert tags == ["b", "a", "b"]                 # 恢复原始标签


class TestAuditTrail:
    """自愈审计留痕"""

    def test_run_records_action(self, vault):
        _put_orphan_ciphertext(vault)
        engine = SelfHealEngine(vault)
        engine.run()

        logs = engine.log()
        assert len(logs) == 1
        assert logs[0]["rule_id"] == "orphan-ciphertext-cleanup"
        assert logs[0]["status"] == "applied"
        assert logs[0]["risk"] == RISK_LOW

    def test_rollback_updates_status(self, vault):
        _put_orphan_ciphertext(vault)
        engine = SelfHealEngine(vault)
        action_id = engine.run()["executed"][0]["action_id"]
        engine.rollback(action_id)

        logs = engine.log()
        assert logs[0]["status"] == "rolled_back"

    def test_no_issue_no_action(self, vault):
        """无问题时 run 不产生留痕。"""
        engine = SelfHealEngine(vault)
        result = engine.run()
        assert result["executed"] == []
        assert engine.log() == []


class TestAuthBoundary:
    """授权边界不变量（决策 #1：高风险仅报告，不自动修复）"""

    def test_run_only_executes_low_risk(self, vault):
        """run 只执行 low 规则；high（孤儿索引）仅报告、索引保留。"""
        ref = vault.put("note", b"hello")
        (vault.raw_dir / ref[:2] / ref[2:]).unlink()  # 制造孤儿索引（数据损坏）

        result = SelfHealEngine(vault).run()

        # 孤儿索引仅报告，不被自动删除（索引仍在）
        assert result["reported"]["orphan_index"] != []
        assert vault.get_meta(ref) is not None        # 索引未被清除

    def test_check_does_not_modify(self, vault):
        """check 只读，不修改任何数据。"""
        _put_orphan_ciphertext(vault)
        engine = SelfHealEngine(vault)
        engine.check()
        # 孤儿密文仍在（check 不动它）
        assert (vault.raw_dir / ("a" * 64)[:2] / ("a" * 64)[2:]).exists()

    def test_size_mismatch_reported_not_fixed(self, vault):
        """长度漂移仅报告，不自动修复。"""
        ref = vault.put("note", b"hello")
        path = vault.raw_dir / ref[:2] / ref[2:]
        path.write_bytes(b"broken")

        result = SelfHealEngine(vault).run()
        assert result["reported"]["size_mismatch"] != []
        assert path.read_bytes() == b"broken"         # 未被改动


class TestRuleRegistry:
    """规则注册表（决策 #4：内置默认低风险策略）"""

    def test_builtin_rules_reversible(self, vault):
        """内置可执行规则必须可回滚（不可回滚不入规则）。"""
        engine = SelfHealEngine(vault)
        rules = engine.list_rules()
        assert len(rules) >= 2
        for r in rules:
            if r["risk"] == RISK_LOW:
                assert r["reversible"] is True

    def test_list_rules_contains_builtin(self, vault):
        engine = SelfHealEngine(vault)
        ids = {r["rule_id"] for r in engine.list_rules()}
        assert "orphan-ciphertext-cleanup" in ids
        assert "tag-normalize" in ids


class TestHardening:
    """回顾加固：hex 过滤 / 回滚冲突保护 / 失败隔离"""

    def test_non_hex_file_ignored(self, vault):
        """raw 目录中的非密文文件（临时/隐藏）不被误判为孤儿密文。"""
        stray = vault.raw_dir / "ab" / "not-a-hex-file.tmp"
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b"temp")

        r = SelfHealEngine(vault).check()
        assert r["healthy"] is True
        assert r["orphan_ciphertext"] == []

    def test_short_hex_name_ignored(self, vault):
        """长度非 64 的 hex 文件名不被当作合法 ref。"""
        stray = vault.raw_dir / "ab" / ("c" * 60)  # 共 62 字符，非 64
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b"x")

        r = SelfHealEngine(vault).check()
        assert r["orphan_ciphertext"] == []

    def test_rollback_refuses_when_target_exists(self, vault):
        """回滚目标已被占用时拒绝覆盖，避免覆盖新写入的数据。"""
        ref = "a" * 64
        _put_orphan_ciphertext(vault, ref)
        engine = SelfHealEngine(vault)
        action_id = engine.run()["executed"][0]["action_id"]

        # 回滚前目标位置又被写入同 ref 文件
        conflict = vault.raw_dir / ref[:2] / ref[2:]
        conflict.write_bytes(b"new-data")

        with pytest.raises(ValueError, match="拒绝覆盖"):
            engine.rollback(action_id)
        # 目标文件未被覆盖
        assert conflict.read_bytes() == b"new-data"
        # 记录仍为 applied（可人工处理后重试）
        assert engine.log()[0]["status"] == "applied"

    def test_run_isolates_failure_and_records(self, vault, monkeypatch):
        """单条 apply 失败：留痕 status=failed，不中断其他规则。"""
        _put_orphan_ciphertext(vault)
        vault.put("note", b"hello", tags=["b", "a", "b"])

        engine = SelfHealEngine(vault)

        def boom(engine_, issue):
            raise RuntimeError("simulated failure")

        monkeypatch.setattr(engine.rules["tag-normalize"], "apply", boom)

        result = engine.run()

        # 孤儿密文清理成功，标签规范化失败
        assert len(result["executed"]) == 1
        assert result["executed"][0]["rule_id"] == "orphan-ciphertext-cleanup"
        assert len(result["failed"]) == 1
        assert result["failed"][0]["rule_id"] == "tag-normalize"
        assert result["failed"][0]["error"] == "simulated failure"

        # 留痕：failed 记录存在
        logs = engine.log()
        assert any(l["status"] == "failed" for l in logs)
