"""DSAI-OS 交易期 T2 — 授权撮合市场测试

按交易模型 V1.0 重写：
    - Offer（Listing）带 disclosure / constraints，分类由 vault 派生（M2）；
    - Demand（Order）带 wanted_view / necessity / accepts；
    - compatible() 纯函数 R1–R7，失败返回全部原因；
    - 状态机 open → matched → granted → closed / withdrawn，非法转移拒绝；
    - match() 只发现不排序，select_pair/select_match 选定，grant_record 成交；
    - 重复挂牌检测与持久化（重启后挂牌 / 需求 / 成交仍在）；
    - 零知识：挂牌与成交记录无明文、无任何货币字段。
"""

import pytest

from dsai.core.vault import DataVault
from dsai.trading.disclosure import VIEW_AGGREGATE, VIEW_RECORD
from dsai.trading.market import (
    Listing,
    Order,
    Match,
    MarketPlatform,
    DealRecord,
    compatible,
    STATUS_OPEN,
    STATUS_MATCHED,
    STATUS_GRANTED,
    STATUS_WITHDRAWN,
    _TRANSITIONS,
    _transition,
)

REF = "a" * 64  # 64 位 hex（密文引用，非明文）

VIEW = {
    "kind": VIEW_AGGREGATE, "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20, "dp": {"epsilon": 1.0},
}


def _listing(**kw):
    base = dict(
        seller_did="did:dsai:grantor",
        data_ref=REF,
        schema="health",
        classification="personal",
        tags=["health"],
        size=500,
        trade_type="lease",
        purpose="analysis",
        terms={"basis": "reciprocal"},
        domain="health",
    )
    base.update(kw)
    return Listing(**base)


def _order(**kw):
    base = dict(
        buyer_did="did:dsai:grantee",
        listing_id=None,
        schema="health",
        trade_type="lease",
        purpose="analysis",
        accepts={"reciprocal": True},
        domain="health",
    )
    base.update(kw)
    return Order(**base)


def _matched_platform():
    """挂牌 + 需求 + 发现 + 选定，返回 (platform, lid, oid, match)。"""
    p = MarketPlatform()
    lid = p.list(_listing())
    oid = p.bid(_order(listing_id=lid))
    matches = p.match()
    assert len(matches) == 1
    m = p.select_pair(lid, oid)
    return p, lid, oid, m


