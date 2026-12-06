#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 数据市场协议（中心化撮合，零知识托管）

决策 #6.1（已拍板）：交易期采用**中心化市场平台**，负责「挂牌 / 询价 / 撮合 /
清算 / 审计」，但平台是**零知识托管**——永不接触明文与主密钥，只见
「密文引用（ref）+ 结构化元数据 + 脱敏产物摘要 + 授权凭证」。

这是「授权交易所」而非「数据交易所」：中心化只作用于交易流程，数据主权
仍归用户。平台的可替代性由「密文可迁移」保证（零知识托管 → 无锁定）。

核心不变式：
    - 挂牌（Listing）不含明文正文，只有 ref（密文哈希，非明文）+ 元数据
      （schema/classification/tags/size）+ 建议价 + 交易类型 + 用途限定。
    - 成交审计（Trade）不含明文，只留「凭证 ID + 对价 + 时间戳」。
    - 清算只记录「成交 + 凭证 ID + 对价」，真正的交付（lease 签发 / 脱敏
      副本生成）由卖方在本地主权内核执行，明文永不经过平台。

用法：
    platform = MarketPlatform()
    lid = platform.list(listing)          # 卖方挂牌
    oid = platform.bid(order)             # 买方出价
    matches = platform.match()            # 撮合（价格 + 类型匹配）
    trade = platform.clear(matches[0])    # 清算（留审计）
