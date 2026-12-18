#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 授权凭证（Grant / lease）

在成长期 Capability 基础上扩展授权语义（见 docs/trade-model.md §3.4）：
    - 有效期（exp / nbf）
    - 撤销条件（RevocationRegistry）
    - 用途限定（purpose，写入签名的 cav 约束，密码学绑定、不可被剥离）
    - 披露规格（view，写入签名 cav；没有 view 的 Grant 交付时拒绝，M3）
    - 授权条款（terms，非货币：互惠 / 署名 / 无偿 / 不设条件；**没有金额**）
    - 交付通道（channel）：``online`` 点对点在端点交付（撤销立即生效）/
      ``offline`` 离线受限视图 bundle（落地后撤销只约束后续，协议 §11）
    - 必要性声明（necessity）：逐字段说明「为什么要它」，摘要绑进签名 cav
    - 台账四类事件：签发（issued）/ 交付（delivered）/ 拒绝（refused）/
      撤销（revoked）——交付与被拒都留回执，撤销后的每次尝试都是安全事件

核心不变式：
    - 交易的是「授权」而非「数据」。Grant 不是「可以读条目」——它只授权受权方
      按披露规格（ViewSpec）取得当场生成的结果/受限视图。
      所以默认能力是 ``compute`` 而不是 ``read``：``read`` 的语法会诱导实现者
      开一条读条目字节的路。
    - 条款、用途、披露规格都被授权方私钥签名，受权方无法篡改或脱去。
    - **本产品不设货币**：条款里不存在 amount / currency，也无法兑换。
    - ``limit`` 是上限不是承诺；``limit=0`` / ``ttl=0`` 等同不授权，直接拒签。

用法：
    lm = LeaseManager(identity, revocation_path, usage_path, ledger_path)
    cred = lm.issue(grantee_did, ref, purpose="analysis", ttl_hours=24, limit=10,
                    terms={"basis": "reciprocal"}, view_spec={...})
    lm.consume(cred)              # 交付一次：核销次数并写 delivered 回执
    lm.revoke(cred.id())          # 撤销：立即失效并写 revoked 事件
    lm.verify(cred)               # 校验（验签→撤销→过期→次数→compute 能力）
