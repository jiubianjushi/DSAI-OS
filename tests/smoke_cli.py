#!/usr/bin/env python3
"""六阶段 CLI 冒烟演示验收脚本。

在隔离的临时目录里，复用生产代码路径（_unlock）完整初始化 DSAIOS，
monkeypatch 输入自动应答，逐条跑六阶段代表性命令，捕获每条异常，
最后汇总 PASS/FAIL。不污染真实 ~/.dsai。

用法：
    ./venv/Scripts/python.exe tests/smoke_cli.py
"""
import builtins
import getpass
import io
import os
import sys
import tempfile
import traceback
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dsai.cli import DSAIOS
import dsai.cli as _cli
from dsai.core.identity import SovereignIdentity

# 自动应答栈：input() 依次取用，取空则返回默认值
_INPUTS = []
_DEFAULT_INPUT = ""


def _fake_input(prompt=""):
    return _INPUTS.pop(0) if _INPUTS else _DEFAULT_INPUT


def _fake_getpass(prompt=""):
    return "smokepass"


def main():
    builtins.input = _fake_input
    _cli._read_password = _fake_getpass

    results = []

    def run(phase, label, fn, *args):
        """执行一条命令，捕获输出与异常，记录 PASS/FAIL。"""
        buf = io.StringIO()
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                fn(*args)
            out = buf.getvalue()
            # 命令内部若打印「错误:」「❌」等不一定是失败（可能是预期的拦截演示），
            # 冒烟只验证「不抛异常、有输出」。
            ok = True
            detail = ""
        except Exception as e:
            out = buf.getvalue()
            ok = False
            detail = f"{type(e).__name__}: {e}"
        status = "PASS" if ok else "FAIL"
        results.append((status, phase, label, detail))
        preview = (out or "").strip().replace("\n", " ⏎ ")[:90]
        print(f"[{status}] {phase:12} {label:32} {detail or preview}")

    # ignore_cleanup_errors：Windows 上 vault 的 sqlite 文件句柄可能尚未释放，
    # 忽略清理错误以免脚本收尾抛 traceback（不影响验收结果）
    with tempfile.TemporaryDirectory(prefix="dsai-smoke-", ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        print("=" * 90)
        print("DSAI-OS 六阶段 CLI 冒烟演示验收")
        print("=" * 90)

        # ---- 完整初始化（复用生产 _unlock 路径）----
        app = DSAIOS()
        ident = SovereignIdentity(str(tmp / "home"))
        ident.register("smokepass")
        buf = io.StringIO()
        with redirect_stdout(buf):
            app._unlock(ident, "smokepass")
        print(f"[INIT] 身份={ident.did[:24]}…  组件全部就绪\n")

        # 准备一个含 PII 的数据文件（供 put / 交易 / 脱敏使用）
        data_file = tmp / "sample.txt"
        data_file.write_text(
            "患者张三，身份证 110101199003072316，手机号 13812345678，"
            "诊断为高血压，就诊于协和医院，需定期复诊。",
            encoding="utf-8",
        )
        _INPUTS.append("y")  # rm 删除确认

        # ============ 种子期 ============
        run("种子期", "put 存数据", app._cmd_put, ["put", str(data_file), "health"])
        # 取出第一条目 ref
        items = list(app.vault.query())
        ref = items[0]["ref"] if items else ""
        run("种子期", "ls 列数据", app._cmd_list, ["ls"])
        run("种子期", "stats 统计", app._cmd_stats)
        run("种子期", "get 读数据", app._cmd_get, ["get", ref])

        # ============ 文件与目录（v0.6.0 M2）============
        run("目录层", "mkdir 建目录", app._cmd_mkdir, ["mkdir", "/demo/2026"])
        run("目录层", "put --path 指定目录", app._cmd_put,
            ["put", str(data_file), "health", "--path", "/demo/2026"])
        run("目录层", "ls 目录视图", app._cmd_list, ["ls", "/demo"])
        run("目录层", "paths 目录树", app._cmd_paths, ["paths"])
        run("目录层", "mv 移动子树", app._cmd_mv, ["mv", "/demo", "/archive/demo"])
        run("目录层", "ls 移动后", app._cmd_list, ["ls", "/archive/demo/2026"])
        import_src = tmp / "import_src"
        (import_src / "notes").mkdir(parents=True)
        (import_src / "notes" / "a.md").write_text("# a\n联系 13800138000\n", encoding="utf-8")
        (import_src / "notes" / "b.md").write_text("# b\n第二篇\n", encoding="utf-8")
        (import_src / "table.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        (import_src / "skip.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        run("目录层", "import 批量导入", app._cmd_import,
            ["import", str(import_src), "--into", "/bulk", "--yes"])
        run("目录层", "import 幂等复跑", app._cmd_import,
            ["import", str(import_src), "--into", "/bulk", "--yes"])
        (tmp / "restored").mkdir()
        run("目录层", "get --out 恢复原名", app._cmd_get,
            ["get", ref, "--out", str(tmp / "restored")])
        run("目录层", "export --tree", app._cmd_export,
            ["export", "--tree", str(tmp / "tree_out")])
        run("目录层", "export --flat", app._cmd_export,
            ["export", "--flat", str(tmp / "flat_out")])

        # ============ 出站策略（v0.6.0 M3）============
        run("出站层", "egress policy 概览", app._cmd_egress, ["egress", "policy"])
        try:
            from dsai.cli_contract import CliError as _CliError
            gate = app.gate
            app._cmd_egress(["egress", "policy", ref, "never"])
            pol = gate.policy_of(app._resolve_ref(ref))
            denied = None
            try:
                app._cmd_export(["export", ref, str(tmp / "never.bin")])
            except _CliError as e:
                denied = e
            ok = (pol == "never" and denied is not None
                  and denied.code == "E_POLICY_NEVER"
                  and not (tmp / "never.bin").exists())
            results.append(("PASS" if ok else "FAIL", "出站层",
                            "never 档拦截导出",
                            "" if ok else f"policy={pol} err={denied}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'出站层':12} {'never 档拦截导出':32} "
                  f"{'' if ok else f'policy={pol} err={denied}'}")

            app._cmd_egress(["egress", "policy", ref, "gated"])
            restored = gate.policy_of(app._resolve_ref(ref)) == "gated"
            results.append(("PASS" if restored else "FAIL", "出站层",
                            "改回 gated", "" if restored else "策略未改回"))
            print(f"[{'PASS' if restored else 'FAIL'}] {'出站层':12} {'改回 gated':32}")

            rows = gate.entries(20)
            has_deny = any(r["decision"] == "deny" and r["reason_code"] == "E_POLICY_NEVER"
                           for r in rows)
            no_plain = all(ref not in str(r) for r in rows)
            ok2 = has_deny and no_plain and bool(rows)
            results.append(("PASS" if ok2 else "FAIL", "出站层", "egress_log 留痕",
                            "" if ok2 else f"deny={has_deny} 明文={not no_plain}"))
            print(f"[{'PASS' if ok2 else 'FAIL'}] {'出站层':12} {'egress_log 留痕':32} "
                  f"{'' if ok2 else f'deny={has_deny} 明文={not no_plain}'}")
        except Exception as e:
            results.append(("FAIL", "出站层", "策略拦截", f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 出站层      策略拦截                     {type(e).__name__}: {e}")

        # ============ 成长期 ============
        run("成长期", "search 搜索", app._cmd_search, ["search", "health"])
        run("成长期", "classify 分类", app._cmd_classify, ["classify", "高血压患者就诊记录"])
        run("成长期", "summarize 摘要", app._cmd_summarize, ["summarize", ref])
        run("成长期", "mask 脱敏导出", app._cmd_mask, ["mask", ref, str(tmp / "masked.txt")])
        run("成长期", "audit 审计", app._cmd_audit, ["audit", "5"])
        run("成长期", "monitor 监控", app._cmd_monitor)
        run("成长期", "sec write 安全评估", app._cmd_sec, ["sec", "write"])
        run("成长期", "dedup 查重", app._cmd_dedup)
        run("成长期", "acl grant 授权", app._cmd_acl, ["acl", "grant", "did:dsai:bob", "read", "*"])
        run("成长期", "acl list", app._cmd_acl, ["acl", "list"])
        run("成长期", "cap issue 凭证", app._cmd_cap, ["cap", "issue", "did:dsai:bob", ref, "--exp", "30", "--limit", "3"])
        run("成长期", "analyze 深度分析", app._cmd_analyze)
        run("成长期", "insights 洞察", app._cmd_insights)

        # ============ 成熟期 ============
        run("成熟期", "llm status", app._cmd_llm, ["llm", "status"])
        run("成熟期", "model status", app._cmd_model, ["model", "status"])
        run("成熟期", "sync status", app._cmd_sync, ["sync", "status"])
        run("成熟期", "debug system-info", app._cmd_debug, ["debug", "--system-info"])

        # ============ 自愈期 ============
        run("自愈期", "heal check 自检", app._cmd_heal, ["heal", "check"])
        run("自愈期", "heal rules 规则", app._cmd_heal, ["heal", "rules"])
        run("自愈期", "heal log 日志", app._cmd_heal, ["heal", "log"])

        # ============ 交易期 ============
        # T2：sensitive 样例须给披露规格（仅 aggregate / model_update；无逐条视图）
        trade_view = ('{"kind":"aggregate","group_by":["group"],"metrics":'
                      '[{"name":"count"}],"min_group":20,"dp":{"epsilon":1.0}}')
        run("交易期", "trade price 价值评估", app._cmd_trade,
            ["trade", "price", ref])
        run("交易期", "trade review 合规", app._cmd_trade,
            ["trade", "review", ref, "--type", "lease", "--purpose", "analysis",
             "--ttl", "24", "--limit", "5", "--view", trade_view])
        run("交易期", "trade anonymize 脱敏", app._cmd_trade,
            ["trade", "anonymize", ref])
        run("交易期", "trade lease 授权", app._cmd_trade,
            ["trade", "lease", ref, "--to", "did:dsai:bob",
             "--purpose", "analysis", "--ttl", "24", "--limit", "5",
             "--terms", "grant", "--view", trade_view])
        run("交易期", "trade leases 列表", app._cmd_trade, ["trade", "leases"])
        run("交易期", "trade market demo", app._cmd_trade,
            ["trade", "market", "demo"])
        run("交易期", "trade broker demo", app._cmd_trade,
            ["trade", "broker", "demo", "--type", "lease",
             "--purpose", "analysis", "--ttl", "24", "--limit", "5"])
        run("交易期", "trade fed demo", app._cmd_trade, ["trade", "fed", "demo"])

        # ============ 消亡期 ============
        run("消亡期", "oblivion scan 冷数据", app._cmd_oblivion, ["oblivion", "scan"])
        run("消亡期", "oblivion suggest 建议", app._cmd_oblivion, ["oblivion", "suggest"])
        run("消亡期", "oblivion archives 列表", app._cmd_oblivion, ["oblivion", "archives"])
        # 先展示守卫：有活跃 lease 时归档被拒（交易中互斥）
        run("消亡期", "oblivion archive 拦截", app._cmd_oblivion, ["oblivion", "archive", ref, "--yes"])
        # 撤销全部 lease 后，归档→恢复完整链路应走通
        lm = app._broker().lease_manager
        for lease in lm.list_active():
            lm.revoke(lease["id"])
        run("消亡期", "oblivion archive 归档", app._cmd_oblivion, ["oblivion", "archive", ref, "--yes"])
        run("消亡期", "oblivion archives 已归档", app._cmd_oblivion, ["oblivion", "archives"])
        run("消亡期", "oblivion restore 恢复", app._cmd_oblivion, ["oblivion", "restore", ref, "--yes"])
        run("消亡期", "oblivion tombstones 审计", app._cmd_oblivion, ["oblivion", "tombstones", "5"])

        # ============ 非交互入口（F1）+ 同步拒绝路径 ============
        # 进程内 run() 测不到退出码与 stdout 纯净度，这一段起真实子进程。
        import json as _json
        import subprocess

        entry = Path(__file__).resolve().parent.parent / "dsai.py"
        ni_home = tmp / "noninteractive"
        base_env = {
            k: v for k, v in os.environ.items()
            if k not in ("DSAI_PASSWORD",)
        }
        base_env.update({
            "HOME": str(ni_home),
            "USERPROFILE": str(ni_home),
            "PYTHONIOENCODING": "utf-8",
        })

        def run_proc(label, args, expect_code, with_password=True, stdin_data=None):
            env = dict(base_env)
            if with_password:
                env["DSAI_PASSWORD"] = "smokepass"
            try:
                p = subprocess.run(
                    [sys.executable, str(entry), *args],
                    cwd=str(entry.parent), env=env, input=stdin_data,
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=180,
                )
            except Exception as e:
                results.append(("FAIL", "非交互", label, f"{type(e).__name__}: {e}"))
                print(f"[FAIL] 非交互       {label:32} {type(e).__name__}: {e}")
                return None

            detail = ""
            ok = p.returncode == expect_code
            if ok and "--json" in args:
                # stdout 必须是单个可解析 JSON——banner 漏进来就会解析失败
                try:
                    doc = _json.loads(p.stdout.strip())
                    ok = "ok" in doc
                    detail = "" if ok else "JSON 缺少 ok 字段"
                except Exception as e:
                    ok = False
                    detail = f"stdout 非纯 JSON: {e}"
            if not ok and not detail:
                detail = f"退出码 {p.returncode}（期望 {expect_code}）"
            status = "PASS" if ok else "FAIL"
            results.append((status, "非交互", label, detail))
            preview = (p.stdout or p.stderr or "").strip().replace("\n", " ⏎ ")[:90]
            print(f"[{status}] {'非交互':12} {label:32} {detail or preview}")

        run_proc("--version", ["--version"], 0)
        run_proc("--json stats", ["--json", "stats"], 0)
        run_proc("--json ls", ["--json", "ls"], 0)
        run_proc("--json 未知命令", ["--json", "nosuchcmd"], 2)
        run_proc("--json 引用不存在", ["--json", "get", "ffffffffffffffff"], 3)
        run_proc("--no-prompt 无密码", ["--json", "--no-prompt", "stats"], 4,
                 with_password=False)
        run_proc("--offline 挡 model update",
                 ["--json", "--offline", "model", "update"], 6)
        run_proc("--json sync conflicts", ["--json", "sync", "conflicts"], 0)
        run_proc("--json sync gc", ["--json", "sync", "gc"], 0)
        run_proc("model import 缺包",
                 ["--json", "model", "import", str(tmp / "nope.zip")], 3)

        # 同身份双设备：第二台设备未追平前 push 必须被拒（v0.5.2 止血）
        try:
            from dsai.core.sync import NetworkSync, FilesystemRemoteStore
            from dsai.core.sync_recovery import ResilientSync
            from dsai.core.udi import UDI as _UDI, UDIPacket as _Packet
            from dsai.core.vault import DataVault as _Vault

            key = ident.get_master_key()
            remote = FilesystemRemoteStore(tmp / "md-remote")
            dev_a, dev_b = tmp / "dev-a", tmp / "dev-b"
            va = _Vault(dev_a, key)
            ua = _UDI(va)
            for i in range(4):
                ua.create(_Packet(schema="note", payload=f"a{i}".encode()))
            ResilientSync(NetworkSync(va, remote, key)).push_resilient()

            vb = _Vault(dev_b, key)
            ub = _UDI(vb)
            ub.create(_Packet(schema="note", payload=b"b0"))
            sb = ResilientSync(NetworkSync(vb, remote, key))
            sb.device_id = "device-b-smoke"   # 另一台设备
            r = sb.push_resilient()
            ok = bool(r.get("blocked")) and r.get("reason") in ("stale", "conflict")
            results.append(("PASS" if ok else "FAIL", "同步拒绝", "跨设备 push 被拒",
                            "" if ok else f"blocked={r.get('blocked')} reason={r.get('reason')}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'同步拒绝':12} {'跨设备 push 被拒':32} "
                  f"{'' if ok else r.get('reason')}")
        except Exception as e:
            results.append(("FAIL", "同步拒绝", "跨设备 push 被拒", f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 同步拒绝     跨设备 push 被拒           {type(e).__name__}: {e}")

        # ---- 合并层：墓碑跨设备传播（v0.6.0 F7）----
        try:
            from dsai.core.sync import NetworkSync as _NS2, FilesystemRemoteStore as _FS2
            from dsai.core.sync_recovery import ResilientSync as _RS2
            from dsai.core.vault import DataVault as _V2
            from dsai.extinction import Shredder as _Shredder

            key2 = ident.get_master_key()
            rem2 = _FS2(tmp / "merge-remote")
            va2 = _V2(tmp / "merge-a", key2)
            vb2 = _V2(tmp / "merge-b", key2)
            ref2 = _UDI(va2).create(_Packet(schema="note", payload=b"merge-0"))
            _RS2(_NS2(va2, rem2, key2)).push_resilient()
            _RS2(_NS2(vb2, rem2, key2)).pull_resilient(tmp / "merge-b")
            _Shredder(va2).destroy(ref2, authorized=True, reason="smoke")
            _RS2(_NS2(va2, rem2, key2)).push_resilient()
            _RS2(_NS2(vb2, rem2, key2)).pull_resilient(tmp / "merge-b")
            ok = (vb2.stats()["total_items"] == 0
                  and ref2 in vb2.list_tombstones())
            results.append(("PASS" if ok else "FAIL", "合并层", "墓碑跨设备传播",
                            "" if ok else f"items={vb2.stats()['total_items']} "
                                          f"tomb={ref2 in vb2.list_tombstones()}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'合并层':12} {'墓碑跨设备传播':32}")
        except Exception as e:
            results.append(("FAIL", "合并层", "墓碑跨设备传播",
                            f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 合并层       墓碑跨设备传播             {type(e).__name__}: {e}")

        # ---- 门面层：本地只读 Web UI（v0.7.0）----
        try:
            import json as _json
            import urllib.error as _urlerr
            import urllib.request as _urlreq
            from urllib.parse import urlsplit as _urlsplit, parse_qs as _parse_qs
            from dsai.ui_server import UiServer as _Ui

            ui = _Ui(app, port=0, idle_timeout=120)
            ui_url = ui.start(background=True)
            parts = _urlsplit(ui_url)
            ui_base = f"http://{parts.netloc}"
            ui_token = _parse_qs(parts.query)["t"][0]

            def _uget(path, token=None):
                req = _urlreq.Request(ui_base + path)
                if token:
                    req.add_header("X-DSAI-Token", token)
                try:
                    with _urlreq.urlopen(req, timeout=10) as resp:
                        return resp.status, resp.read()
                except _urlerr.HTTPError as exc:
                    return exc.code, exc.read()

            try:
                no_tok = _uget("/api/stats")[0]
                ok_tok, body = _uget("/api/stats", ui_token)
                items_ok = ok_tok == 200 and _json.loads(body)["data"]["total_items"] > 0
                bad_host_req = _urlreq.Request(ui_base + "/api/stats")
                bad_host_req.add_header("X-DSAI-Token", ui_token)
                bad_host_req.add_header("Host", "evil.example")
                try:
                    _urlreq.urlopen(bad_host_req, timeout=10)
                    host_code = 200
                except _urlerr.HTTPError as exc:
                    host_code = exc.code
                write_req = _urlreq.Request(ui_base + "/api/stats", data=b"{}",
                                            method="POST")
                write_req.add_header("X-DSAI-Token", ui_token)
                try:
                    _urlreq.urlopen(write_req, timeout=10)
                    post_code = 200
                except _urlerr.HTTPError as exc:
                    post_code = exc.code

                ok = (no_tok == 401 and items_ok
                      and host_code == 403 and post_code == 404)
                results.append(("PASS" if ok else "FAIL", "门面层", "视图安全边界",
                                "" if ok else f"no_token={no_tok} items={items_ok} "
                                              f"host={host_code} post={post_code}"))
                print(f"[{'PASS' if ok else 'FAIL'}] {'门面层':12} "
                      f"{'视图安全边界':32}")
            finally:
                ui.stop()
        except Exception as e:
            results.append(("FAIL", "门面层", "只读视图安全边界",
                            f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 门面层       只读视图安全边界           {type(e).__name__}: {e}")

        # ---- 提炼层：实体 / 问答 / 回顾（v0.8.0）----
        try:
            from dsai.ai.kg import KnowledgeBase as _KB

            kb = _KB(app.vault)
            stats0 = app.vault.entity_stats()
            if stats0["entities"] == 0:
                kb.extract_missing()
            stats1 = app.vault.entity_stats()
            ok = stats1["entities"] > 0 and stats1["extracted_items"] > 0
            results.append(("PASS" if ok else "FAIL", "提炼层", "实体抽取",
                            "" if ok else str(stats1)))
            print(f"[{'PASS' if ok else 'FAIL'}] {'提炼层':12} {'实体抽取':32} "
                  f"实体 {stats1['entities']} / 关系 {stats1['links']}")

            # 人工纠正必须留痕
            any_ref = list(app.vault.query())[0]["ref"]
            kb.correct(any_ref, add=["冒烟测试员:人"], note="smoke")
            ok = bool(app.vault.list_corrections(limit=3))
            results.append(("PASS" if ok else "FAIL", "提炼层", "纠正留痕", ""))
            print(f"[{'PASS' if ok else 'FAIL'}] {'提炼层':12} {'纠正留痕':32}")

            # 无模型时必须降级为检索，且不生成任何文字
            r = app._cmd_ask(["ask", "身份证", "--no-llm"])
            ok = (r.get("mode") == "retrieval" and r.get("answer") is None
                  and bool(r.get("evidence")))
            results.append(("PASS" if ok else "FAIL", "提炼层", "问答降级不生成",
                            "" if ok else str(r.get("mode"))))
            print(f"[{'PASS' if ok else 'FAIL'}] {'提炼层':12} "
                  f"{'问答降级不生成':32} 证据 {len(r.get('evidence') or [])} 条")

            # 周期回顾可导出
            review_out = tmp / "review-smoke.md"
            rr = app._cmd_review(["review", "--week", "--out", str(review_out)])
            md = review_out.read_text(encoding="utf-8") if review_out.exists() else ""
            ok = rr.get("ok") and md.startswith("# 周期回顾") and "新增条目" in md
            results.append(("PASS" if ok else "FAIL", "提炼层", "周期回顾导出",
                            "" if ok else f"chars={len(md)}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'提炼层':12} "
                  f"{'周期回顾导出':32} {len(md)} 字符")
        except Exception as e:
            results.append(("FAIL", "提炼层", "提炼层整体",
                            f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 提炼层       提炼层整体                 {type(e).__name__}: {e}")

        # ---- 闸门协议层：凭证 / 三端口 / bundle（v0.9.0）----
        try:
            remote_g = tmp / "gate-remote"
            denied_code = None
            try:
                app._cmd_sync(["sync", "push", "--remote", str(remote_g)])
            except Exception as e:
                denied_code = getattr(e, "code", type(e).__name__)
            ok = denied_code == "E_NO_CAP"
            results.append(("PASS" if ok else "FAIL", "闸门层", "无凭证拒绝",
                            "" if ok else str(denied_code)))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} {'无凭证拒绝':32} "
                  f"{'' if ok else denied_code}")

            cap = app.gate.issue_device_cap(app.identity, ttl_hours=1) \
                if hasattr(app.gate, "issue_device_cap") else None
            ok = cap is not None and app.gate.load_device_cap() is not None
            results.append(("PASS" if ok else "FAIL", "闸门层", "设备凭证签发", ""))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} {'设备凭证签发':32}")

            app._cmd_sync(["sync", "push", "--remote", str(remote_g)])
            rows = [r for r in app.gate.entries(20)
                    if r["action"] == "sync_push" and r["decision"] == "allow"]
            ok = bool(rows) and rows[0]["cap_id"] and rows[0]["enforced"]
            results.append(("PASS" if ok else "FAIL", "闸门层", "放行留痕",
                            "" if ok else "no allow row"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} {'放行留痕':32} "
                  f"cap_id={bool(rows and rows[0]['cap_id'])}")

            # 双身份 bundle：A（本机）→ B（临时身份），B 侧入站隔离落库
            from dsai.core.identity import SovereignIdentity as _SID
            from dsai.core.ports import IngressPort as _Ing, InternalPort as _Int
            from dsai.core.udi import UDI as _UDI3
            from dsai.core.vault import DataVault as _V3
            from dsai.trading.bundle import export_bundle as _exp, import_bundle as _imp

            peer = _SID(str(tmp / "peer-ident"))
            peer.register("pw-peer-smoke9")
            src_ref = list(app.vault.query())[0]["ref"]
            src_meta = app.vault.get_meta(src_ref) or {}
            body = app.vault.get(src_ref)[:800]
            bout = tmp / "smoke-bundle"
            view_digest_smoke = "sha256:" + "d" * 64
            _exp(bout, [{"ref8": src_ref[:8], "name": src_meta.get("name") or "x.txt",
                         "mime": "text/plain", "path": "/", "summary": "smoke",
                         "data": body,
                         "view_kind": "record_view",
                         "view_digest": view_digest_smoke,
                         "proof": {"mode": "view", "view_kind": "record_view",
                                   "view_digest": view_digest_smoke,
                                   "pii_masked": 0, "pii_types": [],
                                   "residual_identifiers": 0,
                                   "reversible": False, "risk_level": "medium",
                                   "note": "smoke 受限视图"}}],
                 sender_did=app.identity.did, recipient_did=peer.did,
                 master_key=app.identity.get_master_key(),
                 license_terms={"purpose": "analysis", "no_reshare": True})
            from dsai.trading.bundle import inspect_bundle as _insp
            ok = _insp(bout)["sums_ok"]
            results.append(("PASS" if ok else "FAIL", "闸门层", "bundle 摘要校验", ""))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} {'bundle 摘要校验':32}")

            res = _imp(bout, peer.get_master_key(), peer.did)
            pv = _V3(tmp / "peer-vault", peer.get_master_key())
            pi = _UDI3(pv)
            ing = _Ing(pv, _Int(pi), local_did=peer.did)
            written = ing.accept(res["envelope"], res["payloads"])
            meta_b = pv.get_meta(written[0]["ref"])
            ok = (meta_b["path"].startswith("/ingress/")
                  and meta_b["classification"] == "shared"
                  and meta_b["egress_policy"] == "gated"
                  and pi.read(written[0]["ref"]) == body)
            results.append(("PASS" if ok else "FAIL", "闸门层", "双身份入站隔离",
                            "" if ok else str(meta_b.get("path"))))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} "
                  f"{'双身份入站隔离':32} {meta_b.get('path')}")

            # 入站数据不许再转发：B 自己签一张允许再分发的 lease 也没用
            from dsai.core.egress import EgressGate as _Gate, \
                ACTION_BUNDLE_EXPORT as _BEXP, TARGET_TRADE as _TTR
            b_gate = _Gate(pv, peer.get_master_key())
            reshare = b_gate.judge(_BEXP, ref=written[0]["ref"],
                                   target_type=_TTR, target_id=app.identity.did,
                                   needs_reshare=True)
            ok = reshare["reason_code"] == "E_RESHARE_FORBIDDEN"
            results.append(("PASS" if ok else "FAIL", "闸门层", "入站不许再转发",
                            "" if ok else str(reshare.get("reason_code"))))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} "
                  f"{'入站不许再转发':32} {reshare.get('reason_code')}")

            # 撤销后立刻失效
            app._egress_cap(["revoke", cap.id()])
            revoked_code = None
            try:
                app._cmd_sync(["sync", "push", "--remote", str(remote_g)])
            except Exception as e:
                revoked_code = getattr(e, "code", type(e).__name__)
            ok = revoked_code == "E_CAP_REVOKED"
            results.append(("PASS" if ok else "FAIL", "闸门层", "撤销即失效",
                            "" if ok else str(revoked_code)))
            print(f"[{'PASS' if ok else 'FAIL'}] {'闸门层':12} {'撤销即失效':32} "
                  f"{'' if ok else revoked_code}")
        except Exception as e:
            results.append(("FAIL", "闸门层", "闸门协议整体",
                            f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 闸门层       闸门协议整体               {type(e).__name__}: {e}")

        # ---- 分发层：v1.0 装上之后第一件事就是能自证状态 ----
        try:
            from dsai.core.doctor import Doctor as _Doc
            from dsai.cli_contract import parse_global as _pg
            from dsai.cli import DSAIOS as _App

            # 上一段把设备凭证撤销了；这里重签一张，回到「正常用户」状态再自检，
            # 否则测的是「撤销后该报警」而不是「健康时不该报警」
            app._egress_cap(["issue"])
            rep = _Doc(app.identity, app.vault, app.gate).run()
            ok = rep["status"] == "ok" and rep["summary"]["fail"] == 0
            warn_ids = [c["id"] for c in rep["checks"] if c["level"] == "warn"]
            results.append(("PASS" if ok else "FAIL", "分发层", "自检全绿",
                            "" if ok else f"{rep['summary']} {warn_ids}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'分发层':12} {'自检全绿':32} "
                  f"{rep['status']}")

            # 每一项都必须有结论与建议，不能只有标题
            bad = [c["title"] for c in rep["checks"]
                   if c["level"] in ("warn", "fail") and not c["hint"]]
            ok = not bad
            results.append(("PASS" if ok else "FAIL", "分发层", "建议不缺失",
                            "" if ok else ", ".join(bad)))
            print(f"[{'PASS' if ok else 'FAIL'}] {'分发层':12} {'建议不缺失':32} "
                  f"{'ok' if ok else bad[0]}")

            # 错密码：doctor 必须报结论并退出 1，而不是卡在登录上
            probe = _App(_pg(["doctor"]))
            import os as _os
            _os.environ["DSAI_PASSWORD"] = "definitely-not-it-1"
            code = probe._run_doctor_early(
                __import__("dsai.core.identity", fromlist=["SovereignIdentity"])
                .SovereignIdentity(str(app.identity.data_dir)))
            ok = code == 1
            results.append(("PASS" if ok else "FAIL", "分发层", "错密码可诊断",
                            "" if ok else f"exit={code}"))
            print(f"[{'PASS' if ok else 'FAIL'}] {'分发层':12} "
                  f"{'错密码可诊断':32} exit={code}")

            # 密文缺失必须报 fail，而不是「看起来正常」
            ref0 = list(app.vault.query())[0]["ref"]
            cipher = app.vault.raw_dir / ref0[:2] / ref0[2:]
            keep = cipher.read_bytes()
            cipher.unlink()
            rep2 = _Doc(app.identity, app.vault, app.gate).run()
            cipher.write_bytes(keep)          # 立刻复原，别把后面的检查带坏
            ok = rep2["status"] == "fail" and any(
                c["id"] == "ciphertext.missing" and c["level"] == "fail"
                for c in rep2["checks"])
            results.append(("PASS" if ok else "FAIL", "分发层", "损坏可发现",
                            "" if ok else str(rep2["summary"])))
            print(f"[{'PASS' if ok else 'FAIL'}] {'分发层':12} "
                  f"{'损坏可发现':32} {rep2['status']}")
        except Exception as e:
            results.append(("FAIL", "分发层", "自检整体",
                            f"{type(e).__name__}: {e}"))
            print(f"[FAIL] 分发层       自检整体                 "
                  f"{type(e).__name__}: {e}")

        # ---- 汇总 ----
        print("\n" + "=" * 90)
        total = len(results)
        passed = sum(1 for r in results if r[0] == "PASS")
        failed = total - passed
        print(f"冒烟结果：{passed}/{total} PASS，{failed} FAIL")
        if failed:
            print("\n失败项：")
            for row in results:
                status, phase, label = row[0], row[1], row[2]
                detail = row[3] if len(row) > 3 else ""
                if status == "FAIL":
                    print(f"  - [{phase}] {label}: {detail}")
        print("=" * 90)
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
