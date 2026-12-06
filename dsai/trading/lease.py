#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 数据使用权交易凭证（lease/capability）

在成长期 Capability 基础上扩展交易语义（决策 #4 已拍板）：
    - 有效期（exp / nbf）
    - 撤销条件（RevocationRegistry）
    - 审计钩子（UDI.read_with 的 CREDENTIAL_READ 留痕）
    - 用途限定（purpose，写入签名的 cav 约束，密码学绑定、不可被剥离）
    - 交易对价（consideration，关联清算，写入签名的 cav 约束）

核心不变式：交易的是「授权」而非「明文」。lease 只授予买家「受控读取」
能力，原始明文永不离开主权内核；用途限定与对价都被卖方私钥签名，
买家无法篡改或脱去，平台无法伪造。

用法：
    lm = LeaseManager(identity, revocation_path, usage_path)
    cred = lm.issue(buyer_did, ref, purpose="analysis", ttl_hours=24, limit=10,
                    consideration={"amount": 30, "currency": "credits"})
    lm.revoke(cred.id())          # 撤销，凭证立即失效
    lm.verify(cred)               # 校验（验签→撤销→过期→用途）
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)

# 用途限定（决策 #4：限定分析 / 建模 / 训练）
PURPOSES = ("analysis", "modeling", "training")

# cav 约束操作符（写入签名，不可剥离）
_OP_PURPOSE = "purpose"
_OP_CONSIDERATION = "consideration"


def _validate_consideration(consideration: Any) -> Dict[str, Any]:
    """校验交易对价结构，非法则抛 ``ValueError``。

    对价将写入签名 cav 并关联清算，须为 ``{"amount": 非负数, "currency": 非空}``。
    """
    if not isinstance(consideration, dict):
        raise ValueError("交易对价须为对象，如 {'amount': 30, 'currency': 'credits'}")
    amount = consideration.get("amount")
    currency = consideration.get("currency")
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount < 0:
        raise ValueError("交易对价 amount 须为非负数值")
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError("交易对价 currency 须为非空字符串")
    return consideration


def lease_purpose(cred: Capability) -> Optional[str]:
    """从凭证 cav 提取用途限定。"""
    for c in cred.cav:
        if c.get("op") == _OP_PURPOSE:
            return c.get("value")
    return None


def lease_consideration(cred: Capability) -> Optional[Dict[str, Any]]:
    """从凭证 cav 提取交易对价。"""
    for c in cred.cav:
        if c.get("op") == _OP_CONSIDERATION:
            return c.get("value")
    return None


