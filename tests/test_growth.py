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
    """冗余去重测试"""

    def test_finds_same_size_duplicates(self, vault):
        # 相同 schema + 相同 size + 不同内容 → 疑似重复
        vault.put("note", b"aaaa")
        vault.put("note", b"bbbb")
        dups = vault.find_duplicates()
        assert len(dups) == 1
        assert dups[0]["schema"] == "note"
        assert dups[0]["count"] == 2

    def test_no_duplicates(self, vault):
        vault.put("note", b"a")
        vault.put("note", b"bbbb")
        assert vault.find_duplicates() == []

    def test_same_content_twice_is_detected(self, vault):
        # 注意：ref = sha256(密文)，随机加密使相同明文产生不同 ref，
        # 故相同内容存两次会落两条记录 —— 这正是冗余去重要检测的真实场景。
        vault.put("note", b"same content")
        vault.put("note", b"same content")
        dups = vault.find_duplicates()
        assert len(dups) == 1
        assert dups[0]["count"] == 2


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
