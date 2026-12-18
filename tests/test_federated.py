"""DSAI-OS 交易期 M2 — 隐私计算（横向联邦学习）测试

覆盖：线性模型、FedAvg 加权聚合、差分隐私加噪，
以及「数据不出本地」核心不变量——client 只上传权重/样本数，不上传原始数据。
"""

import json
import socket
import socketserver
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from dsai.cli import DSAIOS
from dsai.cli_contract import CliError
from dsai.core.capability import Capability
from dsai.core.identity import SovereignIdentity
from dsai.core.udi import UDI
from dsai.core.vault import DataVault
from dsai.trading.broker import TradeBroker
from dsai.trading.federated import (
    FEDERATION_PATH,
    FEDERATION_PROTOCOL,
    DisclosureThresholdError,
    FedClient,
    FedServer,
    FederationClient,
    FederationRequestError,
    FederationServer,
    FederationService,
    FederationUnreachable,
    LinearModel,
)
from dsai.trading.lease import (
    EVENT_DELIVERED,
    EVENT_ISSUED,
    EVENT_REFUSED,
    LeaseManager,
)


def _data(seed=0, n=50, noise=0.1):
    rng = np.random.default_rng(seed)
    true_w = np.array([2.0, -1.0, 0.5])
    X = rng.normal(size=(n, 3))
    y = X @ true_w + noise * rng.normal(size=n)
    return X, y, true_w


# ----------------------------------------------------------------------
# 线性模型
# ----------------------------------------------------------------------
class TestLinearModel:
    def test_predict_and_loss(self):
        m = LinearModel(3)
        X = np.ones((4, 3))
        y = np.zeros(4)
        assert m.loss(X, y) == 0.0  # 零模型对全 1 特征预测 0
        m.set_weights(np.array([1.0, 2.0, 3.0]), 0.5)
        assert np.allclose(m.predict(X), 6.5)

    def test_grad_reduces_loss(self):
        m = LinearModel(3)
        X, y, _ = _data()
        before = m.loss(X, y)
        dw, db = m.grad(X, y)
        m.apply_grad(dw, db, lr=0.1)
        assert m.loss(X, y) < before


# ----------------------------------------------------------------------
# 本地参与方（数据不出本地）
# ----------------------------------------------------------------------
class TestFedClient:
    def test_local_update_no_raw_data(self):
        """核心不变量：local_update 只上传权重/样本数，不上传原始数据。"""
        X, y, _ = _data()
        c = FedClient(X, y)
        u = c.local_update(steps=3)
        assert set(u.keys()) == {"weights", "bias", "n"}
        assert u["n"] == 50
        for forbidden in ("X", "y", "data", "features", "labels", "raw"):
            assert forbidden not in u

    def test_local_update_improves_local(self):
        X, y, _ = _data()
        c = FedClient(X, y)
        before = c.model.loss(X, y)
        c.local_update(steps=10, lr=0.1)
        assert c.model.loss(X, y) < before


