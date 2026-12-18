#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 授权撮合目录（T5，首个服务端组件）

目录只做「条件引荐 + 元数据登记 + 成交事件」，**不定价、不托管资金、不见明文**：

    - 只存：挂牌/需求元数据（分类、数据量、披露规格摘要、可授条件）、
      ``ref8``（密文引用的前 8 位）、披露/证明摘要（``sha256:…``）、
      成交事件（条款与凭证 ID，无金额）。
    - 不存：任何条目正文、主密钥/密钥分片、可逆脱敏映射、DID 之外的明文身份、
      价格/金额/余额/托管字段。服务端入口按字段名拒收，存储层只按白名单构造
      记录，**未知字段绝不落盘**。
    - 条件匹配复用 ``market.compatible``（R1–R7 纯函数，单一判定来源）与
      ``market.candidate_listings``（候选范围），返回全部相容项，不排序、不竞价。
    - 登记以签名信封（``dsai-trade-envelope/1``）为凭：先验签，再确定来源；
      不采信载荷自报的 ``seller_did`` / ``buyer_did``。

协议 ``dsai-directory/1``（HTTP，默认仅回环）：

    GET  /health
    POST /listings          登记挂牌（body: {"envelope": <listing 信封>}）
    GET  /listings          浏览挂牌元数据（?purpose=&schema=&domain=&classification=）
    POST /demands           登记需求（body: {"envelope": <demand 信封>}）
    GET  /demands           浏览需求元数据
    GET  /refer?order_id=   给需求引荐相容挂牌
    GET  /refer?listing_id= 给挂牌引荐相容需求
    POST /deals             登记成交事件（body: {"envelope": <match 信封>}，
                            载荷须带 credential_id；无金额字段）
    GET  /deals             成交事件（条款与凭证 ID，无金额）

没有价格/余额/充值/提现/托管路由——这些入口在目录侧一律不存在（F71）。
边界文档：``docs/trading-directory-boundary.md``。
"""

import hashlib
import ipaddress
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from dsai.trading.constants import (
    CLASSIFICATIONS,
    CLASSIFICATION_CRITICAL,
    RETIRED_TRADE_TYPES,
    TRADE_LEASE,
    TRADE_TYPES,
)
from dsai.trading.disclosure import MIN_GROUP_FLOOR, VIEW_KINDS, view_digest
from dsai.trading.envelope import EnvelopeInvalid, verify_envelope
from dsai.trading.lease import PURPOSES, validate_terms, validate_view_spec_shape
from dsai.trading.market import (
    STATUS_OPEN,
    STATUS_WITHDRAWN,
    Listing,
    Order,
    candidate_listings,
    compatible,
)

DIRECTORY_PROTOCOL = "dsai-directory/1"
DIRECTORY_HEALTH_PATH = "/health"
DIRECTORY_LISTINGS_PATH = "/listings"
DIRECTORY_DEMANDS_PATH = "/demands"
DIRECTORY_REFER_PATH = "/refer"
DIRECTORY_DEALS_PATH = "/deals"

# 目录对外暴露的路由（除此之外一律 404——包括任何价格/余额/托管入口）
DIRECTORY_ROUTES = (
    DIRECTORY_HEALTH_PATH, DIRECTORY_LISTINGS_PATH, DIRECTORY_DEMANDS_PATH,
    DIRECTORY_REFER_PATH, DIRECTORY_DEALS_PATH,
)

_MAX_REQUEST_BYTES = 2 * 1024 * 1024

# 目录不接受字段名（出现在载荷任意层级即拒，不静默忽略）：正文/密钥/映射容器
FORBIDDEN_CONTENT_KEYS = frozenset({
    "content", "contents", "body", "text", "plaintext", "raw", "raw_text",
    "data", "records", "rows", "entry", "entries", "file", "files",
    "blob", "blobs", "bytes", "samples", "sample",
    "master_key", "master_key_hex", "key", "keys", "secret", "secrets",
    "seed", "seed_hex", "private_key", "shard", "shards", "key_share",
    "key_shares", "mapping", "mappings", "reversible_map", "reidentify_map",
    "reidentification_map", "reverse_map", "token_map",
    "正文", "原文", "内容", "密钥", "主密钥", "分片", "映射", "可逆映射",
})

# 目录不接受的价格/资金字段名（F71：不定价、不托管资金）
FORBIDDEN_MONEY_KEYS = frozenset({
    "price", "prices", "amount", "amounts", "currency", "currencies",
    "balance", "balances", "deposit", "deposits", "credit", "credits",
    "payment", "payments", "fee", "fees", "escrow", "cash", "money",
    "cost", "costs", "settlement", "settle", "pay", "prepay",
    "价格", "金额", "余额", "货币", "充值", "提现", "托管", "支付", "结算",
})

# 载荷里允许存在但**不入目录**的字段（去标识化描述 / 必要性声明 / 数据引用原文）
_LISTING_TOP_KEYS = frozenset({
    "listing_id", "seller_did", "data_ref", "schema", "classification",
    "tags", "size", "trade_type", "purpose", "terms", "description",
    "disclosure", "constraints", "domain", "status", "created_at", "proof",
})
_DEMAND_TOP_KEYS = frozenset({
    "order_id", "buyer_did", "listing_id", "schema", "trade_type", "purpose",
    "ttl_hours", "uses", "wanted_view", "necessity", "accepts", "domain",
    "status", "created_at",
})
_DEAL_TOP_KEYS = frozenset({
    "deal_id", "listing_id", "order_id", "seller_did", "buyer_did",
    "data_ref", "trade_type", "purpose", "terms", "satisfied",
    "credential_id", "view_digest", "recorded_at",
})

_CONSTRAINT_KEYS = frozenset({
    "purposes", "max_ttl_hours", "max_uses", "audiences",
    "attribution_required", "reciprocal_required",
})
_DISCLOSURE_KEYS = frozenset({
    "kinds", "fields", "non_sensitive_fields", "min_group", "dp",
    "field_sensitivity",
})
_ACCEPT_KEYS = frozenset({"attribution", "reciprocal"})

# 自由文本 / 字段名映射：只允许存在、绝不落盘，也不对其内部键名做禁词扫描
_NOT_STORED_TEXT_KEYS = frozenset({
    "description", "necessity", "field_sensitivity",
})


class DirectoryRejected(ValueError):
    """目录拒收（格式/签名/禁入字段/未声明字段/找不到对象）。"""

    def __init__(self, message: str, *, code: str = "E_DIRECTORY_REJECTED",
                 status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = int(status)


class DirectoryUnreachable(OSError):
    """目录不可达（客户端：连接失败/超时/响应不是合法 JSON）。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _deal_id(listing_id: str, order_id: str, credential_id: str) -> str:
    raw = f"{listing_id}|{order_id}|{credential_id}".encode("utf-8")
    return "deal_" + hashlib.sha256(raw).hexdigest()[:16]


