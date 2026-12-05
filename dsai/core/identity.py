#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 主权身份系统
一个账号 = 一个 DID = 一个数据保险箱
"""

import os
import json
import hashlib
import secrets
from pathlib import Path
from datetime import datetime, timezone
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dsai.core.did import (
    did_from_public_key,
    base58_encode,
    derive_ed25519_seed,
    public_key_bytes,
)


class SovereignIdentity:
    """用户主权身份管理"""

    def __init__(self, data_dir: str = "~/.dsai"):
        self.data_dir = Path(data_dir).expanduser()
        self.keys_dir = self.data_dir / ".keys"
        self.meta_dir = self.data_dir / ".meta"
        self.rules_dir = self.data_dir / ".rules"

        for d in [self.data_dir, self.keys_dir, self.meta_dir, self.rules_dir]:
            d.mkdir(parents=True, exist_ok=True)

        self._master_key = None
        self._signing_key = None
        self.did = None

    def register(self, password: str, hint: str = "") -> dict:
        """注册新账号"""
        master_key = secrets.token_bytes(32)

        salt = secrets.token_bytes(16)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=500000,
        )
        enc_key = kdf.derive(password.encode())

        aesgcm = AESGCM(enc_key)
        nonce = secrets.token_bytes(12)
        encrypted_master = aesgcm.encrypt(nonce, master_key, None)

        # Ed25519 签名密钥由主密钥确定性派生：主密钥成为唯一根秘密，
        # 使 Shamir 分片（2/3）成为完整备份——恢复主密钥即可同时恢复 DID 与签名能力。
        signing_key = Ed25519PrivateKey.from_private_bytes(
            derive_ed25519_seed(master_key)
        )
        pub_raw = public_key_bytes(signing_key.public_key())
        did = did_from_public_key(pub_raw)

        key_file = {
            "version": 2,
            "did": did,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "encrypted_key": encrypted_master.hex(),
            "signing": {
                "public": base58_encode(pub_raw),
                "derived": True,
            },
            "hint": hint,
            "created": datetime.now(timezone.utc).isoformat(),
        }

        with open(self.keys_dir / "identity.json", "w") as f:
            json.dump(key_file, f, indent=2)

        self._master_key = master_key
        self._signing_key = signing_key
        self.did = did
        self._init_vault(master_key)

        return {
            "did": did,
            "data_dir": str(self.data_dir),
            "status": "registered"
        }

    def restore(self, master_key: bytes, password: str, hint: str = "") -> dict:
        """从恢复出的主密钥重建身份（新设备迁移 / 分片恢复后调用）。

        主密钥是唯一根秘密：签名密钥确定性派生、DID 随之还原，数据可解密。
        恢复出的身份与原设备 DID 一致（当且仅当原身份也使用派生签名密钥，
        即 v2 derived 或 v1 身份）。
        """
        salt = secrets.token_bytes(16)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=500000,
        )
        enc_key = kdf.derive(password.encode())

        aesgcm = AESGCM(enc_key)
        nonce = secrets.token_bytes(12)
        encrypted_master = aesgcm.encrypt(nonce, master_key, None)

        signing_key = Ed25519PrivateKey.from_private_bytes(
            derive_ed25519_seed(master_key)
        )
        pub_raw = public_key_bytes(signing_key.public_key())
        did = did_from_public_key(pub_raw)

        key_file = {
            "version": 2,
            "did": did,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "encrypted_key": encrypted_master.hex(),
            "signing": {
                "public": base58_encode(pub_raw),
                "derived": True,
            },
            "hint": hint,
            "created": datetime.now(timezone.utc).isoformat(),
        }

        with open(self.keys_dir / "identity.json", "w") as f:
            json.dump(key_file, f, indent=2)

        self._master_key = master_key
        self._signing_key = signing_key
        self.did = did
        return {
            "did": did,
            "data_dir": str(self.data_dir),
            "status": "restored",
        }

    def unlock(self, password: str) -> bool:
        """解锁账号"""
        key_path = self.keys_dir / "identity.json"
        if not key_path.exists():
            return False

        with open(key_path) as f:
            key_file = json.load(f)

        salt = bytes.fromhex(key_file["salt"])
        nonce = bytes.fromhex(key_file["nonce"])
        encrypted = bytes.fromhex(key_file["encrypted_key"])

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=500000,
        )
        enc_key = kdf.derive(password.encode())

        try:
            aesgcm = AESGCM(enc_key)
            master_key = aesgcm.decrypt(nonce, encrypted, None)
        except Exception:
            return False

        self._master_key = master_key
        self.did = key_file["did"]
        self._restore_signing_key(key_file, master_key)
        return True

    def _restore_signing_key(self, key_file: dict, master_key: bytes):
        """恢复 Ed25519 签名密钥。

        优先级：v2 派生密钥（``signing.derived``）→ v2 存储随机私钥（旧格式解密）
        → v1（从 master_key 确定性派生）。
        """
        signing = key_file.get("signing") or {}
        if signing.get("derived"):
            self._signing_key = Ed25519PrivateKey.from_private_bytes(
                derive_ed25519_seed(master_key)
            )
        elif key_file.get("version", 1) >= 2 and "encrypted_private" in signing:
            priv_nonce = bytes.fromhex(signing["nonce"])
            enc_priv = bytes.fromhex(signing["encrypted_private"])
            priv_aesgcm = AESGCM(master_key)
            priv_raw = priv_aesgcm.decrypt(priv_nonce, enc_priv, None)
            self._signing_key = Ed25519PrivateKey.from_private_bytes(priv_raw)
        else:
            # v1 旧身份：无存储非对称密钥，从 master_key 确定性派生
            self._signing_key = Ed25519PrivateKey.from_private_bytes(
                derive_ed25519_seed(master_key)
            )

    def _init_vault(self, master_key: bytes):
        """初始化数据保险箱"""
        vault_meta = {
            "did": self.did,
            "created": datetime.now(timezone.utc).isoformat(),
            "data_schema_version": 1,
            "classification_rules": self._default_rules(),
        }

        meta_enc = self._encrypt(json.dumps(vault_meta).encode(), master_key)

        with open(self.meta_dir / "vault.enc", "wb") as f:
            f.write(meta_enc)

        with open(self.rules_dir / "classification.json", "w") as f:
            json.dump(self._default_rules(), f, indent=2)

    def _default_rules(self) -> dict:
        """默认数据分类规则"""
        return {
            "critical": ["*.key", "*.secret", "*password*", "*token*", "*api*key*"],
            "sensitive": ["*health*", "*medical*", "*finance*", "*bank*", "*location*", "*gps*"],
            "personal": ["*contact*", "*message*", "*photo*", "*email*", "*phone*"],
            "public": []
        }

    def _encrypt(self, data: bytes, key: bytes) -> bytes:
        """AES-256-GCM 加密"""
        aesgcm = AESGCM(key)
        nonce = secrets.token_bytes(12)
        return nonce + aesgcm.encrypt(nonce, data, None)

    def _decrypt(self, data: bytes, key: bytes) -> bytes:
        """AES-256-GCM 解密"""
        aesgcm = AESGCM(key)
        nonce, ciphertext = data[:12], data[12:]
        return aesgcm.decrypt(nonce, ciphertext, None)

    @property
    def is_unlocked(self) -> bool:
        return self._master_key is not None

    def get_master_key(self) -> bytes:
        """获取主密钥（仅在解锁状态下）"""
        if not self.is_unlocked:
            raise RuntimeError("Identity not unlocked")
        return self._master_key

    def sign(self, message: bytes) -> bytes:
        """Ed25519 签名（用于签发授权凭证，仅在解锁状态下）"""
        if self._signing_key is None:
            raise RuntimeError("Identity not unlocked")
        return self._signing_key.sign(message)

    def public_key_bytes(self) -> bytes:
        """返回 Ed25519 原始公钥（32 字节）"""
        if self._signing_key is None:
            raise RuntimeError("Identity not unlocked")
        return public_key_bytes(self._signing_key.public_key())
