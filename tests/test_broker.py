"""DSAI-OS 交易期 T2 — 交易编排（TradeBroker）测试

覆盖：可交易性预检（F06：已销毁 / never 出站 / 媒体缺 media_meta / 分类派生
M2）、两次审查与 REVIEW 审计（F11/F12）、sensitive 第四项（披露规格硬条件）、
端到端授权闭环（预检 → 审查 → 挂牌 → 匹配 → 选定 → 复审 → 凭证 → 成交记录）、
台账四类事件与联邦学习授权校验。
"""

import json

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

from dsai.trading import constants as trading_constants
from dsai.trading.constants import TRADE_LEASE, TRADE_TYPES, CLASSIFICATIONS
from dsai.trading.disclosure import view_digest
from dsai.trading.lease import (
    LeaseManager,
    lease_purpose,
    lease_terms,
    lease_view,
    EVENT_ISSUED,
    EVENT_DELIVERED,
    EVENT_REFUSED,
    EVENT_REVOKED,
)
from dsai.trading.broker import TradeBroker
from dsai.trading.market import MarketPlatform, Order, Listing

AGG_VIEW = {
    "kind": "aggregate", "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20, "dp": {"epsilon": 1.0},
}


def _identity(tmp_path, sub="seller", pw="pw-s"):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _vault(tmp_path, sub="vault"):
    d = tmp_path / sub
    d.mkdir(exist_ok=True)
    return DataVault(d, b"0" * 32)


def _put(vault, classification="personal", pii=None):
    text = "张三 手机号 13812345678，邮箱 zhangsan@example.com"
    return vault.put("contact", text.encode("utf-8"),
                     classification=classification, pii=pii or [])


def _flow_to_matched(broker, platform, ref, *, purpose="analysis",
                     ttl_hours=24, limit=5, terms=None, view_spec=None,
                     accepts=None, listed_terms=None):
    prep = broker.prepare_listing(
        ref, TRADE_LEASE, purpose=purpose, ttl_hours=ttl_hours,
        limit=limit, terms=listed_terms or terms, view_spec=view_spec)
    assert prep["passed"] is True, prep["review"]
    lid = platform.list(prep["listing"])
    if accepts is None:
        basis = (prep["listing"].terms or {}).get("basis", "none")
        accepts = {"attribution": basis == "attribution",
                   "reciprocal": basis == "reciprocal"}
    oid = platform.bid(Order(
        buyer_did="did:dsai:buyer", listing_id=lid, trade_type=TRADE_LEASE,
        purpose=purpose, ttl_hours=ttl_hours, uses=limit,
        wanted_view=view_spec, accepts=accepts))
    matches = platform.match()
    assert matches, "应至少有一对相容匹配"
    m = platform.select_pair(lid, oid)
    return lid, oid, m


# ----------------------------------------------------------------------
# 常量统一：单一事实来源
# ----------------------------------------------------------------------
class TestConstants:
    def test_trade_types_shared(self):
        from dsai.trading import market as m
        from dsai.trading import compliance as c
        assert m._TRADE_TYPES == c.TRADE_TYPES == TRADE_TYPES == ("lease",)

    def test_classifications_shared(self):
        from dsai.trading.market import CLASSIFICATIONS as mc
        assert mc == CLASSIFICATIONS

    def test_no_currency_constant(self):
        assert not hasattr(trading_constants, "CURRENCY")
        assert not hasattr(trading_constants, "TRADE_COPY")