# ----------------------------------------------------------------------
# 聚合服务器
# ----------------------------------------------------------------------
class TestFedServer:
    def test_fedavg_weighted_average(self):
        u1 = {"weights": np.array([1.0, 2.0]), "bias": 0.0, "n": 30}
        u2 = {"weights": np.array([3.0, 4.0]), "bias": 1.0, "n": 70}
        r = FedServer.fedavg([u1, u2])
        assert r["n"] == 100
        assert np.allclose(r["weights"], [2.4, 3.4])
        assert r["bias"] == 0.7

    def test_fedavg_empty_raises(self):
        with pytest.raises(ValueError):
            FedServer.fedavg([])

    def test_fedavg_shape_mismatch_raises(self):
        u1 = {"weights": np.zeros(2), "bias": 0.0, "n": 10}
        u2 = {"weights": np.zeros(3), "bias": 0.0, "n": 10}
        with pytest.raises(ValueError, match="维度"):
            FedServer.fedavg([u1, u2])

    def test_fedavg_missing_field_raises(self):
        with pytest.raises(ValueError, match="缺少"):
            FedServer.fedavg([{"weights": np.zeros(2), "bias": 0.0}])

    def test_fedavg_nonpositive_n_raises(self):
        with pytest.raises(ValueError, match="样本数"):
            FedServer.fedavg([{"weights": np.zeros(2), "bias": 0.0, "n": 0}])

    def test_aggregate_dp_noise(self):
        """差分隐私加噪后权重与明文聚合有差异（噪声非零）。"""
        Xa, ya, _ = _data(0)
        Xb, yb, _ = _data(1)
        updates = [FedClient(Xa, ya).local_update(),
                   FedClient(Xb, yb).local_update()]
        server = FedServer()
        plain = server.aggregate(updates)
        noisy = server.aggregate(updates, dp_epsilon=0.1)
        assert not np.allclose(plain["weights"], noisy["weights"])

    def test_aggregate_dp_epsilon_invalid(self):
        with pytest.raises(ValueError):
            FedServer().aggregate(
                [{"weights": np.zeros(2), "bias": 0.0, "n": 10}], dp_epsilon=0
            )

    def test_aggregate_dp_reproducible_with_rng(self):
        """注入同一随机源，差分隐私加噪结果可复现。"""
        u = [{"weights": np.zeros(3), "bias": 0.0, "n": 50}]
        r1 = FedServer().aggregate(u, dp_epsilon=0.5, rng=np.random.default_rng(7))
        r2 = FedServer().aggregate(u, dp_epsilon=0.5, rng=np.random.default_rng(7))
        assert np.allclose(r1["weights"], r2["weights"])
        assert r1["bias"] == r2["bias"]


# ----------------------------------------------------------------------
# 边界校验加固
# ----------------------------------------------------------------------
class TestValidation:
    def test_empty_data_raises(self):
        with pytest.raises(ValueError, match="样本数"):
            FedClient(np.zeros((0, 3)), np.zeros(0))

    def test_dim_zero_raises(self):
        with pytest.raises(ValueError, match="dim"):
            LinearModel(0)

    def test_negative_steps_raises(self):
        X, y, _ = _data()
        c = FedClient(X, y)
        with pytest.raises(ValueError, match="steps"):
            c.local_update(steps=-1)


# ----------------------------------------------------------------------
# 端到端：联邦学习一轮
# ----------------------------------------------------------------------
class TestFederatedEndToEnd:
    def test_round_reduces_global_loss(self):
        """聚合后全局模型损失显著下降，且数据从未离开本地。"""
        Xa, ya, _ = _data(0)
        Xb, yb, _ = _data(1)
        ca = FedClient(Xa, ya)
        cb = FedClient(Xb, yb)
        init = LinearModel(3)
        before = (init.loss(Xa, ya) + init.loss(Xb, yb)) / 2

        server = FedServer()
        res = None
        for _ in range(5):
            res = server.run_round([ca, cb], local_steps=5, lr=0.1)

        m = LinearModel(3)
        m.set_weights(res["weights"], res["bias"])
        after = (m.loss(Xa, ya) + m.loss(Xb, yb)) / 2
        assert after < before


# ======================================================================
# T6：披露阈值（F21）与 DP 可复现
# ======================================================================
RAW_MARKER_FLOAT = 424242.424242
RAW_MARKER_BYTES = str(RAW_MARKER_FLOAT).encode()


def _fed_data(seed=0, n=50, marker=None):
    rng = np.random.default_rng(seed)
    true_w = np.array([2.0, -1.0, 0.5])
    X = rng.normal(size=(n, 3))
    if marker is not None:
        X[0][0] = marker
    y = X @ true_w + 0.1 * rng.normal(size=n)
    return X, y


