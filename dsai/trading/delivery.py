#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 在线授权交付（Delivery）与视图执行

T4 主路径：**买方持 Grant 向卖方端点发起请求，卖方本地执行、返回结果**。
交付的是按披露规格（ViewSpec）当场生成的**受限视图**，不是原始条目字节。

职责分三层：

    1. 视图执行（``execute_view``）：按 ViewSpec 的三类 kind 把条目结构化记录
       算成视图——record_view（仅白名单字段 + transform）/ aggregate（分组统计
       + min_group 抑制 + 可选 Laplace DP）/ model_update（特征均值 + DP）。
       事前判定复用 ``disclosure.judge_view``（先判能不能给，再算怎么给）。
    2. 在线端点（``DeliveryService`` / ``DeliveryServer``）：请求入口即校验
       （验签 → 撤销 → exp → uses → 能力 compute → view ⊆ Grant），在锁内
       「执行 → 核销 → 写回执」，回执成功与拒绝都写；响应以买方 X25519
       公钥临时加密（结果不出明文）。
    3. 客户端（``DeliveryClient``）：构造请求、解密结果、保留回执。

端点可达性（F69，见 docs/trading-phase-boundary.md）：**仅局域网/回环临时监听**
——默认绑 127.0.0.1，用户显式 ``--lan`` 才绑 0.0.0.0；不做 NAT 穿透、不做中继。
离线降级走 ``bundle.py``（channel=offline，落地即不可召回，撤销只约束后续）。

核心不变式：
    - M1 无内容出口：响应里只有按规格算出的视图（端到端加密），没有原条目字节。
    - M3 无规格不交付：Grant 没有 view cav 一律拒绝。
    - M4 撤销可证：撤销后的下一次请求立即被拒并留 refused 回执。
    - M5 次数守恒：锁内校验+核销，并发 N 个请求打 limit=k 恰好 k 个成功，
      seq 1..k 无空洞无重复。
