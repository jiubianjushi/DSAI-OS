#!/usr/bin/env python3
"""交易期 T3 — 交易界面后端契约测试。

覆盖面（对应 docs/trading-delivery-plan.md §5 T3）：

- 只读快照 ``GET /api/trade``：可挂牌 / 不可挂牌（``never`` 给原因）/ 挂牌 /
  需求 / 匹配 / 成交 / 凭证 / 台账，且**不泄露明文与视图内容**；
- 写端点：看合规、挂牌、撤回、登记需求、受理并授权、撤销凭证；
- 合规拦截时必须带具体 ``details.blocks/findings``，且不产生挂牌；
- 受理必须显式 ``confirm=true``；成交前复审失败不推进状态机；
- 凭证只能撤销、不能签发（没有签发端点，未知凭证撤销 404，确认串不匹配 400）；
- 走完一次「选条目 → 看合规 → 设条件 → 挂牌 → 收到需求 → 授权」，每步在
  ``access_log`` 找到 ``REVIEW`` / ``LIST`` / ``LEASE`` 记录；
- 重启（新建 UiServer）后挂牌 / 成交 / 撤销仍在。
"""

import json
import urllib.error
import urllib.request

import pytest

from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.ui_server import ApiError, UiServer


AGG_VIEW = {
    "kind": "aggregate", "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20,
    "dp": {"enabled": True, "epsilon": 1.0},
}
PII_TEXT = "张三 手机号 13812345678，邮箱 zhangsan@example.com"
SECRET_TEXT = "never-leave-this-device-7788"
PERSONAL_TEXT = "personal-note-4455"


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
    return vault.put("contact.txt", PII_TEXT.encode("utf-8"),
                     classification="sensitive", pii=["MOBILE", "EMAIL"])


def _put_personal(vault):
    return vault.put("note.txt", PERSONAL_TEXT.encode("utf-8"),
                     classification="personal", pii=[])


def _put_never(vault):
    return vault.put("secret.txt", SECRET_TEXT.encode("utf-8"),
                     classification="personal", egress_policy="never", pii=[])


@pytest.fixture
def app(tmp_path):
    return _app(tmp_path)


@pytest.fixture
def server(app):
    srv = UiServer(app)
    yield srv
    srv.stop()


def _post(server, path, obj):
    return server._api_write(path, {}, json.dumps(obj).encode("utf-8"),
                             "application/json")


def _snap(server):
    return server._api("/api/trade", {})


def _audit(app, action, ref=None):
    return app.vault.audit_log(limit=100, action=action, ref=ref)


def _audit_events(app, action):
    out = []
    for row in _audit(app, action):
        try:
            out.append((row.get("ref"), json.loads(row.get("details") or "{}")))
        except (TypeError, json.JSONDecodeError):
            out.append((row.get("ref"), {}))
    return out


# ----------------------------------------------------------------------
# 只读快照
# ----------------------------------------------------------------------
class TestTradeSnapshot:
    def test_tradable_and_blocked_with_reasons(self, app, server):
        personal = _put_personal(app.vault)
        sensitive = _put_pii(app.vault)
        never = _put_never(app.vault)

        snap = _snap(server)
        tradable_refs = {r["ref"] for r in snap["tradable_items"]}
        blocked = {r["ref"]: r for r in snap["blocked_items"]}

        assert tradable_refs == {personal, sensitive}
        assert never not in tradable_refs
        assert never in blocked
        assert any("never" in b for b in blocked[never]["blocks"])
        assert blocked[never]["egress_policy"] == "never"
        assert blocked[never]["tradable"] is False

        # 可挂牌条目附预检结论与价值档字段
        for row in snap["tradable_items"]:
            assert row["tradable"] is True
            assert row["blocks"] == []
            assert "value_band" in row and "value_label" in row
            assert "value_score" in row
        assert snap["counts"]["tradable"] == 2
        assert snap["counts"]["blocked"] == 1
        assert snap["counts"]["listings"] == 0

    def test_snapshot_never_exposes_plaintext_or_raw_views(self, app, server):
        ref = _put_pii(app.vault)
        offer = _post(server, "/api/write/trade/offer", {
            "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5,
            "view": AGG_VIEW,
        })
        lid = offer["listing_id"]
        _post(server, "/api/write/trade/demand", {
            "to": "did:dsai:buyer", "listing_id": lid, "purpose": "analysis",
            "ttl": 24, "uses": 5, "view": AGG_VIEW,
        })
        snap = _snap(server)
        blob = json.dumps(snap, ensure_ascii=False)

        for secret in (PII_TEXT, "13812345678", "zhangsan@example.com",
                       "group_by", "age_band"):
            assert secret not in blob
        # 原始 disclose / wanted_view 键已剥除，只剩报告与摘要
        assert '"wanted_view"' not in blob
        assert '"disclosure"' not in blob
        assert '"view"' not in blob
        assert snap["listings"][0]["disclosure_report"]["kinds"] == [
            "aggregate", "model_update"]
        assert snap["demands"][0]["wanted_view_kind"] == "aggregate"
        assert snap["demands"][0]["wanted_view_digest"].startswith("sha256:")


