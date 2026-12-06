"""DSAI-OS 消亡期 — 遗忘编排器（Oblivion）测试

覆盖：遗忘建议（可追溯 / 排除活跃授权 / 排除 critical）/
销毁前置依赖清理（原子：撤销 lease + 下架挂牌 + 清副本）/
交易中互斥守卫 / 端到端遗忘（active 覆写 / archived 归档包销毁）。
"""

import os
import sqlite3

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

from dsai.trading.lease import LeaseManager
from dsai.trading.broker import TradeBroker
from dsai.trading.market import MarketPlatform, Order
from dsai.trading.constants import TRADE_LEASE, TRADE_COPY

from dsai.extinction import (
    Oblivion,
    ColdArchive,
    STAGE_ARCHIVED,
    COLD_THRESHOLD_DAYS,
)


@pytest.fixture
def mk():
    return os.urandom(32)


def _vault(tmp_path, sub="vault"):
    d = tmp_path / sub
    d.mkdir(exist_ok=True)
    return DataVault(d, b"0" * 32)


def _identity(tmp_path, sub="seller", pw="pw-s"):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _put_cold(vault, schema="note", data=b"old data", days_ago=None,
              classification="personal"):
    ref = vault.put(schema, data, classification=classification)
    if days_ago is not None:
        conn = sqlite3.connect(str(vault.db_path))
        conn.execute(
            "UPDATE items SET last_access = datetime('now', ?) WHERE ref = ?",
            (f"-{days_ago} days", ref),
        )
        conn.commit()
        conn.close()
    return ref


# ----------------------------------------------------------------------
# 遗忘建议（可追溯）
# ----------------------------------------------------------------------
class TestSuggest:
    def test_suggest_cold_data_with_reasons(self, tmp_path):
        vault = _vault(tmp_path)
        ref = _put_cold(vault, days_ago=COLD_THRESHOLD_DAYS + 10)
        ob = Oblivion(vault)
        suggestions = ob.suggest()
        assert any(s["ref"] == ref for s in suggestions)
        s = [x for x in suggestions if x["ref"] == ref][0]
        # 来源可追溯
        assert any("180" in r for r in s["reasons"])
        assert any("授权" in r for r in s["reasons"])

    def test_suggest_excludes_active_lease(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put_cold(vault, days_ago=COLD_THRESHOLD_DAYS + 10)
        lm = LeaseManager(seller)
        lm.issue("did:dsai:buyer", ref, purpose="analysis")

        ob = Oblivion(vault)
        suggestions = ob.suggest(lease_manager=lm)
        assert all(s["ref"] != ref for s in suggestions)

    def test_suggest_excludes_critical(self, tmp_path):
        vault = _vault(tmp_path)
        ref = _put_cold(vault, days_ago=COLD_THRESHOLD_DAYS + 10,
                        classification="critical")
        ob = Oblivion(vault)
        suggestions = ob.suggest()
        assert all(s["ref"] != ref for s in suggestions)


# ----------------------------------------------------------------------
# 销毁前置依赖清理（决策 #7）
# ----------------------------------------------------------------------
class TestPurgeDependencies:
    def test_purge_revokes_lease_cancels_listing_clears_copy(self, tmp_path):
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"x", classification="personal", pii=[])

        # lease
        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", ref, purpose="analysis")

        # 挂牌
        platform = MarketPlatform()
        from dsai.trading.market import Listing
        lid = platform.list(Listing(
            seller_did=seller.did, data_ref=ref, schema="note",
            classification="personal", tags=[], size=1,
            suggested_price=5, trade_type=TRADE_LEASE, purpose="analysis",
        ))

        # 副本缓存
        broker = TradeBroker(vault, seller, lease_manager=lm)
        broker._prepared[ref] = "stub-copy"

        ob = Oblivion(vault)
        deps = ob.purge_dependencies(
            ref, lease_manager=lm, broker=broker, platform=platform,
        )
        assert cred.id() in deps["revoked_leases"]
        assert lid in deps["cancelled_listings"]
        assert deps["cleared_copies"] is True
        assert lm.is_revoked(cred.id())
        assert ref not in broker._prepared

    def test_purge_blocks_on_matched_listing(self, tmp_path):
        """交易中互斥：已撮合挂牌 → 拒绝销毁（原子预检）。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = vault.put("note", b"x", classification="personal", pii=[])

        platform = MarketPlatform()
        from dsai.trading.market import Listing
        lid = platform.list(Listing(
            seller_did=seller.did, data_ref=ref, schema="note",
            classification="personal", tags=[], size=1,
            suggested_price=5, trade_type=TRADE_LEASE, purpose="analysis",
        ))
        platform.bid(Order(buyer_did="did:dsai:buyer", listing_id=lid,
                           offer_price=5, trade_type=TRADE_LEASE,
                           purpose="analysis"))
        platform.match()  # 撮合 → matched

        ob = Oblivion(vault)
        with pytest.raises(ValueError, match="交易中"):
            ob.purge_dependencies(ref, platform=platform)


# ----------------------------------------------------------------------
# 端到端遗忘（obliterate）
# ----------------------------------------------------------------------
class TestObliterate:
    def test_obliterate_active_shreds(self, tmp_path):
        vault = _vault(tmp_path)
        ref = _put_cold(vault)
        ob = Oblivion(vault)
        r = ob.obliterate(ref, reason="测试", authorized=True)
        assert r["destroyed"] is True
        assert vault.get(ref) is None
        assert vault.get_meta(ref) is None

    def test_obliterate_requires_authorization(self, tmp_path):
        vault = _vault(tmp_path)
        ref = _put_cold(vault)
        ob = Oblivion(vault)
        with pytest.raises(PermissionError):
            ob.obliterate(ref)

    def test_obliterate_archived_destroys_archive(self, tmp_path):
        vault = _vault(tmp_path)
        ref = _put_cold(vault)
        ca = ColdArchive(vault)
        ca.archive(ref, authorized=True)

        ob = Oblivion(vault, archive=ca)
        r = ob.obliterate(ref, reason="遗忘", authorized=True)
        assert r["destroyed"] is True
        assert not ca.has_archive(ref)
        assert vault.get_meta(ref) is None

    def test_obliterate_cleans_deps_then_destroys(self, tmp_path):
        """端到端：先清依赖（lease + 挂牌），再销毁。"""
        vault = _vault(tmp_path)
        seller = _identity(tmp_path)
        ref = _put_cold(vault, classification="personal")

        lm = LeaseManager(seller)
        cred = lm.issue("did:dsai:buyer", ref, purpose="analysis")

        platform = MarketPlatform()
        from dsai.trading.market import Listing
        lid = platform.list(Listing(
            seller_did=seller.did, data_ref=ref, schema="note",
            classification="personal", tags=[], size=1,
            suggested_price=5, trade_type=TRADE_LEASE, purpose="analysis",
        ))

        ob = Oblivion(vault)
        r = ob.obliterate(ref, reason="遗忘", authorized=True,
                          lease_manager=lm, platform=platform)
        assert cred.id() in r["dependencies"]["revoked_leases"]
        assert lid in r["dependencies"]["cancelled_listings"]
        assert vault.get(ref) is None