# ----------------------------------------------------------------------
# Offer（挂牌）
# ----------------------------------------------------------------------
class TestOffer:
    def test_valid_list_normalizes_defaults(self):
        p = MarketPlatform()
        lid = p.list(_listing())
        assert lid.startswith("offer_")
        lst = p.listings[lid]
        assert lst.constraints["purposes"] == ["analysis"]
        assert lst.constraints["reciprocal_required"] is True
        assert lst.disclosure["min_group"] == 20
        assert VIEW_AGGREGATE in lst.disclosure["kinds"]

    def test_invalid_trade_type(self):
        with pytest.raises(ValueError, match="交易类型非法"):
            MarketPlatform().list(_listing(trade_type="plaintext"))

    def test_copy_is_rejected_with_reason(self):
        with pytest.raises(ValueError, match="副本交易不提供"):
            MarketPlatform().list(_listing(trade_type="copy"))

    def test_lease_requires_purpose(self):
        with pytest.raises(ValueError, match="限定用途"):
            MarketPlatform().list(_listing(purpose=None))

    def test_critical_lease_rejected(self):
        with pytest.raises(ValueError, match="critical"):
            MarketPlatform().list(_listing(classification="critical"))

    def test_terms_with_money_rejected(self):
        with pytest.raises(ValueError, match="货币"):
            MarketPlatform().list(_listing(
                terms={"basis": "reciprocal", "amount": 30}))

    def test_invalid_classification(self):
        with pytest.raises(ValueError, match="分类非法"):
            MarketPlatform().list(_listing(classification="top-secret"))

    def test_empty_data_ref(self):
        with pytest.raises(ValueError, match="data_ref"):
            MarketPlatform().list(_listing(data_ref=""))

    def test_negative_size(self):
        with pytest.raises(ValueError, match="数据量"):
            MarketPlatform().list(_listing(size=-1))

    def test_listing_has_no_price_field(self):
        d = _listing().to_dict()
        for forbidden in ("suggested_price", "price", "offer_price", "currency"):
            assert forbidden not in d

    def test_sensitive_offer_defaults_to_no_record_view(self):
        p = MarketPlatform()
        lid = p.list(_listing(classification="sensitive", purpose="analysis"))
        disc = p.listings[lid].disclosure
        assert set(disc["kinds"]) == {"aggregate", "model_update"}
        assert disc["dp"]["required"] is True
        assert disc["dp"]["epsilon_max"] == 1.0

    def test_duplicate_listing_rejected(self):
        """同一条目已有生效挂牌时提示而非静默重复（F43）。"""
        p = MarketPlatform()
        lid = p.list(_listing())
        with pytest.raises(ValueError, match="重复挂牌") as ei:
            p.list(_listing())
        assert lid in str(ei.value)
        assert len(p.listings) == 1

    def test_duplicate_allowed_after_withdraw(self):
        p = MarketPlatform()
        lid = p.list(_listing())
        assert p.cancel_listing(lid) is True
        p.list(_listing())
        assert len(p.listings) == 2

    def test_duplicate_other_seller_allowed(self):
        p = MarketPlatform()
        p.list(_listing())
        p.list(_listing(seller_did="did:dsai:other"))
        assert len(p.listings) == 2

    def test_classification_derived_from_vault(self, tmp_path):
        """M2：#10 — 分类由 vault 元数据派生，申报值只作比对。"""
        v = DataVault(tmp_path, b"0" * 32)
        ref = v.put("note", b"secret", classification="sensitive", pii=[])
        p = MarketPlatform(vault=v)
        # 申报 public 企图绕过敏感档 → 拒
        with pytest.raises(ValueError, match="分类申报"):
            p.list(_listing(data_ref=ref, classification="public"))
        # 留空则由 vault 派生为 sensitive
        lid = p.list(_listing(data_ref=ref, classification=""))
        assert p.listings[lid].classification == "sensitive"
        # 如实申报则通过
        ref2 = v.put("note2", b"secret-2", classification="sensitive", pii=[])
        lid2 = p.list(_listing(data_ref=ref2, classification="sensitive"))
        assert p.listings[lid2].classification == "sensitive"

    def test_classification_ref_missing_rejected(self, tmp_path):
        v = DataVault(tmp_path, b"0" * 32)
        p = MarketPlatform(vault=v)
        with pytest.raises(ValueError, match="不存在或已销毁"):
            p.list(_listing(data_ref=REF))


# ----------------------------------------------------------------------
# Demand（需求登记）
# ----------------------------------------------------------------------
class TestDemand:
    def test_valid_bid(self):
        p = MarketPlatform()
        oid = p.bid(_order())
        assert oid.startswith("demand_")

    def test_copy_order_forbidden(self):
        with pytest.raises(ValueError, match="副本交易不提供"):
            MarketPlatform().bid(_order(trade_type="copy"))

    def test_invalid_trade_type(self):
        with pytest.raises(ValueError, match="交易类型非法"):
            MarketPlatform().bid(_order(trade_type="plaintext"))

    def test_purpose_required_and_validated(self):
        with pytest.raises(ValueError, match="须声明用途"):
            MarketPlatform().bid(_order(purpose=None))
        with pytest.raises(ValueError, match="须声明用途"):
            MarketPlatform().bid(_order(purpose="marketing"))

    def test_ttl_and_uses_must_be_positive(self):
        with pytest.raises(ValueError, match="期限"):
            MarketPlatform().bid(_order(ttl_hours=0))
        with pytest.raises(ValueError, match="次数"):
            MarketPlatform().bid(_order(uses=0))

    def test_wanted_view_shape_validated(self):
        with pytest.raises(ValueError, match="未知披露类型"):
            MarketPlatform().bid(_order(wanted_view={"kind": "raw_dump"}))

    def test_demand_has_no_price_fields(self):
        d = _order().to_dict()
        for forbidden in ("offer_price", "price", "amount", "currency"):
            assert forbidden not in d


