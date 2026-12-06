#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 跨模块共享常量（单一事实来源）

交易期各子模块（lease / anonymize / pricing / compliance / market / federated）
须从本模块导入共享常量，避免同一语义在多个模块重复定义、漂移不一致。

    - 交易类型：lease（使用权）/ copy（脱敏副本）/ plaintext（明文，永不）
    - 数据分类：public / personal / sensitive / critical
    - 货币：credits（1 钻 = 1 元，决策已拍板）
    - 可交付脱敏风险档：low / medium（high / critical 不可交付）
"""

# ---- 交易类型 ----
TRADE_LEASE = "lease"          # 数据使用权（授权凭证，可撤销、有时限）
TRADE_COPY = "copy"            # 脱敏后副本（一次性买断）
TRADE_PLAINTEXT = "plaintext"  # 明文交易（永不，明文不出主权内核）

# 可交易类型（明文永不入列）
TRADE_TYPES = (TRADE_LEASE, TRADE_COPY)

# ---- 数据分类（与核心保险箱/安全评估规范一致）----
CLASSIFICATION_PUBLIC = "public"
CLASSIFICATION_PERSONAL = "personal"
CLASSIFICATION_SENSITIVE = "sensitive"
CLASSIFICATION_CRITICAL = "critical"

CLASSIFICATIONS = (
    CLASSIFICATION_PUBLIC,
    CLASSIFICATION_PERSONAL,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
)

# ---- 货币 ----
CURRENCY = "credits"  # 1 钻 = 1 元（虚拟货币，决策已拍板）

# ---- 可交付的脱敏风险档（高风险/不可逆副本不得挂牌或交付）----
DELIVERABLE_RISKS = ("low", "medium")