"""

import datetime
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)
from dsai.core.did import public_key_from_did
from dsai.trading.disclosure import VIEW_KINDS

# 用途限定（限定分析 / 建模 / 训练）
PURPOSES = ("analysis", "modeling", "training")

# 授权条款的四种非货币对价（不可兑换、不可累计、不构成债权）
TERMS_BASIS = ("reciprocal", "attribution", "grant", "none")

# 交付通道：online = 在线点对点（撤销立即生效）；offline = 离线受限视图
# bundle（落地即不可召回，撤销只约束后续，见 docs/trade-protocol.md §11）
CHANNEL_ONLINE = "online"
CHANNEL_OFFLINE = "offline"
CHANNELS = (CHANNEL_ONLINE, CHANNEL_OFFLINE)

# 交易凭证的唯一能力：按规格算一个视图/结果，不是读条目
TRADE_CAPABILITY = "compute"

# cav 约束操作符（写入签名，不可剥离）
_OP_PURPOSE = "purpose"
_OP_TERMS = "terms"
_OP_VIEW = "view"
_OP_CHANNEL = "channel"
_OP_NECESSITY = "necessity"

# 台账事件类型（回执四类）
EVENT_ISSUED = "issued"
EVENT_DELIVERED = "delivered"
EVENT_REFUSED = "refused"
EVENT_REVOKED = "revoked"
EVENT_TYPES = (EVENT_ISSUED, EVENT_DELIVERED, EVENT_REFUSED, EVENT_REVOKED)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def validate_terms(terms: Any) -> Dict[str, Any]:
    """校验授权条款结构，非法则抛 ``ValueError``。

    条款写入签名 cav，只有非货币条件：``{"basis": 四选一, "note": 可选说明}``。
    **明确拒绝 ``amount`` / ``currency``**——不是「忽略」，是遇到就报错，
    否则调用方会以为对价被接受了。
    """
    if not isinstance(terms, dict):
        raise ValueError("授权条款须为对象，如 {'basis': 'reciprocal'}")
    forbidden = {"amount", "currency"} & set(terms)
    if forbidden:
        raise ValueError(
            f"授权条款不含货币字段: {', '.join(sorted(forbidden))}"
            "（本产品不设货币，对价只是条款）"
        )
    basis = terms.get("basis")
    if basis not in TERMS_BASIS:
        raise ValueError(
            f"授权条款 basis 非法: {basis!r}，须为 {'/'.join(TERMS_BASIS)}"
        )
    extra = set(terms) - {"basis", "note"}
    if extra:
        raise ValueError(f"授权条款含未知字段: {', '.join(sorted(extra))}")
    note = terms.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > 200):
        raise ValueError("授权条款 note 须为不超过 200 字的字符串")
    return terms


def validate_view_spec_shape(view: Any) -> Dict[str, Any]:
    """结构校验披露规格（深层语义由 ``disclosure.judge_view`` 判定）。"""
    if not isinstance(view, dict):
        raise ValueError("披露规格须为对象（ViewSpec）")
    kind = view.get("kind")
    if kind not in VIEW_KINDS:
        raise ValueError(
            f"未知披露类型: {kind!r}（仅支持 {'/'.join(VIEW_KINDS)}）"
        )
    return view


def lease_purpose(cred: Capability) -> Optional[str]:
    """从凭证 cav 提取用途限定。"""
    for c in cred.cav:
        if c.get("op") == _OP_PURPOSE:
            return c.get("value")
    return None


def lease_terms(cred: Capability) -> Optional[Dict[str, Any]]:
    """从凭证 cav 提取授权条款（非货币）。"""
    for c in cred.cav:
        if c.get("op") == _OP_TERMS:
            return c.get("value")
    return None


def lease_view(cred: Capability) -> Optional[Dict[str, Any]]:
    """从凭证 cav 提取披露规格（ViewSpec）；无 view 的凭证交付时应被拒（M3）。"""
    for c in cred.cav:
        if c.get("op") == _OP_VIEW:
            return c.get("value")
    return None


def lease_channel(cred: Capability) -> Optional[str]:
    """从凭证 cav 提取交付通道（online / offline）。

    cav 值规范为 ``["online"]``（列表）；兼容旧实现写成字符串。缺失返回 None
    （调用方按 online 保守处理，但离线路径要求显式 offline）。
    """
    for c in cred.cav:
        if c.get("op") == _OP_CHANNEL:
            val = c.get("value")
            if isinstance(val, list) and val:
                val = val[0]
            return str(val) if val else None
    return None


def lease_necessity(cred: Capability) -> Optional[str]:
    """从凭证 cav 提取必要性声明摘要（``sha256:…``）。"""
    for c in cred.cav:
        if c.get("op") == _OP_NECESSITY:
            val = c.get("value")
            return str(val) if val else None
    return None


def necessity_digest(necessity: Any) -> str:
    """必要性声明摘要（写进 Grant 的 ``necessity`` cav；事后改口就对不上号）。

    不是技术强制（协议无法验证理由真假），是审计绑定：摘要进了签名，
    受权方无法改口，授权方也无法事后替换。
    """
    payload = json.dumps(necessity or {}, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def validate_channel(channel: Any) -> str:
    if channel not in CHANNELS:
        raise ValueError(
            f"交付通道非法: {channel!r}，须为 {'/'.join(CHANNELS)}")
    return channel


def _receipt_id() -> str:
    return "rcpt_" + uuid.uuid4().hex[:16]


class LeaseManager:
    """授权凭证管理器（Grant 的签发 / 撤销 / 校验 / 回执台账）。

    凭证语义复用成长期的 Capability（验签 → 查撤销 → 查过期/生效 → 查约束
    → 查次数上限 → 查要求的能力），授权语义（用途限定、条款、披露规格）以
    签名 cav 约束形式嵌入，密码学绑定。

    台账为事件流，四类事件：
        issued（签发）、delivered（交付一次）、refused（拒绝请求）、
        revoked（撤销）——``list_active`` 从 issued 事件派生活跃凭证。

    Args:
        identity: 授权方身份（SovereignIdentity，须已解锁，提供 .did 与 .sign）。
        revocation_path: 撤销注册表持久化路径（可选）。
        usage_path: 使用次数计数持久化路径（可选）。
        ledger_path: 授权台账持久化路径（可选）。
    """

    def __init__(self, identity, revocation_path: Optional[str] = None,
                 usage_path: Optional[str] = None,
                 ledger_path: Optional[str] = None):
        self.identity = identity
        self.registry = RevocationRegistry(revocation_path)
        self.usage = UsageTracker(usage_path)
        self.ledger_path = Path(ledger_path) if ledger_path else None
        self._ledger: List[Dict[str, Any]] = []
        self._ledger_mtime = None
        if self.ledger_path and self.ledger_path.exists():
            self._load_ledger()

    def _load_ledger(self):
        """按文件重读台账（跨实例/跨进程：撤销、交付由别的实例写盘后本实例要看见）。"""
        if not self.ledger_path or not self.ledger_path.exists():
            return
        try:
            loaded = json.loads(self.ledger_path.read_text("utf-8"))
            self._ledger = []
            if isinstance(loaded, list):
                # 兼容旧格式（无 event 字段的签发记录）
                for rec in loaded:
                    if isinstance(rec, dict) and "event" not in rec:
                        rec["event"] = EVENT_ISSUED
                    self._ledger.append(rec)
            self._ledger_mtime = self.ledger_path.stat().st_mtime_ns
        except (json.JSONDecodeError, OSError):
            pass

    def _reload_if_changed(self):
        if not self.ledger_path:
            return
        try:
            mtime = self.ledger_path.stat().st_mtime_ns
        except OSError:
            return
        if mtime != self._ledger_mtime:
            self._load_ledger()

    # ---- 签发 ----
    def issue(self, grantee_did: str, res: str, *,
              purpose: str,
              ttl_hours: Optional[int] = None,
              limit: Optional[int] = None,
              terms: Optional[Dict[str, Any]] = None,
              view_spec: Optional[Dict[str, Any]] = None,
              cap: Optional[List[str]] = None,
              channel: str = CHANNEL_ONLINE,
              necessity: Optional[Dict[str, str]] = None,
              now=None) -> Capability:
        """签发一张授权凭证（Grant）。

        Args:
            grantee_did: 受权方 DID（aud）。
            res: 资源标识（ref / schema / classification）。
            purpose: 用途限定，须在 ``PURPOSES`` 内（analysis/modeling/training）。
            ttl_hours: 有效期（小时），None 表示不限时（仍建议显式设置）；
                0 或负数等同不授权，直接拒签。
            limit: 使用次数上限，None 表示不限次（上限不是承诺，授权方可随时撤销）；
                0 或负数直接拒签。
            terms: 授权条款（非货币），如 ``{"basis": "attribution"}``。
            view_spec: 披露规格（ViewSpec，三类 kind）；写入签名 cav。
            cap: 能力集合，默认 ``["compute"]``（按规格算视图，不是读条目）。
            channel: 交付通道（``online`` / ``offline``）。
            necessity: 必要性声明（逐字段理由）；摘要写入签名 cav，
                理由正文只留在签发方本地台账（不随凭证外发）。
            now: 注入时间（测试用），默认 UTC now。

        Returns:
            已签名的 Capability。
        """
        if purpose not in PURPOSES:
            raise ValueError(
                f"用途限定非法: {purpose!r}，须为 {', '.join(PURPOSES)}"
            )
        if ttl_hours is not None and ttl_hours <= 0:
            raise ValueError("有效期须为正数（ttl=0 等同不授权，直接拒签）")
        if limit is not None and limit <= 0:
            raise ValueError("次数上限须为正整数（limit=0 等同不授权，直接拒签）")
        channel = validate_channel(channel)
        if necessity is not None and not isinstance(necessity, dict):
            raise ValueError("necessity 须为对象（字段 → 必要性说明）")

        now = now or datetime.datetime.now(datetime.timezone.utc)

        necd = necessity_digest(necessity) if necessity is not None else None
        cav: List[Dict[str, Any]] = [{"op": _OP_PURPOSE, "value": purpose}]
        if terms is not None:
            cav.append({"op": _OP_TERMS, "value": validate_terms(terms)})
        if view_spec is not None:
            cav.append({"op": _OP_VIEW,
                        "value": validate_view_spec_shape(view_spec)})
        cav.append({"op": _OP_CHANNEL, "value": [channel]})
        if necd is not None:
            cav.append({"op": _OP_NECESSITY, "value": necd})

        exp = None
        if ttl_hours is not None:
            exp = (now + datetime.timedelta(hours=ttl_hours)).isoformat()

        cred = Capability(
            iss=self.identity.did,
            aud=grantee_did,
            res=res,
            cap=cap or [TRADE_CAPABILITY],
            cav=cav,
            exp=exp,
            limit=limit,
            privacy=0,
        )
        cred.sign(self.identity)
        self._record_event(EVENT_ISSUED, {
            "id": cred.id(), "iss": cred.iss, "aud": cred.aud,
            "res": cred.res, "purpose": purpose, "terms": terms,
            "view": view_spec, "exp": cred.exp, "limit": cred.limit,
            "channel": channel, "necessity": necessity,
            "necessity_digest": necd,
            "issued_at": _now_iso(),
        })
        return cred

    # ---- 台账（事件流） ----
    def _record_event(self, event: str, fields: Dict[str, Any]):
        self._reload_if_changed()
        rec = {"event": event}
        rec.update(fields)
        rec["at"] = fields.get("at") or _now_iso()
        self._ledger.append(rec)
        self._save_ledger()

    def _save_ledger(self):
        if self.ledger_path:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            # 原子写：先写临时文件再 replace，防中断损坏台账
            tmp = self.ledger_path.with_suffix(self.ledger_path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._ledger, ensure_ascii=False, indent=2,
                           default=str),
                encoding="utf-8",
            )
            tmp.replace(self.ledger_path)
            try:
                self._ledger_mtime = self.ledger_path.stat().st_mtime_ns
            except OSError:
                pass

    def list_events(self, credential_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """台账事件列表（可按凭证 ID 过滤），含 issued/delivered/refused/revoked。"""
        self._reload_if_changed()
        if credential_id is None:
            return [dict(e) for e in self._ledger]
        return [dict(e) for e in self._ledger if e.get("id") == credential_id]

    def has_credential(self, credential_id: str) -> bool:
        """本机台账里是否有这张凭证的签发记录。"""
        self._reload_if_changed()
        return any(
            e.get("event") == EVENT_ISSUED and e.get("id") == credential_id
            for e in self._ledger
        )

    def list_active(self) -> List[Dict[str, Any]]:
        """列出活跃授权（未撤销且未过期），附剩余次数。"""
        self._reload_if_changed()
        now = datetime.datetime.now(datetime.timezone.utc)
        active = []
        seen = set()
        revoked_in_ledger = {
            e.get("id") for e in self._ledger
            if e.get("event") == EVENT_REVOKED
        }
        for rec in self._ledger:
            if rec.get("event") != EVENT_ISSUED:
                continue
            cid = rec.get("id")
            if cid in seen:
                continue
            seen.add(cid)
            if cid in revoked_in_ledger or self.registry.is_revoked(cid):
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
            item = dict(rec)
            limit = rec.get("limit")
            if limit is not None:
                used = self.usage.used(cid)
                item["remaining"] = max(0, limit - used)
                item["delivered"] = used
            active.append(item)
        return active

    # ---- 撤销 ----
    def revoke(self, credential_id: str) -> bool:
        """撤销一张授权（凭证立即失效），并写 revoked 事件（若台账在案）。"""
        self.registry.revoke(credential_id)
        known = self.has_credential(credential_id)
        if known:
            self._record_event(EVENT_REVOKED, {
                "id": credential_id, "revoked_at": _now_iso(),
            })
        return known

    def is_revoked(self, credential_id: str) -> bool:
        return self.registry.is_revoked(credential_id)

    def list_revoked(self) -> List[str]:
        return self.registry.list_revoked()

    # ---- 校验 ----
    def verifier(self,
                 require_cap: str = TRADE_CAPABILITY) -> CredentialVerifier:
        """构造与当前注册表/计数绑定的校验器。

        默认要求交易凭证具备 ``compute`` 能力：只验签不验能力的校验器
        会放过 ``cap=["mutate"]`` 的凭证（见 docs/trade-model.md §11 #9）。
        """
        return CredentialVerifier(
            revocation_registry=self.registry,
            usage_tracker=self.usage,
            require_cap=require_cap,
        )

    def verify(self, cred: Capability,
               require_cap: str = TRADE_CAPABILITY,
               record_refusal: bool = False) -> bool:
        """校验授权：验签 → 查撤销 → 查过期/约束 → 查次数上限 → 查要求的能力。

        ``record_refusal=True`` 时，校验失败会在台账写一条 ``refused`` 回执
        （撤销后的每一次尝试都是安全事件；回执「拒绝也写」）。
        """
        ok = self.verifier(require_cap=require_cap).verify(cred)
        if not ok and record_refusal and self.has_credential(cred.id()):
            self.record_refusal(
                cred, reason=self.refusal_reason(cred, require_cap=require_cap))
        return ok

    def refusal_reason(self, cred: Capability,
                       require_cap: str = TRADE_CAPABILITY) -> str:
        """诊断一次校验失败的原因（只读，不消耗也不改写状态）。"""
        cid = cred.id()
        try:
            pub = public_key_from_did(cred.iss)
        except Exception:
            return "验签失败：无法解析签发方公钥"
        if not cred.verify_signature(pub):
            return "验签失败"
        if self.registry.is_revoked(cid):
            return "已撤销"
        if cred.exp:
            try:
                exp = datetime.datetime.fromisoformat(
                    cred.exp.replace("Z", "+00:00"))
                if datetime.datetime.now(datetime.timezone.utc) >= exp:
                    return "已过期"
            except ValueError:
                pass
        if cred.limit is not None and self.usage.used(cid) >= cred.limit:
            return "次数用尽"
        if require_cap is not None and require_cap not in (cred.cap or []):
            return f"缺少 {require_cap} 能力"
        return "校验未通过"

    def remaining_uses(self, cred: Capability) -> Optional[int]:
        """剩余使用次数（仅对有 limit 的凭证有意义）。"""
        if cred.limit is None:
            return None
        return max(0, cred.limit - self.usage.used(cred.id()))

    def _delivered_count(self, credential_id: str) -> int:
        self._reload_if_changed()
        return sum(
            1 for e in self._ledger
            if e.get("event") == EVENT_DELIVERED and e.get("id") == credential_id
        )

    def record_refusal(self, cred: Capability, *, reason: str,
                       channel: Optional[str] = None,
                       view_digest_value: Optional[str] = None) -> Dict[str, Any]:
        """写一条 ``refused`` 回执（拒绝也写回执——撤销后每次尝试都是安全事件）。

        回执字段与成功交付同构（``receipt_id / grant_id / seq / at / channel /
        view_digest / result_digest / rows / bytes / decision / reason``），
        不含任何明文。``seq`` 取当前已核销次数，便于对账「第几次尝试被拒」。
        """
        cid = cred.id()
        receipt = {
            "receipt_id": _receipt_id(),
            "grant_id": cid,
            "id": cid,
            "seq": self._delivered_count(cid),
            "at": _now_iso(),
            "channel": channel or lease_channel(cred) or CHANNEL_ONLINE,
            "view_digest": view_digest_value,
            "result_digest": None,
            "rows": 0,
            "bytes": 0,
            "decision": "refused",
            "reason": reason,
        }
        self._record_event(EVENT_REFUSED, receipt)
        return dict(receipt)

    def consume(self, cred: Capability, *, channel: Optional[str] = None,
                view_digest_value: Optional[str] = None,
                result_digest: Optional[str] = None,
                rows: Optional[int] = None,
                bytes_: Optional[int] = None) -> Dict[str, Any]:
        """交付一次：核销额度并写 ``delivered`` 回执（含单调递增 seq）。

        顺序是硬要求：**先核销，再交给调用方返回结果**（次数递减在返回前，
        见 docs/trade-model.md §6 步骤 ⑩）。并发下由调用方加锁保证不超发。

        Returns:
            回执 dict（``receipt_id / grant_id / seq / at / channel /
            view_digest / result_digest / rows / bytes / decision / remaining``）。
        """
        cid = cred.id()
        if cred.limit is not None:
            self.usage.consume(cid)
        seq = 1 + self._delivered_count(cid)
        now = _now_iso()
        receipt = {
            "receipt_id": _receipt_id(),
            "grant_id": cid,
            "id": cid,
            "seq": seq,
            "at": now,
            "delivered_at": now,
            "channel": channel or lease_channel(cred) or CHANNEL_ONLINE,
            "view_digest": view_digest_value,
            "result_digest": result_digest,
            "rows": rows if rows is not None else 0,
            "bytes": bytes_ if bytes_ is not None else 0,
            "decision": "delivered",
            "reason": None,
            "remaining": self.remaining_uses(cred),
        }
        self._record_event(EVENT_DELIVERED, receipt)
        return dict(receipt)