"""

import base64
import hashlib
import json
import math
import os
import random
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64decode, b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dsai.core.capability import Capability
from dsai.core.did import derive_ed25519_seed
from dsai.trading.audit import AUDIT_LEASE, record_event
from dsai.trading.constants import (
    CLASSIFICATION_PUBLIC,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATIONS,
)
from dsai.trading.disclosure import (
    DIRECT_IDENTIFIERS,
    MIN_GROUP_FLOOR,
    SENSITIVE_EPSILON_MAX,
    VIEW_AGGREGATE,
    VIEW_KINDS,
    VIEW_MODEL_UPDATE,
    VIEW_RECORD,
    derive_classification,
    judge_view,
    view_digest,
)
from dsai.trading.anonymize import Anonymizer
from dsai.trading.bundle import (
    ed25519_seed_to_x25519_private,
    x25519_public_from_did,
)
from dsai.trading.lease import (
    CHANNEL_OFFLINE,
    CHANNEL_ONLINE,
    LeaseManager,
    PURPOSES,
    lease_channel,
    lease_purpose,
    lease_view,
)

DELIVERY_PROTOCOL = "dsai-delivery/1"
DELIVERY_PATH = "/delivery"
DELIVERY_HEALTH_PATH = "/health"
DELIVERY_KDF_INFO = b"dsai-delivery/result"
_MAX_REQUEST_BYTES = 4 * 1024 * 1024


class ViewRejected(ValueError):
    """披露规格执行被拒（或无法执行成视图）。"""


class DeliveryRequestError(ValueError):
    """交付请求格式非法（连回执都没法定位到凭证）。"""


class DeliveryUnreachable(OSError):
    """交付端点不可达（断网 / 未启动 / 端口关闭）。"""


# ----------------------------------------------------------------------
# 字段与 transform
# ----------------------------------------------------------------------
def _field_name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("name") or entry.get("field") or "")
    return ""


def _apply_transform(value: Any, transform: Any) -> Any:
    """按字段 transform 转换值。未知 transform 一律拒绝（默认拒绝）。

    支持：``mask``（保留首尾字符打码）/ ``redact``（整体替换）/
    ``hash``（稳定假名）/ ``generalize``（数值按 10^level 分桶、字符串截尾）。
    """
    if transform in (None, "", False):
        return value
    level = 1
    if isinstance(transform, str):
        kind = transform.strip().lower()
    elif isinstance(transform, dict):
        kind = str(transform.get("type") or transform.get("kind") or "").strip().lower()
        try:
            level = int(transform.get("level") or 1)
        except (TypeError, ValueError):
            raise ViewRejected("transform.level 须为正整数")
        if level < 1 or level > 8:
            raise ViewRejected("transform.level 须在 1..8")
    else:
        raise ViewRejected("transform 须为字符串或对象")
    if value is None:
        return None
    if kind in ("mask", "打码"):
        text = str(value)
        if len(text) <= 2:
            return "*" * len(text)
        return text[0] + "*" * (len(text) - 2) + text[-1]
    if kind in ("redact", "redacted"):
        return "[redacted]"
    if kind in ("hash", "pseudonym", "假名"):
        return "h:" + hashlib.sha256(
            ("dsai-view:" + str(value)).encode("utf-8")).hexdigest()[:12]
    if kind in ("generalize", "band", "bucket", "泛化"):
        return Anonymizer._generalize(value, level)
    raise ViewRejected(
        f"未知 transform: {kind!r}（支持 mask/redact/hash/generalize）")


def _is_direct_identifier(name: str) -> bool:
    return (name or "").strip().lower() in DIRECT_IDENTIFIERS


# ----------------------------------------------------------------------
# 记录来源
# ----------------------------------------------------------------------
def extract_records(data: bytes) -> List[Dict[str, Any]]:
    """从条目字节取出结构化记录（JSON 数组 / {records: [...]} / 自由文本）。

    自由文本视作单条记录 ``{"text": 原文}``——视图仍须经 transform 与
    白名单过滤，不会原样输出（非 public 时 judge_view 要求 transform）。
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ViewRejected("条目内容不是字节串")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        raise ViewRejected("条目不是文本/JSON，无法按披露规格执行视图")
    stripped = text.strip()
    if not stripped:
        raise ViewRejected("条目为空，没有可执行披露规格的内容")
    if stripped[0] in "[{":
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if obj is not None:
            if isinstance(obj, list):
                if not all(isinstance(r, dict) for r in obj):
                    raise ViewRejected("JSON 数组记录须全部为对象")
                if not obj:
                    raise ViewRejected("条目没有可执行披露规格的记录")
                return [dict(r) for r in obj]
            if isinstance(obj, dict):
                inner = obj.get("records")
                if isinstance(inner, list):
                    if not all(isinstance(r, dict) for r in inner):
                        raise ViewRejected("records 须全部为对象")
                    if not inner:
                        raise ViewRejected("条目没有可执行披露规格的记录")
                    return [dict(r) for r in inner]
                return [dict(obj)]
            raise ViewRejected("JSON 记录须为对象或对象数组")
    return [{"text": text}]


def _dp_epsilon(view_spec: Dict[str, Any]) -> Optional[float]:
    dp = view_spec.get("dp")
    if not isinstance(dp, dict) or dp.get("enabled") is False:
        return None
    eps = dp.get("epsilon")
    if isinstance(eps, (int, float)) and not isinstance(eps, bool) and eps > 0:
        return float(eps)
    return None


def _metric_op(metric: Dict[str, Any], field: Optional[str]) -> str:
    op = str(metric.get("op") or metric.get("agg")
             or metric.get("function") or "").strip().lower()
    if op in ("mean", "average"):
        op = "avg"
    name = str(metric.get("name") or "").strip().lower()
    if not op:
        if field is None or name == "count":
            op = "count"
        elif name in ("sum", "total"):
            op = "sum"
        elif name in ("min", "max"):
            op = name
        else:
            op = "avg"
    if op not in ("count", "sum", "avg", "min", "max"):
        raise ViewRejected(f"未知聚合操作: {op!r}")
    return op


