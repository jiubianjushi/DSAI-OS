#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 隐私计算（联邦学习，横向 FedAvg 先行）+ 跨设备联邦协议

决策 #6.3（已拍板）：隐私计算纳入交易期目标，**联邦学习（横向）先行**、
SMPC 中置、同态加密后置。联邦学习适合「联合建模」场景（数据使用权交易）。

核心不变式：**数据不出本地**——各参与方只上传「模型参数 / 梯度」，不上传
原始数据；聚合服务器只见参数聚合结果，不见任何一行原始数据。

本模块分两层：

1. 纯 NumPy 最小闭环（横向 FedAvg）：
    - ``FedClient`` 持有本地数据（X/y），``local_update`` 只产出模型权重
      更新（不含数据：``{weights, bias, n}``）。
    - ``FedServer`` 用 FedAvg（按样本数加权）聚合各 client 更新，可选叠加
      差分隐私噪声（Laplace 机制）；**披露阈值（F21）**：聚合样本数低于
      ``min_group``（默认 ``MIN_GROUP_FLOOR = 20``）时抛
      ``DisclosureThresholdError`` 拒绝输出，防从聚合结果反推个体。
    - 只接受 ``{weights, bias, n}`` 三个字段的更新；夹带 ``X``/``y`` 等
      未声明字段一律拒绝（不是忽略）。

2. 跨设备联邦协议 ``dsai-federation/1``（T6，HTTP，仅回环/局域网临时监听）：
    - 数据方（授权方）在本地起 ``FederationService`` / ``FederationServer``，
      持有本地数据 ``FedClient``；建模方（受权方）持本机签发的
      ``modeling``/``training`` 用途 lease（``channel=online``）发起握手
      ``POST /federation``。
    - 握手入口复用 ``TradeBroker.authorize_federation``（验签/撤销/过期/
      次数/``compute`` 能力/用途），失败写 ``refused`` 回执；成功后在本机
      算一次本地更新、核销一次额度、返回 ``{weights, bias, n}``（与凭证
      ``view`` 摘要一起记回执与审计），原始 ``X``/``y`` 永不出本机。
    - 超时/断网/端点关闭即不可达（``FederationUnreachable``）；不推送撤销
      通知（下一次请求入口即拒）。

用法：
    server = FedServer(model=LinearModel(dim=3))
    client_a = FedClient(X_a, y_a)
    client_b = FedClient(X_b, y_b)
    updates = [client_a.local_update(), client_b.local_update()]
    global_model = server.aggregate(updates)          # FedAvg 聚合（含披露阈值）
    # 可选差分隐私：server.aggregate(updates, dp_epsilon=0.5, rng=...)

    # 跨设备：
    svc = FederationService(owner_identity, FedClient(X_a, y_a), broker=broker)
    srv = FederationServer(svc, host="127.0.0.1", port=0).start_background()
    res = FederationClient(modeler_identity).fetch(srv.url, grant)
    # => {"decision": "updated", "receipt": {...}, "update": {weights, bias, n}}