# ----------------------------------------------------------------------
# 可交易性预检（F06 / M2）
# ----------------------------------------------------------------------
class TestPreflight:
    def test_normal_item_tradable_with_derived_classification(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="personal")
        broker = TradeBroker(vault, seller)
        pre = broker._compliance.preflight(ref)
        assert pre["tradable"] is True
        assert pre["classification"] == "personal"

    def test_missing_or_deleted_item_blocked(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        broker = TradeBroker(vault, seller)
        pre = broker._compliance.preflight("0" * 64)
        assert pre["tradable"] is False
        assert any("不存在或已销毁" in b for b in pre["blocks"])

        ref = _put(vault)
        assert vault.delete(ref) is True
        pre2 = broker._compliance.preflight(ref)
        assert pre2["tradable"] is False

    def test_tombstoned_item_blocked(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        vault.record_tombstone(ref, reason="已销毁")
        broker = TradeBroker(vault, seller)
        pre = broker._compliance.preflight(ref)
        assert pre["tradable"] is False
        assert any("墓碑" in b for b in pre["blocks"])

    def test_never_egress_policy_blocked(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"x", classification="personal",
                        egress_policy="never", pii=[])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_LEASE, purpose="analysis")
        assert prep["passed"] is False
        assert any("never" in b for b in prep["preflight"]["blocks"])
        assert any("never" in b for b in prep["review"]["blocks"])
        assert prep["listing"] is None

    def test_audio_without_media_meta_blocked(self, tmp_path):
        """媒体条目缺 media_meta（时长未校验）不得挂牌。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("audio", b"RIFF0000WAVEfmt ", classification="personal",
                        mime="audio/wav", pii=[])
        broker = TradeBroker(vault, seller)
        pre = broker._compliance.preflight(ref)
        assert pre["tradable"] is False
        assert any("media_meta" in b for b in pre["blocks"])

        ref2 = vault.put("audio", b"RIFF0000WAVEfmt ", classification="personal",
                         mime="audio/wav", pii=[],
                         media_meta={"duration_s": 12.5, "format": "wav"})
        pre2 = broker._compliance.preflight(ref2)
        assert pre2["tradable"] is True, pre2

    def test_non_media_item_without_media_meta_is_fine(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"hello", classification="personal", pii=[])
        broker = TradeBroker(vault, seller)
        assert broker._compliance.preflight(ref)["tradable"] is True

    def test_claimed_classification_mismatch_blocked(self, tmp_path):
        """#10 / M2：申报 public 企图绕过 sensitive 档 → 被拒。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="sensitive", pii=["MOBILE"])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=AGG_VIEW, claimed_classification="public")
        assert prep["passed"] is False
        assert any("分类声明" in b for b in prep["preflight"]["blocks"])
        assert prep["listing"] is None

    def test_claimed_classification_match_ok(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="personal")
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis",
            claimed_classification="personal")
        assert prep["passed"] is True
        # 挂牌分类用派生值，不用申报值
        assert prep["listing"].classification == "personal"


# ----------------------------------------------------------------------
# 授权闭环：预检 → 审查 → 挂牌 → 匹配 → 复审 → 凭证 → 成交记录
# ----------------------------------------------------------------------
class TestBrokerLeaseFlow:
    def test_lease_end_to_end_issues_credential(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        platform = MarketPlatform()
        lid, oid, match = _flow_to_matched(
            broker, platform, ref, purpose="modeling", terms={"basis": "attribution"})

        cred, deal = broker.settle_lease(
            platform, match, ttl_hours=24, limit=5,
            terms={"basis": "attribution"})
        assert cred.id() == deal.credential_id
        assert lease_purpose(cred) == "modeling"
        assert lease_terms(cred) == {"basis": "attribution"}
        assert cred.cap == ["compute"]
        assert broker._lease.verify(cred) is True
        for money in ("price", "currency", "amount"):
            assert money not in deal.to_dict()
        # 挂牌、需求、成交状态均推进
        assert platform.listings[lid].status == "granted"
        assert platform.orders[oid].status == "granted"

    def test_listing_carries_disclosure_and_constraints(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=48, limit=3,
            terms={"basis": "attribution"})
        lst = prep["listing"]
        assert lst.constraints["purposes"] == ["analysis"]
        assert lst.constraints["max_ttl_hours"] == 48
        assert lst.constraints["max_uses"] == 3
        assert lst.constraints["attribution_required"] is True
        assert lst.disclosure["min_group"] == 20

    def test_lease_prepare_rejects_critical(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"secret", classification="critical", pii=[])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_LEASE, purpose="analysis")
        assert prep["passed"] is False
        assert any("critical" in b for b in prep["review"]["blocks"])

    def test_copy_prepare_is_rejected(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="sensitive", pii=["MOBILE"])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, "copy")
        assert prep["passed"] is False
        assert any("副本交易不提供" in b for b in prep["review"]["blocks"])
        assert prep["listing"] is None

    def test_settle_rejects_non_lease_match(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        broker = TradeBroker(vault, seller)

        class _Fake:
            trade_type = "copy"

        with pytest.raises(ValueError, match="仅用于 lease"):
            broker.settle_lease(MarketPlatform(), _Fake())

    def test_settle_rejects_unselected_match(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5)
        platform = MarketPlatform()
        lid = platform.list(prep["listing"])
        platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                           purpose="analysis", ttl_hours=24, uses=5,
                           accepts={"reciprocal": True}))
        m = platform.match()[0]
        with pytest.raises(ValueError, match="未处于已撮合状态"):
            broker.settle_lease(platform, m, ttl_hours=24, limit=5)