# ----------------------------------------------------------------------
# Compatibility（纯函数 R1–R7）
# ----------------------------------------------------------------------
class TestCompatible:
    def _offer(self, **kw):
        base = {
            "classification": "personal", "purpose": "analysis",
            "constraints": {
                "purposes": ["analysis"], "max_ttl_hours": 24, "max_uses": 5,
                "attribution_required": True, "reciprocal_required": False,
            },
            "disclosure": {"kinds": ["aggregate", "record_view"],
                           "min_group": 20, "fields": ["age_band"]},
            "domain": "health",
        }
        base.update(kw)
        return base

    def _demand(self, **kw):
        base = {
            "purpose": "analysis", "ttl_hours": 24, "uses": 5,
            "wanted_view": VIEW, "accepts": {"attribution": True},
            "domain": "health",
        }
        base.update(kw)
        return base

    def test_all_rules_satisfied(self):
        r = compatible(self._offer(), self._demand())
        assert r["ok"] is True
        assert set(r["satisfied"]) == {"R1", "R2", "R3", "R4", "R5", "R6", "R7"}
        assert r["unsatisfied"] == []

    def test_r1_classification_purpose_matrix(self):
        r = compatible(self._offer(classification="sensitive"),
                       self._demand(purpose="modeling"))
        assert r["ok"] is False
        assert "classification_purpose" in {u["rule"] for u in r["unsatisfied"]}

    def test_r2_purpose_not_offered(self):
        offer = self._offer()
        offer["constraints"]["purposes"] = ["modeling"]
        r = compatible(offer, self._demand())
        assert not r["ok"]
        assert "purpose_not_offered" in {u["rule"] for u in r["unsatisfied"]}

    def test_r3_ttl_exceeds(self):
        r = compatible(self._offer(), self._demand(ttl_hours=48))
        assert "ttl_exceeds" in {u["rule"] for u in r["unsatisfied"]}
        r2 = compatible(self._offer(), self._demand(ttl_hours=None))
        assert "ttl_exceeds" in {u["rule"] for u in r2["unsatisfied"]}

    def test_r4_uses_exceed(self):
        r = compatible(self._offer(), self._demand(uses=6))
        assert "uses_exceed" in {u["rule"] for u in r["unsatisfied"]}
        r2 = compatible(self._offer(), self._demand(uses=None))
        assert "uses_exceed" in {u["rule"] for u in r2["unsatisfied"]}

    def test_r5_view_too_fine_and_field_outside(self):
        too_small = dict(VIEW, min_group=10)
        r = compatible(self._offer(), self._demand(wanted_view=too_small))
        assert "view_too_fine" in {u["rule"] for u in r["unsatisfied"]}
        wrong_field = dict(VIEW, group_by=["phone"])
        r2 = compatible(self._offer(), self._demand(wanted_view=wrong_field))
        rules2 = {u["rule"] for u in r2["unsatisfied"]}
        assert "view_too_fine" in rules2
        detail = " ".join(u["detail"] for u in r2["unsatisfied"])
        assert "直接标识符" in detail or "白名单" in detail

    def test_r5_sensitive_demand_must_state_view(self):
        offer = self._offer(classification="sensitive")
        r = compatible(offer, self._demand(wanted_view=None))
        assert "view_too_fine" in {u["rule"] for u in r["unsatisfied"]}

    def test_r5_record_view_for_sensitive_blocked(self):
        spec = {"kind": VIEW_RECORD, "fields": [{"name": "age_band",
                                                 "transform": "band10"}]}
        offer = self._offer(classification="sensitive")
        r = compatible(offer, self._demand(wanted_view=spec))
        assert "view_too_fine" in {u["rule"] for u in r["unsatisfied"]}

    def test_r6_obligations_must_be_accepted(self):
        r = compatible(self._offer(),
                       self._demand(accepts={"attribution": False}))
        assert "obligation_not_accepted" in {u["rule"] for u in r["unsatisfied"]}
        offer = self._offer()
        offer["constraints"]["reciprocal_required"] = True
        r2 = compatible(offer, self._demand())
        assert "obligation_not_accepted" in {u["rule"] for u in r2["unsatisfied"]}

    def test_r7_domain_miss(self):
        r = compatible(self._offer(), self._demand(domain="finance"))
        assert "domain_miss" in {u["rule"] for u in r["unsatisfied"]}
        # Offer 不限领域则通配
        r2 = compatible(self._offer(domain=""),
                        self._demand(domain="finance"))
        assert r2["ok"] is True

    def test_returns_all_failures_not_first(self):
        r = compatible(
            self._offer(classification="sensitive"),
            self._demand(purpose="modeling", ttl_hours=999, uses=999,
                         accepts={}, domain="finance"),
        )
        rules = {u["rule"] for u in r["unsatisfied"]}
        assert {"classification_purpose", "purpose_not_offered", "ttl_exceeds",
                "uses_exceed", "view_too_fine", "obligation_not_accepted",
                "domain_miss"} <= rules

    def test_item_meta_classification_mismatch(self):
        r = compatible(self._offer(classification="public"),
                       self._demand(),
                       item_meta={"classification": "sensitive"})
        assert "classification_mismatch" in {u["rule"] for u in r["unsatisfied"]}

    def test_accepts_dataclass_inputs(self):
        r = compatible(_listing(), _order())
        assert r["ok"] is True


