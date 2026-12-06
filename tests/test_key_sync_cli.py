"""DSAI-OS 成熟期 — CLI key/sync 命令测试"""

import os

from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.acl import LocalACL
from dsai.core.capability import (
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)
from dsai.core.security_assess import SecurityAssessor
from dsai.core.sync import FilesystemRemoteStore


def _register(tmp_path, sub, pw):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _make_app(tmp_path, owner):
    app = DSAIOS()
    app.identity = owner
    app.vault = DataVault(tmp_path / "vault", owner.get_master_key())
    app.acl = LocalACL(tmp_path / "vault" / ".meta" / "acl.json", owner.did)
    app.revocations = RevocationRegistry(tmp_path / "vault" / ".meta" / "revocations.json")
    app.usage = UsageTracker(tmp_path / "vault" / ".meta" / "usage.json")
    app.verifier = CredentialVerifier(
        revocation_registry=app.revocations, usage_tracker=app.usage
    )
    app.security = SecurityAssessor(app.vault)
    app.udi = UDI(app.vault, acl=app.acl, embedder=app.embedder)
    return app


class TestHandlersExist:
    def test_key_sync_handlers(self):
        app = DSAIOS()
        for name in ("_cmd_key", "_cmd_sync", "_key_split", "_key_recover",
                     "_rewire", "_sync_push", "_sync_pull", "_sync_status",
                     "_remote_store"):
            assert callable(getattr(app, name, None))


class TestKeySplitRecoverCLI:
    """key split → recover 全链路（绕过交互口令，monkeypatch getpass）"""

    def test_split_then_recover(self, tmp_path, capsys, monkeypatch):
        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        original_did = owner.did

        out_dir = tmp_path / "shares"
        answers = iter(["recovery-pw", "recovery-pw"])  # 两次口令确认
        monkeypatch.setattr("dsai.cli._read_password", lambda *a, **k: next(answers))
        app._key_split(["--out", str(out_dir)])

        assert (out_dir / "share-1-of-3.share").is_file()
        assert (out_dir / "share-2-of-3.png").is_file()
        assert (out_dir / "share-3-of-3.svg").is_file()

        # 恢复：用 1、3 两份 + 恢复口令 + 新主密码（两次）
        answers = iter(["recovery-pw", "new-master-pw", "new-master-pw"])
        monkeypatch.setattr("dsai.cli._read_password", lambda *a, **k: next(answers))
        app._key_recover([
            str(out_dir / "share-1-of-3.share"),
            str(out_dir / "share-3-of-3.share"),
        ])

        # 身份重建，DID 与原设备一致（派生签名密钥）
        assert app.identity.did == original_did
        assert app.vault is not None
        assert app.udi is not None

    def test_recover_missing_file(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        app._key_recover([str(tmp_path / "nope.share"), str(tmp_path / "nope2.share")])
        assert "不存在" in capsys.readouterr().out


class TestSyncCLI:
    """sync push / status / pull 命令"""

    def test_push_status_pull(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        app.udi.create(UDIPacket(schema="note", payload=b"hello sync"))

        remote_dir = tmp_path / "remote"
        # v0.9.0 起 push 必须持设备凭证（无凭证不放行，退出码 6）
        app._egress_cap(["issue"])
        app._sync_push(["--remote", str(remote_dir)])
        app._sync_status(["--remote", str(remote_dir)])

        # 拉取到新身份（同主密钥）——pull 是入站，不需要出站凭证
        app2 = _make_app(tmp_path, owner)
        app2._sync_pull(["--remote", str(remote_dir)])
        assert app2.vault.stats()["total_items"] == 1

    def test_push_without_device_cap_is_denied(self, tmp_path):
        """没有设备凭证时 push 必须失败，且错误码是 E_NO_CAP。"""
        import pytest
        from dsai.cli_contract import CliError

        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        app.udi.create(UDIPacket(schema="note", payload=b"no cap"))
        with pytest.raises(CliError) as exc:
            app._sync_push(["--remote", str(tmp_path / "remote")])
        assert exc.value.code == "E_NO_CAP"
        assert exc.value.exit_code == 6

    def test_remote_store_default(self, tmp_path, monkeypatch):
        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        home = tmp_path / "home"
        monkeypatch.setattr("dsai.cli.Path.home", lambda: home)
        store = app._remote_store([])
        assert isinstance(store, FilesystemRemoteStore)
        assert store.root == home / ".dsai-remote"
