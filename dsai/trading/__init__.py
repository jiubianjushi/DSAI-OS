#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 数据价值变现层

交易的是「授权」与「脱敏产物」，原始明文永不离开主权内核。
子模块：
    constants   跨模块共享常量（交易类型/分类/货币/风险档，单一事实来源）
    lease       数据使用权交易凭证（lease/capability 扩展交易语义）
    anonymize   脱敏副本 + 可逆性证明（k-匿名 + l-多样性 + 差分隐私）
    pricing     AI 定价辅助（价值评估 + 建议价，用户拍板）
    compliance  交易前合规审查（不合规拦截）
    market      数据市场协议（中心化撮合，零知识托管）
    federated   隐私计算（横向联邦学习，FedAvg 先行）
    broker      交易编排器（跨模块整合：合规→挂牌→清算→交付闭环）
"""

from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_COPY,
    TRADE_PLAINTEXT,
    TRADE_TYPES,
    CLASSIFICATION_PUBLIC,
    CLASSIFICATION_PERSONAL,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
    CLASSIFICATIONS,
    CURRENCY,
    DELIVERABLE_RISKS,
)
from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    lease_purpose,
    lease_consideration,
)
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer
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
from dsai.trading.broker import TradeBroker

__all__ = [
    "TRADE_LEASE",
    "TRADE_COPY",
    "TRADE_PLAINTEXT",
    "TRADE_TYPES",
    "CLASSIFICATION_PUBLIC",
    "CLASSIFICATION_PERSONAL",
    "CLASSIFICATION_SENSITIVE",
    "CLASSIFICATION_CRITICAL",
    "CLASSIFICATIONS",
    "CURRENCY",
    "DELIVERABLE_RISKS",
    "LeaseManager",
    "PURPOSES",
    "lease_purpose",
    "lease_consideration",
    "Anonymizer",
    "SanitizedCopy",
    "PricingAssistant",
    "ComplianceReviewer",
    "Listing",
    "Order",
    "Match",
    "Trade",
    "MarketPlatform",
    "LinearModel",
    "FedClient",
    "FedServer",
    "TradeBroker",
]
