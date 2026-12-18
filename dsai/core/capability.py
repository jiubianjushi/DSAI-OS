#!/usr/bin/env python3
"""
DSAI-OS — 授权凭证（Capability）

遵循 docs/capability-spec.md V1.0。一张凭证回答五个问题：
    谁给谁（iss→aud）、对什么（res）、做什么（cap）、什么条件下（约束）、如何验证（签名）。

Phase 1 落地范围：
    - 凭证 JSON 结构与签名 / 验签
    - 撤销注册表（本地 JSON 持久化）
    - 校验器 CredentialVerifier（验签 → 查撤销 → 查过期 → 查约束）
    - 委托链（prf）、衰减（cav）、次数上限（limit）字段已定义，完整语义留待 Phase 2
"""

import json
import hashlib
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Callable
from datetime import datetime, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

from dsai.core.did import public_key_from_did

# 允许的能力集合
CAPABILITIES = {"read", "derive", "compute", "mutate"}
# 隐私计算层级 0–5
PRIVACY_LEVELS = set(range(6))


def _parse_iso(s: str) -> datetime:
    """解析 ISO8601 时间（兼容 'Z' 后缀）"""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class Capability:
    """授权凭证"""
    iss: str
    aud: str
    res: str
    res_type: str = "single"
    cap: List[str] = field(default_factory=lambda: ["read"])
    cav: List[Dict[str, Any]] = field(default_factory=list)
    nbf: Optional[str] = None
    exp: Optional[str] = None
    limit: Optional[int] = None
    privacy: int = 0
    inherit: Dict[str, Any] = field(default_factory=dict)
    derived_from: List[str] = field(default_factory=list)
    prf: List[str] = field(default_factory=list)
    alg: str = "Ed25519"
    sig: Optional[str] = None

    def to_dict(self, include_sig: bool = True) -> dict:
        d = {
            "iss": self.iss,
            "aud": self.aud,
            "res": self.res,
            "res_type": self.res_type,
            "cap": self.cap,
            "cav": self.cav,
            "nbf": self.nbf,
            "exp": self.exp,
            "limit": self.limit,
            "privacy": self.privacy,
            "inherit": self.inherit,
            "derived_from": self.derived_from,
            "prf": self.prf,
            "alg": self.alg,
        }
        if include_sig and self.sig is not None:
            d["sig"] = self.sig
        return d

    def signing_bytes(self) -> bytes:
        """用于签名的规范化字节（不含 sig，键排序保证确定性）"""
        return json.dumps(
            self.to_dict(include_sig=False),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()

    def id(self) -> str:
        """凭证标识（用于撤销注册表）"""
        return hashlib.sha256(self.signing_bytes()).hexdigest()

    @classmethod
    def from_dict(cls, d: dict) -> "Capability":
        return cls(
            iss=d["iss"],
            aud=d["aud"],
            res=d["res"],
            res_type=d.get("res_type", "single"),
            cap=d.get("cap", ["read"]),
            cav=d.get("cav", []),
            nbf=d.get("nbf"),
            exp=d.get("exp"),
            limit=d.get("limit"),
            privacy=d.get("privacy", 0),
            inherit=d.get("inherit", {}),
            derived_from=d.get("derived_from", []),
            prf=d.get("prf", []),
            alg=d.get("alg", "Ed25519"),
            sig=d.get("sig"),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2)

    @classmethod
    def from_json(cls, s: str) -> "Capability":
        return cls.from_dict(json.loads(s))

    def sign(self, identity) -> "Capability":
        """用签发者身份私钥签名。

        identity 需提供 `.did` 与 `.sign(bytes) -> bytes`（SovereignIdentity）。
        签发后 iss 固定为签发者 DID。
        """
        self.iss = identity.did
        self.sig = identity.sign(self.signing_bytes()).hex()
        return self

    def verify_signature(self, public_key: bytes) -> bool:
        """用 Ed25519 公钥验签"""
        if self.sig is None:
            return False
        try:
            pub = Ed25519PublicKey.from_public_bytes(public_key)
            pub.verify(bytes.fromhex(self.sig), self.signing_bytes())
            return True
        except (InvalidSignature, ValueError):
            return False

    def attenuates(self, parent: "Capability") -> bool:
        """校验当前凭证相对父凭证是否满足衰减（只能缩小，不能扩大）。

        三条规则：
          1. 能力衰减：cap 只能是父 cap 的子集。
          2. 约束收紧：父 cav 的全部约束必须保留在子 cav 中（可新增）。
          3. 约束继承：隐私级别只能提高不能降低；父的 no_reshare 等
             inherit 约束不能被移除。
        """
        # 1. cap 子集
        if not set(self.cap) <= set(parent.cap):
            return False

        # 2. cav 只能收紧（父约束必须都在子中）
        def _norm(items):
            return {json.dumps(c, sort_keys=True) for c in items}
        if not _norm(parent.cav) <= _norm(self.cav):
            return False

        # 3. 约束继承
        if parent.inherit.get("no_reshare") and not self.inherit.get("no_reshare"):
            return False
        if self.privacy < parent.privacy:
            return False

        return True


class RevocationRegistry:
    """撤销注册表（Phase 1：本地 JSON 持久化）"""

    def __init__(self, path: Optional[str] = None):
        self._path = Path(path) if path else None
        self._revoked: set = set()
        self._mtime = None
        if self._path and self._path.exists():
            self._load()

    def revoke(self, credential_id: str):
        """撤销一张凭证（按凭证 id）"""
        self._revoked.add(credential_id)
        self._save()

    def is_revoked(self, credential_id: str) -> bool:
        # 撤销是低频、判定是高频，但不能为了省一次 stat 让「撤销」在别的
        # 实例里看不见：v0.9 实测过——同一进程里刚 revoke 完，闸门拿着自己
        # 那份旧快照继续放行（还报了个「次数用尽」的误导性原因）。
        self._reload_if_changed()
        return credential_id in self._revoked

    def list_revoked(self) -> List[str]:
        """返回已撤销凭证 id 列表（排序，供 CLI 查询）。"""
        return sorted(self._revoked)

    def _load(self):
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                self._revoked = set(json.load(f))
            self._mtime = self._path.stat().st_mtime_ns
        except (json.JSONDecodeError, OSError):
            self._revoked = set()

    def _reload_if_changed(self):
        """文件被别的实例（或另一个进程）改过就重读。"""
        if not self._path:
            return
        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError:
            return
        if mtime != self._mtime:
            self._load()

    def _save(self):
        if self._path:
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(sorted(self._revoked), f, indent=2)


class UsageTracker:
    """凭证使用次数计数器（实现 lease 的「用完即撤」limit）。

    Phase 2：内存计数 + 可选 JSON 持久化。校验时查剩余额度，
    实际使用时调用 consume 消耗一次。
    """

    def __init__(self, path: Optional[str] = None):
        self._path = Path(path) if path else None
        self._counts: Dict[str, int] = {}
        if self._path and self._path.exists():
            self._load()

    def used(self, credential_id: str) -> int:
        return self._counts.get(credential_id, 0)

    def consume(self, credential_id: str):
        self._counts[credential_id] = self.used(credential_id) + 1
        self._save()

    def _load(self):
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                self._counts = json.load(f)
        except (json.JSONDecodeError, OSError):
            self._counts = {}

    def _save(self):
        if self._path:
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self._counts, f, indent=2)


