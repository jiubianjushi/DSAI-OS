#!/usr/bin/env python3
"""F1 非交互入口的端到端测试。

全部走**真实子进程**（``python dsai.py ...``），而不是直接调 ``DSAIOS``：
非交互入口的价值有一半在进程行为上——退出码、stdout 是否只含结果、
管道输入是否生效，这些只有起进程才测得到。直接调方法会把这些全部漏掉。

隔离手段：``HOME`` / ``USERPROFILE`` 指向临时目录，vault 不落真实 ``~/.dsai``。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ENTRY = REPO / "dsai.py"
PASSWORD = "noninteractive-pass-123"


def _env(home: Path, **extra):
    env = {k: v for k, v in os.environ.items() if k != "DSAI_PASSWORD"}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def run(args, home, stdin_data=None, extra_env=None):
    """跑一次 CLI，返回 (exit_code, stdout, stderr)。"""
    return subprocess.run(
        [sys.executable, str(ENTRY), *args],
        cwd=str(REPO),
        env=_env(home, **(extra_env or {})),
        input=stdin_data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def run_json(args, home, **kw):
    """跑一次 JSON 模式，断言 stdout 是可解析的单个 JSON 文档。"""
    p = run(["--json", *args], home, **kw)
    text = p.stdout.strip()
    assert text, f"stdout 为空（stderr: {p.stderr[-800:]}）"
    # 管道里只能有一个 JSON 文档——banner 漏到 stdout 会直接让这里解析失败
    doc = json.loads(text)
    assert "ok" in doc
    return p.returncode, doc, p.stderr


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    h = tmp_path_factory.mktemp("dsai-noninteractive")
    # 用环境变量完成首次注册，验证「没有交互也能初始化」
    p = run(["--json", "stats"], h, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert p.returncode == 0, f"初始化失败: {p.stdout} {p.stderr}"
    return h


@pytest.fixture(scope="module")
def seeded(home):
    """放一条数据，供读取类命令使用。"""
    src = home / "note.txt"
    src.write_text("联系人 张三 13800138000，账号 6222021234567890123。", encoding="utf-8")
    code, doc, err = run_json(["put", str(src)], home,
                              extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc} {err}"
    return home, doc["data"]["ref"]


# ---------------------------------------------------------------- 基本开关

def test_version_exits_zero(home):
    p = run(["--version"], home)
    assert p.returncode == 0
    assert "v" in p.stdout


def test_version_json_parseable(home):
    from dsai import __version__

    code, doc, _ = run_json(["--version"], home)
    assert code == 0 and doc["ok"] is True
    # 不要写死「0.」：v1.0 起这种断言会无条件失败，且掩盖真正的版本漂移。
    assert doc["data"]["version"] == __version__


def test_global_help_exits_zero(home):
    p = run(["--help"], home)
    assert p.returncode == 0
    assert "退出码" in p.stdout


def test_unknown_command_exits_usage(home):
    code, doc, _ = run_json(["nosuchcmd"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 2, "拼错命令必须非零退出，否则脚本会静默成功"
    assert doc["ok"] is False
    assert doc["error"]["code"] == "E_USAGE"


# ---------------------------------------------------------------- 认证

def test_no_prompt_without_password_exits_auth(home):
    code, doc, _ = run_json(["--no-prompt", "stats"], home)
    assert code == 4
    assert doc["error"]["code"] == "E_AUTH"
    assert "--password-stdin" in (doc["error"].get("hint") or "")


def test_wrong_password_exits_auth(home):
    code, doc, _ = run_json(["stats"], home,
                            extra_env={"DSAI_PASSWORD": "wrong-password-xx"})
    assert code == 4
    assert doc["error"]["code"] == "E_AUTH"


def test_password_stdin(home):
    p = run(["--json", "--password-stdin", "stats"], home,
            stdin_data=PASSWORD + "\n")
    assert p.returncode == 0, p.stderr[-500:]
    assert json.loads(p.stdout)["ok"] is True


def test_password_stdin_empty_fails(home):
    code, doc, _ = run_json(["--password-stdin", "stats"], home, stdin_data="")
    assert code == 4


# ---------------------------------------------------------------- 只读命令
# 路线图 DoD 要求「shell 直跑 ≥ 12 条命令」，这组就是那 12 条。

def test_put_returns_ref(seeded):
    home, ref = seeded
    assert len(ref) >= 16


def test_ls_json(seeded):
    home, ref = seeded
    code, doc, _ = run_json(["ls"], home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["count"] >= 1
    assert any(it["ref"] == ref for it in doc["data"]["items"])


def test_stats_json(home):
    code, doc, _ = run_json(["stats"], home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert "total_items" in doc["data"]


def test_get_json(seeded):
    home, ref = seeded
    code, doc, _ = run_json(["get", ref[:16]], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["ref"] == ref
    assert "13800138000" in doc["data"]["text"]


def test_get_missing_exits_not_found(seeded):
    home, _ = seeded
    code, doc, _ = run_json(["get", "ffffffffffffffff"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 3
    assert doc["error"]["code"] == "E_NOT_FOUND"


def test_search_json(seeded):
    home, _ = seeded
    code, doc, _ = run_json(["search", "联系人"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["count"] >= 1


def test_summarize_json(seeded):
    home, ref = seeded
    code, doc, _ = run_json(["summarize", ref[:16]], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["meta"]["ref"] == ref


def test_audit_json(home):
    code, doc, _ = run_json(["audit", "5"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert isinstance(doc["data"]["entries"], list)


def test_monitor_json(home):
    code, doc, _ = run_json(["monitor"], home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert "total_items" in doc["data"]


def test_llm_status_json(home):
    code, doc, _ = run_json(["llm", "status"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["tier"] in ("l0", "l1", "l2")


def test_model_list_json(home):
    code, doc, _ = run_json(["model", "list"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert isinstance(doc["data"]["models"], dict)


def test_sec_weekly_json(home):
    code, doc, _ = run_json(["sec", "weekly"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert "summary" in doc["data"]


def test_sync_status_json(home):
    code, doc, _ = run_json(["sync", "status"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert "local_count" in doc["data"]


def test_debug_system_info_json(home):
    code, doc, _ = run_json(["debug", "--system-info"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["did"].startswith("did:dsai:")


def test_export_json(seeded):
    home, ref = seeded
    out = home / "exported.bin"
    code, doc, _ = run_json(["export", ref, str(out)], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert out.exists()
    assert doc["data"]["size"] == out.stat().st_size


# ---------------------------------------------------------------- 破坏性动作

def test_rm_without_yes_is_refused(seeded):
    home, ref = seeded
    code, doc, _ = run_json(["rm", ref], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 2, "非交互下没有 --yes 必须失败，不能读空串当默认取消"
    assert doc["error"]["code"] == "E_USAGE"


def test_rm_with_yes_succeeds(seeded):
    home, _ = seeded
    # 复制一份单独的数据来删，避免破坏 module 级 fixture
    src = home / "to_delete.txt"
    src.write_text("待删除", encoding="utf-8")
    _, doc, _ = run_json(["put", str(src)], home,
                         extra_env={"DSAI_PASSWORD": PASSWORD})
    ref = doc["data"]["ref"]

    code, doc, _ = run_json(["rm", ref, "--yes"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["action"] == "destroyed"


def test_offline_blocks_model_update(home):
    code, doc, _ = run_json(["--offline", "model", "update"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    # v0.6.0 M3：出站拒绝从「通用错误 1」升为专用退出码 6，
    # 脚本才能区分「策略不许」与「网络出错」——前者重试无意义。
    assert code == 6, "--offline 必须真的挡住联网出站动作"
    assert doc["error"]["code"] == "E_OFFLINE"
    assert "model import" in (doc["error"].get("hint") or "")


# ---------------------------------------------------------------- 输出纯净度

def test_banner_never_pollutes_stdout(home):
    p = run(["--json", "stats"], home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert "DSAI-OS 成熟期" not in p.stdout, "banner 必须只走 stderr"
    assert "DSAI-OS 成熟期" in p.stderr


def test_non_json_mode_still_prints_text(home):
    p = run(["stats"], home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert p.returncode == 0
    assert "总条目" in p.stdout


def test_double_dash_passes_through(home):
    """``--`` 之后的 ``--json`` 应作为关键词交给命令，而不是被当全局开关。"""
    code, doc, _ = run_json(["search", "--", "--json"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert doc["data"]["query"] == "--json"
