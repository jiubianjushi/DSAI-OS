"""DSAI-OS 交易期 — 授权层测试（T1 语义矫正后的新语义）

覆盖四模块：授权凭证（lease：用途/期限/次数/非货币条款/能力）、脱敏披露
（anonymize）、价值评估（pricing：价值档，无售价）、合规审查（compliance：
copy 一律拒、sensitive 从严档）。

本文件按 T1 的新语义重写：旧断言守护的是「脱敏后可卖副本」「对价=钻」
这些已被推翻的前提。
"""

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.capability import Capability

from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    TERMS_BASIS,
    validate_terms,
    lease_purpose,
    lease_terms,
    lease_view,
)

AGG_VIEW = {
    "kind": "aggregate", "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20, "dp": {"epsilon": 1.0},
}
MU_VIEW = {"kind": "model_update", "dp": {"epsilon": 1.0}}
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer, TRADE_LEASE


# ----------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------
def _identity(tmp_path, sub="a", pw="pw-a"):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _vault(tmp_path, sub="vault"):
    d = tmp_path / sub
    d.mkdir(parents=True, exist_ok=True)
    return DataVault(d, b"0" * 32)


# ----------------------------------------------------------------------
# 1. 授权凭证（Grant / lease）
# ----------------------------------------------------------------------
class TestLease:
    def test_issue_valid_lease(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        buyer_did = "did:dsai:buyer"
        lm = LeaseManager(seller)
        terms = {"basis": "reciprocal", "note": "回授同等聚合结果"}
        cred = lm.issue(buyer_did, "ref123", purpose="analysis",
                        ttl_hours=24, limit=10, terms=terms)
        assert lm.verify(cred) is True
        assert lease_purpose(cred) == "analysis"
        assert lease_terms(cred) == terms
        assert cred.aud == buyer_did
        # 交易凭证的能力是 compute（算一个视图），不是 read（读条目）
        assert cred.cap == ["compute"]

    def test_terms_are_non_monetary(self, tmp_path):
        """条款只允许四种 basis + 可选 note；不接受金额/货币。"""
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        for basis in TERMS_BASIS:
            cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                            terms={"basis": basis})
            assert lease_terms(cred) == {"basis": basis}
        with pytest.raises(ValueError, match="货币"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     terms={"amount": 30, "currency": "credits"})
        with pytest.raises(ValueError, match="条款"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     terms={"basis": "barter"})
        with pytest.raises(ValueError, match="条款"):
            validate_terms("none")
        with pytest.raises(ValueError, match="条款"):
            validate_terms({"basis": "grant", "extra": 1})
        with pytest.raises(ValueError, match="条款"):
            validate_terms({"basis": "grant", "note": "x" * 201})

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
        # 受权方试图把用途改成 modeling（越权扩大）
        cred.cav = [{"op": "purpose", "value": "modeling"}]
        assert lm.verify(cred) is False

    def test_terms_are_signed_and_tamper_proof(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                        terms={"basis": "attribution"})
        cred.cav = [c for c in cred.cav if c.get("op") != "terms"]
        assert lm.verify(cred) is False

    def test_verifier_requires_compute_capability(self, tmp_path):
        """只验签不验能力的校验器会放过 cap=["mutate"]；必须要求 compute。"""
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        mutate = Capability(iss=seller.did, aud="did:dsai:buyer", res="ref",
                            cap=["mutate"],
                            cav=[{"op": "purpose", "value": "analysis"}])
        mutate.sign(seller)
        assert lm.verify(mutate) is False
        # 校验器本身没坏：明确要求 mutate 时它可以通过
        assert lm.verify(mutate, require_cap="mutate") is True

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
        c2 = lm.issue("did:dsai:b2", "r2", purpose="modeling", ttl_hours=24,
                      terms={"basis": "grant"})
        lm.revoke(c1.id())
        active = lm.list_active()
        ids = {r["id"] for r in active}
        assert c2.id() in ids
        assert c1.id() not in ids
        # 台账记的是条款，不是金额/对价
        rec = next(r for r in active if r["id"] == c2.id())
        assert rec["terms"] == {"basis": "grant"}
        assert "consideration" not in rec

    def test_purposes_fixed(self):
        assert set(PURPOSES) == {"analysis", "modeling", "training"}

    def test_view_spec_written_into_signed_cav(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                        ttl_hours=24, limit=5, view_spec=AGG_VIEW)
        assert lease_view(cred) == AGG_VIEW
        assert lm.verify(cred) is True
        # 篡改披露规格（试图放宽）→ 验签失败
        cred.cav = [c if c.get("op") != "view"
                    else {"op": "view", "value": {"kind": "record_view"}}
                    for c in cred.cav]
        assert lm.verify(cred) is False

    def test_view_spec_unknown_kind_rejected(self, tmp_path):
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        with pytest.raises(ValueError, match="未知披露类型"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis",
                     ttl_hours=24, limit=5, view_spec={"kind": "raw_dump"})

    def test_zero_ttl_or_limit_rejected(self, tmp_path):
        """ttl=0 / limit=0 等同不授权，直接拒签而不是签一张废凭证。"""
        seller = _identity(tmp_path, "seller", "pw-s")
        lm = LeaseManager(seller)
        with pytest.raises(ValueError, match="有效期"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis", ttl_hours=0)
        with pytest.raises(ValueError, match="次数上限"):
            lm.issue("did:dsai:buyer", "ref", purpose="analysis", limit=0)


# ----------------------------------------------------------------------
# 2. 脱敏披露 + 重标识风险报告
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
# 3. 数据价值评估（不是定价）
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

    def test_value_band_has_no_price_or_currency(self):
        pa = PricingAssistant()
        low = pa.value_band({"value_score": 0.1})
        high = pa.value_band({"value_score": 0.9})
        assert low["band"] == "low" and high["band"] == "very_high"
        for r in (low, high):
            for forbidden in ("suggested", "price", "currency", "bracket"):
                assert forbidden not in r
        assert set(low) == {"band", "band_label", "value_score"}

    def test_value_band_clamps_out_of_range(self):
        """越界得分钳制到 [0,1]，不落入默认最低档。"""
        pa = PricingAssistant()
        hi = pa.value_band({"value_score": 1.5})
        lo = pa.value_band({"value_score": -0.5})
        assert hi["band"] == "very_high"
        assert lo["band"] == "low"
        assert lo["value_score"] == 0.0

    def test_no_price_api_left(self):
        """定价接口已删：没有 suggest_price，也没有 finalize。"""
        assert not hasattr(PricingAssistant, "suggest_price")
        assert not hasattr(PricingAssistant, "finalize")

    def test_explain_says_not_a_sale_price(self):
        pa = PricingAssistant()
        f = pa.assess_value({"schema": "note", "classification": "personal",
                             "tags": [], "summary": "", "size": 1})
        text = pa.explain(f)
        assert "不是售价" in text
        assert "钻" not in text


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

    def test_copy_is_always_blocked(self, tmp_path):
        """副本交易一律拒——不是「脱敏后可」；public 也不例外。"""
        for cls in ("public", "personal", "sensitive"):
            reviewer, ref = self._mk(tmp_path / cls, classification=cls)
            r = reviewer.review(ref, "copy")
            assert r["passed"] is False, cls
            assert any("副本交易不提供" in b for b in r["blocks"]), cls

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

    def test_personal_warns_on_pii(self, tmp_path):
        reviewer, ref = self._mk(tmp_path, pii=["MOBILE"])
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis")
        assert r["passed"] is True
        assert any("PII" in w for w in r["warnings"])


class TestSensitiveStrict:
    """sensitive 从严档：limit ≤ 10 + ttl ≤ 720h + analysis/training 逐次确认
    + 不出逐条视图（须给出合法披露规格，DP 强制）。"""

    def _mk(self, tmp_path):
        v = _vault(tmp_path)
        ref = v.put("note", b"hello world", classification="sensitive")
        return ComplianceReviewer(v), ref

    def test_missing_limit_and_ttl_blocked(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                            view_spec=AGG_VIEW)
        assert r["passed"] is False
        joined = " ".join(r["blocks"])
        assert "次数上限" in joined and "有效期" in joined

    def test_valid_strict_lease_passes(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                            ttl_hours=720, limit=10, view_spec=AGG_VIEW)
        assert r["passed"] is True

    def test_over_ceiling_blocked(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r1 = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                             ttl_hours=720, limit=11, view_spec=AGG_VIEW)
        assert r1["passed"] is False and any("次数上限" in b for b in r1["blocks"])
        r2 = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                             ttl_hours=721, limit=1, view_spec=AGG_VIEW)
        assert r2["passed"] is False and any("有效期" in b for b in r2["blocks"])
        r3 = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                             ttl_hours=0, limit=0, view_spec=AGG_VIEW)
        assert r3["passed"] is False

    def test_modeling_forbidden(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE, purpose="modeling",
                            ttl_hours=24, limit=1, view_spec=AGG_VIEW)
        assert r["passed"] is False
        assert any("modeling" in b for b in r["blocks"])

    def test_training_needs_limit_one_and_model_update(self, tmp_path):
        """training 须逐次确认（limit=1）且只出 model_update。"""
        reviewer, ref = self._mk(tmp_path)
        r_many = reviewer.review(ref, TRADE_LEASE, purpose="training",
                                 ttl_hours=24, limit=3, view_spec=MU_VIEW)
        assert r_many["passed"] is False
        assert any("逐次确认" in b for b in r_many["blocks"])
        r_one = reviewer.review(ref, TRADE_LEASE, purpose="training",
                                ttl_hours=24, limit=1, view_spec=MU_VIEW)
        assert r_one["passed"] is True
        r_agg = reviewer.review(ref, TRADE_LEASE, purpose="training",
                                ttl_hours=24, limit=1, view_spec=AGG_VIEW)
        assert r_agg["passed"] is False
        assert any("披露规格不合规" in b for b in r_agg["blocks"])

    def test_missing_view_spec_blocked(self, tmp_path):
        """第四项硬条件：sensitive 不出逐条视图，无披露规格即拒。"""
        reviewer, ref = self._mk(tmp_path)
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                            ttl_hours=24, limit=5)
        assert r["passed"] is False
        assert any("披露规格" in b for b in r["blocks"])

    def test_record_view_blocked(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        bad = {"kind": "record_view",
               "fields": [{"name": "age_band", "transform": "band10"}]}
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                            ttl_hours=24, limit=5, view_spec=bad)
        assert r["passed"] is False
        assert any("披露规格不合规" in b for b in r["blocks"])

    def test_aggregate_needs_dp_epsilon_floor(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        no_dp = {"kind": "aggregate", "group_by": ["age_band"],
                 "metrics": [{"name": "count"}], "min_group": 20}
        r = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                            ttl_hours=24, limit=5, view_spec=no_dp)
        assert r["passed"] is False
        assert any("DP" in b for b in r["blocks"])
        small_group = dict(AGG_VIEW, min_group=10)
        r2 = reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                             ttl_hours=24, limit=5, view_spec=small_group)
        assert r2["passed"] is False
        assert any("min_group" in b for b in r2["blocks"])

    def test_can_trade_helper(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        assert reviewer.can_trade(ref, TRADE_LEASE, purpose="analysis") is False
        assert reviewer.can_trade(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=1, limit=1,
            view_spec=AGG_VIEW) is True

    def test_review_writes_audit_event(self, tmp_path):
        reviewer, ref = self._mk(tmp_path)
        reviewer.review(ref, TRADE_LEASE, purpose="analysis",
                        ttl_hours=24, limit=5, view_spec=AGG_VIEW)
        logs = reviewer.vault.audit_log(limit=10, action="REVIEW", ref=ref)
        assert len(logs) == 1
        assert '"passed": true' in logs[0]["details"]