def _run_record_view(view_spec: Dict[str, Any],
                     records: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int]:
    fields = view_spec.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ViewRejected("record_view 须声明 fields 字段列表")
    names = [_field_name(f) for f in fields]
    if any(not n for n in names):
        raise ViewRejected("record_view 的字段名不能为空")
    out: List[Dict[str, Any]] = []
    for rec in records:
        row: Dict[str, Any] = {}
        for entry, name in zip(fields, names):
            value = rec.get(name)
            if isinstance(entry, dict) and entry.get("transform"):
                value = _apply_transform(value, entry.get("transform"))
            row[name] = value
        out.append(row)
    return {"kind": VIEW_RECORD, "fields": names, "records": out}, len(out)


def _run_aggregate(view_spec: Dict[str, Any],
                   records: List[Dict[str, Any]],
                   rng: Optional[random.Random] = None
                   ) -> Tuple[Dict[str, Any], int]:
    min_group = view_spec.get("min_group")
    if not isinstance(min_group, int) or isinstance(min_group, bool) \
            or min_group < MIN_GROUP_FLOOR:
        raise ViewRejected(f"aggregate 的 min_group 须 ≥ {MIN_GROUP_FLOOR}")
    group_specs = list(view_spec.get("group_by") or [])
    metrics = list(view_spec.get("metrics") or [{"name": "count"}])
    eps = _dp_epsilon(view_spec)
    anon = Anonymizer(rng=rng) if eps is not None else None

    buckets: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
    order: List[Tuple[Any, ...]] = []
    group_names = [_field_name(g) for g in group_specs]
    for rec in records:
        key_vals = []
        for entry in group_specs:
            name = _field_name(entry)
            val = rec.get(name)
            if isinstance(entry, dict) and entry.get("transform"):
                val = _apply_transform(val, entry.get("transform"))
            key_vals.append(val)
        key = tuple(json.dumps(v, sort_keys=True, default=str) for v in key_vals)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(rec)

    groups: List[Dict[str, Any]] = []
    for key in order:
        members = buckets[key]
        if len(members) < min_group:
            # 小分组抑制：低于 min_group 的组不进入输出（防小样本暴露个体）
            continue
        first = members[0]
        row: Dict[str, Any] = {}
        for entry, name in zip(group_specs, group_names):
            val = first.get(name)
            if isinstance(entry, dict) and entry.get("transform"):
                val = _apply_transform(val, entry.get("transform"))
            row[name] = val
        for m in metrics:
            metric = m if isinstance(m, dict) else {"name": str(m)}
            field = metric.get("field")
            field = str(field) if field else None
            op = _metric_op(metric, field)
            out_name = str(metric.get("name") or op)
            if op == "count":
                value: Any = len(members) if field is None else sum(
                    1 for r in members if r.get(field) is not None)
            else:
                vals = []
                for r in members:
                    v = r.get(field) if field else None
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        vals.append(float(v))
                if not vals:
                    value = None
                elif op == "sum":
                    value = sum(vals)
                elif op == "avg":
                    value = sum(vals) / len(vals)
                elif op == "min":
                    value = min(vals)
                else:
                    value = max(vals)
            if eps is not None and anon is not None and isinstance(
                    value, (int, float)) and not isinstance(value, bool):
                noisy = anon.privatize(float(value), eps, sensitivity=1.0)
                if op == "count":
                    value = max(0, int(round(noisy)))
                else:
                    value = round(noisy, 4)
            row[out_name] = value
        groups.append(row)
    result: Dict[str, Any] = {
        "kind": VIEW_AGGREGATE,
        "min_group": min_group,
        "groups": groups,
    }
    if eps is not None:
        result["dp"] = {"epsilon": eps}
    return result, len(groups)


