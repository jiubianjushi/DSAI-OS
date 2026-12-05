#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — Shamir 秘密分片（2/3 门限）

将主密钥（L2）分片为 N 份、任意 K 份可恢复，防止单点丢失（决策 #3 已拍板：
2/3 门限，离线文件 + 二维码载体）。

设计要点：
- 秘密分片在 GF(2^8) 上实现（AES 多项式 0x11b），逐字节拆分，每字节用一条
  ``threshold-1`` 次随机多项式，常数项即秘密字节，x 坐标取 1..N。
- 恢复用拉格朗日插值求 f(0)。
- 每份分片用 ``sha256(secret)[:16]`` 作为 checksum，恢复后校验，可检出
  「分片来自不同秘密」或「口令错误」（后者同时由 AES-GCM 认证失败兜底）。
- 分片可「口令保护」：用 PBKDF2 派生密钥 AES-256-GCM 加密分片值，元数据
  （门限/序号/DID/checksum）作为 AAD 绑定。这样即使 2 份分片同时泄露，
  无口令也无法恢复主密钥——补偿 2/3 门限相较 3/5 的冗余余量。
- 网络存储方永不接触分片明文（分片以口令密文形式离线流转）。
"""

import json
import base64
import hashlib
import secrets
from dataclasses import dataclass, asdict
from typing import List

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# 默认门限（决策 #3 已拍板）
DEFAULT_THRESHOLD = 2
DEFAULT_TOTAL = 3
DEFAULT_PBKDF2_ITERATIONS = 500_000

# GF(2^8) 生成多项式（AES 域）
_GF_PRIMITIVE = 0x11B


# ----------------------------------------------------------------------
# GF(2^8) 算术
# ----------------------------------------------------------------------
def _gf_mul(a: int, b: int) -> int:
    """GF(2^8) 乘法（AES 多项式 x^8+x^4+x^3+x+1）。"""
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _gf_pow(a: int, n: int) -> int:
    r = 1
    while n:
        if n & 1:
            r = _gf_mul(r, a)
        a = _gf_mul(a, a)
        n >>= 1
    return r


def _gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("cannot invert zero in GF(2^8)")
    # 费马小定理：a^(2^8-2) = a^-1
    return _gf_pow(a, 254)


def _gf_div(a: int, b: int) -> int:
    return _gf_mul(a, _gf_inv(b))


def _eval_poly(coeffs: List[int], x: int) -> int:
    """霍纳法求值（系数 coeffs[0] 为常数项）。"""
    y = 0
    for c in reversed(coeffs):
        y = _gf_mul(y, x) ^ c
    return y


# ----------------------------------------------------------------------
# 分片数据结构
# ----------------------------------------------------------------------
@dataclass
class Share:
    """一份 Shamir 分片。``value`` 与秘密等长（逐字节拆分）。"""
    index: int            # x 坐标（1..total）
    value: bytes          # y 值（长度 = 秘密长度）
    threshold: int = DEFAULT_THRESHOLD
    total: int = DEFAULT_TOTAL
    did: str = ""
    checksum: str = ""    # sha256(secret)[:16] hex

    def to_dict(self) -> dict:
        d = asdict(self)
        d["value"] = self.value.hex()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Share":
        return cls(
            index=d["index"],
            value=bytes.fromhex(d["value"]),
            threshold=d.get("threshold", DEFAULT_THRESHOLD),
            total=d.get("total", DEFAULT_TOTAL),
            did=d.get("did", ""),
            checksum=d.get("checksum", ""),
        )


# ----------------------------------------------------------------------
# 拆分 / 恢复
# ----------------------------------------------------------------------
def split_secret(secret: bytes,
                 threshold: int = DEFAULT_THRESHOLD,
                 total: int = DEFAULT_TOTAL,
                 did: str = "") -> List[Share]:
    """把秘密拆分为 ``total`` 份，任意 ``threshold`` 份可恢复。

    :raises ValueError: 参数非法或秘密为空。
    """
    if not secret:
        raise ValueError("secret must not be empty")
    if not (2 <= threshold <= total):
        raise ValueError("require 2 <= threshold <= total")
    if total > 255:
        raise ValueError("total too large (x coordinates 1..255)")

    checksum = hashlib.sha256(secret).hexdigest()[:16]
    degree = threshold - 1

    shares = [
        Share(index=i, value=bytearray(), threshold=threshold,
              total=total, did=did, checksum=checksum)
        for i in range(1, total + 1)
    ]

    for byte in secret:
        # 常数项 = 秘密字节；其余 threshold-1 个系数随机
        coeffs = [byte] + [secrets.randbelow(256) for _ in range(degree)]
        for share in shares:
            share.value.append(_eval_poly(coeffs, share.index))

    for share in shares:
        share.value = bytes(share.value)
    return shares


def recover_secret(shares: List[Share]) -> bytes:
    """从任意 ``threshold`` 份分片恢复秘密（拉格朗日插值求 f(0)）。

    :raises ValueError: 分片不足、序号重复、长度不一致或 checksum 校验失败。
    """
    if not shares:
        raise ValueError("no shares provided")
    if len(shares) < 2:
        raise ValueError("need at least 2 shares to recover")

    by_index: dict = {}
    for s in shares:
        if s.index in by_index:
            raise ValueError(f"duplicate share index: {s.index}")
        by_index[s.index] = s

    first = next(iter(by_index.values()))
    length = len(first.value)
    for s in by_index.values():
        if len(s.value) != length:
            raise ValueError("share value length mismatch")

    xs = sorted(by_index.keys())
    secret = bytearray(length)
    for pos in range(length):
        acc = 0
        for i, xi in enumerate(xs):
            yi = by_index[xi].value[pos]
            num = 1
            den = 1
            for j, xj in enumerate(xs):
                if j == i:
                    continue
                num = _gf_mul(num, xj)
                den = _gf_mul(den, xi ^ xj)
            acc ^= _gf_mul(yi, _gf_div(num, den))
        secret[pos] = acc

    secret = bytes(secret)

    # 完整性校验：所有分片须携带一致 checksum 且与恢复结果吻合
    checksums = {s.checksum for s in by_index.values() if s.checksum}
    if checksums:
        if len(checksums) != 1:
            raise ValueError("shares carry conflicting checksums (from different secrets)")
        expected = next(iter(checksums))
        if hashlib.sha256(secret).hexdigest()[:16] != expected:
            raise ValueError("recovered secret failed checksum (wrong shares or password)")

    return secret


# ----------------------------------------------------------------------
# 口令保护（补偿 2/3 门限的冗余余量）
# ----------------------------------------------------------------------
def _derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(password.encode("utf-8"))


def _share_aad(share: Share) -> bytes:
    """把分片元数据绑定到密文，防篡改（序号/门限/DID/checksum 被改动即验签失败）。"""
    return (
        f"dsai-share-v1|{share.threshold}|{share.total}|"
        f"{share.index}|{share.did}|{share.checksum}"
    ).encode("utf-8")


def protect_share(share: Share, password: str,
                  iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> dict:
    """口令保护分片：返回可序列化的密文字典（``p`` 字段 = base64(nonce+ciphertext)）。

    元数据（门限/序号/DID/checksum）明文保留，作为 AAD 参与认证——便于扫描
    分片时识别归属，且任何篡改都会使 AES-GCM 解密失败。
    """
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(16)
    key = _derive_key(password, salt, iterations)
    nonce = secrets.token_bytes(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, share.value, _share_aad(share))

    return {
        "v": 1,
        "did": share.did,
        "t": share.threshold,
        "n": share.total,
        "i": share.index,
        "c": share.checksum,
        "s": base64.b64encode(salt).decode("ascii"),
        "p": base64.b64encode(nonce + ciphertext).decode("ascii"),
    }


def unprotect_share(data: dict, password: str,
                    iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> Share:
    """解密口令保护的分片，还原为 Share。

    :raises ValueError: 口令错误或分片被篡改（AES-GCM 认证失败）。
    """
    try:
        salt = base64.b64decode(data["s"])
        blob = base64.b64decode(data["p"])
    except (KeyError, ValueError) as e:
        raise ValueError(f"malformed protected share: {e}")

    index = int(data["i"])
    threshold = int(data.get("t", DEFAULT_THRESHOLD))
    total = int(data.get("n", DEFAULT_TOTAL))
    did = data.get("did", "")
    checksum = data.get("c", "")

    key = _derive_key(password, salt, iterations)
    nonce, ciphertext = blob[:12], blob[12:]

    meta = Share(index=index, value=b"", threshold=threshold,
                 total=total, did=did, checksum=checksum)
    aesgcm = AESGCM(key)
    try:
        value = aesgcm.decrypt(nonce, ciphertext, _share_aad(meta))
    except Exception as e:
        raise ValueError("failed to decrypt share (wrong password or tampered)") from e

    return Share(index=index, value=value, threshold=threshold,
                 total=total, did=did, checksum=checksum)


# ----------------------------------------------------------------------
# 载体：离线文件 + 二维码载荷
# ----------------------------------------------------------------------
def share_to_json(share: Share, password: str,
                  iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    """受口令保护分片的 JSON 表示（供离线文件 / 二维码载荷）。"""
    return json.dumps(protect_share(share, password, iterations))


def share_from_json(text: str, password: str,
                    iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> Share:
    """从 JSON（文件或二维码扫出的载荷）还原分片。"""
    return unprotect_share(json.loads(text), password, iterations)


def share_to_file(share: Share, password: str, path,
                  iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> dict:
    """把口令保护分片写入离线 JSON 文件，返回写入的数据字典。"""
    data = protect_share(share, password, iterations)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return data


def share_from_file(path, password: str,
                    iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> Share:
    """从离线 JSON 文件读取并解密分片。"""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return unprotect_share(data, password, iterations)


def share_to_qr_payload(share: Share, password: str,
                        iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    """生成紧凑 JSON 载荷（供二维码编码，体积小便于扫描）。"""
    return json.dumps(protect_share(share, password, iterations),
                      separators=(",", ":"))


def share_from_qr_payload(text: str, password: str,
                          iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> Share:
    """从二维码载荷还原分片。"""
    return unprotect_share(json.loads(text), password, iterations)