# ----------------------------------------------------------------------
# sensitive 从严档：第四项（披露规格）与成交前复审
# ----------------------------------------------------------------------
class TestSensitiveStrictFlow:
    def _mk(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="sensitive", pii=["MOBILE"])
        return TradeBroker(vault, seller), vault, ref

    def test_sensitive_requires_limit_and_ttl_at_prepare(self, tmp_path):
        broker, vault, ref = self._mk(tmp_path)
        assert broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis",
            view_spec=AGG_VIEW)["passed"] is False
        assert broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=AGG_VIEW)["passed"] is True

    def test_sensitive_requires_view_spec(self, tmp_path):
        """第四项：sensitive 不出逐条视图——无披露规格即拒。"""
        broker, vault, ref = self._mk(tmp_path)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5)
        assert prep["passed"] is False
        assert any("披露规格" in b for b in prep["review"]["blocks"])

    def test_sensitive_record_view_rejected(self, tmp_path):
        broker, vault, ref = self._mk(tmp_path)
        bad_view = {"kind": "record_view",
                    "fields": [{"name": "age_band", "transform": "band10"}]}
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=bad_view)
        assert prep["passed"] is False
        assert any("披露规格不合规" in b for b in prep["review"]["blocks"])

    def test_sensitive_aggregate_needs_dp(self, tmp_path):
        broker, vault, ref = self._mk(tmp_path)
        bad = {"kind": "aggregate", "group_by": ["age_band"],
               "metrics": [{"name": "count"}], "min_group": 20}
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=bad)
        assert prep["passed"] is False
        assert any("DP" in b for b in prep["review"]["blocks"])

    def test_sensitive_training_view_model_update(self, tmp_path):
        broker, vault, ref = self._mk(tmp_path)
        mu = {"kind": "model_update", "dp": {"epsilon": 1.0}}
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="training", ttl_hours=24, limit=1,
            view_spec=mu)
        assert prep["passed"] is True
        # training 逐次确认：limit 必须为 1
        prep2 = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="training", ttl_hours=24, limit=2,
            view_spec=mu)
        assert prep2["passed"] is False
        assert any("逐次确认" in b for b in prep2["review"]["blocks"])

    def test_settle_rechecks_sensitive_ceiling(self, tmp_path):
        """防御性复审：绕开挂牌准备也不能签发越限的 sensitive 凭证。"""
        broker, vault, ref = self._mk(tmp_path)
        platform = MarketPlatform()
        lid, oid, match = _flow_to_matched(
            broker, platform, ref, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=AGG_VIEW)
        with pytest.raises(ValueError, match="合规审查未通过"):
            broker.settle_lease(platform, match, ttl_hours=24, limit=999,
                                view_spec=AGG_VIEW)
        # 复审失败时状态机未被推进（仍 matched，而非 granted）
        assert platform.listings[lid].status == "matched"
        assert platform.orders[oid].status == "matched"

    def test_settle_uses_order_wanted_view_when_omitted(self, tmp_path):
        broker, vault, ref = self._mk(tmp_path)
        platform = MarketPlatform()
        lid, oid, match = _flow_to_matched(
            broker, platform, ref, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=AGG_VIEW)
        cred, deal = broker.settle_lease(platform, match, ttl_hours=24, limit=5)
        assert lease_view(cred) == AGG_VIEW
        assert deal.view_digest == view_digest(AGG_VIEW)

    def test_settle_blocks_sensitive_without_view_even_if_order_has_none(self, tmp_path):
        from dsai.trading.market import Match
        broker, vault, ref = self._mk(tmp_path)
        prep = broker.prepare_listing(
            ref, TRADE_LEASE, purpose="analysis", ttl_hours=24, limit=5,
            view_spec=AGG_VIEW)
        platform = MarketPlatform()
        lid = platform.list(prep["listing"])
        # 绕过正常流程：需求不声明 wanted_view（正常在 select_pair 已被 R5 拒），
        # 直接用伪造 Match 调 settle_lease —— 成交前复审必须再挡一次。
        oid = platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                                 purpose="analysis", ttl_hours=24, uses=5,
                                 accepts={"reciprocal": True}))
        match = Match(
            listing_id=lid, order_id=oid, seller_did=prep["listing"].seller_did,
            buyer_did="did:dsai:buyer", data_ref=ref, trade_type=TRADE_LEASE,
            purpose="analysis", terms={"basis": "none"},
        )
        with pytest.raises(ValueError, match="合规审查未通过"):
            broker.settle_lease(platform, match, ttl_hours=24, limit=5)


