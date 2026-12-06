#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 数据价值变现层

交易的是「授权」与「脱敏产物」，原始明文永不离开主权内核。
子模块：
    lease       数据使用权交易凭证（lease/capability 扩展交易语义）
    anonymize   脱敏副本 + 可逆性证明（k-匿名 + l-多样性 + 差分隐私）
    pricing     AI 定价辅助（价值评估 + 建议价，用户拍板）
    compliance  交易前合规审查（不合规拦截）
    market      数据市场协议（中心化撮合，零知识托管）
    federated   隐私计算（横向联邦学习，FedAvg 先行）
"""

from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    lease_purpose,
    lease_consideration,
)
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import (
    ComplianceReviewer,
    TRADE_LEASE,
    TRADE_COPY,
    TRADE_PLAINTEXT,
)
from dsai.trading.market import (
    Listing,
    Order,
    Match,
    Trade,
    MarketPlatform,
)
from dsai.trading.federated import (
    LinearModel,
    FedClient,
    FedServer,
)

__all__ = [
    "LeaseManager",
    "PURPOSES",
    "lease_purpose",
    "lease_consideration",
    "Anonymizer",
    "SanitizedCopy",
    "PricingAssistant",
    "ComplianceReviewer",
    "TRADE_LEASE",
    "TRADE_COPY",
    "TRADE_PLAINTEXT",
    "Listing",
    "Order",
    "Match",
    "Trade",
    "MarketPlatform",
    "LinearModel",
    "FedClient",
    "FedServer",
]