def _run_model_update(view_spec: Dict[str, Any],
                      records: List[Dict[str, Any]],
                      rng: Optional[random.Random] = None,
                      classification: str = "personal"
                      ) -> Tuple[Dict[str, Any], int]:
    declared = [_field_name(f) for f in (view_spec.get("features") or [])]
    declared = [f for f in declared if f]
    if not declared:
        # 未声明特征：取全部数值字段（排除直接标识符）
        names: List[str] = []
        for rec in records:
            for k, v in rec.items():
                if k in names or _is_direct_identifier(k):
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    names.append(k)
        declared = sorted(names)
    if not declared:
        raise ViewRejected("model_update 没有可用的数值特征字段")
    eps = _dp_epsilon(view_spec)
    anon = Anonymizer(rng=rng) if eps is not None else None
    n = len(records)
    features: Dict[str, Any] = {}
    for name in declared:
        vals = []
        for rec in records:
            v = rec.get(name)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(float(v))
        if not vals:
            continue
        mean = sum(vals) / len(vals)
        if eps is not None and anon is not None:
            # 均值敏感度按 1.0 粗界（演示级机制；正式阈值由披露策略约定）
            mean = round(anon.privatize(mean, eps, sensitivity=1.0), 4)
        features[name] = {"mean": round(mean, 6) if eps is None else mean,
                          "count": len(vals)}
    if not features:
        raise ViewRejected("model_update 的声明特征没有数值数据")
    result: Dict[str, Any] = {
        "kind": VIEW_MODEL_UPDATE,
        "n": n,
        "features": features,
    }
    if eps is not None:
        result["dp"] = {"epsilon": eps}
    return result, n


def _encode_view(obj: Dict[str, Any]) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str).encode("utf-8")