class TestDisclosureThreshold:
    def test_below_threshold_rejected(self):
        u = {"weights": np.zeros(3), "bias": 0.0, "n": 19}
        with pytest.raises(DisclosureThresholdError, match="披露阈值") as ei:
            FedServer.fedavg([u])
        assert "19" in str(ei.value) and "20" in str(ei.value)
        with pytest.raises(DisclosureThresholdError):
            FedServer().aggregate([u])
        X, y = _fed_data(n=19)
        with pytest.raises(DisclosureThresholdError):
            FedServer().run_round([FedClient(X, y)])

    def test_boundary_and_configurable_threshold(self):
        # 合计恰好 20 通过；调高阈值后不足拒绝；低于下限非法
        ok = FedServer.fedavg([
            {"weights": np.zeros(3), "bias": 0.0, "n": 10},
            {"weights": np.zeros(3), "bias": 1.0, "n": 10},
        ])
        assert ok["n"] == 20
        with pytest.raises(DisclosureThresholdError):
            FedServer.fedavg([
                {"weights": np.zeros(3), "bias": 0.0, "n": 12},
                {"weights": np.zeros(3), "bias": 0.0, "n": 12},
            ], min_group=25)
        ok2 = FedServer.fedavg([
            {"weights": np.zeros(3), "bias": 0.0, "n": 13},
            {"weights": np.zeros(3), "bias": 0.0, "n": 13},
        ], min_group=25)
        assert ok2["n"] == 26
        for bad in (10, 0, -5, True, "20", 20.0):
            with pytest.raises(ValueError, match="≥ 20"):
                FedServer.fedavg(
                    [{"weights": np.zeros(3), "bias": 0.0, "n": 50}],
                    min_group=bad)

    def test_updates_with_raw_data_fields_rejected(self):
        """只接受 weights/bias/n；夹带 X/y 等字段直接拒绝（不是忽略）。"""
        for extra in ("X", "y", "data", "features", "labels", "raw"):
            bad = {"weights": [0.0, 1.0], "bias": 0.0, "n": 30,
                   extra: [[1.0, 2.0]]}
            with pytest.raises(ValueError, match="未声明字段"):
                FedServer.fedavg([bad])
            with pytest.raises(FederationRequestError, match="未声明字段"):
                FederationClient.validate_update(bad)

    def test_validate_update_shape(self):
        good = FederationClient.validate_update(
            {"weights": [1, 2.0], "bias": 1, "n": 30})
        assert good == {"weights": [1.0, 2.0], "bias": 1.0, "n": 30}
        for bad in (
            {"weights": [], "bias": 0.0, "n": 30},
            {"weights": ["x"], "bias": 0.0, "n": 30},
            {"weights": [1.0], "bias": True, "n": 30},
            {"weights": [1.0], "bias": 0.0, "n": True},
            {"weights": [1.0], "bias": 0.0, "n": 0},
            {"weights": [1.0], "bias": 0.0},
            "not-a-dict",
        ):
            with pytest.raises(FederationRequestError):
                FederationClient.validate_update(bad)


class TestDPReproducible:
    def test_same_config_twice_identical(self):
        Xa, ya = _fed_data(0, 40)
        Xb, yb = _fed_data(1, 60)
        updates = [FedClient(Xa, ya).local_update(),
                   FedClient(Xb, yb).local_update()]
        r1 = FederationClient().aggregate(
            updates, dp_epsilon=0.5, seed=7, min_group=20)
        r2 = FederationClient().aggregate(
            updates, dp_epsilon=0.5, seed=7, min_group=20)
        assert np.allclose(r1["weights"], r2["weights"])
        assert r1["bias"] == r2["bias"] and r1["n"] == r2["n"] == 100
        # 不同种子结果不同；同种子经 FedServer.rng 路径一致
        r3 = FederationClient().aggregate(
            updates, dp_epsilon=0.5, seed=8, min_group=20)
        assert not np.allclose(r1["weights"], r3["weights"])
        r4 = FedServer().aggregate(updates, dp_epsilon=0.5,
                                   rng=np.random.default_rng(7),
                                   min_group=20)
        assert np.allclose(r1["weights"], r4["weights"])
        assert r1["bias"] == r4["bias"]

    def test_seed_must_be_int(self):
        updates = [{"weights": [0.0, 1.0], "bias": 0.0, "n": 30}]
        for bad in (True, 1.5, "7"):
            with pytest.raises(ValueError, match="seed"):
                FederationClient().aggregate(
                    updates, dp_epsilon=0.5, seed=bad)


# ======================================================================
# T6：跨设备联邦服务（dsai-federation/1）握手与授权
# ======================================================================
def _fed_app(tmp_path, name):
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / name / "ident"))
    s.register("pw-" + name)
    vault = DataVault(s.data_dir, s.get_master_key())
    app.identity = s
    app.vault = vault
    app.udi = UDI(vault)
    app.ai = None
    return app


