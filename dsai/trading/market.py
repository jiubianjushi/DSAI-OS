#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 授权撮合市场（零知识托管 / 条件匹配 / 可持久化）

**交易的对象不是数据也不是价格，是授权**（见 docs/trade-model.md）。因此这里
没有「挂牌价 / 出价 / 成交价」，也没有「清算」：
    - Offer（``Listing``）= 供给声明：密文引用 ref + 结构化元数据 +
      披露规格上限 ``disclosure`` + 约束 ``constraints``（用途 / 期限 / 次数 /
      署名与互惠义务）+ 授权条款 ``terms``（非货币）。
    - Demand（``Order``）= 需求声明：用途 + 期限 + 次数 + ``wanted_view`` +
      必要性声明 ``necessity`` + 接受义务 ``accepts``。
    - ``compatible(offer, demand, item_meta)`` = 条件相容（纯函数 R1–R7），
      失败返回**全部**原因；**没有排序、没有优先级、没有竞价**。
    - ``match()`` 只做发现，返回全部相容对；由受权方用 ``select_match`` 选定
      一对进入 ``matched``，再由授权方签发 Grant 后 ``grant_record`` 成交。
    - ``GrantRecord``（原 Trade/DealRecord）= 成交记录：只留凭证 ID / 条款 /
      时间戳，不记金额、不含明文。

核心不变式：
    - 挂牌与成交记录均不含明文正文，也不含任何货币字段。
    - 状态由事件驱动（转移表 ``_TRANSITIONS`` 一处定义），非法转移一律拒绝：
      ``open → matched → granted → closed``，``open/matched → withdrawn``；
      终态不可逆，**没有 renew / extend / transfer**。
    - 已 ``granted`` 的 Offer 不可再次成交（防双重授权 / 双花）。
    - 授权成交以凭证 ID 为凭据：没有凭证 ID 的 lease 成交不可记录。
    - 市场可落盘（``MarketPlatform(store_path=...)``）：进程重启后挂牌 / 需求 /
      成交记录仍在；落盘内容与 ``export()`` 一致，绝无明文。

用法：
    platform = MarketPlatform(store_path=".meta/market.json")
    lid = platform.list(listing)          # 授权方挂牌
    oid = platform.bid(order)             # 需求登记
    matches = platform.match()            # 条件相容（全部，不排序）
    m = platform.select_match(matches[0]) # 选定一对 → matched
    deal = platform.grant_record(m, credential_id=cred.id())
