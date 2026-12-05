"""DSAI-OS 成长期 — 权限分级 ACL 测试"""

import pytest

from dsai.core.identity import SovereignIdentity
from dsai.core.capability import Capability, CredentialVerifier
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.acl import LocalACL


def _register(tmp_path, sub, pw):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _make_acl(tmp_path, owner):
    return LocalACL(tmp_path / "acl.json", owner.did)


class TestACLTiers:
    """权限分级（deny < read < write < manage）测试"""

    def test_owner_always_manages(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        acl = _make_acl(tmp_path, owner)
        assert acl.check(owner.did, "read", ref="r") is True
        assert acl.check(owner.did, "write", ref="r") is True
        assert acl.check(owner.did, "grant", ref="r") is True

    def test_default_deny_non_owner(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        assert acl.check(other.did, "read", ref="r", classification="personal") is False
        assert acl.check(other.did, "read", ref="r", classification="sensitive") is False
        assert acl.check(other.did, "read", ref="r", classification="critical") is False

    def test_default_public_read_only(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        assert acl.check(other.did, "read", ref="r", classification="public") is True
        assert acl.check(other.did, "write", ref="r", classification="public") is False

    def test_grant_read(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r", "single", "read")
        assert acl.check(other.did, "read", ref="r") is True
        assert acl.check(other.did, "write", ref="r") is False

    def test_grant_write_implies_read(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r", "single", "write")
        assert acl.check(other.did, "read", ref="r") is True
        assert acl.check(other.did, "write", ref="r") is True
        assert acl.check(other.did, "grant", ref="r") is False

    def test_grant_manage_allows_grant(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r", "single", "manage")
        assert acl.check(other.did, "grant", ref="r") is True

    def test_unknown_action_denied(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        assert acl.check(other.did, "explode", ref="r") is False


class TestACLScopes:
    """资源作用域匹配测试"""

    def test_schema_scope(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "note", "schema", "read")
        assert acl.check(other.did, "read", ref="r1", schema="note") is True
        assert acl.check(other.did, "read", ref="r2", schema="file") is False

    def test_classification_scope(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "sensitive", "classification", "read")
        assert acl.check(other.did, "read", ref="r", classification="sensitive") is True
        assert acl.check(other.did, "read", ref="r", classification="personal") is False

    def test_all_scope(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "*", "all", "read")
        assert acl.check(other.did, "read", ref="r", schema="note", classification="critical") is True

    def test_wildcard_subject(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant("*", "note", "schema", "read")
        assert acl.check("did:dsai:anyone", "read", ref="r", schema="note") is True

    def test_deny_overrides_grant(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "*", "all", "read")
        acl.grant(other.did, "secret-ref", "single", "deny")
        # 更宽的 grant 存在，但显式 deny 优先
        assert acl.check(other.did, "read", ref="secret-ref", schema="note") is False
        assert acl.check(other.did, "read", ref="other", schema="note") is True


class TestACLMutation:
    """授权 / 撤销 / 持久化测试"""

    def test_grant_overwrite(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r", "single", "read")
        acl.grant(other.did, "r", "single", "write")
        assert len(acl.entries()) == 1
        assert acl.entries()[0]["tier"] == "write"

    def test_revoke_single(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r", "single", "read")
        n = acl.revoke(other.did, "r", "single")
        assert n == 1
        assert acl.check(other.did, "read", ref="r") is False

    def test_revoke_all_for_subject(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "r1", "single", "read")
        acl.grant(other.did, "note", "schema", "read")
        n = acl.revoke(other.did)
        assert n == 2
        assert acl.entries() == []

    def test_grant_to_owner_rejected(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        acl = _make_acl(tmp_path, owner)
        with pytest.raises(ValueError):
            acl.grant(owner.did, "r", "single", "read")

    def test_invalid_tier_rejected(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        with pytest.raises(ValueError):
            acl.grant(other.did, "r", "single", "admin")

    def test_invalid_scope_rejected(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        acl = _make_acl(tmp_path, owner)
        with pytest.raises(ValueError):
            acl.grant(other.did, "r", "planet", "read")

    def test_persistence(self, tmp_path):
        owner = _register(tmp_path, "owner", "pw")
        other = _register(tmp_path, "other", "pw")
        path = tmp_path / "acl.json"
        acl = _make_acl(tmp_path, owner)
        acl.grant(other.did, "note", "schema", "read")
        # 重新加载
        acl2 = LocalACL(path, owner.did)
        assert acl2.check(other.did, "read", ref="r", schema="note") is True


class TestUDIACLIntegration:
    """UDI 与 ACL / 凭证的双层校验集成测试"""

    def _setup(self, tmp_path):
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir()
        vault = DataVault(vault_dir, a.get_master_key())
        acl = LocalACL(tmp_path / "acl.json", a.did)
        udi = UDI(vault, acl=acl)
        ref = udi.create(UDIPacket(
            schema="note", payload=b"private note", classification="personal"
        ))
        return a, b, udi, acl, ref

    def test_read_with_acl_granted(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        acl.grant(b.did, ref, "single", "read")
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        assert udi.read_with(ref, cap, CredentialVerifier()) == b"private note"

    def test_read_with_acl_denied(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        # 凭证合法，但本地 ACL 未授权 → 拒绝
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.read_with(ref, cap, CredentialVerifier())

    def test_read_with_schema_capability_and_acl(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        acl.grant(b.did, "note", "schema", "read")
        cap = Capability(iss=a.did, aud=b.did, res="note", res_type="schema")
        cap.sign(a)
        assert udi.read_with(ref, cap, CredentialVerifier()) == b"private note"

    def test_write_with_mutate_cap_and_acl(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        acl.grant(b.did, ref, "single", "write")
        cap = Capability(iss=a.did, aud=b.did, res=ref, cap=["read", "mutate"])
        cap.sign(a)
        new_ref = udi.write_with(
            ref, UDIPacket(schema="note", payload=b"updated"), cap, CredentialVerifier()
        )
        assert new_ref != ref
        assert udi.read(new_ref) == b"updated"

    def test_write_without_mutate_cap_fails(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        acl.grant(b.did, ref, "single", "write")
        cap = Capability(iss=a.did, aud=b.did, res=ref, cap=["read"])
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.write_with(ref, UDIPacket(schema="note", payload=b"x"), cap, CredentialVerifier())

    def test_write_acl_denied(self, tmp_path):
        a, b, udi, acl, ref = self._setup(tmp_path)
        # 只授权 read，写被拒
        acl.grant(b.did, ref, "single", "read")
        cap = Capability(iss=a.did, aud=b.did, res=ref, cap=["read", "mutate"])
        cap.sign(a)
        with pytest.raises(PermissionError):
            udi.write_with(ref, UDIPacket(schema="note", payload=b"x"), cap, CredentialVerifier())

    def test_no_acl_falls_back_to_credential_only(self, tmp_path):
        # 未启用 ACL → 退回仅凭证校验（向后兼容）
        a = _register(tmp_path, "a", "pw-a")
        b = _register(tmp_path, "b", "pw-b")
        vault = DataVault(tmp_path / "vault", a.get_master_key())
        udi = UDI(vault)
        ref = udi.create(UDIPacket(schema="note", payload=b"hello"))
        cap = Capability(iss=a.did, aud=b.did, res=ref)
        cap.sign(a)
        assert udi.read_with(ref, cap, CredentialVerifier()) == b"hello"


class TestVaultMeta:
    """vault.get_meta 单条元数据查询测试"""

    def test_get_meta(self, tmp_path):
        vault = DataVault(tmp_path, b"0" * 32)
        ref = vault.put("note", b"hello", classification="sensitive", summary="s")
        meta = vault.get_meta(ref)
        assert meta["schema"] == "note"
        assert meta["classification"] == "sensitive"
        assert meta["summary"] == "s"
        assert vault.get_meta("missing-ref") is None