def _lease_paths(app):
    meta = app.identity.data_dir / ".meta"
    return {
        "revocation_path": meta / "revocations.json",
        "usage_path": meta / "usage.json",
        "ledger_path": meta / "leases.json",
    }


def _issue_fed(app, buyer_did, *, purpose="modeling", limit=3, ttl=24,
               channel="online", cap=None, now=None):
    lm = LeaseManager(app.identity, **_lease_paths(app))
    cred = lm.issue(
        buyer_did, "ref-fed", purpose=purpose, ttl_hours=ttl,
        limit=limit, terms={"basis": "grant"}, channel=channel, cap=cap,
        now=now)
    return cred, lm


def _fresh_service(app, X, y):
    lm = LeaseManager(app.identity, **_lease_paths(app))
    broker = TradeBroker(app.vault, app.identity, lease_manager=lm)
    svc = FederationService(app.identity, FedClient(X, y), broker=broker,
                            vault=app.vault)
    return svc, lm


@pytest.fixture
def fed_env(tmp_path):
    a = _fed_app(tmp_path, "A")
    b = _fed_app(tmp_path, "B")
    Xa, ya = _fed_data(0, 50, marker=RAW_MARKER_FLOAT)
    data_path = tmp_path / "A" / "local_data.json"
    data_path.write_text(
        json.dumps({"X": Xa.tolist(), "y": ya.tolist()}), encoding="utf-8")
    cred, lm = _issue_fed(a, b.identity.did)
    svc = FederationService(
        a.identity, FedClient(Xa, ya),
        broker=TradeBroker(a.vault, a.identity, lease_manager=lm),
        vault=a.vault)
    return {"a": a, "b": b, "Xa": Xa, "ya": ya, "data": data_path,
            "cred": cred, "lm": lm, "service": svc, "tmp": tmp_path}


def _read_tree_bytes(root: Path) -> bytes:
    out = b""
    for p in root.rglob("*"):
        if p.is_file():
            try:
                out += p.read_bytes()
            except OSError:
                pass
    return out


