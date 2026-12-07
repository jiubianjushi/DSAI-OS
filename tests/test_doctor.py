#!/usr/bin/env python3
"""v1.0 M9：``dsai doctor`` 自检内核的测试。

doctor 的价值全在「报得对不对」：报错了，用户会照着错误建议去做更糟的事。
所以这些测试盯的是**结论与建议**，不是「有没有输出」：

- 健康库 → 全部正常，不该有黄项（一条常在的黄会让自检失去信号）
- 未注册 → 不是错误（新装第一次就是这个状态）
- 密文缺失 → fail 且指出是哪一条
- 孤儿密文 → warn（可能只是 gc 没跑）
- 某个检查项自己崩了 → 只有它挂，其余照跑
"""

import json
import os
import sqlite3

import pytest

from dsai.core.doctor import Doctor, FAIL, OK, SKIP, WARN
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

PW = "pw-doctor-1x"


@pytest.fixture
def owner(tmp_path):
    ident = SovereignIdentity(str(tmp_path / "owner"))
    ident.register(PW)
    return ident


@pytest.fixture
def vault(owner):
    v = DataVault(owner.data_dir, owner.get_master_key())
    v.put("note", b"doctor probe", classification="personal")
    return v


def _by_id(report):
    return {c["id"]: c for c in report["checks"]}


class TestHealthy:
    def test_healthy_vault_has_no_warning(self, owner, vault):
        r = Doctor(owner, vault).run()
        ids = _by_id(r)
        assert ids["vault.index"]["level"] == OK
        assert ids["vault.decrypt"]["level"] == OK
        assert ids["ciphertext.missing"]["level"] == OK
        assert r["summary"][FAIL] == 0
        # 一项常在的警告会让「自检有黄」失去意义
        assert r["summary"][WARN] == 0, [c["title"] for c in r["checks"]
                                        if c["level"] == WARN]
        assert r["status"] == OK

    def test_report_is_json_serialisable(self, owner, vault):
        r = Doctor(owner, vault).run()
        json.dumps(r, ensure_ascii=False)   # 不许有 Path / bytes 漏进去

    def test_every_check_carries_a_next_step_or_is_ok(self, owner, vault):
        """非 ok 的项必须给 hint，否则等于把问题丢回给用户。"""
        for c in Doctor(owner, vault).run()["checks"]:
            if c["level"] in (WARN, FAIL):
                assert c.get("hint"), c["title"]

    def test_decrypt_probe_does_not_mutate_audit_or_access_count(self,
                                                                  owner, vault):
        """doctor 承诺只读：探针不能把「自检」写成一次用户读取。

        直接调用 vault.get() 会 _update_access + _log_access，这样每跑一次
        doctor 都会改变访问热度和审计记录——诊断工具不能污染现场。
        """
        def counters():
            conn = sqlite3.connect(str(vault.db_path))
            try:
                accesses = conn.execute(
                    "SELECT COALESCE(SUM(access_count), 0) FROM items"
                ).fetchone()[0]
                logs = conn.execute(
                    "SELECT COUNT(*) FROM access_log WHERE action = 'READ'"
                ).fetchone()[0]
                return accesses, logs
            finally:
                conn.close()

        before = counters()
        Doctor(owner, vault).run()
        assert counters() == before

    @pytest.mark.skipif(os.name != "posix", reason="POSIX 权限位测试")
    def test_0755_data_dir_is_not_a_false_warning(self, owner, vault):
        """CI/常见 umask 会给 0755；只有同机他人可写才算问题。"""
        os.chmod(owner.data_dir, 0o755)
        try:
            ids = _by_id(Doctor(owner, vault).run())
            assert ids["data_dir.mode"]["level"] == OK
        finally:
            os.chmod(owner.data_dir, 0o700)


class TestUninitialised:
    def test_fresh_install_is_not_an_error(self, tmp_path):
        """新装的人第一次跑 doctor 就是这个状态：没 identity.json 不算故障。"""
        ident = SovereignIdentity(str(tmp_path / "fresh"))
        r = Doctor(ident, None).run()
        ids = _by_id(r)
        assert ids["identity"]["level"] == SKIP
        assert ids["backup"]["level"] == SKIP
        assert r["summary"][FAIL] == 0
        assert r["status"] == OK

    def test_locked_identity_reads_did_from_file(self, owner):
        """未解锁时对象上没有 DID，但 identity.json 是明文存的。

        这里曾经报过「DID 无法解析」——把「没解锁」诊断成「身份坏了」，
        用户会去动最不该动的东西。
        """
        locked = SovereignIdentity(str(owner.data_dir))
        r = Doctor(locked, None).run()
        ids = _by_id(r)
        assert ids["identity.did"]["level"] == OK
        assert ids["identity.did"]["detail"] == owner.did
        assert ids["identity.unlocked"]["level"] == WARN