"""

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_TYPES,
    RETIRED_TRADE_TYPES,
    CLASSIFICATIONS,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
)
from dsai.trading.disclosure import (
    VIEW_RECORD,
    VIEW_AGGREGATE,
    VIEW_MODEL_UPDATE,
    VIEW_KINDS,
    MIN_GROUP_FLOOR,
    SENSITIVE_EPSILON_MAX,
    judge_view,
    view_digest,
    purpose_allowed,
    derive_classification,
)
from dsai.trading.lease import PURPOSES, validate_terms, validate_view_spec_shape
from dsai.trading.audit import AUDIT_LIST, record_event

# Offer / Demand 状态（模型 §5.2：事件驱动，终态不可逆）
STATUS_OPEN = "open"
STATUS_MATCHED = "matched"
STATUS_GRANTED = "granted"
STATUS_CLOSED = "closed"
STATUS_WITHDRAWN = "withdrawn"

# 状态转移表：一处定义，非法转移一律拒绝（没有 renew/extend/transfer）
_TRANSITIONS: Dict[str, Dict[str, frozenset]] = {
    "listing": {
        STATUS_OPEN: frozenset({STATUS_MATCHED, STATUS_WITHDRAWN}),
        STATUS_MATCHED: frozenset({STATUS_GRANTED, STATUS_WITHDRAWN}),
        STATUS_GRANTED: frozenset({STATUS_CLOSED}),
        STATUS_CLOSED: frozenset(),
        STATUS_WITHDRAWN: frozenset(),
    },
    "order": {
        STATUS_OPEN: frozenset({STATUS_MATCHED, STATUS_WITHDRAWN}),
        STATUS_MATCHED: frozenset({STATUS_GRANTED, STATUS_WITHDRAWN}),
        STATUS_GRANTED: frozenset({STATUS_CLOSED}),
        STATUS_CLOSED: frozenset(),
        STATUS_WITHDRAWN: frozenset(),
    },
}

# 向后兼容：历史代码从 market 导入 _TRADE_TYPES 仍可用
_TRADE_TYPES = TRADE_TYPES


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _transition(kind: str, obj: Any, new_status: str):
    """唯一的状态变更入口：查转移表，不允许的转移直接抛 ValueError。"""
    allowed = _TRANSITIONS.get(kind, {}).get(obj.status, frozenset())
    if new_status not in allowed:
        raise ValueError(
            f"非法状态转移: {kind} {obj.status} -> {new_status}"
        )
    obj.status = new_status


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """兼容 dataclass 与 dict 入参（``compatible`` 是纯函数）。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass
class Listing:
    """Offer（供给声明，**不含明文正文、不含价格**）。

    Attributes:
        seller_did: 授权方 DID（grantor）。
        data_ref: 数据密文引用（ref 是密文哈希，非明文）。
        schema: 数据 schema（结构化元数据，用于检索）。
        classification: 数据分类——**由 vault 元数据派生（M2）**；
            直连 vault 的 ``MarketPlatform`` 会比对申报值，不一致即拒。
        tags: 标签（结构化元数据）。
        size: 数据量（字节）。
        trade_type: 交易类型（仅 ``lease``；``copy`` 已作废）。
        purpose: 用途限定（lease 必填，须在 PURPOSES 内）。
        terms: 授权条款（非货币）：``{"basis": reciprocal|attribution|grant|none}``。
        description: 去标识化描述（可选）。
        disclosure: 披露规格上限 ``{kinds, fields?, min_group?, dp?}``——
            是上限不是本次视图（具体在 Grant 里，只能更粗不能更细）。
        constraints: 约束 ``{purposes, max_ttl_hours, max_uses, audiences,
            attribution_required, reciprocal_required}``。
        domain: 领域（可选；空表示不限领域）。
    """
    seller_did: str
    data_ref: str
    schema: str
    classification: str
    tags: List[str]
    size: int
    trade_type: str
    purpose: Optional[str] = None
    terms: Dict[str, Any] = field(default_factory=lambda: {"basis": "none"})
    description: str = ""
    disclosure: Dict[str, Any] = field(default_factory=dict)
    constraints: Dict[str, Any] = field(default_factory=dict)
    domain: str = ""
    listing_id: str = field(default_factory=lambda: _new_id("offer"))
    status: str = STATUS_OPEN
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Order:
    """Demand（受权方需求登记，原「出价」，无金额）。

    Attributes:
        buyer_did: 受权方 DID（grantee）。
        listing_id: 定向需求（若为空则按 schema / 领域匹配）。
        schema: 需求的数据 schema。
        trade_type: 期望交易类型（仅 lease）。
        purpose: 用途限定（lease 必填）。
        ttl_hours: 期望授权期限（小时）。
        uses: 期望使用次数上限。
        wanted_view: 期望的披露规格（ViewSpec）；须 ⊆ Offer 的披露上限。
        necessity: 必要性声明（逐字段说明为何需要，写进 Grant 摘要）。
        accepts: 接受的义务 ``{attribution: bool, reciprocal: bool}``。
        domain: 领域。
    """
    buyer_did: str
    listing_id: Optional[str] = None
    schema: str = ""
    trade_type: str = TRADE_LEASE
    purpose: Optional[str] = None
    ttl_hours: Optional[int] = None
    uses: Optional[int] = None
    wanted_view: Optional[Dict[str, Any]] = None
    necessity: Dict[str, str] = field(default_factory=dict)
    accepts: Dict[str, bool] = field(default_factory=dict)
    domain: str = ""
    order_id: str = field(default_factory=lambda: _new_id("demand"))
    status: str = STATUS_OPEN
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Match:
    """条件相容的匹配结果（无价格、不排序）。"""
    listing_id: str
    order_id: str
    seller_did: str
    buyer_did: str
    data_ref: str
    trade_type: str
    purpose: Optional[str]
    terms: Dict[str, Any]
    satisfied: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DealRecord:
    """成交记录（原 Trade/clear 正名；**不含明文、不含金额**）。

    只留凭证 ID / 条款 / 披露规格摘要 / 时间戳。
    """
    deal_id: str
    listing_id: str
    order_id: str
    seller_did: str
    buyer_did: str
    data_ref: str
    trade_type: str
    terms: Dict[str, Any]
    credential_id: Optional[str]
    recorded_at: str
    purpose: str = ""
    view_digest: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ----------------------------------------------------------------------
