#!/usr/bin/env python3
"""
DSAI-OS — DID 与密钥工具

DID 规范（V1.0）：
    新版（v2 身份）：did:dsai:{base58(ed25519 公钥)}    —— 公钥指纹，可验签
    旧版（v1 身份）：did:dsai:{sha256(master_key)[:32]} —— 仅对称密钥，向后兼容

本模块提供 base58 编解码、DID 生成/解析，以及从 master_key
确定性派生 Ed25519 种子（用于旧身份向后兼容签名）。
"""

import hashlib
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# 比特币 base58 字母表（不含易混淆的 0/O/I/l）
BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
DID_PREFIX = "did:dsai:"
ED25519_PUBLIC_KEY_LEN = 32


def base58_encode(data: bytes) -> str:
    """base58 编码"""
    n = int.from_bytes(data, "big")
    s = ""
    while n > 0:
        n, r = divmod(n, 58)
        s = BASE58_ALPHABET[r] + s
    # 前导零字节 → 前缀 '1'
    for b in data:
        if b == 0:
            s = "1" + s
        else:
            break
    return s


def base58_decode(s: str) -> bytes:
    """base58 解码"""
    n = 0
    for c in s:
        n = n * 58 + BASE58_ALPHABET.index(c)
    leading = len(s) - len(s.lstrip("1"))
    if n == 0:
        return b"\x00" * leading
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\x00" * leading + raw


def did_from_public_key(public_key_bytes: bytes) -> str:
    """由 Ed25519 公钥生成 DID"""
    return DID_PREFIX + base58_encode(public_key_bytes)


def public_key_from_did(did: str) -> bytes:
    """从新版 DID 解析 Ed25519 公钥（32 字节）"""
    if not did.startswith(DID_PREFIX):
        raise ValueError(f"Invalid DID: {did}")
    encoded = did[len(DID_PREFIX):]
    raw = base58_decode(encoded)
    if len(raw) != ED25519_PUBLIC_KEY_LEN:
        raise ValueError(f"Invalid Ed25519 public key length: {len(raw)}")
    return raw


def legacy_did_from_master_key(master_key: bytes) -> str:
    """v1 旧格式 DID（向后兼容，仅对称密钥指纹）"""
    return DID_PREFIX + hashlib.sha256(master_key).hexdigest()[:32]


def derive_ed25519_seed(master_key: bytes) -> bytes:
    """从 master_key 确定性派生 Ed25519 种子。

    用于 v1 旧身份向后兼容：旧身份无存储的非对称密钥，
    解锁时据此派生确定性密钥对，使旧身份也能签发凭证。
    """
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"dsai-ed25519-v1",
        info=b"signing-key",
    )
    return hkdf.derive(master_key)


def public_key_bytes(public_key) -> bytes:
    """Ed25519PublicKey → 32 字节原始公钥"""
    return public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def private_key_bytes(private_key) -> bytes:
    """Ed25519PrivateKey → 32 字节原始私钥"""
    return private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )


def public_key_from_bytes(raw: bytes) -> bytes:
    """便捷：Ed25519PublicKey.from_public_bytes 的别名（保持接口一致性）"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(raw)