class TestDamage:
    def test_missing_ciphertext_is_fail_and_names_a_ref(self, owner, vault):
        ref = list(vault.query())[0]["ref"]
        (vault.raw_dir / ref[:2] / ref[2:]).unlink()
        r = Doctor(owner, vault).run()
        c = _by_id(r)["ciphertext.missing"]
        assert c["level"] == FAIL
        assert ref[:8] in c["detail"]
        assert r["status"] == FAIL

    def test_orphan_ciphertext_is_only_a_warning(self, owner, vault):
        """孤儿文件可能只是 gc 没跑，不该按故障处理。"""
        orphan_dir = vault.raw_dir / "ff"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / ("f" * 62)).write_bytes(b"not indexed")
        c = _by_id(Doctor(owner, vault).run())["ciphertext.orphan"]
        assert c["level"] == WARN

    def test_broken_index_is_fail(self, owner, vault, tmp_path):
        vault.db_path.write_bytes(b"this is not a sqlite database")
        r = Doctor(owner, vault).run()
        ids = _by_id(r)
        assert ids["vault.index"]["level"] == FAIL
        assert ids["vault.stats"]["level"] == FAIL

    def test_wrong_master_key_is_fail(self, owner, vault):
        """身份换了、数据还在：必须报「解不开」，而不是静默返回空。"""
        other = SovereignIdentity(str(owner.data_dir.parent / "other"))
        other.register("pw-other-2y")
        broken = DataVault(vault.data_dir, other.get_master_key())
        c = _by_id(Doctor(owner, broken).run())["vault.decrypt"]
        assert c["level"] == FAIL


class TestIsolation:
    def test_one_broken_check_does_not_kill_the_rest(self, owner, vault,
                                                     monkeypatch):
        def boom(self):
            raise RuntimeError("医生自己也病了")

        monkeypatch.setattr(Doctor, "check_model", boom)
        r = Doctor(owner, vault).run()
        ids = _by_id(r)
        assert ids["internal:model"]["level"] == FAIL
        # 其余照跑
        assert ids["vault.index"]["level"] == OK
        assert ids["runtime"]["level"] == OK

    def test_doctor_is_read_only(self, owner, vault):
        """跑两遍结果必须一样，且不新增文件——诊断工具不该改现场。"""
        before = sorted(p.name for p in vault.raw_dir.glob("*/*"))
        Doctor(owner, vault).run()
        Doctor(owner, vault).run()
        after = sorted(p.name for p in vault.raw_dir.glob("*/*"))
        assert before == after


class TestCLIEarlyRun:
    """``dsai doctor`` 在解锁之前跑——这是它和别的命令最大的不同。

    装到陌生机器上、密码忘了、密钥坏了，恰恰是最需要诊断的时候；
    走正常登录流程会先卡在「密码错」上，于是真正的结论永远显示不出来。
    """

    def _app(self, argv, password=None):
        # 密码只从环境读（GlobalOptions.password_from_env 是只读属性）
        import os
        from dsai.cli import DSAIOS
        from dsai.cli_contract import parse_global
        if password is None:
            os.environ.pop("DSAI_PASSWORD", None)
        else:
            os.environ["DSAI_PASSWORD"] = password
        return DSAIOS(parse_global(argv))

    def test_locked_identity_can_still_be_diagnosed(self, owner, monkeypatch,
                                                    tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"], password=PW)
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 0

    def test_wrong_password_reports_fail_not_auth_error(self, owner,
                                                        monkeypatch, tmp_path,
                                                        capsys):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"], password="definitely-wrong-1")
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 1
        out = capsys.readouterr().out
        assert "主密码无法解开" in out

    def test_without_password_reports_partial(self, owner, monkeypatch,
                                              tmp_path):
        """拿不到密码不是错误，是「这次没查全」——退出码 5 而不是 1。"""
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"])
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 5

    def test_json_mode_emits_envelope(self, owner, monkeypatch, tmp_path,
                                      capsys):
        import json as _json
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["--json", "doctor"], password=PW)
        app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        payload = _json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["ok"] is True
        assert payload["data"]["status"] == "ok"
        assert any(c["id"] == "unlock" for c in payload["data"]["checks"])


class TestCLIEarlyRun:
    """``dsai doctor`` 在解锁之前跑——这是它和别的命令最大的不同。

    装到陌生机器上、密码忘了、密钥坏了，恰恰是最需要诊断的时候；
    走正常登录流程会先卡在「密码错」上，于是真正的结论永远显示不出来。
    """

    def _app(self, argv, password=None):
        # 密码只从环境读（GlobalOptions.password_from_env 是只读属性）
        import os
        from dsai.cli import DSAIOS
        from dsai.cli_contract import parse_global
        if password is None:
            os.environ.pop("DSAI_PASSWORD", None)
        else:
            os.environ["DSAI_PASSWORD"] = password
        return DSAIOS(parse_global(argv))

    def test_locked_identity_can_still_be_diagnosed(self, owner, monkeypatch,
                                                    tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"], password=PW)
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 0

    def test_wrong_password_reports_fail_not_auth_error(self, owner,
                                                        monkeypatch, tmp_path,
                                                        capsys):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"], password="definitely-wrong-1")
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 1
        out = capsys.readouterr().out
        assert "主密码无法解开" in out

    def test_without_password_reports_partial(self, owner, monkeypatch,
                                              tmp_path):
        """拿不到密码不是错误，是「这次没查全」——退出码 5 而不是 1。"""
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["doctor"])
        code = app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        assert code == 5

    def test_json_mode_emits_envelope(self, owner, monkeypatch, tmp_path,
                                      capsys):
        import json as _json
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        app = self._app(["--json", "doctor"], password=PW)
        app._run_doctor_early(SovereignIdentity(str(owner.data_dir)))
        payload = _json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["ok"] is True
        assert payload["data"]["status"] == "ok"
        assert any(c["id"] == "unlock" for c in payload["data"]["checks"])