# ----------------------------------------------------------------------
# 看合规 / 挂牌 / 撤回
# ----------------------------------------------------------------------
class TestReviewAndOffer:
    def test_review_returns_findings_and_writes_review_audit(self, app, server):
        ref = _put_pii(app.vault)
        r = _post(server, "/api/write/trade/review", {
            "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5})
        assert r["passed"] is False
        assert any("披露规格" in b for b in r["blocks"])
        assert r["findings"]  # 具体发现，而不是只有「失败」
        assert any("sensitive" in f for f in r["findings"])

        ok = _post(server, "/api/write/trade/review", {
            "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5,
            "view": AGG_VIEW})
        assert ok["passed"] is True
        assert ok["blocks"] == []
        assert any("披露规格通过" in f for f in ok["findings"])
        rows = _audit(app, "REVIEW", ref)
        assert len(rows) >= 2

    def test_review_rejects_bad_arguments(self, app, server):
        ref = _put_personal(app.vault)
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/review", {
                "ref": ref, "purpose": "unknown"})
        assert ei.value.status == 400 and ei.value.code == "E_USAGE"
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/review", {
                "ref": ref, "purpose": "analysis", "ttl": 0})
        assert ei.value.status == 400 and ei.value.code == "E_USAGE"
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/review", {
                "ref": ref, "purpose": "analysis", "view": "not-an-object"})
        assert ei.value.status == 400 and ei.value.code == "E_USAGE"

    def test_offer_blocked_has_details_and_creates_no_listing(self, app, server):
        ref = _put_pii(app.vault)
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/offer", {
                "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5})
        exc = ei.value
        assert exc.status == 403 and exc.code == "E_TRADE_BLOCKED"
        assert exc.details and exc.details["passed"] is False
        assert any("披露规格" in b for b in exc.details["blocks"])
        assert exc.details["findings"]
        snap = _snap(server)
        assert snap["counts"]["listings"] == 0

    def test_offer_never_is_blocked_with_reason(self, app, server):
        ref = _put_never(app.vault)
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/offer", {
                "ref": ref, "purpose": "analysis"})
        assert ei.value.status == 403
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert any("never" in b for b in ei.value.details["blocks"])
        assert _snap(server)["counts"]["listings"] == 0

    def test_offer_listing_audit_and_withdraw(self, app, server):
        ref = _put_personal(app.vault)
        r = _post(server, "/api/write/trade/offer", {
            "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 3,
            "terms": "attribution", "domain": "demo"})
        lid = r["listing_id"]
        assert r["offer_id"] == lid
        assert r["classification"] == "personal"
        assert r["constraints"]["max_ttl_hours"] == 24
        assert r["constraints"]["max_uses"] == 3
        assert r["constraints"]["attribution_required"] is True

        # REVIEW（挂牌前审查）+ LIST（上架）都在 access_log
        assert _audit(app, "REVIEW", ref)
        list_events = [e for r0, e in _audit_events(app, "LIST") if r0 == ref]
        assert any(e.get("event") == "list" and e.get("offer_id") == lid
                   for e in list_events)

        snap = _snap(server)
        assert snap["counts"]["listings"] == 1
        listing = snap["listings"][0]
        assert listing["listing_id"] == lid
        assert listing["status"] == "open"
        assert "disclosure" not in listing
        rep = listing["disclosure_report"]
        assert set(rep) >= {"kinds", "min_group", "dp"}
        assert rep["min_group"] == 20

        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/withdraw", {
                "listing_id": "offer_missing"})
        assert ei.value.status == 404 and ei.value.code == "E_NO_SUCH_LISTING"

        w = _post(server, "/api/write/trade/withdraw", {"listing_id": lid})
        assert w["status"] == "withdrawn"
        listing = _snap(server)["listings"][0]
        assert listing["status"] == "withdrawn"
        list_events = [e for r0, e in _audit_events(app, "LIST") if r0 == ref]
        assert any(e.get("event") == "withdraw" and e.get("offer_id") == lid
                   for e in list_events)


