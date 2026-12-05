"""DSAI-OS 成长期 — 数据监控 / 访问审计 / 冗余去重 / 摘要存储 测试"""

import pytest

from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket


@pytest.fixture
def vault(tmp_path):
    return DataVault(tmp_path, b"0" * 32)


class TestAuditLog:
    """访问审计测试"""

    def test_audit_records_actions(self, vault):
        ref = vault.put("note", b"hello")
        vault.get(ref)
        rows = vault.audit_log(limit=50)
        actions = {r["action"] for r in rows}
        assert "CREATE" in actions
        assert "READ" in actions

    def test_audit_filter_by_action(self, vault):
        ref = vault.put("note", b"hello")
        vault.get(ref)
        reads = vault.audit_log(limit=50, action="READ")
        assert len(reads) == 1
        assert reads[0]["ref"] == ref

    def test_audit_limit(self, vault):
        for i in range(5):
            vault.put("note", f"data{i}".encode())
        rows = vault.audit_log(limit=2)
        assert len(rows) == 2


class TestMonitorReport:
    """数据监控报告测试"""

    def test_report_contains_metrics(self, vault):
        vault.put("note", b"secret password here", classification="sensitive")
        vault.put("note", b"hello")
        report = vault.monitor_report()
        assert report["total_items"] == 2
        assert report["sensitive_count"] == 1
        assert "access" in report
        assert "suspected_duplicates" in report

    def test_report_counts_access(self, vault):
        ref = vault.put("note", b"hello")
        vault.get(ref)
        report = vault.monitor_report()
        assert report["access"]["total"] == 2  # CREATE + READ
        assert report["access"]["by_action"]["READ"] == 1


class TestFindDuplicates:
    """冗余去重测试（精确 + 疑似）"""

    def test_exact_duplicate_same_content(self, vault):
        # 相同内容存两次 → 精确重复（fingerprint 相同）
        vault.put("note", b"same content")
        vault.put("note", b"same content")
        dups = vault.find_duplicates()
        assert len(dups["exact"]) == 1
        assert dups["exact"][0]["count"] == 2
        assert dups["suspected"] == []

    def test_suspected_same_size_different_content(self, vault):
        # 相同 schema + 相同 size + 不同内容 → 疑似重复
        vault.put("note", b"aaaa")
        vault.put("note", b"bbbb")
        dups = vault.find_duplicates()
        assert dups["exact"] == []
        assert len(dups["suspected"]) == 1
        assert dups["suspected"][0]["schema"] == "note"
        assert dups["suspected"][0]["count"] == 2

    def test_no_duplicates(self, vault):
        vault.put("note", b"a")
        vault.put("note", b"bbbb")
        assert vault.find_duplicates() == {"exact": [], "suspected": []}

    def test_exact_across_schemas(self, vault):
        # 相同内容不同 schema → 仍为精确重复（fingerprint 全局唯一）
        vault.put("note", b"same data")
        vault.put("file", b"same data")
        dups = vault.find_duplicates()
        assert len(dups["exact"]) == 1
        assert set(dups["exact"][0]["schemas"]) == {"note", "file"}

    def test_fingerprint_is_keyed_hmac(self, vault):
        # 指纹是 HMAC 密钥化哈希，非裸 sha256(明文)——低熵数据不可被字典攻击
        import hashlib
        import sqlite3
        data = b"password123"
        vault.put("note", data)
        conn = sqlite3.connect(str(vault.db_path))
        fp = conn.execute("SELECT fingerprint FROM items LIMIT 1").fetchone()[0]
        conn.close()
        assert len(fp) == 64  # HMAC-SHA256 hex 长度
        assert fp != hashlib.sha256(data).hexdigest()  # 非裸 sha256

    def test_fingerprint_differs_across_master_keys(self, tmp_path):
        # 不同主密钥 → 相同明文产生不同指纹，无法跨用户比对（符合数据主权）
        import sqlite3
        v1 = DataVault(tmp_path / "a", b"0" * 32)
        v2 = DataVault(tmp_path / "b", b"1" * 32)
        data = b"same plaintext"
        v1.put("note", data)
        v2.put("note", data)
        fp1 = sqlite3.connect(str(v1.db_path)).execute(
            "SELECT fingerprint FROM items").fetchone()[0]
        fp2 = sqlite3.connect(str(v2.db_path)).execute(
            "SELECT fingerprint FROM items").fetchone()[0]
        assert fp1 != fp2


class TestSummary:
    """摘要存储测试"""

    def test_summary_persisted(self, vault):
        ref = vault.put("note", b"a long document", summary="short summary")
        items = list(vault.query(schema="note"))
        assert items[0]["summary"] == "short summary"

    def test_udi_packet_summary_flows_through(self, tmp_path):
        vault = DataVault(tmp_path, b"0" * 32)
        udi = UDI(vault)
        ref = udi.create(UDIPacket(
            schema="note", payload=b"content", summary="ai summary"
        ))
        items = list(udi.find(schema="note"))
        assert items[0]["summary"] == "ai summary"

    def test_summary_default_empty(self, vault):
        vault.put("note", b"no summary")
        items = list(vault.query(schema="note"))
        assert items[0]["summary"] == ""


class TestCLIGrowthCommands:
    """CLI 成长期命令存在性测试"""

    def test_growth_commands_exist(self):
        from dsai.cli import DSAIOS
        app = DSAIOS()
        for name in ("_cmd_audit", "_cmd_monitor", "_cmd_dedup", "_cmd_summarize"):
            assert callable(getattr(app, name, None))