# ----------------------------------------------------------------------
# 撮合：发现 → 选定 → 成交记录（状态机）
# ----------------------------------------------------------------------
class TestMatchAndRecord:
    def test_match_is_pure_discovery_no_state_change(self):
        p = MarketPlatform()
        lid = p.list(_listing())
        oid = p.bid(_order(listing_id=lid))
        matches = p.match()
        assert len(matches) == 1
        m = matches[0]
        assert m.terms == {"basis": "reciprocal"}
        assert m.purpose == "analysis"
        assert not hasattr(m, "price")
        # 发现不推进状态，重复 match 仍返回同一对
        assert p.listings[lid].status == STATUS_OPEN
        assert p.orders[oid].status == STATUS_OPEN
        assert len(p.match()) == 1

    def test_match_returns_all_compatible_offers_unsorted(self):
        """一个需求相容多个 Offer 时返回全部，由受权方选择。"""
        p = MarketPlatform()
        lid1 = p.list(_listing(seller_did="did:dsai:g1"))
        lid2 = p.list(_listing(seller_did="did:dsai:g2"))
        p.bid(_order())
        matches = p.match()
        assert {m.listing_id for m in matches} == {lid1, lid2}
        assert len(matches) == 2

    def test_no_match_when_purpose_mismatch(self):
        p = MarketPlatform()
        lid = p.list(_listing(purpose="analysis"))
        p.bid(_order(listing_id=lid, purpose="modeling"))
        assert p.match() == []

    def test_no_match_when_terms_obligation_not_accepted(self):
        p = MarketPlatform()
        lid = p.list(_listing(terms={"basis": "attribution"}))
        p.bid(_order(listing_id=lid, accepts={}))
        assert p.match() == []

    def test_accepts_obligation_matches(self):
        p = MarketPlatform()
        lid = p.list(_listing(terms={"basis": "attribution"}))
        p.bid(_order(listing_id=lid, accepts={"attribution": True}))
        assert len(p.match()) == 1

    def test_schema_market_match(self):
        p = MarketPlatform()
        p.list(_listing(schema="health"))
        p.bid(_order(schema="health", listing_id=None))
        matches = p.match()
        assert len(matches) == 1
        assert matches[0].data_ref == REF

    def test_select_pair_transitions_to_matched(self):
        p, lid, oid, m = _matched_platform()
        assert p.listings[lid].status == STATUS_MATCHED
        assert p.orders[oid].status == STATUS_MATCHED
        # 再次选定被拒（状态不是 open）
        with pytest.raises(ValueError, match="open"):
            p.select_pair(lid, oid)

    def test_select_pair_missing_raises_keyerror(self):
        p = MarketPlatform()
        with pytest.raises(KeyError, match="挂牌不存在"):
            p.select_pair("offer_x", "demand_y")
        lid = p.list(_listing())
        with pytest.raises(KeyError, match="需求不存在"):
            p.select_pair(lid, "demand_y")

    def test_grant_record_requires_selection(self):
        """未选定（仍 open）不能直接记录成交。"""
        p = MarketPlatform()
        lid = p.list(_listing())
        oid = p.bid(_order(listing_id=lid))
        m = p.match()[0]
        with pytest.raises(ValueError, match="未处于已撮合状态"):
            p.grant_record(m, credential_id="cred-1")

    def test_grant_record_requires_credential(self):
        p, lid, oid, m = _matched_platform()
        with pytest.raises(ValueError, match="凭证"):
            p.grant_record(m)

    def test_grant_record_writes_deal_without_amount(self):
        p, lid, oid, m = _matched_platform()
        deal = p.grant_record(m, credential_id="cred-1",
                              view_digest_value="sha256:abc")
        assert isinstance(deal, DealRecord)
        assert deal.credential_id == "cred-1"
        assert deal.terms == {"basis": "reciprocal"}
        assert deal.deal_id.startswith("deal_")
        assert deal.purpose == "analysis"
        assert deal.view_digest == "sha256:abc"
        for forbidden in ("price", "currency", "amount", "consideration"):
            assert forbidden not in deal.to_dict()
        assert len(p.list_deals()) == 1
        assert p.listings[lid].status == STATUS_GRANTED
        assert p.orders[oid].status == STATUS_GRANTED

    def test_double_grant_rejected(self):
        p, lid, oid, m = _matched_platform()
        p.grant_record(m, credential_id="cred-1")
        with pytest.raises(ValueError, match="未处于已撮合状态"):
            p.grant_record(m, credential_id="cred-1")
        assert len(p.list_deals()) == 1

    def test_illegal_transition_table(self):
        """状态转移一处定义：终态不可逆，没有 renew/extend/transfer。"""
        assert STATUS_GRANTED not in _TRANSITIONS["listing"][STATUS_GRANTED]
        assert STATUS_WITHDRAWN not in _TRANSITIONS["listing"][STATUS_WITHDRAWN]
        assert STATUS_OPEN not in _TRANSITIONS["listing"][STATUS_MATCHED]

        class _Obj:
            status = STATUS_GRANTED

        with pytest.raises(ValueError, match="非法状态转移"):
            _transition("listing", _Obj(), STATUS_OPEN)
        with pytest.raises(ValueError, match="非法状态转移"):
            _transition("order", _Obj(), STATUS_WITHDRAWN)

    def test_cancel_listing_and_order_withdraw(self):
        p = MarketPlatform()
        lid = p.list(_listing())
        oid = p.bid(_order(listing_id=lid))
        assert p.cancel_listing(lid) is True
        assert p.listings[lid].status == STATUS_WITHDRAWN
        assert p.cancel_listing(lid) is False  # 终态不可再撤
        assert p.cancel_order(oid) is True
        assert p.orders[oid].status == STATUS_WITHDRAWN
        assert p.match() == []

    def test_granted_listing_cannot_be_withdrawn(self):
        p, lid, oid, m = _matched_platform()
        p.grant_record(m, credential_id="cred-1")
        assert p.cancel_listing(lid) is False


