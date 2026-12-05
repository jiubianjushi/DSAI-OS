#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 本地权限分级 ACL（Access Control List）

数据主权的「本地守门人」：在授权凭证（Capability，密码学授权、可验证、可传播）
之上，叠加一层数据所有者本地可改、可即时撤销的权限策略，把「谁对什么数据
能做什么」落到可分级、可审计的本地规则，实现成长期「权限分级」能力。

设计对应 docs/acl-model.md V1.0，核心概念：

- 权限分级（总序）：deny < read < write < manage
- 主体（subject）：DID（did:dsai:...），支持通配 ``*``（任意主体）；
  所有者自身（owner_did）永久拥有 manage。
- 资源作用域（resource_type）：single（单条 ref）/ schema（类型）/
  classification（分类）/ all（全部）。
- 默认策略（默认拒绝，显式授权）：非 owner 对 public 只读，其余一律拒绝。
- 显式 deny 优先于一切授权（即便存在更宽的 grant，也能精确封禁某条数据）。

与授权凭证的分工：凭证回答「谁给谁、对什么、做什么」并用签名不可抵赖地证明；
ACL 回答「在本机本地、此刻，这个主体被允许做到哪一级」。凭证可公开传播，
ACL 是所有者私有策略——两者正交，共同构成「凭证授权 + 本地分级」的双层闸门。
"""

import json
from pathlib import Path
from typing import List, Optional

# ── 权限分级（总序，值越大权限越高）────────────────────────────
DENY = 0      # 显式拒绝（优先级最高，覆盖任何授权）
READ = 1      # 只读
WRITE = 2     # 读写（含创建 / 更新 / 删除）
MANAGE = 3    # 读写 + 转授（grant）

TIER_NAMES = {DENY: "deny", READ: "read", WRITE: "write", MANAGE: "manage"}
TIER_VALUES = {v: k for k, v in TIER_NAMES.items()}

# 资源作用域
RESOURCE_TYPES = ("single", "schema", "classification", "all")

# 动作 → 所需最低分级
ACTION_REQUIRE = {
    "read": READ,
    "write": WRITE,
    "grant": MANAGE,
}


class LocalACL:
    """本地权限分级 ACL（JSON 持久化）。

    Args:
        path: ACL 存储文件路径（建议与 vault 的 ``.meta`` 目录同级）。
        owner_did: 数据所有者 DID，永久拥有 manage，不可被授权或封禁。
    """

    def __init__(self, path, owner_did: str):
        self._path = Path(path)
        self.owner_did = owner_did
        self._entries: List[dict] = []
        if self._path.exists():
            self._load()

    # ── 持久化 ──────────────────────────────────────────────
    def _load(self):
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._entries = data.get("entries", [])
        except (json.JSONDecodeError, OSError):
            self._entries = []

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(
                {"version": 1, "owner": self.owner_did, "entries": self._entries},
                f, ensure_ascii=False, indent=2,
            )

    # ── 授权 / 撤销 ──────────────────────────────────────────
    def grant(self, subject: str, resource: str, resource_type: str,
              tier: str) -> dict:
        """授予某主体对某资源作用域的分级权限（同键覆盖）。"""
        if resource_type not in RESOURCE_TYPES:
            raise ValueError(f"未知资源作用域: {resource_type}")
        if tier not in TIER_VALUES:
            raise ValueError(f"未知权限分级: {tier}")
        if subject == self.owner_did:
            raise ValueError("所有者自身永久拥有 manage，无需授权")
        if resource_type == "all" and resource != "*":
            raise ValueError("all 作用域的资源标识必须为 '*'")

        # 同 subject + resource + resource_type 视为同一条，覆盖旧分级
        self._entries = [
            e for e in self._entries
            if not (e["subject"] == subject
                    and e["resource"] == resource
                    and e["resource_type"] == resource_type)
        ]
        entry = {
            "subject": subject,
            "resource": resource,
            "resource_type": resource_type,
            "tier": tier,
        }
        self._entries.append(entry)
        self._save()
        return entry

    def revoke(self, subject: str, resource: Optional[str] = None,
               resource_type: Optional[str] = None) -> int:
        """撤销授权；resource 省略时撤销该主体全部条目。返回撤销条数。"""
        before = len(self._entries)
        kept = []
        for e in self._entries:
            if e["subject"] != subject:
                kept.append(e)
                continue
            if resource is None:
                continue  # 撤销该主体全部
            if e["resource"] == resource and (
                resource_type is None or e["resource_type"] == resource_type
            ):
                continue
            kept.append(e)
        self._entries = kept
        self._save()
        return before - len(self._entries)

    def entries(self) -> List[dict]:
        """返回 ACL 条目副本（只读视图）。"""
        return [dict(e) for e in self._entries]

    # ── 判定 ────────────────────────────────────────────────
    def check(self, subject: str, action: str, *, ref: Optional[str] = None,
              schema: Optional[str] = None,
              classification: Optional[str] = None) -> bool:
        """判定某主体对某资源能否执行某动作（默认拒绝，显式授权）。

        资源上下文需同时传入可用的作用域维度（ref / schema / classification），
        用于匹配 single / schema / classification / all 四类作用域。
        """
        required = ACTION_REQUIRE.get(action)
        if required is None:
            return False  # 未知动作 → 默认拒绝

        # 所有者（数据主权者）永久拥有全部权限，不可封禁
        if subject == self.owner_did:
            return True

        matching = [
            e for e in self._entries
            if self._subject_matches(e["subject"], subject)
            and self._resource_matches(e, ref, schema, classification)
        ]

        if matching:
            # 显式 deny 优先于一切授权（精确封禁）
            if any(e["tier"] == "deny" for e in matching):
                return False
            best = max(TIER_VALUES[e["tier"]] for e in matching)
            return best >= required

        # 默认策略：非 owner 对 public 只读，其余默认拒绝
        if classification == "public":
            return required <= READ
        return False

    # ── 匹配助手 ─────────────────────────────────────────────
    @staticmethod
    def _subject_matches(entry_subject: str, subject: str) -> bool:
        return entry_subject == "*" or entry_subject == subject

    @staticmethod
    def _resource_matches(entry: dict, ref, schema, classification) -> bool:
        rt = entry["resource_type"]
        res = entry["resource"]
        if rt == "all":
            return True
        if rt == "single":
            return ref is not None and res == ref
        if rt == "schema":
            return schema is not None and res == schema
        if rt == "classification":
            return classification is not None and res == classification
        return False