# Compatibility：条件相容（纯函数，R1–R7，失败返回全部原因）
# ----------------------------------------------------------------------
def compatible(offer: Any, demand: Any,
               item_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """判定 Offer 与 Demand 是否条件相容（docs/trade-model.md §3.3）。

    判定顺序固定、确定性、可复现；失败返回**全部** unsatisfied，不是第一条；
    没有排序、没有优先级、没有竞价。

    规则：
        R1 分类 × 用途矩阵允许
        R2 demand.purpose ∈ offer.constraints.purposes
        R3 demand.ttl_hours ≤ offer.constraints.max_ttl_hours
        R4 demand.uses ≤ offer.constraints.max_uses
        R5 demand.wanted_view ⊆ offer.disclosure（更粗可以、更细不行）
        R6 attribution_required / reciprocal_required → demand.accepts 对应为真
        R7 demand.domain ∈ offer.domain（或 Offer 不限领域）

    Returns:
        ``{"ok": bool, "satisfied": [rule, ...],
           "unsatisfied": [{"rule": str, "detail": str}, ...]}``
    """
    satisfied: List[str] = []
    unsat: List[Dict[str, str]] = []

    def ok(rule: str):
        satisfied.append(rule)

    def fail(rule: str, detail: str):
        unsat.append({"rule": rule, "detail": detail})

    classification = _attr(offer, "classification", "") or ""
    purpose = _attr(demand, "purpose")
    constraints = dict(_attr(offer, "constraints", None) or {})
    disclosure = dict(_attr(offer, "disclosure", None) or {})

    # R1 分类 × 用途矩阵
    if classification not in CLASSIFICATIONS:
        fail("classification_purpose", f"分类非法: {classification!r}")
    elif not purpose_allowed(classification, purpose):
        fail("classification_purpose",
             f"分类 {classification} 在用途 {purpose!r} 下不允许授权")
    else:
        ok("R1")

    # R2 用途在 Offer 允许范围内
    offered_purposes = constraints.get("purposes")
    if not offered_purposes:
        offered_purposes = [p for p in [_attr(offer, "purpose")] if p]
    if not offered_purposes or purpose in offered_purposes:
        ok("R2")
    else:
        fail("purpose_not_offered",
             f"用途 {purpose!r} 不在挂牌允许范围 {'/'.join(offered_purposes)}")

    # R3 期限相容
    max_ttl = constraints.get("max_ttl_hours")
    demand_ttl = _attr(demand, "ttl_hours")
    if max_ttl is None:
        ok("R3")
    elif demand_ttl is None:
        fail("ttl_exceeds", f"挂牌最长期限 {max_ttl}h，需求未声明期限")
    elif demand_ttl <= max_ttl:
        ok("R3")
    else:
        fail("ttl_exceeds", f"需求期限 {demand_ttl}h 超过挂牌上限 {max_ttl}h")

    # R4 次数相容
    max_uses = constraints.get("max_uses")
    demand_uses = _attr(demand, "uses")
    if max_uses is None:
        ok("R4")
    elif demand_uses is None:
        fail("uses_exceed", f"挂牌最多次数 {max_uses}，需求未声明次数")
    elif demand_uses <= max_uses:
        ok("R4")
    else:
        fail("uses_exceed", f"需求次数 {demand_uses} 超过挂牌上限 {max_uses}")

    # R5 披露规格 ⊆ Offer 披露上限
    wanted_view = _attr(demand, "wanted_view")
    if wanted_view is None:
        if classification == CLASSIFICATION_SENSITIVE:
            fail("view_too_fine",
                 "sensitive 需求必须声明 wanted_view（仅 aggregate / model_update）")
        else:
            ok("R5")
    else:
        judged = judge_view(
            wanted_view, classification=classification, purpose=purpose,
            offer_disclosure=disclosure)
        if judged["ok"]:
            ok("R5")
        else:
            detail = "；".join(u["detail"] for u in judged["unsatisfied"])
            fail("view_too_fine", detail)

    # R6 署名 / 互惠义务被接受
    accepts = dict(_attr(demand, "accepts", None) or {})
    missing_obligations = []
    if constraints.get("attribution_required") and not accepts.get("attribution"):
        missing_obligations.append("attribution（署名）")
    if constraints.get("reciprocal_required") and not accepts.get("reciprocal"):
        missing_obligations.append("reciprocal（对等回授）")
    if missing_obligations:
        fail("obligation_not_accepted",
             f"需求未接受义务: {'、'.join(missing_obligations)}")
    else:
        ok("R6")

    # R7 领域命中（Offer 不限领域则通配）
    offer_domain = _attr(offer, "domain", "") or ""
    demand_domain = _attr(demand, "domain", "") or ""
    if not offer_domain or (demand_domain and demand_domain == offer_domain):
        ok("R7")
    else:
        fail("domain_miss",
             f"需求领域 {demand_domain or '(未声明)'} 未命中挂牌领域 {offer_domain}")

    # M2：若给了条目元数据，分类必须与派生值一致（不采信 Offer 自报）
    if item_meta is not None:
        derived = derive_classification([item_meta])
        if classification != derived:
            fail("classification_mismatch",
                 f"Offer 分类 {classification!r} 与 vault 派生 {derived!r} 不一致")

    return {"ok": not unsat, "satisfied": satisfied, "unsatisfied": unsat}


def candidate_listings(order: Any, listings: Iterable[Any]) -> List[Any]:
    """候选挂牌范围（定向需求优先；否则按 schema / 领域过滤）。

    纯函数，供 ``MarketPlatform._candidates`` 与目录侧条件引荐共用——
    两处不得各写一份候选规则。无定向且无 schema/领域的目录需求不猜测，返回空。
    """
    items = list(listings)
    if _attr(order, "listing_id"):
        lid = _attr(order, "listing_id")
        return [l for l in items if _attr(l, "listing_id") == lid]
    out = []
    order_schema = _attr(order, "schema") or ""
    order_domain = _attr(order, "domain") or ""
    for listing in items:
        if order_schema and _attr(listing, "schema", "") != order_schema:
            continue
        if not order_schema and not order_domain:
            continue
        listing_domain = _attr(listing, "domain", "") or ""
        if order_domain and listing_domain and order_domain != listing_domain:
            continue
        out.append(listing)
    return out


class MarketPlatform:
    """授权撮合市场（零知识托管，无价格、无清算；可落盘）。

    Args:
        store_path: 持久化文件路径（可选）。给出时每次状态变更原子落盘
            （tmp + replace），重启后从该文件恢复挂牌 / 需求 / 成交记录。
        vault: 数据保险箱（可选）。给出时挂牌分类由 vault 元数据派生（M2），
            申报值只作比对，不一致即拒。
    """

    def __init__(self, store_path: Optional[str] = None, vault=None):
        self.store_path = Path(store_path) if store_path else None
        self.vault = vault
        self.listings: Dict[str, Listing] = {}
        self.orders: Dict[str, Order] = {}
        self.deals: List[DealRecord] = []
        self.imported_matches: Dict[str, Match] = {}
        if self.store_path and self.store_path.exists():
            self._load()

    # ---- 持久化 ----
    def _load(self):
        try:
            data = json.loads(self.store_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for raw in data.get("listings") or []:
            try:
                item = Listing(**raw)
            except TypeError:
                continue
            self.listings[item.listing_id] = item
        for raw in data.get("orders") or []:
            try:
                item = Order(**raw)
            except TypeError:
                continue
            self.orders[item.order_id] = item
        for raw in data.get("deals") or []:
            try:
                self.deals.append(DealRecord(**raw))
            except TypeError:
                continue
        for raw in data.get("matches") or []:
            try:
                item = Match(**raw)
            except TypeError:
                continue
            self.imported_matches[f"{item.listing_id}->{item.order_id}"] = item

    def _save(self):
        if not self.store_path:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(self.store_path.suffix + ".tmp")
        tmp.write_text(self.dumps(), encoding="utf-8")
        tmp.replace(self.store_path)

    # ---- 挂牌 ----
    def list(self, listing: Listing) -> str:
        """授权方挂牌（Offer），返回 offer_id。

        校验：交易类型、用途限定、分类派生（M2）、密文引用、数据量、条款、
        披露规格与约束结构；拒绝已作废的 copy、拒绝 critical、拒绝含货币字段。
        同一条目已有生效挂牌（open/matched）时拒绝重复挂牌（F43）。
        """
        if listing.trade_type in RETIRED_TRADE_TYPES:
            raise ValueError(
                f"交易类型非法: {listing.trade_type!r}（副本交易不提供，仅支持 lease 授权）"
            )
        if listing.trade_type not in TRADE_TYPES:
            raise ValueError(
                f"交易类型非法: {listing.trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）"
            )
        if listing.trade_type == TRADE_LEASE and listing.purpose not in PURPOSES:
            raise ValueError(f"lease 挂牌须限定用途（{', '.join(PURPOSES)}）")

        # 分类由 vault 元数据派生（M2），申报值只作比对
        if self.vault is not None:
            meta = self.vault.get_meta(listing.data_ref)
            if meta is None:
                raise ValueError("数据不存在或已销毁，不能挂牌")
            derived = derive_classification([meta])
            if not listing.classification:
                listing.classification = derived
            elif listing.classification != derived:
                raise ValueError(
                    f"分类申报与 vault 元数据不一致: 申报 {listing.classification!r}，"
                    f"派生 {derived!r}（分类不可申报）"
                )
        if listing.classification not in CLASSIFICATIONS:
            raise ValueError(
                f"数据分类非法: {listing.classification!r}，须为 {', '.join(CLASSIFICATIONS)}"
            )
        if listing.trade_type == TRADE_LEASE and listing.classification == CLASSIFICATION_CRITICAL:
            # 零知识托管自身的合规底线：critical 级数据永不开放授权
            raise ValueError("critical 级数据不开放授权（lease）")
        if not listing.data_ref or not listing.data_ref.strip():
            raise ValueError("data_ref 不能为空（须为密文引用）")
        if listing.size < 0:
            raise ValueError("数据量不能为负")
        validate_terms(listing.terms)
        self._normalize_offer(listing)

        # 重复挂牌检测（F43）：同一条目已有生效挂牌时提示而非静默重复
        for existing in self.listings.values():
            if (existing.seller_did == listing.seller_did
                    and existing.data_ref == listing.data_ref
                    and existing.trade_type == listing.trade_type
                    and existing.status in (STATUS_OPEN, STATUS_MATCHED)):
                raise ValueError(
                    f"重复挂牌：该条目已有生效挂牌 {existing.listing_id}"
                    "（先撤回或使用既有挂牌）"
                )

        self.listings[listing.listing_id] = listing
        self._save()
        if self.vault is not None:
            record_event(self.vault, listing.data_ref, AUDIT_LIST, {
                "event": "list",
                "offer_id": listing.listing_id,
                "classification": listing.classification,
                "purpose": listing.purpose,
                "terms_basis": (listing.terms or {}).get("basis"),
                "max_ttl_hours": (listing.constraints or {}).get("max_ttl_hours"),
                "max_uses": (listing.constraints or {}).get("max_uses"),
                "disclosure_kinds": list((listing.disclosure or {}).get("kinds") or []),
                "domain": listing.domain,
            })
        return listing.listing_id

    @staticmethod
    def _normalize_offer(listing: Listing):
        """补齐 disclosure / constraints 默认值（不覆盖调用方已给字段）。"""
        cls = listing.classification
        disc = dict(listing.disclosure or {})
        if not disc.get("kinds"):
            disc["kinds"] = (
                [VIEW_AGGREGATE, VIEW_MODEL_UPDATE]
                if cls == CLASSIFICATION_SENSITIVE
                else list(VIEW_KINDS)
            )
        disc.setdefault("min_group", MIN_GROUP_FLOOR)
        if cls == CLASSIFICATION_SENSITIVE:
            dp = dict(disc.get("dp") or {})
            dp.setdefault("required", True)
            dp.setdefault("epsilon_max", SENSITIVE_EPSILON_MAX)
            disc["dp"] = dp
        listing.disclosure = disc

        con = dict(listing.constraints or {})
        con.setdefault("purposes", [listing.purpose] if listing.purpose else [])
        con.setdefault("max_ttl_hours", None)
        con.setdefault("max_uses", None)
        con.setdefault("audiences", [])
        basis = (listing.terms or {}).get("basis", "none")
        con.setdefault("attribution_required", basis == "attribution")
        con.setdefault("reciprocal_required", basis == "reciprocal")
        listing.constraints = con

    # ---- 需求登记 ----
    def bid(self, order: Order) -> str:
        """受权方登记需求（Demand，无金额），返回 demand_id。"""
        if order.trade_type in RETIRED_TRADE_TYPES:
            raise ValueError(
                f"交易类型非法: {order.trade_type!r}（副本交易不提供，仅支持 lease 授权）"
            )
        if not order.trade_type:
            order.trade_type = TRADE_LEASE
        if order.trade_type not in TRADE_TYPES:
            raise ValueError(
                f"交易类型非法: {order.trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）"
            )
        if order.purpose not in PURPOSES:
            raise ValueError(f"lease 需求须声明用途（{', '.join(PURPOSES)}）")
        if order.ttl_hours is not None and order.ttl_hours <= 0:
            raise ValueError("需求期限须为正数（ttl_hours > 0）")
        if order.uses is not None and order.uses <= 0:
            raise ValueError("需求次数须为正整数（uses > 0）")
        if order.wanted_view is not None:
            validate_view_spec_shape(order.wanted_view)
        accepts = order.accepts or {}
        if not isinstance(accepts, dict):
            raise ValueError("accepts 须为对象（如 {'attribution': true}）")
        order.accepts = {k: bool(v) for k, v in accepts.items()}
        if not isinstance(order.necessity or {}, dict):
            raise ValueError("necessity 须为对象（字段 → 必要性说明）")
        self.orders[order.order_id] = order
        self._save()
        return order.order_id

    # ---- 交易信封（F67）：listing / demand / match 跨端交换（先文件，HTTP 可选） ----
    def check_pair(self, listing_id: str, order_id: str) -> Dict[str, Any]:
        """预览一对挂牌/需求是否条件相容（不改状态、不排序、无价格）。"""
        listing = self.listings.get(listing_id)
        if listing is None:
            raise KeyError(f"挂牌不存在: {listing_id}")
        order = self.orders.get(order_id)
        if order is None:
            raise KeyError(f"需求不存在: {order_id}")
        comp = compatible(listing, order)
        match = None
        if comp["ok"]:
            match = self._make_match(listing, order, comp).to_dict()
        return {"ok": comp["ok"], "satisfied": comp["satisfied"],
                "unsatisfied": comp["unsatisfied"], "match": match}

    def import_envelope(self, envelope: Dict[str, Any],
                        local_did: str = "") -> Dict[str, Any]:
        """校验并导入一个交易信封（验签 → 收件人比对 → 对象校验 → 落盘）。

        不采信信封自报的卖方/买方字段：``listing.seller_did`` /
        ``demand.buyer_did`` 必须等于签名来源，否则拒绝（防冒名）。
        """
        from dsai.trading.envelope import verify_envelope

        info = verify_envelope(envelope)
        recipient = info["recipient_did"]
        if local_did and recipient and recipient != local_did:
            raise ValueError(
                f"信封不是发给本机的（收件人 {recipient[:24]}…）")
        kind = info["kind"]
        payload = info["payload"]
        sender = info["sender_did"]

        if kind == "listing":
            if payload.get("status") not in (None, STATUS_OPEN):
                raise ValueError("只接受 open 状态的挂牌信封")
            if payload.get("seller_did") not in (None, "", sender):
                raise ValueError("挂牌 seller_did 与信封签名来源不一致")
            data = dict(payload)
            data["seller_did"] = sender
            data["status"] = STATUS_OPEN
            try:
                listing = Listing(**data)
            except TypeError as exc:
                raise ValueError(f"listing 信封字段非法: {exc}")
            if listing.trade_type in RETIRED_TRADE_TYPES:
                raise ValueError(
                    f"交易类型非法: {listing.trade_type!r}（副本交易不提供，仅支持 lease）")
            if listing.trade_type not in TRADE_TYPES:
                raise ValueError(
                    f"交易类型非法: {listing.trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）")
            if listing.trade_type == TRADE_LEASE \
                    and listing.purpose not in PURPOSES:
                raise ValueError(f"lease 挂牌须限定用途（{', '.join(PURPOSES)}）")
            if listing.classification not in CLASSIFICATIONS:
                raise ValueError(f"数据分类非法: {listing.classification!r}")
            if listing.classification == CLASSIFICATION_CRITICAL:
                raise ValueError("critical 级数据不开放授权（lease）")
            if not str(listing.data_ref or "").strip():
                raise ValueError("data_ref 不能为空")
            if listing.size < 0:
                raise ValueError("数据量不能为负")
            validate_terms(listing.terms)
            disc = dict(listing.disclosure or {})
            kinds = disc.get("kinds")
            if kinds is not None and any(k not in VIEW_KINDS for k in kinds):
                raise ValueError("disclosure.kinds 含未知披露类型")
            self._normalize_offer(listing)
            if listing.listing_id in self.listings:
                return {"kind": "listing", "id": listing.listing_id,
                        "imported": False, "duplicate": True,
                        "sender_did": sender}
            for existing in self.listings.values():
                if (existing.seller_did == listing.seller_did
                        and existing.data_ref == listing.data_ref
                        and existing.trade_type == listing.trade_type
                        and existing.status in (STATUS_OPEN, STATUS_MATCHED)):
                    return {"kind": "listing", "id": listing.listing_id,
                            "imported": False, "duplicate": True,
                            "existing_id": existing.listing_id,
                            "sender_did": sender}
            self.listings[listing.listing_id] = listing
            self._save()
            return {"kind": "listing", "id": listing.listing_id,
                    "imported": True, "duplicate": False,
                    "sender_did": sender}

        if kind == "demand":
            if payload.get("status") not in (None, STATUS_OPEN):
                raise ValueError("只接受 open 状态的需求信封")
            if payload.get("buyer_did") not in (None, "", sender):
                raise ValueError("需求 buyer_did 与信封签名来源不一致")
            data = dict(payload)
            data["buyer_did"] = sender
            data["status"] = STATUS_OPEN
            try:
                order = Order(**data)
            except TypeError as exc:
                raise ValueError(f"demand 信封字段非法: {exc}")
            if order.trade_type in RETIRED_TRADE_TYPES:
                raise ValueError(
                    f"交易类型非法: {order.trade_type!r}（副本交易不提供，仅支持 lease）")
            if order.trade_type not in TRADE_TYPES:
                raise ValueError(
                    f"交易类型非法: {order.trade_type!r}（仅支持 {'/'.join(TRADE_TYPES)}）")
            if order.purpose not in PURPOSES:
                raise ValueError(f"lease 需求须声明用途（{', '.join(PURPOSES)}）")
            if order.ttl_hours is not None and order.ttl_hours <= 0:
                raise ValueError("需求期限须为正数（ttl_hours > 0）")
            if order.uses is not None and order.uses <= 0:
                raise ValueError("需求次数须为正整数（uses > 0）")
            if order.wanted_view is not None:
                validate_view_spec_shape(order.wanted_view)
            accepts = order.accepts or {}
            if not isinstance(accepts, dict):
                raise ValueError("accepts 须为对象（如 {'attribution': true}）")
            order.accepts = {k: bool(v) for k, v in accepts.items()}
            if not isinstance(order.necessity or {}, dict):
                raise ValueError("necessity 须为对象（字段 → 必要性说明）")
            if order.order_id in self.orders:
                return {"kind": "demand", "id": order.order_id,
                        "imported": False, "duplicate": True,
                        "sender_did": sender}
            self.orders[order.order_id] = order
            self._save()
            return {"kind": "demand", "id": order.order_id,
                    "imported": True, "duplicate": False,
                    "sender_did": sender}

        # kind == "match"
        try:
            match = Match(**dict(payload))
        except TypeError as exc:
            raise ValueError(f"match 信封字段非法: {exc}")
        if sender not in (match.seller_did, match.buyer_did):
            raise ValueError("匹配信封来源既非挂牌方也非需求方")
        if match.trade_type != TRADE_LEASE:
            raise ValueError(f"匹配交易类型非法: {match.trade_type!r}（仅支持 lease）")
        if match.purpose not in PURPOSES:
            raise ValueError(f"匹配用途非法: {match.purpose!r}")
        validate_terms(match.terms)
        if not str(match.data_ref or "").strip():
            raise ValueError("匹配 data_ref 不能为空")
        key = f"{match.listing_id}->{match.order_id}"
        if key in self.imported_matches:
            return {"kind": "match", "id": key, "imported": False,
                    "duplicate": True, "sender_did": sender}
        self.imported_matches[key] = match
        self._save()
        return {"kind": "match", "id": key, "imported": True,
                "duplicate": False, "sender_did": sender}

    def list_imported_matches(self) -> List[Dict[str, Any]]:
        return [m.to_dict() for m in self.imported_matches.values()]

    # ---- 撮合 ----
    def match(self) -> List[Match]:
        """条件相容发现：返回全部相容对（**不改状态、不排序、无价格**）。

        由受权方用 ``select_match`` 选定一对后双方进入 ``matched``。
        """
        matches: List[Match] = []
        for order in self.orders.values():
            if order.status != STATUS_OPEN:
                continue
            for listing in self._candidates(order):
                if listing.status != STATUS_OPEN:
                    continue
                comp = compatible(listing, order)
                if comp["ok"]:
                    matches.append(self._make_match(listing, order, comp))
        return matches

    def _candidates(self, order: Order) -> List[Listing]:
        """候选挂牌：交给 ``candidate_listings``（与目录侧共用同一规则）。"""
        return candidate_listings(order, self.listings.values())

    @staticmethod
    def _make_match(listing: Listing, order: Order,
                    comp: Optional[Dict[str, Any]] = None) -> Match:
        return Match(
            listing_id=listing.listing_id,
            order_id=order.order_id,
            seller_did=listing.seller_did,
            buyer_did=order.buyer_did,
            data_ref=listing.data_ref,
            trade_type=listing.trade_type,
            purpose=listing.purpose or order.purpose,
            terms=dict(listing.terms or {"basis": "none"}),
            satisfied=list((comp or {}).get("satisfied") or []),
        )

    def select_pair(self, listing_id: str, order_id: str) -> Match:
        """按 ID 选定一对 Offer/Demand（校验存在、open 且条件仍相容）。"""
        listing = self.listings.get(listing_id)
        if listing is None:
            raise KeyError(f"挂牌不存在: {listing_id}")
        order = self.orders.get(order_id)
        if order is None:
            raise KeyError(f"需求不存在: {order_id}")
        return self.select_match(Match(
            listing_id=listing.listing_id,
            order_id=order.order_id,
            seller_did=listing.seller_did,
            buyer_did=order.buyer_did,
            data_ref=listing.data_ref,
            trade_type=listing.trade_type,
            purpose=listing.purpose or order.purpose,
            terms=dict(listing.terms or {"basis": "none"}),
        ))

    def select_match(self, match: Match) -> Match:
        """选定一对相容的 Offer/Demand，双方进入 ``matched``（事件驱动）。"""
        listing = self.listings.get(match.listing_id)
        order = self.orders.get(match.order_id)
        if listing is None or order is None:
            raise ValueError("匹配对不存在（挂牌或需求缺失）")
        if listing.status != STATUS_OPEN or order.status != STATUS_OPEN:
            raise ValueError("挂牌/需求不处于 open 状态，不能选定匹配")
        comp = compatible(listing, order)
        if not comp["ok"]:
            raise ValueError(
                "条件已不相容，不能选定匹配: "
                + "；".join(u["detail"] for u in comp["unsatisfied"])
            )
        _transition("listing", listing, STATUS_MATCHED)
        _transition("order", order, STATUS_MATCHED)
        self._save()
        return self._make_match(listing, order, comp)

    # ---- 成交记录 ----
    def grant_record(self, match: Match,
                     credential_id: Optional[str] = None,
                     view_digest_value: Optional[str] = None) -> DealRecord:
        """记录成交（原 ``clear`` 正名 ``grant_record``；无金额）。

        以市场内登记的挂牌/需求为准（不信任调用方传入的 ``Match`` 快照），
        并守卫状态机：只有处于 ``matched`` 的挂牌/需求可被记录（防重复 / 越权）。
        lease 成交必须给出授权凭证 ID（交付的是凭证，不是条目）。

        Args:
            match: 已选定的匹配结果（仅取 listing_id / order_id 定位）。
            credential_id: 授权成交的凭证 ID（lease 必填）。
            view_digest_value: 本次成交的披露规格摘要（可选，供审计对账）。
        """
        listing = self.listings.get(match.listing_id)
        order = self.orders.get(match.order_id)
        if listing is None or order is None:
            raise ValueError("匹配对不存在（挂牌或需求缺失），不能记录成交")
        if listing.status != STATUS_MATCHED or order.status != STATUS_MATCHED:
            raise ValueError(
                "挂牌/需求未处于已撮合状态，不能记录成交（防重复记录/越权记录）"
            )
        if listing.trade_type == TRADE_LEASE and not credential_id:
            raise ValueError("lease 交易成交须提供授权凭证 ID（交付的是凭证）")

        _transition("listing", listing, STATUS_GRANTED)
        _transition("order", order, STATUS_GRANTED)
        deal = DealRecord(
            deal_id=_new_id("deal"),
            listing_id=listing.listing_id,
            order_id=order.order_id,
            seller_did=listing.seller_did,
            buyer_did=order.buyer_did,
            data_ref=listing.data_ref,
            trade_type=listing.trade_type,
            terms=dict(listing.terms or {"basis": "none"}),
            credential_id=credential_id,
            recorded_at=_now_iso(),
            purpose=order.purpose or "",
            view_digest=view_digest_value,
        )
        self.deals.append(deal)
        self._save()
        return deal

    # ---- 撤回 ----
    def cancel_listing(self, listing_id: str) -> bool:
        """授权方撤下未成交的挂牌（open/matched → withdrawn；granted 不可撤）。"""
        listing = self.listings.get(listing_id)
        if listing is None or listing.status not in (STATUS_OPEN, STATUS_MATCHED):
            return False
        _transition("listing", listing, STATUS_WITHDRAWN)
        self._save()
        if self.vault is not None:
            record_event(self.vault, listing.data_ref, AUDIT_LIST, {
                "event": "withdraw", "offer_id": listing_id,
                "status": listing.status,
            })
        return True

    def cancel_order(self, order_id: str) -> bool:
        """受权方撤回未成交的需求（open/matched → withdrawn）。"""
        order = self.orders.get(order_id)
        if order is None or order.status not in (STATUS_OPEN, STATUS_MATCHED):
            return False
        _transition("order", order, STATUS_WITHDRAWN)
        self._save()
        return True

    # ---- 查询 / 审计 ----
    def has_listing(self, listing_id: str) -> bool:
        return listing_id in self.listings

    def get_listing(self, listing_id: str) -> Optional[Listing]:
        return self.listings.get(listing_id)

    def get_order(self, order_id: str) -> Optional[Order]:
        return self.orders.get(order_id)

    def list_open(self) -> List[Listing]:
        return [l for l in self.listings.values() if l.status == STATUS_OPEN]

    def list_listings(self) -> List[Dict[str, Any]]:
        return [l.to_dict() for l in self.listings.values()]

    def list_orders(self) -> List[Dict[str, Any]]:
        return [o.to_dict() for o in self.orders.values()]

    def list_deals(self) -> List[Dict[str, Any]]:
        return [d.to_dict() for d in self.deals]

    # ---- 序列化（零知识：导出不含任何明文正文、不含货币） ----
    def export(self) -> Dict[str, Any]:
        """导出市场状态（挂牌/需求/成交记录），供持久化；**不含明文正文**。"""
        return {
            "version": 1,
            "listings": [l.to_dict() for l in self.listings.values()],
            "orders": [o.to_dict() for o in self.orders.values()],
            "deals": [d.to_dict() for d in self.deals],
            "matches": [m.to_dict() for m in self.imported_matches.values()],
        }

    def dumps(self) -> str:
        return json.dumps(self.export(), ensure_ascii=False, indent=2, default=str)