# ----------------------------------------------------------------------
# 持久化（F41）：进程重启后挂牌 / 需求 / 成交仍在
# ----------------------------------------------------------------------
class TestPersistence:
    def test_reload_keeps_listings_orders_deals(self, tmp_path):
        store = str(tmp_path / "market.json")
        p = MarketPlatform(store_path=store)
        lid = p.list(_listing())
        oid = p.bid(_order(listing_id=lid))
        p.select_pair(lid, oid)
        deal = p.grant_record(Match(
            listing_id=lid, order_id=oid, seller_did="did:dsai:grantor",
            buyer_did="did:dsai:grantee", data_ref=REF,
            trade_type="lease", purpose="analysis",
            terms={"basis": "reciprocal"},
        ), credential_id="cred-persist")

        # 模拟进程重启：全新实例读同一文件
        p2 = MarketPlatform(store_path=store)
        assert lid in p2.listings
        assert oid in p2.orders
        assert len(p2.deals) == 1
        assert p2.deals[0].deal_id == deal.deal_id
        assert p2.deals[0].credential_id == "cred-persist"
        assert p2.listings[lid].status == STATUS_GRANTED
        assert p2.orders[oid].status == STATUS_GRANTED

    def test_reload_keeps_withdrawn_and_status(self, tmp_path):
        store = str(tmp_path / "market.json")
        p = MarketPlatform(store_path=store)
        lid = p.list(_listing())
        p.cancel_listing(lid)
        p2 = MarketPlatform(store_path=store)
        assert p2.listings[lid].status == STATUS_WITHDRAWN
        assert p2.cancel_listing(lid) is False

    def test_saved_file_has_no_plaintext_or_money(self, tmp_path):
        store = tmp_path / "market.json"
        p = MarketPlatform(store_path=str(store))
        lid = p.list(_listing(description="去标识化描述"))
        oid = p.bid(_order(listing_id=lid))
        p.select_pair(lid, oid)
        m = p.match()
        p.grant_record(Match(listing_id=lid, order_id=oid,
                             seller_did="did:dsai:grantor",
                             buyer_did="did:dsai:grantee", data_ref=REF,
                             trade_type="lease", purpose="analysis",
                             terms={"basis": "reciprocal"}),
                       credential_id="cred-1")
        text = store.read_text("utf-8")
        for forbidden in ("payload", "plaintext", "suggested_price",
                          "offer_price", "currency", "amount"):
            assert forbidden not in text
        assert REF in text  # 只有密文引用

    def test_memory_platform_has_no_file(self):
        p = MarketPlatform()
        assert p.store_path is None


# ----------------------------------------------------------------------
# 零知识托管不变量
# ----------------------------------------------------------------------
class TestZeroKnowledge:
    def test_listing_has_no_plaintext_field(self):
        d = _listing().to_dict()
        for forbidden in ("payload", "plaintext", "raw", "content", "data"):
            assert forbidden not in d
        assert d["data_ref"] == REF
        assert d["schema"] == "health"

    def test_deal_record_has_no_plaintext_nor_money(self):
        p, lid, oid, m = _matched_platform()
        deal = p.grant_record(m, credential_id="cred-1")
        d = deal.to_dict()
        for forbidden in ("payload", "plaintext", "raw", "content", "data"):
            assert forbidden not in d
        for money in ("price", "currency", "amount"):
            assert money not in d
        assert d["credential_id"] == "cred-1"
        assert d["data_ref"] == REF

    def test_export_contains_no_plaintext_nor_money(self):
        p, lid, oid, m = _matched_platform()
        p.grant_record(m, credential_id="cred-1")
        exported = p.dumps()
        for forbidden in ("payload", "plaintext", "price", "currency", "amount"):
            assert forbidden not in exported
