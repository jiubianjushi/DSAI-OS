#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 交易信封（listing / demand / match 跨端交换）

三个业务对象可以跨端交换（先文件交换，HTTP 为可选通道）：

    - ``listing``  Offer（授权方可授条件 + 元数据，无正文、无价格）
    - ``demand``   Demand（受权方用途/期限/次数/期望披露规格/必要性声明）
    - ``match``    Match（条件相容的一对 Offer/Demand，不排序、无价格）

信封格式 ``dsai-trade-envelope/1``：``payload`` 是对象 JSON，``sig`` 是发送方
Ed25519 对「除 sig 外的规范化信封」签名；来源 DID 由发送方身份给出，接收方
用 DID 解出公钥验签。**信封里不含条目正文**（与挂牌/需求/成交记录同一约束）。
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from dsai.core.did import public_key_from_did

ENVELOPE_FORMAT = "dsai-trade-envelope/1"
ENVELOPE_KINDS = ("listing", "demand", "match")


class EnvelopeInvalid(ValueError):
    """信封格式/签名/内容非法。"""


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str).encode("utf-8")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_envelope(kind: str, payload: Dict[str, Any], *, identity,
                   recipient_did: Optional[str] = None,
                   created: Optional[str] = None) -> Dict[str, Any]:
    """构造并签名交易信封（``identity`` 为发送方 SovereignIdentity）。"""
    if kind not in ENVELOPE_KINDS:
        raise EnvelopeInvalid(
            f"未知信封类型: {kind!r}（仅支持 {'/'.join(ENVELOPE_KINDS)}）")
    if not isinstance(payload, dict):
        raise EnvelopeInvalid("信封 payload 须为对象")
    env: Dict[str, Any] = {
        "format": ENVELOPE_FORMAT,
        "envelope_id": "env_" + uuid.uuid4().hex[:16],
        "kind": kind,
        "sender_did": identity.did,
        "recipient_did": recipient_did or None,
        "created": created or _now_iso(),
        "payload": dict(payload),
    }
    env["sig"] = identity.sign(_canonical(env)).hex()
    return env


def verify_envelope(envelope: Any) -> Dict[str, Any]:
    """校验信封格式与签名，返回规范化摘要；失败抛 ``EnvelopeInvalid``。"""
    if not isinstance(envelope, dict):
        raise EnvelopeInvalid("信封须为 JSON 对象")
    if envelope.get("format") != ENVELOPE_FORMAT:
        raise EnvelopeInvalid(
            f"不支持的交易信封格式: {envelope.get('format')!r}")
    kind = envelope.get("kind")
    if kind not in ENVELOPE_KINDS:
        raise EnvelopeInvalid(
            f"未知信封类型: {kind!r}（仅支持 {'/'.join(ENVELOPE_KINDS)}）")
    sender = str(envelope.get("sender_did") or "")
    if not sender:
        raise EnvelopeInvalid("信封缺少来源身份（sender_did）")
    try:
        pub = public_key_from_did(sender)
    except Exception as exc:
        raise EnvelopeInvalid(f"来源身份无法解析: {exc}")
    sig = envelope.get("sig")
    if not isinstance(sig, str) or not sig:
        raise EnvelopeInvalid("信封缺少签名（sig）")
    body = {k: v for k, v in envelope.items() if k != "sig"}
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(
            bytes.fromhex(sig), _canonical(body))
    except (InvalidSignature, ValueError):
        raise EnvelopeInvalid("信封签名无效（内容被改动或来源不符）")
    created = envelope.get("created")
    if created:
        try:
            datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        except ValueError:
            raise EnvelopeInvalid(f"信封时间戳非法: {created!r}")
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        raise EnvelopeInvalid("信封 payload 须为对象")
    return {
        "kind": kind,
        "envelope_id": envelope.get("envelope_id") or "",
        "sender_did": sender,
        "recipient_did": envelope.get("recipient_did") or "",
        "created": created or "",
        "payload": payload,
        "envelope": envelope,
    }


def write_envelope(path, envelope: Dict[str, Any]) -> Path:
    """把信封原子写到文件（先写临时文件再 replace）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(envelope, ensure_ascii=False, indent=2,
                              default=str), encoding="utf-8")
    tmp.replace(p)
    return p


def read_envelope(path) -> Dict[str, Any]:
    """读信封文件（不验签；``verify_envelope`` 另做）。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"信封文件不存在: {p}")
    try:
        obj = json.loads(p.read_text("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EnvelopeInvalid(f"信封文件不是合法 JSON: {exc}")
    if not isinstance(obj, dict):
        raise EnvelopeInvalid("信封须为 JSON 对象")
    return obj


__all__ = [
    "ENVELOPE_FORMAT", "ENVELOPE_KINDS", "EnvelopeInvalid",
    "build_envelope", "verify_envelope", "write_envelope", "read_envelope",
]
