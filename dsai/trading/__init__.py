#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 授权层

交易的是「授权」与按规格当场生成的视图/结果，原始明文永不离开主权内核；
**不设货币**（对价只是条款）、**不提供副本交易**。
子模块：
    constants   跨模块共享常量（交易类型/分类/风险档，单一事实来源）
    disclosure  披露规格（ViewSpec）事前判定：三类 kind、分类×用途矩阵、分类派生
    lease       授权凭证（Grant）：用途/期限/次数/条款/披露规格，签名 cav 绑定，
                台账四类事件（issued/delivered/refused/revoked）
    anonymize   披露控制执行层：打码 / k-匿名 / l-多样性 / DP / 重标识报告
    pricing     价值评估（价值因子 + 价值档，无售价、无货币）
    compliance  授权前合规审查 + 挂牌前可交易性预检（不合规拦截、审查进审计）
    market      授权撮合（Offer/Demand/compatible R1–R7、状态机、可持久化）
    directory   授权撮合目录（T5 首个服务端组件：只收元数据/摘要，条件引荐，不定价不托管）
    federated   隐私计算（横向联邦学习，FedAvg 先行）+ 跨设备协议 dsai-federation/1
                （T6：只传权重与样本数、披露阈值、lease 用途握手校验）
    broker      交易编排器（预检→审查→挂牌→匹配→二次审查→签发→成交记录）
"""

from dsai.trading.constants import (
    TRADE_LEASE,
    TRADE_PLAINTEXT,
    TRADE_TYPES,
    RETIRED_TRADE_TYPES,
    CLASSIFICATION_PUBLIC,
    CLASSIFICATION_PERSONAL,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
    CLASSIFICATIONS,
    DELIVERABLE_RISKS,
)
from dsai.trading.disclosure import (
    VIEW_KINDS,
    MIN_GROUP_FLOOR,
    SENSITIVE_EPSILON_MAX,
    DIRECT_IDENTIFIERS,
    derive_classification,
    purpose_allowed,
    judge_view,
    view_digest,
)
from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    TERMS_BASIS,
    TRADE_CAPABILITY,
    CHANNEL_ONLINE,
    CHANNEL_OFFLINE,
    CHANNELS,
    EVENT_ISSUED,
    EVENT_DELIVERED,
    EVENT_REFUSED,
    EVENT_REVOKED,
    validate_terms,
    validate_channel,
    lease_purpose,
    lease_terms,
    lease_view,
    lease_channel,
    lease_necessity,
    necessity_digest,
)
from dsai.trading.anonymize import Anonymizer, SanitizedCopy
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer
from dsai.trading.market import (
    STATUS_OPEN,
    STATUS_MATCHED,
    STATUS_GRANTED,
    STATUS_WITHDRAWN,
    Listing,
    Order,
    Match,
    DealRecord,
    MarketPlatform,
    compatible,
    candidate_listings,
)
from dsai.trading.directory import (
    DIRECTORY_PROTOCOL,
    DIRECTORY_ROUTES,
    DirectoryRejected,
    DirectoryUnreachable,
    DirectoryService,
    DirectoryServer,
    DirectoryClient,
)
from dsai.trading.federated import (
    FEDERATION_PROTOCOL,
    FEDERATION_PATH,
    FEDERATION_PURPOSES,
    DisclosureThresholdError,
    FederationRequestError,
    FederationUnreachable,
    FederationService,
    FederationServer,
    FederationClient,
    LinearModel,
    FedClient,
    FedServer,
)
from dsai.trading.broker import TradeBroker

__all__ = [
    "TRADE_LEASE",
    "TRADE_PLAINTEXT",
    "TRADE_TYPES",
    "RETIRED_TRADE_TYPES",
    "CLASSIFICATION_PUBLIC",
    "CLASSIFICATION_PERSONAL",
    "CLASSIFICATION_SENSITIVE",
    "CLASSIFICATION_CRITICAL",
    "CLASSIFICATIONS",
    "DELIVERABLE_RISKS",
    "VIEW_KINDS",
    "MIN_GROUP_FLOOR",
    "SENSITIVE_EPSILON_MAX",
    "DIRECT_IDENTIFIERS",
    "derive_classification",
    "purpose_allowed",
    "judge_view",
    "view_digest",
    "LeaseManager",
    "PURPOSES",
    "TERMS_BASIS",
    "TRADE_CAPABILITY",
    "CHANNEL_ONLINE",
    "CHANNEL_OFFLINE",
    "CHANNELS",
    "EVENT_ISSUED",
    "EVENT_DELIVERED",
    "EVENT_REFUSED",
    "EVENT_REVOKED",
    "validate_terms",
    "validate_channel",
    "lease_purpose",
    "lease_terms",
    "lease_view",
    "lease_channel",
    "lease_necessity",
    "necessity_digest",
    "Anonymizer",
    "SanitizedCopy",
    "PricingAssistant",
    "ComplianceReviewer",
    "STATUS_OPEN",
    "STATUS_MATCHED",
    "STATUS_GRANTED",
    "STATUS_WITHDRAWN",
    "Listing",
    "Order",
    "Match",
    "DealRecord",
    "MarketPlatform",
    "compatible",
    "candidate_listings",
    "DIRECTORY_PROTOCOL",
    "DIRECTORY_ROUTES",
    "DirectoryRejected",
    "DirectoryUnreachable",
    "DirectoryService",
    "DirectoryServer",
    "DirectoryClient",
    "LinearModel",
    "FedClient",
    "FedServer",
    "FEDERATION_PROTOCOL",
    "FEDERATION_PATH",
    "FEDERATION_PURPOSES",
    "DisclosureThresholdError",
    "FederationRequestError",
    "FederationUnreachable",
    "FederationService",
    "FederationServer",
    "FederationClient",
    "TradeBroker",
]
