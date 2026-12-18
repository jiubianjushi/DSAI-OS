#!/usr/bin/env python3
"""受限视图 bundle 的参考实现（v0.9.0 M8；原「脱敏副本 bundle」）。

规范见 ``docs/trade-protocol.md`` 与 ``docs/trade-model.md``。这里只做三件事：
**打包、验包、解包**。任何「价值判断」（这条能不能给、给到什么粒度）都不在这里——
那是披露规格判定层（T2 ``disclosure.py``）的事。

**密钥交换为什么不引入新依赖**

两个身份各自只有一个 Ed25519 DID，没有现成的加密公钥。可选路只有两条：
让对方额外交付一张 X25519 公钥（多一步操作、还多一份要保管的东西），
或者**从 Ed25519 直接换算**（标准双有理映射，纯数学，无需新库）。

这里选后者：

- 公钥：``y = LE(pk)[:255]``；``u = (1 + y) / (1 - y) mod p``，p = 2²⁵⁵ − 19
- 私钥：``h = SHA512(seed)``；``a = clamp(h[:32])``

于是「有 DID 就能收 bundle」，不需要额外的密钥发布环节。安全性仍由
``cryptography`` 的 X25519 保证，这两步只做坐标换算。

**每个 bundle 一把内容密钥**

A 每次导出生成临时 X25519 密钥对 ``(esk, epk)``，用 ``ECDH(esk, B_pub)`` 与
bundle 级随机 salt 派生内容密钥（HKDF-SHA256），``epk`` 明文写进清单。
B 用 ``ECDH(b_priv, epk)`` 得到同一把密钥。前向安全：esk 随用随弃，
历史 bundle 的泄露不影响将来的包。

**密文文件的认证数据是「bundle_id + ref8」**：防的是把 A 包的条目挪到 B 包
（或包内两条互换位置）后仍能解开——AAD 对不上，GCM 直接报错。
"""

import hashlib
import hmac
import json
import os
from base64 import b64decode, b64encode
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

BUNDLE_FORMAT = "dsai-bundle/1"
MANIFEST_NAME = "MANIFEST.json"
SUMS_NAME = "MANIFEST.sha256"
LICENSE_NAME = "LICENSE.json"
CAP_NAME = "CAPABILITY.json"
ITEMS_DIR = "items"
PROOFS_DIR = "proofs"

#: Edwards25519 的域素数 2²⁵⁵ − 19
_P = 2 ** 255 - 19
_KDF_INFO = b"dsai-bundle/content-key"
_MAGIC = b"DSAI1"          # 密文文件头：格式标识（便于人工辨认，不参与加密）
_NONCE_LEN = 12


# --------------------------------------------------------------------- 换算
def ed25519_public_to_x25519(pk: bytes) -> bytes:
    """Ed25519 公钥（32B）→ X25519 公钥（32B）。

    标准双有理映射：``u = (1 + y) / (1 - y) mod p``。
    输入非法（y=1）时抛 ``ValueError``。
    """
    if len(pk) != 32:
        raise ValueError(f"Ed25519 公钥长度应为 32，实际 {len(pk)}")
    y = int.from_bytes(pk, "little") & ((1 << 255) - 1)
    if y >= _P:
        raise ValueError("Ed25519 公钥非法（y ≥ p）")
    denom = (1 - y) % _P
    if denom == 0:
        raise ValueError("Ed25519 公钥非法（y = 1，无法映射为 X25519）")
    u = (1 + y) * pow(denom, _P - 2, _P) % _P
    return u.to_bytes(32, "little")


def ed25519_seed_to_x25519_private(seed: bytes) -> bytes:
    """Ed25519 私钥种子（32B）→ X25519 私钥（32B）。

    ``h = SHA512(seed)``，取前 32 字节并按 RFC 7748 做 clamp。
    """
    if len(seed) != 32:
        raise ValueError(f"Ed25519 种子长度应为 32，实际 {len(seed)}")
    h = hashlib.sha512(seed).digest()
    a = bytearray(h[:32])
    a[0] &= 248
    a[31] &= 127
    a[31] |= 64
    return bytes(a)