def execute_view(view_spec: Any, records: List[Dict[str, Any]], *,
                 classification: str, purpose: str,
                 offer_disclosure: Optional[Dict[str, Any]] = None,
                 available_rows: Optional[int] = None,
                 rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """把 ViewSpec 真正执行成受限视图（先判能不能给，再算怎么给）。

    Returns:
        ``{ok, view_kind, view_digest, disclosure_class, result, data,
           result_digest, rows, bytes, proof}``——``data`` 是视图 JSON 字节，
        绝不包含未列入规格的字段。

    Raises:
        ViewRejected: 判定不通过或无法执行。
    """
    if not isinstance(view_spec, dict):
        raise ViewRejected("披露规格须为对象（ViewSpec）")
    if not isinstance(records, list) or not records:
        raise ViewRejected("条目没有可执行的记录")
    if classification not in CLASSIFICATIONS:
        raise ViewRejected(f"分类非法: {classification!r}")
    judged = judge_view(
        view_spec, classification=classification, purpose=purpose,
        offer_disclosure=offer_disclosure, available_rows=available_rows)
    if not judged["ok"]:
        detail = "；".join(u["detail"] for u in judged["unsatisfied"])
        raise ViewRejected(detail or "披露规格判定不通过")

    kind = view_spec.get("kind")
    if kind == VIEW_RECORD:
        result, rows = _run_record_view(view_spec, records)
        risk = "medium"
    elif kind == VIEW_AGGREGATE:
        result, rows = _run_aggregate(view_spec, records, rng=rng)
        risk = "low" if _dp_epsilon(view_spec) is not None else "medium"
    elif kind == VIEW_MODEL_UPDATE:
        result, rows = _run_model_update(
            view_spec, records, rng=rng, classification=classification)
        risk = "medium"
    else:
        raise ViewRejected(f"未知披露类型: {kind!r}（仅支持 {'/'.join(VIEW_KINDS)}）")

    result["view_digest"] = judged["view_digest"]
    data = _encode_view(result)
    vd = judged["view_digest"]
    return {
        "ok": True,
        "view_kind": kind,
        "view_digest": vd,
        "disclosure_class": judged["disclosure_class"],
        "result": result,
        "data": data,
        "result_digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "rows": rows,
        "bytes": len(data),
        "proof": {
            "mode": "view",
            "view_kind": kind,
            "view_digest": vd,
            "pii_masked": 0,
            "pii_types": [],
            "residual_identifiers": 0,
            "risk_level": risk,
            "reversible": False,
            "note": (
                f"按披露规格 {kind} 当场生成的受限视图；不含原始条目字节，"
                "不可还原为原文。"
            ),
        },
    }


def execute_view_for_ref(vault, ref: str, view_spec: Any, *,
                         purpose: str,
                         offer_disclosure: Optional[Dict[str, Any]] = None
                         ) -> Dict[str, Any]:
    """从保险箱条目执行视图片段（仅供授权方本地计算视图时使用）。

    读原始条目只在**授权方本地**发生：结果只返回视图字节，原始字节不离开
    本函数作用域（不写回执、不进响应）。
    """
    meta = vault.get_meta(ref)
    if meta is None:
        raise ViewRejected(f"数据不存在或已销毁: {ref}")
    raw = vault.get(ref)
    if raw is None:
        raise ViewRejected(f"数据不存在或已销毁: {ref}")
    records = extract_records(raw)
    classification = derive_classification([meta])
    return execute_view(
        view_spec, records, classification=classification, purpose=purpose,
        offer_disclosure=offer_disclosure, available_rows=len(records))


# ----------------------------------------------------------------------
# 结果加密：买方 DID → X25519 公钥；每次响应临时 esk
# ----------------------------------------------------------------------
def _derive_delivery_key(shared: bytes, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=DELIVERY_KDF_INFO).derive(shared)


def _encrypt_result(data: bytes, recipient_did: str, aad: bytes) -> Dict[str, str]:
    recipient_pub = x25519_public_from_did(recipient_did)
    esk = X25519PrivateKey.generate()
    epk = esk.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    salt = os.urandom(16)
    shared = esk.exchange(X25519PublicKey.from_public_bytes(recipient_pub))
    key = _derive_delivery_key(shared, salt)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, data, aad)
    return {
        "cipher": "AES-256-GCM",
        "epk": b64encode(epk).decode("ascii"),
        "salt": b64encode(salt).decode("ascii"),
        "nonce": b64encode(nonce).decode("ascii"),
        "ciphertext": b64encode(ct).decode("ascii"),
    }


def _decrypt_result(master_key: bytes, result: Dict[str, str],
                    aad: bytes) -> bytes:
    seed = derive_ed25519_seed(master_key)
    priv = X25519PrivateKey.from_private_bytes(
        ed25519_seed_to_x25519_private(seed))
    epk = b64decode(result["epk"])
    shared = priv.exchange(X25519PublicKey.from_public_bytes(epk))
    key = _derive_delivery_key(shared, b64decode(result["salt"]))
    return AESGCM(key).decrypt(
        b64decode(result["nonce"]), b64decode(result["ciphertext"]), aad)


# ----------------------------------------------------------------------
# 服务端：请求入口校验 → 本地执行 → 核销 → 回执 → 审计
# ----------------------------------------------------------------------
def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


