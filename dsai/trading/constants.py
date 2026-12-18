#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 跨模块共享常量（单一事实来源）

交易期各子模块（lease / anonymize / pricing / compliance / market / broker）
须从本模块导入共享常量，避免同一语义在多个模块重复定义、漂移不一致。

    - 交易类型：仅 lease（授权使用）；plaintext 是拒绝哨兵（明文永不出内核）
      copy（脱敏副本买断）已作废——个人数据不可交易，见 docs/trade-model.md
    - 数据分类：public / personal / sensitive / critical
    - 无货币：不存在 amount / currency / 余额
    - 披露证明风险档：low / medium（high / critical 不可交付）
"""

# ---- 交易类型 ----
TRADE_LEASE = "lease"          # 授权使用（凭证可撤销、有时限、有次数上限）
TRADE_PLAINTEXT = "plaintext"  # 明文交易（永不；仅作拒绝哨兵，不是可选项）

# 唯一可交易的授权类型；明文永不入列
TRADE_TYPES = (TRADE_LEASE,)

# 已作废的交易类型（历史输入）：任何入口收到一律按策略拒绝，而不是当「未知参数」
RETIRED_TRADE_TYPES = ("copy",)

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

# ---- 可交付的披露证明风险档（高风险/不可逆不得交付）----
DELIVERABLE_RISKS = ("low", "medium")

# ---- 交易审计事件（写入 access_log；只写摘要，不写明文）----
AUDIT_REVIEW = "REVIEW"    # 合规审查（挂牌前 / 成交前各一条）
AUDIT_LIST = "LIST"        # 挂牌（Offer）上架 / 撤回
AUDIT_LEASE = "LEASE"      # 授权凭证（Grant）签发 / 成交
AUDIT_ACTIONS = (AUDIT_REVIEW, AUDIT_LIST, AUDIT_LEASE)