"""

import hashlib
import ipaddress
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from dsai.core.capability import Capability
from dsai.trading.audit import AUDIT_LEASE, record_event
from dsai.trading.disclosure import MIN_GROUP_FLOOR, view_digest
from dsai.trading.lease import (
    CHANNEL_ONLINE,
    LeaseManager,
    lease_channel,
    lease_purpose,
    lease_view,
)

FEDERATION_PROTOCOL = "dsai-federation/1"
FEDERATION_PATH = "/federation"
FEDERATION_HEALTH_PATH = "/health"
FEDERATION_PURPOSES = ("modeling", "training")
_MAX_REQUEST_BYTES = 2 * 1024 * 1024


class DisclosureThresholdError(ValueError):
    """聚合样本数低于披露阈值（F21）：拒绝输出，防从聚合结果反推个体。"""


class FederationRequestError(ValueError):
    """联邦请求/更新格式非法（连回执都没法定位到凭证）。"""


class FederationUnreachable(OSError):
    """联邦端点不可达（断网 / 未启动 / 端口关闭 / 非联邦响应）。"""


class LinearModel:
    """简单线性回归模型（NumPy），用于联邦学习本地训练与聚合演示。"""

    def __init__(self, dim: int, rng: Optional[np.random.Generator] = None):
        if dim < 1:
            raise ValueError("dim 须 >= 1")
        self.weights = np.zeros(dim, dtype=np.float64)
        self.bias = 0.0
        self._rng = rng or np.random.default_rng(0)

    def predict(self, X: np.ndarray) -> np.ndarray:
        return X @ self.weights + self.bias

    def loss(self, X: np.ndarray, y: np.ndarray) -> float:
        """均方误差（MSE）。"""
        err = self.predict(X) - y
        return float(np.mean(err ** 2))

    def grad(self, X: np.ndarray, y: np.ndarray) -> tuple:
        """MSE 梯度 ``(dw, db)``。"""
        err = self.predict(X) - y
        n = X.shape[0]
        dw = (X.T @ err) / n
        db = float(np.mean(err))
        return dw, db

    def apply_grad(self, dw: np.ndarray, db: float, lr: float = 0.1) -> None:
        self.weights = self.weights - lr * dw
        self.bias = self.bias - lr * db

    def set_weights(self, weights: np.ndarray, bias: float) -> None:
        self.weights = np.asarray(weights, dtype=np.float64)
        self.bias = float(bias)

    def snapshot(self) -> Dict[str, Any]:
        return {"weights": self.weights.copy(), "bias": self.bias}


class FedClient:
    """本地参与方：持有本地数据，**只产出模型更新，不上传原始数据**。

    Args:
        X: 本地特征矩阵（n_samples × n_features）。
        y: 本地标签（n_samples,）。
        model: 本地模型（可选，默认零初始化）。
    """

    def __init__(self, X: np.ndarray, y: np.ndarray,
                 model: Optional[LinearModel] = None):
        self.X = np.asarray(X, dtype=np.float64)
        self.y = np.asarray(y, dtype=np.float64)
        if self.X.ndim != 2 or self.y.shape[0] != self.X.shape[0]:
            raise ValueError("X 须为二维，且样本数与 y 一致")
        if self.X.shape[0] < 1:
            raise ValueError("样本数须 >= 1（空数据无法参与联邦学习）")
        if self.X.shape[1] < 1:
            raise ValueError("特征维度须 >= 1")
        self.model = model or LinearModel(self.X.shape[1])
        self.n = self.X.shape[0]

    def local_update(self, lr: float = 0.1, steps: int = 1) -> Dict[str, Any]:
        """本地训练 ``steps`` 步，返回模型更新（**不含原始数据**）。

        返回 ``{weights, bias, n}``——仅模型参数与样本数，数据 X/y 永不外传。
        """
        if steps < 0:
            raise ValueError("steps 须 >= 0")
        for _ in range(steps):
            dw, db = self.model.grad(self.X, self.y)
            self.model.apply_grad(dw, db, lr)
        return {
            "weights": self.model.weights.copy(),
            "bias": self.model.bias,
            "n": self.n,
        }


_UPDATE_KEYS = frozenset(("weights", "bias", "n"))


class FedServer:
    """聚合服务器：FedAvg 加权平均，**只收模型更新，不见数据**。

    Args:
        model: 全局模型（可选）。
    """

    def __init__(self, model: Optional[LinearModel] = None):
        self.global_model = model

    @staticmethod
    def _check_min_group(min_group: Any) -> int:
        if isinstance(min_group, bool) or not isinstance(min_group, int) \
                or min_group < MIN_GROUP_FLOOR:
            raise ValueError(
                f"披露阈值 min_group 须为 ≥ {MIN_GROUP_FLOOR} 的整数")
        return min_group

    @staticmethod
    def fedavg(updates: List[Dict[str, Any]],
               min_group: int = MIN_GROUP_FLOOR) -> Dict[str, Any]:
        """按样本数加权的 FedAvg 聚合（不含差分隐私），强制披露阈值。

        校验：更新非空、逐条只含 ``weights/bias/n`` 三字段（夹带 ``X``/``y``
        等一律拒）、样本数 > 0、权重为一致形状的一维向量；**聚合样本数
        （total n）低于 ``min_group`` 时抛 ``DisclosureThresholdError``
        拒绝输出（F21，防从聚合结果反推个体）。
        """
        FedServer._check_min_group(min_group)
        if not updates:
            raise ValueError("无可聚合的更新")
        dim = None
        for i, u in enumerate(updates):
            if not isinstance(u, dict):
                raise ValueError(f"第 {i} 个更新须为对象")
            extra = set(u.keys()) - _UPDATE_KEYS
            if extra:
                raise ValueError(
                    f"第 {i} 个更新含未声明字段: {sorted(extra)}"
                    "（只接受 weights/bias/n，不得携带原始数据）")
            if "weights" not in u or "bias" not in u or "n" not in u:
                raise ValueError(f"第 {i} 个更新缺少 weights/bias/n 字段")
            w = np.asarray(u["weights"], dtype=np.float64)
            if w.ndim != 1:
                raise ValueError(f"第 {i} 个更新的 weights 须为一维向量")
            if dim is None:
                dim = w.shape[0]
            elif w.shape[0] != dim:
                raise ValueError(
                    f"第 {i} 个更新的权重维度 {w.shape[0]} 与首个 {dim} 不一致"
                )
            if not isinstance(u["n"], (int, float)) or isinstance(u["n"], bool) or u["n"] <= 0:
                raise ValueError(f"第 {i} 个更新的样本数 n 须为正数")
        total_n = sum(u["n"] for u in updates)
        if total_n < min_group:
            raise DisclosureThresholdError(
                f"聚合样本数 {total_n} 低于披露阈值 {min_group}，拒绝输出"
                "（防从聚合结果反推个体）")
        weights = sum(
            np.asarray(u["weights"], dtype=np.float64) * u["n"]
            for u in updates
        ) / total_n
        bias = sum(u["bias"] * u["n"] for u in updates) / total_n
        return {"weights": weights, "bias": float(bias), "n": total_n}

    def aggregate(self, updates: List[Dict[str, Any]],
                  dp_epsilon: Optional[float] = None,
                  rng: Optional[np.random.Generator] = None,
                  min_group: int = MIN_GROUP_FLOOR) -> Dict[str, Any]:
        """FedAvg 聚合，可选叠加差分隐私噪声（Laplace 机制），强制披露阈值。

        Args:
            updates: 各 client 的 ``local_update`` 返回值。
            dp_epsilon: 隐私预算 ε（>0 时对聚合权重加 Laplace 噪声；
                权重裁剪敏感度简化为 1/total_n，噪声 scale = 1/(ε·total_n)）。
            rng: 噪声随机源（可选，注入以复现；默认新建）。
            min_group: 披露阈值（≥ 20，默认 20）；聚合样本数低于它拒绝输出。

        Returns:
            ``{weights, bias, n}`` 全局模型参数。
        """
        FedServer._check_min_group(min_group)
        if dp_epsilon is not None:
            if isinstance(dp_epsilon, bool) \
                    or not isinstance(dp_epsilon, (int, float)) \
                    or not (dp_epsilon > 0):
                raise ValueError("dp_epsilon 须 > 0")
        result = self.fedavg(updates, min_group=min_group)
        if dp_epsilon is not None:
            scale = 1.0 / (dp_epsilon * result["n"])
            rng = rng or np.random.default_rng()
            result["weights"] = result["weights"] + rng.laplace(
                0.0, scale, size=result["weights"].shape
            )
            result["bias"] = result["bias"] + float(rng.laplace(0.0, scale))
        if self.global_model is not None:
            self.global_model.set_weights(result["weights"], result["bias"])
        return result

    def run_round(self, clients: List[FedClient], *, local_steps: int = 1,
                  lr: float = 0.1,
                  dp_epsilon: Optional[float] = None,
                  rng: Optional[np.random.Generator] = None,
                  min_group: int = MIN_GROUP_FLOOR) -> Dict[str, Any]:
        """执行一轮联邦学习：各 client 本地更新 → 服务器聚合 → 返回全局模型。"""
        updates = [c.local_update(lr=lr, steps=local_steps) for c in clients]
        return self.aggregate(updates, dp_epsilon=dp_epsilon, rng=rng,
                              min_group=min_group)


# ----------------------------------------------------------------------
# 跨设备联邦协议 dsai-federation/1
# ----------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update_to_json(update: Dict[str, Any]) -> Dict[str, Any]:
    """把本地更新规整为 JSON 安全、字段封闭的 ``{weights, bias, n}``。"""
    return {
        "weights": [float(w) for w in np.asarray(
            update["weights"], dtype=np.float64).ravel().tolist()],
        "bias": float(update["bias"]),
        "n": int(update["n"]),
    }


def _host_is_direct(host: str) -> bool:
    """回环/私网/链路本地目标直连（绕过 HTTP(S)_PROXY，避免本机代理拦截）。"""
    host = (host or "").strip().strip("[]").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


class FederationService:
    """跨设备联邦端点（长在数据方主权内核内）。

    每次请求在同一把锁内完成：验签 → 签发方/通道 → lease 用途校验（复用
    ``TradeBroker.authorize_federation``，失败写 ``refused`` 回执）→ 本机
    算一次本地更新 → 核销一次额度（``delivered`` 回执）→ 写审计。返回体
    只含 ``{weights, bias, n}``，原始 ``X``/``y`` 不出本机。

    Args:
        identity: 数据方身份（SovereignIdentity，须已解锁）。
        client: 持有本地训练数据的 ``FedClient``（X/y 只在本进程内存）。
        broker: 交易编排器（复用其 ``authorize_federation``；可选）。
        lease_manager: 授权凭证管理器（可选；默认绑定同目录 .meta 台账）。
        vault: 数据保险箱（可选；仅用于写 ``LEASE`` 审计摘要）。
    """

    def __init__(self, identity, client: FedClient, *,
                 broker=None, lease_manager: Optional[LeaseManager] = None,
                 vault=None):
        if not isinstance(client, FedClient):
            raise TypeError("FederationService 需要 FedClient 作为本地参与方")
        self.identity = identity
        self.client = client
        self.vault = vault
        self._lease = lease_manager or (
            broker.lease_manager if broker is not None else LeaseManager(
                identity,
                revocation_path=identity.data_dir / ".meta" / "revocations.json",
                usage_path=identity.data_dir / ".meta" / "usage.json",
                ledger_path=identity.data_dir / ".meta" / "leases.json",
            )
        )
        self._broker = broker or _make_broker(vault, identity, self._lease)
        self._lock = threading.RLock()

    @property
    def lease_manager(self) -> LeaseManager:
        return self._lease

    def _refuse(self, cred: Capability, *, reason: str, channel: str,
                round_id: Any = None,
                receipt: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if receipt is None:
            receipt = self._lease.record_refusal(
                cred, reason=reason, channel=channel)
        if self.vault is not None:
            try:
                record_event(self.vault, cred.res or "", AUDIT_LEASE, {
                    "event": "refused",
                    "credential_id": cred.id(),
                    "receipt_id": receipt.get("receipt_id"),
                    "channel": channel,
                    "reason": reason,
                    "purpose": lease_purpose(cred),
                    "round": round_id,
                })
            except Exception:
                pass
        return {
            "protocol": FEDERATION_PROTOCOL,
            "decision": "refused",
            "receipt": receipt,
            "reason": reason,
        }

    def handle_request(self, payload: Any) -> Dict[str, Any]:
        """处理一次联邦握手/取更新请求（不经 HTTP，供测试与内嵌端点复用）。"""
        if not isinstance(payload, dict):
            raise FederationRequestError("联邦请求须为 JSON 对象")
        proto = payload.get("protocol") or FEDERATION_PROTOCOL
        if proto != FEDERATION_PROTOCOL:
            raise FederationRequestError(f"不支持的联邦协议: {proto!r}")
        gdict = payload.get("grant")
        if not isinstance(gdict, dict):
            raise FederationRequestError("缺少 grant（授权凭证）")
        try:
            cred = Capability.from_dict(gdict)
            gid = cred.id()
        except Exception as exc:
            raise FederationRequestError(f"授权凭证无法解析: {exc}")
        req = payload.get("request")
        if req is None:
            req = {}
        if not isinstance(req, dict):
            raise FederationRequestError("request 须为对象")
        # 参数格式问题直接 400：不入锁、不写回执、不消耗额度。
        steps = req.get("steps", 1)
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
            raise FederationRequestError("steps 须为非负整数")
        lr = req.get("lr", 0.1)
        if isinstance(lr, bool) or not isinstance(lr, (int, float)) \
                or not np.isfinite(float(lr)) or float(lr) <= 0:
            raise FederationRequestError("lr 须为正数")
        round_id = req.get("round")
        if round_id is not None and (isinstance(round_id, bool)
                                     or not isinstance(round_id, (int, str))):
            raise FederationRequestError("round 须为整数或字符串")
        with self._lock:
            return self._handle_locked(
                cred, gid, req, steps=steps, lr=float(lr), round_id=round_id)

    def _handle_locked(self, cred: Capability, gid: str, req: Dict[str, Any],
                       *, steps: int, lr: float,
                       round_id: Any) -> Dict[str, Any]:
        channel = lease_channel(cred) or CHANNEL_ONLINE
        if cred.iss != self.identity.did:
            return self._refuse(
                cred, reason=f"凭证签发方非本机（{cred.iss[:24]}…）",
                channel=channel, round_id=round_id)
        if channel != CHANNEL_ONLINE:
            return self._refuse(
                cred, reason="凭证通道为 offline（联邦握手须 channel=online）",
                channel=channel, round_id=round_id)
        rid = req.get("grant_id")
        if rid and str(rid) != gid:
            return self._refuse(
                cred, reason="请求 grant_id 与凭证不一致",
                channel=channel, round_id=round_id)
        auth = self._broker.authorize_federation(
            cred, allowed=FEDERATION_PURPOSES)
        if not auth.get("authorized"):
            return self._refuse(
                cred, reason=auth.get("reason") or "授权校验未通过",
                channel=channel, receipt=auth.get("receipt"),
                round_id=round_id)
        purpose = auth.get("purpose")
        granted_view = lease_view(cred)
        vd = (view_digest(granted_view)
              if isinstance(granted_view, dict) else None)
        try:
            update = _update_to_json(
                self.client.local_update(lr=lr, steps=steps))
        except Exception as exc:
            return self._refuse(
                cred, reason=f"本地更新失败: {exc}", channel=channel,
                round_id=round_id)
        payload = json.dumps(update, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")
        result_digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        # 次数递减在返回前（锁内）：核销与回执是一个动作。
        receipt = self._lease.consume(
            cred, channel=CHANNEL_ONLINE, view_digest_value=vd,
            result_digest=result_digest, rows=update["n"],
            bytes_=len(payload))
        if self.vault is not None:
            try:
                record_event(self.vault, cred.res or "", AUDIT_LEASE, {
                    "event": "federated_update",
                    "credential_id": gid,
                    "receipt_id": receipt["receipt_id"],
                    "seq": receipt["seq"],
                    "aud": cred.aud,
                    "purpose": purpose,
                    "channel": CHANNEL_ONLINE,
                    "round": round_id,
                    "samples": update["n"],
                    "weights": len(update["weights"]),
                    "view_digest": vd,
                    "result_digest": result_digest,
                })
            except Exception:
                pass
        return {
            "protocol": FEDERATION_PROTOCOL,
            "decision": "updated",
            "receipt": receipt,
            "update": update,
        }


def _make_broker(vault, identity, lease_manager):
    """延迟导入 TradeBroker，避免模块级循环依赖。"""
    from dsai.trading.broker import TradeBroker
    return TradeBroker(vault, identity, lease_manager=lease_manager)


class _FederationHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _FederationHandler(BaseHTTPRequestHandler):
    server_version = "DSAI-Federation/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静默：不把请求内容/地址打进 stderr
        return

    def _send_json(self, code: int, obj: Dict[str, Any]):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if path in ("/health", FEDERATION_HEALTH_PATH):
            svc = self.server.federation_service
            self._send_json(200, {
                "ok": True,
                "service": FEDERATION_PROTOCOL,
                "did": svc.identity.did,
            })
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if path != FEDERATION_PATH:
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"error": "请求体为空"})
            return
        if length > _MAX_REQUEST_BYTES:
            self._send_json(413, {"error": "请求体过大"})
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "请求不是合法 JSON"})
            return
        try:
            result = self.server.federation_service.handle_request(payload)
        except FederationRequestError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:  # 不把内部堆栈回给对方
            self._send_json(500, {"error": f"联邦处理失败: {exc}"})
            return
        self.server.served += 1
        self._send_json(200, result)


class FederationServer:
    """跨设备联邦临时端点（默认仅回环 127.0.0.1；``--lan`` 才绑 0.0.0.0）。

    生命周期由调用方掌握：``serve_forever()`` 阻塞到 TTL 到期 / ``once``
    处理一次成功业务请求 / 被 ``stop()`` 停止；测试可用 ``start_background()``。
    """

    def __init__(self, service: FederationService, host: str = "127.0.0.1",
                 port: int = 0, ttl_seconds: int = 600, once: bool = False):
        self.service = service
        self.host = host or "127.0.0.1"
        self.port = int(port or 0)
        self.ttl_seconds = int(ttl_seconds or 0)
        self.once = bool(once)
        self._httpd: Optional[_FederationHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._monitor: Optional[threading.Thread] = None
        self._stopped = False
        self._served = 0
        self._start_mono: Optional[float] = None

    @property
    def url(self) -> str:
        port = self.port or (self._httpd.server_port if self._httpd else 0)
        return f"http://{self.host}:{port}{FEDERATION_PATH}"

    @property
    def served(self) -> int:
        return self._httpd.served if self._httpd else self._served

    def start_background(self) -> "FederationServer":
        httpd = _FederationHTTPServer((self.host, self.port),
                                      _FederationHandler)
        httpd.federation_service = self.service
        httpd.served = 0
        self._httpd = httpd
        self.port = httpd.server_port
        self._start_mono = time.monotonic()
        self._thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
            daemon=True)
        self._thread.start()
        self._monitor = threading.Thread(target=self._watch, daemon=True)
        self._monitor.start()
        return self

    def _watch(self):
        while not self._stopped:
            httpd = self._httpd
            if httpd is None:
                return
            if self.once and httpd.served >= 1:
                time.sleep(0.05)   # 让响应写完
                break
            if self.ttl_seconds and self._start_mono is not None \
                    and time.monotonic() - self._start_mono >= self.ttl_seconds:
                break
            time.sleep(0.05)
        try:
            if self._httpd is not None:
                self._httpd.shutdown()
        except Exception:
            pass

    def serve_forever(self) -> int:
        """阻塞服务直到 TTL/once/stop；返回已处理请求数。"""
        if self._httpd is None:
            self.start_background()
        try:
            if self._thread is not None:
                self._thread.join()
        finally:
            self.stop()
        return self._served

    def stop(self):
        if self._stopped and self._httpd is None:
            return
        self._stopped = True
        httpd = self._httpd
        if httpd is None:
            return
        try:
            httpd.shutdown()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            self._served = httpd.served
            httpd.server_close()
        except Exception:
            pass
        self._httpd = None


class FederationClient:
    """建模方（受权方）客户端：持 lease 向数据方联邦端点取本地更新。

    ``fetch`` 只接受 ``{weights, bias, n}`` 三字段的更新（夹带原始数据
    字段即拒）；``aggregate`` 复用 ``FedServer.aggregate``（披露阈值 + DP）。
    """

    def __init__(self, identity=None):
        self.identity = identity

    @staticmethod
    def build_request(grant: Capability, *, steps: int = 1, lr: float = 0.1,
                      round_id: Any = None) -> Dict[str, Any]:
        return {
            "protocol": FEDERATION_PROTOCOL,
            "grant": grant.to_dict(),
            "request": {
                "grant_id": grant.id(),
                "steps": steps,
                "lr": lr,
                "round": round_id,
                "at": _now_iso(),
                "nonce": secrets.token_hex(16),
            },
        }

    @staticmethod
    def validate_update(update: Any) -> Dict[str, Any]:
        """更新只允许 ``{weights, bias, n}`` 三个字段。"""
        if not isinstance(update, dict):
            raise FederationRequestError("联邦更新须为对象")
        extra = set(update.keys()) - _UPDATE_KEYS
        if extra:
            raise FederationRequestError(
                f"联邦更新含未声明字段: {sorted(extra)}"
                "（只接受 weights/bias/n，不得携带原始数据）")
        if set(update.keys()) != _UPDATE_KEYS:
            raise FederationRequestError("联邦更新须含 weights/bias/n 三字段")
        weights = update.get("weights")
        if not isinstance(weights, list) or not weights:
            raise FederationRequestError("联邦更新 weights 须为非空数组")
        try:
            ws = [float(w) for w in weights]
        except (TypeError, ValueError):
            raise FederationRequestError("联邦更新 weights 须为数值数组")
        if not all(np.isfinite(w) for w in ws):
            raise FederationRequestError("联邦更新 weights 含非有限数值")
        bias = update.get("bias")
        if isinstance(bias, bool) or not isinstance(bias, (int, float)) \
                or not np.isfinite(float(bias)):
            raise FederationRequestError("联邦更新 bias 须为有限数值")
        n = update.get("n")
        if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            raise FederationRequestError("联邦更新 n 须为正整数（样本数）")
        return {"weights": ws, "bias": float(bias), "n": int(n)}

    def fetch(self, url: str, grant: Capability, *, steps: int = 1,
              lr: float = 0.1, round_id: Any = None,
              timeout: float = 15) -> Dict[str, Any]:
        """持 lease 向联邦端点请求一次本地更新（被拒也返回回执）。"""
        target = str(url or "").strip()
        if not target.startswith(("http://", "https://")):
            raise FederationUnreachable(f"联邦端点 URL 非法: {url!r}")
        if urllib.parse.urlsplit(target).path.rstrip("/") != FEDERATION_PATH:
            target = target.rstrip("/") + FEDERATION_PATH
        body = json.dumps(
            self.build_request(grant, steps=steps, lr=lr, round_id=round_id),
            ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            target, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "User-Agent": "dsai-os"})
        host = urllib.parse.urlsplit(target).hostname or ""
        handlers = (urllib.request.ProxyHandler({})
                    if _host_is_direct(host)
                    else urllib.request.ProxyHandler())
        opener = urllib.request.build_opener(handlers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b""
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:
                obj = None
            if isinstance(obj, dict) and obj.get("decision"):
                return self._finish(obj)
            detail = obj.get("error") if isinstance(obj, dict) else ""
            raise FederationUnreachable(
                f"联邦端点返回 HTTP {exc.code}"
                f"{(': ' + str(detail)) if detail else ''}")
        except (urllib.error.URLError, OSError) as exc:
            raise FederationUnreachable(str(exc))
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise FederationUnreachable("联邦端点返回的不是合法 JSON")
        if not isinstance(obj, dict):
            raise FederationUnreachable("联邦端点返回格式异常")
        if obj.get("error") and not obj.get("decision"):
            raise FederationUnreachable(f"联邦端点返回错误: {obj['error']}")
        return self._finish(obj)

    def _finish(self, obj: Dict[str, Any]) -> Dict[str, Any]:
        decision = obj.get("decision")
        receipt = obj.get("receipt") or {}
        if decision != "updated":
            return {"decision": "refused", "receipt": receipt,
                    "reason": obj.get("reason") or receipt.get("reason") or ""}
        update = self.validate_update(obj.get("update"))
        return {"decision": "updated", "receipt": receipt, "update": update}

    def aggregate(self, updates: List[Dict[str, Any]], *,
                  min_group: int = MIN_GROUP_FLOOR,
                  dp_epsilon: Optional[float] = None,
                  seed: Optional[int] = None) -> Dict[str, Any]:
        """聚合多方更新：披露阈值（F21）+ 可选 DP（同一 seed 可复现）。"""
        rng = None
        if seed is not None:
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise ValueError("seed 须为整数")
            rng = np.random.default_rng(seed)
        return FedServer().aggregate(
            updates, dp_epsilon=dp_epsilon, rng=rng, min_group=min_group)


__all__ = [
    "FEDERATION_PROTOCOL",
    "FEDERATION_PATH",
    "FEDERATION_HEALTH_PATH",
    "FEDERATION_PURPOSES",
    "DisclosureThresholdError",
    "FederationRequestError",
    "FederationUnreachable",
    "LinearModel",
    "FedClient",
    "FedServer",
    "FederationService",
    "FederationServer",
    "FederationClient",
]