class DeliveryService:
    """在线授权交付端点（长在授权方首权内核内）。

    每个请求在**同一把锁**内完成：验签 → 撤销/过期/次数/能力 → 规格一致性 →
    执行视图 → 核销（次数递减在返回前）→ 写回执 → 写审计。拒绝同样写回执。
    这样并发请求打 limit=k 的 Grant 恰好只有 k 个成功，seq 1..k 无空洞无重复。

    Args:
        vault: 授权方数据保险箱（本地计算视图用）。
        identity: 授权方身份（SovereignIdentity，须已解锁）。
        lease_manager: 授权凭证管理器（可选；默认绑定同目录 .meta 台账，
            使撤销记录与 ``trade revoke`` 跨进程立即生效）。
    """

    def __init__(self, vault, identity, lease_manager: Optional[LeaseManager] = None):
        self.vault = vault
        self.identity = identity
        self._lease = lease_manager or LeaseManager(
            identity,
            revocation_path=identity.data_dir / ".meta" / "revocations.json",
            usage_path=identity.data_dir / ".meta" / "usage.json",
            ledger_path=identity.data_dir / ".meta" / "leases.json",
        )
        self._lock = threading.RLock()

    @property
    def lease_manager(self) -> LeaseManager:
        return self._lease

    def _refuse(self, cred: Capability, *, reason: str,
                channel: str, view_digest_value: Optional[str]) -> Dict[str, Any]:
        receipt = self._lease.record_refusal(
            cred, reason=reason, channel=channel,
            view_digest_value=view_digest_value)
        try:
            record_event(self.vault, cred.res or "", AUDIT_LEASE, {
                "event": "refused",
                "credential_id": cred.id(),
                "receipt_id": receipt["receipt_id"],
                "channel": channel,
                "reason": reason,
                "view_digest": view_digest_value,
            })
        except Exception:
            pass
        return {
            "protocol": DELIVERY_PROTOCOL,
            "decision": "refused",
            "receipt": receipt,
            "reason": reason,
        }

    def handle_request(self, payload: Any) -> Dict[str, Any]:
        """处理一次交付请求（不经过 HTTP，供测试与内嵌端点复用）。"""
        if not isinstance(payload, dict):
            raise DeliveryRequestError("交付请求须为 JSON 对象")
        proto = payload.get("protocol") or DELIVERY_PROTOCOL
        if proto != DELIVERY_PROTOCOL:
            raise DeliveryRequestError(f"不支持的交付协议: {proto!r}")
        gdict = payload.get("grant")
        if not isinstance(gdict, dict):
            raise DeliveryRequestError("缺少 grant（授权凭证）")
        try:
            cred = Capability.from_dict(gdict)
        except Exception as exc:
            raise DeliveryRequestError(f"授权凭证无法解析: {exc}")
        try:
            gid = cred.id()
        except Exception:
            raise DeliveryRequestError("授权凭证无法解析")
        req = payload.get("request")
        if req is None:
            req = {}
        if not isinstance(req, dict):
            raise DeliveryRequestError("request 须为对象")
        with self._lock:
            return self._handle_locked(cred, gid, req)

    def _handle_locked(self, cred: Capability, gid: str,
                       req: Dict[str, Any]) -> Dict[str, Any]:
        channel = lease_channel(cred) or CHANNEL_ONLINE
        granted_view = lease_view(cred)
        granted_vd = (view_digest(granted_view)
                      if isinstance(granted_view, dict) else None)

        if cred.iss != self.identity.did:
            return self._refuse(
                cred, reason=f"凭证签发方非本机（{cred.iss[:24]}…）",
                channel=channel, view_digest_value=granted_vd)

        if not self._lease.verify(cred):
            reason = self._lease.refusal_reason(cred)
            return self._refuse(cred, reason=reason, channel=channel,
                                view_digest_value=granted_vd)

        rid = req.get("grant_id")
        if rid and str(rid) != gid:
            return self._refuse(
                cred, reason="请求 grant_id 与凭证不一致", channel=channel,
                view_digest_value=granted_vd)
        if channel != CHANNEL_ONLINE:
            return self._refuse(
                cred, reason="凭证通道为 offline（应走离线受限视图 bundle）",
                channel=channel, view_digest_value=granted_vd)
        if not isinstance(granted_view, dict):
            # M3：无规格不交付（不是默认全给）
            return self._refuse(
                cred, reason="凭证缺少披露规格（无规格不交付）",
                channel=channel, view_digest_value=None)
        req_view = req.get("view_spec")
        if req_view is not None:
            if not isinstance(req_view, dict):
                return self._refuse(
                    cred, reason="请求披露规格须为对象（ViewSpec）",
                    channel=channel, view_digest_value=granted_vd)
            if view_digest(req_view) != granted_vd:
                return self._refuse(
                    cred, reason="请求披露规格与凭证不一致（不可放宽/篡改）",
                    channel=channel, view_digest_value=granted_vd)
        purpose = lease_purpose(cred)
        if purpose not in PURPOSES:
            return self._refuse(
                cred, reason=f"凭证缺少合法用途限定: {purpose!r}",
                channel=channel, view_digest_value=granted_vd)

        ref = cred.res or ""
        meta = self.vault.get_meta(ref)
        if meta is None:
            return self._refuse(
                cred, reason="条目不存在或已销毁", channel=channel,
                view_digest_value=granted_vd)
        try:
            tombstones = self.vault.list_tombstones() or {}
        except Exception:
            tombstones = {}
        if ref in tombstones:
            return self._refuse(
                cred, reason="条目已销毁（墓碑在案）", channel=channel,
                view_digest_value=granted_vd)
        if (meta.get("egress_policy") or "gated") == "never":
            return self._refuse(
                cred, reason="条目出站策略为 never，任何凭证都不放行",
                channel=channel, view_digest_value=granted_vd)

        try:
            executed = execute_view_for_ref(
                self.vault, ref, granted_view, purpose=purpose)
        except ViewRejected as exc:
            return self._refuse(
                cred, reason=f"披露规格执行被拒: {exc}", channel=channel,
                view_digest_value=granted_vd)
        except Exception as exc:
            return self._refuse(
                cred, reason=f"视图执行失败: {exc}", channel=channel,
                view_digest_value=granted_vd)

        # 次数递减在返回前（锁内）：核销与回执是一个动作
        receipt = self._lease.consume(
            cred, channel=CHANNEL_ONLINE,
            view_digest_value=executed["view_digest"],
            result_digest=executed["result_digest"],
            rows=executed["rows"], bytes_=len(executed["data"]))
        try:
            record_event(self.vault, ref, AUDIT_LEASE, {
                "event": "deliver",
                "credential_id": gid,
                "receipt_id": receipt["receipt_id"],
                "seq": receipt["seq"],
                "aud": cred.aud,
                "purpose": purpose,
                "channel": CHANNEL_ONLINE,
                "rows": executed["rows"],
                "bytes": len(executed["data"]),
                "view_kind": executed["view_kind"],
                "view_digest": executed["view_digest"],
                "result_digest": executed["result_digest"],
            })
        except Exception:
            pass

        aad = f"{gid}/{receipt['receipt_id']}".encode("utf-8")
        encrypted = _encrypt_result(executed["data"], cred.aud, aad)
        return {
            "protocol": DELIVERY_PROTOCOL,
            "decision": "delivered",
            "receipt": receipt,
            "result": encrypted,
        }


