"""DSAI-OS — 授权凭证（Capability）与 DID 升级测试"""

import json
import hashlib
import secrets
from datetime import datetime, timezone, timedelta

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dsai.core.identity import SovereignIdentity
from dsai.core.did import (
    base58_encode,
    base58_decode,
    did_from_public_key,
    public_key_from_did,
    legacy_did_from_master_key,
)
from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket


def _register(tmp_path, sub, pw):
    """注册一个身份并返回实例"""
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


class TestDID:
    """base58 与 DID 工具测试"""

    def test_base58_roundtrip(self):
        raw = bytes(range(32))
        assert base58_decode(base58_encode(raw)) == raw

    def test_base58_leading_zero(self):
        raw = b"\x00\x00" + b"x" * 30
        assert base58_decode(base58_encode(raw)) == raw

    def test_did_from_public_key_roundtrip(self):
        raw = b"p" * 32
        did = did_from_public_key(raw)
        assert did.startswith("did:dsai:")
        assert public_key_from_did(did) == raw

    def test_identity_did_is_public_key_fingerprint(self, tmp_path):
        a = _register(tmp_path, "a", "pw")
        assert a.did.startswith("did:dsai:")
        assert public_key_from_did(a.did) == a.public_key_bytes()


class TestCapability:
    """凭证签发与验签测试"""

    def test_sign_and_verify(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        cap = Capability(iss="", aud=b.did, res="ref123")
        cap.sign(a)
        assert cap.iss == a.did
        assert cap.sig is not None
        assert CredentialVerifier().verify(cap) is True

    def test_tampered_capability_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        cap = Capability(iss=a.did, aud=b.did, res="ref123")
        cap.sign(a)
        cap.res = "ref999"  # 篡改资源
        assert CredentialVerifier().verify(cap) is False

    def test_wrong_signer_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        eve = _register(tmp_path, "eve", "pw-e")
        # 手动构造：iss 声明 eve，但签名用 a 的私钥
        cap = Capability(iss=eve.did, aud=b.did, res="ref123")
        cap.sig = a.sign(cap.signing_bytes()).hex()
        # 验签时用 eve 的公钥验 a 的签名 → 失败
        assert CredentialVerifier().verify(cap) is False

    def test_expired_capability_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        cap = Capability(iss=a.did, aud=b.did, res="ref123", exp=past)
        cap.sign(a)
        assert CredentialVerifier().verify(cap) is False

    def test_not_before_capability_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        cap = Capability(iss=a.did, aud=b.did, res="ref123", nbf=future)
        cap.sign(a)
        assert CredentialVerifier().verify(cap) is False

    def test_revoked_capability_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        cap = Capability(iss=a.did, aud=b.did, res="ref123")
        cap.sign(a)
        registry = RevocationRegistry()
        registry.revoke(cap.id())
        verifier = CredentialVerifier(revocation_registry=registry)
        assert verifier.verify(cap) is False

    def test_invalid_capability_action_fails(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        cap = Capability(iss=a.did, aud=b.did, res="ref123", cap=["admin"])
        cap.sign(a)
        assert CredentialVerifier().verify(cap) is False

    def test_json_roundtrip(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        cap = Capability(iss=a.did, aud=b.did, res="ref123", cap=["read", "derive"])
        cap.sign(a)
        restored = Capability.from_json(cap.to_json())
        assert restored.id() == cap.id()
        assert CredentialVerifier().verify(restored) is True


class TestUDICredential:
    """UDI 凭证校验钩子测试"""

    def _setup(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        vault = DataVault(vault_dir, a.get_master_key())
        udi = UDI(vault)
        ref = udi.create(UDIPacket(schema="note", payload=b"sovereign secret"))
        return a, b, udi, ref

    def test_read_with_valid_credential(self, tmp_path):
        a, b, udi, ref = self._setup(tmp_path)
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        assert udi.read_with(ref, cap, CredentialVerifier()) == b"sovereign secret"

    def test_read_with_wrong_resource_fails(self, tmp_path):
        a, b, udi, ref = self._setup(tmp_path)
        cap = Capability(iss=a.did, aud=b.did, res="other-ref")
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, CredentialVerifier())

    def test_read_with_tampered_credential_fails(self, tmp_path):
        a, b, udi, ref = self._setup(tmp_path)
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        cap.res = "tampered"
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, CredentialVerifier())

    def test_read_records_audit(self, tmp_path):
        a, b, udi, ref = self._setup(tmp_path)
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        udi.read_with(ref, cap, CredentialVerifier())
        # 审计联动：access_log 中存在 CREDENTIAL_READ 记录
        import sqlite3
        conn = sqlite3.connect(str(udi.vault.db_path))
        rows = conn.execute(
            "SELECT details FROM access_log WHERE action = 'CREDENTIAL_READ' AND ref = ?",
            (ref,),
        ).fetchall()
        conn.close()
        assert len(rows) == 1
        assert f"iss={a.did}" in rows[0][0]
        assert f"aud={b.did}" in rows[0][0]


class TestBackwardCompat:
    """v1 旧身份向后兼容测试"""

    def test_v1_identity_unlocks_and_signs(self, tmp_path):
        # 构造 v1 格式身份文件（旧 DID，无 signing 字段）
        data_dir = tmp_path / ".dsai"
        keys_dir = data_dir / ".keys"
        keys_dir.mkdir(parents=True)

        master = secrets.token_bytes(32)
        salt = secrets.token_bytes(16)
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=500000)
        enc_key = kdf.derive(b"legacy_pass")
        nonce = secrets.token_bytes(12)
        enc_master = AESGCM(enc_key).encrypt(nonce, master, None)
        old_did = legacy_did_from_master_key(master)

        key_file = {
            "version": 1,
            "did": old_did,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "encrypted_key": enc_master.hex(),
            "hint": "",
            "created": "2026-01-01T00:00:00+00:00",
        }
        with open(keys_dir / "identity.json", "w") as f:
            json.dump(key_file, f)

        s = SovereignIdentity(str(data_dir))
        assert s.unlock("legacy_pass") is True
        assert s.did == old_did
        # 派生确定性密钥可签名（64 字节 Ed25519 签名）
        sig = s.sign(b"hello")
        assert len(sig) == 64


def _make_chain(tmp_path):
    """构造 A → B → C 委托链，返回 (a, b, c, root, child, chain)"""
    a = _register(tmp_path, "a", "pw-a")
    b = _register(tmp_path, "b", "pw-b")
    c = _register(tmp_path, "c", "pw-c")
    root = Capability(iss=a.did, aud=b.did, res="ref", cap=["read", "derive"])
    root.sign(a)
    child = Capability(iss=b.did, aud=c.did, res="ref", cap=["read"], prf=[root.id()])
    child.sign(b)
    chain = {root.id(): root, child.id(): child}
    return a, b, c, root, child, chain


class TestDelegationChain:
    """委托链回溯校验测试"""

    def test_valid_chain(self, tmp_path):
        _, _, _, root, child, chain = _make_chain(tmp_path)
        verifier = CredentialVerifier(chain_resolver=lambda cid: chain.get(cid))
        assert verifier.verify(child) is True

    def test_chain_without_resolver_fails(self, tmp_path):
        _, _, _, _, child, _ = _make_chain(tmp_path)
        # 有 prf 但无 chain_resolver → 默认拒绝
        assert CredentialVerifier().verify(child) is False

    def test_attenuation_exceed_fails(self, tmp_path):
        a, b, c, root, _, _ = _make_chain(tmp_path)
        # child 试图扩大能力：root 只有 read+derive，child 要 compute
        bad = Capability(
            iss=b.did, aud=c.did, res="ref",
            cap=["read", "compute"], prf=[root.id()],
        )
        bad.sign(b)
        chain = {root.id(): root, bad.id(): bad}
        verifier = CredentialVerifier(chain_resolver=lambda cid: chain.get(cid))
        assert verifier.verify(bad) is False


class TestConstraintInheritance:
    """约束继承测试（no_reshare 不可移除、隐私级别不可降低）"""

    def _mk(self, tmp_path, child_inherit, child_privacy, root_privacy=3):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        c = _register(tmp_path, "c", "pw-c")
        root = Capability(
            iss=a.did, aud=b.did, res="ref", cap=["read"],
            inherit={"no_reshare": True}, privacy=root_privacy,
        )
        root.sign(a)
        child = Capability(
            iss=b.did, aud=c.did, res="ref", cap=["read"],
            prf=[root.id()], inherit=child_inherit, privacy=child_privacy,
        )
        child.sign(b)
        chain = {root.id(): root, child.id(): child}
        return child, CredentialVerifier(chain_resolver=lambda cid: chain.get(cid))

    def test_no_reshare_removed_fails(self, tmp_path):
        child, verifier = self._mk(tmp_path, child_inherit={}, child_privacy=3)
        assert verifier.verify(child) is False

    def test_no_reshare_preserved_passes(self, tmp_path):
        child, verifier = self._mk(
            tmp_path, child_inherit={"no_reshare": True}, child_privacy=3
        )
        assert verifier.verify(child) is True

    def test_privacy_downgrade_fails(self, tmp_path):
        child, verifier = self._mk(
            tmp_path, child_inherit={"no_reshare": True}, child_privacy=1
        )
        assert verifier.verify(child) is False


class TestChainRevocation:
    """撤销 root 凭证整链失效测试"""

    def test_revoke_root_invalidates_chain(self, tmp_path):
        _, _, _, root, child, chain = _make_chain(tmp_path)
        registry = RevocationRegistry()
        registry.revoke(root.id())
        verifier = CredentialVerifier(
            revocation_registry=registry,
            chain_resolver=lambda cid: chain.get(cid),
        )
        assert verifier.verify(child) is False

    def test_revoke_child_only(self, tmp_path):
        _, _, _, root, child, chain = _make_chain(tmp_path)
        registry = RevocationRegistry()
        registry.revoke(child.id())
        verifier = CredentialVerifier(
            revocation_registry=registry,
            chain_resolver=lambda cid: chain.get(cid),
        )
        # 只撤 child，root 仍有效
        assert verifier.verify(root) is True
        assert verifier.verify(child) is False


class TestUsageLimit:
    """次数上限（lease 用完即撤）测试"""

    def _setup(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        vault = DataVault(vault_dir, a.get_master_key())
        udi = UDI(vault)
        ref = udi.create(UDIPacket(schema="note", payload=b"lease secret"))
        cap = Capability(iss=a.did, aud=b.did, res=ref, cap=["read"], limit=1)
        cap.sign(a)
        return udi, ref, cap

    def test_lease_exhausts_after_limit(self, tmp_path):
        udi, ref, cap = self._setup(tmp_path)
        usage = UsageTracker()
        verifier = CredentialVerifier(usage_tracker=usage)
        # 第一次读取成功
        assert udi.read_with(ref, cap, verifier) == b"lease secret"
        # 第二次被拒绝（limit=1 已耗尽）
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, verifier)

    def test_no_limit_unlimited(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        vault_dir = tmp_path / "vault2"
        vault_dir.mkdir()
        vault = DataVault(vault_dir, a.get_master_key())
        udi = UDI(vault)
        ref = udi.create(UDIPacket(schema="note", payload=b"unlimited"))
        cap = Capability(iss=a.did, aud=b.did, res=ref, cap=["read"])
        cap.sign(a)
        verifier = CredentialVerifier(usage_tracker=UsageTracker())
        # 无 limit 可重复读取
        assert udi.read_with(ref, cap, verifier) == b"unlimited"
        assert udi.read_with(ref, cap, verifier) == b"unlimited"