def x25519_public_from_master_key(master_key: bytes) -> bytes:
    """本机 X25519 公钥（由主密钥派生，永不落盘）。"""
    seed = _signing_seed(master_key)
    priv = X25519PrivateKey.from_private_bytes(
        ed25519_seed_to_x25519_private(seed))
    return priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def x25519_public_from_did(did: str) -> bytes:
    """从对方的 DID 换算出 X25519 公钥 —— 对方不需要额外交付加密公钥。"""
    from dsai.core.did import public_key_from_did
    return ed25519_public_to_x25519(public_key_from_did(did))


def _signing_seed(master_key: bytes) -> bytes:
    """与身份层同一套派生：master_key → Ed25519 种子。"""
    from dsai.core.did import derive_ed25519_seed
    return derive_ed25519_seed(master_key)


# --------------------------------------------------------------------- 摘要
def _canonical(obj) -> bytes:
    """规范化 JSON：键排序、无空格。签名与摘要都用它，避免「看起来一样」的字节不同。"""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_digest(manifest: dict) -> str:
    return _sha256(_canonical(manifest))


def _bundle_id(sender: str, created: str, epk: bytes, refs: List[str]) -> str:
    """bundle 标识：与内容无关的稳定串，用于 AAD 与台账。"""
    return _sha256(_canonical({"sender": sender, "created": created,
                               "epk": b64encode(epk).decode(),
                               "refs": sorted(refs)}))


def _derive_key(shared: bytes, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=_KDF_INFO).derive(shared)