class TestFederationService:
    def test_handshake_returns_only_weights_and_samples(self, fed_env):
        env = fed_env
        req = FederationClient.build_request(
            env["cred"], steps=2, lr=0.1, round_id=1)
        res = env["service"].handle_request(req)
        assert res["decision"] == "updated"
        upd = res["update"]
        assert set(upd.keys()) == {"weights", "bias", "n"}
        assert upd["n"] == 50 and len(upd["weights"]) == 3
        assert all(isinstance(w, float) for w in upd["weights"])
        assert RAW_MARKER_BYTES not in json.dumps(res).encode()

        rec = res["receipt"]
        assert rec["decision"] == "delivered"
        assert rec["grant_id"] == env["cred"].id()
        assert rec["seq"] == 1 and rec["remaining"] == 2
        assert rec["rows"] == 50 and rec["channel"] == "online"
        events = [e["event"] for e in env["lm"].list_events(env["cred"].id())]
        assert events == [EVENT_ISSUED, EVENT_DELIVERED]
        assert env["lm"].remaining_uses(env["cred"]) == 2

        # 台账 + 审计均无原始数据；审计有 federated_update 摘要事件
        ledger_text = (env["a"].identity.data_dir / ".meta" / "leases.json")\
            .read_text("utf-8")
        assert RAW_MARKER_BYTES not in ledger_text.encode()
        audits = [e for e in env["a"].vault.audit_log(limit=100)
                  if e.get("action") == "LEASE"]
        details = [json.loads(e.get("details") or "{}") for e in audits]
        assert any(d.get("event") == "federated_update"
                   and d.get("samples") == 50
                   and d.get("credential_id") == env["cred"].id()
                   for d in details)
        assert RAW_MARKER_BYTES not in json.dumps(
            audits, ensure_ascii=False, default=str).encode()

    def test_purpose_revoke_expire_channel_cap_issuer_refused(self, fed_env):
        a, b = fed_env["a"], fed_env["b"]
        Xa, ya = fed_env["Xa"], fed_env["ya"]

        # 用途 analysis 拒（须 modeling/training）
        cred, lm = _issue_fed(a, b.identity.did, purpose="analysis")
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred))
        assert res["decision"] == "refused"
        assert "modeling/training" in res["reason"] and "update" not in res
        assert res["receipt"]["decision"] == "refused"
        kinds = [e["event"] for e in lm.list_events(cred.id())]
        assert EVENT_REFUSED in kinds and EVENT_DELIVERED not in kinds

        # 撤销后拒
        cred, lm = _issue_fed(a, b.identity.did, purpose="modeling")
        lm.revoke(cred.id())
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred))
        assert res["decision"] == "refused" and "update" not in res
        kinds = [e["event"] for e in lm.list_events(cred.id())]
        assert EVENT_REFUSED in kinds and EVENT_DELIVERED not in kinds

        # 过期拒
        cred, lm = _issue_fed(
            a, b.identity.did, purpose="training", ttl=1,
            now=datetime.now(timezone.utc) - timedelta(hours=2))
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred))
        assert res["decision"] == "refused"
        assert EVENT_DELIVERED not in [
            e["event"] for e in lm.list_events(cred.id())]

        # 签发方非本机（B 签发的凭证拿到 A 用）拒
        cred_b, _ = _issue_fed(b, a.identity.did, purpose="modeling")
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred_b))
        assert res["decision"] == "refused"
        assert "签发方非本机" in res["reason"]

        # 离线通道拒
        cred, _ = _issue_fed(a, b.identity.did, channel="offline")
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred))
        assert res["decision"] == "refused" and "offline" in res["reason"]

        # 缺 compute 能力拒（cap=["mutate"]）
        cred, lm = _issue_fed(a, b.identity.did, cap=["mutate"])
        svc, _ = _fresh_service(a, Xa, ya)
        res = svc.handle_request(FederationClient.build_request(cred))
        assert res["decision"] == "refused" and "update" not in res
        assert EVENT_DELIVERED not in [
            e["event"] for e in lm.list_events(cred.id())]

        # 次数用尽：limit=1 第一次成功，第二次拒
        cred, lm = _issue_fed(a, b.identity.did, limit=1)
        svc, _ = _fresh_service(a, Xa, ya)
        r1 = svc.handle_request(FederationClient.build_request(cred))
        r2 = svc.handle_request(FederationClient.build_request(cred))
        assert r1["decision"] == "updated"
        assert r2["decision"] == "refused"
        kinds = [e["event"] for e in lm.list_events(cred.id())]
        assert kinds.count(EVENT_DELIVERED) == 1
        assert kinds.count(EVENT_REFUSED) == 1
        assert LeaseManager(a.identity, **_lease_paths(a))\
            .remaining_uses(cred) == 0

    def test_bad_request_and_grant_id_mismatch(self, fed_env):
        env = fed_env
        svc = env["service"]
        cred = env["cred"]
        base = FederationClient.build_request(cred)

        bad_payloads = [
            "not-a-dict",
            {"protocol": "nope", "grant": cred.to_dict()},
            {"protocol": FEDERATION_PROTOCOL},
            {"protocol": FEDERATION_PROTOCOL, "grant": {"bad": True}},
        ]
        for payload in bad_payloads:
            with pytest.raises(FederationRequestError):
                svc.handle_request(payload)
        for req_patch in (
            {"steps": -1}, {"steps": True}, {"steps": "2"},
            {"lr": 0}, {"lr": -0.1}, {"lr": "x"}, {"lr": True},
            {"round": True}, {"round": {"a": 1}},
        ):
            payload = json.loads(json.dumps(base))
            payload["request"].update(req_patch)
            with pytest.raises(FederationRequestError):
                svc.handle_request(payload)
        # 格式错误不写回执、不消耗
        assert [e["event"] for e in env["lm"].list_events(cred.id())] \
            == [EVENT_ISSUED]
        assert env["lm"].remaining_uses(cred) == 3

        # grant_id 不一致 → 拒并写 refused
        payload = json.loads(json.dumps(base))
        payload["request"]["grant_id"] = "cred_other"
        res = svc.handle_request(payload)
        assert res["decision"] == "refused"
        assert "grant_id" in res["reason"]
        kinds = [e["event"] for e in env["lm"].list_events(cred.id())]
        assert EVENT_REFUSED in kinds and EVENT_DELIVERED not in kinds

    def test_concurrent_requests_conserve_uses(self, fed_env):
        env = fed_env
        cred, lm = _issue_fed(env["a"], env["b"].identity.did, limit=3)
        svc, _ = _fresh_service(env["a"], env["Xa"], env["ya"])
        req = FederationClient.build_request(cred)

        def one(_):
            return svc.handle_request(json.loads(json.dumps(req)))

        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(one, range(10)))
        updated = [r for r in results if r["decision"] == "updated"]
        refused = [r for r in results if r["decision"] == "refused"]
        assert len(updated) == 3 and len(refused) == 7
        seqs = sorted(r["receipt"]["seq"] for r in updated)
        assert seqs == [1, 2, 3]
        kinds = [e["event"] for e in lm.list_events(cred.id())]
        assert kinds.count(EVENT_DELIVERED) == 3
        assert kinds.count(EVENT_REFUSED) == 7
        assert LeaseManager(env["a"].identity,
                            **_lease_paths(env["a"]))\
            .remaining_uses(cred) == 0