# ----------------------------------------------------------------------
# 两次审查（F11）与审查进审计（F12）
# ----------------------------------------------------------------------
class TestTwoReviewsAndAudit:
    def test_prepare_and_settle_each_write_review_audit(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        platform = MarketPlatform()
        lid, oid, match = _flow_to_matched(
            broker, platform, ref, purpose="analysis", ttl_hours=24, limit=5)
        reviews_after_prepare = vault.audit_log(limit=100, action="REVIEW",
                                                ref=ref)
        assert len(reviews_after_prepare) == 1
        broker.settle_lease(platform, match, ttl_hours=24, limit=5)
        reviews_after_settle = vault.audit_log(limit=100, action="REVIEW",
                                               ref=ref)
        assert len(reviews_after_settle) == 2

    def test_review_audit_details_summary_without_plaintext(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        broker.prepare_listing(ref, TRADE_LEASE, purpose="analysis",
                               ttl_hours=24, limit=5)
        logs = vault.audit_log(limit=10, action="REVIEW", ref=ref)
        details = json.loads(logs[0]["details"])
        assert details["trade_type"] == "lease"
        assert details["purpose"] == "analysis"
        assert details["passed"] is True
        assert details["ttl_hours"] == 24
        assert details["limit"] == 5
        assert "13812345678" not in logs[0]["details"]
        assert "13812345678" not in (logs[0]["details"] or "")

    def test_review_audit_records_blocked_conclusion(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault, classification="sensitive", pii=["MOBILE"])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_LEASE, purpose="modeling")
        assert prep["passed"] is False
        logs = vault.audit_log(limit=10, action="REVIEW", ref=ref)
        details = json.loads(logs[0]["details"])
        assert details["passed"] is False
        assert details["blocks"]

    def test_can_trade_does_not_duplicate_audit(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put(vault)
        broker = TradeBroker(vault, seller)
        assert broker._compliance.can_trade(ref, TRADE_LEASE, purpose="analysis")
        assert vault.audit_log(limit=10, action="REVIEW", ref=ref) == []


# ----------------------------------------------------------------------
# 市场自身合规底线（绕过 broker 直接挂牌也被拦）
# ----------------------------------------------------------------------
class TestPlatformCriticalLease:
    def test_platform_rejects_critical_lease(self):
        p = MarketPlatform()
        listing = Listing(
            seller_did="did:dsai:s", data_ref="a" * 64, schema="note",
            classification="critical", tags=[], size=10,
            trade_type=TRADE_LEASE, purpose="analysis",
        )
        with pytest.raises(ValueError, match="critical"):
            p.list(listing)


# ----------------------------------------------------------------------
# 台账四类事件（F27）
# ----------------------------------------------------------------------
class TestLedgerEvents:
    def test_four_event_types(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        lm = LeaseManager(seller,
                          ledger_path=str(tmp_path / "leases.json"))
        cred = lm.issue("did:dsai:buyer", "ref-x", purpose="analysis",
                        ttl_hours=24, limit=2, terms={"basis": "grant"})
        assert [e["event"] for e in lm.list_events(cred.id())] == [EVENT_ISSUED]
        lm.consume(cred)
        lm.consume(cred)
        events = lm.list_events(cred.id())
        delivered = [e for e in events if e["event"] == EVENT_DELIVERED]
        assert [e["seq"] for e in delivered] == [1, 2]
        assert delivered[-1]["remaining"] == 0
        # 次数用尽后再校验 → 拒绝（并记 refused 回执）
        assert lm.verify(cred, record_refusal=True) is False
        assert any(e["event"] == EVENT_REFUSED and "次数" in e["reason"]
                   for e in lm.list_events(cred.id()))
        lm.revoke(cred.id())
        assert any(e["event"] == EVENT_REVOKED for e in lm.list_events(cred.id()))

    def test_revoked_attempt_records_refused(self, tmp_path):
        seller = _identity(tmp_path)
        lm = LeaseManager(seller, ledger_path=str(tmp_path / "leases.json"))
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis")
        lm.revoke(cred.id())
        assert lm.verify(cred, record_refusal=True) is False
        refused = [e for e in lm.list_events(cred.id())
                   if e["event"] == EVENT_REFUSED]
        assert refused and refused[-1]["reason"] == "已撤销"

    def test_events_persist_and_reload(self, tmp_path):
        seller = _identity(tmp_path)
        path = str(tmp_path / "leases.json")
        lm = LeaseManager(seller, ledger_path=path)
        cred = lm.issue("did:dsai:buyer", "ref", purpose="analysis")
        lm.consume(cred)
        lm.revoke(cred.id())
        # 新实例读同一台账
        lm2 = LeaseManager(seller, ledger_path=path)
        kinds = [e["event"] for e in lm2.list_events(cred.id())]
        assert kinds == [EVENT_ISSUED, EVENT_DELIVERED, EVENT_REVOKED]
        assert lm2.has_credential(cred.id()) is True
        assert lm2.list_active() == []

    def test_revoke_unknown_returns_false_without_event(self, tmp_path):
        seller = _identity(tmp_path)
        lm = LeaseManager(seller, ledger_path=str(tmp_path / "leases.json"))
        assert lm.revoke("cred_does_not_exist") is False
        assert lm.list_events() == []


# ----------------------------------------------------------------------
# 联邦学习（联合建模）与授权用途整合
# ----------------------------------------------------------------------
class TestFederationAuthorization:
    def _broker_with_lease(self, tmp_path, purpose):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        lm = LeaseManager(seller, ledger_path=str(tmp_path / "leases.json"))
        cred = lm.issue("did:dsai:modeler", "ref-x", purpose=purpose,
                        terms={"basis": "grant"})
        broker = TradeBroker(vault, seller, lease_manager=lm)
        return broker, cred

    def test_authorize_modeling_purpose(self, tmp_path):
        broker, cred = self._broker_with_lease(tmp_path, "modeling")
        r = broker.authorize_federation(cred)
        assert r["authorized"] is True

    def test_reject_analysis_purpose(self, tmp_path):
        broker, cred = self._broker_with_lease(tmp_path, "analysis")
        r = broker.authorize_federation(cred)
        assert r["authorized"] is False
        assert "modeling/training" in r["reason"]

    def test_reject_revoked_lease_records_refused(self, tmp_path):
        broker, cred = self._broker_with_lease(tmp_path, "training")
        broker._lease.revoke(cred.id())
        r = broker.authorize_federation(cred)
        assert r["authorized"] is False
        events = [e["event"] for e in
                  broker._lease.list_events(cred.id())]
        assert EVENT_REFUSED in events

    def test_reject_credential_without_compute(self, tmp_path):
        """没有 compute 能力的凭证不能用于联邦建模（#9）。"""
        from dsai.core.capability import Capability
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        broker = TradeBroker(vault, seller)
        cred = Capability(iss=seller.did, aud="did:dsai:modeler", res="ref-x",
                          cap=["mutate"],
                          cav=[{"op": "purpose", "value": "modeling"}])
        cred.sign(seller)
        r = broker.authorize_federation(cred)
        assert r["authorized"] is False
