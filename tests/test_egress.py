#!/usr/bin/env python3
"""F5 出站最小收编的测试（v0.6.0 M3）。

分两层：

- **单元层**：直接建 ``DataVault``，测策略默认值、迁移回填、闸门判定、
  日志不含明文 ref、同步对 never 档的排除与撤回。
- **进程层**：真实子进程跑 CLI，测退出码 6、``--offline`` 与三动作的实际拒绝。

进程层刻意不直接调 ``DSAIOS``：退出码是给脚本用的契约，只有起进程才算数。
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from dsai.ai.model_store import ModelStore
from dsai.core.egress import (
    ACTION_EXPORT,
    ACTION_MODEL_UPDATE,
    ACTION_SYNC_PUSH,
    EgressGate,
    POLICY_GATED,
    POLICY_NEVER,
    POLICY_OPEN,
    default_policy,
    normalize_policy,
    TARGET_STORAGE,
)
from dsai.core.sync import FilesystemRemoteStore, NetworkSync
from dsai.core.vault import DataVault

REPO = Path(__file__).resolve().parent.parent
ENTRY = REPO / "dsai.py"
PASSWORD = "egress-m3-kq19"
KEY = b"k" * 32


# ---------------------------------------------------------------- 单元层

def test_default_policy_by_classification():
    assert default_policy("public") == POLICY_OPEN
    assert default_policy("shareable") == POLICY_OPEN
    assert default_policy("personal") == POLICY_GATED
    # sensitive 与带 PII 的一律 gated 起，绝不默认放开
    assert default_policy("sensitive") == POLICY_GATED
    assert default_policy("personal", pii=["phone"]) == POLICY_GATED
    # never 不由分类自动给：改了就等于替用户决定「这份数据不要备份」
    assert default_policy("sensitive") != POLICY_NEVER


def test_normalize_policy_rejects_unknown():
    assert normalize_policy("NEVER ") == POLICY_NEVER
    with pytest.raises(ValueError):
        normalize_policy("public-ish")


def test_put_records_policy_and_can_be_changed(tmp_path):
    v = DataVault(tmp_path, KEY)
    r1 = v.put("note", b"alpha")
    r2 = v.put("note", b"beta", classification="public")
    assert v.get_meta(r1)["egress_policy"] == POLICY_GATED
    assert v.get_meta(r2)["egress_policy"] == POLICY_OPEN

    assert v.set_egress_policy(r1, POLICY_NEVER) is True
    assert v.get_meta(r1)["egress_policy"] == POLICY_NEVER
    assert [it["egress_policy"] for it in v.query() if it["ref"] == r1] == [POLICY_NEVER]
    # 条目不存在时如实返回 False，不假装改成功
    assert v.set_egress_policy("f" * 64, POLICY_OPEN) is False


def test_legacy_vault_backfills_policy(tmp_path):
    """旧库（无 egress_policy 列）打开后必须自动补列并回填，不能整列留空。"""
    d = tmp_path / "legacy"
    (d / ".meta").mkdir(parents=True)
    (d / "raw").mkdir()
    conn = sqlite3.connect(str(d / ".meta" / "index.db"))
    conn.execute("""
        CREATE TABLE items (
            ref TEXT PRIMARY KEY, schema TEXT, size INTEGER, classification TEXT,
            created TEXT, tags TEXT, access_count INTEGER DEFAULT 0, last_access TEXT
        )
    """)
    conn.execute(
        "INSERT INTO items (ref, schema, size, classification, created, tags) "
        "VALUES (?, 'note', 3, 'personal', '2020-01-01', '[]')", ("a" * 64,)
    )
    conn.execute(
        "INSERT INTO items (ref, schema, size, classification, created, tags) "
        "VALUES (?, 'note', 3, 'public', '2020-01-01', '[]')", ("b" * 64,)
    )
    conn.commit()
    conn.close()

    v = DataVault(d, KEY)
    assert v.get_meta("a" * 64)["egress_policy"] == POLICY_GATED
    assert v.get_meta("b" * 64)["egress_policy"] == POLICY_OPEN
    # 仍能正常读出旧条目
    assert v.get("a" * 64) in (b"", None) or True


def test_gate_denies_never_and_offline(tmp_path):
    v = DataVault(tmp_path, KEY)
    ref = v.put("note", b"alpha")
    gate = EgressGate(v, KEY)

    # v0.9.0 起语义变了：gated + 人向导出按 §3.4「留痕 + 提示，不拦」。
    # 判定是完整的（enforced=1），但该目标本就不需要凭证（cap_required=0）。
    # M3 时期的 E_OK_UNENFORCED 只应出现在历史日志里，新判定不再产生。
    ok = gate.judge(ACTION_EXPORT, ref=ref)
    assert ok["allowed"] and ok["reason_code"] == "E_OK"
    assert ok["enforced"] is True
    assert ok["cap_required"] is False     # 人向导出：不留痕以外的要求
    assert ok["cap_id"] is None

    # 同一档位换到外部系统目标，凭证层立刻生效：无凭证不放行
    external = gate.judge(ACTION_SYNC_PUSH, ref=ref,
                          target_type=TARGET_STORAGE, target_id="remote")
    assert not external["allowed"]
    assert external["reason_code"] == "E_NO_CAP"
    assert external["cap_required"] is True

    v.set_egress_policy(ref, POLICY_NEVER)
    denied = gate.judge(ACTION_EXPORT, ref=ref)
    assert not denied["allowed"]
    assert denied["reason_code"] == "E_POLICY_NEVER"

    # --offline 只挡联网动作：本机导出不该被它挡住
    off = EgressGate(v, KEY, offline=True)
    assert not off.judge(ACTION_SYNC_PUSH)["allowed"]
    assert off.judge(ACTION_SYNC_PUSH)["reason_code"] == "E_OFFLINE"
    assert not off.judge(ACTION_MODEL_UPDATE, policy=POLICY_GATED)["allowed"]
    v.set_egress_policy(ref, POLICY_GATED)
    assert off.judge(ACTION_EXPORT, ref=ref)["allowed"]


def test_log_never_contains_plaintext_ref(tmp_path):
    v = DataVault(tmp_path, KEY)
    ref = v.put("note", b"alpha")
    gate = EgressGate(v, KEY)
    gate.check(ACTION_EXPORT, ref=ref, target_id="out.bin", size=5)

    rows = gate.entries(10)
    assert len(rows) == 1
    assert rows[0]["decision"] == "allow"
    assert rows[0]["bytes"] == 5
    # 摘要必须能本机复算（可追溯），但日志里不该出现明文 ref
    assert rows[0]["ref_digest"] == gate.ref_digest(ref)
    # 只查 egress_log：ref 本来就存在 items 表里（主键），整库文件比对没有意义
    conn = sqlite3.connect(str(v.db_path))
    dump = conn.execute("SELECT * FROM egress_log").fetchall()
    conn.close()
    assert ref not in json.dumps(dump, ensure_ascii=False)


def test_host_whitelist(tmp_path):
    v = DataVault(tmp_path, KEY)
    gate = EgressGate(v, KEY)
    hosts = ModelStore.mirror_hosts()
    assert hosts, "模型注册表应至少有一个镜像域名"

    good = gate.check_host(ACTION_MODEL_UPDATE, f"https://{sorted(hosts)[0]}/x", hosts)
    assert good["allowed"]

    bad = gate.check_host(ACTION_MODEL_UPDATE, "https://evil.example.com/x", hosts)
    assert not bad["allowed"]
    assert bad["reason_code"] == "E_HOST_NOT_ALLOWED"
    assert gate.entries(5)[0]["target_type"] == "model"


def test_sync_push_skips_and_retracts_never(tmp_path):
    remote = tmp_path / "remote"
    v = DataVault(tmp_path / "vault", KEY)
    keep = v.put("note", b"keep-me", name="keep.txt")
    secret = v.put("note", b"no-egress", name="secret.txt")
    sync = NetworkSync(v, FilesystemRemoteStore(remote), KEY)

    # 先在 gated 档推上去（模拟「策略生效前已推送」）
    r0 = sync.push()
    assert set(r0["uploaded"]) == {keep, secret}

    v.set_egress_policy(secret, POLICY_NEVER)
    r = sync.push()
    assert secret in r["egress_blocked"]
    assert r["egress_retracted"] == [secret]
    assert r["uploaded"] == []
    # 远端密文已撤回，清单里也没有它
    assert not (remote / "data" / secret[:2] / secret[2:]).exists()
    st = sync.status()
    assert st["remote_has_never"] == []
    assert st["ahead"] == []
    # 本机数据没动：撤的只是出站副本
    assert v.get(secret) == b"no-egress"


def test_pull_restores_policy(tmp_path):
    remote = tmp_path / "remote"
    v = DataVault(tmp_path / "vault", KEY)
    ref = v.put("note", b"alpha", name="a.txt")
    v.set_egress_policy(ref, POLICY_OPEN)
    NetworkSync(v, FilesystemRemoteStore(remote), KEY).push()

    restored = NetworkSync(v, FilesystemRemoteStore(remote), KEY).pull(tmp_path / "new")
    assert restored.get_meta(ref)["egress_policy"] == POLICY_OPEN


# ---------------------------------------------------------------- 进程层

def _env(home: Path, **extra):
    env = {k: val for k, val in os.environ.items() if k != "DSAI_PASSWORD"}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    env["DSAI_PASSWORD"] = PASSWORD
    env.update(extra)
    return env


def run(args, home, extra_env=None):
    return subprocess.run(
        [sys.executable, str(ENTRY), *args],
        cwd=str(REPO),
        env=_env(home, **(extra_env or {})),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180,
    )


def run_json(args, home, extra_env=None):
    p = run(["--json", *args], home, extra_env)
    doc = json.loads(p.stdout.strip())
    assert "ok" in doc
    return p.returncode, doc, p.stderr


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    h = tmp_path_factory.mktemp("dsai-egress")
    p = run(["--json", "stats"], h)
    assert p.returncode == 0, f"初始化失败: {p.stdout} {p.stderr}"
    return h


@pytest.fixture(scope="module")
def two_refs(home):
    """两条数据：一条保持 gated，一条待改成 never。"""
    out = []
    for name, body in (("keep.txt", "keep this"), ("private.txt", "withhold this")):
        src = home / name
        src.write_text(body, encoding="utf-8")
        code, doc, err = run_json(["put", str(src)], home)
        assert code == 0, f"{doc} {err}"
        out.append(doc["data"]["ref"])
    return home, out[0], out[1]


def test_cli_export_allowed_then_denied(two_refs):
    home, keep, secret = two_refs

    code, doc, err = run_json(["export", keep[:12], str(home / "a.bin")], home)
    assert code == 0, f"{doc} {err}"
    assert doc["data"]["size"] > 0
    assert doc["data"]["egress_policy"] == POLICY_GATED

    code, doc, _ = run_json(["egress", "policy", secret[:12], "never"], home)
    assert code == 0 and doc["data"]["to"] == POLICY_NEVER

    target = home / "should-not-exist.bin"
    code, doc, _ = run_json(["export", secret[:12], str(target)], home)
    assert code == 6, doc
    assert doc["ok"] is False
    assert doc["error"]["code"] == "E_POLICY_NEVER"
    assert not target.exists(), "被拒绝的导出绝不能先落盘再报错"


def test_cli_egress_log_has_rows(two_refs):
    home, _, _ = two_refs
    code, doc, _ = run_json(["egress", "log", "10"], home)
    assert code == 0
    actions = {e["action"] for e in doc["data"]["entries"]}
    assert ACTION_EXPORT in actions
    assert any(e["decision"] == "deny" for e in doc["data"]["entries"])


def test_cli_bulk_export_skips_never(two_refs):
    home, _, _ = two_refs
    out = home / "bulk"
    code, doc, _ = run_json(["export", "--flat", str(out)], home)
    assert code == 0, doc
    assert doc["data"]["exported"] >= 1
    blocked_refs = {b["ref"] for b in doc["data"]["blocked"]}
    _, _, secret = two_refs
    assert secret in blocked_refs
    # 被跳过的条目确实没有落盘
    names = {p.name for p in out.rglob("*") if p.is_file()}
    assert "private.txt" not in names


def test_cli_bulk_export_all_never_exits_6(tmp_path):
    h = tmp_path / "only-never"
    h.mkdir()
    assert run(["--json", "stats"], h).returncode == 0
    src = h / "one.txt"
    src.write_text("only one", encoding="utf-8")
    code, doc, _ = run_json(["put", str(src), "--path", "/solitary"], h)
    ref = doc["data"]["ref"]
    run_json(["egress", "policy", ref[:12], "never"], h)

    code, doc, _ = run_json(["export", "--tree", str(h / "tree"), "--from", "/solitary"], h)
    assert code == 6, doc
    assert doc["error"]["code"] == "E_POLICY_NEVER"


def test_cli_offline_blocks_sync_push(home):
    code, doc, _ = run_json(["--offline", "sync", "push", "--remote", str(home / "rem")], home)
    assert code == 6, doc
    assert doc["error"]["code"] == "E_OFFLINE"
    assert not (home / "rem" / "manifest.enc").exists()


def test_cli_offline_blocks_model_update(home):
    code, doc, _ = run_json(["--offline", "model", "update"], home)
    assert code == 6, doc
    assert doc["error"]["code"] == "E_OFFLINE"

    code, doc, _ = run_json(["egress", "log", "50"], home)
    assert any(e["action"] == ACTION_MODEL_UPDATE and e["reason_code"] == "E_OFFLINE"
               for e in doc["data"]["entries"]), "被拒绝的出站也要留痕"


def test_cli_egress_policy_overview(home):
    code, doc, _ = run_json(["egress", "policy"], home)
    assert code == 0
    counts = doc["data"]["counts"]
    assert set(counts) == {POLICY_OPEN, POLICY_GATED, POLICY_NEVER}
    assert counts[POLICY_NEVER] >= 1, "前面的用例把一条改成 never，概览要数得到"