# ======================================================================
# T6：HTTP 跨设备链路（抓包 + 落盘）
# ======================================================================
class _FedProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, target_host, target_port):
        self.target_host = target_host
        self.target_port = target_port
        self.requests = []
        self.responses = []
        self._lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _FedProxyHandler)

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

    def wire(self) -> bytes:
        return b"".join(self.requests) + b"".join(self.responses)


class _FedProxyHandler(socketserver.BaseRequestHandler):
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


def _wait_health(port: int, timeout: float = 10.0):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                obj = json.loads(r.read().decode("utf-8"))
                if obj.get("ok") and obj.get("service") == FEDERATION_PROTOCOL:
                    return obj
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(0.05)
    raise AssertionError(f"联邦端点健康检查超时: {last!r}")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestFederationHttp:
    def test_http_wire_and_disk_carry_only_weights_and_samples(self, fed_env):
        env = fed_env
        server = FederationServer(env["service"], host="127.0.0.1", port=0,
                                  ttl_seconds=30).start_background()
        proxy = _FedProxyServer("127.0.0.1", server.port).start()
        try:
            client = FederationClient(env["b"].identity)
            res = client.fetch(proxy.url, env["cred"], steps=2, lr=0.1,
                               round_id=1)
        finally:
            proxy.stop()
        assert res["decision"] == "updated"
        assert set(res["update"].keys()) == {"weights", "bias", "n"}
        assert res["update"]["n"] == 50
        assert res["receipt"]["seq"] == 1 and res["receipt"]["remaining"] == 2

        wire = proxy.wire()
        assert b"POST /federation" in wire
        assert b'"weights"' in wire and b'"bias"' in wire and b'"n"' in wire
        assert b'"X"' not in wire and b'"y"' not in wire
        assert RAW_MARKER_BYTES not in wire
        assert b"local_data" not in wire

        # 建模方（B）磁盘：没有任何原始数据标记 / 原始数据文件内容
        b_bytes = _read_tree_bytes(env["tmp"] / "B")
        assert RAW_MARKER_BYTES not in b_bytes
        assert not (env["tmp"] / "B" / "local_data.json").exists()
        # 数据方（A）台账与审计落盘也不含原始数据
        ledger = (env["a"].identity.data_dir / ".meta" / "leases.json")\
            .read_bytes()
        assert RAW_MARKER_BYTES not in ledger
        audit_blob = json.dumps(env["a"].vault.audit_log(limit=100),
                                ensure_ascii=False, default=str).encode()
        assert RAW_MARKER_BYTES not in audit_blob

        # 被拒也走 HTTP：analysis 用途凭证 → decision refused + 回执
        bad_cred, _ = _issue_fed(env["a"], env["b"].identity.did,
                                 purpose="analysis")
        refused = client.fetch(server.url, bad_cred)
        assert refused["decision"] == "refused"
        assert refused["receipt"]["decision"] == "refused"
        assert "update" not in refused

        # 端点关闭即不可达
        server.stop()
        with pytest.raises(FederationUnreachable):
            client.fetch(server.url, env["cred"])

    def test_server_rejects_bad_http_requests(self, fed_env):
        env = fed_env
        server = FederationServer(env["service"], host="127.0.0.1", port=0,
                                  ttl_seconds=30).start_background()
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        try:
            assert server.url.endswith(FEDERATION_PATH)
            with opener.open(f"http://127.0.0.1:{server.port}/health",
                             timeout=3) as r:
                h = json.loads(r.read().decode("utf-8"))
            assert h["ok"] is True and h["service"] == FEDERATION_PROTOCOL
            assert h["did"] == env["a"].identity.did

            # 未知路径 404
            req = urllib.request.Request(
                f"http://127.0.0.1:{server.port}/aggregate", data=b"{}",
                method="POST", headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as ei:
                opener.open(req, timeout=3)
            assert ei.value.code == 404
            # 非 JSON 请求 400
            req2 = urllib.request.Request(
                server.url, data=b"not-json", method="POST")
            with pytest.raises(urllib.error.HTTPError) as ei2:
                opener.open(req2, timeout=3)
            assert ei2.value.code == 400
            assert server.served == 0
        finally:
            server.stop()

    def test_cli_serve_once_fetch_and_aggregate(self, fed_env, capsys):
        env = fed_env
        port = _free_port()
        holder = {}

        def run():
            try:
                holder["r"] = env["a"]._trade_fed([
                    "serve", "--data", str(env["data"]), "--port", str(port),
                    "--ttl", "20", "--once"])
            except Exception as exc:  # noqa: BLE001
                holder["e"] = exc

        t = threading.Thread(target=run, daemon=True)
        t.start()
        _wait_health(port)

        cap_path = env["tmp"] / "cap.json"
        cap_path.write_text(env["cred"].to_json(), encoding="utf-8")
        upd_path = env["tmp"] / "update_a.json"
        res = env["b"]._trade_fed([
            "fetch", f"http://127.0.0.1:{port}", "--cap", str(cap_path),
            "--steps", "2", "--lr", "0.1", "--round", "1",
            "--out", str(upd_path)])
        assert res["decision"] == "updated"
        assert res["update"]["n"] == 50
        saved = json.loads(upd_path.read_text("utf-8"))
        assert set(saved.keys()) == {"weights", "bias", "n"}
        assert saved["n"] == 50
        assert RAW_MARKER_BYTES not in upd_path.read_bytes()
        assert res["receipt"]["seq"] == 1

        t.join(timeout=10)
        assert not t.is_alive(), holder.get("e")
        r = holder["r"]
        assert r["served"] == 1 and r["channel"] == "loopback"
        assert r["port"] == port and r["url"].endswith("/federation")

        # 关闭后不可达 → E_FEDERATION_UNREACHABLE / 1
        with pytest.raises(CliError) as ei:
            env["b"]._trade_fed([
                "fetch", f"http://127.0.0.1:{port}", "--cap", str(cap_path)])
        assert ei.value.code == "E_FEDERATION_UNREACHABLE"
        assert ei.value.exit_code == 1

        # 第二位参与方更新（样本 30）→ 聚合并落盘
        X2, y2 = _fed_data(2, 30)
        upd2 = FedClient(X2, y2).local_update()
        upd2_path = env["tmp"] / "update_b.json"
        upd2_path.write_text(json.dumps({
            "weights": [float(w) for w in upd2["weights"]],
            "bias": float(upd2["bias"]), "n": int(upd2["n"]),
        }), encoding="utf-8")
        model_path = env["tmp"] / "model.json"
        agg = env["b"]._trade_fed([
            "aggregate", str(upd_path), str(upd2_path),
            "--min-group", "20", "--out", str(model_path)])
        assert agg["n"] == 80 and agg["participants"] == 2
        assert len(agg["weights"]) == 3
        model_obj = json.loads(model_path.read_text("utf-8"))
        assert set(model_obj.keys()) == {"weights", "bias", "n"}
        assert model_obj["n"] == 80

        # DP 种子可复现：同配置两次输出一致，换种子不同
        f1, f2, f3 = (env["tmp"] / n for n in ("m1.json", "m2.json", "m3.json"))
        env["b"]._trade_fed([
            "aggregate", str(upd_path), str(upd2_path), "--dp-epsilon", "0.5",
            "--seed", "7", "--out", str(f1)])
        env["b"]._trade_fed([
            "aggregate", str(upd_path), str(upd2_path), "--dp-epsilon", "0.5",
            "--seed", "7", "--out", str(f2)])
        env["b"]._trade_fed([
            "aggregate", str(upd_path), str(upd2_path), "--dp-epsilon", "0.5",
            "--seed", "8", "--out", str(f3)])
        assert f1.read_text("utf-8") == f2.read_text("utf-8")
        assert f1.read_text("utf-8") != f3.read_text("utf-8")

        # 低于披露阈值 → E_DISCLOSURE_THRESHOLD / 6
        small_path = env["tmp"] / "update_small.json"
        small = FedClient(*_fed_data(3, 5)).local_update()
        small_path.write_text(json.dumps({
            "weights": [float(w) for w in small["weights"]],
            "bias": float(small["bias"]), "n": int(small["n"]),
        }), encoding="utf-8")
        with pytest.raises(CliError) as ei2:
            env["b"]._trade_fed([
                "aggregate", str(small_path), "--min-group", "20"])
        assert ei2.value.code == "E_DISCLOSURE_THRESHOLD"
        assert ei2.value.exit_code == 6
        assert ei2.value.details["samples"] == 5

    def test_cli_refused_and_usage_errors(self, fed_env):
        env = fed_env
        port = _free_port()
        holder = {}

        def run():
            try:
                holder["r"] = env["a"]._trade_fed([
                    "serve", "--data", str(env["data"]), "--port", str(port),
                    "--ttl", "20", "--once"])
            except Exception as exc:  # noqa: BLE001
                holder["e"] = exc

        t = threading.Thread(target=run, daemon=True)
        t.start()
        _wait_health(port)

        bad_cred, _ = _issue_fed(env["a"], env["b"].identity.did,
                                 purpose="analysis")
        bad_path = env["tmp"] / "bad-cap.json"
        bad_path.write_text(bad_cred.to_json(), encoding="utf-8")
        # 用途不符 → 握手被拒（计数一次请求，端点随后关闭）
        with pytest.raises(CliError) as ei:
            env["b"]._trade_fed([
                "fetch", f"http://127.0.0.1:{port}", "--cap", str(bad_path)])
        assert ei.value.code == "E_FEDERATION_REFUSED"
        assert ei.value.exit_code == 6
        assert ei.value.details["receipt"]["decision"] == "refused"
        t.join(timeout=10)
        assert not t.is_alive(), holder.get("e")
        assert holder["r"]["served"] == 1

        # 参数错误 → E_USAGE / 2
        for args in (
            ["bogus"],
            ["serve"],
            ["fetch"],
            ["aggregate"],
            ["aggregate", str(bad_path), "--min-group", "10"],
        ):
            with pytest.raises(CliError) as e2:
                env["b"]._trade_fed(args)
            assert e2.value.code == "E_USAGE", args
            assert e2.value.exit_code == 2
        # 不存在的数据/凭证/更新文件 → E_NOT_FOUND / 3
        with pytest.raises(CliError) as e3:
            env["b"]._trade_fed(["serve", "--data", str(env["tmp"] / "no.json")])
        assert e3.value.code == "E_NOT_FOUND"
        with pytest.raises(CliError) as e4:
            env["b"]._trade_fed([
                "fetch", "http://127.0.0.1:1", "--cap",
                str(env["tmp"] / "no.json")])
        assert e4.value.code == "E_NOT_FOUND"
        # 更新文件夹带原始数据字段 → 拒收（E_USAGE）
        bad_upd = env["tmp"] / "raw_update.json"
        bad_upd.write_text(json.dumps({
            "weights": [1.0], "bias": 0.0, "n": 30, "X": [[1.0, 2.0]],
        }), encoding="utf-8")
        with pytest.raises(CliError) as e5:
            env["b"]._trade_fed(["aggregate", str(bad_upd)])
        assert e5.value.code == "E_USAGE"
