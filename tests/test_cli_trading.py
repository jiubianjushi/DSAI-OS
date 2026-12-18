"""DSAI-OS 交易期 T2 — CLI 交易命令测试

覆盖：trade 全子命令返回结构化数据（可走 --json）、退出码语义（参数错 2 /
策略拒绝 6）、市场子命令（offer / offers / withdraw / demand / match /
accept / deals）、预检与分类派生、sensitive 披露规格、持久化与台账事件。
"""

import json

import pytest

from dsai.cli import DSAIOS
from dsai.cli_contract import CliError
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

AGG_VIEW = {
    "kind": "aggregate", "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20, "dp": {"epsilon": 1.0},
}
AGG_VIEW_JSON = json.dumps(AGG_VIEW)


def _app(tmp_path):
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / "grantor"))
    s.register("pw")
    d = tmp_path / "vault"
    d.mkdir(exist_ok=True)
    app.identity = s
    app.vault = DataVault(d, b"0" * 32)
    app.ai = None
    return app


def _put_pii(vault):
    """写入含 PII 的数据（sensitive：只能走从严档 lease 授权）。"""
    text = "张三 手机号 13812345678，邮箱 zhangsan@example.com"
    return vault.put("contact", text.encode("utf-8"),
                     classification="sensitive", pii=["MOBILE", "EMAIL"])


def _put_personal(vault):
    return vault.put("note", b"hello", classification="personal", pii=[])


