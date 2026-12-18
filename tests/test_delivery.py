#!/usr/bin/env python3
"""交易期 T4 — 双主体真实链路测试（Delivery / 信封 / 离线 bundle 只装视图）。

验收面（docs/trading-delivery-plan.md §5 T4）：
- 两台「机器」两个 DID：A 挂牌 → B 提需求 → 条件匹配 → A 签发 → B 在线取结果；
- 全链路抓包 + 两端落盘：没有任何一次传输/台账包含原始条目字节；
- 断网后凭证不可用；A 撤销后 B 的下一次请求立即被拒并写 refused 回执；
- 次数守恒：并发 20 个请求打 limit=10 的 Grant 恰好 10 成功、seq 无空洞重复；
- 交易信封 listing / demand / match 跨端签名交换与拒收；
- 离线 bundle 只装受限视图 + 凭证引用（须 channel=offline，在线凭证不可导出）；
- 跨端入口强制能力校验（cap=["mutate"] 不得交付）。
"""

import hashlib
import json
import random
import socket
import socketserver
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from dsai.cli import DSAIOS
from dsai.cli_contract import CliError
from dsai.core.capability import Capability
from dsai.core.identity import SovereignIdentity
from dsai.core.udi import UDI
from dsai.core.vault import DataVault
from dsai.trading.delivery import (
    DeliveryClient,
    DeliveryServer,
    DeliveryService,
    DeliveryUnreachable,
    ViewRejected,
    execute_view,
)
from dsai.trading.disclosure import view_digest
from dsai.trading.lease import (
    EVENT_DELIVERED,
    EVENT_ISSUED,
    EVENT_REFUSED,
    EVENT_REVOKED,
    LeaseManager,
    lease_channel,
    lease_necessity,
    necessity_digest,
)

RAW_MARKER = "RAW_SECRET_MARKER_9f3a"

AGG_VIEW = {
    "kind": "aggregate",
    "group_by": ["age_band"],
    "metrics": [{"name": "count"}, {"name": "avg", "field": "cost"}],
    "min_group": 20,
}
AGG_JSON = json.dumps(AGG_VIEW, ensure_ascii=False)


def _records():
    rows = []
    for i in range(40):
        rows.append({
            "age_band": "60-69" if i < 20 else "30-39",
            "cost": 100 + i,
            "name": f"patient-{i}",
            "note": f"{RAW_MARKER}-{i}",
        })
    return rows


def _full_app(tmp_path, name):
    """一台「机器」：独立身份 + 保险箱（同在身份目录，与 CLI 路径一致）。"""
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / name / "ident"))
    s.register("pw-" + name)
    vault = DataVault(s.data_dir, s.get_master_key())
    app.identity = s
    app.vault = vault
    app.udi = UDI(vault)
    app.ai = None
    return app


def _put_records(app):
    raw = json.dumps(_records(), ensure_ascii=False).encode("utf-8")
    return app.vault.put(
        "records", raw, classification="personal", name="visits.json",
        mime="application/json", summary="住院记录", pii=[])


def _lease_paths(app):
    meta = app.identity.data_dir / ".meta"
    return {
        "revocation_path": meta / "revocations.json",
        "usage_path": meta / "usage.json",
        "ledger_path": meta / "leases.json",
    }


def _issue(app, ref, buyer, *, view=AGG_VIEW, limit=5, ttl=24,
           channel="online", necessity=None, cap=None, now=None):
    lm = LeaseManager(app.identity, **_lease_paths(app))
    cred = lm.issue(
        buyer, ref, purpose="analysis", ttl_hours=ttl, limit=limit,
        terms={"basis": "grant"}, view_spec=view, channel=channel,
        necessity=necessity, cap=cap, now=now)
    return cred, lm


class _ProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, target_host, target_port):
        self.target_host = target_host
        self.target_port = target_port
        self.requests = []
        self.responses = []
        self._lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _ProxyHandler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def start(self):
        self._thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.05},
            daemon=True)
        self._thread.start()
        return self

    def stop(self):
        try:
            self.shutdown()
        finally:
            self.server_close()

    def wire(self):
        return b"".join(self.requests) + b"".join(self.responses)


