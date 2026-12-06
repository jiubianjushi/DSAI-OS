"""DSAI-OS 交易期 — 数据价值变现层测试

覆盖四模块：授权凭证（lease）、脱敏副本+可逆性证明（anonymize）、
AI 定价辅助（pricing）、合规审查（compliance）。
"""

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.capability import Capability

from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    lease_purpose,
    lease_consideration,
)
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer, TRADE_LEASE, TRADE_COPY


# ----------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------
def _identity(tmp_path, sub="a", pw="pw-a"):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _vault(tmp_path, sub="vault"):
    d = tmp_path / sub
    d.mkdir(exist_ok=True)
    return DataVault(d, b"0" * 32)


# ----------------------------------------------------------------------
# 1. 授权凭证（lease）
# ----------------------------------------------------------------------
class TestLease:
    def test_issue_valid_lease(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        buyer_did = "did:dsai:buyer"
        lm = LeaseManager(seller)
        cred = lm.issue(buyer_did, "ref123", purpose="analysis",
                        ttl_hours=24, limit=10,
                        consideration={"amount": 30, "currency": "credits"})
        assert lm.verify(cred) is True
        assert lease_purpose(cred) == "analysis"
        assert lease_consideration(cred) == {"amount": 30, "currency": "credits"}
        assert cred.aud == buyer_did
        assert cred.cap == ["read"]

    def test_invalid_purpose_raises(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        with pytest.raises(ValueError, match="用途限定非法"):
            lm.issue("did:dsai:buyer", "ref", purpose="evil")

    def test_purpose_is_signed_and_tamper_proof(self, tmp_path):
        """用途限定写入签名 cav，篡改后验签失败。"""
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis")
        # 买家试图把用途改成 training（越权扩大）
        cred.cav = [{"op": "purpose", "value": "training"}]
        assert lm.verify(cred) is False

    def test_revoke_invalidates(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis")
        assert lm.verify(cred) is True
        lm.revoke(cred.id())
        assert lm.verify(cred) is False
        assert lm.is_revoked(cred.id()) is True

    def test_lease_limit_exhausts(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis", limit=1)
        assert lm.verify(cred) is True
        lm.consume(cred)
        assert lm.remaining_uses(cred) == 0
        # limit=1 已耗尽 → 校验失败
        assert lm.verify(cred) is False

    def test_list_active_filters_revoked(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller, ledger_path=str(tmp_path / "leases.json"))
        c1 = lm.issue("did:dsai:b1", "r1", purpose="analysis", ttl_hours=24)
        c2 = lm.issue("did:dsai:b2", "r2", purpose="modeling", ttl_hours=24)
        lm.revoke(c1.id())
        active = lm.list_active()
        ids = {r["id"] for r in active}
        assert c2.id() in ids
        assert c1.id() not in ids

    def test_invalid_consideration_raises(self, tmp_path):
        """交易对价须为合法对象，非法则拒绝签发（写入签名 cav，不可篡改）。"""
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        with pytest.raises(ValueError, match="对价"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     consideration={"amount": -5, "currency": "credits"})
        with pytest.raises(ValueError, match="对价"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     consideration={"amount": 5})  # 缺 currency
        with pytest.raises(ValueError, match="对价"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     consideration="30 credits")  # 非对象


# ----------------------------------------------------------------------
# 2. 脱敏副本 + 可逆性证明
# ----------------------------------------------------------------------
class TestAnonymize:
    def test_mask_text_pii(self):
        anon = Anonymizer()
        masked, findings = anon.mask_text(
            "张三 手机号 13812345678，身份证 11010519491231002X"
        )
        assert "13812345678" not in masked
        assert "11010519491231002X" not in masked
        assert findings  # 至少检出手机号

    def test_sanitize_text_proof(self):
        anon = Anonymizer()
        copy = anon.sanitize_text("联系 13812345678", source_ref="ref1")
        assert isinstance(copy, SanitizedCopy)
        assert copy.masked is True
        assert copy.risk_level == "low"
        assert copy.is_reversible is False
        assert "13812345678" not in copy.data.decode()

    def test_k_anonymize_groups_at_least_k(self):
        anon = Anonymizer()
        records = [
            {"zip": "10001", "age": 25, "disease": "flu"},
            {"zip": "10001", "age": 26, "disease": "cold"},
            {"zip": "10002", "age": 30, "disease": "flu"},
            {"zip": "10002", "age": 31, "disease": "cold"},
        ]
        res = anon.k_anonymize(records, qi=["zip", "age"], k=2)
        for g in res["groups"]:
            assert len(g) >= 2

    def test_k_anonymize_suppresses_small_groups(self):
        anon = Anonymizer()
        records = [
            {"zip": "10001", "age": 25, "disease": "flu"},
            {"zip": "10001", "age": 26, "disease": "cold"},
            {"zip": "99999", "age": 99, "disease": "rare"},  # 孤立记录
        ]
        res = anon.k_anonymize(records, qi=["zip", "age"], k=2)
        assert res["suppressed"]
        assert res["total_output"] < res["total_input"]

    def test_l_diversity(self):
        anon = Anonymizer()
        groups = [
            [{"disease": "flu"}, {"disease": "cold"}],      # l=2
            [{"disease": "flu"}, {"disease": "flu"}],       # l=1
        ]
        r = anon.l_diversity(groups, sensitive_col="disease")
        assert r["min_l"] == 1

    def test_privatize_adds_noise_within_scale(self):
        anon = Anonymizer()
        # 大 epsilon → 噪声小，接近原值
        noisy = anon.privatize(100.0, epsilon=10.0, sensitivity=1.0)
        assert 90.0 < noisy < 110.0
        # 小 epsilon → 噪声大
        anon2 = Anonymizer()
        noisy2 = anon2.privatize(100.0, epsilon=0.1, sensitivity=1.0)
        assert isinstance(noisy2, float)

    def test_reidentification_report_risk(self):
        anon = Anonymizer()
        # k 大、l 大、epsilon 小 → 低风险不可逆
        low = anon.reidentification_report(k=10, l=5, epsilon=0.1)
        assert low["risk_level"] == "low"
        assert low["reversible"] is False
        # k=1 → 高风险可逆
        high = anon.reidentification_report(k=1, l=1, epsilon=10.0)
        assert high["risk_level"] in ("high", "critical")
        assert high["reversible"] is True

    def test_reidentification_report_critical(self):
        """k<2 且 l<2 → 等价类退化且敏感值唯一，必然重标识，判 critical。"""
        anon = Anonymizer()
        r = anon.reidentification_report(k=1, l=1, epsilon=10.0)
        assert r["risk_level"] == "critical"
        assert r["reversible"] is True

    def test_sanitize_text_no_pii_reversible(self):
        """未检出 PII → 视为可逆（可能漏检），须人工复核。"""
        anon = Anonymizer()
        copy = anon.sanitize_text("今天天气很好")
        assert copy.masked is False
        assert copy.risk_level == "medium"
        assert copy.is_reversible is True

    def test_laplace_noise_survives_zero_rng(self):
        """rng.random()==0.0 时 u==-0.5，逆 CDF 会 log(0)；钳制后不抛异常。"""
        class _ZeroRng:
            def random(self):
                return 0.0

        anon = Anonymizer(rng=_ZeroRng())
        val = anon.laplace_noise(1.0)
        assert isinstance(val, float)


# ----------------------------------------------------------------------
# 3. AI 定价辅助
# ----------------------------------------------------------------------
class TestPricing:
    def test_assess_value_factors_present(self, tmp_path):
        v = _vault(tmp_path)
        pa = PricingAssistant(v)
        meta = {
            "schema": "health", "classification": "sensitive",
            "tags": ["health", "protected"], "summary": "血压偏高",
            "size": 500, "created": "2026-12-01T00:00:00+00:00",
        }
        f = pa.assess_value(meta)
        for k in ("rarity", "completeness", "timeliness", "sensitivity", "value_score"):
            assert k in f
        assert 0.0 <= f["value_score"] <= 1.0

    def test_sensitivity_weights_value(self, tmp_path):
        v = _vault(tmp_path)
        pa = PricingAssistant(v)
        base = {
            "schema": "note", "tags": [], "summary": "",
            "size": 1, "created": "2026-12-01T00:00:00+00:00",
        }
        sensitive = pa.assess_value({**base, "classification": "critical"})
        public = pa.assess_value({**base, "classification": "public"})
        assert sensitive["value_score"] > public["value_score"]

    def test_suggest_price_bracket(self):
        pa = PricingAssistant()
        low = pa.suggest_price({"value_score": 0.1})
        high = pa.suggest_price({"value_score": 0.9})
        assert low["suggested"] < high["suggested"]
        assert low["currency"] == "credits"

    def test_finalize_user_decides(self):
        pa = PricingAssistant()
        r = pa.finalize(50, 80, ref="ref1")
        assert r["decided_by"] == "user"
        assert r["final"] == 80
        assert r["suggested"] == 50

    def test_suggest_price_clamps_out_of_range(self):
        """越界得分钳制到 [0,1]，不落入默认最低档。"""
        pa = PricingAssistant()
        hi = pa.suggest_price({"value_score": 1.5})
        lo = pa.suggest_price({"value_score": -0.5})
        assert hi["bracket"] == "100~500"  # 越界高值钳到最高档
        assert lo["bracket"] == "1~5"
        assert lo["suggested"] == 1


# ----------------------------------------------------------------------
# 4. 合规审查
# ----------------------------------------------------------------------
class TestCompliance:
    def _mk(self, tmp_path, classification="personal", pii=None):
        v = _vault(tmp_path)
        ref = v.put("note", b"hello world", classification=classification,
                    pii=pii or [])
        return ComplianceReviewer(v), ref

    def test_block_plaintext(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, "plaintext")
        assert r["passed"] is False
        assert any("明文" in b for b in r["blocks"])

    def test_block_unknown_type(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, "sell")
        assert r["passed"] is False

    def test_block_sensitive_copy_without_anonymization(self, tmp_path):
        reviewer, ref = self._mk(tmp_path, classification="sensitive")
        r = reviewer.review(ref, TRADE_COPY)
        assert r["passed"] is False
        # 脱敏后通过
        r2 = reviewer.review(ref, TRADE_COPY, anonymized=True)
        assert r2["passed"] is True

    def test_block_copy_with_pii_without_anonymization(self, tmp_path):
        reviewer, ref = self._mk(tmp_path, pii=["MOBILE"])
        r = reviewer.review(ref, TRADE_COPY)
        assert r["passed"] is False
        r2 = reviewer.review(ref, TRADE_COPY, anonymized=True)
        assert r2["passed"] is True

    def test_block_lease_without_purpose(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE)
        assert r["passed"] is False

    def test_pass_lease_with_purpose(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis")
        assert r["passed"] is True

    def test_block_lease_critical(self, tmp_path):
        reviewer, ref = self._mk(tmp_path, classification="critical")
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis")
        assert r["passed"] is False

    def test_copy_anonymized_requires_valid_proof(self, tmp_path):
        """「已脱敏」须有可逆性证明支撑，空口自报仅告警，可逆 proof 则拦截。"""
        reviewer, ref = self._mk(tmp_path, classification="sensitive")
        # 无 proof → 仅告警，通过（向后兼容简单路径）
        r = reviewer.review(ref, TRADE_COPY, anonymized=True)
        assert r["passed"] is True
        assert any("证明" in w for w in r["warnings"])
        # 可逆 proof → 拦截
        r2 = reviewer.review(ref, TRADE_COPY, anonymized=True,
                             proof={"reversible": True, "risk_level": "high"})
        assert r2["passed"] is False
        # 不可逆 + 低风险 proof → 通过
        r3 = reviewer.review(ref, TRADE_COPY, anonymized=True,
                             proof={"reversible": False, "risk_level": "low"})
        assert r3["passed"] is True