# ----------------------------------------------------------------------
# 演示流程
# ----------------------------------------------------------------------
class TestCliTradingIntegration:
    def test_trade_flow_copy_refused(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        r = app._trade_flow("copy")
        assert r["settled"] is False
        assert "副本交易不提供" in capsys.readouterr().out

    def test_trade_flow_lease(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_personal(app.vault)
        r = app._trade_flow("lease", purpose="analysis", ttl=24, limit=5)
        assert r["settled"] is True
        assert r["cap_id"] and r["deal_id"]

    def test_trade_flow_sensitive_needs_limit_and_ttl(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        r = app._trade_flow("lease", purpose="analysis")
        assert r["settled"] is False
        assert "合规审查拦截" in capsys.readouterr().out

    def test_trade_flow_sensitive_within_caps_passes(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        r = app._trade_flow("lease", purpose="analysis", ttl=24, limit=10)
        assert r["settled"] is True

    def test_market_and_broker_demo(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        r = app._trade_market([])
        assert r["settled"] is True
        with pytest.raises(CliError) as ei:
            app._trade_broker_demo(["--type", "copy"])
        assert ei.value.code == "E_TRADE_FORBIDDEN"
        # modeling 对 sensitive 属禁授用途：合规拦截，返回结构化结果不抛异常
        r2 = app._trade_broker_demo(["--type", "lease", "--purpose", "modeling"])
        assert r2["settled"] is False

    def test_broker_demo_lease_requires_purpose(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_broker_demo(["--type", "lease"])
        assert ei.value.code == "E_USAGE"
        assert "--purpose" in ei.value.message

    def test_fed_demo_with_authorization(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        r = app._trade_fed([])
        assert r["authorization"]["modeling"] is True
        assert r["authorization"]["analysis"] is False
        assert r["authorization"]["modeling_after_revoke"] is False
        assert r["rounds"] == 5


# ----------------------------------------------------------------------
# 契约：参数错 2 / 策略拒绝 6
# ----------------------------------------------------------------------
class TestTradeContract:
    def test_lease_invalid_purpose_is_usage_error(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_lease([ref, "--to", "did:dsai:bob",
                              "--purpose", "marketing", "--ttl", "24"])
        assert ei.value.code == "E_USAGE"
        assert ei.value.exit_code == 2

    def test_lease_amount_removed_is_usage_error(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_lease([ref, "--to", "did:dsai:bob",
                              "--purpose", "analysis", "--amount", "10"])
        assert ei.value.exit_code == 2

    def test_lease_compliance_block_is_exit_6(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        # 缺披露规格（sensitive 第四项）→ 策略拒绝 6
        with pytest.raises(CliError) as ei:
            app._trade_lease([ref, "--to", "did:dsai:bob",
                              "--purpose", "analysis", "--ttl", "24",
                              "--limit", "5"])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert ei.value.exit_code == 6
        assert "披露规格" in ei.value.message

    def test_lease_with_view_succeeds_and_saves_cap(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        cap_file = tmp_path / "cap.json"
        r = app._trade_lease([ref, "--to", "did:dsai:bob",
                              "--purpose", "analysis", "--ttl", "24",
                              "--limit", "5", "--terms", "grant",
                              "--view", AGG_VIEW_JSON,
                              "--save", str(cap_file)])
        assert r["view_kind"] == "aggregate"
        saved = json.loads(cap_file.read_text("utf-8"))
        assert saved["cap"] == ["compute"]
        ops = {c["op"] for c in saved["cav"]}
        assert {"purpose", "terms", "view"} <= ops

    def test_review_bad_args_usage(self, tmp_path):
        app = _app(tmp_path)
        with pytest.raises(CliError) as ei:
            app._trade_review([])
        assert ei.value.exit_code == 2

    def test_review_sensitive_with_view_passes(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        r = app._trade_review([ref, "--type", "lease", "--purpose", "analysis",
                               "--ttl", "24", "--limit", "5",
                               "--view", AGG_VIEW_JSON])
        assert r["passed"] is True

    def test_review_sensitive_without_view_blocks_exit_6(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_review([ref, "--type", "lease", "--purpose", "analysis",
                               "--ttl", "24", "--limit", "5"])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert "披露规格" in ei.value.message

    def test_review_invalid_json_view_is_usage(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_review([ref, "--type", "lease", "--purpose", "analysis",
                               "--view", "{not json"])
        assert ei.value.exit_code == 2

    def test_price_returns_structured_no_price(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        r = app._trade_price([ref])
        assert r["band"] in ("low", "medium", "high", "very_high")
        assert "price" not in r and "currency" not in r

    def test_anonymize_returns_structured(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        r = app._trade_anonymize([ref])
        assert r["pii_masked"] >= 1 and r["risk_level"] == "low"

    def test_revoke_unknown_is_no_valid_lease(self, tmp_path):
        app = _app(tmp_path)
        with pytest.raises(CliError) as ei:
            app._trade_revoke(["cred_does_not_exist"])
        assert ei.value.code == "E_NO_VALID_LEASE"
        assert ei.value.exit_code == 6

    def test_revoke_known_credential(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        issued = app._trade_lease([ref, "--to", "did:dsai:bob",
                                   "--purpose", "analysis", "--ttl", "24"])
        assert app._trade_revoke([issued["cap_id"]]) == {
            "revoked": issued["cap_id"]}
        assert app._trade_leases()["leases"] == []


# ----------------------------------------------------------------------
# 市场子命令：挂牌 / 需求 / 匹配 / 成交 / 落盘
# ----------------------------------------------------------------------
class TestCliMarket:
    def test_offer_demand_match_accept_flow_and_persistence(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        offer = app._trade_market([
            "offer", ref, "--purpose", "analysis", "--ttl", "24",
            "--limit", "5", "--terms", "grant"])
        lid = offer["offer_id"]
        assert offer["classification"] == "personal"
        assert app._trade_market(["offers"])["offers"][0]["listing_id"] == lid

        demand = app._trade_market([
            "demand", "--to", "did:dsai:bob", "--listing", lid,
            "--schema", "note", "--purpose", "analysis", "--ttl", "24",
            "--uses", "5"])
        oid = demand["demand_id"]
        matches = app._trade_market(["match"])["matches"]
        assert len(matches) == 1
        assert matches[0]["listing_id"] == lid

        cap_file = tmp_path / "cap.json"
        deal = app._trade_market([
            "accept", lid, oid, "--ttl", "24", "--limit", "5",
            "--save", str(cap_file)])
        assert deal["cap_id"] and deal["deal_id"]
        assert cap_file.is_file()
        assert app._trade_market(["deals"])["deals"][0]["deal_id"] == deal["deal_id"]

        # 持久化：重新构造平台（模拟重启）后挂牌 / 成交记录仍在
        p2 = app._market_platform()
        assert lid in p2.listings
        assert len(p2.deals) == 1

    def test_offer_duplicate_is_blocked(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        app._trade_market(["offer", ref, "--purpose", "analysis"])
        with pytest.raises(CliError) as ei:
            app._trade_market(["offer", ref, "--purpose", "analysis"])
        assert ei.value.code == "E_TRADE_BLOCKED"

    def test_offer_never_policy_blocked(self, tmp_path):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"x", classification="personal",
                            egress_policy="never", pii=[])
        with pytest.raises(CliError) as ei:
            app._trade_market(["offer", ref, "--purpose", "analysis"])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert "never" in ei.value.message

    def test_offer_claimed_classification_mismatch_blocked(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_market([
                "offer", ref, "--purpose", "analysis", "--ttl", "24",
                "--limit", "5", "--claim", "public", "--view", AGG_VIEW_JSON])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert "分类" in ei.value.message

    def test_offer_sensitive_requires_view(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_market(["offer", ref, "--purpose", "analysis",
                               "--ttl", "24", "--limit", "5"])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert "披露规格" in ei.value.message
        r = app._trade_market(["offer", ref, "--purpose", "analysis",
                               "--ttl", "24", "--limit", "5",
                               "--view", AGG_VIEW_JSON])
        assert r["classification"] == "sensitive"

    def test_withdraw_unknown_is_no_such_listing(self, tmp_path):
        app = _app(tmp_path)
        with pytest.raises(CliError) as ei:
            app._trade_market(["withdraw", "offer_missing"])
        assert ei.value.code == "E_NO_SUCH_LISTING"
        assert ei.value.exit_code == 6

    def test_withdraw_listing(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        lid = app._trade_market(["offer", ref, "--purpose", "analysis"])["offer_id"]
        assert app._trade_market(["withdraw", lid])["status"] == "withdrawn"

    def test_accept_missing_listing_is_no_such_listing(self, tmp_path):
        app = _app(tmp_path)
        with pytest.raises(CliError) as ei:
            app._trade_market(["accept", "offer_missing", "demand_missing"])
        assert ei.value.code == "E_NO_SUCH_LISTING"

    def test_accept_unmatched_is_blocked(self, tmp_path):
        """条件不相容的需求不能被 accept（成交前必须先过条件匹配）。"""
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        lid = app._trade_market(["offer", ref, "--purpose", "analysis"])["offer_id"]
        oid = app._trade_market([
            "demand", "--to", "did:dsai:bob", "--listing", lid,
            "--purpose", "modeling"])["demand_id"]
        with pytest.raises(CliError) as ei:
            app._trade_market(["accept", lid, oid])
        assert ei.value.code == "E_TRADE_BLOCKED"

    def test_unknown_market_subcommand_is_usage(self, tmp_path):
        app = _app(tmp_path)
        with pytest.raises(CliError) as ei:
            app._trade_market(["bogus"])
        assert ei.value.exit_code == 2

    def test_market_demands_lists_registered_orders(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        lid = app._trade_market(["offer", ref, "--purpose", "analysis"])["offer_id"]
        oid = app._trade_market([
            "demand", "--to", "did:dsai:bob", "--listing", lid,
            "--purpose", "analysis"])["demand_id"]
        out = app._trade_market(["demands"])
        assert [d["order_id"] for d in out["demands"]] == [oid]

    def test_cli_trade_audit_review_list_lease(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_personal(app.vault)
        lid = app._trade_market(["offer", ref, "--purpose", "analysis",
                                 "--ttl", "24", "--limit", "5"])["offer_id"]
        oid = app._trade_market([
            "demand", "--to", "did:dsai:bob", "--listing", lid,
            "--purpose", "analysis", "--ttl", "24", "--uses", "5"])["demand_id"]
        res = app._trade_market(["accept", lid, oid, "--ttl", "24", "--limit", "5"])
        lease = app._trade_lease([ref, "--to", "did:dsai:carol",
                                  "--purpose", "analysis", "--ttl", "24"])
        by_action = {}
        for action in ("REVIEW", "LIST", "LEASE"):
            rows = app.vault.audit_log(limit=50, action=action, ref=ref)
            assert rows, action
            by_action[action] = [json.loads(r["details"] or "{}") for r in rows]
        assert any(e.get("event") == "list" and e.get("offer_id") == lid
                   for e in by_action["LIST"])
        assert any(e.get("event") == "settle"
                   and e.get("credential_id") == res["cap_id"]
                   for e in by_action["LEASE"])
        assert any(e.get("event") == "issue"
                   and e.get("credential_id") == lease["cap_id"]
                   for e in by_action["LEASE"])

    def test_cli_blocked_error_carries_details(self, tmp_path):
        app = _app(tmp_path)
        ref = _put_pii(app.vault)
        with pytest.raises(CliError) as ei:
            app._trade_market(["offer", ref, "--purpose", "analysis",
                               "--ttl", "24", "--limit", "5"])
        d = ei.value.details
        assert d["passed"] is False
        assert any("披露规格" in b for b in d["blocks"])
        assert d["findings"]