def _check_forbidden_key(key: Any) -> None:
    low = str(key).strip().lower()
    if low in FORBIDDEN_MONEY_KEYS:
        raise DirectoryRejected(
            f"目录不接受字段 {key!r}：目录不定价、不托管资金"
            "（无价格/金额/余额/充值/提现/托管入口）")
    if low in FORBIDDEN_CONTENT_KEYS:
        raise DirectoryRejected(
            f"目录不接受字段 {key!r}：目录不存条目正文、主密钥/分片或可逆映射")


def _scan_forbidden(obj: Any) -> None:
    """递归扫描载荷里的键名；发现正文/密钥/映射/资金容器字段即拒。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            _check_forbidden_key(key)
            low = str(key).strip().lower()
            if low in _NOT_STORED_TEXT_KEYS:
                continue
            _scan_forbidden(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _scan_forbidden(item)


def _check_payload(payload: Dict[str, Any], allowed_top: frozenset) -> None:
    """入口白名单：先按禁词给出明确拒绝，再拒未声明字段，再扫嵌套。"""
    for key in payload:
        _check_forbidden_key(key)
        if key not in allowed_top:
            raise DirectoryRejected(
                f"目录只收元数据，不接受字段 {key!r}")
    _scan_forbidden(payload)


def _verified_payload(envelope: Any, expected_kind: str) -> Dict[str, Any]:
    """验签交易信封并返回 ``{sender, payload, envelope_id}``。"""
    try:
        info = verify_envelope(envelope)
    except EnvelopeInvalid as exc:
        raise DirectoryRejected(f"信封校验失败: {exc}")
    if info["kind"] != expected_kind:
        raise DirectoryRejected(
            f"信封类型不符: 期望 {expected_kind}，收到 {info['kind']}")
    payload = info["payload"]
    if not isinstance(payload, dict):
        raise DirectoryRejected("信封 payload 须为对象")
    return {
        "sender": info["sender_did"],
        "payload": payload,
        "envelope_id": info["envelope_id"],
    }


def _normalize_constraints(raw: Any) -> Dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise DirectoryRejected("constraints 须为对象")
    unknown = sorted(set(raw) - _CONSTRAINT_KEYS)
    if unknown:
        raise DirectoryRejected(
            f"挂牌约束含未声明字段: {', '.join(map(str, unknown))}")
    out: Dict[str, Any] = {}
    purposes = raw.get("purposes")
    if purposes is None:
        purposes = []
    if not isinstance(purposes, list) or any(p not in PURPOSES for p in purposes):
        raise DirectoryRejected(
            f"挂牌约束 purposes 非法（可选: {', '.join(PURPOSES)}）")
    out["purposes"] = list(purposes)
    max_ttl = raw.get("max_ttl_hours")
    if max_ttl is not None and (not _is_int(max_ttl) or max_ttl <= 0):
        raise DirectoryRejected("挂牌约束 max_ttl_hours 须为正整数或 null")
    out["max_ttl_hours"] = max_ttl
    max_uses = raw.get("max_uses")
    if max_uses is not None and (not _is_int(max_uses) or max_uses <= 0):
        raise DirectoryRejected("挂牌约束 max_uses 须为正整数或 null")
    out["max_uses"] = max_uses
    audiences = raw.get("audiences")
    if audiences is None:
        audiences = []
    if not isinstance(audiences, list):
        raise DirectoryRejected("挂牌约束 audiences 须为列表")
    out["audiences"] = list(audiences)
    for flag in ("attribution_required", "reciprocal_required"):
        value = raw.get(flag, False)
        if not isinstance(value, bool):
            raise DirectoryRejected(f"挂牌约束 {flag} 须为布尔值")
        out[flag] = value
    return out


def _normalize_disclosure(raw: Any) -> Dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise DirectoryRejected("disclosure 须为对象（披露规格上限）")
    unknown = sorted(set(raw) - _DISCLOSURE_KEYS)
    if unknown:
        raise DirectoryRejected(
            f"披露规格含未声明字段: {', '.join(map(str, unknown))}")
    kinds = raw.get("kinds")
    if kinds is not None:
        if not isinstance(kinds, list) or any(k not in VIEW_KINDS for k in kinds):
            raise DirectoryRejected(
                f"披露规格 kinds 非法（可选: {'/'.join(VIEW_KINDS)}）")
    min_group = raw.get("min_group")
    if min_group is not None and (not _is_int(min_group)
                                  or min_group < MIN_GROUP_FLOOR):
        raise DirectoryRejected(
            f"披露规格 min_group 须为 ≥ {MIN_GROUP_FLOOR} 的整数")
    dp = raw.get("dp")
    if dp is not None and not isinstance(dp, dict):
        raise DirectoryRejected("披露规格 dp 须为对象")
    fields = raw.get("fields")
    if fields is not None and not isinstance(fields, list):
        raise DirectoryRejected("披露规格 fields 须为列表")
    sens = raw.get("field_sensitivity")
    if sens is not None:
        if not isinstance(sens, dict):
            raise DirectoryRejected("披露规格 field_sensitivity 须为对象")
        for name, cls in sens.items():
            if cls not in CLASSIFICATIONS:
                raise DirectoryRejected(
                    f"field_sensitivity[{name!r}] 分类非法: {cls!r}")
    return dict(raw)


def _listing_from_record(rec: Dict[str, Any]) -> Listing:
    """由目录记录还原为条件匹配用的 ``Listing``（只含元数据）。"""
    return Listing(
        seller_did=rec["seller_did"],
        data_ref=rec.get("ref8", ""),
        schema=rec.get("schema", ""),
        classification=rec["classification"],
        tags=list(rec.get("tags") or []),
        size=int(rec.get("size") or 0),
        trade_type=rec["trade_type"],
        purpose=rec.get("purpose"),
        terms=dict(rec.get("terms") or {"basis": "none"}),
        domain=rec.get("domain", ""),
        disclosure=dict(rec.get("disclosure") or {}),
        constraints=dict(rec.get("constraints") or {}),
        listing_id=rec["listing_id"],
        status=STATUS_OPEN,
    )


def _order_from_record(rec: Dict[str, Any]) -> Order:
    """由目录记录还原为条件匹配用的 ``Order``（只含元数据）。"""
    return Order(
        buyer_did=rec["buyer_did"],
        listing_id=rec.get("listing_id"),
        schema=rec.get("schema", ""),
        trade_type=rec["trade_type"],
        purpose=rec.get("purpose"),
        ttl_hours=rec.get("ttl_hours"),
        uses=rec.get("uses"),
        wanted_view=rec.get("wanted_view"),
        accepts=dict(rec.get("accepts") or {}),
        domain=rec.get("domain", ""),
        order_id=rec["order_id"],
        status=STATUS_OPEN,
    )


def _public_listing(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "listing_id": rec["listing_id"],
        "seller_did": rec["seller_did"],
        "schema": rec.get("schema", ""),
        "classification": rec["classification"],
        "tags": list(rec.get("tags") or []),
        "size": rec.get("size", 0),
        "trade_type": rec["trade_type"],
        "purpose": rec.get("purpose"),
        "terms": dict(rec.get("terms") or {}),
        "domain": rec.get("domain", ""),
        "constraints": dict(rec.get("constraints") or {}),
        "disclosure": dict(rec.get("disclosure") or {}),
        "ref8": rec.get("ref8", ""),
        "disclosure_digest": rec.get("disclosure_digest"),
        "proof_digest": rec.get("proof_digest"),
        "status": rec.get("status", STATUS_OPEN),
        "registered_at": rec.get("registered_at"),
    }


def _public_demand(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "order_id": rec["order_id"],
        "buyer_did": rec["buyer_did"],
        "listing_id": rec.get("listing_id"),
        "schema": rec.get("schema", ""),
        "trade_type": rec["trade_type"],
        "purpose": rec.get("purpose"),
        "ttl_hours": rec.get("ttl_hours"),
        "uses": rec.get("uses"),
        "wanted_view": rec.get("wanted_view"),
        "wanted_view_digest": rec.get("wanted_view_digest"),
        "accepts": dict(rec.get("accepts") or {}),
        "domain": rec.get("domain", ""),
        "status": rec.get("status", STATUS_OPEN),
        "registered_at": rec.get("registered_at"),
    }


class DirectoryService:
    """授权撮合目录服务端（纯元数据；无价格/资金入口）。

    Args:
        store_path: 持久化文件路径（可选）。给出时每次变更原子落盘
            （tmp + replace），重启后恢复挂牌/需求/成交元数据。
    """

    def __init__(self, store_path: Optional[str] = None):
        self.store_path = Path(store_path) if store_path else None
        self._lock = threading.RLock()
        self.listings: Dict[str, Dict[str, Any]] = {}
        self.demands: Dict[str, Dict[str, Any]] = {}
        self.deals: List[Dict[str, Any]] = []
        if self.store_path and self.store_path.exists():
            self._load()

    # ---- 持久化（只写白名单字段；导出即整库 dump） ----
    def _load(self):
        try:
            data = json.loads(self.store_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for raw in data.get("listings") or []:
            if isinstance(raw, dict) and raw.get("listing_id"):
                self.listings[raw["listing_id"]] = raw
        for raw in data.get("demands") or []:
            if isinstance(raw, dict) and raw.get("order_id"):
                self.demands[raw["order_id"]] = raw
        for raw in data.get("deals") or []:
            if isinstance(raw, dict) and raw.get("deal_id"):
                self.deals.append(raw)

    def _save(self):
        if not self.store_path:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(self.store_path.suffix + ".tmp")
        tmp.write_text(self.dumps(), encoding="utf-8")
        tmp.replace(self.store_path)

    def export(self) -> Dict[str, Any]:
        """导出整库（只含白名单元数据；绝不含正文/密钥/映射/资金字段）。"""
        return {
            "version": 1,
            "protocol": DIRECTORY_PROTOCOL,
            "listings": [dict(r) for r in self.listings.values()],
            "demands": [dict(r) for r in self.demands.values()],
            "deals": [dict(d) for d in self.deals],
        }

    def dumps(self) -> str:
        return json.dumps(self.export(), ensure_ascii=False, indent=2,
                          default=str)

    # ---- 健康 ----
    def health(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "service": DIRECTORY_PROTOCOL,
                "listings": sum(1 for r in self.listings.values()
                                if r.get("status") == STATUS_OPEN),
                "demands": sum(1 for r in self.demands.values()
                               if r.get("status") == STATUS_OPEN),
                "deals": len(self.deals),
                "pricing": False,
                "custody": False,
            }

    # ---- 挂牌登记（F64） ----
    def register_listing(self, envelope: Any) -> Dict[str, Any]:
        """登记/撤回一条挂牌元数据（只收元数据与披露证明摘要，不收正文）。"""
        info = _verified_payload(envelope, "listing")
        sender, payload = info["sender"], info["payload"]
        _check_payload(payload, _LISTING_TOP_KEYS)

        if payload.get("seller_did") not in (None, "", sender):
            raise DirectoryRejected("挂牌 seller_did 与信封签名来源不一致")
        listing_id = str(payload.get("listing_id") or "").strip()
        if not listing_id:
            raise DirectoryRejected("挂牌缺少 listing_id")
        status = payload.get("status") or STATUS_OPEN
        if status not in (STATUS_OPEN, STATUS_WITHDRAWN):
            raise DirectoryRejected(
                f"目录只登记 open 状态的挂牌（收到 {status!r}）")

        trade_type = payload.get("trade_type") or TRADE_LEASE
        if trade_type in RETIRED_TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（副本交易不提供，仅支持 lease 授权）")
        if trade_type not in TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）")
        purpose = payload.get("purpose")
        if purpose not in PURPOSES:
            raise DirectoryRejected(
                f"lease 挂牌须限定用途（{', '.join(PURPOSES)}）")
        classification = payload.get("classification")
        if classification not in CLASSIFICATIONS:
            raise DirectoryRejected(f"数据分类非法: {classification!r}")
        if classification == CLASSIFICATION_CRITICAL:
            raise DirectoryRejected("critical 级数据不开放授权（lease）")
        data_ref = str(payload.get("data_ref") or "").strip()
        if not data_ref:
            raise DirectoryRejected("data_ref 不能为空（须为密文引用）")
        size = payload.get("size", 0)
        if not _is_int(size) or size < 0:
            raise DirectoryRejected("数据量须为非负整数")
        tags = payload.get("tags")
        if tags is None:
            tags = []
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            raise DirectoryRejected("tags 须为字符串列表")

        terms = payload.get("terms")
        if terms is None:
            terms = {"basis": "none"}
        if not isinstance(terms, dict):
            raise DirectoryRejected("terms 须为对象")
        try:
            validate_terms(terms)
        except ValueError as exc:
            raise DirectoryRejected(f"条款非法: {exc}")

        constraints = _normalize_constraints(payload.get("constraints"))
        disclosure = _normalize_disclosure(payload.get("disclosure"))
        disclosure_digest = view_digest(disclosure)
        proof = payload.get("proof")
        if proof is not None:
            if not isinstance(proof, dict) or not proof:
                raise DirectoryRejected("proof 须为非空对象（目录只保存其摘要）")
            proof_digest = view_digest(proof)
        else:
            proof_digest = None

        record: Dict[str, Any] = {
            "kind": "listing",
            "listing_id": listing_id,
            "seller_did": sender,
            "schema": str(payload.get("schema") or ""),
            "classification": classification,
            "tags": list(tags),
            "size": size,
            "trade_type": trade_type,
            "purpose": purpose,
            "terms": dict(terms),
            "domain": str(payload.get("domain") or ""),
            "constraints": constraints,
            "disclosure": disclosure,
            "ref8": data_ref[:8],
            "disclosure_digest": disclosure_digest,
            "proof_digest": proof_digest,
            "status": STATUS_OPEN,
            "registered_at": _now_iso(),
        }

        with self._lock:
            existing = self.listings.get(listing_id)
            if status == STATUS_WITHDRAWN:
                if existing is None or existing.get("seller_did") != sender:
                    raise DirectoryRejected(
                        f"撤回的挂牌不在目录: {listing_id}", status=404)
                existing["status"] = STATUS_WITHDRAWN
                existing["withdrawn_at"] = _now_iso()
                self._save()
                return {"kind": "listing", "id": listing_id,
                        "registered": False, "duplicate": False,
                        "withdrawn": True, "seller_did": sender,
                        "status": STATUS_WITHDRAWN}
            if existing is not None:
                if existing.get("seller_did") != sender:
                    raise DirectoryRejected(
                        f"挂牌 ID 已被其他授权方登记: {listing_id}")
                if existing.get("status") == STATUS_OPEN:
                    return {"kind": "listing", "id": listing_id,
                            "registered": False, "duplicate": True,
                            "seller_did": sender, "ref8": existing.get("ref8"),
                            "disclosure_digest": existing.get("disclosure_digest"),
                            "status": STATUS_OPEN}
            self.listings[listing_id] = record
            self._save()
        return {"kind": "listing", "id": listing_id, "registered": True,
                "duplicate": False, "seller_did": sender,
                "ref8": record["ref8"],
                "disclosure_digest": disclosure_digest,
                "proof_digest": proof_digest, "status": STATUS_OPEN}

    # ---- 需求登记（F65） ----
    def register_demand(self, envelope: Any) -> Dict[str, Any]:
        """登记/撤回一条需求元数据（necessity 等自由文本不入目录）。"""
        info = _verified_payload(envelope, "demand")
        sender, payload = info["sender"], info["payload"]
        _check_payload(payload, _DEMAND_TOP_KEYS)

        if payload.get("buyer_did") not in (None, "", sender):
            raise DirectoryRejected("需求 buyer_did 与信封签名来源不一致")
        order_id = str(payload.get("order_id") or "").strip()
        if not order_id:
            raise DirectoryRejected("需求缺少 order_id")
        status = payload.get("status") or STATUS_OPEN
        if status not in (STATUS_OPEN, STATUS_WITHDRAWN):
            raise DirectoryRejected(
                f"目录只登记 open 状态的需求（收到 {status!r}）")

        trade_type = payload.get("trade_type") or TRADE_LEASE
        if trade_type in RETIRED_TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（副本交易不提供，仅支持 lease）")
        if trade_type not in TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）")
        purpose = payload.get("purpose")
        if purpose not in PURPOSES:
            raise DirectoryRejected(f"lease 需求须声明用途（{', '.join(PURPOSES)}）")
        ttl_hours = payload.get("ttl_hours")
        if ttl_hours is not None and (not _is_int(ttl_hours) or ttl_hours <= 0):
            raise DirectoryRejected("需求期限须为正整数（ttl_hours > 0）")
        uses = payload.get("uses")
        if uses is not None and (not _is_int(uses) or uses <= 0):
            raise DirectoryRejected("需求次数须为正整数（uses > 0）")
        listing_id = payload.get("listing_id")
        if listing_id is not None and not isinstance(listing_id, str):
            raise DirectoryRejected("需求 listing_id 须为字符串或 null")

        wanted_view = payload.get("wanted_view")
        wanted_view_digest = None
        if wanted_view is not None:
            try:
                validate_view_spec_shape(wanted_view)
            except ValueError as exc:
                raise DirectoryRejected(f"期望披露规格非法: {exc}")
            wanted_view_digest = view_digest(wanted_view)

        accepts_raw = payload.get("accepts")
        if accepts_raw is None:
            accepts_raw = {}
        if not isinstance(accepts_raw, dict):
            raise DirectoryRejected("accepts 须为对象")
        unknown_accepts = sorted(set(accepts_raw) - _ACCEPT_KEYS)
        if unknown_accepts:
            raise DirectoryRejected(
                f"accepts 含未声明字段: {', '.join(map(str, unknown_accepts))}")
        accepts = {k: bool(v) for k, v in accepts_raw.items()}
        necessity = payload.get("necessity")
        if necessity is not None and not isinstance(necessity, dict):
            raise DirectoryRejected("necessity 须为对象（字段 → 必要性说明）")

        record: Dict[str, Any] = {
            "kind": "demand",
            "order_id": order_id,
            "buyer_did": sender,
            "listing_id": listing_id,
            "schema": str(payload.get("schema") or ""),
            "trade_type": trade_type,
            "purpose": purpose,
            "ttl_hours": ttl_hours,
            "uses": uses,
            "wanted_view": dict(wanted_view) if isinstance(wanted_view, dict) else None,
            "wanted_view_digest": wanted_view_digest,
            "accepts": accepts,
            "domain": str(payload.get("domain") or ""),
            "status": STATUS_OPEN,
            "registered_at": _now_iso(),
        }

        with self._lock:
            existing = self.demands.get(order_id)
            if status == STATUS_WITHDRAWN:
                if existing is None or existing.get("buyer_did") != sender:
                    raise DirectoryRejected(
                        f"撤回的需求不在目录: {order_id}", status=404)
                existing["status"] = STATUS_WITHDRAWN
                existing["withdrawn_at"] = _now_iso()
                self._save()
                return {"kind": "demand", "id": order_id,
                        "registered": False, "duplicate": False,
                        "withdrawn": True, "buyer_did": sender,
                        "status": STATUS_WITHDRAWN}
            if existing is not None:
                if existing.get("buyer_did") != sender:
                    raise DirectoryRejected(
                        f"需求 ID 已被其他需求方登记: {order_id}")
                if existing.get("status") == STATUS_OPEN:
                    return {"kind": "demand", "id": order_id,
                            "registered": False, "duplicate": True,
                            "buyer_did": sender,
                            "wanted_view_digest": existing.get("wanted_view_digest"),
                            "status": STATUS_OPEN}
            self.demands[order_id] = record
            self._save()
        return {"kind": "demand", "id": order_id, "registered": True,
                "duplicate": False, "buyer_did": sender,
                "wanted_view_digest": wanted_view_digest,
                "status": STATUS_OPEN}

    # ---- 条件引荐（F65：复用 compatible，不排序、无价格） ----
    def browse_listings(self, *, purpose: Optional[str] = None,
                        schema: Optional[str] = None,
                        domain: Optional[str] = None,
                        classification: Optional[str] = None,
                        include_withdrawn: bool = False) -> Dict[str, Any]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for rec in self.listings.values():
                if (not include_withdrawn
                        and rec.get("status") != STATUS_OPEN):
                    continue
                if purpose:
                    offered = list((rec.get("constraints") or {}).get("purposes") or [])
                    if rec.get("purpose") != purpose and purpose not in offered:
                        continue
                if schema and rec.get("schema") != schema:
                    continue
                if domain and rec.get("domain") != domain:
                    continue
                if classification and rec.get("classification") != classification:
                    continue
                out.append(_public_listing(rec))
            return {"listings": out, "count": len(out)}

    def browse_demands(self, *, purpose: Optional[str] = None,
                       schema: Optional[str] = None,
                       domain: Optional[str] = None,
                       include_withdrawn: bool = False) -> Dict[str, Any]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for rec in self.demands.values():
                if (not include_withdrawn
                        and rec.get("status") != STATUS_OPEN):
                    continue
                if purpose and rec.get("purpose") != purpose:
                    continue
                if schema and rec.get("schema") != schema:
                    continue
                if domain and rec.get("domain") != domain:
                    continue
                out.append(_public_demand(rec))
            return {"demands": out, "count": len(out)}

    def refer(self, *, order_id: Optional[str] = None,
              listing_id: Optional[str] = None) -> Dict[str, Any]:
        """条件引荐：给需求推荐相容挂牌，或给挂牌推荐相容需求。

        判定完全复用 ``market.compatible``（R1–R7）与
        ``market.candidate_listings``；**全部相容项都返回，不排序、不竞价**。
        """
        if bool(order_id) == bool(listing_id):
            raise DirectoryRejected(
                "引荐须且只能给出 order_id 或 listing_id 之一")
        with self._lock:
            if order_id:
                rec = self.demands.get(order_id)
                if rec is None:
                    raise DirectoryRejected(
                        f"需求不在目录: {order_id}", status=404)
                order = _order_from_record(rec)
                open_listings = [
                    _listing_from_record(r) for r in self.listings.values()
                    if r.get("status") == STATUS_OPEN
                ]
                matches: List[Dict[str, Any]] = []
                for listing in candidate_listings(order, open_listings):
                    comp = compatible(listing, order)
                    if comp["ok"]:
                        item = _public_listing(
                            self.listings[listing.listing_id])
                        item["satisfied"] = list(comp["satisfied"])
                        matches.append(item)
                return {"kind": "referral", "for": "demand",
                        "demand_id": order_id, "matches": matches,
                        "count": len(matches)}
            rec = self.listings.get(listing_id)
            if rec is None:
                raise DirectoryRejected(
                    f"挂牌不在目录: {listing_id}", status=404)
            matches = []
            if rec.get("status") == STATUS_OPEN:
                listing = _listing_from_record(rec)
                for d in self.demands.values():
                    if d.get("status") != STATUS_OPEN:
                        continue
                    order = _order_from_record(d)
                    if not candidate_listings(order, [listing]):
                        continue
                    comp = compatible(listing, order)
                    if comp["ok"]:
                        item = _public_demand(d)
                        item["satisfied"] = list(comp["satisfied"])
                        matches.append(item)
            return {"kind": "referral", "for": "listing",
                    "listing_id": listing_id, "matches": matches,
                    "count": len(matches)}

    # ---- 成交事件（条款与凭证 ID，无金额） ----
    def record_deal(self, envelope: Any) -> Dict[str, Any]:
        """登记成交事件：须为当事一方签名的 match 信封 + 凭证 ID。"""
        info = _verified_payload(envelope, "match")
        sender, payload = info["sender"], info["payload"]
        _check_payload(payload, _DEAL_TOP_KEYS)

        seller = str(payload.get("seller_did") or "").strip()
        buyer = str(payload.get("buyer_did") or "").strip()
        listing_id = str(payload.get("listing_id") or "").strip()
        order_id = str(payload.get("order_id") or "").strip()
        if not listing_id or not order_id or not seller or not buyer:
            raise DirectoryRejected(
                "成交事件缺少 listing_id / order_id / seller_did / buyer_did")
        if sender not in (seller, buyer):
            raise DirectoryRejected("成交事件只能由当事一方登记")
        trade_type = payload.get("trade_type") or TRADE_LEASE
        if trade_type in RETIRED_TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（副本交易不提供，仅支持 lease）")
        if trade_type not in TRADE_TYPES:
            raise DirectoryRejected(
                f"交易类型非法: {trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）")
        purpose = payload.get("purpose")
        if purpose not in PURPOSES:
            raise DirectoryRejected(f"成交用途非法: {purpose!r}")
        terms = payload.get("terms")
        if terms is None:
            terms = {"basis": "none"}
        if not isinstance(terms, dict):
            raise DirectoryRejected("成交条款须为对象")
        try:
            validate_terms(terms)
        except ValueError as exc:
            raise DirectoryRejected(f"条款非法: {exc}")
        credential_id = str(payload.get("credential_id") or "").strip()
        if not credential_id:
            raise DirectoryRejected(
                "成交事件须带授权凭证 ID（credential_id）")
        view_digest_value = payload.get("view_digest")
        if view_digest_value is not None and not isinstance(view_digest_value, str):
            raise DirectoryRejected("view_digest 须为字符串或 null")

        deal_id = str(payload.get("deal_id") or "").strip() \
            or _deal_id(listing_id, order_id, credential_id)
        record = {
            "kind": "deal",
            "deal_id": deal_id,
            "listing_id": listing_id,
            "order_id": order_id,
            "seller_did": seller,
            "buyer_did": buyer,
            "credential_id": credential_id,
            "terms": dict(terms),
            "purpose": purpose,
            "view_digest": view_digest_value,
            "recorded_at": _now_iso(),
        }
        with self._lock:
            for existing in self.deals:
                if existing.get("deal_id") == deal_id:
                    return {"kind": "deal", "id": deal_id,
                            "registered": False, "duplicate": True,
                            "credential_id": credential_id,
                            "sender_did": sender}
            self.deals.append(record)
            self._save()
        return {"kind": "deal", "id": deal_id, "registered": True,
                "duplicate": False, "credential_id": credential_id,
                "sender_did": sender}

    def list_deals(self) -> Dict[str, Any]:
        with self._lock:
            deals = [dict(d) for d in self.deals]
        return {"deals": deals, "count": len(deals)}


# ----------------------------------------------------------------------
# HTTP 端点（默认仅回环；无价格/余额/托管路由）
# ----------------------------------------------------------------------
class _DirectoryHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class _DirectoryHandler(BaseHTTPRequestHandler):
    server_version = "dsai-directory/1"

    def log_message(self, fmt, *args):  # 不记录请求日志（防把查询写进日志）
        pass

    def _send_json(self, status: int, obj: Dict[str, Any]):
        raw = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _send_rejected(self, exc: DirectoryRejected):
        self._send_json(exc.status, {"error": str(exc), "code": exc.code})

    def _read_json(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"error": "请求体为空"})
            return None
        if length > _MAX_REQUEST_BYTES:
            self._send_json(413, {"error": "请求体过大"})
            return None
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "请求不是合法 JSON"})
            return None
        if not isinstance(body, dict):
            self._send_json(400, {"error": "请求体须为 JSON 对象"})
            return None
        return body

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()
                 if v}
        svc = self.server.directory_service
        try:
            if path == DIRECTORY_HEALTH_PATH:
                self._send_json(200, svc.health())
                return
            if path == DIRECTORY_LISTINGS_PATH:
                result = svc.browse_listings(
                    purpose=query.get("purpose"),
                    schema=query.get("schema"),
                    domain=query.get("domain"),
                    classification=query.get("classification"),
                    include_withdrawn=query.get("include_withdrawn") == "1")
            elif path == DIRECTORY_DEMANDS_PATH:
                result = svc.browse_demands(
                    purpose=query.get("purpose"),
                    schema=query.get("schema"),
                    domain=query.get("domain"),
                    include_withdrawn=query.get("include_withdrawn") == "1")
            elif path == DIRECTORY_REFER_PATH:
                result = svc.refer(order_id=query.get("order_id"),
                                   listing_id=query.get("listing_id"))
            elif path == DIRECTORY_DEALS_PATH:
                result = svc.list_deals()
            else:
                self._send_json(404, {"error": "not found"})
                return
            self.server.served += 1
            self._send_json(200, result)
        except DirectoryRejected as exc:
            self._send_rejected(exc)
        except Exception as exc:  # 不把内部堆栈回给对方
            self._send_json(500, {"error": f"目录处理失败: {exc}"})

    def do_POST(self):
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path.rstrip("/") or "/"
        if path not in (DIRECTORY_LISTINGS_PATH, DIRECTORY_DEMANDS_PATH,
                        DIRECTORY_DEALS_PATH):
            self._send_json(404, {"error": "not found"})
            return
        body = self._read_json()
        if body is None:
            return
        if "envelope" not in body:
            self._send_json(400, {"error": '请求体须为 {"envelope": <交易信封>}'})
            return
        svc = self.server.directory_service
        try:
            if path == DIRECTORY_LISTINGS_PATH:
                result = svc.register_listing(body["envelope"])
            elif path == DIRECTORY_DEMANDS_PATH:
                result = svc.register_demand(body["envelope"])
            else:
                result = svc.record_deal(body["envelope"])
            self.server.served += 1
            self._send_json(200, result)
        except DirectoryRejected as exc:
            self._send_rejected(exc)
        except Exception as exc:
            self._send_json(500, {"error": f"目录处理失败: {exc}"})


class DirectoryServer:
    """授权撮合目录 HTTP 服务（默认仅回环 127.0.0.1；``--lan`` 才绑 0.0.0.0）。

    生命周期由调用方掌握：``serve_forever()`` 阻塞到 TTL 到期（``ttl_seconds>0``）
    / ``once`` 处理一次请求 / 被 ``stop()`` 停止；测试可用 ``start_background()``。
    """

    def __init__(self, service: DirectoryService, host: str = "127.0.0.1",
                 port: int = 0, ttl_seconds: int = 0, once: bool = False):
        self.service = service
        self.host = host or "127.0.0.1"
        self.port = int(port or 0)
        self.ttl_seconds = int(ttl_seconds or 0)
        self.once = bool(once)
        self._httpd: Optional[_DirectoryHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._monitor: Optional[threading.Thread] = None
        self._stopped = False
        self._served = 0
        self._start_mono: Optional[float] = None

    @property
    def url(self) -> str:
        port = self.port or (self._httpd.server_port if self._httpd else 0)
        return f"http://{self.host}:{port}"

    @property
    def served(self) -> int:
        return self._httpd.served if self._httpd else self._served

    def start_background(self) -> "DirectoryServer":
        httpd = _DirectoryHTTPServer((self.host, self.port), _DirectoryHandler)
        httpd.directory_service = self.service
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
# 客户端（HTTP；不发 Cookie、不带凭证以外的东西）
# ----------------------------------------------------------------------
def _host_is_direct(host: str) -> bool:
    """回环 / 私网 / 链路本地地址不走环境代理（目录只在回环或局域网）。

    否则设了 ``HTTP_PROXY`` 的机器会把本机目录请求绕到外部代理，
    端口关闭时还会收到代理的 502 而不是连接失败。
    """
    name = (host or "").strip().lower()
    if name in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


class DirectoryClient:
    """撮合目录客户端（元数据登记 / 浏览 / 条件引荐 / 成交事件）。"""

    def __init__(self, base_url: str, timeout: float = 15):
        target = str(base_url or "").strip().rstrip("/")
        if not target.startswith(("http://", "https://")):
            raise DirectoryUnreachable(f"目录 URL 非法: {base_url!r}")
        self.base_url = target
        self.timeout = float(timeout)
        host = urllib.parse.urlsplit(target).hostname or ""
        # 回环/局域网直连，不走 HTTP_PROXY；其余目标沿用环境代理
        handler = (urllib.request.ProxyHandler({})
                   if _host_is_direct(host)
                   else urllib.request.ProxyHandler())
        self._opener = urllib.request.build_opener(handler)

    def _request(self, method: str, path: str,
                 params: Optional[Dict[str, Any]] = None,
                 body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {"User-Agent": "dsai-os"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method,
                                     headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read() or b""
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception:
                obj = {}
            if not isinstance(obj, dict) or not obj.get("error"):
                # 非目录响应（如代理 502 页面）：按不可达处理，不是目录拒收
                raise DirectoryUnreachable(
                    f"目录返回 HTTP {exc.code}（非目录响应）")
            raise DirectoryRejected(
                str(obj["error"]),
                code=str(obj.get("code") or "E_DIRECTORY_REJECTED"),
                status=exc.code)
        except (urllib.error.URLError, OSError) as exc:
            raise DirectoryUnreachable(str(exc))
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise DirectoryUnreachable("目录返回的不是合法 JSON")
        if not isinstance(obj, dict):
            raise DirectoryUnreachable("目录返回格式异常")
        if obj.get("error") and not obj.get("ok"):
            raise DirectoryRejected(str(obj.get("error")))
        return obj

    def health(self) -> Dict[str, Any]:
        return self._request("GET", DIRECTORY_HEALTH_PATH)

    def publish_listing(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", DIRECTORY_LISTINGS_PATH,
                             body={"envelope": envelope})

    def publish_demand(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", DIRECTORY_DEMANDS_PATH,
                             body={"envelope": envelope})

    def browse_listings(self, *, purpose: Optional[str] = None,
                        schema: Optional[str] = None,
                        domain: Optional[str] = None,
                        classification: Optional[str] = None) -> Dict[str, Any]:
        return self._request("GET", DIRECTORY_LISTINGS_PATH, params={
            "purpose": purpose, "schema": schema, "domain": domain,
            "classification": classification,
        })

    def browse_demands(self, *, purpose: Optional[str] = None,
                       schema: Optional[str] = None,
                       domain: Optional[str] = None) -> Dict[str, Any]:
        return self._request("GET", DIRECTORY_DEMANDS_PATH, params={
            "purpose": purpose, "schema": schema, "domain": domain,
        })

    def refer(self, *, order_id: Optional[str] = None,
              listing_id: Optional[str] = None) -> Dict[str, Any]:
        return self._request("GET", DIRECTORY_REFER_PATH, params={
            "order_id": order_id, "listing_id": listing_id,
        })

    def record_deal(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", DIRECTORY_DEALS_PATH,
                             body={"envelope": envelope})

    def deals(self) -> Dict[str, Any]:
        return self._request("GET", DIRECTORY_DEALS_PATH)


__all__ = [
    "DIRECTORY_PROTOCOL", "DIRECTORY_HEALTH_PATH", "DIRECTORY_LISTINGS_PATH",
    "DIRECTORY_DEMANDS_PATH", "DIRECTORY_REFER_PATH", "DIRECTORY_DEALS_PATH",
    "DIRECTORY_ROUTES", "FORBIDDEN_CONTENT_KEYS", "FORBIDDEN_MONEY_KEYS",
    "DirectoryRejected", "DirectoryUnreachable", "DirectoryService",
    "DirectoryServer", "DirectoryClient",
]