class _ProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        srv = self.server
        up = socket.create_connection((srv.target_host, srv.target_port),
                                      timeout=15)

        def pump(src, dst, bucket):
            try:
                while True:
                    chunk = src.recv(65536)
                    if not chunk:
                        break
                    with srv._lock:
                        bucket.append(chunk)
                    dst.sendall(chunk)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        t = threading.Thread(
            target=pump, args=(self.request, up, srv.requests), daemon=True)
        t.start()
        pump(up, self.request, srv.responses)
        t.join(timeout=3)
        try:
            up.close()
        except OSError:
            pass


@pytest.fixture
def pair(tmp_path):
    a = _full_app(tmp_path, "A")
    b = _full_app(tmp_path, "B")
    ref = _put_records(a)
    return {"a": a, "b": b, "ref": ref, "tmp": tmp_path}


# ----------------------------------------------------------------------
# 验收主链路：A 挂牌 → B 需求 → 匹配 → A 签发 → B 在线取结果
# ----------------------------------------------------------------------
class TestOnlineAcceptance:
    def test_full_two_party_flow_with_wire_capture(self, tmp_path):
        a = _full_app(tmp_path, "A")
        b = _full_app(tmp_path, "B")
        ref = _put_records(a)
        assert RAW_MARKER.encode() in a.vault.get(ref)   # 源数据确实含原文标记

        # A 挂牌（Offer：无正文、无价格）
        offer = a._trade_market_offer([
            ref, "--purpose", "analysis", "--ttl", "24", "--limit", "5",
            "--terms", "grant", "--view", AGG_JSON,
        ])
        lid = offer["offer_id"]
        assert offer["classification"] == "personal"

        # 交易信封：A 导出 listing → B 导入
        listing_env = tmp_path / "listing.env.json"
        a._trade_envelope(["export", "listing", lid, "--to", b.identity.did,
                           "--out", str(listing_env)])
        assert b._trade_envelope(["import", str(listing_env)])["imported"] is True

        # B 提需求（Demand：用途/期限/次数/期望视图/必要性声明）→ 信封 → A 导入
        necessity = {"age_band": "分组统计住院时长", "cost": "看住院花费差异"}
        dem = b._trade_market_demand([
            "--to", b.identity.did, "--listing", lid, "--purpose", "analysis",
            "--ttl", "24", "--uses", "5", "--view", AGG_JSON,
            "--necessity", json.dumps(necessity, ensure_ascii=False),
        ])
        oid = dem["demand_id"]
        demand_env = tmp_path / "demand.env.json"
        b._trade_envelope(["export", "demand", oid, "--to", a.identity.did,
                           "--out", str(demand_env)])
        assert a._trade_envelope(["import", str(demand_env)])["imported"] is True

        # 条件匹配（纯函数 R1–R7，不排序、无价格）
        matches = a._trade_market_match([])
        assert any(m["listing_id"] == lid and m["order_id"] == oid
                   for m in matches["matches"])

        # A 签发 Grant（成交记录落盘），交给 B
        cap_path = tmp_path / "cap.json"
        acc = a._trade_market_accept([
            lid, oid, "--ttl", "24", "--limit", "5",
            "--save", str(cap_path),
        ])
        cap_id = acc["cap_id"]
        assert acc["channel"] == "online"
        assert acc["view_digest"] == view_digest(AGG_VIEW)
        issue_events = [
            e for e in a.vault.audit_log(limit=200)
            if e.get("action") == "LEASE" and e.get("ref") == ref
        ]
        assert any(json.loads(x.get("details") or "{}").get("event") == "settle"
                   for x in issue_events)

        # A 开临时端点；B 通过抓包代理请求交付
        service = DeliveryService(a.vault, a.identity)
        server = DeliveryServer(service, host="127.0.0.1", port=0,
                                ttl_seconds=30).start_background()
        proxy = _ProxyServer("127.0.0.1", server.port).start()
        try:
            out_file = tmp_path / "delivered.json"
            res = b._trade_fetch([proxy.url, "--cap", str(cap_path),
                                  "--out", str(out_file)])
        finally:
            proxy.stop()
            server.stop()

        assert res["decision"] == "delivered"
        receipt = res["receipt"]
        assert receipt["grant_id"] == cap_id
        assert receipt["seq"] == 1 and receipt["remaining"] == 4
        assert receipt["channel"] == "online"
        assert receipt["view_digest"] == view_digest(AGG_VIEW)
        assert receipt["rows"] == 2
        assert receipt["result_digest"] == (
            "sha256:" + hashlib.sha256(out_file.read_bytes()).hexdigest())

        view = json.loads(out_file.read_text("utf-8"))
        groups = {g["age_band"]: g for g in view["groups"]}
        assert groups["60-69"]["count"] == 20
        assert groups["30-39"]["count"] == 20
        assert abs(groups["60-69"]["avg"] - 109.5) < 1e-6
        assert abs(groups["30-39"]["avg"] - 129.5) < 1e-6

        # 抓包双向断言：没有任何一次传输包含原始条目字节
        wire = proxy.wire()
        assert b"POST /delivery" in wire
        assert RAW_MARKER.encode() not in wire
        assert b"patient-" not in wire
        assert b"visits.json" not in wire
        assert b"RAW_SECRET" not in wire

        # 两端落盘断言：台账 / 结果文件 / 审计日志都不含原始条目字节
        ledger_text = (a.identity.data_dir / ".meta" / "leases.json").read_text("utf-8")
        assert cap_id in ledger_text and RAW_MARKER not in ledger_text
        assert "patient-" not in ledger_text
        assert RAW_MARKER not in out_file.read_text("utf-8")
        audit_blob = json.dumps(a.vault.audit_log(limit=300), ensure_ascii=False,
                                default=str)
        assert RAW_MARKER not in audit_blob
        # 审计里有交付事件（deliver），但没有明文
        lease_audits = [e for e in a.vault.audit_log(limit=300)
                        if e.get("action") == "LEASE"]
        assert any(json.loads(x.get("details") or "{}").get("event") == "deliver"
                   for x in lease_audits)

        # 断网（端点停止）后凭证不可用：下一次请求不可达，且不消耗次数
        gone_url = server.url.replace(str(server.port), str(server.port))
        with pytest.raises(CliError) as ei:
            b._trade_fetch([gone_url, "--cap", str(cap_path)])
        assert ei.value.code == "E_DELIVERY_UNREACHABLE"
        assert ei.value.exit_code == 1
        events = service.lease_manager.list_events(cap_id)
        assert sum(1 for e in events if e["event"] == EVENT_DELIVERED) == 1

    def test_cli_serve_once_then_fetch(self, tmp_path, capsys):
        a = _full_app(tmp_path, "A")
        b = _full_app(tmp_path, "B")
        ref = _put_records(a)
        cap, _lm = _issue(a, ref, b.identity.did, limit=2)
        cap_path = tmp_path / "cap.json"
        cap_path.write_text(cap.to_json(), encoding="utf-8")

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        holder = {}

        def run_serve():
            holder["r"] = a._trade_serve(
                ["--port", str(port), "--ttl", "15", "--once"])

        t = threading.Thread(target=run_serve, daemon=True)
        t.start()
        deadline = time.time() + 10
        ready = False
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/health", timeout=0.5) as r:
                    info = json.loads(r.read().decode("utf-8"))
                    if info.get("did") == a.identity.did:
                        ready = True
                        break
            except Exception:
                time.sleep(0.05)
        assert ready, "交付端点未启动"
        out_file = tmp_path / "out.json"
        res = b._trade_fetch([f"http://127.0.0.1:{port}", "--cap",
                              str(cap_path), "--out", str(out_file)])
        assert res["decision"] == "delivered"
        t.join(timeout=10)
        assert not t.is_alive()
        assert holder["r"]["served"] == 1
        assert holder["r"]["url"].startswith("http://127.0.0.1:")


