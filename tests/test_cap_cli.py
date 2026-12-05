"""DSAI-OS 成长期 — CLI 授权凭证（cap）命令测试"""

from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.udi import UDI
from dsai.core.acl import LocalACL
from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)


def _register(tmp_path, sub, pw):
    s = SovereignIdentity(str(tmp_path / sub))
    s.register(pw)
    return s


def _make_app(tmp_path, owner):
    """构造与 _unlock 同等连线的 DSAIOS 实例（绕过交互式 REPL）。"""
    app = DSAIOS()
    app.identity = owner
    app.vault = DataVault(tmp_path / "vault", owner.get_master_key())
    app.acl = LocalACL(tmp_path / "vault" / ".meta" / "acl.json", owner.did)
    app.revocations = RevocationRegistry(
        tmp_path / "vault" / ".meta" / "revocations.json"
    )
    app.usage = UsageTracker(tmp_path / "vault" / ".meta" / "usage.json")
    app.verifier = CredentialVerifier(
        revocation_registry=app.revocations, usage_tracker=app.usage
    )
    app.udi = UDI(app.vault, acl=app.acl)
    return app


class TestCapCommandExists:
    """cap 命令存在性测试"""

    def test_cap_handlers_exist(self):
        app = DSAIOS()
        for name in ("_cmd_cap", "_cap_issue", "_cap_verify", "_cap_decode",
                     "_cap_revoke", "_cap_list_revoked"):
            assert callable(getattr(app, name, None))


class TestCapCLIFlow:
    """cap 签发 → 校验 → 撤销 → 失效 全链路测试"""

    def test_issue_verify_revoke(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        collab = _register(tmp_path, "collab", "pw-collab")
        app = _make_app(tmp_path, owner)

        app._cap_issue([collab.did, "ref123"])
        out = capsys.readouterr().out
        assert "已签发授权凭证" in out

        cap = Capability.from_json(out[out.index("{"):].strip())
        assert cap.aud == collab.did
        assert cap.res == "ref123"
        assert app.verifier.verify(cap) is True

        app._cap_revoke([cap.id()])
        assert cap.id() in app.revocations.list_revoked()
        assert app.verifier.verify(cap) is False

    def test_issue_with_options(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        collab = _register(tmp_path, "collab", "pw-collab")
        app = _make_app(tmp_path, owner)

        app._cap_issue([collab.did, "note", "--type", "schema",
                        "--cap", "read,derive", "--limit", "3", "--exp", "30"])
        out = capsys.readouterr().out
        cap = Capability.from_json(out[out.index("{"):].strip())
        assert cap.res_type == "schema"
        assert set(cap.cap) == {"read", "derive"}
        assert cap.limit == 3
        assert cap.exp is not None

    def test_verify_invalid_json(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        app = _make_app(tmp_path, owner)
        app._cap_verify(["not-json"])
        assert "无法解析凭证" in capsys.readouterr().out

    def test_decode_and_list_revoked(self, tmp_path, capsys):
        owner = _register(tmp_path, "owner", "pw-owner")
        collab = _register(tmp_path, "collab", "pw-collab")
        app = _make_app(tmp_path, owner)

        app._cap_issue([collab.did, "ref"])
        out = capsys.readouterr().out
        cap = Capability.from_json(out[out.index("{"):].strip())

        app._cap_decode([cap.to_json()])
        assert "aud" in capsys.readouterr().out

        app._cap_revoke([cap.id()])
        app._cap_list_revoked()
        assert "已撤销凭证" in capsys.readouterr().out