# ----------------------------------------------------------------------
# HTTP 端点：仅局域网/回环临时监听（F69）
# ----------------------------------------------------------------------
class _DeliveryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _DeliveryHandler(BaseHTTPRequestHandler):
    server_version = "DSAI-Delivery/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静默：不把请求内容/地址打进 stderr
        return

    def _send_json(self, code: int, obj: Dict[str, Any]):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if path in ("/health", DELIVERY_HEALTH_PATH):
            svc = self.server.delivery_service
            self._send_json(200, {
                "ok": True,
                "service": DELIVERY_PROTOCOL,
                "did": svc.identity.did,
            })
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if path != DELIVERY_PATH:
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
            result = self.server.delivery_service.handle_request(payload)
        except DeliveryRequestError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:  # 不把内部堆栈回给对方
            self._send_json(500, {"error": f"交付处理失败: {exc}"})
            return
        self.server.served += 1
        self._send_json(200, result)


class DeliveryServer:
    """临时交付端点（默认仅回环 127.0.0.1；``--lan`` 才绑 0.0.0.0）。

    生命周期由调用方掌握：``serve_forever()`` 阻塞到 TTL 到期 / ``once``
    处理一次 / 被 ``stop()`` 停止；测试可用 ``start_background()``。
    """

    def __init__(self, service: DeliveryService, host: str = "127.0.0.1",
                 port: int = 0, ttl_seconds: int = 600, once: bool = False):
        self.service = service
        self.host = host or "127.0.0.1"
        self.port = int(port or 0)
        self.ttl_seconds = int(ttl_seconds or 0)
        self.once = bool(once)
        self._httpd: Optional[_DeliveryHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._monitor: Optional[threading.Thread] = None
        self._stopped = False
        self._served = 0
        self._start_mono: Optional[float] = None

    @property
    def url(self) -> str:
        port = self.port or (self._httpd.server_port if self._httpd else 0)
        return f"http://{self.host}:{port}{DELIVERY_PATH}"

    @property
    def served(self) -> int:
        return self._httpd.served if self._httpd else self._served

    def start_background(self) -> "DeliveryServer":
        httpd = _DeliveryHTTPServer((self.host, self.port), _DeliveryHandler)
        httpd.delivery_service = self.service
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


# ----------------------------------------------------------------------
# 客户端：请求 → 解密结果
# ----------------------------------------------------------------------
class DeliveryClient:
    """买方客户端：持 Grant 向卖方端点请求一次交付。"""

    def __init__(self, identity):
        self.identity = identity

    @staticmethod
    def build_request(grant: Capability,
                      view_spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "protocol": DELIVERY_PROTOCOL,
            "grant": grant.to_dict(),
            "request": {
                "grant_id": grant.id(),
                "view_spec": (view_spec if view_spec is not None
                              else lease_view(grant)),
                "at": _now_iso(),
                "nonce": secrets.token_hex(16),
            },
        }

    def fetch(self, url: str, grant: Capability,
              view_spec: Optional[Dict[str, Any]] = None,
              timeout: float = 15) -> Dict[str, Any]:
        target = str(url or "").strip()
        if not target.startswith(("http://", "https://")):
            raise DeliveryUnreachable(f"交付端点 URL 非法: {url!r}")
        if not target.rstrip("/").endswith(DELIVERY_PATH):
            target = target.rstrip("/") + DELIVERY_PATH
        body = json.dumps(self.build_request(grant, view_spec),
                          ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            target, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "User-Agent": "dsai-os"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b""
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:
                obj = {}
            if isinstance(obj, dict) and obj.get("decision"):
                return self._finish(obj, grant)
            detail = obj.get("error") if isinstance(obj, dict) else ""
            raise DeliveryUnreachable(
                f"端点返回 HTTP {exc.code}{(': ' + str(detail)) if detail else ''}")
        except (urllib.error.URLError, OSError) as exc:
            raise DeliveryUnreachable(str(exc))
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise DeliveryUnreachable("端点返回的不是合法 JSON")
        if not isinstance(obj, dict):
            raise DeliveryUnreachable("端点返回格式异常")
        if obj.get("error") and not obj.get("decision"):
            raise DeliveryUnreachable(f"端点返回错误: {obj['error']}")
        return self._finish(obj, grant)

    def _finish(self, obj: Dict[str, Any], grant: Capability) -> Dict[str, Any]:
        decision = obj.get("decision")
        receipt = obj.get("receipt") or {}
        if decision != "delivered":
            return {"decision": "refused", "receipt": receipt,
                    "reason": obj.get("reason") or receipt.get("reason") or ""}
        result = obj.get("result") or {}
        gid = receipt.get("grant_id") or grant.id()
        aad = f"{gid}/{receipt.get('receipt_id')}".encode("utf-8")
        try:
            pt = _decrypt_result(self.identity.get_master_key(), result, aad)
        except Exception as exc:
            raise DeliveryUnreachable(f"交付结果解密失败: {exc}")
        try:
            parsed = json.loads(pt.decode("utf-8"))
        except Exception:
            parsed = None
        return {"decision": "delivered", "receipt": receipt,
                "result_bytes": pt, "result": parsed}
