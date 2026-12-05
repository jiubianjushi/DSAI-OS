"""DSAI-OS 成熟期 — 安全评估常态化 测试"""

import pytest

from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.acl import LocalACL
from dsai.core.identity import SovereignIdentity
from dsai.core.capability import Capability, CredentialVerifier
from dsai.core.security_assess import (
    SecurityAssessor,
    RISK_LOW,
    RISK_MEDIUM,
    RISK_HIGH,
    RISK_CRITICAL,
)


@pytest.fixture
def vault(tmp_path):
    return DataVault(tmp_path / "vault", b"0" * 32)


def _reg(tmp_path, sub, pw):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


class TestRiskAggregation:
    """风险分级与聚合"""

    def test_aggregate_empty_is_low(self):
        assert SecurityAssessor.aggregate([]) == RISK_LOW

    def test_aggregate_takes_highest(self):
        assert SecurityAssessor.aggregate([RISK_LOW, RISK_HIGH, RISK_MEDIUM]) == RISK_HIGH
        assert SecurityAssessor.aggregate([RISK_MEDIUM, RISK_CRITICAL]) == RISK_CRITICAL

    def test_risk_order(self):
        assert SecurityAssessor.risk_order(RISK_LOW) < SecurityAssessor.risk_order(RISK_HIGH)


class TestAssessOnWrite:
    """写入时敏感扫描"""

    def test_no_risk(self, vault):
        ref = vault.put("note", b"hello")
        r = SecurityAssessor(vault).assess_on_write(ref)
        assert r["level"] == RISK_LOW
        assert r["findings"] == []

    def test_sensitive_classification(self, vault):
        ref = vault.put("health", b"blood pressure", classification="sensitive")
        r = SecurityAssessor(vault).assess_on_write(ref)
        assert r["level"] == RISK_HIGH
        assert any("sensitive" in f for f in r["findings"])

    def test_critical_classification(self, vault):
        ref = vault.put("note", b"password", classification="critical")
        r = SecurityAssessor(vault).assess_on_write(ref)
        assert r["level"] == RISK_CRITICAL

    def test_pii_personal(self, vault):
        ref = vault.put("contact", b"phone", pii=["MOBILE"], classification="personal")
        r = SecurityAssessor(vault).assess_on_write(ref)
        assert r["level"] == RISK_MEDIUM
        assert any("MOBILE" in f for f in r["findings"])

    def test_public_with_pii_conflict(self, vault):
        ref = vault.put("contact", b"x", pii=["CHINA_ID"], classification="public")
        r = SecurityAssessor(vault).assess_on_write(ref)
        assert r["level"] == RISK_HIGH
        assert any(("public" in f and "敏感" in f) for f in r["findings"])

    def test_missing_ref(self, vault):
        r = SecurityAssessor(vault).assess_on_write("nope")
        assert r["level"] == RISK_LOW


class TestAssessDaily:
    """每日异常访问"""

    def test_no_anomalies(self, vault):
        r = SecurityAssessor(vault).assess_daily()
        assert r["level"] == RISK_LOW
        assert r["anomalies"] == []

    def test_access_denied_detected(self, tmp_path):
        a = _reg(tmp_path, "a", "pw-a")
        b = _reg(tmp_path, "b", "pw-b")
        vault = DataVault(tmp_path / "vault", a.get_master_key())
        acl = LocalACL(tmp_path / "acl.json", a.did)
        udi = UDI(vault, acl=acl)
        ref = udi.create(UDIPacket(schema="note", payload=b"secret"))
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, CredentialVerifier())

        r = SecurityAssessor(vault).assess_daily()
        assert r["level"] == RISK_HIGH
        assert any(a["type"] == "access_denied" for a in r["anomalies"])

    def test_high_freq_subject(self, tmp_path):
        a = _reg(tmp_path, "a", "pw-a")
        b = _reg(tmp_path, "b", "pw-b")
        vault = DataVault(tmp_path / "vault", a.get_master_key())
        acl = LocalACL(tmp_path / "acl.json", a.did)
        udi = UDI(vault, acl=acl)
        ref = udi.create(UDIPacket(schema="note", payload=b"secret"))
        acl.grant(b.did, ref, "single", "read")
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        for _ in range(5):
            udi.read_with(ref, cap, CredentialVerifier())

        r = SecurityAssessor(vault).assess_daily(high_freq_threshold=5)
        assert any(a["type"] == "high_freq_subject" for a in r["anomalies"])


class TestAssessWeekly:
    """每周全面报告"""

    def test_report_structure(self, vault):
        vault.put("note", b"secret", classification="sensitive", pii=["MOBILE"])
        r = SecurityAssessor(vault).assess_weekly()
        assert r["summary"]["total_items"] == 1
        assert r["summary"]["sensitive_count"] == 1
        assert r["summary"]["pii_items"] == 1
        assert "generated_at" in r
        assert isinstance(r["anomalies"], list)
        assert isinstance(r["suggestions"], list)

    def test_weekly_suggests_dedup(self, vault):
        vault.put("note", b"hello")
        vault.put("note", b"hello")  # 精确重复
        r = SecurityAssessor(vault).assess_weekly()
        assert any("重复" in s for s in r["suggestions"])

    def test_weekly_suggests_sensitive_review(self, vault):
        vault.put("health", b"blood pressure", classification="sensitive")
        r = SecurityAssessor(vault).assess_weekly()
        assert any("敏感" in s for s in r["suggestions"])


class TestAccessDeniedLogging:
    """越权尝试留痕（ACCESS_DENIED）"""

    def test_denied_is_logged(self, tmp_path):
        a = _reg(tmp_path, "a", "pw-a")
        b = _reg(tmp_path, "b", "pw-b")
        vault = DataVault(tmp_path / "vault", a.get_master_key())
        acl = LocalACL(tmp_path / "acl.json", a.did)
        udi = UDI(vault, acl=acl)
        ref = udi.create(UDIPacket(schema="note", payload=b"secret"))
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, CredentialVerifier())

        denied = vault.audit_log(action="ACCESS_DENIED")
        assert len(denied) == 1
        assert b.did in denied[0]["details"]


class TestAccessHotspots:
    """访问热点查询"""

    def test_hotspots(self, vault):
        ref = vault.put("note", b"hello", classification="sensitive")
        for _ in range(3):
            vault.get(ref)
        hotspots = vault.access_hotspots()
        assert len(hotspots) == 1
        assert hotspots[0]["ref"] == ref
        assert hotspots[0]["access_count"] == 3
        assert hotspots[0]["classification"] == "sensitive"

    def test_hotspots_empty_when_no_access(self, vault):
        vault.put("note", b"hello")
        assert vault.access_hotspots() == []