"""

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_COPY,
    TRADE_TYPES,
    CLASSIFICATIONS,
    CLASSIFICATION_CRITICAL,
    CURRENCY,
    DELIVERABLE_RISKS,
)
from dsai.trading.lease import PURPOSES

# 挂牌 / 出价 / 成交状态
STATUS_OPEN = "open"
STATUS_MATCHED = "matched"
STATUS_CANCELLED = "cancelled"
STATUS_CLEARED = "cleared"

# 向后兼容：历史代码从 market 导入 _TRADE_TYPES / CLASSIFICATIONS 仍可用
_TRADE_TYPES = TRADE_TYPES

# 可交付的脱敏证明风险档（高风险/不可逆副本不得挂牌）
_DELIVERABLE_RISKS = DELIVERABLE_RISKS


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _valid_proof_summary(proof_summary: Any) -> bool:
    """校验脱敏可逆性证明摘要是否「可交付」（不可逆且非高风险）。

    决策 #5：可逆性证明是合规审查的一部分。copy 挂牌必须携带
    ``SanitizedCopy.proof`` 的摘要（``reversible=False`` 且风险档 low/medium），
    证明副本确已脱敏、不可逆向还原明文，而非卖方空口自报。
    """
    if not isinstance(proof_summary, dict):
        return False
    if proof_summary.get("reversible", True) is not False:
        return False
    if proof_summary.get("risk_level") not in _DELIVERABLE_RISKS:
        return False
    return True


@dataclass
class Listing:
    """卖方挂牌（平台可见，**不含明文正文**）。

    Attributes:
        seller_did: 卖方 DID。
        data_ref: 待交易数据的密文引用（ref 是密文哈希，非明文）。
        schema: 数据 schema（结构化元数据，用于买方检索）。
        classification: 数据分类（public/personal/sensitive/critical）。
        tags: 标签（结构化元数据）。
        size: 数据量（字节）。
        suggested_price: 卖方挂牌价（钻）。
        trade_type: 交易类型（lease 使用权 / copy 脱敏副本）。
        purpose: 用途限定（lease 交易必填，须在 PURPOSES 内）。
        proof_summary: 脱敏可逆性证明摘要（copy 交易时附，不含明文）。
        description: 去标识化描述（可选，应已脱敏）。
    """
    seller_did: str
    data_ref: str
    schema: str
    classification: str
    tags: List[str]
    size: int
    suggested_price: int
    trade_type: str
    purpose: Optional[str] = None
    proof_summary: Optional[Dict[str, Any]] = None
    description: str = ""
    listing_id: str = field(default_factory=lambda: _new_id("list"))
    status: str = STATUS_OPEN
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Order:
    """买方出价（交易意向）。

    Attributes:
        buyer_did: 买方 DID。
        listing_id: 定向挂牌（若为空则按 schema 市场撮合）。
        schema: 期望的数据 schema（市场撮合用）。
        offer_price: 出价（钻）。
        trade_type: 期望交易类型。
        purpose: 用途限定。
    """
    buyer_did: str
    listing_id: Optional[str] = None
    schema: str = ""
    offer_price: int = 0
    trade_type: str = ""
    purpose: Optional[str] = None
    order_id: str = field(default_factory=lambda: _new_id("order"))
    status: str = STATUS_OPEN
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Match:
    """撮合结果（买卖双方意向匹配）。"""
    listing_id: str
    order_id: str
    seller_did: str
    buyer_did: str
    data_ref: str
    price: int
    trade_type: str
    purpose: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Trade:
    """成交审计（**不含明文**，只留凭证/对价/时间戳）。"""
    trade_id: str
    listing_id: str
    order_id: str
    seller_did: str
    buyer_did: str
    data_ref: str
    trade_type: str
    price: int
    currency: str
    credential_id: Optional[str]
    cleared_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MarketPlatform:
    """中心化撮合平台（零知识托管）。

    撮合规则（确定性）：
        - 定向出价（order.listing_id 匹配 listing）或市场出价（schema 匹配）。
        - 出价 >= 挂牌价。
        - 交易类型一致。
    清算只留审计（成交 + 凭证 ID + 对价），交付由卖方本地执行。
    """

    def __init__(self):
        self.listings: Dict[str, Listing] = {}
        self.orders: Dict[str, Order] = {}
        self.trades: List[Trade] = []

    # ---- 挂牌 ----
    def list(self, listing: Listing) -> str:
        """卖方挂牌，返回 listing_id。

        校验：交易类型、用途限定、分类、密文引用、数据量、挂牌价，
        以及 copy 交易的「可逆性证明」——确保挂牌的不是可逆向还原的明文副本。
        """
        if listing.trade_type not in _TRADE_TYPES:
            raise ValueError(f"交易类型非法: {listing.trade_type!r}")
        if listing.trade_type == TRADE_LEASE and listing.purpose not in PURPOSES:
            raise ValueError(f"lease 挂牌须限定用途（{', '.join(PURPOSES)}）")
        if listing.classification not in CLASSIFICATIONS:
            raise ValueError(
                f"数据分类非法: {listing.classification!r}，须为 {', '.join(CLASSIFICATIONS)}"
            )
        if listing.trade_type == TRADE_LEASE and listing.classification == CLASSIFICATION_CRITICAL:
            # 零知识平台自身的合规底线：critical 级数据永不开放使用权交易
            # （即使卖方绕过本地合规审查直接挂牌，平台也兜底拦截）
            raise ValueError("critical 级数据不开放使用权交易（lease）")
        if not listing.data_ref or not listing.data_ref.strip():
            raise ValueError("data_ref 不能为空（须为密文引用）")
        if listing.size < 0:
            raise ValueError("数据量不能为负")
        if listing.suggested_price < 0:
            raise ValueError("挂牌价不能为负")
        if listing.trade_type == TRADE_COPY and not _valid_proof_summary(listing.proof_summary):
            raise ValueError(
                "copy 挂牌须附可逆性证明摘要（reversible=False 且风险档 low/medium），"
                "证明副本已脱敏、不可逆向还原明文"
            )
        self.listings[listing.listing_id] = listing
        return listing.listing_id

    # ---- 出价 ----
    def bid(self, order: Order) -> str:
        """买方出价，返回 order_id。"""
        if order.trade_type and order.trade_type not in _TRADE_TYPES:
            raise ValueError(f"交易类型非法: {order.trade_type!r}")
        if order.offer_price < 0:
            raise ValueError("出价不能为负")
        self.orders[order.order_id] = order
        return order.order_id

    # ---- 撮合 ----
    def match(self) -> List[Match]:
        """撮合：返回所有可成交的匹配对（价格 + 类型匹配）。

        只撮合 status == open 的挂牌与出价；撮合成功后双方置 matched。
        """
        matches: List[Match] = []
        for order in list(self.orders.values()):
            if order.status != STATUS_OPEN:
                continue
            listing = self._find_listing(order)
            if listing is None or listing.status != STATUS_OPEN:
                continue
            if order.trade_type and order.trade_type != listing.trade_type:
                continue
            if order.offer_price < listing.suggested_price:
                continue
            # 成交价：买方出价（高于挂牌价则按出价，否则挂牌价）
            price = max(order.offer_price, listing.suggested_price)
            order.status = STATUS_MATCHED
            listing.status = STATUS_MATCHED
            matches.append(Match(
                listing_id=listing.listing_id,
                order_id=order.order_id,
                seller_did=listing.seller_did,
                buyer_did=order.buyer_did,
                data_ref=listing.data_ref,
                price=price,
                trade_type=listing.trade_type,
                purpose=listing.purpose or order.purpose,
            ))
        return matches

    def _find_listing(self, order: Order) -> Optional[Listing]:
        """定向出价优先，否则按 schema 匹配第一个可交易挂牌。"""
        if order.listing_id and order.listing_id in self.listings:
            return self.listings[order.listing_id]
        if order.schema:
            for listing in self.listings.values():
                if listing.schema == order.schema and listing.status == STATUS_OPEN:
                    return listing
        return None

    # ---- 清算 ----
    def clear(self, match: Match, credential_id: Optional[str] = None) -> Trade:
        """清算：留成交审计（无明文），返回 Trade。

        清算以平台内登记的挂牌/出价为准（不信任调用方传入的 ``Match`` 快照），
        并守卫状态机：只有处于 ``matched`` 的挂牌/出价可被清算，防重复清算
        （双花）与越权清算。

        Args:
            match: 撮合结果（仅取其 listing_id / order_id 定位）。
            credential_id: lease 交易交付的授权凭证 ID（lease 必填，copy 禁止）。
        """
        listing = self.listings.get(match.listing_id)
        order = self.orders.get(match.order_id)
        if listing is None or order is None:
            raise ValueError("撮合对不存在（挂牌或出价缺失），不能清算")
        if listing.status != STATUS_MATCHED or order.status != STATUS_MATCHED:
            raise ValueError(
                "挂牌/出价未处于已撮合状态，不能清算（防重复清算/越权清算）"
            )

        # 交付物与交易类型绑定：lease 交付授权凭证，copy 交付脱敏副本
        if listing.trade_type == TRADE_LEASE and not credential_id:
            raise ValueError("lease 交易清算须提供授权凭证 ID（交付的是凭证）")
        if listing.trade_type == TRADE_COPY and credential_id:
            raise ValueError("copy 交易交付脱敏副本，不应携带 lease 凭证 ID")

        # 成交价以平台内登记的挂牌/出价为权威来源
        price = max(order.offer_price, listing.suggested_price)
        trade = Trade(
            trade_id=_new_id("trade"),
            listing_id=listing.listing_id,
            order_id=order.order_id,
            seller_did=listing.seller_did,
            buyer_did=order.buyer_did,
            data_ref=listing.data_ref,
            trade_type=listing.trade_type,
            price=price,
            currency=CURRENCY,
            credential_id=credential_id,
            cleared_at=_now_iso(),
        )
        self.trades.append(trade)
        listing.status = STATUS_CLEARED
        order.status = STATUS_CLEARED
        return trade

    # ---- 撤销 ----
    def cancel_listing(self, listing_id: str) -> bool:
        """卖方撤下未成交的挂牌（已成交/已撮合不可撤）。"""
        listing = self.listings.get(listing_id)
        if listing is None or listing.status != STATUS_OPEN:
            return False
        listing.status = STATUS_CANCELLED
        return True

    def cancel_order(self, order_id: str) -> bool:
        """买方撤回未成交的出价。"""
        order = self.orders.get(order_id)
        if order is None or order.status != STATUS_OPEN:
            return False
        order.status = STATUS_CANCELLED
        return True

    # ---- 审计 / 查询 ----
    def list_open(self) -> List[Listing]:
        return [l for l in self.listings.values() if l.status == STATUS_OPEN]

    def list_trades(self) -> List[Dict[str, Any]]:
        return [t.to_dict() for t in self.trades]

    # ---- 序列化（零知识：导出不含任何明文正文） ----
    def export(self) -> Dict[str, Any]:
        """导出平台状态（挂牌/出价/成交），供持久化；**不含明文正文**。"""
        return {
            "listings": [l.to_dict() for l in self.listings.values()],
            "orders": [o.to_dict() for o in self.orders.values()],
            "trades": [t.to_dict() for t in self.trades],
        }

    def dumps(self) -> str:
        return json.dumps(self.export(), ensure_ascii=False, indent=2)