# ----------------------------------------------------------------------
# 需求 / 匹配 / 受理 / 凭证撤销
# ----------------------------------------------------------------------
class TestDemandAcceptAndRevoke:
    def _offer_and_demand(self, server, ref, purpose="analysis", ttl=24,
                          uses=5, view=None):
        payload = {"ref": ref, "purpose": purpose, "ttl": ttl, "limit": uses}
        if view is not None:
            payload["view"] = view
        offer = _post(server, "/api/write/trade/offer", payload)
        lid = offer["listing_id"]
        d = {"to": "did:dsai:buyer", "listing_id": lid, "purpose": purpose,
             "ttl": ttl, "uses": uses,
             "accepts": {"attribution": False, "reciprocal": False}}
        if view is not None:
            d["view"] = view
        demand = _post(server, "/api/write/trade/demand", d)
        return lid, demand["demand_id"]

    def test_accept_requires_confirm_and_writes_lease_audit(self, app, server):
        ref = _put_personal(app.vault)
        lid, oid = self._offer_and_demand(server, ref)

        snap = _snap(server)
        assert len(snap["demands"]) == 1
        assert '"wanted_view"' not in json.dumps(snap, ensure_ascii=False)
        assert len(snap["matches"]) == 1
        assert snap["matches"][0]["listing_id"] == lid
        assert snap["matches"][0]["order_id"] == oid

        # 缺 confirm → 400，且不推进状态、不成交
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/accept", {
                "listing_id": lid, "demand_id": oid})
        assert ei.value.status == 400 and ei.value.code == "E_CONFIRM_REQUIRED"
        snap = _snap(server)
        assert snap["counts"]["deals"] == 0
        assert snap["counts"]["credentials"] == 0
        assert snap["listings"][0]["status"] == "open"
        assert not _audit(app, "LEASE", ref)

        res = _post(server, "/api/write/trade/accept", {
            "listing_id": lid, "demand_id": oid, "ttl": 24, "limit": 5,
            "confirm": True})
        cap_id = res["cap_id"]
        assert res["deal_id"] and res["offer_id"] == lid
        assert res["demand_id"] == oid

        snap = _snap(server)
        assert snap["counts"]["deals"] == 1
        assert snap["listings"][0]["status"] == "granted"
        assert snap["demands"][0]["status"] == "granted"
        deal = snap["deals"][0]
        assert deal["deal_id"] == res["deal_id"]
        assert deal["credential_id"] == cap_id
        assert deal["purpose"] == "analysis"
        cred = snap["credentials"][0]
        assert cred["cap_id"] == cap_id
        assert cred["active"] is True and cred["revoked"] is False
        assert cred["limit"] == 5 and cred["delivered"] == 0
        assert cred["remaining"] == 5
        assert cred["purpose"] == "analysis"
        assert any(e.get("event") == "issued"
                   for e in snap["ledger"])

        # 成交写 LEASE；整条流程三步审计都可查
        lease_events = [e for r0, e in _audit_events(app, "LEASE")
                        if r0 == ref]
        assert any(e.get("event") == "settle" and e.get("credential_id") == cap_id
                   for e in lease_events)
        assert _audit(app, "REVIEW", ref)
        assert _audit(app, "LIST", ref)

    def test_sensitive_settlement_recheck_blocks_and_keeps_state(self, app, server):
        ref = _put_pii(app.vault)
        lid, oid = self._offer_and_demand(server, ref, view=AGG_VIEW)

        snap = _snap(server)
        assert len(snap["matches"]) == 1
        listing = snap["listings"][0]
        assert listing["classification"] == "sensitive"
        assert listing["disclosure_report"]["min_group"] == 20
        assert listing["disclosure_report"]["dp"]["required"] is True

        # 超限的 limit 在成交前复审被拦下，不推进状态机、不记录成交
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/accept", {
                "listing_id": lid, "demand_id": oid,
                "ttl": 24, "limit": 50, "confirm": True})
        exc = ei.value
        assert exc.status == 403 and exc.code == "E_TRADE_BLOCKED"
        assert any("上限" in b or "次数" in b for b in exc.details["blocks"])
        assert exc.details["findings"]
        snap = _snap(server)
        assert snap["counts"]["deals"] == 0
        assert snap["listings"][0]["status"] == "open"
        assert snap["demands"][0]["status"] == "open"

        # 正常受理后：凭证带披露规格摘要，快照仍不泄露视图内容
        res = _post(server, "/api/write/trade/accept", {
            "listing_id": lid, "demand_id": oid,
            "ttl": 24, "limit": 5, "confirm": True})
        snap = _snap(server)
        cred = [c for c in snap["credentials"] if c["cap_id"] == res["cap_id"]][0]
        assert cred["view_kind"] == "aggregate"
        assert cred["view_digest"].startswith("sha256:")
        blob = json.dumps(snap, ensure_ascii=False)
        assert "group_by" not in blob
        assert "age_band" not in blob
        assert "13812345678" not in blob
        # 台账里也不留原始 view 字典
        for ev in snap["ledger"]:
            assert "view" not in ev
        issued = [ev for ev in snap["ledger"] if ev.get("event") == "issued"]
        assert issued and issued[0]["view_kind"] == "aggregate"
        assert issued[0]["view_digest"].startswith("sha256:")

    def test_unknown_listing_accept_is_404(self, app, server):
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/accept", {
                "listing_id": "offer_missing", "demand_id": "demand_x",
                "confirm": True})
        assert ei.value.status == 404 and ei.value.code == "E_NO_SUCH_LISTING"

    def test_revoke_only_and_unknown_is_404(self, app, server):
        ref = _put_personal(app.vault)
        lid, oid = self._offer_and_demand(server, ref)
        res = _post(server, "/api/write/trade/accept", {
            "listing_id": lid, "demand_id": oid, "ttl": 24, "limit": 5,
            "confirm": True})
        cap_id = res["cap_id"]

        # 界面没有签发端点
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/issue", {})
        assert ei.value.status == 404 and ei.value.code == "E_NOT_FOUND"

        # 未知凭证必须 404，不假装成功
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/cap/revoke", {
                "cap_id": "cred_does_not_exist", "confirm_id": "cred_does"})
        assert ei.value.status == 404 and ei.value.code == "E_NOT_FOUND"

        # 缺确认串 / 确认串不匹配
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/cap/revoke", {"cap_id": cap_id})
        assert ei.value.status == 400 and ei.value.code == "E_CONFIRM_REQUIRED"
        with pytest.raises(ApiError) as ei:
            _post(server, "/api/write/trade/cap/revoke", {
                "cap_id": cap_id, "confirm_id": "zzzzzzzz"})
        assert ei.value.status == 400 and ei.value.code == "E_CONFIRM_REQUIRED"

        short = cap_id[:8]
        out = _post(server, "/api/write/trade/cap/revoke", {
            "cap_id": cap_id, "confirm_id": short})
        assert out == {"revoked": cap_id}
        snap = _snap(server)
        cred = snap["credentials"][0]
        assert cred["cap_id"] == cap_id
        assert cred["revoked"] is True and cred["active"] is False
        assert cap_id in snap["revoked"]
        assert any(ev.get("event") == "revoked" and ev.get("id") == cap_id
                   for ev in snap["ledger"])

    def test_persistence_across_server_instances(self, app, server):
        ref = _put_personal(app.vault)
        lid, oid = self._offer_and_demand(server, ref)
        res = _post(server, "/api/write/trade/accept", {
            "listing_id": lid, "demand_id": oid, "ttl": 24, "limit": 5,
            "confirm": True})
        cap_id = res["cap_id"]
        _post(server, "/api/write/trade/cap/revoke", {
            "cap_id": cap_id, "confirm_id": cap_id[:8]})

        srv2 = UiServer(app)
        try:
            snap = _snap(srv2)
        finally:
            srv2.stop()
        assert snap["listings"][0]["listing_id"] == lid
        assert snap["listings"][0]["status"] == "granted"
        assert snap["deals"][0]["deal_id"] == res["deal_id"]
        assert snap["credentials"][0]["cap_id"] == cap_id
        assert snap["credentials"][0]["revoked"] is True
        assert snap["credentials"][0]["active"] is False