class CredentialVerifier:
    """凭证校验器。

    校验顺序（默认拒绝，显式授权）：
        验签 → 查撤销 → 查过期/生效时间 → 查约束 → 查次数上限 → 回溯委托链 → 放行

    委托链回溯（prf）：对每条上级凭证引用，通过 chain_resolver 解析出
    上级凭证，递归验证，并校验衰减（attenuates）。撤销 root 凭证时，
    链上任何依赖它的凭证都会因父链校验失败而整链失效。

    ``require_cap``：本次操作要求的能力。**不校验它等于只验签不验权**——
    ``cap=["mutate"]`` 的凭证照样通过。调用方须显式传入本次操作要求的能力
    （交易交付要求 ``compute``）。
    """

    def __init__(
        self,
        did_resolver: Optional[Callable[[str], bytes]] = None,
        revocation_registry: Optional[RevocationRegistry] = None,
        usage_tracker: Optional[UsageTracker] = None,
        chain_resolver: Optional[Callable[[str], Optional[Capability]]] = None,
        now: Optional[datetime] = None,
        require_cap: Optional[str] = None,
    ):
        # 默认 resolver 直接从新版 DID 解析 base58 公钥；
        # 旧格式 DID 需调用方注入 resolver 映射。
        self._resolver = did_resolver or public_key_from_did
        self._registry = revocation_registry
        self._usage = usage_tracker
        self._chain_resolver = chain_resolver
        self._now = now or datetime.now(timezone.utc)
        self._require_cap = require_cap

    def verify(self, cred: Capability) -> bool:
        if not self._verify_single(cred):
            return False

        # 回溯委托链
        if cred.prf:
            if self._chain_resolver is None:
                return False  # 有委托链但无法解析 → 默认拒绝
            for prf_id in cred.prf:
                parent = self._chain_resolver(prf_id)
                if parent is None:
                    return False
                # 递归验证父凭证（父的 prf 也继续回溯）
                if not self.verify(parent):
                    return False
                # 衰减校验：子能力 ⊆ 父能力、约束只能收紧
                if not cred.attenuates(parent):
                    return False
        return True

    def _verify_single(self, cred: Capability) -> bool:
        # 1. 验签
        try:
            pub = self._resolver(cred.iss)
        except Exception:
            return False
        if not cred.verify_signature(pub):
            return False

        # 2. 查撤销
        if self._registry is not None and self._registry.is_revoked(cred.id()):
            return False

        # 3. 查生效/过期时间
        if cred.nbf is not None:
            try:
                if self._now < _parse_iso(cred.nbf):
                    return False
            except ValueError:
                return False
        if cred.exp is not None:
            try:
                if self._now >= _parse_iso(cred.exp):
                    return False
            except ValueError:
                return False

        # 4. 查约束（cap 合法 + 本次操作要求的能力 + privacy 在 0–5 范围）
        if not cred.cap or not set(cred.cap) <= CAPABILITIES:
            return False
        if self._require_cap is not None and self._require_cap not in cred.cap:
            return False
        if cred.privacy not in PRIVACY_LEVELS:
            return False

        # 5. 查次数上限（lease 用完即撤）
        if cred.limit is not None and self._usage is not None:
            if self._usage.used(cred.id()) >= cred.limit:
                return False

        return True

    def consume(self, cred: Capability):
        """凭证实际使用后消耗一次额度（仅对有 limit 的凭证）"""
        if self._usage is not None and cred.limit is not None:
            self._usage.consume(cred.id())
