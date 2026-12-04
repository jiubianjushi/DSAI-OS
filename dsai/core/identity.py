#!/usr/bin/env python3
"""
DSAI-OS 种子期 — 主权身份系统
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

        public_key = hashlib.sha256(master_key).hexdigest()[:32]
        did = f"did:dsai:{public_key}"

        key_file = {
            "version": 1,
            "did": did,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "encrypted_key": encrypted_master.hex(),
            "hint": hint,
            "created": datetime.now(timezone.utc).isoformat(),
        }

        with open(self.keys_dir / "identity.json", "w") as f:
            json.dump(key_file, f, indent=2)

        self._master_key = master_key
        self.did = did
        self._init_vault(master_key)

        return {
            "did": did,
            "data_dir": str(self.data_dir),
            "status": "registered"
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
            self._master_key = master_key
            self.did = key_file["did"]
            return True
        except Exception:
            return False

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