# ----------------------------------------------------------------------
# 跨端核销：撤销立即生效 / 过期 / 次数守恒 / 入口校验
# ----------------------------------------------------------------------
class TestCrossEndpointRevocationAndLimits:
    def test_revoke_immediately_refuses_next_request_and_writes_receipt(
            self, pair):
        a, b, ref, tmp = pair["a"], pair["b"], pair["ref"], pair["tmp"]
        cap, _lm = _issue(a, ref, b.identity.did, limit=5)
        service = DeliveryService(a.vault, a.identity)
        server = DeliveryServer(service, ttl_seconds=30).start_background()
        client = DeliveryClient(b.identity)
        try:
            r1 = client.fetch(server.url, cap)
            assert r1["decision"] == "delivered"
            assert r1["receipt"]["seq"] == 1

            # A 在「另一台」（独立 LeaseManager 实例）撤销 → 写撤销注册表+台账
            a._trade_revoke([cap.id()])

            r2 = client.fetch(server.url, cap)
            assert r2["decision"] == "refused"
            assert "已撤销" in r2["reason"]
            assert r2["receipt"]["decision"] == "refused"
            assert r2["receipt"]["grant_id"] == cap.id()
            # 拒绝不消耗次数：仍然只交付过 1 次
            assert service.lease_manager.usage.used(cap.id()) == 1

            events = service.lease_manager.list_events(cap.id())
            kinds = [e["event"] for e in events]
            assert EVENT_ISSUED in kinds and EVENT_DELIVERED in kinds
            assert EVENT_REVOKED in kinds and EVENT_REFUSED in kinds
            refused = [e for e in events if e["event"] == EVENT_REFUSED]
            assert refused[-1]["reason"] == "已撤销"
            assert refused[-1]["receipt_id"].startswith("rcpt_")
            assert refused[-1]["decision"] == "refused"
        finally:
            server.stop()

    def test_expired_grant_fails_at_endpoint(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        past = datetime.now(timezone.utc) - timedelta(hours=2)
        cap, _lm = _issue(a, ref, b.identity.did, ttl=1, limit=2, now=past)
        service = DeliveryService(a.vault, a.identity)
        res = service.handle_request(DeliveryClient.build_request(cap))
        assert res["decision"] == "refused"
        assert "已过期" in res["reason"]
        assert res["receipt"]["decision"] == "refused"
        assert service.lease_manager.usage.used(cap.id()) == 0

    def test_missing_view_capability_and_channel_rejected(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        service = DeliveryService(a.vault, a.identity)

        no_view, _ = _issue(a, ref, b.identity.did, view=None)
        r = service.handle_request(DeliveryClient.build_request(no_view))
        assert r["decision"] == "refused"
        assert "披露规格" in r["reason"]          # M3 无规格不交付

        mutate, _ = _issue(a, ref, b.identity.did, cap=["mutate"])
        r = service.handle_request(DeliveryClient.build_request(mutate))
        assert r["decision"] == "refused"
        assert "compute" in r["reason"]            # #9 跨端强制能力校验

        offline, _ = _issue(a, ref, b.identity.did, channel="offline")
        r = service.handle_request(DeliveryClient.build_request(offline))
        assert r["decision"] == "refused"
        assert "offline" in r["reason"]

    def test_tampered_request_view_and_grant_rejected(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        cap, _lm = _issue(a, ref, b.identity.did, limit=2)
        service = DeliveryService(a.vault, a.identity)

        looser = {"kind": "record_view",
                  "fields": [{"name": "note", "transform": "mask"}]}
        r = service.handle_request(
            DeliveryClient.build_request(cap, view_spec=looser))
        assert r["decision"] == "refused"
        assert "不一致" in r["reason"]
        assert service.lease_manager.usage.used(cap.id()) == 0   # 未核销

        tampered = Capability.from_dict(cap.to_dict())
        tampered.cav = [c if c.get("op") != "view" else
                        {"op": "view", "value": looser} for c in tampered.cav]
        r = service.handle_request(DeliveryClient.build_request(tampered))
        assert r["decision"] == "refused"
        assert "验签失败" in r["reason"]

    def test_concurrent_requests_conserve_uses(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        cap, _lm = _issue(a, ref, b.identity.did, limit=10)
        service = DeliveryService(a.vault, a.identity)
        server = DeliveryServer(service, ttl_seconds=60).start_background()
        client = DeliveryClient(b.identity)
        try:
            def one(_):
                try:
                    return client.fetch(server.url, cap, timeout=30)
                except Exception as exc:  # 不应发生：拒绝也是合法响应
                    return {"decision": "error", "reason": str(exc)}

            with ThreadPoolExecutor(max_workers=20) as pool:
                outs = list(pool.map(one, range(20)))
        finally:
            server.stop()

        delivered = [o for o in outs if o["decision"] == "delivered"]
        refused = [o for o in outs if o["decision"] == "refused"]
        assert len(delivered) == 10, [o.get("reason") for o in outs]
        assert len(refused) == 10
        seqs = sorted(o["receipt"]["seq"] for o in delivered)
        assert seqs == list(range(1, 11))
        assert all("次数用尽" in o["reason"] for o in refused)

        events = service.lease_manager.list_events(cap.id())
        d_events = [e for e in events if e["event"] == EVENT_DELIVERED]
        assert sorted(e["seq"] for e in d_events) == list(range(1, 11))
        used = service.lease_manager.usage.used(cap.id())
        assert used == 10
        assert cap.limit == used + 0    # limit == delivered + remaining
        assert service.lease_manager.remaining_uses(cap) == 0
        # 拒绝回执也写（10 条），且都不含明文
        refused_events = [e for e in events if e["event"] == EVENT_REFUSED]
        assert len(refused_events) == 10
        blob = json.dumps(events, ensure_ascii=False)
        assert RAW_MARKER not in blob and "patient-" not in blob


# ----------------------------------------------------------------------
# 视图执行（先判能不能给，再算怎么给）
# ----------------------------------------------------------------------
class TestExecuteView:
    def test_aggregate_suppresses_small_groups_and_never_leaks_dropped_fields(self):
        records = ([{"age_band": "a", "cost": i, "note": RAW_MARKER}
                    for i in range(20)]
                   + [{"age_band": "b", "cost": 50, "note": RAW_MARKER}
                      for _ in range(5)])
        ex = execute_view(AGG_VIEW, records, classification="personal",
                          purpose="analysis")
        parsed = json.loads(ex["data"].decode("utf-8"))
        assert [g["age_band"] for g in parsed["groups"]] == ["a"]
        assert parsed["groups"][0]["count"] == 20
        assert ex["proof"]["mode"] == "view"
        assert ex["proof"]["reversible"] is False
        assert RAW_MARKER.encode() not in ex["data"]
        assert ex["result_digest"] == (
            "sha256:" + hashlib.sha256(ex["data"]).hexdigest())

    def test_sensitive_aggregate_forces_dp(self):
        view = {"kind": "aggregate", "group_by": ["band"],
                "metrics": [{"name": "count"}], "min_group": 20,
                "dp": {"epsilon": 1.0}}
        records = [{"band": "x", "note": RAW_MARKER} for _ in range(25)]
        ex = execute_view(view, records, classification="sensitive",
                          purpose="analysis", rng=random.Random(7))
        parsed = json.loads(ex["data"].decode("utf-8"))
        assert parsed["dp"]["epsilon"] == 1.0
        assert len(parsed["groups"]) == 1
        assert RAW_MARKER.encode() not in ex["data"]

    def test_record_view_transform_and_direct_identifier_rejected(self):
        view = {"kind": "record_view",
                "fields": [{"name": "city", "transform": "mask"}]}
        recs = [{"city": "Hangzhou", "note": RAW_MARKER}]
        ex = execute_view(view, recs, classification="personal",
                          purpose="analysis")
        parsed = json.loads(ex["data"].decode("utf-8"))
        assert parsed["records"] == [{"city": "H******u"}]
        assert RAW_MARKER.encode() not in ex["data"]

        bad = {"kind": "record_view",
               "fields": [{"name": "name", "transform": "mask"}]}
        with pytest.raises(ViewRejected):
            execute_view(bad, recs, classification="personal",
                         purpose="analysis")
        # 未带 transform 的非 public 字段也拒
        with pytest.raises(ViewRejected):
            execute_view({"kind": "record_view", "fields": ["city"]},
                         recs, classification="personal", purpose="analysis")


# ----------------------------------------------------------------------
# 交易信封（F67）：listing / demand / match 签名交换与拒收
# ----------------------------------------------------------------------
class TestEnvelopes:
    def test_envelope_roundtrip_tamper_and_recipient_checks(self, tmp_path):
        a = _full_app(tmp_path, "A")
        b = _full_app(tmp_path, "B")
        c = _full_app(tmp_path, "C")
        ref = _put_records(a)
        offer = a._trade_market_offer([
            ref, "--purpose", "analysis", "--ttl", "24", "--limit", "5",
            "--terms", "attribution", "--view", AGG_JSON,
        ])
        lid = offer["offer_id"]
        env_file = tmp_path / "listing.env.json"
        out = a._trade_envelope(["export", "listing", lid, "--to",
                                 b.identity.did, "--out", str(env_file)])
        assert out["kind"] == "listing" and out["sender_did"] == a.identity.did
        assert RAW_MARKER not in env_file.read_text("utf-8")

        peek = b._trade_envelope(["peek", str(env_file)])
        assert peek["sender_did"] == a.identity.did and peek["kind"] == "listing"
        imp = b._trade_envelope(["import", str(env_file)])
        assert imp["imported"] is True
        dup = b._trade_envelope(["import", str(env_file)])
        assert dup["imported"] is False and dup["duplicate"] is True

        # 篡改 payload（签名失效）→ E_ENVELOPE_INVALID
        data = json.loads(env_file.read_text("utf-8"))
        data["payload"]["classification"] = "public"
        bad = tmp_path / "bad.env.json"
        bad.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(CliError) as ei:
            b._trade_envelope(["import", str(bad)])
        assert ei.value.code == "E_ENVELOPE_INVALID"

        # B 需求 → 信封 → C 不能收（收件人不是它）
        dem = b._trade_market_demand([
            "--to", b.identity.did, "--listing", lid, "--purpose", "analysis",
            "--ttl", "24", "--uses", "5", "--view", AGG_JSON,
            "--accept-attribution",
        ])
        df = tmp_path / "demand.env.json"
        b._trade_envelope(["export", "demand", dem["demand_id"], "--to",
                           a.identity.did, "--out", str(df)])
        with pytest.raises(CliError) as ei:
            c._trade_envelope(["import", str(df)])
        assert ei.value.code == "E_ENVELOPE_INVALID"
        assert a._trade_envelope(["import", str(df)])["imported"] is True

        # match 信封：A 预览/导出 → B 导入
        pair = a._market_platform().check_pair(lid, dem["demand_id"])
        assert pair["ok"] is True
        mf = tmp_path / "match.env.json"
        a._trade_envelope(["export", "match", lid, dem["demand_id"], "--to",
                           b.identity.did, "--out", str(mf)])
        assert b._trade_envelope(["import", str(mf)])["imported"] is True
        imported = b._market_platform().list_imported_matches()
        assert imported and imported[0]["listing_id"] == lid
        assert imported[0]["order_id"] == dem["demand_id"]

        # 冒名：B 拿 listing 信封改 sender? 直接验证信封签发来源不匹配被拒
        from dsai.trading.envelope import build_envelope, verify_envelope, \
            EnvelopeInvalid
        forged = build_envelope("listing", {"seller_did": a.identity.did},
                                identity=b.identity)
        with pytest.raises(ValueError) as ei2:
            a._market_platform().import_envelope(
                forged, local_did=a.identity.did)
        assert "不一致" in str(ei2.value)
        # 坏格式
        with pytest.raises(EnvelopeInvalid):
            verify_envelope({"format": "nope"})

    def test_local_envelope_export_requires_ownership(self, pair):
        a, b, ref, tmp = pair["a"], pair["b"], pair["ref"], pair["tmp"]
        ref_b = _put_records(b)
        offer = b._trade_market_offer([
            ref_b, "--purpose", "analysis", "--ttl", "24", "--limit", "5",
            "--terms", "grant", "--view", AGG_JSON,
        ])
        # B 导出 listing 信封 → A 导入后，A 也不能把对方的挂牌当本机的再导出
        env_file = tmp / "b-listing.env.json"
        b._trade_envelope(["export", "listing", offer["offer_id"], "--to",
                           a.identity.did, "--out", str(env_file)])
        assert a._trade_envelope(["import", str(env_file)])["imported"] is True
        with pytest.raises(CliError) as ei:
            a._trade_envelope(["export", "listing", offer["offer_id"],
                               "--to", a.identity.did,
                               "--out", str(tmp / "x.json")])
        assert ei.value.code == "E_TRADE_BLOCKED"


# ----------------------------------------------------------------------
# 离线 bundle（F48）：只装受限视图 + 凭证引用
# ----------------------------------------------------------------------
class TestOfflineBundleViewsOnly:
    def test_offline_bundle_carries_views_only_and_needs_offline_channel(
            self, pair):
        a, b, ref, tmp = pair["a"], pair["b"], pair["ref"], pair["tmp"]

        # 在线通道凭证不能导出离线 bundle（落地不可召回 ≠ 在线撤销立即生效）
        online_cap = tmp / "online-cap.json"
        a._trade_lease([
            ref, "--to", b.identity.did, "--purpose", "analysis",
            "--ttl", "24", "--limit", "2", "--terms", "grant",
            "--view", AGG_JSON, "--channel", "online",
            "--save", str(online_cap),
        ])
        with pytest.raises(CliError) as ei:
            a._trade_export_bundle([
                ref, "--to", b.identity.did, "--purpose", "analysis",
                "--cap", str(online_cap), "--out", str(tmp / "b1"),
            ])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert "channel=offline" in ei.value.message

        # offline 凭证（带必要性声明）
        nec = {"age_band": "分层", "cost": "住院花费"}
        off_cap = tmp / "offline-cap.json"
        lease_res = a._trade_lease([
            ref, "--to", b.identity.did, "--purpose", "analysis",
            "--ttl", "24", "--limit", "2", "--terms", "grant",
            "--view", AGG_JSON, "--channel", "offline",
            "--necessity", json.dumps(nec, ensure_ascii=False),
            "--save", str(off_cap),
        ])
        assert lease_res["channel"] == "offline"
        assert lease_res["necessity_digest"].startswith("sha256:")
        cap = Capability.from_json(off_cap.read_text("utf-8"))
        assert lease_channel(cap) == "offline"
        assert lease_necessity(cap) == lease_res["necessity_digest"]

        out_dir = tmp / "bundle"
        res = a._trade_export_bundle([
            ref, "--to", b.identity.did, "--purpose", "analysis",
            "--cap", str(off_cap), "--out", str(out_dir), "--no-reshare",
        ])
        assert res["items"] == 1 and res["channel"] == "offline"
        assert res["view_kind"] == "aggregate"
        assert res["view_digest"] == view_digest(AGG_VIEW)

        manifest = json.loads((out_dir / "MANIFEST.json").read_text("utf-8"))
        item = manifest["items"][0]
        assert item["view_kind"] == "aggregate"
        assert item["view_digest"] == view_digest(AGG_VIEW)
        assert manifest["license"]["channel"] == "offline"
        assert manifest["license"]["no_reshare"] is True

        # 磁盘上任何文件都没有原始条目字节
        for p in out_dir.rglob("*"):
            if p.is_file():
                blob = p.read_bytes()
                assert RAW_MARKER.encode() not in blob
                assert b"patient-" not in blob

        # A 的台账：签发记 channel/necessity_digest，导出记 delivered(channel=offline)
        lm = LeaseManager(a.identity, **_lease_paths(a))
        events = lm.list_events(res["cap_id"])
        issued = [e for e in events if e["event"] == EVENT_ISSUED][0]
        assert issued["channel"] == "offline"
        assert issued["necessity"] == nec
        assert issued["necessity_digest"] == lease_res["necessity_digest"]
        delivered = [e for e in events if e["event"] == EVENT_DELIVERED][0]
        assert delivered["channel"] == "offline"
        assert delivered["seq"] == 1 and delivered["remaining"] == 1
        assert delivered["view_digest"] == view_digest(AGG_VIEW)

        # B 导入：入站隔离落库到 /ingress/<did8>、shared、gated、no-reshare
        imp = b._trade_import_bundle([str(out_dir)])
        assert len(imp["imported"]) == 1
        ref_b = imp["imported"][0]["ref"]
        meta_b = b.vault.get_meta(ref_b)
        assert meta_b["path"].startswith("/ingress/")
        assert meta_b["classification"] == "shared"
        assert meta_b["egress_policy"] == "gated"
        assert "ingress" in meta_b["tags"]
        assert "no-reshare" in meta_b["tags"]
        view_bytes = b.vault.get(ref_b)
        parsed = json.loads(view_bytes.decode("utf-8"))
        assert parsed["kind"] == "aggregate"
        assert all("age_band" in g and "count" in g for g in parsed["groups"])
        assert RAW_MARKER.encode() not in view_bytes
        assert b"patient-" not in view_bytes

    def test_bundle_rejects_items_without_view_and_import_rejects_resaved_raw(
            self, tmp_path):
        from dsai.trading.bundle import (
            export_bundle, import_bundle, manifest_digest, _canonical,
            MANIFEST_NAME, SUMS_NAME,
        )
        a = _full_app(tmp_path, "A")
        b = _full_app(tmp_path, "B")

        good_item = {
            "ref8": "abcd1234", "name": "v.json", "mime": "application/json",
            "path": "/", "summary": "view", "data": b'{"kind":"aggregate"}',
            "view_kind": "aggregate", "view_digest": view_digest(AGG_VIEW),
            "proof": {"mode": "view", "view_kind": "aggregate",
                      "view_digest": view_digest(AGG_VIEW),
                      "pii_masked": 0, "pii_types": [],
                      "risk_level": "low", "reversible": False, "note": "x"},
        }
        no_view = dict(good_item)
        no_view.pop("view_kind")
        no_view.pop("view_digest")
        with pytest.raises(ValueError, match="受限视图"):
            export_bundle(tmp_path / "bad1", [no_view],
                          sender_did=a.identity.did,
                          recipient_did=b.identity.did,
                          master_key=a.identity.get_master_key(),
                          license_terms={"purpose": "analysis"})
        rev = dict(good_item, proof=dict(good_item["proof"],
                                         reversible=True))
        with pytest.raises(ValueError, match="可逆"):
            export_bundle(tmp_path / "bad2", [rev],
                          sender_did=a.identity.did,
                          recipient_did=b.identity.did,
                          master_key=a.identity.get_master_key(),
                          license_terms={"purpose": "analysis"})

        # 正常导出的包，被改成「删掉 view_digest 再重算摘要」→ 导入拒收
        out = tmp_path / "ok"
        export_bundle(out, [good_item], sender_did=a.identity.did,
                      recipient_did=b.identity.did,
                      master_key=a.identity.get_master_key(),
                      license_terms={"purpose": "analysis"})
        mpath = out / MANIFEST_NAME
        manifest = json.loads(mpath.read_text("utf-8"))
        manifest["items"][0].pop("view_digest")
        manifest["items"][0].pop("view_kind")
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                         encoding="utf-8")
        (out / SUMS_NAME).write_text(
            f"{manifest_digest(manifest)}  {MANIFEST_NAME}\n", encoding="utf-8")
        with pytest.raises(ValueError, match="受限视图"):
            import_bundle(out, b.identity.get_master_key(), b.identity.did)


# ----------------------------------------------------------------------
# 凭证台账扩展（T4：channel / necessity / 回执字段）
# ----------------------------------------------------------------------
class TestLeaseChannelAndReceipts:
    def test_issue_channel_and_necessity_bind_into_signature(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        nec = {"age_band": "分层统计"}
        cap, lm = _issue(a, ref, b.identity.did, limit=3, channel="online",
                         necessity=nec)
        assert lease_channel(cap) == "online"
        assert lease_necessity(cap) == necessity_digest(nec)
        assert lease_necessity(cap).startswith("sha256:")
        issued = [e for e in lm.list_events(cap.id())
                  if e["event"] == EVENT_ISSUED][0]
        assert issued["channel"] == "online"
        assert issued["necessity"] == nec
        assert issued["necessity_digest"] == lease_necessity(cap)

        receipt = lm.consume(cap, channel="online",
                             view_digest_value=view_digest(AGG_VIEW),
                             result_digest="sha256:" + "e" * 64,
                             rows=2, bytes_=120)
        assert receipt["receipt_id"].startswith("rcpt_")
        assert receipt["grant_id"] == cap.id()
        assert receipt["seq"] == 1 and receipt["remaining"] == 2
        assert receipt["decision"] == "delivered"
        assert receipt["channel"] == "online"
        assert receipt["view_digest"] == view_digest(AGG_VIEW)
        assert receipt["result_digest"] == "sha256:" + "e" * 64
        assert receipt["rows"] == 2 and receipt["bytes"] == 120
        assert "reason" in receipt and receipt["reason"] is None

        refusal = lm.record_refusal(cap, reason="测试拒绝", channel="online")
        assert refusal["decision"] == "refused"
        assert refusal["reason"] == "测试拒绝"
        assert refusal["seq"] == 1

    def test_invalid_channel_and_ttl_rejected(self, pair):
        a, b, ref = pair["a"], pair["b"], pair["ref"]
        lm = LeaseManager(a.identity, **_lease_paths(a))
        with pytest.raises(ValueError, match="通道"):
            lm.issue(b.identity.did, ref, purpose="analysis",
                     view_spec=AGG_VIEW, channel="carrier-pigeon")
        with pytest.raises(ValueError):
            lm.issue(b.identity.did, ref, purpose="analysis",
                     view_spec=AGG_VIEW, channel="online", ttl_hours=0)
