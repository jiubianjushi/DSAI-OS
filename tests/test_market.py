"""DSAI-OS 交易期 M2 — 数据市场协议（中心化撮合，零知识托管）测试

覆盖：挂牌/出价校验、撮合（价格/类型匹配）、清算审计，
以及「零知识托管」核心不变量——挂牌与成交审计均不含明文正文。
"""

import pytest

from dsai.trading.market import (
    Listing,
    Order,
    MarketPlatform,
    STATUS_CLEARED,
)

REF = "a" * 64  # 64 位 hex（密文引用，非明文）


def _listing(**kw):
    base = dict(
        seller_did="did:dsai:seller",
        data_ref=REF,
        schema="health",
        classification="sensitive",
        tags=["health"],
        size=500,
        suggested_price=20,
        trade_type="copy",
    )
    base.update(kw)
    return Listing(**base)


def _order(**kw):
    base = dict(
        buyer_did="did:dsai:buyer",
        listing_id=None,
        offer_price=25,
        trade_type="copy",
    )
    base.update(kw)
    return Order(**base)


# ----------------------------------------------------------------------
# 挂牌
# ----------------------------------------------------------------------
class TestListing:
    def test_valid_list(self):
        p = MarketPlatform()
        lid = p.list(_listing())
        assert lid.startswith("list_")

    def test_invalid_trade_type(self):
        p = MarketPlatform()
        with pytest.raises(ValueError, match="交易类型非法"):
            p.list(_listing(trade_type="plaintext"))

    def test_lease_requires_purpose(self):
        p = MarketPlatform()
        with pytest.raises(ValueError, match="限定用途"):
            p.list(_listing(trade_type="lease", purpose=None))

    def test_negative_price(self):
        p = MarketPlatform()
        with pytest.raises(ValueError, match="挂牌价"):
            p.list(_listing(suggested_price=-1))


# ----------------------------------------------------------------------
# 出价
# ----------------------------------------------------------------------
class TestOrder:
    def test_valid_bid(self):
        p = MarketPlatform()
        assert p.bid(_order()).startswith("order_")

    def test_negative_offer(self):
        p = MarketPlatform()
        with pytest.raises(ValueError, match="出价"):
            p.bid(_order(offer_price=-1))


# ----------------------------------------------------------------------
# 撮合
# ----------------------------------------------------------------------
class TestMatch:
    def test_match_on_price_and_type(self):
        p = MarketPlatform()
        lid = p.list(_listing(suggested_price=20, trade_type="copy"))
        p.bid(_order(listing_id=lid, offer_price=25, trade_type="copy"))
        matches = p.match()
        assert len(matches) == 1
        assert matches[0].price == 25  # 买方出价高于挂牌，按出价成交

    def test_no_match_when_offer_below_ask(self):
        p = MarketPlatform()
        lid = p.list(_listing(suggested_price=20))
        p.bid(_order(listing_id=lid, offer_price=10))
        assert p.match() == []

    def test_no_match_when_type_mismatch(self):
        p = MarketPlatform()
        lid = p.list(_listing(trade_type="copy"))
        p.bid(_order(listing_id=lid, offer_price=25, trade_type="lease"))
        assert p.match() == []

    def test_schema_market_match(self):
        """市场出价（无定向 listing_id，按 schema 匹配）。"""
        p = MarketPlatform()
        p.list(_listing(schema="health", suggested_price=20))
        p.bid(_order(schema="health", offer_price=30, trade_type="copy"))
        matches = p.match()
        assert len(matches) == 1
        assert matches[0].data_ref == REF


# ----------------------------------------------------------------------
# 清算
# ----------------------------------------------------------------------
class TestClear:
    def test_clear_records_trade(self):
        p = MarketPlatform()
        lid = p.list(_listing(suggested_price=20))
        p.bid(_order(listing_id=lid, offer_price=25))
        m = p.match()[0]
        trade = p.clear(m, credential_id="cred123")
        assert trade.price == 25
        assert trade.currency == "credits"
        assert trade.credential_id == "cred123"
        assert len(p.list_trades()) == 1
        assert p.listings[lid].status == STATUS_CLEARED


# ----------------------------------------------------------------------
# 零知识托管不变量
# ----------------------------------------------------------------------
class TestZeroKnowledge:
    def test_listing_has_no_plaintext_field(self):
        """挂牌不含明文正文字段（零知识托管不变量）。"""
        d = _listing().to_dict()
        for forbidden in ("payload", "plaintext", "raw", "content", "data"):
            assert forbidden not in d
        # 只有结构化元数据 + 密文引用
        assert d["data_ref"] == REF
        assert d["schema"] == "health"

    def test_trade_audit_has_no_plaintext(self):
        """成交审计不含明文，只留凭证/对价/时间戳。"""
        p = MarketPlatform()
        lid = p.list(_listing())
        p.bid(_order(listing_id=lid, offer_price=30))
        trade = p.clear(p.match()[0])
        d = trade.to_dict()
        for forbidden in ("payload", "plaintext", "raw", "content", "data"):
            assert forbidden not in d
        assert d["price"] == 30
        assert d["data_ref"] == REF

    def test_export_contains_no_plaintext(self):
        p = MarketPlatform()
        p.list(_listing())
        exported = p.dumps()
        # 导出串不含「明文正文」类字段
        assert "payload" not in exported
        assert "plaintext" not in exported
