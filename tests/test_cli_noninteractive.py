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


# ---------------------------------------------------------------- 交易期契约（T1/T2）
# 这组走真实子进程，验的是「退出码 + JSON 错误码 + 结构化输出」。
# T2 验收口径：脚本不看输出文本、只看退出码即可判断 —— 成功 0 / 参数错 2 / 策略拒绝 6。

VIEW_JSON = json.dumps({
    "kind": "aggregate", "group_by": ["age_band"],
    "metrics": [{"name": "count"}], "min_group": 20,
    "dp": {"epsilon": 1.0},
})


@pytest.fixture(scope="module")
def sensitive_ref(home):
    """一条会被分类器判为 sensitive 的健康数据。"""
    src = home / "sensitive.txt"
    src.write_text(
        "患者张三，身份证 110101199003072316，手机号 13812345678，"
        "诊断为高血压，就诊于协和医院。",
        encoding="utf-8",
    )
    code, doc, err = run_json(["put", str(src)], home,
                              extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc} {err}"
    return home, doc["data"]["ref"]


def test_trade_review_copy_exits_policy(seeded):
    """副本交易一律拒：退出码 6 + E_TRADE_FORBIDDEN（不是重试可过的错）。"""
    home, ref = seeded
    code, doc, _ = run_json(["trade", "review", ref, "--type", "copy"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["ok"] is False
    assert doc["error"]["code"] == "E_TRADE_FORBIDDEN"


def test_trade_review_sensitive_requires_limit_and_ttl(sensitive_ref):
    """sensitive 从严档：缺 --limit/--ttl 即拒，退出码 6。"""
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "review", ref, "--type", "lease", "--purpose", "analysis"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_TRADE_BLOCKED"
    assert "次数上限" in doc["error"]["message"]
    assert "有效期" in doc["error"]["message"]


def test_trade_review_sensitive_without_view_exits_6(sensitive_ref):
    """T2 第四项硬条件：sensitive 无披露规格即拒（E_TRADE_BLOCKED / 6）。"""
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "review", ref, "--type", "lease", "--purpose", "analysis",
         "--ttl", "24", "--limit", "5"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_TRADE_BLOCKED"
    assert "披露规格" in doc["error"]["message"]


def test_trade_review_sensitive_forbids_modeling(sensitive_ref):
    """sensitive 禁止 modeling 用途——即便 limit/ttl/view 都在限内。"""
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "review", ref, "--type", "lease", "--purpose", "modeling",
         "--ttl", "24", "--limit", "5", "--view", VIEW_JSON],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_TRADE_BLOCKED"
    assert "modeling" in doc["error"]["message"]


def test_trade_review_sensitive_within_limits_passes(sensitive_ref):
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "review", ref, "--type", "lease", "--purpose", "analysis",
         "--ttl", "24", "--limit", "5", "--view", VIEW_JSON],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc}"
    assert doc["ok"] is True
    assert doc["data"]["passed"] is True


def test_trade_lease_rejects_amount(sensitive_ref):
    """不设货币：--amount 是无此选项的参数错误（退出码 2）。"""
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "lease", ref, "--to", "did:dsai:bob",
         "--purpose", "analysis", "--amount", "10"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 2
    assert doc["error"]["code"] == "E_USAGE"
    assert "--amount" in doc["error"]["message"]


def test_trade_lease_invalid_purpose_exits_2(sensitive_ref):
    """T2：用途非法属输入问题，退出码 2（不是策略拒绝 6）。"""
    home, ref = sensitive_ref
    code, doc, _ = run_json(
        ["trade", "lease", ref, "--to", "did:dsai:bob",
         "--purpose", "marketing", "--ttl", "24", "--limit", "5"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 2
    assert doc["error"]["code"] == "E_USAGE"
    assert "用途非法" in doc["error"]["message"]


def test_trade_lease_issues_compute_capability(sensitive_ref):
    """#8/#9 验收：新签发 Grant 能力为 compute，且条款/披露规格进签名 cav。"""
    home, ref = sensitive_ref
    cap_file = home / "issued-cap.json"
    code, doc, err = run_json(
        ["trade", "lease", ref, "--to", "did:dsai:bob",
         "--purpose", "analysis", "--ttl", "24", "--limit", "5",
         "--terms", "grant", "--view", VIEW_JSON, "--save", str(cap_file)],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc} {err}"
    assert doc["data"]["terms"] == {"basis": "grant"}
    assert doc["data"]["view_kind"] == "aggregate"
    saved = json.loads(cap_file.read_text("utf-8"))
    assert saved["cap"] == ["compute"]
    ops = {c["op"] for c in saved["cav"]}
    assert {"purpose", "terms", "view"} <= ops


def test_trade_revoke_unknown_is_no_valid_lease(home):
    """T2 契约码：撤销本机不存在的凭证 → E_NO_VALID_LEASE / 6。"""
    code, doc, _ = run_json(["trade", "revoke", "cred_does_not_exist"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_NO_VALID_LEASE"


def test_trade_market_persists_across_processes(home):
    """T2 F41：挂牌/需求/成交落盘——换一个进程仍然读得到；退出码契约同步验证。"""
    src = home / "plain-market-note.txt"
    src.write_text("普通工作笔记，仅含日常安排。", encoding="utf-8")
    code, doc, err = run_json(["put", str(src)], home,
                              extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc} {err}"
    ref = doc["data"]["ref"]

    # ① 挂牌（进程 1）
    code, doc, _ = run_json(
        ["trade", "market", "offer", ref, "--purpose", "analysis",
         "--ttl", "24", "--limit", "5", "--terms", "grant"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc}"
    lid = doc["data"]["offer_id"]

    # ② 另一进程读挂牌列表：挂牌仍在（重启不丢）
    code, doc, _ = run_json(["trade", "market", "offers"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert any(o["listing_id"] == lid for o in doc["data"]["offers"])

    # ③ 重复挂牌 → 策略拒绝 6
    code, doc, _ = run_json(
        ["trade", "market", "offer", ref, "--purpose", "analysis"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_TRADE_BLOCKED"

    # ④ 登记需求 → 匹配 → 选定并成交
    code, doc, _ = run_json(
        ["trade", "market", "demand", "--to", "did:dsai:bob",
         "--listing", lid, "--purpose", "analysis", "--ttl", "24",
         "--uses", "5", "--accept-attribution"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc}"
    oid = doc["data"]["demand_id"]

    code, doc, _ = run_json(["trade", "market", "match"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert any(m["listing_id"] == lid and m["order_id"] == oid
               for m in doc["data"]["matches"])

    code, doc, _ = run_json(
        ["trade", "market", "accept", lid, oid, "--ttl", "24", "--limit", "5"],
        home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0, f"{doc}"
    deal_id = doc["data"]["deal_id"]

    # ⑤ 新进程读成交记录：成交记录仍在
    code, doc, _ = run_json(["trade", "market", "deals"], home,
                            extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 0
    assert any(d["deal_id"] == deal_id for d in doc["data"]["deals"])
    assert all("amount" not in d and "price" not in d
               for d in doc["data"]["deals"])


def test_trade_withdraw_missing_listing_exits_6(home):
    """T2 契约码：撤回不存在的挂牌 → E_NO_SUCH_LISTING / 6。"""
    code, doc, _ = run_json(["trade", "market", "withdraw", "offer_missing"],
                            home, extra_env={"DSAI_PASSWORD": PASSWORD})
    assert code == 6
    assert doc["error"]["code"] == "E_NO_SUCH_LISTING"