def _encrypt(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(_NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return _MAGIC + nonce + ct


def _decrypt(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if not blob.startswith(_MAGIC) or len(blob) <= len(_MAGIC) + _NONCE_LEN:
        raise ValueError("密文文件格式非法（缺少 DSAI1 头）")
    body = blob[len(_MAGIC):]
    return AESGCM(key).decrypt(body[:_NONCE_LEN], body[_NONCE_LEN:], aad)


# --------------------------------------------------------------------- 导出
def export_bundle(out_dir, items: List[dict], *, sender_did: str,
                  recipient_did: str, master_key: bytes, license_terms: dict,
                  cap=None, overwrite: bool = False) -> dict:
    """把受限视图打成一个 bundle（F48：只装受限视图 + 凭证引用）。

    ``items`` 每项：``{ref8, name, mime, path, summary,
    data(视图 JSON 字节), proof(dict), view_kind(ViewSpec 三类之一),
    view_digest(sha256:…)}``。
    **调用方负责先判定再执行视图**——本函数只校验「这确实是视图产物」
    （缺 view_kind / view_digest 或证明可逆一律拒），不判定「能不能给」。
    """
    from dsai.trading.disclosure import VIEW_KINDS

    if not isinstance(items, (list, tuple)) or not items:
        raise ValueError("bundle 至少需要一个受限视图条目")
    for it in items:
        vk = it.get("view_kind")
        vd = it.get("view_digest")
        if vk not in VIEW_KINDS or not (isinstance(vd, str)
                                        and vd.startswith("sha256:")):
            raise ValueError(
                "bundle 只装受限视图：条目缺少 view_kind / view_digest"
                "（不能把原始条目密文装进 items）")
        proof = it.get("proof") or {}
        if not proof:
            raise ValueError("bundle 条目缺少证明（proof）")
        if proof.get("reversible") is True:
            raise ValueError(
                "bundle 条目的证明不得为可逆（reversible=true 等于交付原文）")

    out = Path(out_dir)
    if out.exists() and any(out.iterdir()) and not overwrite:
        raise FileExistsError(f"目标目录非空: {out}（确认覆盖请加 --overwrite）")
    (out / ITEMS_DIR).mkdir(parents=True, exist_ok=True)
    (out / PROOFS_DIR).mkdir(parents=True, exist_ok=True)

    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    recipient_pub = x25519_public_from_did(recipient_did)

    esk = X25519PrivateKey.generate()
    epk = esk.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    salt = os.urandom(16)
    key = _derive_key(esk.exchange(X25519PublicKey.from_public_bytes(recipient_pub)), salt)

    refs = [it["ref8"] for it in items]
    bundle_id = _bundle_id(sender_did, created, epk, refs)

    entries = []
    for it in items:
        ref8 = it["ref8"]
        aad = f"{bundle_id}/{ref8}".encode()
        blob = _encrypt(key, it["data"], aad)
        (out / ITEMS_DIR / f"{ref8}.enc").write_bytes(blob)
        proof = dict(it.get("proof") or {})
        (out / PROOFS_DIR / f"{ref8}.json").write_text(
            json.dumps(proof, ensure_ascii=False, indent=2), encoding="utf-8")
        entries.append({
            "ref8": ref8,
            "name": it.get("name") or f"{ref8}.bin",
            "mime": it.get("mime") or "application/octet-stream",
            "path": it.get("path") or "/",
            "summary": (it.get("summary") or "")[:200],
            "bytes": len(it["data"]),
            "sha256_cipher": _sha256(blob),
            "proof": f"{PROOFS_DIR}/{ref8}.json",
            "view_kind": it["view_kind"],
            "view_digest": it["view_digest"],
        })

    license_terms = dict(license_terms or {})
    manifest = {
        "format": BUNDLE_FORMAT,
        "bundle_id": bundle_id,
        "created": created,
        "sender_did": sender_did,
        "recipient_did": recipient_did,
        "epk": b64encode(epk).decode(),
        "kdf": {"algo": "X25519-HKDF-SHA256", "info": _KDF_INFO.decode(),
                "salt": b64encode(salt).decode()},
        "cipher": "AES-256-GCM",
        "key_bits": 256,
        "items": entries,
        "license": license_terms,
    }
    if cap is not None:
        manifest["cap_id"] = cap.id()

    (out / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / LICENSE_NAME).write_text(
        json.dumps(license_terms, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / SUMS_NAME).write_text(
        f"{manifest_digest(manifest)}  {MANIFEST_NAME}\n", encoding="utf-8")
    if cap is not None:
        (out / CAP_NAME).write_text(cap.to_json(), encoding="utf-8")

    return {"bundle_id": bundle_id, "path": str(out), "items": len(entries),
            "bytes": sum(e["bytes"] for e in entries),
            "recipient_did": recipient_did}


# --------------------------------------------------------------------- 导入
def inspect_bundle(path) -> dict:
    """只读校验（不动库、不解密内容），返回清单与校验结论。"""
    root = Path(path)
    manifest, sums = _read_manifest(root)
    return {"manifest": manifest, "sums_ok": sums["ok"],
            "sums_detail": sums["detail"]}


def _read_manifest(root: Path) -> Tuple[dict, dict]:
    mpath = root / MANIFEST_NAME
    if not mpath.exists():
        raise FileNotFoundError(f"缺少 {MANIFEST_NAME}: {root}")
    raw = mpath.read_bytes()
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{MANIFEST_NAME} 不是合法 JSON: {exc}")

    if manifest.get("format") != BUNDLE_FORMAT:
        raise ValueError(f"不支持的 bundle 格式: {manifest.get('format')!r}")

    # 摘要校验：以磁盘上的清单重算，而不是信清单里自报的值
    sums_path = root / SUMS_NAME
    detail = ""
    if not sums_path.exists():
        return manifest, {"ok": False, "detail": f"缺少 {SUMS_NAME}"}
    declared = sums_path.read_text("utf-8").split()
    actual = manifest_digest(manifest)
    ok = bool(declared) and declared[0] == actual
    if not ok:
        detail = f"清单摘要不符：声明 {declared[0] if declared else '-'}，实际 {actual}"
    return manifest, {"ok": ok, "detail": detail}


def import_bundle(path, master_key: bytes, local_did: str,
                  total_max_bytes: int = 512 * 1024 * 1024) -> dict:
    """验包 → 解密 → 返回 ``(envelope, payloads)``，不落库。

    落库交给 ``IngressPort.accept``——「解得开」和「收得下」是两件事，
    混在一起就没法单独测「坏包会不会被拒」。
    """
    root = Path(path)
    manifest, sums = _read_manifest(root)
    if not sums["ok"]:
        raise ValueError(sums["detail"])

    # F48 / M8：bundle 的 items 必须是 ViewSpec 产物（带 view_kind + view_digest），
    # 否则「看起来是 bundle、实际装的是条目密文」——拒收
    from dsai.trading.disclosure import VIEW_KINDS
    items = manifest.get("items") or []
    if not items:
        raise ValueError("bundle 不含任何条目")
    for entry in items:
        vk = entry.get("view_kind")
        vd = entry.get("view_digest")
        if vk not in VIEW_KINDS or not (isinstance(vd, str)
                                        and vd.startswith("sha256:")):
            raise ValueError(
                "bundle 条目缺少受限视图标识（view_kind / view_digest）："
                "拒绝「把原始条目密文装进 items」的包")

    recipient = manifest.get("recipient_did") or ""
    if local_did and recipient and recipient != local_did:
        raise ValueError(
            f"这个 bundle 不是给本机身份的（收件人 {recipient[:24]}…）")

    salt = b64decode(manifest["kdf"]["salt"])
    epk = b64decode(manifest["epk"])
    seed = _signing_seed(master_key)
    priv = X25519PrivateKey.from_private_bytes(ed25519_seed_to_x25519_private(seed))
    key = _derive_key(priv.exchange(X25519PublicKey.from_public_bytes(epk)), salt)

    bundle_id = manifest["bundle_id"]
    payloads: Dict[str, bytes] = {}
    total = 0

    for entry in items:
        ref8 = entry["ref8"]
        target = _safe_rel(root, ITEMS_DIR, f"{ref8}.enc")
        blob = target.read_bytes()
        if _sha256(blob) != entry.get("sha256_cipher"):
            raise ValueError(f"密文摘要不符: {ref8}（文件被改动或传输损坏）")
        data = _decrypt(key, blob, f"{bundle_id}/{ref8}".encode())
        total += len(data)
        if total > total_max_bytes:
            raise ValueError(
                f"解包体积超过上限 {total_max_bytes} 字节（防解压炸弹）")
        payloads[ref8] = data

        # 许可与证明随包带出，供入站端口复核
        proof_rel = entry.get("proof") or f"{PROOFS_DIR}/{ref8}.json"
        proof_path = _safe_rel(root, proof_rel.split("/")[0], proof_rel.split("/")[-1])
        entry["proof_data"] = (
            json.loads(proof_path.read_text("utf-8")) if proof_path.exists() else {}
        )

    envelope = {
        "bundle_id": bundle_id,
        "format": manifest.get("format"),
        "source_did": manifest.get("sender_did") or "",
        "recipient_did": recipient,
        "license": manifest.get("license") or {},
        "cap_id": manifest.get("cap_id"),
        "items": [dict(e, proof=e.get("proof_data") or {})
                  for e in items],
    }
    # 证明数据只在 envelope 里用，回填进 manifest 会让摘要对不上
    for e in items:
        e.pop("proof_data", None)
    return {"envelope": envelope, "payloads": payloads,
            "bytes": total, "manifest": manifest}


def _safe_rel(root: Path, *parts: str) -> Path:
    """拼路径并确认没跑出根目录。

    不校验的话，一条 ``../../.keys/identity.json`` 就能让「导入」变成
    「读出本机私钥」——清单是外部输入，必须当成不可信。
    """
    target = (root.joinpath(*parts)).resolve()
    root_resolved = root.resolve()
    if root_resolved != target and root_resolved not in target.parents:
        raise ValueError(f"拒绝越界路径: {'/'.join(parts)}")
    return target


def license_digest(terms: dict) -> str:
    """许可条款摘要：写进成交记录，事后改条款就对不上号。"""
    return hmac.new(b"dsai-license", _canonical(terms or {}),
                    hashlib.sha256).hexdigest()[:32]