# ----------------------------------------------------------------------
# 真 HTTP 全流程（界面走的路径：token + 路由 + POST 序列化）
# ----------------------------------------------------------------------
class TestTradeHttpFlow:
    def _req(self, base, token, path, obj=None):
        url = base + path
        data = None
        headers = {"X-DSAI-Token": token}
        if obj is not None:
            data = json.dumps(obj).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=("POST" if obj is not None else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_full_ui_flow_over_real_http_with_audit_each_step(self, app):
        token = "trade-http-token-19"
        srv = UiServer(app, token=token, idle_timeout=30)
        srv.start(background=True)
        base = f"http://127.0.0.1:{srv.port}"
        try:
            ref = _put_personal(app.vault)
            never = _put_never(app.vault)

            # 1) 选条目：快照里 never 不在可挂牌列表，且给出原因
            st, body = self._req(base, token, "/api/trade")
            assert st == 200 and body["ok"] is True
            snap = body["data"]
            assert [x["ref"] for x in snap["tradable_items"]] == [ref]
            blocked = [x for x in snap["blocked_items"] if x["ref"] == never]
            assert blocked and any("never" in b for b in blocked[0]["blocks"])

            # 2) 看合规 → REVIEW 审计
            st, body = self._req(base, token, "/api/write/trade/review", {
                "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5})
            assert st == 200 and body["data"]["passed"] is True
            assert _audit(app, "REVIEW", ref)

            # 3) 设条件 + 挂牌 → LIST 审计
            st, body = self._req(base, token, "/api/write/trade/offer", {
                "ref": ref, "purpose": "analysis", "ttl": 24, "limit": 5,
                "terms": "attribution"})
            assert st == 200
            lid = body["data"]["listing_id"]
            assert any(e.get("event") == "list"
                       for _, e in _audit_events(app, "LIST") if _ == ref)

            # never 条目真实 HTTP 上也是 403 + 具体 blocks（不是 500 / 空失败）
            st, body = self._req(base, token, "/api/write/trade/offer", {
                "ref": never, "purpose": "analysis"})
            assert st == 403
            assert body["error"]["code"] == "E_TRADE_BLOCKED"
            assert any("never" in b for b in body["error"]["details"]["blocks"])

            # 4) 收到需求
            st, body = self._req(base, token, "/api/write/trade/demand", {
                "to": "did:dsai:buyer-http", "listing_id": lid,
                "purpose": "analysis", "ttl": 24, "uses": 5,
                "accepts": {"attribution": True, "reciprocal": False}})
            assert st == 200
            oid = body["data"]["demand_id"]
            st, body = self._req(base, token, "/api/trade")
            assert st == 200
            assert len(body["data"]["matches"]) == 1

            # 5) 授权：缺 confirm 400；带 confirm 成交 → LEASE 审计
            st, body = self._req(base, token, "/api/write/trade/accept", {
                "listing_id": lid, "demand_id": oid})
            assert st == 400 and body["error"]["code"] == "E_CONFIRM_REQUIRED"
            st, body = self._req(base, token, "/api/write/trade/accept", {
                "listing_id": lid, "demand_id": oid,
                "ttl": 24, "limit": 5, "confirm": True})
            assert st == 200
            cap_id = body["data"]["cap_id"]
            assert any(e.get("event") == "settle"
                       and e.get("credential_id") == cap_id
                       for _, e in _audit_events(app, "LEASE") if _ == ref)

            # 每步都能在 access_log 找到 REVIEW / LIST / LEASE
            for action in ("REVIEW", "LIST", "LEASE"):
                assert _audit(app, action, ref), action

            # 6) 只撤销：缺/错确认串 400，正确确认串成功
            st, body = self._req(base, token, "/api/write/trade/cap/revoke", {
                "cap_id": cap_id, "confirm_id": "zzzzzzzz"})
            assert st == 400 and body["error"]["code"] == "E_CONFIRM_REQUIRED"
            st, body = self._req(base, token, "/api/write/trade/cap/revoke", {
                "cap_id": cap_id, "confirm_id": cap_id[:8]})
            assert st == 200 and body["data"] == {"revoked": cap_id}
        finally:
            srv.stop()


# ----------------------------------------------------------------------
# 前端静态契约
# ----------------------------------------------------------------------
def test_ui_trade_view_contract_in_static_assets():
    import dsai.ui_web as w

    assert 'id="view-trade"' in w.HTML
    assert 'data-view="trade"' in w.HTML
    assert "签发授权凭证只在终端做" in w.HTML
    assert "视图内容不会出现在这里" in w.HTML
    for path in ("/api/write/trade/review", "/api/write/trade/offer",
                 "/api/write/trade/withdraw", "/api/write/trade/demand",
                 "/api/write/trade/accept", "/api/write/trade/cap/revoke"):
        assert path in w.JS
    # 界面只撤销、不签发；合规拦截后没有「仍然挂牌」逃生按钮
    assert "/api/write/trade/issue" not in w.JS
    assert "仍然挂牌" not in w.HTML and "仍然挂牌" not in w.JS
    assert "只有撤销" in w.JS or "没有签发按钮" in w.HTML
