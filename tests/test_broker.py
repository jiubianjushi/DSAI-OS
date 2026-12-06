"""DSAI-OS 交易期 — 跨模块整合（TradeBroker 编排层）测试

覆盖：合规审查 → 挂牌 → 撮合 → 清算 → 交付的端到端闭环，以及
「lease 清算真正签发凭证」「copy 成交交付与挂牌证明同一份」「联邦学习
须持 modeling/training 用途 lease」「市场平台自身拦截 critical 级 lease」。
"""

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_COPY,
    TRADE_TYPES,
    CLASSIFICATIONS,
    CURRENCY,
)
from dsai.trading.lease import LeaseManager, lease_purpose, lease_consideration
from dsai.trading.broker import TradeBroker
from dsai.trading.market import MarketPlatform, Order
from dsai.trading.compliance import ComplianceReviewer


def _identity(tmp_path, sub="seller", pw="pw-s"):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _vault(tmp_path, sub="vault"):
    d = tmp_path / sub
    d.mkdir(exist_ok=True)
    return DataVault(d, b"0" * 32)


def _put_pii(vault, schema="contact", classification="sensitive"):
    """写入含 PII 的数据（脱敏后副本可交付）。"""
    text = "张三 手机号 13812345678，邮箱 zhangsan@example.com"
    return vault.put(schema, text.encode("utf-8"),
                     classification=classification, pii=["MOBILE", "EMAIL"])


# ----------------------------------------------------------------------
# 常量统一：单一事实来源
# ----------------------------------------------------------------------
class TestConstants:
    def test_trade_types_shared(self):
        from dsai.trading import market as m
        from dsai.trading import compliance as c
        assert m._TRADE_TYPES == c._TRADE_TYPES == TRADE_TYPES

    def test_classifications_shared(self):
        from dsai.trading.market import CLASSIFICATIONS as mc
        assert mc == CLASSIFICATIONS

    def test_currency_shared(self):
        from dsai.trading.pricing import CURRENCY as pc
        from dsai.trading.market import CURRENCY as mk
        assert pc == mk == CURRENCY == "credits"


# ----------------------------------------------------------------------
# 端到端闭环：合规 → 挂牌 → 撮合 → 清算 → 交付
# ----------------------------------------------------------------------
class TestBrokerCopyFlow:
    def test_copy_end_to_end(self, tmp_path):
        """copy 交易：挂牌证明与成交交付物是同一份脱敏副本。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put_pii(vault)

        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_COPY)
        assert prep["passed"] is True
        assert prep["copy"] is not None
        assert prep["listing"].proof_summary["reversible"] is False
        assert prep["suggested_price"] >= 1

        platform = MarketPlatform()
        lid = platform.list(prep["listing"])
        platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                           offer_price=prep["suggested_price"] + 5,
                           trade_type=TRADE_COPY))
        match = platform.match()[0]

        copy, trade = broker.settle_copy(platform, match)
        assert copy.source_ref == ref
        assert "13812345678" not in copy.data.decode()  # 已脱敏交付
        assert trade.credential_id is None
        assert trade.currency == CURRENCY

    def test_copy_unprepared_settle_raises(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put_pii(vault)
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_COPY)

        platform = MarketPlatform()
        lid = platform.list(prep["listing"])
        platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                           offer_price=100, trade_type=TRADE_COPY))
        match = platform.match()[0]
        # 伪造一个 ref 不匹配的 match → settle_copy 拒绝
        bad = type("_M", (), {"trade_type": TRADE_COPY, "data_ref": "other-ref"})()
        with pytest.raises(ValueError, match="脱敏副本"):
            broker.settle_copy(platform, bad)


class TestBrokerLeaseFlow:
    def test_lease_end_to_end_issues_credential(self, tmp_path):
        """lease 交易：清算时真正签发凭证，凭证 ID 回填审计。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        # 非 critical 数据可做 lease
        ref = vault.put("note", b"hello", classification="personal", pii=[])

        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_LEASE, purpose="modeling")
        assert prep["passed"] is True

        platform = MarketPlatform()
        lid = platform.list(prep["listing"])
        platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                           offer_price=30, trade_type=TRADE_LEASE,
                           purpose="modeling"))
        match = platform.match()[0]

        cred, trade = broker.settle_lease(platform, match, ttl_hours=24, limit=5)
        assert cred.id() == trade.credential_id
        assert lease_purpose(cred) == "modeling"
        assert lease_consideration(cred) == {"amount": match.price, "currency": "credits"}
        assert broker._lease.verify(cred) is True

    def test_lease_prepare_rejects_critical(self, tmp_path):
        """critical 级数据 lease 被合规审查拦截（prepare_listing 不产出挂牌）。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"secret", classification="critical", pii=[])
        broker = TradeBroker(vault, seller)
        prep = broker.prepare_listing(ref, TRADE_LEASE, purpose="analysis")
        assert prep["passed"] is False
        assert any("critical" in b for b in prep["review"]["blocks"])


# ----------------------------------------------------------------------
# 市场平台自身合规底线（绕过本地 broker 直接挂牌也被拦）
# ----------------------------------------------------------------------
class TestPlatformCriticalLease:
    def test_platform_rejects_critical_lease(self):
        from dsai.trading.market import Listing
        p = MarketPlatform()
        listing = Listing(
            seller_did="did:dsai:s", data_ref="a" * 64, schema="note",
            classification="critical", tags=[], size=10,
            suggested_price=5, trade_type=TRADE_LEASE, purpose="analysis",
        )
        with pytest.raises(ValueError, match="critical"):
            p.list(listing)


# ----------------------------------------------------------------------
# 联邦学习（联合建模）与 lease 用途整合
# ----------------------------------------------------------------------
class TestFederationAuthorization:
    def _broker_with_lease(self, tmp_path, purpose):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:modeler", "ref-x", purpose=purpose,
                        consideration={"amount": 30, "currency": "credits"})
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

    def test_reject_revoked_lease(self, tmp_path):
        broker, cred = self._broker_with_lease(tmp_path, "training")
        broker._lease.revoke(cred.id())
        r = broker.authorize_federation(cred)
        assert r["authorized"] is False
