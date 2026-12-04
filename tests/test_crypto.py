#!/usr/bin/env python3
"""
DSAI-OS 种子期 — 密码学测试
"""

import os
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dsai.core.identity import SovereignIdentity


class TestCrypto:
    """密码学基础测试"""

    def test_aes_gcm_roundtrip(self):
        """AES-GCM 加密解密往返"""
        key = os.urandom(32)
        plaintext = b"hello, sovereign data"
        aad = b"associated data"

        aesgcm = AESGCM(key)
        nonce = os.urandom(12)
        ciphertext = aesgcm.encrypt(nonce, plaintext, aad)

        decrypted = aesgcm.decrypt(nonce, ciphertext, aad)
        assert decrypted == plaintext

    def test_decrypt_with_wrong_key_fails(self):
        """错误密钥解密失败"""
        key = os.urandom(32)
        wrong_key = os.urandom(32)
        plaintext = b"secret"

        aesgcm = AESGCM(key)
        nonce = os.urandom(12)
        ciphertext = aesgcm.encrypt(nonce, plaintext, None)

        wrong_aesgcm = AESGCM(wrong_key)
        with pytest.raises(Exception):
            wrong_aesgcm.decrypt(nonce, ciphertext, None)

    def test_nonce_never_reused(self):
        """nonce 绝不重用"""
        key = os.urandom(32)
        nonces = set()

        for _ in range(1000):
            nonce = os.urandom(12)
            assert nonce not in nonces
            nonces.add(nonce)


class TestIdentity:
    """身份系统测试"""

    def test_register_and_unlock(self, tmp_path):
        """注册和解锁"""
        id_sys = SovereignIdentity(data_dir=str(tmp_path / ".dsai"))

        result = id_sys.register("test_password_123", "test hint")
        assert result["status"] == "registered"
        assert result["did"].startswith("did:dsai:")

        id_sys2 = SovereignIdentity(data_dir=str(tmp_path / ".dsai"))
        assert id_sys2.unlock("test_password_123") is True
        assert id_sys2.did == result["did"]

    def test_unlock_with_wrong_password(self, tmp_path):
        """错误密码解锁失败"""
        id_sys = SovereignIdentity(data_dir=str(tmp_path / ".dsai"))
        id_sys.register("correct_password", "")

        id_sys2 = SovereignIdentity(data_dir=str(tmp_path / ".dsai"))
        assert id_sys2.unlock("wrong_password") is False