class LeaseManager:
    """数据使用权交易凭证管理器。

    签发 / 撤销 / 校验 lease，凭证语义完全复用成长期的 Capability
    （验签 → 查撤销 → 查过期/生效 → 查约束 → 查次数上限），
    交易语义（用途限定、对价）以签名 cav 约束形式嵌入，密码学绑定。

    Args:
        identity: 卖方身份（SovereignIdentity，须已解锁，提供 .did 与 .sign）。
        revocation_path: 撤销注册表持久化路径（可选）。
        usage_path: 使用次数计数持久化路径（可选）。
    """

    def __init__(self, identity, revocation_path: Optional[str] = None,
                 usage_path: Optional[str] = None,
                 ledger_path: Optional[str] = None):
        self.identity = identity
        self.registry = RevocationRegistry(revocation_path)
        self.usage = UsageTracker(usage_path)
        self.ledger_path = Path(ledger_path) if ledger_path else None
        self._ledger: List[Dict[str, Any]] = []
        if self.ledger_path and self.ledger_path.exists():
            try:
                self._ledger = json.loads(self.ledger_path.read_text("utf-8"))
            except (json.JSONDecodeError, OSError):
                self._ledger = []

    # ---- 签发 ----
    def issue(self, buyer_did: str, res: str, *,
              purpose: str, ttl_hours: Optional[int] = None,
              limit: Optional[int] = None,
              consideration: Optional[Dict[str, Any]] = None,
              cap: Optional[List[str]] = None,
              now=None) -> Capability:
        """签发一张数据使用权 lease 凭证。

        Args:
            buyer_did: 买方 DID（aud）。
            res: 资源标识（ref / schema / classification）。
            purpose: 用途限定，须在 ``PURPOSES`` 内（analysis/modeling/training）。
            ttl_hours: 有效期（小时），None 表示不限时（仍建议显式设置）。
            limit: 使用次数上限，None 表示不限次（用完即撤语义见 UsageTracker）。
            consideration: 交易对价（如 ``{"amount": 30, "currency": "credits"}``）。
            cap: 能力集合，默认 ``["read"]``（使用权=只读）。
            now: 注入时间（测试用），默认 UTC now。

        Returns:
            已签名的 Capability。
        """
        if purpose not in PURPOSES:
            raise ValueError(
                f"用途限定非法: {purpose!r}，须为 {', '.join(PURPOSES)}"
            )

        import datetime
        now = now or datetime.datetime.now(datetime.timezone.utc)

        cav: List[Dict[str, Any]] = [{"op": _OP_PURPOSE, "value": purpose}]
        if consideration is not None:
            cav.append(
                {"op": _OP_CONSIDERATION, "value": _validate_consideration(consideration)}
            )

        exp = None
        if ttl_hours is not None:
            exp = (now + datetime.timedelta(hours=ttl_hours)).isoformat()

        cred = Capability(
            iss=self.identity.did,
            aud=buyer_did,
            res=res,
            cap=cap or ["read"],
            cav=cav,
            exp=exp,
            limit=limit,
            privacy=0,
        )
        cred.sign(self.identity)
        self._record_issue(cred, purpose, consideration)
        return cred

    def _record_issue(self, cred: Capability, purpose: str,
                      consideration: Optional[Dict[str, Any]]):
        """登记签发审计（全程审计：签发 → 使用 → 撤销）。"""
        import datetime
        self._ledger.append({
            "id": cred.id(),
            "iss": cred.iss,
            "aud": cred.aud,
            "res": cred.res,
            "purpose": purpose,
            "consideration": consideration,
            "exp": cred.exp,
            "limit": cred.limit,
            "issued_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
        })
        self._save_ledger()

    def _save_ledger(self):
        if self.ledger_path:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            # 原子写：先写临时文件再 replace，防中断损坏台账
            tmp = self.ledger_path.with_suffix(self.ledger_path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._ledger, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.ledger_path)

    def list_active(self) -> List[Dict[str, Any]]:
        """列出活跃 lease（未撤销且未过期）。"""
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        active = []
        for rec in self._ledger:
            if self.registry.is_revoked(rec["id"]):
                continue
            if rec.get("exp"):
                try:
                    exp = datetime.datetime.fromisoformat(
                        rec["exp"].replace("Z", "+00:00")
                    )
                    if now >= exp:
                        continue
                except ValueError:
                    pass
            active.append(rec)
        return active

    # ---- 撤销 ----
    def revoke(self, credential_id: str):
        """撤销一张 lease（凭证立即失效）。"""
        self.registry.revoke(credential_id)

    def is_revoked(self, credential_id: str) -> bool:
        return self.registry.is_revoked(credential_id)

    def list_revoked(self) -> List[str]:
        return self.registry.list_revoked()

    # ---- 校验 ----
    def verifier(self) -> CredentialVerifier:
        """构造与当前注册表/计数绑定的校验器。"""
        return CredentialVerifier(
            revocation_registry=self.registry,
            usage_tracker=self.usage,
        )

    def verify(self, cred: Capability) -> bool:
        """校验 lease：验签 → 查撤销 → 查过期/约束 → 查次数上限。"""
        return self.verifier().verify(cred)

    def remaining_uses(self, cred: Capability) -> Optional[int]:
        """剩余使用次数（仅对有 limit 的凭证有意义）。"""
        if cred.limit is None:
            return None
        return max(0, cred.limit - self.usage.used(cred.id()))

    def consume(self, cred: Capability):
        """实际使用一次后消耗额度（仅对有 limit 的凭证）。"""
        if cred.limit is not None:
            self.usage.consume(cred.id())
