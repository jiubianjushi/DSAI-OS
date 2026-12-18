#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 命令行入口
"""

import io
import json
import os
import sys
import getpass
from contextlib import redirect_stdout
from pathlib import Path
from datetime import datetime, timezone, timedelta

from dsai.cli_contract import (
    CliError,
    GlobalOptions,
    auth_error,
    emit_json,
    json_envelope_error,
    json_envelope_ok,
    not_found,
    parse_global,
    partial_error,
    policy_denied,
    usage_error,
)

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault, now_ts
from dsai.core.udi import UDI, UDIPacket
from dsai.core.acl import LocalACL
from dsai.core.security_assess import SecurityAssessor
from dsai.core.shamir import (
    split_secret,
    recover_secret,
    share_to_file,
    share_from_file,
)
from dsai.core.qrshare import share_to_qr_png, share_to_qr_svg
from dsai.core.sync import NetworkSync, FilesystemRemoteStore
from dsai.core.sync_recovery import ResilientSync
from dsai.core.self_heal import SelfHealEngine
from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)
from dsai.trading.lease import (
    LeaseManager,
    PURPOSES,
    CHANNELS,
    CHANNEL_ONLINE,
    CHANNEL_OFFLINE,
    validate_terms,
    lease_view,
    lease_channel,
    lease_purpose,
    lease_necessity,
    necessity_digest,
)
from dsai.trading.anonymize import Anonymizer
from dsai.trading.pricing import PricingAssistant
from dsai.trading.compliance import ComplianceReviewer
from dsai.trading.disclosure import view_digest
from dsai.trading.audit import AUDIT_LEASE, record_event
from dsai.trading.market import (
    Listing,
    Order,
    Match,
    MarketPlatform,
    STATUS_OPEN,
)
from dsai.trading.federated import (
    LinearModel,
    FedClient,
    FedServer,
    DisclosureThresholdError,
    FederationClient,
    FederationRequestError,
    FederationService,
    FederationServer,
    FederationUnreachable,
)
from dsai.trading.broker import TradeBroker
from dsai.extinction import (
    LifecycleStage,
    Shredder,
    ColdArchive,
    Oblivion,
    STAGE_COLD,
)
from dsai.ai.llm import LocalLLM
from dsai.ai.embedding import LocalEmbedder
from dsai.ai.model_store import ModelStore
from dsai.ai.insights import DeepAnalyzer
from dsai.core import vpath
from dsai.core import audio
from dsai.core.importer import BulkImporter, infer_mime
from dsai.core.egress import (
    EgressGate,
    POLICIES,
    POLICY_GATED,
    POLICY_NEVER,
    POLICY_OPEN,
    POLICY_RANK,
    ACTION_EXPORT,
    ACTION_MODEL_UPDATE,
    ACTION_SYNC_PUSH,
    ACTION_BUNDLE_EXPORT,
    TARGET_HUMAN,
    TARGET_MODEL,
    TARGET_STORAGE,
    TARGET_TRADE,
    default_policy,
    floor_policy,
    normalize_policy,
    tighten,
)


def _created_within(created: str, days: int) -> bool:
    """``created`` 是否在最近 ``days`` 天内。

    时间戳是 SQLite 的 ``YYYY-MM-DD HH:MM:SS``（UTC），解析失败时按
    「不在窗口内」处理——宁可少显示，也不把无法判定的条目混进时间窗。
    """
    if not created:
        return False
    try:
        ts = datetime.strptime(created[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return ts >= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


def _lease_guard(broker):
    """归档守卫（交易中互斥）：该 ref 有活跃授权凭证则禁止归档。

    与 ``LifecycleStage`` / ``ColdArchive`` 的 guards 机制一致，
    ``guard(ref) -> (allowed, reason)``。
    """
    lm = broker.lease_manager

    def guard(ref):
        active = [rec for rec in lm.list_active() if rec.get("res") == ref]
        if active:
            return False, f"存在 {len(active)} 张活跃授权凭证，禁止归档（请先撤销）"
        return True, ""

    return guard


_KIND_LABELS = {"person": "人", "org": "组织", "money": "金额", "date": "日期"}


def kind_label(value: str, reverse: bool = False) -> str:
    """实体类别的中英互转；两向都不认识的返回空串（调用方自己判空）。"""
    if not value:
        return ""
    v = value.strip()
    if reverse:
        for code, label in _KIND_LABELS.items():
            if v in (code, label):
                return code
        return ""
    return _KIND_LABELS.get(v, v)


class DSAIOS:
    """数据主权 AI 操作系统 — 成长期"""

    def __init__(self, opts: GlobalOptions = None):
        self.opts = opts or GlobalOptions()
        self.identity = None
        self.vault = None
        self.udi = None
        self.acl = None
        self.revocations = None
        self.usage = None
        self.verifier = None
        self.security = None
        self.ai = LocalLLM()
        self.embedder = LocalEmbedder()
        self._prompt = "dsai> "
        self._egress = None
        self._egress_note_shown = False
        # 提炼层（v0.8.0）：实体库按需构造，没有 ask/entity 命令就不付这份成本
        self._kb = None
        # 非交互执行时收集的结构化结果（多数命令返回 None，由文本兜底）
        self._banner_stream = sys.stdout if not self.opts.command else sys.stderr
        # 当前档案 slug（多档案 v3 P1）；默认档案也要显式记下来，避免各处再猜
        self._profile_slug = None

    @property
    def gate(self):
        """出站闸门（懒建）。

        与当前 ``vault`` 绑死：``sync pull`` 会整库换成新的 ``DataVault``，
        闸门如果还攥着旧库，就会拿着旧的 db_path 写审计、按旧策略放行。
        所以这里比对 ``vault is`` 而不是只在首次创建。
        """
        if self.vault is None or self.identity is None:
            raise auth_error("请先登录")
        if self._egress is None or self._egress.vault is not self.vault:
            self._egress = EgressGate(
                self.vault,
                self.identity.get_master_key(),
                offline=self.opts.offline,
            )
        return self._egress

    def _deny(self, decision, action, target=""):
        """把闸门的拒绝判定转成 CLI 错误（退出码 6，不假装成功）。"""
        msg = decision.get("polreason") or f"{action} 被出站策略拒绝"
        if target:
            msg = f"{msg}（目标: {target}）"
        code = decision.get("reason_code") or "E_POLICY_NEVER"
        if code == "E_RESHARE_FORBIDDEN":
            # 这一条的解法跟凭证无关，给它发「去签凭证」的提示只会把人带偏。
            hint = ("no-reshare 是数据侧限制：要么向来源方要一份允许再分发的交付，"
                    "要么 `get` 出来重新 `put`（等于认领，标签消失）")
        elif code in ("E_NO_CAP", "E_CAP_INVALID", "E_CAP_EXPIRED",
                      "E_CAP_REVOKED", "E_USES_EXCEEDED", "E_CAP_SCOPE"):
            hint = ("用 `dsai egress cap issue` 签发设备凭证，或 `dsai trade lease` "
                    "给对方签发一张 lease；`dsai egress cap list` 查看现有凭证")
        else:
            hint = "egress policy 查看/调整档位；never 档需先改为 gated 才能放行"
        return policy_denied(msg, code=code, hint=hint)

    def _egress_guard(self, action, ref: str = "", target_type: str = TARGET_HUMAN,
                      purpose: str = "", policy: str = None,
                      target_id: str = "", cap=None,
                      needs_reshare: bool = False) -> dict:
        """判定；拒绝即抛 ``E_POLICY_*``（退出码 6），并留一条 deny 记录。"""
        d = self.gate.judge(action, ref=ref, policy=policy,
                            target_type=target_type, purpose=purpose,
                            target_id=target_id, cap=cap,
                            needs_reshare=needs_reshare)
        if not d["allowed"]:
            self.gate.record(action, d, ref=ref, target_type=target_type,
                             target_id=target_id,
                             purpose=purpose, result="denied")
            raise self._deny(d, action, target=target_id)
        # 「gated 放行但没凭证」这件事必须让人看见，不能只藏在日志里。
        # 交互时提示一次即可；JSON 模式下这条信息在返回结构和日志里。
        if d.get("note") and not self.non_interactive and not self._egress_note_shown:
            self._egress_note_shown = True
            print(f"ℹ️  {d['note']}")
        return d

    def _egress_done(self, action, decision, ref: str = "", target_id: str = "",
                     target_type: str = TARGET_HUMAN, purpose: str = "",
                     size: int = 0, result: str = "ok") -> None:
        self.gate.record(action, decision, ref=ref, target_id=target_id,
                         target_type=target_type, purpose=purpose,
                         size=size, result=result)

    # ---- 非交互支持 ----
    @property
    def json_mode(self):
        return self.opts.json

    @property
    def non_interactive(self):
        return bool(self.opts.command)

    def _get_password(self, prompt: str):
        """统一密码来源，非交互优先。

        优先级：``DSAI_PASSWORD`` → ``--password-stdin`` → 管道 stdin → 交互提示。

        stdin 不是终端时**绝不**走交互读密码：``_read_password`` 在 Windows 上
        用 msvcrt 直读控制台，管道场景下会无限阻塞（CI 里表现为卡死到超时）。
        读不到密码就明确失败，比挂住强。
        """
        env_pw = self.opts.password_from_env
        if env_pw:
            return env_pw
        if self.opts.password_stdin:
            line = sys.stdin.readline()
            if line:
                return line.rstrip("\r\n")
            raise auth_error(
                "--password-stdin 已启用但 stdin 未提供内容",
                hint="用法: echo '密码' | dsai get --password-stdin <引用>",
            )
        if self.opts.no_prompt:
            raise auth_error(
                "无法获取主密码（已指定 --no-prompt）",
                hint="改用 --password-stdin 或环境变量 DSAI_PASSWORD",
            )
        try:
            is_tty = sys.stdin.isatty()
        except (AttributeError, ValueError):
            is_tty = False
        if not is_tty:
            raise auth_error(
                "stdin 不是终端，无法交互询问主密码",
                hint="改用 --password-stdin 或环境变量 DSAI_PASSWORD",
            )
        return _read_password(prompt)


    def _refresh_ai(self):
        """按当前 vault 条目数刷新 AI 能力阶梯（决策 #1：随数据量自动解锁）。"""
        if self.vault is None:
            return
        self.ai.refresh(self.vault.stats()["total_items"])

    def _open_identity(self):
        """按档案解析数据目录并构造身份。

        ``--profile`` 显式给出的必须有档案，**不自动注册**——否则一个拼错的
        档案名会在磁盘上静默新建一个空库，用户会以为自己的数据丢了。
        不带 ``--profile`` 时沿用登记表里的当前档案，首次使用仍是默认档案。
        """
        from dsai.core import profile as profile_mod

        slug = self.opts.profile
        if slug:
            path = profile_mod.resolve(slug)
            if not (path / ".keys" / "identity.json").exists():
                raise CliError(
                    f"档案不存在: {slug}",
                    code="E_NOT_FOUND",
                    hint="`dsai profile list` 查看现有档案，"
                         "`dsai profile new <名字>` 新建",
                )
        else:
            profile_mod.ensure_default()
            slug = profile_mod.current()
            path = profile_mod.resolve(slug)
        self._profile_slug = slug
        return SovereignIdentity(str(path))

    def _print_banner(self):
        # 非交互执行时 banner 走 stderr：stdout 必须只留命令结果，否则
        # `dsai --json ls | jq` 直接被装饰字符打断。
        out = self._banner_stream
        from dsai import __version__
        print("=" * 50, file=out)
        print(f"  DSAI-OS 成熟期 v{__version__}", file=out)
        print("  数据主权 · AI原生 · 渐进生长", file=out)
        print("=" * 50, file=out)

    def start(self):
        """交互模式启动：banner + 注册/登录 + REPL。"""
        self._print_banner()

        try:
            id_sys = self._open_identity()
            if not (id_sys.keys_dir / "identity.json").exists():
                self._register(id_sys)
            else:
                self._login(id_sys)
        except CliError as e:
            # 交互入口也可能因为 stdin 不是终端而拿不到密码（如 `dsai < x`）
            print(f"❌ {e.message}", file=sys.stderr)
            if e.hint:
                print(f"   {e.hint}", file=sys.stderr)
            sys.exit(e.exit_code)

        self._repl()

    def run(self, opts: GlobalOptions):
        """非交互模式：解锁后执行一条命令，返回进程退出码。

        与 ``start()`` 共用同一份 ``_dispatch``——两条路径解析器不同就会
        漂移，这是路线图 §5.2 的硬约束。
        """
        self._print_banner()

        cmd0 = (opts.command or [""])[0].lower() \
            if opts.command else ""

        # profile 是档案体系的元操作：它管理的是「用哪个库」，所以必须在
        # 「打开某个库」之前就能跑。否则换库要先登录旧库，顺序整个反了。
        if cmd0 == "profile":
            return self._run_profile_early(opts.command)

        try:
            id_sys = self._open_identity()
        except CliError as e:
            return self._emit_error(e)

        # doctor 是**唯一**允许在解锁之前跑的命令：装在陌生机器上、密码忘了、
        # 密钥文件坏了——恰恰是最需要诊断的时候。走正常流程会先卡在登录上，
        # 于是「解不开」这件事永远不会有第二个人看见。
        if cmd0 == "doctor":
            return self._run_doctor_early(id_sys)

        try:
            if not (id_sys.keys_dir / "identity.json").exists():
                self._register(id_sys, non_interactive=True)
            else:
                self._login(id_sys, non_interactive=True)
        except CliError as e:
            return self._emit_error(e)

        data = None
        try:
            data = self._dispatch(opts.command, capture=self.json_mode)
        except CliError as e:
            return self._emit_error(e)
        except BrokenPipeError:
            return 0
        except KeyboardInterrupt:
            return 130
        except Exception as e:
            return self._emit_error(CliError(str(e)))

        if self.json_mode:
            emit_json(json_envelope_ok(data))
        return 0

    def _early_out(self, data, lines):
        """解锁前命令的输出（profile 子命令用）。"""
        if self.json_mode:
            emit_json(json_envelope_ok(data))
        else:
            for line in lines:
                print(line)
        return 0

    def _run_profile_early(self, cmd):
        """档案管理。不登录任何库，因为在「管理哪个库」这件事上登录是鸡生蛋。

        删除档案的顺序是硬约束：**先逐条销毁条目，再删目录**。反过来会留下
        「目录没了、密文还在」的孤儿数据——那比不删更糟，因为用户已经认为它没了。
        """
        from dsai.core import profile as P
        from dsai.core.identity import SovereignIdentity as _Identity

        sub = (cmd[1] if len(cmd) > 1 else "list").lower()
        positional = [a for a in cmd[2:] if not a.startswith("-")]

        try:
            if sub in ("", "list", "ls"):
                reg = P.ensure_default()
                data = {"current": P.current(), "profiles": P.list_all()}
                lines = [f"档案 {len(data['profiles'])} 个（当前: {data['current']}）", ""]
                for item in data["profiles"]:
                    mark = "●" if item["is_current"] else " "
                    did = f"DID…{item['did8']}" if item["did8"] else "未初始化"
                    lines.append(f" {mark} {item['slug']:<14} {did:<18} {item['path']}")
                lines.append("")
                lines.append("用法: dsai profile new <名字> | switch <名字> | "
                             "rename <旧> <新> | remove <名字>")
                return self._early_out(data, lines)

            if sub == "current":
                cur = P.current()
                return self._early_out({"current": cur}, [cur])

            if sub == "new":
                if not positional:
                    raise P.ProfileError("用法: dsai profile new <名字>")
                slug = positional[0]
                path = P.create(slug)
                ident = _Identity(str(path))
                password = self._get_password(f"为档案 {slug} 设置主密码: ")
                result = ident.register(password)
                P.backfill_did(slug, result["did"])
                data = {"slug": slug, "path": str(path), "did": result["did"]}
                return self._early_out(data, [
                    f"✅ 已创建档案 {slug}",
                    f"   DID : {result['did']}",
                    f"   目录: {path}",
                    f"   切换: dsai profile switch {slug}",
                    f"   ⚠️  备份 {path}/.keys/identity.json —— 丢了就解不开",
                ])

            if sub == "switch":
                if not positional:
                    raise P.ProfileError("用法: dsai profile switch <名字>")
                slug = positional[0]
                P.set_current(slug)
                return self._early_out({"current": slug}, [
                    f"✅ 当前档案 → {slug}",
                    "   下次启动生效；切换档案必须重新解锁（不缓存主密钥）",
                ])

            if sub == "rename":
                if len(positional) < 2:
                    raise P.ProfileError("用法: dsai profile rename <旧名> <新名>")
                old, new = positional[0], positional[1]
                path = P.rename(old, new)
                return self._early_out(
                    {"old": old, "new": new, "path": str(path)},
                    [f"✅ {old} → {new}", f"   目录: {path}"],
                )

            if sub == "remove":
                if not positional:
                    raise P.ProfileError("用法: dsai profile remove <名字> --yes")
                slug = positional[0]
                if "--yes" not in cmd:
                    raise P.ProfileError(
                        "删除档案不可逆，需要 --yes",
                        hint="先确认里面没有要留的数据：dsai --profile "
                             f"{slug} ls /",
                    )
                path = P.resolve(slug)
                ident = _Identity(str(path))
                destroyed, mode = 0, "force"
                if "--force" not in cmd:
                    password = self._get_password(
                        f"输入档案 {slug} 的主密码（销毁其中数据）: "
                    )
                    if not ident.unlock(password):
                        raise P.ProfileError(
                            "密码不正确，档案未删除",
                            hint="密码丢失时用 `--force` 直接覆写删除"
                                 "（数据本来也解不开，但不会留下墓碑）",
                        )
                    vault = DataVault(ident.data_dir, ident.get_master_key())
                    refs = [it["ref"] for it in vault.items_under("/")]
                    for ref in refs:
                        try:
                            vault.delete(ref)
                        except Exception:
                            pass
                    destroyed, mode = len(refs), "destroyed"
                result = P.destroy(slug)
                data = {"slug": slug, "items_destroyed": destroyed, "mode": mode,
                        "files_overwritten": result["files_overwritten"]}
                return self._early_out(data, [
                    f"✅ 已删除档案 {slug}（{destroyed} 条数据已密码学销毁）",
                    f"   覆写文件 {result['files_overwritten']} 个",
                ])

            raise P.ProfileError(
                f"未知子命令: {sub}",
                hint="可用: list | current | new | switch | rename | remove",
            )
        except P.ProfileError as exc:
            return self._emit_error(
                CliError(exc.message, code="E_USAGE", hint=exc.hint)
            )

    def _run_doctor_early(self, id_sys):
        """未解锁也能跑的 doctor：拿到密码就顺便检查内容层，拿不到就只查环境。

        **不提示、不重试、不注册**。doctor 不该改变用户的机器状态，也不该
        因为密码错就打乱脚本——错密码本身就是要报出来的诊断结论。
        """
        from dsai.core.doctor import Doctor

        has_id = (id_sys.keys_dir / "identity.json").exists()
        vault = gate = None
        unlock_level, unlock_detail, unlock_hint = ("skip", "尚未初始化，未尝试解锁", "")
        if has_id:
            password = None
            try:
                if self.opts.password_from_env:
                    password = self.opts.password_from_env
                elif self.opts.password_stdin:
                    password = (sys.stdin.readline() or "").rstrip("\r\n") or None
            except Exception:
                password = None
            if password:
                if id_sys.unlock(password):
                    self.identity = id_sys
                    self.vault = DataVault(id_sys.data_dir, id_sys.get_master_key())
                    self.acl = LocalACL(id_sys.data_dir / ".meta" / "acl.json",
                                        id_sys.did)
                    vault = self.vault
                    gate = self._egress_gate_or_none()
                    unlock_level, unlock_detail = "ok", "主密码正确，内容层已展开"
                else:
                    unlock_level = "fail"
                    unlock_detail = "主密码无法解开 identity.json"
                    unlock_hint = ("密码错，或 .keys/identity.json 与数据不同源。"
                                   "先用备份的 identity.json 覆盖，再确认密码")
            else:
                unlock_level = "warn"
                unlock_detail = "未提供主密码（只做了环境层检查）"
                unlock_hint = ("设 DSAI_PASSWORD 或用 `--password-stdin` 可一并检查"
                               "索引与密文；交互模式直接 `dsai` 登录后跑 doctor")

        report = Doctor(id_sys, vault, gate).run()
        report["checks"].insert(0, {
            "id": "unlock", "level": unlock_level, "title": "解锁",
            "detail": unlock_detail, "hint": unlock_hint,
        })
        for k in (unlock_level,):
            report["summary"][k] = report["summary"].get(k, 0) + 1
        if report["status"] != "fail" and unlock_level == "fail":
            report["status"] = "fail"
        elif report["status"] == "ok" and unlock_level == "warn":
            report["status"] = "warn"

        _render_doctor(report, as_json=self.json_mode)
        if self.json_mode:
            emit_json(json_envelope_ok(report))
        if report["status"] == "fail":
            return 1
        return 5 if report["status"] == "warn" else 0

    def _emit_error(self, err: CliError):
        if self.json_mode:
            emit_json(json_envelope_error(err))
        else:
            print(f"❌ {err.message}", file=sys.stderr)
            if err.hint:
                print(f"   {err.hint}", file=sys.stderr)
        return err.exit_code

    def _register(self, id_sys: SovereignIdentity, non_interactive: bool = False):
        """引导注册"""
        out = sys.stderr if non_interactive else sys.stdout
        print("\n🌱 欢迎！创建你的数据主权账号", file=out)

        if non_interactive:
            # 自动化场景无法确认二次输入，密码来源即最终答案
            password = self._get_password("设置主密码: ")
            confirm = password
            hint = ""
        else:
            password = _read_password("设置主密码: ")
            confirm = _read_password("确认密码: ")
            if password != confirm:
                print("❌ 密码不匹配")
                sys.exit(1)
            hint = input("密码提示（可选）: ")

        if len(password) < 8:
            msg = "密码至少 8 位"
            if non_interactive:
                raise auth_error(msg)
            print(f"❌ {msg}")
            sys.exit(1)

        result = id_sys.register(password, hint)
        print("\n✅ 账号创建成功！", file=out)
        print(f"   DID: {result['did']}", file=out)
        print(f"   数据目录: {result['data_dir']}", file=out)
        print(f"\n⚠️  重要：请备份 {result['data_dir']}/.keys/identity.json", file=out)
        print("   这是恢复账号的唯一凭证！", file=out)

        self._unlock(id_sys, password)

    def _login(self, id_sys: SovereignIdentity, non_interactive: bool = False):
        """登录"""
        out = sys.stderr if non_interactive else sys.stdout
        print("\n🔐 解锁你的数据保险箱", file=out)

        # 非交互只试一次：脚本里重试三次等于把密码错误拖成 3 倍等待
        attempts = 1 if non_interactive else 3

        for attempt in range(attempts):
            password = self._get_password("主密码: ")

            if id_sys.unlock(password):
                print(f"✅ 欢迎回来！{id_sys.did[:20]}...", file=out)
                self.identity = id_sys
                self.vault = DataVault(id_sys.data_dir, id_sys._master_key)
                self.acl = LocalACL(id_sys.data_dir / ".meta" / "acl.json", id_sys.did)
                self.revocations = RevocationRegistry(
                    id_sys.data_dir / ".meta" / "revocations.json"
                )
                self.usage = UsageTracker(id_sys.data_dir / ".meta" / "usage.json")
                self.verifier = CredentialVerifier(
                    revocation_registry=self.revocations,
                    usage_tracker=self.usage,
                )
                self.security = SecurityAssessor(self.vault)
                self.udi = UDI(self.vault, acl=self.acl, embedder=self.embedder)
                self._refresh_ai()
                return
            else:
                print(f"❌ 密码错误（还剩 {attempts - 1 - attempt} 次）", file=out)

        print("🔒 账号已锁定", file=out)
        if non_interactive:
            raise auth_error("主密码错误，解锁失败")
        sys.exit(1)


    def _unlock(self, id_sys, password):
        """解锁并初始化"""
        id_sys.unlock(password)
        self.identity = id_sys
        self.vault = DataVault(id_sys.data_dir, id_sys._master_key)
        self.acl = LocalACL(id_sys.data_dir / ".meta" / "acl.json", id_sys.did)
        self.revocations = RevocationRegistry(
            id_sys.data_dir / ".meta" / "revocations.json"
        )
        self.usage = UsageTracker(id_sys.data_dir / ".meta" / "usage.json")
        self.verifier = CredentialVerifier(
            revocation_registry=self.revocations,
            usage_tracker=self.usage,
        )
        self.security = SecurityAssessor(self.vault)
        self.udi = UDI(self.vault, acl=self.acl, embedder=self.embedder)
        self._refresh_ai()

    def _repl(self):
        """交互式命令行"""
        print("\n输入 'help' 查看命令")

        while True:
            try:
                cmd = input(self._prompt).strip().split()
                if not cmd:
                    continue

                action = cmd[0].lower()
                if action in ("quit", "exit"):
                    print("👋 再见！你的数据已安全锁定")
                    break

                self._dispatch(cmd)

            except KeyboardInterrupt:
                print("\n使用 'quit' 退出")
            except CliError as e:
                print(f"错误: {e.message}")
                if e.hint:
                    print(f"  {e.hint}")
            except Exception as e:
                print(f"错误: {e}")

    def _dispatch(self, cmd, capture: bool = False):
        """执行一条命令，返回可结构化输出的数据（可为 None）。

        REPL 与一次性执行**共用**这一个入口（路线图 §5.2 硬约束）：两条路径
        各自解析一次，行为迟早漂移。命令实现仍 ``print`` 面向人看的文本，
        非交互 ``--json`` 时用 ``capture`` 把这些文本收走，只输出返回值。
        """
        if not cmd:
            return None
        if capture:
            buf = io.StringIO()
            with redirect_stdout(buf):
                data = self._route(cmd)
            if data is None:
                # 尚未返回结构体的命令：文本兜底，保证 JSON 里至少有内容
                return {"text": buf.getvalue()}
            return data
        return self._route(cmd)

    def _route(self, cmd):
        """命令路由。所有分支统一 ``return``，便于产出结构化结果。"""
        action = cmd[0].lower()

        if action == "help":
            self._show_help()
            return None
        elif action == "put":
            return self._cmd_put(cmd)
        elif action == "import":
            return self._cmd_import(cmd)
        elif action == "get":
            return self._cmd_get(cmd)
        elif action == "ls":
            return self._cmd_list(cmd)
        elif action == "mkdir":
            return self._cmd_mkdir(cmd)
        elif action == "mv":
            return self._cmd_mv(cmd)
        elif action == "paths":
            return self._cmd_paths(cmd)
        elif action == "rm":
            return self._cmd_delete(cmd)
        elif action == "stats":
            return self._cmd_stats()
        elif action == "search":
            return self._cmd_search(cmd)
        elif action == "classify":
            return self._cmd_classify(cmd)
        elif action == "audit":
            return self._cmd_audit(cmd)
        elif action == "monitor":
            return self._cmd_monitor()
        elif action == "sec":
            return self._cmd_sec(cmd)
        elif action == "dedup":
            return self._cmd_dedup()
        elif action == "summarize":
            return self._cmd_summarize(cmd)
        elif action == "inspect":
            return self._cmd_inspect(cmd)
        elif action == "preview":
            return self._cmd_preview(cmd)
        elif action == "timeline":
            return self._cmd_timeline(cmd)
        elif action == "ui":
            return self._cmd_ui(cmd)
        elif action == "settings":
            return self._cmd_settings(cmd)
        elif action == "session":
            return self._cmd_session(cmd)
        elif action == "chat":
            return self._cmd_chat(cmd)
        elif action == "archive":
            return self._cmd_archive(cmd)
        elif action == "mask":
            return self._cmd_mask(cmd)
        elif action == "acl":
            return self._cmd_acl(cmd)
        elif action == "cap":
            return self._cmd_cap(cmd)
        elif action == "key":
            return self._cmd_key(cmd)
        elif action == "sync":
            return self._cmd_sync(cmd)
        elif action == "model":
            return self._cmd_model(cmd)
        elif action == "llm":
            return self._cmd_llm(cmd)
        elif action == "analyze":
            return self._cmd_analyze()
        elif action == "insights":
            return self._cmd_insights()
        elif action == "ask":
            return self._cmd_ask(cmd)
        elif action == "entity":
            return self._cmd_entity(cmd)
        elif action == "review":
            return self._cmd_review(cmd)
        elif action == "export":
            return self._cmd_export(cmd)
        elif action == "egress":
            return self._cmd_egress(cmd)
        elif action == "heal":
            return self._cmd_heal(cmd)
        elif action == "trade":
            return self._cmd_trade(cmd)
        elif action == "oblivion":
            return self._cmd_oblivion(cmd)
        elif action == "debug":
            return self._cmd_debug(cmd)
        elif action == "doctor":
            return self._cmd_doctor(cmd)
        elif action in ("quit", "exit"):
            return {"action": "quit"}

        msg = f"未知命令: {action}"
        if self.non_interactive:
            # 脚本里拼错命令必须立刻非零退出，不能打一行字后仍返回成功
            raise usage_error(msg, hint="运行 dsai --help 查看全部命令")
        print(msg)
        return None


    def _show_help(self):
        print("""
命令：
  put <file> [schema] [--path 目录] [--name 名称] [--mask]
                          存入单个文件（保留文件名/类型/所在目录，--mask 存脱敏副本）
  import <路径> [--into 目录] [--flat] [--include-hidden] [--yes]
                          批量递归导入（指纹去重，默认先出预览再确认）
  get <引用> [--out 路径]   读取数据（--out 落盘并恢复原名与扩展名）
  ls [目录|类型] [--sensitive]
                          列出数据（/ 开头为目录视图；裸词按类型过滤）
  mkdir <目录>             创建虚拟目录（自动建祖先）
  mv <引用|目录> <目标>     移动/改名（目标是已存在目录则搬入，否则末段视为新名）
  paths                    列出全部虚拟目录
  rm <引用>               删除数据
  search <关键词> [--limit N]  搜索（按标签/分类；--limit 截断条数）
  classify <文本>          AI分类测试
  summarize <引用>         查看某条数据的摘要
  inspect <引用>           单条完整元数据（含可预览性与审计足迹）
  preview <引用> [--bytes N]  查看文本内容（本机预览，仅文本类，有长度上限）
  timeline [--limit N] [--days N]  按入库日期分组的时间线
  ui [--port 0] [--token auto] [--idle 30] [--no-browser]
                          本地只读 Web UI（仅 127.0.0.1，一次性 token，空闲自动退出）
  mask <引用> [输出路径]    脱敏导出（身份证/手机号/银行卡等打码）
  audit [条数]             查看访问审计日志
  monitor                  数据监控报告（规模/访问/敏感/重复）
  sec write/daily/weekly   安全评估（写入时/每日异常/每周报告）
  dedup                    检测疑似重复数据
  acl grant/revoke/list/check  权限分级管理（谁可读/可写）
  cap issue/verify/revoke      授权凭证（签发/校验/撤销，共享不失去主权）
  key split/recover            主密钥分片（2/3 门限，口令保护，文件+二维码）
  sync push/pull/status        网络双活（密文托管，合并同步：rev/墓碑判胜负，先 pull 再 push）
  sync conflicts/gc            并发元数据冲突副本 / 清理已墓碑的本地密文
  heal check/run/log/rollback  自愈（一致性自检/规则化自主执行/留痕/回滚）
  trade price/review/lease/anonymize/revoke/leases  交易（价值评估/合规审查/授权/披露/撤销）
  oblivion scan/mark/destroy/tombstones  消亡（冷数据识别/不可逆销毁/删除审计，遗忘权）
  model update/status/list   本地模型管理（随版本更新下发，随数据量解锁）
  model export <名称...> --out <zip|目录> [--force]   打离线包（不出站）
  model import <zip|目录> [--force]                  导离线包（sha256 校验后安装）
  llm status                   本地 LLM 能力阶梯状态（随数据量自动解锁）
  analyze                      深度分析（跨条目关联，可解释报告，含血缘）
  insights                     个性化洞察（主动建议，可回源）
  ask <问题> [--top-k N] [--no-llm]
                          知识库问答（语义+实体+关键词混合召回；无模型时只检索）
  entity extract [--all] [--ref <引用>] [--dry-run]
                          抽取实体（组织/金额/日期/人名强模式）
  entity list|show|related|graph|correct|corrections
                          实体列表 / 全貌 / 关联 / 关系图 / 人工纠正 / 纠正记录
  review [--week|--month|--quarter] [--days N] [--out 路径.md]
                          周期回顾（增量摘要，可导出 Markdown）
  stats                    数据统计
  export <引用> [路径]      单条导出（有原名则恢复原名）
  export --tree <目录> [--from /子目录]   按虚拟目录还原真实目录树
  export --flat <目录>      全部平铺导出
  egress policy [引用] [open|gated|never]  查看/调整出站策略（never 档不上传不导出）
  egress log [条数]        出站审计（ref 只存摘要，不含明文）
  archive <url> [--path <目录>] [--name <文件名>] [--policy open|gated|never]
                          网页归档（抓正文存为加密条目，非 oblivion 冷归档）
                           只允许公网 http/https；内网/本机/元数据端点一律拒绝
                           需先开启互联开关：settings set interconnect.archive_enabled=true
  settings list|get <键>|set key=value   设置（安全/互联两档需主密码）
  session list|new [标题]|show <路径>      AI 会话（会话就是加密条目）
  chat <会话路径> <消息> [--rules]         与本地模型对话（零出站；无模型时规则模式）
  debug --system-info     系统信息
  doctor [--json]          自检（运行环境/数据目录/身份/索引/密文/凭证/远端/模型/备份）
                           只读；未解锁也能跑（密码错时正好用它看结论）
  help                     显示帮助
  quit                     退出

非交互用法（脚本/自动化）：
  dsai <命令> [参数...]        执行一次后退出，退出码见下
  --json                      输出 {"ok":bool,"data":...}，stdout 只含 JSON
  --password-stdin            从 stdin 读主密码
  --no-prompt                 禁止交互提示（缺失即失败）
  --yes                       跳过二次确认（rm 等不可逆动作）
  --offline                   禁止联网出站（sync push / model update 被拒）
  DSAI_PASSWORD               环境变量主密码（同机进程可读，仅限本机自动化）

退出码：0 成功  1 通用错误  2 参数错误  3 数据不存在  4 认证失败  5 部分成功
        6 策略拒绝（never 档 / --offline / 缺凭证或凭证失效 / 域名不在白名单）
        """)

    def _cmd_put(self, cmd):
        """存入数据"""
        positionals = self._positionals(
            cmd, valued_flags=("--path", "--name", "--policy"))
        if not positionals:
            raise usage_error("用法: put <文件路径> [模式] [--mask] [--path <目录>]")

        file_path = Path(positionals[0])
        if not file_path.exists():
            raise not_found(f"文件不存在: {file_path}")

        schema = positionals[1] if len(positionals) > 1 else "file"
        want_mask = "--mask" in cmd
        target_dir = self._flag_value(cmd, "--path") or "/"
        try:
            target_dir = vpath.normalize(target_dir)
        except vpath.PathError as exc:
            raise usage_error(str(exc))
        with open(file_path, "rb") as f:
            data = f.read()

        # 文件名与类型是 v0.6.0 起必须记住的：没有它们，列表认不出、
        # 导出还原不了、目录也组织不起来。
        doc_name = self._flag_value(cmd, "--name") or file_path.name
        mime = infer_mime(doc_name)

        # ---- 语音走独立分支：不解码、不喂文本分类器 ----
        # 二进制喂给分类器只会得到恒定噪声（实测 wav 与随机字节都是
        # personal=0.5），拿噪声当"分类结果"写进库，比没有分类更糟。
        container = audio.sniff(data)
        is_audio = (file_path.suffix.lower() in audio.AUDIO_EXTS
                    or container in audio.CONTAINERS
                    or container in audio.UNSUPPORTED)

        media_meta = None
        sensitive = []
        if is_audio:
            if want_mask:
                raise usage_error(
                    "语音不能脱敏：声纹不是可以打码的字段。"
                    "--mask 只适用于文本（把号码换成 *** 叫脱敏，把声音换掉叫变声）")
            try:
                media_meta = audio.check_limit(audio.probe(data))
            except audio.AudioError as exc:
                raise CliError(exc.message, code=exc.code)
            if len(positionals) > 1:
                raise usage_error(
                    f"语音一律存为 audio 模式，不能再指定 {positionals[1]!r}")
            schema = "audio"
            detected_class = "sensitive"      # 语料层面的判断，见 _handle_audio
            pii_types = []
            tags = []                          # 由 _handle_audio 统一加 audio/voiceprint
            mime = audio.CONTAINERS[media_meta["container"]]["mime"]
            channels = media_meta.get("channels") or 0
            summary = (
                f"语音 · {audio.format_duration(media_meta['duration'])} · "
                f"{media_meta.get('sample_rate') or '?'}Hz "
                f"{'单声道' if channels == 1 else (f'{channels}声道' if channels else '')}"
            ).strip()
        else:
            text_preview = data[:1024].decode('utf-8', errors='ignore')
            classification_scores = self.ai.classify(text_preview)
            detected_class = max(classification_scores, key=classification_scores.get)

            sensitive = self.ai.detect_sensitive(text_preview)
            pii_types = []
            if sensitive:
                pii_types = sorted({f["type"] for f in sensitive})
                print(f"⚠️  检测到 {len(sensitive)} 处敏感信息")
                for finding in sensitive[:10]:
                    print(f"   - {finding['type']} @ 位置 {finding['start']}-{finding['end']}")
                if not want_mask:
                    print("   提示：可用 put <文件> <模式> --mask 同时存一份脱敏副本")

            tags = self.ai.suggest_tags(text_preview)
            summary = self.ai.summarize(text_preview)

        # 出站策略：显式 --policy 优先，否则按分类默认再加用户设的下限。
        # 入库即定档，不留「先存进来、回头再补策略」的无策略窗口。
        #
        # 为什么显式值不被下限抬高：下限说的是「没说的时候怎么算」，--policy
        # 说的是「这一条我要这样」——后者是人对单选条目做的决定，与
        # `egress policy <ref> <pol>` 同源，不该被一个全局默认值悄悄改掉。
        # 但显式值更松时要说出来，免得用户以为自己设的下限没生效。
        policy_flag = self._flag_value(cmd, "--policy")
        floor = floor_policy(self.identity)
        if policy_flag:
            try:
                egress_policy = normalize_policy(policy_flag)
            except ValueError as exc:
                raise usage_error(str(exc))
            if POLICY_RANK[egress_policy] < POLICY_RANK[floor]:
                print(f"⚠️  显式 --policy {egress_policy} 松于设置下限 {floor}；"
                      f"本次按你的显式选择")
        else:
            base = default_policy(detected_class, pii_types)
            egress_policy = tighten(base, floor)
            if egress_policy != base:
                print(f"   定档: 设置下限 {floor} 把分类默认 {base} 抬到了 "
                      f"{egress_policy}")

        packet = UDIPacket(
            schema=schema,
            payload=data,
            classification=detected_class,
            tags=tags,
            summary=summary,
            pii=pii_types,
            name=doc_name,
            mime=mime,
            path=target_dir,
            egress_policy=egress_policy,
            media_meta=media_meta or None,
        )

        ref = self.udi.create(packet)
        print(f"✅ 已存储: {ref[:16]}...")
        print(f"   文件: {doc_name}  ({mime})")
        print(f"   目录: {target_dir}")
        print(f"   分类: {detected_class}   策略: {egress_policy}")
        print(f"   标签: {', '.join(tags)}")
        if media_meta:
            print(f"   时长: {audio.format_duration(media_meta['duration'])}"
                  f"（{media_meta['duration']:.1f}s，上限 "
                  f"{int(audio.MAX_DURATION // 60)} 分钟）")
        elif summary and summary != text_preview.strip():
            print(f"   摘要: {summary[:80]}")
        print(f"   大小: {len(data)} bytes")
        if pii_types:
            print(f"   PII: {', '.join(pii_types)}")

        # 写入时敏感扫描（安全评估常态化，决策 #4）
        if self.security:
            assess = self.security.assess_on_write(ref)
            if assess["findings"]:
                print(f"   🛡️  风险等级: {self._risk_label(assess['level'])}"
                      f"（{'; '.join(assess['findings'])}）")

        # 一键脱敏副本：检测到 PII 且用户要求 --mask
        masked_ref = None
        if want_mask and sensitive:
            try:
                full_text = data.decode('utf-8')
                masked = self.ai.mask_sensitive(full_text)
                masked_ref = self.udi.create(UDIPacket(
                    schema=f"{schema}-masked",
                    payload=masked.encode('utf-8'),
                    classification="public",
                    tags=tags + ["masked", "derived"],
                    summary=f"脱敏副本（源自 {ref[:16]}...）",
                    pii=[],
                    name=f"{Path(doc_name).stem}-masked{Path(doc_name).suffix}",
                    mime=mime,
                    path=target_dir,
                ))
                print(f"🛡️  已存脱敏副本: {masked_ref[:16]}...（{len(sensitive)} 处打码，分类=public）")
            except (UnicodeDecodeError, ValueError):
                print("⚠️  文件非纯文本，无法生成脱敏副本")

        # 数据量变化后刷新 AI 能力阶梯（决策 #1：随数据量自动解锁）
        self._refresh_ai()

        # 提炼层：入库即抽实体（规则，毫秒级）。不抽的话实体表永远是空壳，
        # 「提炼」就得等用户想起手动补跑——那不是产品行为。
        extracted = None
        if "--no-extract" not in cmd:
            try:
                one = self._kbget().extract_ref(ref)
                extracted = len(one.get("entities") or [])
                if extracted:
                    print(f"   🧩 识别 {extracted} 个实体"
                          f"（dsai entity show <名称> 查看关联）")
            except Exception:
                extracted = None      # 抽取失败不影响入库结果

        return {
            "ref": ref,
            "name": doc_name,
            "mime": mime,
            "path": target_dir,
            "schema": schema,
            "classification": detected_class,
            "tags": tags,
            "summary": summary,
            "size": len(data),
            "pii": pii_types,
            "masked_ref": masked_ref,
            "entities": extracted,
            "policy": egress_policy,
        }


    @staticmethod
    def _flag_value(cmd, flag, default=None):
        """取 ``--flag value`` 或 ``--flag=value`` 的值。

        同时支持两种写法不是讲究，是必要：``--path=/a`` 在 shell 里不需要
        引号，用户更常这么写；只认一种就得报「参数不对」教用户改。
        """
        for i, arg in enumerate(cmd):
            if arg == flag and i + 1 < len(cmd):
                return cmd[i + 1]
            if arg.startswith(flag + "="):
                return arg[len(flag) + 1:]
        return default

    @staticmethod
    def _positionals(cmd, valued_flags=()):
        """取非开关的位置参数（``--flag value`` 的 value 会被跳过）。

        不做这一步，``get --out a.txt <ref>`` 里 ``a.txt`` 会被当成引用，
        ``put --path /docs f.md`` 里 ``/docs`` 会被当成 schema。
        """
        out = []
        skip = False
        for arg in cmd[1:]:
            if skip:
                skip = False
                continue
            if arg in valued_flags:
                skip = True
                continue
            if any(arg.startswith(f + "=") for f in valued_flags):
                continue
            out.append(arg)
        return out

    def _resolve_ref(self, ref: str):
        """把完整引用或短前缀解析为完整引用。

        CLI 展示给用户的 ref 是前 16 位加省略号，用户复制回来常是短前缀。
        统一在此做前缀匹配，避免命令间行为不一致（原 get/mask 精确匹配、
        summarize 前缀匹配）。精确命中优先；前缀命中多条时打印候选并返回
        None，避免对错误的数据执行读取/脱敏等误操作。
        """
        if not ref or self.vault is None or self.udi is None:
            return None
        # 完整引用优先，避免多匹配歧义
        if self.vault.get_meta(ref) is not None:
            return ref
        matches = [item["ref"] for item in self.udi.find()
                   if item["ref"].startswith(ref)]
        if not matches:
            return None
        if len(matches) > 1:
            print(f"⚠️  引用前缀 '{ref}' 匹配到 {len(matches)} 条数据，请提供更长的前缀：")
            for m in matches[:5]:
                print(f"   {m}")
            return None
        return matches[0]

    def _cmd_get(self, cmd):
        """读取数据。``--out <路径>`` 落盘并恢复原文件名，不打印正文。"""
        positionals = self._positionals(cmd, valued_flags=("--out",))
        if not positionals:
            raise usage_error("用法: get <引用> [--out <路径>]",
                              hint="支持完整引用或 ls 显示的短前缀")

        out_path = self._flag_value(cmd, "--out")
        ref = self._resolve_ref(positionals[0])
        if ref is None:
            raise not_found(f"数据不存在: {positionals[0]}")

        data = self.udi.read(ref)

        if data is None:
            raise not_found(f"数据不存在: {positionals[0]}")

        meta = self.vault.get_meta(ref) or {}

        if out_path:
            target = Path(out_path)
            # 用户给的是目录 → 用元数据里的原名，扩展名不丢
            if target.is_dir() or out_path.endswith(("/", "\\")):
                target = target / self._export_name(meta, ref)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            print(f"✅ 已写出: {target}（{len(data)} bytes）")
            return {
                "ref": ref,
                "name": meta.get("name") or "",
                "path": str(target),
                "size": len(data),
                "mime": meta.get("mime"),
            }

        # PII 提示：读取含敏感信息的数据时，提醒可生成脱敏副本
        if meta.get("pii"):
            print(f"⚠️  该数据含敏感信息: {', '.join(meta['pii'])}")
            print(f"   提示：可用 mask {ref[:16]}... 生成脱敏副本")

        try:
            text = data.decode('utf-8')
            print(text[:2000])
            if len(text) > 2000:
                print(f"... ({len(text)} 字符)")
            return {
                "ref": ref,
                "schema": (meta or {}).get("schema"),
                "size": len(data),
                "text": text,
                "truncated": len(text) > 2000,
            }
        except Exception:
            print(f"<二进制数据: {len(data)} bytes>")
            return {
                "ref": ref,
                "schema": (meta or {}).get("schema"),
                "size": len(data),
                "binary": True,
            }

    def _cmd_list(self, cmd):
        """列出数据。

        三种目标，判定规则必须**可预测**（同一个词不能这周当目录、下周当类型）：

        - 无参数 → 根目录视图（子目录 + 直属条目）
        - 以 ``/`` 开头 → 目录视图
        - 其它裸词 → 按 ``schema`` 过滤（v0.5 起的旧行为，不破坏既有脚本）

        裸词没匹配到类型、但存在同名目录时给出提示，而不是干巴巴「暂无数据」。
        """
        if "--sensitive" in cmd:
            items = list(self.udi.find(classification="sensitive"))
            return self._render_items(items, title="敏感数据（全库）")

        positionals = self._positionals(cmd, valued_flags=("--path",))
        target = self._flag_value(cmd, "--path")
        if target is None:
            target = positionals[0] if positionals else None

        if target is None:
            return self._render_dir(vpath.ROOT)
        if target.startswith("/") or target.startswith("\\"):
            return self._render_dir(target)

        items = list(self.udi.find(schema=target))
        if items:
            return self._render_items(items, title=f"类型 {target}")

        guess = "/" + target
        try:
            view = self.vault.list_dir(guess)
        except vpath.PathError as exc:
            raise usage_error(str(exc))
        if view["items"] or view["dirs"]:
            print(f"ℹ️  '{target}' 不是数据类型，按目录处理；下次可直接写 {guess}")
            return self._render_dir(guess)

        raise not_found(f"没有类型为 '{target}' 的数据，也没有目录 {guess}",
                        hint="ls 查看根目录")

    def _render_dir(self, path):
        """目录视图：先子目录，再直属条目。"""
        try:
            view = self.vault.list_dir(path)
        except vpath.PathError as exc:
            raise usage_error(str(exc))

        print(f"\n📂 {view['path']}   （{view['item_count']} 条，"
              f"{len(view['dirs'])} 个子目录）")
        if not view["dirs"] and not view["items"]:
            print("   （空目录）")
            return {"path": view["path"], "dirs": [], "items": [], "count": 0}

        for d in view["dirs"]:
            print(f"   📁 {d['name']}/  {d['item_count']} 条")

        if view["items"]:
            if view["dirs"]:
                print()
            self._print_item_rows(view["items"])

        return {
            "path": view["path"],
            "dirs": view["dirs"],
            "items": view["items"],
            "count": view["item_count"],
        }

    def _render_items(self, items, title: str = ""):
        """平铺条目视图（类型过滤 / 敏感过滤用）。"""
        if title:
            print(f"\n🗂  {title}：{len(items)} 条")
        if not items:
            print("暂无数据")
            return {"items": [], "count": 0}
        self._print_item_rows(items)
        return {"items": items, "count": len(items)}

    def _print_item_rows(self, items):
        header = (f"   {'名称':<24} {'类型':<9} {'分类':<10} {'大小':<9} "
                  f"{'目录':<16} 引用")
        print(header)
        print("   " + "-" * 86)
        for item in items:
            name = item.get("name") or f"<{item['ref'][:8]}>"
            if len(name) > 23:
                name = name[:22] + "…"
            directory = item.get("path") or "/"
            if len(directory) > 15:
                directory = "…" + directory[-14:]
            size = self._format_size(item["size"])
            pii = item.get("pii") or []
            pii_mark = f" [PII:{','.join(pii)}]" if pii else ""
            pol = item.get("egress_policy") or ""
            # 只在非默认档打标记：每行都挂个 gated 只会把真正需要注意的盖掉
            pol_mark = f" 🔒{pol}" if pol and pol != POLICY_GATED else ""
            print(f"   {name:<24} {item['schema']:<9} {item['classification']:<10} "
                  f"{size:<9} {directory:<16} {item['ref'][:16]}…{pii_mark}{pol_mark}")


    # ---------------------------------------------------------------- 批量导入
    def _cmd_import(self, cmd):
        """批量导入：递归扫描 → 指纹去重 → 默认先出报告再确认。"""
        positionals = self._positionals(cmd, valued_flags=("--into",))
        if not positionals:
            raise usage_error(
                "用法: import <路径> [--into <目录>] [--flat] [--include-hidden] [--yes]",
                hint="不带 --yes 时先出预览报告，确认后才写库",
            )

        root = positionals[0]
        if not Path(root).expanduser().exists():
            raise not_found(f"路径不存在: {root}")

        into = self._flag_value(cmd, "--into") or vpath.ROOT
        try:
            into = vpath.normalize(into)
        except vpath.PathError as exc:
            raise usage_error(str(exc))

        keep_tree = "--flat" not in cmd
        importer = BulkImporter(self.vault, self.udi, self.ai)
        plan = importer.plan(
            root, into=into, keep_tree=keep_tree,
            include_hidden="--include-hidden" in cmd,
        )

        self._print_import_plan(plan)

        if not plan["counts"]["import"]:
            print("没有需要导入的文件（全部重复或跳过）。")
            return {
                "dry_run": True,
                "scanned": plan["scanned"],
                "imported": 0,
                "duplicate": plan["counts"]["duplicate"],
                "skipped": plan["counts"]["skipped"],
                "items": [],
            }

        confirmed = self.opts.assume_yes or "--yes" in cmd
        if not confirmed:
            if self.non_interactive or self.opts.no_prompt:
                raise usage_error(
                    "非交互模式下 import 需要 --yes",
                    hint="先看报告：dsai import <路径>；确认后加 --yes 再跑一次",
                )
            answer = input(f"\n确认导入 {plan['counts']['import']} 个文件? [y/N] ")
            confirmed = answer.strip().lower() == "y"

        if not confirmed:
            print("已取消，未写入任何数据。")
            return {
                "dry_run": True,
                "cancelled": True,
                "scanned": plan["scanned"],
                "would_import": plan["counts"]["import"],
            }

        # 只在整批结束时刷新一次能力阶梯：放在循环里是 O(n²) 全表统计
        progress = self._import_progress if self._is_tty() else None
        result = importer.run(plan, progress=progress)
        if progress is not None:
            print()
        self._refresh_ai()

        counts = result["counts"]
        print(f"\n✅ 导入完成：新增 {counts['imported']} / 重复 {counts['duplicate']} / "
              f"跳过 {counts['skipped']} / 失败 {counts['failed']}")
        print(f"   耗时 {result['elapsed']}s，{result['rate']} 文件/秒")
        if result["failed"]:
            for f in result["failed"][:10]:
                print(f"   ❌ {f['src']}: {f['error']}")

        # 提炼层：批量导入后补抽实体（只处理没有抽取足迹的条目）
        extracted = None
        if "--no-extract" not in cmd:
            try:
                summary = self._kbget().extract_missing()
                extracted = summary["entities"]
                if summary["extracted"]:
                    print(f"   🧩 抽取实体：{summary['extracted']} 条条目，"
                          f"{extracted} 个实体")
            except Exception:
                extracted = None

        return {
            "dry_run": False,
            "root": result["root"],
            "scanned": result["scanned"],
            "imported": counts["imported"],
            "duplicate": counts["duplicate"],
            "skipped": counts["skipped"],
            "failed": counts["failed"],
            "pii_hits": result["pii_hits"],
            "elapsed": result["elapsed"],
            "rate": result["rate"],
            "items": result["imported"],
            "entities": extracted,
        }

    def _print_import_plan(self, plan):
        """预览报告：数字必须与真正执行后一致，否则等于骗用户点确认。"""
        counts = plan["counts"]
        scope = "保留源目录结构" if plan["keep_tree"] else "全部平铺"
        print(f"\n📥 扫描 {plan['root']}")
        print(f"   目标目录 {plan['into']}（{scope}）")
        print(f"   共 {plan['scanned']} 个文件：新增 {counts['import']} / "
              f"重复 {counts['duplicate']} / 跳过 {counts['skipped']}")

        if plan["pii_hits"]:
            hits = "、".join(f"{k} {v}" for k, v in sorted(plan["pii_hits"].items()))
            print(f"   PII 命中：{hits}（已标记，未脱敏）")

        skipped_dirs = plan["skipped_dirs"]
        if skipped_dirs:
            print(f"   目录跳过 {len(skipped_dirs)} 个（噪声/隐藏/符号链接），"
                  f"如 {Path(skipped_dirs[0][0]).name}/")

        skipped = [it for it in plan["items"] if it["action"] == "skipped"]
        if skipped:
            # 按原因归并：20 个 png 逐个列一遍是噪声，用户要的是「为什么」
            reasons = {}
            for it in skipped:
                reasons.setdefault(it["reason"], []).append(it["name"])
            print("   跳过明细：")
            for reason, names in reasons.items():
                sample = "、".join(names[:3])
                more = f" 等 {len(names)} 个" if len(names) > 3 else ""
                print(f"     - {reason}: {sample}{more}")

    @staticmethod
    def _is_tty() -> bool:
        try:
            return sys.stdout.isatty()
        except (AttributeError, ValueError):
            return False

    @staticmethod
    def _import_progress(index, total, name):
        """每 50 个刷一行，避免 1000 行刷屏也避免静默十几秒像卡死。"""
        if index % 50 == 0 or index == total:
            shown = name if len(name) <= 24 else name[:23] + "…"
            sys.stdout.write(f"\r   导入中 {index}/{total}  {shown:<26}")
            sys.stdout.flush()

    # ---------------------------------------------------------------- 目录
    def _cmd_mkdir(self, cmd):
        """创建虚拟目录（含祖先）。"""
        positionals = self._positionals(cmd)
        if not positionals:
            raise usage_error("用法: mkdir <目录> [...]")

        created_all = []
        for raw in positionals:
            try:
                target = vpath.normalize(raw)
            except vpath.PathError as exc:
                raise usage_error(str(exc))
            created = self.vault.ensure_dir(target)
            created_all.extend(created)
            if created:
                print(f"✅ 已创建 {target}"
                      + (f"（含上级 {len(created) - 1} 层）" if len(created) > 1 else ""))
            else:
                print(f"ℹ️  已存在 {target}")

        return {"created": created_all}

    def _cmd_mv(self, cmd):
        """移动：``mv <引用|目录> <目标目录>`` 或 ``mv <引用> <目录>/<新名>``。"""
        positionals = self._positionals(cmd)
        if len(positionals) < 2:
            raise usage_error("用法: mv <引用|目录> <目标目录 | 目录/新名>")

        src, dst = positionals[0], positionals[1]

        # 目录源：整棵子树搬走
        if src.startswith("/"):
            try:
                src_dir = vpath.normalize(src)
            except vpath.PathError as exc:
                raise usage_error(str(exc))
            if src_dir != vpath.ROOT and self.vault.has_dir(src_dir):
                try:
                    dst_path = vpath.normalize(dst)
                except vpath.PathError as exc:
                    raise usage_error(str(exc))

                # 目标已存在（是目录或有条目）→ 搬进去保持原名；
                # 不存在 → 目标就是新路径，即「移动 + 改名」一步完成。
                # 这正是 shell 的 mv 语义，也是用户说「移成 /archive/demo」的本意。
                if self.vault.has_dir(dst_path) or self.vault.list_dir(dst_path)["items"]:
                    final = vpath.join(dst_path, vpath.basename(src_dir))
                else:
                    final = dst_path

                self.vault.ensure_dir(vpath.parent(final))
                result = self.vault.move_path(src_dir, final)
                print(f"✅ 已移动 {result['src']} → {result['dst']}"
                      f"（{result['items']} 条，{result['dirs']} 个目录）")
                return result

        ref = self._resolve_ref(src)
        if ref is None:
            raise not_found(f"既不是引用也不是目录: {src}")

        try:
            dir_part, new_name = self._move_target(dst)
        except vpath.PathError as exc:
            raise usage_error(str(exc))

        meta = self.vault.get_meta(ref) or {}
        self.vault.ensure_dir(dir_part)
        self.vault.set_path(ref, dir_part)
        if new_name:
            self.vault.rename(ref, new_name)
        final_name = new_name or meta.get("name") or ref[:16]
        print(f"✅ 已移动 {meta.get('name') or ref[:8]}… → {vpath.join(dir_part, final_name)}")
        return {
            "ref": ref,
            "path": dir_part,
            "name": final_name,
        }

    def _move_target(self, dst):
        """解析 mv 的目标，返回 ``(目录路径, 新名字或 None)``。

        规则与 shell 的 mv 一致：目标已是目录 → 搬进去保持原名；否则最后一段
        带扩展名 → 前面是目录、最后一段是新名（改名 + 移动一起做）。
        """
        d = vpath.normalize(dst)
        if self.vault.has_dir(d) or self.vault.list_dir(d)["items"]:
            return d, None
        base = vpath.basename(d)
        if "." in base and not base.startswith("."):
            return vpath.parent(d), base
        return d, None

    def _cmd_paths(self, cmd):
        """列出全部虚拟目录（树形）。"""
        counts = self.vault.item_counts()
        dirs = self.vault.list_dirs()
        if not dirs:
            print("暂无目录")
            return {"dirs": []}

        rows = []
        for d in dirs:
            depth = 0 if d == vpath.ROOT else len(vpath.split(d))
            rows.append({
                "path": d,
                "depth": depth,
                "item_count": counts.get(d, 0),
            })

        print(f"\n🌳 虚拟目录（{len(rows)} 个）")
        for row in rows:
            if row["path"] == vpath.ROOT:
                print(f"   /   直属 {row['item_count']} 条")
                continue
            indent = "   " + "  " * (row["depth"] - 1)
            print(f"{indent}📁 {vpath.basename(row['path'])}/  直属 {row['item_count']} 条")

        return {"dirs": rows}

    def _cmd_delete(self, cmd):
        """删除数据（不可逆销毁，统一走消亡期 Shredder 留 tombstone 审计）。"""
        if len(cmd) < 2:
            raise usage_error("用法: rm <引用> [--yes]")

        ref = cmd[1]

        if self.opts.assume_yes or "--yes" in cmd:
            confirm = "y"
        elif self.non_interactive:
            # 非交互下 input() 会读空串并静默当"取消"，等于假装执行成功。
            # 删除是不可逆动作，宁可失败也不猜用户意图。
            raise usage_error(
                "rm 需要显式确认",
                hint="非交互模式请追加 --yes；删除不可逆，不做默认同意",
            )
        else:
            confirm = input(f"确认删除 {ref[:16]}...? [y/N] ")

        if confirm.lower() == 'y':
            # 删除前预检在途授权（活跃 lease），避免凭证悬空（跨阶段闭环）
            try:
                active = [
                    r for r in self._broker().lease_manager.list_active()
                    if r.get("res") == ref
                ]
            except Exception:
                active = []
            if active:
                raise CliError(
                    f"该数据存在 {len(active)} 张活跃授权凭证，凭证会悬空",
                    hint=f"请用 oblivion obliterate {ref[:16]}… --yes 端到端遗忘（撤销凭证 + 销毁）",
                )

            try:
                r = Shredder(self.vault).destroy(ref, reason="用户手动删除", authorized=True)
            except (KeyError, PermissionError, RuntimeError) as e:
                raise CliError(str(e))
            print("✅ 已不可逆销毁（审计指纹留痕）")
            if r.get("tombstone") and r["tombstone"].get("fingerprint"):
                print(f"   审计指纹: {r['tombstone']['fingerprint'][:24]}…")
            self._refresh_ai()
            return {"action": "destroyed", "ref": ref,
                    "fingerprint": (r.get("tombstone") or {}).get("fingerprint")}
        # 未确认：交互模式下就是用户拒绝
        print("已取消")
        return {"action": "cancelled", "ref": ref}


    def _cmd_stats(self):
        """数据统计"""
        stats = self.vault.stats()

        print("\n📊 数据保险箱统计")
        print(f"   总条目: {stats['total_items']}")
        print(f"   总大小: {self._format_size(stats['total_size'])}")
        print("\n按分类:")

        for cls, info in stats.get('by_classification', {}).items():
            print(f"   {cls:<12} {info['count']:>4} 条  "
                  f"{self._format_size(info['size']):>10}")

        return stats

    def _cmd_summarize(self, cmd):
        """查看某条数据的摘要"""
        if len(cmd) < 2:
            raise usage_error("用法: summarize <引用>")

        ref = self._resolve_ref(cmd[1])
        if ref is None:
            raise not_found(f"数据不存在: {cmd[1]}")
        meta = self.vault.get_meta(ref)
        if meta is None:
            raise not_found(f"数据不存在: {cmd[1]}")
        summary = meta.get('summary', '')
        print(f"\n引用: {meta['ref'][:16]}... [{meta['schema']}]")
        print(f"分类: {meta['classification']}")
        print(f"标签: {', '.join(meta.get('tags', []))}")
        pii = meta.get('pii') or []
        print(f"PII:  {', '.join(pii) if pii else '无'}")
        print(f"摘要: {summary or '(无摘要)'}")
        return {"meta": meta, "summary": summary}


    # ---- v0.7.0 门面：本地 Web UI 依赖的三条只读命令 ----
    #
    # 这三条不是为 UI 特设的后门，而是「UI 只能通过命令层取数」这条约束的
    # 落地方式：先有命令，UI 再调。因此它们在 shell 里同样可用、同样结构化，
    # 也可以被脚本直接消费。

    #: 可预览的内容类型（其余一律提示「二进制不预览」）
    _TEXT_MIMES = (
        "text/", "application/json", "application/xml", "application/yaml",
        "application/x-yaml", "application/javascript", "application/sql",
        "application/x-sh", "application/x-httpd-php",
    )
    _TEXT_EXTS = {
        ".txt", ".md", ".markdown", ".rst", ".log", ".json", ".jsonl", ".yaml",
        ".yml", ".toml", ".ini", ".cfg", ".conf", ".csv", ".tsv", ".py", ".js",
        ".mjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".xml",
        ".sql", ".sh", ".bash", ".ps1", ".bat", ".c", ".h", ".cpp", ".java",
        ".go", ".rs", ".rb", ".php", ".lua", ".r", ".swift", ".kt",
    }
    PREVIEW_LIMIT = 64 * 1024        # 默认只读前 64KB
    PREVIEW_MAX = 256 * 1024         # 单次预览上限
    PREVIEW_MAX_FILE = 8 * 1024 * 1024   # 超过 8MB 直接不预览（解整文件才能解密）

    @classmethod
    def _preview_kind(cls, meta: dict) -> bool:
        mime = (meta.get("mime") or "").lower()
        if any(mime.startswith(p) for p in cls._TEXT_MIMES):
            return True
        ext = os.path.splitext(meta.get("name") or "")[1].lower()
        return ext in cls._TEXT_EXTS

    def _cmd_inspect(self, cmd):
        """单条条目的完整元数据视图（含可预览性与近期审计足迹）。"""
        if len(cmd) < 2:
            raise usage_error("用法: inspect <引用>")

        ref = self._resolve_ref(cmd[1])
        if ref is None:
            raise not_found(f"数据不存在: {cmd[1]}")

        meta = self.vault.get_meta(ref)
        if meta is None:
            raise not_found(f"数据不存在: {cmd[1]}")

        previewable = self._preview_kind(meta)
        if meta["size"] > self.PREVIEW_MAX_FILE:
            note = (f"文件 {self._format_size(meta['size'])} 超过预览上限"
                    f"（{self._format_size(self.PREVIEW_MAX_FILE)}），不提供在线预览")
        elif not previewable:
            note = f"二进制内容（{meta.get('mime') or '未知类型'}）不提供预览"
        else:
            note = ""
        meta["previewable"] = previewable and not note
        meta["preview_note"] = note
        meta["audit"] = self.vault.audit_log(limit=8, ref=ref)

        print(f"\n🔎 {meta.get('name') or '<' + ref[:8] + '>'}")
        print(f"   引用: {ref}")
        print(f"   类型/分类: {meta['schema']} / {meta['classification']}")
        print(f"   大小: {self._format_size(meta['size'])}   目录: {meta.get('path') or '/'}")
        print(f"   策略: {meta.get('egress_policy') or 'gated'}"
              f"   传输类型: {meta.get('mime') or '—'}")
        if meta.get("tags"):
            print(f"   标签: {', '.join(meta['tags'])}")
        if meta.get("pii"):
            print(f"   PII:  {', '.join(meta['pii'])}")
        if meta.get("summary"):
            print(f"   摘要: {meta['summary'][:120]}")
        if meta["preview_note"]:
            print(f"   预览: {meta['preview_note']}")
        return meta

    def read_media(self, ref: str):
        """**内部端口**：读取条目原始字节供本机播放，不经过出站闸门。

        语义与 ``preview`` 是同一类——人听/看自己屏幕上的东西，不是把数据送出去。
        与 ``export`` 的区别不在实现而在语义：``export`` 把文件写到用户指定位置，
        那是「拿出库」，必须过闸门（``never`` 档直接拒）；这里只是把字节交给
        同一进程内的页面，离开进程边界的方式与 ``preview`` 完全一样。

        与之配套的两条规矩：
        - 鉴权不在这里做第二套，由调用方（UI）先过 token 与 Host 校验；
        - **必须留审计**。播放次数是「这条数据被谁碰过」的证据，
          不因为「只是听听」就不记。
        """
        resolved = self._resolve_ref(ref)
        if resolved is None:
            raise not_found(f"数据不存在: {ref}")
        meta = self.vault.get_meta(resolved)
        if meta is None:
            raise not_found(f"数据不存在: {ref}")
        data = self.udi.read(resolved)
        if data is None:
            raise not_found(f"数据不存在: {ref}")
        self.vault._log_access(resolved, "PLAY", f"mime={meta.get('mime')}")
        return data, meta

    def _cmd_preview(self, cmd):
        """读取文本内容用于本机预览（内部端口，不经过出站闸门）。

        与 ``get`` 同类：人看自己屏幕上的东西，不是出站动作。区别是这里
        有长度上限，并且只对文本类型返回正文——把 200MB 的二进制塞进
        JSON 既无意义也容易把浏览器噎住。
        """
        if len(cmd) < 2:
            raise usage_error("用法: preview <引用> [--bytes N]")

        ref = self._resolve_ref(cmd[1])
        if ref is None:
            raise not_found(f"数据不存在: {cmd[1]}")

        meta = self.vault.get_meta(ref)
        if meta is None:
            raise not_found(f"数据不存在: {cmd[1]}")

        limit = self._flag_value(cmd, "--bytes")
        try:
            limit = min(self.PREVIEW_MAX, int(limit)) if limit else self.PREVIEW_LIMIT
        except ValueError:
            raise usage_error(f"--bytes 需要整数: {limit}")
        limit = max(1, limit)

        if not self._preview_kind(meta):
            return {"ref": ref, "binary": True, "text": "", "truncated": False,
                    "limit": limit, "mime": meta.get("mime"),
                    "message": "二进制内容不提供预览"}
        if meta["size"] > self.PREVIEW_MAX_FILE:
            return {"ref": ref, "binary": False, "text": "", "truncated": True,
                    "limit": limit, "mime": meta.get("mime"),
                    "message": f"文件过大（{self._format_size(meta['size'])}），不预览"}

        data = self.udi.read(ref)
        if data is None:
            raise not_found(f"数据不存在: {cmd[1]}")

        truncated = len(data) > limit
        chunk = data[:limit]
        text = chunk.decode("utf-8", errors="replace")
        self.vault._log_access(ref, "PREVIEW", f"limit={limit}")
        return {"ref": ref, "binary": False, "text": text,
                "truncated": truncated, "limit": limit,
                "mime": meta.get("mime"), "size": meta["size"]}

    def _cmd_timeline(self, cmd):
        """按入库日期分组的流式视图（最近在前）。"""
        limit = self._flag_value(cmd, "--limit", "200")
        days = self._flag_value(cmd, "--days")
        try:
            limit = max(1, min(2000, int(limit)))
        except ValueError:
            raise usage_error(f"--limit 需要整数: {limit}")

        rows = list(self.udi.find())
        if days:
            try:
                cutoff = int(days)
            except ValueError:
                raise usage_error(f"--days 需要整数: {days}")
            rows = [r for r in rows if _created_within(r.get("created"), cutoff)]

        rows.sort(key=lambda r: r.get("created") or "", reverse=True)
        rows = rows[:limit]

        groups, order = {}, []
        for r in rows:
            day = (r.get("created") or "")[:10] or "未知日期"
            if day not in groups:
                groups[day] = []
                order.append(day)
            groups[day].append(r)

        print(f"\n🕒 时间线（{len(rows)} 条，{len(order)} 天）")
        for day in order:
            print(f"   {day}  {len(groups[day])} 条")
        return {
            "count": len(rows),
            "groups": [{"date": d, "count": len(groups[d]), "items": groups[d]}
                       for d in order],
        }

    def _cmd_mask(self, cmd):
        """脱敏导出：读取数据，将 PII 打码后输出到文件或控制台"""
        if len(cmd) < 2:
            print("用法: mask <引用> [输出路径]")
            return

        ref = self._resolve_ref(cmd[1])
        if ref is None:
            print("❌ 数据不存在")
            return
        data = self.udi.read(ref)
        if data is None:
            print("❌ 数据不存在")
            return

        try:
            text = data.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            print("❌ 仅支持文本数据脱敏（二进制数据无法打码）")
            return

        masked = self.ai.mask_sensitive(text)
        findings = self.ai.detect_sensitive(text)

        if not findings:
            print("✅ 未检测到敏感信息，无需脱敏")
            return

        if len(cmd) > 2:
            path = cmd[2]
            with open(path, "w", encoding="utf-8") as f:
                f.write(masked)
            print(f"✅ 已脱敏导出到 {path}（{len(findings)} 处打码）")
        else:
            print(f"\n🛡️  脱敏结果（{len(findings)} 处打码）:")
            print("-" * 50)
            print(masked[:2000])
            if len(masked) > 2000:
                print(f"... ({len(masked)} 字符)")

    def _cmd_audit(self, cmd):
        """查看访问审计日志"""
        limit = 20
        if len(cmd) > 1 and cmd[1].isdigit():
            limit = int(cmd[1])

        rows = self.vault.audit_log(limit=limit)
        if not rows:
            print("暂无访问记录")
            return {"entries": [], "count": 0}

        print(f"\n🔍 访问审计日志（最近 {len(rows)} 条）")
        print(f"{'ID':<5} {'动作':<16} {'引用':<18} {'时间'} {'详情'}")
        print("-" * 80)
        for r in rows:
            print(f"{r['id']:<5} {r['action']:<16} {r['ref'][:16]:<18} "
                  f"{r['timestamp']} {r['details']}")

        return {"entries": rows, "count": len(rows)}


    def _cmd_monitor(self):
        """数据监控报告"""
        report = self.vault.monitor_report()

        print("\n📈 数据监控报告（成长期守卫视图）")
        print(f"   总条目: {report['total_items']}")
        print(f"   总大小: {self._format_size(report['total_size'])}")
        print(f"   敏感数据: {report['sensitive_count']} 条")
        print(f"   疑似重复: {report['suspected_duplicates']} 组")
        print(f"   访问总量: {report['access']['total']}")

        pii_by_type = report.get("pii_by_type", {})
        if pii_by_type:
            print(f"\n🛡️  PII 分布（{report.get('pii_items', 0)} 条数据含敏感信息）:")
            for ptype, count in sorted(pii_by_type.items(), key=lambda x: -x[1]):
                print(f"   {ptype:<14} {count} 处")

        by_action = report['access'].get('by_action', {})
        if by_action:
            print("\n访问模式:")
            for action, count in sorted(by_action.items()):
                print(f"   {action:<18} {count}")

        by_class = report.get('by_classification', {})
        if by_class:
            print("\n按分类:")
            for cls, info in by_class.items():
                print(f"   {cls:<12} {info['count']:>4} 条  "
                      f"{self._format_size(info['size']):>10}")

        return report


    def _cmd_sec(self, cmd):
        """安全评估入口（成熟期：安全评估常态化）"""
        if not self.security:
            print("❌ 安全评估器未初始化")
            return
        sub = cmd[1].lower() if len(cmd) > 1 else ""
        if sub == "write" and len(cmd) > 2:
            return self._sec_write(cmd[2])
        elif sub == "daily":
            return self._sec_daily()
        elif sub == "weekly":
            return self._sec_weekly()
        else:
            print("""
sec 用法（安全评估常态化 — 写入时 + 每日 + 每周）：
  sec write <引用>    写入时敏感扫描：检查某条数据的 PII + 分类风险
  sec daily           每日异常访问：越权尝试 + 高频凭证主体
  sec weekly          每周全面报告：规模/PII/重复/异常 + 处置清单
            """)
            return {"usage": True}

    def _sec_write(self, ref):
        result = self.security.assess_on_write(ref)
        level = result["level"]
        print(f"\n🛡️  写入时敏感扫描 — 风险等级：{self._risk_label(level)}")
        if not result["findings"]:
            print("   ✅ 未发现风险")
            return result
        for f in result["findings"]:
            print(f"   ⚠️  {f}")
        for s in result["suggestions"]:
            print(f"   💡  {s}")
        return result

    def _sec_daily(self):
        result = self.security.assess_daily()
        print(f"\n🔍 每日异常访问 — 风险等级：{self._risk_label(result['level'])}")
        if not result["anomalies"]:
            print("   ✅ 未发现异常访问")
            return result
        for a in result["anomalies"]:
            icon = {"high": "🔴", "medium": "🟡", "low": "🟢", "critical": "⛔"}.get(
                a["severity"], "⚪"
            )
            print(f"   {icon} [{a['severity']}] {a['detail']}")
        for s in result["suggestions"]:
            print(f"   💡  {s}")
        return result

    def _sec_weekly(self):
        result = self.security.assess_weekly()
        s = result["summary"]
        print(f"\n📋 每周全面安全报告 — 风险等级：{self._risk_label(result['level'])}")
        print(f"   总条目: {s['total_items']}   敏感数据: {s['sensitive_count']} 条")
        print(f"   含 PII: {s['pii_items']} 条")
        dup = s['exact_duplicates'] + s['suspected_duplicates'] + s['semantic_duplicates']
        print(f"   重复数据: {dup} 组（精确 {s['exact_duplicates']} / 疑似 "
              f"{s['suspected_duplicates']} / 语义 {s['semantic_duplicates']}）")
        if result["anomalies"]:
            print(f"\n   异常访问: {len(result['anomalies'])} 项")
            for a in result["anomalies"]:
                print(f"      [{a['severity']}] {a['detail']}")
        if result["suggestions"]:
            print("\n   处置清单:")
            for i, s in enumerate(result["suggestions"], 1):
                print(f"      {i}. {s}")
        else:
            print("\n   ✅ 数据健康，无需处置")
        return result


    @staticmethod
    def _risk_label(level: str) -> str:
        return {
            "low": "低",
            "medium": "中",
            "high": "高",
            "critical": "严重",
        }.get(level, level)

    def _cmd_dedup(self):
        """检测重复数据（精确 + 疑似 + 语义）"""
        dups = self.vault.find_duplicates()
        exact = dups["exact"]
        suspected = dups["suspected"]
        semantic = dups["semantic"]

        if not exact and not suspected and not semantic:
            print("✅ 未发现重复数据")
            return

        if exact:
            print(f"\n🔴 精确重复（内容完全相同）：{len(exact)} 组")
            for d in exact:
                schemas = "/".join(d["schemas"])
                print(f"   [{schemas}] {d['count']} 条相同内容")
                for r in d["refs"]:
                    print(f"      - {r[:16]}...")

        if suspected:
            print(f"\n🟡 疑似重复（同类型+大小，内容可能不同）：{len(suspected)} 组")
            for d in suspected:
                print(f"   [{d['schema']}] {self._format_size(d['size'])} "
                      f"× {d['count']} 条")
                for r in d["refs"]:
                    print(f"      - {r[:16]}...")

        if semantic:
            print(f"\n🔵 语义近重复（相似度 ≥ 0.90，仅建议不自动删）：{len(semantic)} 组")
            for d in semantic:
                schemas = "/".join(d["schemas"])
                print(f"   [{schemas}] 相似度 {d['similarity']} × {d['count']} 条")
                for r in d["refs"]:
                    print(f"      - {r[:16]}...")
            print("\n   ℹ️  语义去重仅提示，删除须你确认（遵循「代理+授权」原则）")

    def _cmd_acl(self, cmd):
        """权限分级 ACL 管理入口"""
        if len(cmd) < 2:
            self._acl_help()
            return
        sub = cmd[1].lower()
        if sub == "grant":
            self._acl_grant(cmd[2:])
        elif sub == "revoke":
            self._acl_revoke(cmd[2:])
        elif sub == "list":
            self._acl_list()
        elif sub == "check":
            self._acl_check(cmd[2:])
        else:
            self._acl_help()

    def _acl_help(self):
        print("""
ACL 用法：
  acl grant <did> <tier> <scope>   授权（tier: deny/read/write/manage）
  acl revoke <did> [scope]         撤销（scope 省略则撤销该 did 全部）
  acl list                         列出所有条目
  acl check <did> <ref>            检查某 did 对某数据的权限
作用域 scope：*（全部）| schema:<类型> | class:<分类> | <引用>
分级 tier：deny < read < write < manage（owner 永久 manage）
        """)

    def _acl_grant(self, args):
        if len(args) < 3:
            print("用法: acl grant <did> <tier> <scope>")
            return
        did, tier, scope = args[0], args[1].lower(), args[2]
        rt, res = self._parse_scope(scope)
        try:
            self.acl.grant(did, res, rt, tier)
            print(f"✅ 已授权 {did[:20]}... 对 {scope} → {tier}")
        except ValueError as e:
            print(f"❌ {e}")

    def _acl_revoke(self, args):
        if len(args) < 1:
            print("用法: acl revoke <did> [scope]")
            return
        did = args[0]
        rt = res = None
        if len(args) > 1:
            rt, res = self._parse_scope(args[1])
        n = self.acl.revoke(did, res, rt)
        print(f"✅ 已撤销 {n} 条授权")

    def _acl_list(self):
        entries = self.acl.entries()
        print(f"\nACL 条目（{len(entries)} 条）—— owner: {self.acl.owner_did[:20]}...")
        if not entries:
            print("（空）默认策略：非 owner 对 public 只读，其余一律拒绝")
            return
        print(f"{'主体':<22} {'作用域':<28} {'分级'}")
        print("-" * 60)
        for e in entries:
            if e["resource_type"] in ("single", "all"):
                scope = e["resource"]
            else:
                scope = f"{e['resource_type']}:{e['resource']}"
            print(f"{e['subject'][:20]:<22} {scope:<28} {e['tier']}")

    def _acl_check(self, args):
        if len(args) < 2:
            print("用法: acl check <did> <ref>")
            return
        did, ref = args[0], args[1]
        meta = self.vault.get_meta(ref)
        if meta is None:
            print("❌ 数据不存在")
            return
        read_ok = self.acl.check(
            did, "read", ref=ref, schema=meta["schema"],
            classification=meta["classification"],
        )
        write_ok = self.acl.check(
            did, "write", ref=ref, schema=meta["schema"],
            classification=meta["classification"],
        )
        print(f"主体: {did[:20]}...")
        print(f"数据: {ref[:16]}... [{meta['schema']}/{meta['classification']}]")
        print(f"   read:  {'✅ 允许' if read_ok else '❌ 拒绝'}")
        print(f"   write: {'✅ 允许' if write_ok else '❌ 拒绝'}")

    @staticmethod
    def _parse_scope(s):
        """解析作用域：* → all；schema:x → schema；class:x → classification；其余 → single ref"""
        if s in ("*", "all"):
            return ("all", "*")
        if s.startswith("schema:"):
            return ("schema", s.split(":", 1)[1])
        if s.startswith(("class:", "classification:")):
            return ("classification", s.split(":", 1)[1])
        if s.startswith("ref:"):
            return ("single", s.split(":", 1)[1])
        return ("single", s)

    def _cmd_cap(self, cmd):
        """授权凭证（Capability）管理入口"""
        if len(cmd) < 2:
            self._cap_help()
            return
        sub = cmd[1].lower()
        if sub == "issue":
            self._cap_issue(cmd[2:])
        elif sub == "verify":
            self._cap_verify(cmd[2:])
        elif sub == "decode":
            self._cap_decode(cmd[2:])
        elif sub == "revoke":
            self._cap_revoke(cmd[2:])
        elif sub == "list-revoked":
            self._cap_list_revoked()
        else:
            self._cap_help()

    def _cap_help(self):
        print("""
cap 用法（授权凭证 — 共享不失去主权）：
  cap issue <aud_did> <res> [--type single|schema|classification]
            [--cap read,derive,mutate] [--exp 天数] [--limit 次数] [--privacy 0-5]
      用你的身份私钥签发一张授权凭证，输出凭证 JSON（交给持证方）
  cap verify <json|文件>    校验凭证（验签 + 查撤销 + 查过期 + 查约束）
  cap decode <json|文件>    解析并展示凭证内容（不验签）
  cap revoke <凭证id>       撤销一张凭证（依赖它的委托链整链失效）
  cap list-revoked          列出已撤销的凭证
        """)

    def _cap_issue(self, args):
        if len(args) < 2:
            print("用法: cap issue <aud_did> <res> [--type ...] [--cap ...] "
                  "[--exp 天数] [--limit 次数] [--privacy 0-5]")
            return
        aud, res = args[0], args[1]
        res_type = "single"
        caps = ["read"]
        exp_days = None
        limit = None
        privacy = 0

        i = 2
        while i < len(args):
            a = args[i]
            try:
                if a == "--type" and i + 1 < len(args):
                    res_type = args[i + 1]; i += 2
                elif a == "--cap" and i + 1 < len(args):
                    caps = [c.strip() for c in args[i + 1].split(",") if c.strip()]; i += 2
                elif a == "--exp" and i + 1 < len(args):
                    exp_days = int(args[i + 1]); i += 2
                elif a == "--limit" and i + 1 < len(args):
                    limit = int(args[i + 1]); i += 2
                elif a == "--privacy" and i + 1 < len(args):
                    privacy = int(args[i + 1]); i += 2
                else:
                    print(f"未知参数: {a}"); return
            except ValueError:
                print(f"参数值无效: {a} {args[i + 1] if i + 1 < len(args) else ''}"); return

        if res_type not in ("single", "schema", "classification"):
            print("❌ --type 须为 single/schema/classification")
            return

        exp = None
        if exp_days is not None:
            exp = (datetime.now(timezone.utc) + timedelta(days=exp_days)).isoformat()

        cap = Capability(
            iss=self.identity.did, aud=aud, res=res, res_type=res_type,
            cap=caps, exp=exp, limit=limit, privacy=privacy,
        )
        cap.sign(self.identity)

        print("✅ 已签发授权凭证")
        print(f"   凭证 ID: {cap.id()}")
        print(f"   iss: {cap.iss}")
        print(f"   aud: {cap.aud}")
        print(f"   res: {cap.res} ({res_type})")
        print(f"   cap: {','.join(cap.cap)}")
        if exp:
            print(f"   过期: {exp}")
        if limit is not None:
            print(f"   次数上限: {limit}")
        print("\n----- 凭证 JSON（交给持证方）-----")
        print(cap.to_json())

    def _cap_verify(self, args):
        cap = self._load_cap_arg(args)
        if cap is None:
            return
        if self.verifier.verify(cap):
            print("✅ 凭证有效")
        else:
            print("❌ 凭证无效（验签失败/已撤销/已过期/约束不符/委托链断裂）")

    def _cap_decode(self, args):
        cap = self._load_cap_arg(args)
        if cap is None:
            return
        for k, v in cap.to_dict().items():
            print(f"  {k}: {v}")

    def _cap_revoke(self, args):
        if not args:
            print("用法: cap revoke <凭证id>")
            return
        cid = args[0]
        self.revocations.revoke(cid)
        print(f"✅ 已撤销凭证 {cid[:16]}...（依赖它的委托链整链失效）")

    def _cap_list_revoked(self):
        revoked = self.revocations.list_revoked()
        if not revoked:
            print("暂无已撤销凭证")
            return
        print(f"已撤销凭证（{len(revoked)} 张）：")
        for cid in revoked:
            print(f"  - {cid[:16]}...")

    def _load_cap_arg(self, args):
        if not args:
            print("用法: cap verify/decode <json|文件>")
            return None
        src = " ".join(args)
        try:
            if Path(src).is_file():
                with open(src, "r", encoding="utf-8") as f:
                    src = f.read()
            return Capability.from_json(src)
        except Exception as e:
            print(f"❌ 无法解析凭证: {e}")
            return None

    def _cmd_key(self, cmd):
        """主密钥分片管理（成熟期：2/3 门限，口令保护，文件 + 二维码载体）"""
        if len(cmd) < 2:
            self._key_help()
            return
        sub = cmd[1].lower()
        if sub == "split":
            self._key_split(cmd[2:])
        elif sub == "recover":
            self._key_recover(cmd[2:])
        else:
            self._key_help()

    def _key_help(self):
        print("""
key 用法（主密钥分片 — 2/3 门限，防单点丢失）：
  key split [--out 目录]    把主密钥拆为 3 份（任意 2 份可恢复），
                            每份受口令保护，输出 .share 文件 + PNG/SVG 二维码
  key recover <分片1> <分片2>
                            用任意 2 份分片恢复主密钥并重建身份
注意：分片应分散存放（不同设备/亲友/纸质），网络存储方永不接触分片。
    """)

    def _key_split(self, args):
        out_dir = None
        i = 0
        while i < len(args):
            if args[i] == "--out" and i + 1 < len(args):
                out_dir = Path(args[i + 1]); i += 2
            else:
                print(f"未知参数: {args[i]}"); return
        if out_dir is None:
            out_dir = self.identity.data_dir / "key-shares"
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            master_key = self.identity.get_master_key()
        except RuntimeError as e:
            print(f"❌ {e}")
            return

        pw = _read_password("设置分片恢复口令（解密分片所需，勿与主密码混淆）: ")
        if not pw:
            print("❌ 口令不能为空")
            return
        if pw != _read_password("确认口令: "):
            print("❌ 口令不匹配")
            return

        shares = split_secret(master_key, 2, 3, self.identity.did)
        print("\n🔑 主密钥已拆分为 3 份分片（任意 2 份可恢复，口令保护）")
        print("=" * 60)
        for s in shares:
            base = out_dir / f"share-{s.index}-of-{s.total}"
            share_to_file(s, pw, str(base) + ".share")
            share_to_qr_png(s, pw, str(base) + ".png")
            share_to_qr_svg(s, pw, str(base) + ".svg")
            print(f"  ✅ 分片 {s.index}/3 → {base.name}.share / .png / .svg")
        print("=" * 60)
        print("⚠️  请把 3 份分片分散存放在不同位置（不同设备/亲友/纸质打印）")
        print("   任意单一位置泄露 1 份分片不危及主密钥（需 2 份 + 口令）")
        print("   网络存储方永不接触分片——请勿上传分片到任何云端！")

    def _key_recover(self, args):
        if len(args) < 2:
            print("用法: key recover <分片1> <分片2>")
            return
        paths = [Path(p) for p in args[:2]]
        for p in paths:
            if not p.is_file():
                print(f"❌ 分片文件不存在: {p}")
                return

        pw = _read_password("分片恢复口令: ")
        try:
            shares = [share_from_file(p, pw) for p in paths]
        except ValueError as e:
            print(f"❌ {e}")
            return

        try:
            master_key = recover_secret(shares)
        except ValueError as e:
            print(f"❌ 恢复失败: {e}")
            return

        new_pw = _read_password("设置新主密码（至少 8 位）: ")
        if len(new_pw) < 8:
            print("❌ 密码至少 8 位")
            return
        if new_pw != _read_password("确认新主密码: "):
            print("❌ 密码不匹配")
            return

        result = self.identity.restore(master_key, new_pw)
        self._rewire()
        print("✅ 主密钥已恢复，身份重建成功")
        print(f"   DID: {result['did']}")
        print("   提示：可用 sync pull 拉取远端密文数据")

    def _rewire(self):
        """按当前身份（可能已 restore）重建运行时对象。"""
        mk = self.identity.get_master_key()
        self.vault = DataVault(self.identity.data_dir, mk)
        self.acl = LocalACL(self.identity.data_dir / ".meta" / "acl.json", self.identity.did)
        self.revocations = RevocationRegistry(
            self.identity.data_dir / ".meta" / "revocations.json"
        )
        self.usage = UsageTracker(self.identity.data_dir / ".meta" / "usage.json")
        self.verifier = CredentialVerifier(
            revocation_registry=self.revocations,
            usage_tracker=self.usage,
        )
        self.security = SecurityAssessor(self.vault)
        self.udi = UDI(self.vault, acl=self.acl, embedder=self.embedder)
        self._refresh_ai()

    def _cmd_sync(self, cmd):
        """网络双活（成熟期：密文托管，增量同步，多设备迁移）"""
        if len(cmd) < 2:
            self._sync_help()
            return {"usage": True}
        sub = cmd[1].lower()
        if sub == "push":
            return self._sync_push(cmd[2:])
        elif sub == "pull":
            return self._sync_pull(cmd[2:])
        elif sub == "status":
            return self._sync_status(cmd[2:])
        elif sub == "conflicts":
            return self._sync_conflicts(cmd[2:])
        elif sub == "gc":
            return self._sync_gc(cmd[2:])
        self._sync_help()
        return {"usage": True}


    def _sync_help(self):
        print("""
sync 用法（网络双活 — 密文托管，主密钥/明文永不离开本地）：
  sync push [--remote 路径] [--prune]
                              合并同步：上传密文 + 加密清单（自愈：指数退避 + 分块续传 + 版本向量 + 回滚快照）
                              --prune：允许删除远端独有条目（默认保留，无墓碑时不做推断）
  sync pull [--remote 路径]   合并拉取：远端更新覆盖本地、本地更新保留、墓碑落地删除
  sync status [--remote 路径] 对比本地与远端（ahead/behind + 版本向量 + 设备 + 墓碑 + 冲突）
  sync conflicts [--keep ID | --drop ID]   查看/处理并发元数据冲突副本
  sync gc                     清理已被墓碑覆盖的本地密文文件
默认远端：~/.dsai-remote（本地目录模拟，可换对象存储/WebDAV 实现）

合并规则（per ref，两个方向同一套）：
  1) 有墓碑且条目 rev > 墓碑 rev  → 条目复生（删完又改，以编辑为准）
  2) 有墓碑，其余情形             → 移除（墓碑是删除的唯一权威）
  3) rev 大者胜 → updated_at 新者胜 → origin_device 字典序小者胜
  4) 三级都相同但元数据不同       → 落败版本进 sync conflicts，不静默丢弃

同一身份多设备：交替使用时按 sync pull → sync push 顺序（先追平再发布）。
后写者若落后会被明确阻止，不会静默覆盖。各设备身份见 status 的「写入设备」。
    """)

    def _remote_store(self, args):
        remote = None
        i = 0
        while i < len(args):
            if args[i] == "--remote" and i + 1 < len(args):
                remote = args[i + 1]; i += 2
            else:
                print(f"未知参数: {args[i]}")
                return None
        if remote is None:
            remote = Path.home() / ".dsai-remote"
        return FilesystemRemoteStore(remote)

    def _sync_push(self, args):
        prune = "--prune" in args
        args = [a for a in args if a != "--prune"]
        remote = self._remote_store(args)
        if remote is None:
            raise CliError("未找到可用的远端存储", hint="先配置 --remote 路径")
        if self.opts.offline:
            # push 是真实出站（密文也是数据），--offline 必须挡住它，
            # 与 model update 同一把尺子。
            raise policy_denied(
                "sync push 需要往远端写出，已指定 --offline",
                code="E_OFFLINE",
                hint="去掉 --offline 后再同步",
            )
        sync = ResilientSync(NetworkSync(
            self.vault, remote, self.identity.get_master_key()
        ))
        # 整体闸门（v0.9.0）：密文出站也是数据出站，必须持凭证。
        # 逐条判定留给 ``plan()`` 处理 never 档——凭证是「一次授权整次同步」，
        # 一张设备凭证不该被逐条重复校验（那只是把限制变成噪音）。
        sync_decision = self._egress_guard(
            ACTION_SYNC_PUSH, target_type=TARGET_STORAGE, purpose="sync_push",
            target_id=str(getattr(remote, "root", "") or "sync-target"),
        )
        try:
            r = sync.push_resilient(allow_prune=prune)
        except Exception as e:
            raise CliError(f"同步失败: {e}")
        if r.get("blocked"):
            print("\n⚠️  同步被阻止（版本向量冲突）")
            print(f"   原因: {r['reason']}（本地已落后 / 与远端并发）")
            print(f"   本地待上传: {len(r.get('ahead', []))} 条   "
                  f"远端待拉取: {len(r.get('behind', []))} 条")
            print("   处理: 先 `sync pull` 追平远端，再 `sync push` 重传本地新增")
            print(f"   本地版本向量: {r['local_vv']}")
            print(f"   远端版本向量: {r['remote_vv']}")
            # 被拒绝的 push 不能给调用方「成功」的假象：脚本会顺势执行下一步
            raise CliError(
                f"push 被拒绝：{r['reason']}",
                hint="先 sync pull 追平远端，或确认授权合并",
            )

        # never 档的拦截要留痕：否则「策略真的生效了」只存在于这一次的终端输出里
        blocked = r.get("egress_blocked") or []
        gate = self.gate
        for ref in blocked:
            gate.record(
                ACTION_SYNC_PUSH, gate.judge(ACTION_SYNC_PUSH, ref=ref),
                ref=ref, target_type=TARGET_STORAGE,
                purpose="sync_push", result="denied",
            )
        for ref in r.get("egress_retracted") or []:
            gate.record(
                ACTION_SYNC_PUSH, gate.judge(ACTION_SYNC_PUSH, ref=ref),
                ref=ref, target_type=TARGET_STORAGE,
                purpose="sync_push", result="retracted",
            )

        # 放行也要留痕：只记拒绝的话，审计里就只剩「没出去的那些」，
        # 而真正该被追问的恰恰是「出去的那些」。
        self._egress_done(
            ACTION_SYNC_PUSH, sync_decision, target_type=TARGET_STORAGE,
            target_id=str(getattr(remote, "root", "") or "sync-target"),
            purpose="sync_push",
            size=sum((self.vault.get_meta(x) or {}).get("size") or 0
                     for x in (r.get("uploaded") or [])),
            result="ok",
        )

        print("\n☁️  已同步到远端（仅密文 + 加密清单）")
        print(f"   上传: {len(r['uploaded'])} 条   删除: {len(r['deleted'])} 条")
        print(f"   未变: {len(r['unchanged'])} 条   总计: {r['total']} 条")
        if blocked:
            print(f"   🔒 {len(blocked)} 条 never 档未出站（策略禁止，非失败）")
        if r.get("egress_retracted"):
            print(f"   ↩️  撤回 {len(r['egress_retracted'])} 条 never 档历史密文"
                  f"（策略生效前已推送）")
        if r.get("pending_prune"):
            print(f"   ⚠️  保留 {len(r['pending_prune'])} 条远端独有条目（未删除）")
            print("      无墓碑时无法区分「本地已删」与「本地从未有过」，"
                  "确认要清理请 `sync push --prune`")
        if r.get("tombstones"):
            print(f"   🪦 墓碑: {r['tombstones']} 条（删除已随清单传播）")
        if r.get("resurrected"):
            print(f"   ↩️  {len(r['resurrected'])} 条在删除后又被编辑，已复生")
        if r.get("local_deleted"):
            print(f"   🗑️  按远端墓碑移除本地索引 {len(r['local_deleted'])} 条"
                  f"（`sync gc` 清理密文文件）")
        if r.get("conflicts"):
            print(f"   ⚠️  {len(r['conflicts'])} 条元数据冲突已存副本"
                  f"（sync conflicts 查看处理）")
        return r

    def _sync_status(self, args):
        remote = self._remote_store(args)
        if remote is None:
            raise CliError("未找到可用的远端存储", hint="先配置 --remote 路径")

        sync = ResilientSync(NetworkSync(
            self.vault, remote, self.identity.get_master_key()
        ))
        try:
            s = sync.status()
        except Exception as e:
            raise CliError(f"同步状态查询失败: {e}")
        print("\n📊 网络双活状态")
        print(f"   本地: {s['local_count']} 条   远端: {s['remote_count']} 条")
        print(f"   待上传(ahead): {len(s['ahead'])} 条   待拉取(behind): {len(s['behind'])} 条")
        print(f"   已同步: {len(s['synced'])} 条")
        vv = {"ok": "✅ 一致", "stale": "⚠️ 本地落后（建议 sync pull）",
              "conflict": "🔴 并发冲突（须授权合并）"}[s['vv_status']]
        print(f"   版本向量: {vv}")
        local_dev = s["device_id"][:12]
        remote_dev = (s["remote_device_id"] or "(无)")[:12]
        mark = "✅ 同一台" if s["same_device"] else "⚠️ 另一台设备写过"
        print(f"   写入设备: 本地 {local_dev}… / 远端 {remote_dev}… → {mark}")
        if s["behind"]:
            print(f"   远端独有: {len(s['behind'])} 条（pull 可拉平，"
                  f"push --prune 才会删除）")
        if s.get("tombstones"):
            print(f"   墓碑: {s['tombstones']} 条（删除的跨设备权威，"
                  f"不会因对端缺失而复活）")
        if s.get("conflicts"):
            print(f"   ⚠️  元数据冲突副本: {s['conflicts']} 条"
                  f"（sync conflicts 查看；--keep/--drop 处理）")
        blocked = s.get("egress_blocked") or []
        if blocked:
            line = f"   出站策略: 🔒 {len(blocked)} 条 never 档不出本机"
            if s.get("remote_has_never"):
                line += f"（其中 {len(s['remote_has_never'])} 条远端仍有历史密文，push 会撤回）"
            print(line)
        return s


    def _sync_pull(self, args):
        remote = self._remote_store(args)
        if remote is None:
            raise CliError("未找到可用的远端存储", hint="先配置 --remote 路径")
        sync = ResilientSync(NetworkSync(
            self.vault, remote, self.identity.get_master_key()
        ))
        try:
            new_vault = sync.pull_resilient(self.identity.data_dir)
        except RuntimeError as e:
            if "no manifest" in str(e):
                raise not_found(
                    "远端还没有清单（这个远端从未被推送过）",
                    hint="在本机先 `sync push` 建立清单；新设备迁移则确认 --remote 指向正确",
                )
            raise CliError(f"拉取失败: {e}")
        except Exception as e:
            raise CliError(f"拉取失败: {e}")

        self.vault = new_vault
        self.security = SecurityAssessor(self.vault)
        self.udi = UDI(self.vault, acl=self.acl, embedder=self.embedder)
        self._refresh_ai()
        total = self.vault.stats()['total_items']
        print("\n✅ 已从远端拉取并重建保险箱")
        print(f"   条目数: {total}")
        return {"total_items": total}


    def _sync_conflicts(self, args):
        """并发元数据冲突：查看 + 采用落败版本 / 丢弃副本。"""
        action, cid = None, None
        i = 0
        while i < len(args):
            if args[i] in ("--keep", "--drop") and i + 1 < len(args):
                action = args[i][2:]
                try:
                    cid = int(args[i + 1])
                except ValueError:
                    raise usage_error(f"--{action} 需要一个数字 ID")
                i += 2
            else:
                raise usage_error(f"未知参数: {args[i]}")

        if action == "keep":
            rows = {r["id"]: r for r in self.vault.list_conflicts()}
            if cid not in rows:
                raise not_found(f"冲突副本不存在: {cid}")
            meta = dict(rows[cid]["loser_meta"])
            current = self.vault.get_meta(meta.get("ref") or "") or {}
            # 采用落败版本 = 一次新的本地编辑，rev 必须超过双方，否则下一次
            # 同步又会把它判给对面
            meta["rev"] = max(int(current.get("rev") or 0),
                              int(meta.get("rev") or 0)) + 1
            meta["updated_at"] = now_ts()
            meta["origin_device"] = self.vault.device_id
            self.vault.apply_meta(meta)
            self.vault.drop_conflict(cid)
            print(f"✅ 已采用冲突副本 {cid} 的版本（rev={meta['rev']}，"
                  f"下次 push 生效）")
            return {"action": "keep", "id": cid, "rev": meta["rev"]}

        if action == "drop":
            if not self.vault.drop_conflict(cid):
                raise not_found(f"冲突副本不存在: {cid}")
            print(f"✅ 已丢弃冲突副本 {cid}（保留当前版本）")
            return {"action": "drop", "id": cid}

        rows = self.vault.list_conflicts()
        if not rows:
            print("\n没有未处理的元数据冲突副本。")
            return {"count": 0, "conflicts": []}

        print(f"\n⚠️  {len(rows)} 条元数据冲突副本（落败版本，未丢弃）")
        for r in rows:
            loser = r["loser_meta"]
            print(f"   #{r['id']} {r['ref'][:16]}… 落败设备 "
                  f"{(r['loser_device'] or '(未知)')[:12]}…  "
                  f"path={loser.get('path')} name={loser.get('name') or '-'} "
                  f"policy={loser.get('egress_policy')} rev={loser.get('rev')}")
        print("   处理: sync conflicts --keep <ID>（采用该版本）"
              " / --drop <ID>（保留当前版本）")
        return {"count": len(rows), "conflicts": rows}


    def _sync_gc(self, args):
        """清理已被墓碑覆盖、但密文仍留着的本地文件。

        墓碑落地的删除只摘索引不擦密文（数据本来就有另一份，没必要在
        pull 时长时间做密码学擦除）。这里统一收尾，让「删了」在磁盘上也
        看得见——留着孤立的密文文件不算泄露，但会让「删干净了没有」说不清。
        """
        if args:
            raise usage_error("用法: sync gc")
        tombs = self.vault.list_tombstones()
        live = {it["ref"] for it in self.vault.query()}
        removed, freed = [], 0
        for ref in sorted(tombs):
            if ref in live:
                continue
            path = self.vault.raw_dir / ref[:2] / ref[2:]
            if path.is_file():
                freed += path.stat().st_size
                path.unlink()
                removed.append(ref)

        print(f"\n🧹 已清理 {len(removed)} 个孤儿密文文件"
              f"（释放 {self._format_size(freed)}）")
        return {"removed": len(removed), "refs": removed, "freed": freed}


    def _cmd_search(self, cmd):
        """搜索。

        ``--limit N`` 只截断返回条数，不改变匹配规则；不传就返回全部命中。
        v0.7 的本地 Web UI 需要上限，但 shell 里的旧用法（``search 关键词``）
        必须原样可用——所以关键词仍按原样拼接，只额外剥掉这一个可选参数。
        """
        limit = self._flag_value(cmd, "--limit")
        words = []
        skip = False
        for arg in cmd[1:]:
            if skip:
                skip = False
                continue
            if arg == "--limit":
                skip = True
                continue
            if arg.startswith("--limit="):
                continue
            words.append(arg)
        if not words:
            raise usage_error("用法: search <关键词> [--limit N]")

        query = " ".join(words)
        results = list(self.udi.search(query))
        total = len(results)
        if limit is not None:
            try:
                results = results[:max(0, int(limit))]
            except ValueError:
                raise usage_error(f"--limit 需要整数: {limit}")

        print(f"\n找到 {total} 条结果" + (f"（显示前 {len(results)} 条）" if len(results) < total else ":"))
        for item in results:
            pii = item.get('pii') or []
            pii_tag = f" [PII:{','.join(pii)}]" if pii else ""
            score = f" (score={item['score']})" if 'score' in item else ""
            print(f"   {item['ref'][:16]}... [{item['schema']}] "
                  f"({item['classification']}){pii_tag}{score}")

        return {"query": query, "results": results, "count": len(results),
                "total": total}


    def _cmd_model(self, cmd):
        """本地模型管理：model list/status/update/import/export。"""
        if len(cmd) < 2 or cmd[1] not in ("list", "status", "update",
                                          "import", "export"):
            print("用法: model list | model status [名称] | model update")
            print("      model export <名称...> --out <zip|目录> [--force]")
            print("      model import <zip|目录> [--force]")
            print("说明: AI 能力随数据量自动解锁，模型权重随版本更新下发（非用户自选）。")
            print("      model update 按当前能力阶梯补齐所需模型（需联网）。")
            print("      model import/export 走离线包：全程不出站，断网可完成安装。")
            return

        store = ModelStore()
        sub = cmd[1]

        if sub == "list":
            print("\n可用模型：")
            models = store.list_models()
            for name, info in models.items():
                mark = "✅" if info["ready"] else "⬇️"
                print(f"  {mark} {name} [{info['kind']}] {info['description']}")
            return {"models": models}

        if sub == "status":
            name = cmd[2] if len(cmd) > 2 else "minilm"
            try:
                st = store.status(name)
            except KeyError as e:
                raise not_found(str(e))
            print(f"\n模型 {name} 就绪: {'✅ 是' if st['ready'] else '❌ 否'}")
            print(f"  已就绪: {', '.join(st['present']) or '(无)'}")
            print(f"  缺失:   {', '.join(st['missing']) or '(无)'}")
            return {"name": name, **st}

        if sub == "export":
            return self._model_export(store, cmd[2:])

        if sub == "import":
            return self._model_import(store, cmd[2:])

        # update：按当前能力阶梯补齐所需模型
        decision = self.gate.judge(
            ACTION_MODEL_UPDATE, policy=POLICY_GATED,
            target_type=TARGET_MODEL, purpose="model_download",
        )
        if not decision["allowed"]:
            self.gate.record(
                ACTION_MODEL_UPDATE, decision, target_type=TARGET_MODEL,
                purpose="model_download", result="denied",
            )
            if decision["reason_code"] == "E_OFFLINE":
                # 这是全库最容易踩的联网动作，--offline 的提示要直接给出替代路径
                raise policy_denied(
                    "model update 需要联网下载权重，已指定 --offline",
                    code="E_OFFLINE",
                    hint="改用离线包：下载 dsai-models-*.zip 后执行 model import <路径>",
                )
            raise self._deny(decision, ACTION_MODEL_UPDATE)
        return self._model_update(store, decision)


    def _model_update(self, store, decision=None):
        """按当前数据量阶梯补齐所需模型（非用户自选，随阶梯升级）。

        每次真正发请求前过闸门的域名白名单：不在注册表镜像域名内的地址根本
        不会建立连接。``guard`` 抛的是 CLI 策略错误，不是网络错误——所以它
        不会触发镜像回退，也不会被计成 ``failed``。
        """
        tier = self.ai.tier
        wanted = ["bge-small-zh"]          # 语义搜索基线，始终需要
        if tier in ("l1", "l2"):
            wanted.append("qwen2.5-0.5b")  # 轻量神经
        if tier == "l2":
            wanted.append("qwen2.5-7b")    # 深度神经

        tier_label = {"l0": "L0 规则引擎", "l1": "L1 轻量神经", "l2": "L2 深度神经"}
        print(f"\n当前能力阶梯: {tier_label.get(tier, tier)}")
        print(f"所需模型: {', '.join(wanted)}")

        hosts = store.mirror_hosts()
        gate = self.gate

        def _guard(url):
            d = gate.check_host(ACTION_MODEL_UPDATE, url, hosts,
                                purpose="model_download")
            if not d["allowed"]:
                raise policy_denied(d["polreason"], code=d["reason_code"],
                                    hint="只允许模型注册表内的镜像域名")

        def _progress(fn, done, total):
            if total:
                print(f"\r  ⬇️ {fn}: {done}/{total} ({min(100, int(done * 100 / total))}%)", end="")
            else:
                print(f"\r  ⬇️ {fn}: {done} bytes", end="")

        result = {"tier": tier, "wanted": wanted, "downloaded": [], "failed": [],
                  "egress": {"policy": POLICY_GATED,
                             "enforced": bool(decision.get("enforced")) if decision else False,
                             "hosts": sorted(hosts)}}
        for name in wanted:
            if store.is_ready(name):
                print(f"  ✅ {name} 已就绪")
                continue
            print(f"  开始下载 {name}（镜像回退）...")
            try:
                res = store.pull(name, progress=_progress, guard=_guard)
            except (KeyError, ValueError) as e:
                print(f"\n❌ {e}")
                result["failed"].append({"model": name, "error": str(e)})
                continue
            print()
            if res["downloaded"]:
                print(f"  ✅ 已下载: {', '.join(res['downloaded'])}")
                result["downloaded"].extend(res["downloaded"])
                # 留痕：字节数取实际落盘大小（不是 Content-Length），
                # 这样「下载了多少」是账实相符的，而不是对方自称的
                size = sum(
                    f.stat().st_size for f in store.model_path(name).rglob("*")
                    if f.is_file()
                )
                gate.record(
                    ACTION_MODEL_UPDATE, decision or gate.judge(
                        ACTION_MODEL_UPDATE, policy=POLICY_GATED,
                        target_type=TARGET_MODEL, purpose="model_download",
                    ),
                    target_id=name, target_type=TARGET_MODEL,
                    purpose="model_download", size=size,
                )
            if res["failed"]:
                for f in res["failed"]:
                    print(f"  ❌ {f['file']}: {f['error']}")
                result["failed"].extend(res["failed"])
        print("完成。")
        return result

    def _model_export(self, store, args):
        """model export <名称...> --out <zip|目录> [--force]

        打包是本地读写，**不是出站动作**：权重是公开产物，拷给别人不属于
        「把用户数据递出去」，所以不过 ``EgressGate``，也不写 ``egress_log``。
        """
        names, out, force = [], None, False
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--out" and i + 1 < len(args):
                out = args[i + 1]; i += 2
            elif a == "--force":
                force = True; i += 1
            elif a.startswith("--"):
                raise usage_error(f"未知参数: {a}")
            else:
                names.append(a); i += 1

        if not names or not out:
            raise usage_error("用法: model export <名称...> --out <zip|目录> [--force]")

        try:
            r = store.export_package(names, out, overwrite=force)
        except KeyError as e:
            raise not_found(str(e))
        except FileExistsError as e:
            raise usage_error(str(e))
        except ValueError as e:
            raise CliError(str(e), hint="先让模型在本机就绪（model update 或导入已有包）")
        except OSError as e:
            raise CliError(f"打包失败: {e}")

        print(f"\n📦 离线包已生成: {r['out']}（{r['kind']}）")
        for name, info in r["models"].items():
            print(f"   {name}: {info['files']} 个文件 / "
                  f"{self._format_size(info['bytes'])}")
        print(f"   合计: {self._format_size(r['total_bytes'])}")
        print("   清单: MANIFEST.sha256（可用 sha256sum -c 独立复核）")
        return r

    def _model_import(self, store, args):
        """model import <zip|目录> [--force]

        导包同样不出站：校验 ``MANIFEST.sha256`` 后落到本地模型目录。全部
        文件校验通过才写入正式路径，半途失败不会留下半新半旧的模型目录。
        """
        path, force = None, False
        for a in args:
            if a == "--force":
                force = True
            elif a.startswith("--"):
                raise usage_error(f"未知参数: {a}")
            elif path is None:
                path = a
            else:
                raise usage_error("model import 只接受一个包路径")

        if not path:
            raise usage_error("用法: model import <zip|目录> [--force]")

        try:
            r = store.import_package(path, force=force)
        except FileNotFoundError as e:
            raise not_found(str(e))
        except ValueError as e:
            raise CliError(f"离线包不可用: {e}",
                           hint="确认包完整、未被改动；损坏的包一律拒绝")
        except OSError as e:
            raise CliError(f"导入失败: {e}")

        print(f"\n📥 已从 {r['source']} 导入")
        print(f"   写入: {len(r['written'])} 个文件   跳过（已一致）: "
              f"{len(r['skipped'])} 个")
        for name, st in r["models"].items():
            mark = "✅ 就绪" if st["ready"] else f"❌ 仍缺 {', '.join(st['missing'])}"
            print(f"   {name}: {mark}")
        if r["unknown"]:
            print(f"   ⚠️  包内有本版不认识的模型: {', '.join(r['unknown'])}"
                  f"（已导入，当前版本用不上）")
        if any(not st["ready"] for st in r["models"].values()):
            # 导入「成功」但模型仍不可用，不能给调用方一个干净的 0
            raise partial_error(
                "部分模型导入后仍未就绪",
                hint="包内文件不全：换完整包，或在该模型上重跑 model update",
            )
        return r


    def _cmd_llm(self, cmd):
        """本地 LLM 能力阶梯状态：llm status"""
        if len(cmd) >= 2 and cmd[1] == "status":
            ai = self.ai or LocalLLM()
            tier_label = {"l0": "L0 规则引擎", "l1": "L1 轻量神经", "l2": "L2 深度神经"}
            item_count = ai.item_count if ai.item_count is not None else 0
            print(f"\n能力阶梯: {tier_label.get(ai.tier, ai.tier)}（数据量 {item_count} 条，随数据量自动解锁）")
            print(f"  LLM 后端: {ai.backend_name}")
            print(f"  神经模型: {'✅ 是' if ai.is_neural else '❌ 否（规则兜底）'}")
            print(f"  纯本地:   {'✅ 是' if ai.is_local else '❌ 否'}")
            store = ModelStore()
            try:
                st = store.status("qwen2.5-0.5b")
            except KeyError:
                st = {"ready": False, "present": [], "missing": []}
            print(f"  Qwen2.5-0.5B 权重: {'✅ 就绪' if st['ready'] else '❌ 未就绪（随版本更新下发）'}")
            return {
                "tier": ai.tier,
                "tier_label": tier_label.get(ai.tier, ai.tier),
                "item_count": item_count,
                "backend": ai.backend_name,
                "neural": ai.is_neural,
                "local": ai.is_local,
                "qwen_ready": st["ready"],
            }
        raise usage_error("用法: llm status")

    def _cmd_analyze(self):
        """深度分析：跨条目关联，产出可解释报告"""
        if self.udi is None:
            raise auth_error("请先登录")
        analyzer = DeepAnalyzer(self.vault, llm=self.ai, embedder=self.embedder)
        report = analyzer.analyze()
        text = analyzer.format_report(report)
        print("\n" + text)
        return report

    def _cmd_insights(self):
        """个性化洞察：主动建议（含血缘）"""
        if self.udi is None:
            raise auth_error("请先登录")
        analyzer = DeepAnalyzer(self.vault, llm=self.ai, embedder=self.embedder)
        insights = analyzer.suggest()
        text = analyzer.format_insights(insights)
        print("\n" + text)
        return insights

    # ---- v0.8.0 提炼层：问答 / 实体 / 周期回顾 ----
    #
    # 三块能力都先有命令、再有视图（UI 走 /api/ask 调同一入口）。命令层不认识
    # 规则细节，规则在 dsai.ai.kg / qa / review 里，这里只做参数解析与排版。

    def _require_vault(self):
        if self.udi is None:
            raise auth_error("请先登录")

    def _kbget(self):
        """实体库懒加载：不用 ask/entity 的人不该为它付构造成本。"""
        if self._kb is None:
            from dsai.ai.kg import KnowledgeBase
            self._kb = KnowledgeBase(self.vault)
        return self._kb

    @staticmethod
    def _collect_flag(cmd, flag):
        """收集可重复出现的 flag（``--add A --add B``）。"""
        out = []
        for i, tok in enumerate(cmd):
            if tok == flag and i + 1 < len(cmd):
                out.append(cmd[i + 1])
            elif tok.startswith(flag + "="):
                out.append(tok.split("=", 1)[1])
        return out

    def _cmd_ask(self, cmd):
        """知识库问答：语义 + 实体 + 关键词混合召回；有模型才生成。"""
        self._require_vault()
        positionals = self._positionals(cmd, valued_flags=("--top-k",))
        question = " ".join(positionals).strip()
        if not question:
            raise usage_error("用法: ask <问题> [--top-k N] [--no-llm]",
                              hint='例：dsai ask "腾讯那份合同的金额是多少"')
        raw_k = self._flag_value(cmd, "--top-k", "8") or "8"
        try:
            top_k = int(raw_k)
        except ValueError:
            raise usage_error(f"--top-k 需要整数: {raw_k}")
        if not 1 <= top_k <= 50:
            raise usage_error("--top-k 取值 1-50")

        from dsai.ai.qa import AskEngine

        engine = AskEngine(self.vault, llm=self.ai, embedder=self.embedder,
                           kb=self._kbget(), top_k=top_k)
        result = engine.ask(question, top_k=top_k,
                            allow_llm=("--no-llm" not in cmd))
        if not result.get("ok"):
            raise not_found(result.get("note") or "无法回答这个问题",
                            hint="先导入一些数据：dsai import <目录>")
        self._print_ask(result)
        return result

    def _print_ask(self, r):
        print()
        if r["mode"] == "generated":
            print(f"💡 {r['answer']}\n")
            if r["claims"]:
                print("   依据：")
                for c in r["claims"]:
                    srcs = ", ".join(x[:8] for x in c["refs"])
                    print(f"   · {c['text'][:80]}  ← {srcs}")
                print()
        else:
            print("📚 检索结果（本机无生成模型，未生成任何文字）：")
            print("")
            print(r["digest"] or "   （没有匹配的条目）")
            print("")

        for w in r["warnings"]:
            print(f"   ⚠️  {w}")

        if r["evidence"]:
            print(f"   证据 {len(r['evidence'])} 条：")
            for ev in r["evidence"]:
                ch = "/".join(ev["channels"])
                print(f"   [{ev['ref8']}] {ev['name'] or '(未命名)'}"
                      f"  {ev['path']}  ← {ch}")
            print("")

    # ---- entity ----

    def _cmd_entity(self, cmd):
        self._require_vault()
        if len(cmd) < 2:
            self._entity_help()
            return None
        sub = cmd[1].lower()
        # 子命令保留在首位：``_positionals`` 一律跳过 cmd[0]，传 ``cmd[2:]``
        # 会把真正的第一个位置参数也一起跳过。
        rest = cmd[1:]

        if sub == "extract":
            return self._entity_extract(rest)
        if sub in ("list", "ls"):
            return self._entity_list(rest)
        if sub in ("show", "info"):
            return self._entity_show(rest)
        if sub in ("related", "rel"):
            return self._entity_related(rest)
        if sub == "graph":
            return self._entity_graph(rest)
        if sub in ("correct", "fix"):
            return self._entity_correct(rest)
        if sub in ("corrections", "log"):
            return self._entity_corrections(rest)
        raise usage_error(f"未知 entity 子命令: {sub}",
                          hint="extract / list / show / related / graph / correct / corrections")

    def _entity_help(self):
        print("""
实体与关系（提炼层）：
  entity extract [--all] [--ref <引用>] [--dry-run]
                          抽取实体（默认只补未抽取的条目，--all 全量重抽）
  entity list [--kind 人|组织|金额|日期] [--limit N]
                          列出实体（按关联条目数排序）
  entity show <名称> [--kind K] [--limit N]
                          一个实体的全貌：提及它的条目 + 共现实体 + 显式引用
  entity related <名称> [--limit N]      与它最常一起出现的实体
  entity graph [--limit N] [--min-shared N]   全局最强共现关系
  entity correct <引用> [--add 名称[:类别]] [--remove 名称] [--note 说明]
                          人工纠正（加/删关系，全部留痕；删过的不会被重抽加回）
  entity corrections [--limit N]          查看纠正记录
""")

    def _entity_extract(self, rest):
        kb = self._kbget()
        dry = "--dry-run" in rest
        raw_limit = self._flag_value(rest, "--limit", "") or ""
        limit = int(raw_limit) if raw_limit.isdigit() else None

        if "--ref" in rest or any(t.startswith("--ref=") for t in rest):
            ref_arg = self._flag_value(rest, "--ref", "") or ""
            ref = self._resolve_ref(ref_arg) if ref_arg else None
            if ref is None:
                raise not_found(f"数据不存在: {ref_arg}")
            one = kb.extract_ref(ref, dry_run=dry)
            if dry:
                print(f"\n引用: {ref[:16]}...")
                print("  " + ("、".join(
                    f"{e['name']}({kind_label(e['kind'])})"
                    for e in one["entities"]) or "（未识别到实体）"))
            else:
                print(f"\n✅ 已抽取: {ref[:16]}...  "
                      f"实体 {one.get('linked', 0)} 个，显式引用 {len(one.get('refs') or [])} 个")
                if one.get("dangling_refs"):
                    print(f"   ⚠️  {one['dangling_refs']} 处引用指向不存在的条目，已跳过")
            return one

        if "--all" in rest:
            refs = [it["ref"] for it in self.vault.query()]
            results = [kb.extract_ref(r, dry_run=dry) for r in refs]
            summary = {
                "scanned": len(refs),
                "extracted": sum(1 for r in results if r.get("reason") == "extracted"),
                "skipped_non_text": sum(
                    1 for r in results if r.get("reason") == "not_textual"),
                "entities": sum(len(r.get("entities") or []) for r in results),
                "dry_run": dry,
            }
            if not dry:
                self.vault.prune_orphan_entities()
        else:
            summary = kb.extract_missing(limit=limit, dry_run=dry)

        stats = self.vault.entity_stats()
        print(f"\n🧩 抽取{'预演' if dry else '完成'}：扫描 {summary['scanned']} 条，"
              f"识别 {summary['entities']} 个实体"
              + (f"，跳过非文本 {summary['skipped_non_text']} 条"
                 if summary["skipped_non_text"] else ""))
        if dry:
            for row in summary.get("details") or []:
                if row.get("entities"):
                    names = "、".join(f"{e['name']}" for e in row["entities"])
                    print(f"   {row['ref'][:8]}: {names}")
        else:
            kinds = "、".join(f"{kind_label(k)} {v}"
                             for k, v in stats["by_kind"].items())
            print(f"   实体库：{stats['entities']} 个（{kinds or '空'}），"
                  f"关系 {stats['links']} 条")
        summary["stats"] = stats
        return summary

    def _entity_list(self, rest):
        kind = self._kind_arg(self._flag_value(rest, "--kind", "") or "")
        raw = self._flag_value(rest, "--limit", "50") or "50"
        limit = int(raw) if raw.isdigit() else 50
        rows = self.vault.list_entities(kind=kind, limit=limit)
        stats = self.vault.entity_stats()
        print(f"\n🧩 实体 {stats['entities']} 个 / 关系 {stats['links']} 条"
              f"（人工 {stats['manual_links']}）"
              + (f" / 纠正 {stats['corrections']} 次" if stats["corrections"] else ""))
        if not rows:
            print("   （还没有实体，先跑 dsai entity extract）")
        for ent in rows:
            print(f"   {kind_label(ent['kind']):<4} {ent['name']:<24} "
                  f"{ent['item_count']} 条")
        return {"entities": rows, "stats": stats}

    def _entity_show(self, rest):
        if not rest:
            raise usage_error("用法: entity show <名称>")
        name = self._positionals(rest, valued_flags=("--kind", "--limit"))[0]
        kind = self._kind_arg(self._flag_value(rest, "--kind", "") or "")
        raw = self._flag_value(rest, "--limit", "50") or "50"
        limit = int(raw) if raw.isdigit() else 50
        res = self._kbget().show(name, kind=kind, limit=limit)
        if not res.get("ok"):
            if res.get("reason") == "ambiguous":
                msg = "、".join(f"{c['name']}({kind_label(c['kind'])})"
                               for c in res["candidates"])
                raise usage_error(f"实体名有歧义：{msg}", hint="用 --kind 指定类别")
            raise not_found(f"未找到实体: {name}", hint="先跑 dsai entity extract")
        ent = res["entity"]
        print(f"\n🧩 {ent['name']}  （{kind_label(ent['kind'])}，"
              f"{res['item_count']} 条）")
        if res["items"]:
            print("\n   提及它的条目：")
            for it in res["items"]:
                mark = "✎" if it.get("source") == "manual" else " "
                print(f"  {mark} [{it['ref'][:8]}] {it['name'] or '(未命名)'}"
                      f"  {it['path']}  {it['created'][:10]}")
        if res["related"]:
            print("\n   常一起出现：")
            for r in res["related"]:
                print(f"   · {r['name']}（{kind_label(r['kind'])}）"
                      f"  共同条目 {r['shared']}")
        if res["out_refs"]:
            print("\n   它引用了：")
            for r in res["out_refs"]:
                print(f"   · {(r['from_name'] or r['from'][:8])} → {r['to'][:8]}")
        if res["in_refs"]:
            print("\n   引用它的：")
            for r in res["in_refs"]:
                print(f"   · {r['from'][:8]} → {(r['to_name'] or r['to'][:8])}")
        print()
        return res

    def _entity_related(self, rest):
        if not rest:
            raise usage_error("用法: entity related <名称>")
        name = self._positionals(rest, valued_flags=("--kind", "--limit"))[0]
        kind = self._kind_arg(self._flag_value(rest, "--kind", "") or "")
        raw = self._flag_value(rest, "--limit", "10") or "10"
        limit = int(raw) if raw.isdigit() else 10
        res = self._kbget().related(name, kind=kind, limit=limit)
        if not res.get("ok"):
            if res.get("reason") == "ambiguous":
                msg = "、".join(c["name"] for c in res["candidates"])
                raise usage_error(f"实体名有歧义：{msg}", hint="用 --kind 指定类别")
            raise not_found(f"未找到实体: {name}")
        print(f"\n🧩 {res['entity']['name']} 的关联实体：")
        if not res["related"]:
            print("   （没有共现实体——这条数据可能只被提及一次）")
        for r in res["related"]:
            print(f"   · {r['name']}（{kind_label(r['kind'])}）共同条目 {r['shared']}")
        print()
        return res

    def _entity_graph(self, rest):
        raw = self._flag_value(rest, "--limit", "20") or "20"
        limit = int(raw) if raw.isdigit() else 20
        raw_min = self._flag_value(rest, "--min-shared", "2") or "2"
        min_shared = int(raw_min) if raw_min.isdigit() else 2
        rows = self._kbget().graph(limit=limit, min_shared=min_shared)
        print(f"\n🕸️  共现关系（≥{min_shared} 条共同条目）：")
        if not rows:
            print("   （没有达到阈值的关系；可用 --min-shared 1 放宽）")
        for r in rows:
            print(f"   {r['a']['name']}（{kind_label(r['a']['kind'])}）"
                  f" ⟷ {r['b']['name']}（{kind_label(r['b']['kind'])}）"
                  f"  {r['shared']} 条")
        print()
        return {"relations": rows, "min_shared": min_shared}

    def _entity_correct(self, rest):
        if not rest:
            raise usage_error("用法: entity correct <引用> --add 名称[:类别] [--remove 名称]")
        ref_arg = self._positionals(rest, valued_flags=("--add", "--remove", "--note"))[0]
        ref = self._resolve_ref(ref_arg)
        if ref is None:
            raise not_found(f"数据不存在: {ref_arg}")
        adds = self._collect_flag(rest, "--add")
        removes = self._collect_flag(rest, "--remove")
        note = self._flag_value(rest, "--note", "") or ""
        if not adds and not removes:
            raise usage_error("至少给一个 --add 或 --remove")

        res = self._kbget().correct(ref, add=adds, remove=removes, note=note)
        print(f"\n✎ 已纠正 {ref[:16]}...")
        for a in res["added"]:
            print(f"   + {a['name']}（{kind_label(a['kind'])}）")
        for r in res["removed"]:
            print(f"   - {r['name']}（{kind_label(r['kind'])}）")
        for e in res["errors"]:
            print(f"   ⚠️  {e}")
        if note:
            print(f"   备注：{note}")
        print("   （已留痕，可用 dsai entity corrections 查看）")
        return res

    def _entity_corrections(self, rest):
        raw = self._flag_value(rest, "--limit", "50") or "50"
        limit = int(raw) if raw.isdigit() else 50
        rows = self.vault.list_corrections(limit=limit)
        print(f"\n📝 纠正记录 {len(rows)} 条：")
        if not rows:
            print("   （暂无）")
        for r in rows:
            d = r.get("detail") or {}
            action = "＋" if r["action"] == "add" else "－"
            print(f"   {action} {d.get('name', '?')}（{kind_label(d.get('kind', ''))}）"
                  f"  ref {str(r['ref'])[:8]}  {r['ts']}"
                  + (f"  「{d.get('note')}」" if d.get("note") else ""))
        print()
        return {"corrections": rows}

    @staticmethod
    def _kind_arg(value: str):
        if not value:
            return None
        v = value.strip()
        return kind_label(v, reverse=True) or (v if v in
                                                    ("person", "org", "money", "date")
                                                    else None)

    # ---- review ----

    def _cmd_review(self, cmd):
        """周期回顾：一段时间内的增量摘要，可导出 Markdown。"""
        self._require_vault()
        from dsai.ai.review import ReviewBuilder

        period = "week"
        if "--month" in cmd:
            period = "month"
        elif "--quarter" in cmd:
            period = "quarter"

        raw_days = self._flag_value(cmd, "--days", "") or ""
        days = int(raw_days) if raw_days.isdigit() else None
        if days is not None:
            period = f"{days}d"

        builder = ReviewBuilder(self.vault, kb=self._kbget())
        report = builder.build(period=period, days=days)
        md = builder.to_markdown(report)

        out = self._flag_value(cmd, "--out", "") or ""
        if out:
            target = Path(out).expanduser()
            if target.parent and not target.parent.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(md, encoding="utf-8")
            print(f"\n📄 已导出：{target}")
            print(f"   窗口 {report['start']} → {report['end']}，"
                  f"新增 {report['added']} 条")
        else:
            print("\n" + md)

        result = dict(report)
        result["out"] = str(out) if out else ""
        result["markdown_chars"] = len(md)
        return result


    def _cmd_classify(self, cmd):
        """AI分类测试"""
        if len(cmd) > 1:
            text = " ".join(cmd[1:])
        elif self.non_interactive:
            raise usage_error("用法: classify <文本>")
        else:
            text = input("输入文本: ")

        scores = self.ai.classify(text)
        print("\n分类结果:")
        for cls, score in sorted(scores.items(), key=lambda x: -x[1]):
            bar = "█" * int(score * 20)
            print(f"   {cls:<12} {bar:<20} {score:.2%}")
        return {"text": text, "scores": scores}


        sensitive = self.ai.detect_sensitive(text)
        if sensitive:
            print("\n⚠️  敏感信息:")
            for f in sensitive:
                print(f"   {f['type']} (置信度: {f['confidence']})")
            masked = self.ai.mask_sensitive(text)
            print("\n🛡️  脱敏后:")
            print(f"   {masked[:200]}")

        summary = self.ai.summarize(text)
        print(f"\n摘要: {summary}")

    def _export_name(self, meta, ref):
        """导出时的文件名：有原名用原名，没有才退回 ``export_<ref8>.bin``。

        旧数据没有 ``name`` 列——不能凭空编一个，否则导出结果看起来像新数据。
        保持旧命名还有个隐性好处：既有脚本里写死的 ``export_*.bin`` 不会突然
        消失（路线图 §3.2 明确要求不破坏旧脚本）。
        """
        name = (meta or {}).get("name") or ""
        if name:
            return vpath.safe_segment(name, fallback=f"export_{ref[:8]}.bin")
        return f"export_{ref[:8]}.bin"

    def _cmd_export(self, cmd):
        """导出数据。

        - ``export <引用> [路径|--out 路径]``：单条，有原名则恢复原名与扩展名
        - ``export --tree <目录> [--from /子目录]``：按 ``path`` 还原真实目录树
        - ``export --flat <目录>``：全部平铺到一个目录（v0.5 行为）
        """
        tree_out = self._flag_value(cmd, "--tree")
        flat_out = self._flag_value(cmd, "--flat")
        if tree_out or flat_out:
            return self._export_bulk(
                tree_out or flat_out,
                tree=bool(tree_out),
                from_path=self._flag_value(cmd, "--from"),
            )

        positionals = self._positionals(cmd, valued_flags=("--out",))
        if not positionals:
            raise usage_error(
                "用法: export <引用> [路径] | export --tree <目录> [--from /子目录] | "
                "export --flat <目录>"
            )

        ref = self._resolve_ref(positionals[0])
        if ref is None:
            raise not_found(f"数据不存在: {positionals[0]}")

        meta = self.vault.get_meta(ref) or {}
        raw_out = positionals[1] if len(positionals) > 1 else self._flag_value(cmd, "--out")

        if raw_out:
            target = Path(raw_out)
            if target.is_dir() or raw_out.endswith(("/", "\\")):
                target = target / self._export_name(meta, ref)
        else:
            target = Path(self._export_name(meta, ref))

        # 先过闸门再解密：never 档连明文都不该被读出来，更不用说落盘
        decision = self._egress_guard(
            ACTION_EXPORT, ref=ref, target_type=TARGET_HUMAN,
            purpose=f"export_file:{target.name}",
        )

        data = self.udi.read(ref)
        if data is None:
            raise not_found(f"数据不存在: {positionals[0]}")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self._egress_done(ACTION_EXPORT, decision, ref=ref, target_id=str(target),
                          purpose="export_file", size=len(data))

        print(f"✅ 已导出到: {target}")
        return {
            "ref": ref,
            "name": meta.get("name") or "",
            "path": str(target),
            "size": len(data),
            "mime": meta.get("mime"),
            "egress_policy": decision.get("policy"),
            "enforced": decision.get("enforced"),
        }

    def _export_bulk(self, out_dir, tree: bool = True, from_path=None):
        """批量导出。目录结构来自 ``path`` 元数据，不是真实文件系统。"""
        base = Path(out_dir).expanduser()
        if base.exists() and not base.is_dir():
            raise usage_error(f"目标已存在且不是目录: {base}")

        scope = vpath.ROOT
        if from_path:
            try:
                scope = vpath.normalize(from_path)
            except vpath.PathError as exc:
                raise usage_error(str(exc))

        items = list(self.vault.query())
        if scope != vpath.ROOT:
            items = [it for it in items if vpath.is_under(it["path"], scope)]

        if not items:
            raise not_found(f"{scope} 下没有可导出的条目")

        used = set()
        written = []
        blocked = []
        for it in items:
            relative = it["path"]
            if scope != vpath.ROOT and relative != scope:
                relative = relative[len(scope):] or vpath.ROOT

            parts = [] if (not tree or relative == vpath.ROOT) else [
                vpath.safe_segment(seg) for seg in vpath.split(relative)
            ]
            name = self._export_name(it, it["ref"])

            target = base.joinpath(*parts, name)
            # 同目录同名（不同内容、不同 ref）只能加序号，覆盖等于丢数据
            counter = 2
            while str(target) in used:
                stem, dot, ext = name.rpartition(".")
                target = base.joinpath(*parts, f"{stem}-{counter}.{ext}")
                counter += 1
            used.add(str(target))

            # 批量导出不能「因为一条 never 就整体失败」，也不能默默跳过：
            # 跳过要报出来，一条都没导出才是整体拒绝。
            decision = self.gate.judge(
                ACTION_EXPORT, ref=it["ref"], target_type=TARGET_HUMAN,
                purpose="export_tree" if tree else "export_flat",
            )
            if not decision["allowed"]:
                self.gate.record(
                    ACTION_EXPORT, decision, ref=it["ref"],
                    target_type=TARGET_HUMAN, purpose="export_bulk", result="denied",
                )
                blocked.append({
                    "ref": it["ref"],
                    "name": it.get("name") or "",
                    "path": it.get("path") or "/",
                    "reason_code": decision["reason_code"],
                })
                continue

            data = self.udi.read(it["ref"])
            if data is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self._egress_done(ACTION_EXPORT, decision, ref=it["ref"],
                              target_id=str(target), purpose="export_bulk",
                              size=len(data))
            written.append({"ref": it["ref"], "path": str(target), "size": len(data)})

        if blocked and not written:
            names = ", ".join(b["name"] or b["ref"][:8] for b in blocked[:3])
            more = " 等" if len(blocked) > 3 else ""
            raise policy_denied(
                f"{len(blocked)} 条均为 never 档，未导出：{names}{more}",
                hint="egress policy 查看/调整档位",
            )

        print(f"✅ 已导出 {len(written)} 条到 {base}"
              f"（{'按目录还原' if tree else '平铺'}）")
        if blocked:
            print(f"🔒 跳过 {len(blocked)} 条 never 档（策略禁止出站）")
            for b in blocked[:5]:
                print(f"   {b['name'] or b['ref'][:12] + '…'}  {b['reason_code']}")
        return {
            "out": str(base),
            "tree": tree,
            "from": scope,
            "exported": len(written),
            "paths": [w["path"] for w in written],
            "blocked": blocked,
        }


    # ---------------------------------------------------------------- 出站策略
    def _cmd_egress(self, cmd):
        """出站策略、凭证与审计：egress policy / cap / log"""
        sub = cmd[1].lower() if len(cmd) > 1 else "policy"
        if sub == "policy":
            return self._egress_policy(cmd[2:])
        if sub in ("log", "logs"):
            return self._egress_log(cmd[2:])
        if sub in ("cap", "caps"):
            return self._egress_cap(cmd[2:])
        raise usage_error(
            "用法: egress policy [引用] [open|gated|never] | "
            "egress cap issue|list|revoke | egress log [条数]"
        )

    def _egress_cap(self, args):
        """设备凭证：同身份多设备同步的「一次授权整次同步」。

        凭证只能由用户执行签发（第 2 条硬规矩），闸门不代劳。``aud`` 默认是
        自己的 DID——同步是同一身份的一致性问题，不是交易。
        """
        sub = args[0].lower() if args else "list"
        gate = self.gate

        if sub == "issue":
            ttl = int(self._flag_value(args, "--ttl") or 0) or None
            limit = int(self._flag_value(args, "--limit") or 0) or None
            aud = self._flag_value(args, "--aud") or None
            cap = gate.issue_device_cap(self.identity, ttl_hours=ttl,
                                        limit=limit, audience=aud)
            path = gate._device_cap_path
            print("\n✅ 设备凭证已签发（sync push 将自动携带）")
            print(f"   凭证 ID:  {cap.id()}")
            print(f"   收件方:   {cap.aud[:24]}…（本机身份）")
            print(f"   覆盖范围: 全部条目（res_type=all）")
            print(f"   有效期:   {ttl} 小时" if ttl else "   有效期:   不限时")
            print(f"   次数上限: {limit} 次" if limit else "   次数上限: 不限次")
            print(f"   存放:     {path}")
            print("   撤销:     egress cap revoke <凭证ID>")
            return {"cap_id": cap.id(), "aud": cap.aud, "exp": cap.exp,
                    "limit": cap.limit, "path": str(path)}

        if sub in ("list", "ls"):
            cap = gate.load_device_cap()
            leases = self._active_leases()
            out = {"device_cap": None, "leases": leases}
            print("\n🔑 出站凭证")
            if cap is None:
                print("   设备凭证: （未签发）")
                print("   ⚠️  sync push 会被拒绝（E_NO_CAP）。"
                      "运行 `dsai egress cap issue` 签发一张。")
            else:
                ok = self.gate.verifier.verify(cap)
                state = "有效" if ok else "无效/已过期/已撤销"
                # 次数显示「剩余/上限」而不是上限本身：已经推过一次还显示 5，
                # 会让人以为额度没用过。
                used = self.gate.verifier._usage.used(cap.id())
                left = (f"剩余 {max(cap.limit - used, 0)}/{cap.limit}"
                        if cap.limit else "不限")
                out["device_cap"] = {"cap_id": cap.id(), "aud": cap.aud,
                                     "exp": cap.exp, "limit": cap.limit,
                                     "used": used, "valid": ok}
                print(f"   设备凭证: {cap.id()[:24]}…  {state}")
                print(f"     res=*  有效期至 {cap.exp or '不限'}  次数 {left}")
            if leases:
                print(f"\n   lease 凭证 {len(leases)} 张：")
                for l in leases[:10]:
                    print(f"     {l['id'][:16]}…  → {l.get('aud','')[:16]}…  "
                          f"{l.get('purpose')}  exp={l.get('exp') or '不限'}")
            else:
                print("\n   lease 凭证: （无）")
            return out

        if sub in ("revoke", "rm"):
            if len(args) < 2:
                raise usage_error("用法: egress cap revoke <凭证ID>")
            cid = args[1]
            reg = RevocationRegistry(
                self.identity.data_dir / ".meta" / "revocations.json"
            )
            reg.revoke(cid)
            print(f"\n✅ 已撤销凭证 {cid[:24]}…（下一次出站即拒：E_CAP_REVOKED）")
            return {"cap_id": cid, "revoked": True}

        if sub in ("show", "status"):
            cap = gate.load_device_cap()
            if cap is None:
                raise not_found("尚未签发设备凭证", hint="运行 egress cap issue")
            return {"cap": cap.to_dict(), "valid": gate.verifier.verify(cap)}

        raise usage_error(
            "用法: egress cap issue [--ttl 小时] [--limit 次数] [--aud DID] | "
            "egress cap list | egress cap revoke <凭证ID>"
        )

    def _active_leases(self):
        """读交易期 lease 台账里的活跃项（缺依赖时返回空表，不炸主流程）。"""
        try:
            from dsai.trading.lease import LeaseManager
            lm = LeaseManager(
                self.identity,
                revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
                ledger_path=self.identity.data_dir / ".meta" / "leases.json",
            )
            return lm.list_active()
        except Exception:
            return []

    def _egress_policy(self, args):
        gate = self.gate

        if not args:
            summary = gate.policy_summary()
            label = {POLICY_OPEN: "open（可直接出，仅留痕）",
                     POLICY_GATED: "gated（默认，逐次授权 + 凭证）",
                     POLICY_NEVER: "never（任何凭证都拒绝，密文也不出本机）"}
            print("\n🔒 出站策略概览")
            for pol in POLICIES:
                print(f"   {label[pol]:<34} {summary.get(pol, 0):>5} 条")

            special = [
                it for it in self.vault.query()
                if (it.get("egress_policy") or POLICY_GATED) != POLICY_GATED
            ]
            if special:
                print(f"\n   非默认档条目 {len(special)} 条：")
                for it in special[:20]:
                    name = it.get("name") or f"<{it['ref'][:8]}>"
                    print(f"   {it['egress_policy']:<6} {name:<28} "
                          f"{it.get('path') or '/'}  {it['ref'][:12]}…")
                if len(special) > 20:
                    print(f"   … 另有 {len(special) - 20} 条")
            print("\n   never 档不上传、不导出；如需备份先改成 gated。")
            return {"counts": summary,
                    "special": [{"ref": it["ref"], "policy": it.get("egress_policy")}
                                for it in special]}

        ref = self._resolve_ref(args[0])
        if ref is None:
            raise not_found(f"数据不存在: {args[0]}")
        current = gate.policy_of(ref)

        if len(args) == 1:
            meta = self.vault.get_meta(ref) or {}
            print(f"\n🔒 {meta.get('name') or ref[:12] + '…'}  当前策略: {current}")
            print(f"   分类: {meta.get('classification')}   "
                  f"路径: {meta.get('path')}")
            return {"ref": ref, "policy": current}

        try:
            new_pol = normalize_policy(args[1])
        except ValueError as exc:
            raise usage_error(str(exc))
        gate.set_policy(ref, new_pol)
        print(f"✅ 策略已改为 {new_pol}（{current} → {new_pol}）")
        if new_pol == POLICY_NEVER:
            print("   ⚠️  never 档：不再上传远端，已推送的历史密文下次 sync push 撤回；")
            print("      导出（含批量）也会被拒绝。要恢复备份，改回 gated。")
        return {"ref": ref, "from": current, "to": new_pol}

    def _egress_log(self, args):
        limit = 20
        if args:
            try:
                limit = max(1, int(args[0]))
            except ValueError:
                raise usage_error("用法: egress log [条数]")
        rows = self.gate.entries(limit)
        print(f"\n🧾 出站审计（最近 {len(rows)} 条，ref 只存摘要）")
        if not rows:
            print("   （暂无记录）")
            return {"entries": [], "count": 0}
        print(f"   {'时间':<20} {'动作':<13} {'策略':<6} {'判定':<6} "
              f"{'码':<19} {'字节':>9}  摘要")
        for r in rows:
            print(f"   {r['ts'][:19]:<20} {r['action']:<13} {r['policy']:<6} "
                  f"{r['decision']:<6} {r['reason_code']:<19} {r['bytes']:>9}  "
                  f"{r['ref_digest'][:10]}")
        return {"entries": rows, "count": len(rows)}

    def _cmd_settings(self, cmd):
        """设置读写（v3 P1）。

        安全档与互联档要密码，新条目出站下限只允许往严改——这两条在
        ``dsai.core.settings`` 里强制，CLI 只负责把密码递过去。
        """
        from dsai.core import settings as settings_mod

        sub = (cmd[1] if len(cmd) > 1 else "list").lower()
        rest = cmd[2:]

        if sub in ("", "list", "show"):
            data = settings_mod.describe(self.identity)
            if not self.non_interactive:
                for tier, title in (("general", "常规"), ("security", "安全"),
                                    ("interconnect", "互联")):
                    print(f"\n【{title}】{'（修改需密码）' if tier != 'general' else ''}")
                    for item in data["groups"][tier]:
                        print(f"  {item['key']:<34} = {item['value']!r:<10} "
                              f"{item['label']}")
            return data

        if sub == "get":
            if not rest:
                raise usage_error("用法: settings get <键>")
            key = rest[0]
            values = settings_mod.load(self.identity)
            if key not in values:
                raise usage_error(f"未知设置项: {key}",
                                  hint="settings list 查看全部白名单键")
            return {"key": key, "value": values[key]}

        if sub == "set":
            updates = {}
            for token in rest:
                if "=" not in token:
                    raise usage_error(f"格式应为 key=value，收到 {token!r}")
                key, value = token.split("=", 1)
                updates[key.strip()] = value
            if not updates:
                raise usage_error("用法: settings set key=value [key=value ...]")
            gated = {settings_mod.SCHEMA[k]["tier"] for k in updates
                     if k in settings_mod.SCHEMA} & {"security", "interconnect"}
            password = None
            if gated:
                password = self._get_password(
                    "修改安全或互联设置，请输入主密码: "
                )
            try:
                values = settings_mod.apply(self.identity, updates, password=password)
            except settings_mod.SettingsError as exc:
                raise usage_error(exc.message, hint=exc.hint)
            changed = {k: values[k] for k in updates}
            if not self.non_interactive:
                for key, value in changed.items():
                    print(f"✅ {key} = {value}")
            return {"updated": changed, "values": values}

        raise usage_error(f"未知子命令: {sub}",
                          hint="可用: settings list | get <键> | set key=value")

    def _cmd_session(self, cmd):
        """会话管理（v3 P2）。"""
        from dsai.core import session as session_mod

        sub = (cmd[1] if len(cmd) > 1 else "list").lower()
        rest = cmd[2:]

        if sub in ("", "list", "ls"):
            data = {"sessions": session_mod.list_sessions(self)}
            if not self.non_interactive:
                if not data["sessions"]:
                    print("还没有会话。开一个：dsai session new <标题>")
                for item in data["sessions"]:
                    print(f"  {item['name']:<44} {item['count']} 条")
            return data

        if sub == "new":
            return session_mod.new_session(self, " ".join(rest) or None)

        if sub == "show":
            if not rest:
                raise usage_error("用法: session show <会话路径>")
            path = rest[0]
            messages = session_mod.transcript(self, path)
            if not self.non_interactive:
                if not messages:
                    print("（空会话）")
                for msg in messages:
                    print(f"\n[{msg['role']}] {msg['created'][:16]}")
                    print((msg["content"] or "(附件)")[:2000])
            return {"session": path, "messages": messages}

        raise usage_error(f"未知子命令: {sub}",
                          hint="可用: session list | new [标题] | show <路径>")

    def _cmd_chat(self, cmd):
        """一轮对话（v3 P2）。消息与回复都会成为加密条目。"""
        from dsai.core import session as session_mod

        rest = list(cmd[1:])
        mode = "auto"
        if rest and rest[0] == "--rules":
            mode, rest = "rules", rest[1:]
        if len(rest) < 2:
            raise usage_error(
                "用法: chat <会话路径> <消息...>",
                hint="先 `dsai session new <标题>` 建会话；加 --rules 强制规则模式",
            )
        path, text = rest[0], " ".join(rest[1:])
        try:
            result = session_mod.chat(self, path, text, mode=mode)
        except ValueError as exc:
            raise usage_error(str(exc))
        if not self.non_interactive:
            print(f"\n{result['reply']}\n")
            print(f"[模式 {result['mode']} · 阶梯 {result['tier'].upper()} · "
                  f"后端 {result['backend']}]")
        return result

    def _cmd_archive(self, cmd):
        """网页归档（v3 P3）。抓的是正文，不是页面快照。

        这是命令行里唯一「用户随手给一个公网地址就去连」的动作，所以
        SSRF 判定全在 ``dsai.core.webarchive``：内网、本机、云元数据端点、
        以及解析到内网的域名都在那里被拒，本方法只负责参数与展示。
        """
        from dsai.core import webarchive

        rest = self._positionals(
            cmd, valued_flags=("--path", "--name", "--policy"))
        if not rest:
            raise usage_error(
                "用法: archive <url> [--path <目录>] [--name <文件名>] "
                "[--policy open|gated|never]",
                hint="只抓公网 http/https 的正文；内网与本机地址一律拒绝",
            )
        try:
            result = webarchive.archive(
                self, rest[0],
                path=self._flag_value(cmd, "--path"),
                name=self._flag_value(cmd, "--name"),
                policy=self._flag_value(cmd, "--policy"),
            )
        except webarchive.ArchiveError as exc:
            raise CliError(exc.message, code=exc.code, hint=exc.hint)

        if not self.non_interactive:
            print(f"\n✅ 已归档: {result['ref'][:16]}...")
            print(f"   标题: {result['title'] or '(无)'}")
            print(f"   来源: {result['url']}")
            print(f"   目录: {result['path']}   文件: {result['name']}")
            print(f"   正文: {result['chars']} 字 / 响应 {result['bytes']} 字节"
                  f"{'（超过 5MB，已截断）' if result['truncated'] else ''}")
            print(f"   策略: {result['policy']}")
            if result["redirects"]:
                print(f"   重定向: {len(result['redirects'])} 次（每跳都重新过安全检查）")
        return result

    def _cmd_ui(self, cmd):
        """本地只读 Web UI（v0.7.0 门面）。

        只绑 127.0.0.1、一次性 token、空闲自动退出、没有任何写端点。它是一个
        长驻进程，所以不支持 ``--json``——脚本拿不到「正在运行」的结构化结果，
        给一个 JSON 只会诱导人写成 ``$(dsai --json ui)`` 然后挂住。
        """
        if self.opts.json:
            raise usage_error(
                "ui 是长驻命令，不支持 --json",
                hint="直接运行 dsai ui；需要自动化请用 ls/export/sync 等命令",
            )

        raw_port = self._flag_value(cmd, "--port", "0") or "0"
        try:
            port = int(raw_port)
        except ValueError:
            raise usage_error(f"--port 需要整数: {raw_port}")
        if not 0 <= port <= 65535:
            raise usage_error(f"端口超范围: {port}")

        raw_token = self._flag_value(cmd, "--token", "auto")
        if raw_token == "auto":
            token = None
        elif len(raw_token) < 16:
            raise usage_error("--token 至少 16 个字符",
                              hint="弱 token 等于没有 token；不指定则自动生成")
        else:
            token = raw_token

        raw_idle = self._flag_value(cmd, "--idle", "30")
        try:
            idle_min = float(raw_idle)
        except ValueError:
            raise usage_error(f"--idle 需要数字（分钟）: {raw_idle}")
        if idle_min <= 0:
            raise usage_error("--idle 必须大于 0（分钟）")

        # 延迟导入：不开 UI 的人不该为 http.server 付启动成本
        from dsai.ui_server import UiServer

        try:
            server = UiServer(self, port=port, token=token,
                              idle_timeout=idle_min * 60.0)
            url = server.start()
        except OSError as exc:
            raise CliError(f"无法监听 127.0.0.1:{port}: {exc}",
                           hint="换一个端口：dsai ui --port 8080")
        except ValueError as exc:
            raise usage_error(str(exc))

        print("\n🌐 本机驾驶舱已启动（受控写入：上传 / 新建目录 / 复制 / 移动 / 下载 / 删除）")
        print(f"   {url}")
        print(f"   仅本机可访问（127.0.0.1）；空闲 {idle_min:g} 分钟自动退出")
        print("   ⚠️  浏览器里渲染的是解密后的明文——请在可信环境打开，"
              "勿共享屏幕或录屏")
        print("   ⚠️  上传/下载会在服务端临时目录短暂落地明文，用完即删；删除不可逆")
        print("   按 Ctrl+C 退出\n")
        sys.stdout.flush()

        if "--no-browser" not in cmd:
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception:
                pass          # 无 GUI 环境打不开浏览器不是错误，URL 已经打印了

        server.serve_forever()
        print("👋 视图已关闭（token 同时失效）")
        return {"port": server.port, "closed": True}

    def _cmd_heal(self, cmd):
        """自愈期：存储一致性自检 + 规则化自主执行 + 审计留痕"""
        if self.vault is None:
            print("❌ 请先登录")
            return
        engine = SelfHealEngine(self.vault)
        if len(cmd) < 2:
            self._heal_help()
            return
        sub = cmd[1].lower()
        if sub == "check":
            self._heal_check(engine)
        elif sub == "run":
            self._heal_run(engine)
        elif sub == "log":
            self._heal_log(engine, cmd[2:])
        elif sub == "rollback":
            self._heal_rollback(engine, cmd[2:])
        elif sub == "rules":
            self._heal_rules(engine)
        else:
            self._heal_help()

    def _heal_help(self):
        print("""
heal 用法（自愈期 — 规则化自主执行，中低风险自动、高风险授权）：
  heal check                存储一致性自检（孤儿密文/孤儿索引/长度漂移）
  heal run                  执行低风险自愈规则（孤儿密文清理、标签规范化），自动留痕
  heal log [条数]           查看自愈审计留痕
  heal rollback <id>        回滚某次自动执行（据快照恢复）
  heal rules                列出内置规则（风险/可回滚）
    """)

    def _heal_check(self, engine):
        r = engine.check()
        print("\n🔍 存储一致性自检")
        if r["healthy"]:
            print("   ✅ 健康，未发现不一致")
            return
        oc, oi, sm = r["orphan_ciphertext"], r["orphan_index"], r["size_mismatch"]
        if oc:
            print(f"   ⚠️  孤儿密文 {len(oc)} 个（可经 heal run 清理）")
            for it in oc[:5]:
                print(f"      {it['ref'][:16]}…")
        if oi:
            print(f"   🔴 孤儿索引 {len(oi)} 个（密文缺失，建议 sync pull 从远端恢复）")
            for it in oi[:5]:
                print(f"      {it['ref'][:16]}… [{it['schema']}]")
        if sm:
            print(f"   🔴 密文长度漂移 {len(sm)} 个（密文损坏/截断，建议从远端恢复）")
            for it in sm[:5]:
                print(f"      {it['ref'][:16]}… 期望{it['expected']} 实际{it['actual']}")
        print(f"\n   汇总：孤儿密文 {len(oc)}，孤儿索引 {len(oi)}，长度漂移 {len(sm)}")

    def _heal_run(self, engine):
        r = engine.run()
        executed = r["executed"]
        failed = r.get("failed", [])
        print("\n🩺 自愈执行完成")
        if not executed and not failed:
            print("   无低风险规则命中（无需执行）")
        for e in executed:
            print(f"   ✅ [{e['rule_name']}] {e['summary']}  (id={e['action_id']})")
        if failed:
            print("\n   ⚠️  以下执行失败（已留痕，可用 heal rollback 或人工处理）：")
            for f in failed:
                print(f"      ❌ [{f['rule_name']}] {f['error']}")
        rep = r["reported"]
        oi, sm = rep["orphan_index"], rep["size_mismatch"]
        if oi or sm:
            print("\n   ⚠️  以下高风险项仅报告、未自动修复：")
            if oi:
                print(f"      孤儿索引 {len(oi)} 个（密文缺失，建议 sync pull 恢复）")
            if sm:
                print(f"      密文长度漂移 {len(sm)} 个（建议 sync pull 恢复）")
        else:
            print("   ✅ 未发现高风险异常")
        print(f"\n   提示：heal log 查看留痕，heal rollback <id> 可回滚")

    def _heal_log(self, engine, args):
        limit = 50
        if args and args[0].isdigit():
            limit = int(args[0])
        logs = engine.log(limit=limit)
        if not logs:
            print("\n（暂无自愈留痕）")
            return
        print(f"\n📜 自愈审计留痕（最近 {len(logs)} 条）")
        for l in logs:
            status = {"rolled_back": "已回滚", "failed": "失败",
                      "applied": "已执行"}.get(l["status"], l["status"])
            print(f"   #{l['id']} [{l['rule_name']}] {l['action_summary']} ({status})")
            print(f"      {l['timestamp']}  risk={l['risk']}")

    def _heal_rollback(self, engine, args):
        if not args or not args[0].isdigit():
            print("用法: heal rollback <id>")
            return
        try:
            result = engine.rollback(int(args[0]))
        except (KeyError, ValueError) as e:
            print(f"❌ 回滚失败: {e}")
            return
        print(f"✅ {result['summary']}")

    def _heal_rules(self, engine):
        rules = engine.list_rules()
        print("\n📋 内置自愈规则")
        for r in rules:
            risk = "低风险(自动)" if r["risk"] == "low" else "高风险(授权)"
            rollback = "可回滚" if r["reversible"] else "不可回滚"
            print(f"   {r['rule_id']:<28} {risk:<12} {rollback}")
            print(f"      {r['description']}")

    def _cmd_trade(self, cmd):
        """交易期：授权（lease）/ 价值评估 / 合规审查 / 撮合（全部子命令可 --json）"""
        if self.vault is None:
            print("❌ 请先登录")
            return None
        if len(cmd) < 2:
            self._trade_help()
            return None
        sub = cmd[1].lower()
        if sub == "price":
            return self._trade_price(cmd[2:])
        elif sub == "review":
            return self._trade_review(cmd[2:])
        elif sub == "lease":
            return self._trade_lease(cmd[2:])
        elif sub in ("export-bundle", "bundle-export"):
            return self._trade_export_bundle(cmd[2:])
        elif sub in ("import-bundle", "bundle-import"):
            return self._trade_import_bundle(cmd[2:])
        elif sub in ("inspect-bundle", "bundle-inspect"):
            return self._trade_inspect_bundle(cmd[2:])
        elif sub == "anonymize":
            return self._trade_anonymize(cmd[2:])
        elif sub == "serve":
            return self._trade_serve(cmd[2:])
        elif sub == "fetch":
            return self._trade_fetch(cmd[2:])
        elif sub == "envelope":
            return self._trade_envelope(cmd[2:])
        elif sub == "directory":
            return self._trade_directory(cmd[2:])
        elif sub == "revoke":
            return self._trade_revoke(cmd[2:])
        elif sub == "leases":
            return self._trade_leases()
        elif sub == "market":
            return self._trade_market(cmd[2:])
        elif sub == "broker":
            return self._trade_broker_demo(cmd[2:])
        elif sub == "fed":
            return self._trade_fed(cmd[2:])
        else:
            self._trade_help()
            return None

    def _trade_help(self):
        print("""
trade 用法（交易期 — 只做授权，不设货币、不提供副本交易；明文永不离开主权内核）：
  trade price <引用>                      数据价值评估（价值档，不是售价）
  trade review <引用> --type lease        授权前合规审查（不合规退出 6）
     [--purpose 用途] [--ttl 小时] [--limit 次数] [--view JSON]
  trade lease <引用> --to <DID> --purpose <用途>
     [--ttl 小时] [--limit 次数] [--terms 条款] [--view JSON] [--channel online|offline]
     [--necessity JSON] [--save 凭证文件]
                                          签发授权凭证（lease；用途非法退出 2）
     条款：reciprocal（对等回授）/ attribution（署名）/ grant（无偿）/ none（不设条件）
     --view 披露规格 JSON（ViewSpec；sensitive 必填：aggregate 或 model_update）
     --channel online（默认，在线点对点交付）/ offline（离线受限视图 bundle）
  trade serve [--host H] [--port P] [--lan] [--ttl 秒] [--once]
                                          临时开交付端点（默认仅回环 127.0.0.1；
                                          --lan 才绑 0.0.0.0；仅局域网，无 NAT/中继）
  trade fetch <URL> --cap <凭证文件> [--view JSON] [--out 结果文件] [--timeout 秒]
                                          买方持凭证向端点请求一次交付（被拒退出 6；
                                          端点不可达退出 1；断网/撤销即失效）
  trade envelope export listing|demand <ID> --to <DID> [--out 文件]
  trade envelope export match <挂牌ID> <需求ID> --to <DID> [--out 文件]
                                          导出交易信封（listing/demand/match，签名）
  trade envelope import <文件>            验签并导入交易信封（收件人比对 + 落盘）
  trade envelope peek <文件>              只验签查看信封（不导入、不改状态）
  trade directory serve [--host H] [--port P] [--lan] [--ttl 秒] [--once] [--store 文件]
                                          启动授权撮合目录（首个服务端组件；只收元数据与
                                          披露摘要，只做条件引荐，不定价、不托管资金、不见明文；
                                          默认仅回环 127.0.0.1，--lan 才绑 0.0.0.0）
  trade directory status --url <URL>      目录状态（协议/开放数/无价格无资金声明）
  trade directory publish listing|demand <ID> --url <URL>
                                          用本机签名信封登记挂牌/需求元数据（信封不入正文）
  trade directory browse --url <URL> [--purpose P] [--schema S] [--domain D]
     [--classification C] [--demands]
                                          浏览目录挂牌（或需求）元数据
  trade directory refer --url <URL> (--demand <需求ID> | --listing <挂牌ID>)
                                          条件引荐（复用 R1–R7，返回全部相容项，不排序）
  trade directory deal <挂牌ID> <需求ID> --credential <凭证ID> --url <URL>
                                          登记成交事件（只记条款与凭证 ID，无金额）
  trade directory deals --url <URL>       目录成交事件列表
  trade anonymize <引用>                  生成脱敏结果 + 重标识风险报告（披露控制）
  trade export-bundle <引用...> --to <DID> --purpose <用途> --cap <凭证文件>
     [--out 目录] [--uses N] [--expires ISO] [--no-reshare] [--note 说明]
                                          按凭证披露规格导出受限视图 bundle
                                          （只装视图 + 凭证引用；须 channel=offline）
  trade inspect-bundle <目录>             只读校验 bundle（清单摘要 + 条目数，不解密）
  trade import-bundle <目录>              验包→解密→入站复核→隔离落库（/ingress/<did8>）
  trade revoke <凭证ID>                   撤销授权凭证（本机无此凭证 → E_NO_VALID_LEASE / 6）
  trade leases                            查看活跃授权
  trade market offer <引用> --purpose <用途> [--ttl H] [--limit N] [--terms 条款]
     [--view JSON] [--desc 说明] [--domain 领域] [--claim 分类]
                                          挂牌授权（预检→审查→挂牌→落盘）
  trade market offers                     我的挂牌（落盘，进程重启不丢）
  trade market withdraw <挂牌ID>          撤回未成交挂牌（不存在 → E_NO_SUCH_LISTING / 6）
  trade market demand --to <DID> --purpose <用途> [--schema S] [--ttl H] [--uses N]
     [--listing 挂牌ID] [--domain 领域] [--view JSON]
     [--accept-attribution] [--accept-reciprocal] [--necessity JSON]
                                          登记需求（条件匹配，无价格）
  trade market demands                    需求列表（收到的 Demand；无价格、无金额）
  trade market match                      条件相容匹配（返回全部，不排序）
  trade market accept <挂牌ID> <需求ID> [--ttl H] [--limit N] [--terms 条款]
     [--view JSON] [--channel online|offline] [--save 凭证文件]
                                          选定匹配→成交前复审→签发凭证→成交记录
  trade market deals                      成交记录（只含凭证/条款/时间戳，无明文）
  trade market demo                       授权撮合演示（零知识托管，条件匹配）
  trade broker demo [--type lease] [--purpose 用途] [--ttl H] [--limit N] [--view JSON]
                                          交易编排器演示（预检→审查→挂牌→匹配→凭证→成交）
  trade fed demo                          联邦学习演示（FedAvg + 联合建模授权校验）
  trade fed serve --data <JSON> [--host H] [--port P] [--lan] [--ttl 秒] [--once]
                                          跨设备联邦端点（默认仅回环；只返回权重与
                                          样本数，原始 X/y 不出本机；--lan 仅局域网）
  trade fed fetch <URL> --cap <凭证文件> [--steps N] [--lr X] [--round R]
     [--out 更新文件] [--timeout 秒]
                                          持 modeling/training lease 取回一方本地更新
  trade fed aggregate <更新文件...> [--min-group N] [--dp-epsilon E] [--seed S]
     [--out 模型文件]
                                          聚合多方更新（披露阈值内建，样本数不足拒绝输出）
用途（--purpose）：analysis（分析）/ modeling（建模）/ training（训练）
    """)

    # ---- trade 契约辅助 ----
    @staticmethod
    def _parse_view_arg(raw):
        """解析 ``--view``：JSON 字符串或 ``@文件`` → ViewSpec dict。"""
        if raw in (None, ""):
            return None
        txt = str(raw)
        if txt.startswith("@"):
            p = Path(txt[1:])
            if not p.is_file():
                raise usage_error(f"--view 文件不存在: {txt[1:]}")
            txt = p.read_text("utf-8")
        try:
            obj = json.loads(txt)
        except json.JSONDecodeError as exc:
            raise usage_error(f"--view 须为 JSON 对象: {exc}")
        if not isinstance(obj, dict):
            raise usage_error("--view 须为 JSON 对象（ViewSpec）")
        return obj

    @staticmethod
    def _opt_val(args, key, default=None):
        """从参数列表中取 ``--flag value`` 的值；缺值即参数错误（退出码 2）。"""
        if key not in args:
            return default
        idx = args.index(key)
        if idx + 1 >= len(args):
            raise usage_error(f"{key} 缺少取值")
        return args[idx + 1]

    @staticmethod
    def _opt_int(opts, key, default=None):
        """取整数值：``opts`` 可为参数字典或 ``--flag value`` 列表。"""
        if isinstance(opts, dict):
            if key not in opts:
                return default
            raw = opts[key]
        else:
            if key not in opts:
                return default
            idx = opts.index(key)
            if idx + 1 >= len(opts):
                raise usage_error(f"{key} 缺少取值")
            raw = opts[idx + 1]
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise usage_error(f"{key} 须为整数（收到 {raw!r}）")

    def _trade_price(self, args):
        ref = args[0] if args else ""
        if not ref:
            raise usage_error("用法: trade price <引用>")
        meta = self.vault.get_meta(ref)
        if meta is None:
            raise not_found(f"数据不存在: {ref}")
        pa = PricingAssistant(self.vault, llm=self.ai)
        factors = pa.assess_value(meta)
        band = pa.value_band(factors)
        explanation = pa.explain(factors)
        print("\n💎 数据价值评估（只用于决定是否授权与设什么条件，不是售价）")
        print(f"   引用: {ref[:16]}…  [schema={meta.get('schema')}]")
        print(f"   价值档: {band['band_label']}（{band['band']}，得分 {band['value_score']}）")
        print(f"   {explanation.replace(chr(10), chr(10) + '   ')}")
        return {"ref": ref, "schema": meta.get("schema"), **band,
                "explanation": explanation}

    def _trade_review(self, args):
        if not args or "--type" not in args:
            raise usage_error(
                "用法: trade review <引用> --type lease [--purpose X] [--ttl H] "
                "[--limit N] [--view JSON]"
            )
        if "--anonymized" in args:
            raise usage_error(
                "--anonymized 已移除：副本交易不提供，授权交付的是按规格生成的受限视图"
            )
        ref = self._resolve_ref(args[0]) or args[0]
        trade_type = self._opt_val(args, "--type")
        if trade_type == "copy":
            raise CliError(
                "副本交易不提供：个人数据不可交易，只做授权使用（lease）",
                code="E_TRADE_FORBIDDEN",
            )
        if trade_type != "lease" and trade_type not in ("plaintext",):
            raise usage_error(
                f"交易类型非法: {trade_type!r}（仅支持 lease）"
            )
        purpose = self._opt_val(args, "--purpose")
        ttl = self._opt_int(args, "--ttl") if "--ttl" in args else None
        limit = self._opt_int(args, "--limit") if "--limit" in args else None
        view_spec = self._parse_view_arg(self._opt_val(args, "--view"))

        reviewer = ComplianceReviewer(self.vault)
        r = reviewer.review(ref, trade_type, purpose=purpose,
                            ttl_hours=ttl, limit=limit, view_spec=view_spec)
        print(f"\n🔍 合规审查 [{trade_type}]")
        for f in r["findings"]:
            print(f"   · {f}")
        for w in r["warnings"]:
            print(f"   ⚠️  {w}")
        if not r["passed"]:
            raise CliError(
                "合规审查拦截: " + "；".join(r["blocks"]),
                code="E_TRADE_BLOCKED",
                details={"passed": False, "blocks": list(r["blocks"]),
                         "warnings": list(r["warnings"]),
                         "findings": list(r["findings"])},
            )
        print("   ✅ 通过：可授权")
        return {"passed": True, "findings": r["findings"],
                "warnings": r["warnings"], "blocks": []}

    def _trade_lease(self, args):
        if not args or "--to" not in args or "--purpose" not in args:
            raise usage_error(
                "用法: trade lease <引用> --to <DID> --purpose <用途> "
                "[--ttl H] [--limit N] [--terms 条款] [--view JSON] [--save 凭证文件]"
            )
        if "--amount" in args:
            raise usage_error(
                "--amount 已移除：本产品不设货币，对价只是条款（"
                "--terms reciprocal|attribution|grant|none）"
            )
        ref = self._resolve_ref(args[0]) or args[0]
        buyer = self._opt_val(args, "--to")
        purpose = self._opt_val(args, "--purpose")
        if purpose not in PURPOSES:
            # T2 契约：参数/输入问题走 2，不是策略拒绝（6）
            raise usage_error(
                f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._opt_int(args, "--ttl") if "--ttl" in args else None
        limit = self._opt_int(args, "--limit") if "--limit" in args else None
        if ttl is not None and ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise usage_error("--limit 须为正整数")
        basis = self._opt_val(args, "--terms", "none")
        note = self._opt_val(args, "--note")
        save = self._opt_val(args, "--save")
        view_spec = self._parse_view_arg(self._opt_val(args, "--view"))
        channel = self._opt_val(args, "--channel", CHANNEL_ONLINE)
        if channel not in CHANNELS:
            raise usage_error(
                f"--channel 非法: {channel!r}（可选: {', '.join(CHANNELS)}）")
        necessity = None
        raw_necd = self._opt_val(args, "--necessity")
        if raw_necd:
            txt = str(raw_necd)
            if txt.startswith("@"):
                p = Path(txt[1:])
                if not p.is_file():
                    raise usage_error(f"--necessity 文件不存在: {txt[1:]}")
                txt = p.read_text("utf-8")
            try:
                necessity = json.loads(txt)
            except json.JSONDecodeError as exc:
                raise usage_error(f"--necessity 须为 JSON 对象: {exc}")
            if not isinstance(necessity, dict):
                raise usage_error("--necessity 须为 JSON 对象")
        terms = {"basis": basis}
        if note:
            terms["note"] = note
        try:
            validate_terms(terms)
        except ValueError as e:
            raise usage_error(f"条款非法: {e}")

        if self.vault.get_meta(ref) is None:
            raise not_found(f"数据不存在: {ref}")

        # 合规审查先行：copy 一律拒、sensitive 从严档缺一即拒（含披露规格）
        reviewer = ComplianceReviewer(self.vault)
        r = reviewer.review(ref, "lease", purpose=purpose,
                            ttl_hours=ttl, limit=limit, view_spec=view_spec)
        if not r["passed"]:
            raise CliError(
                "合规审查拦截，无法签发: " + "；".join(r["blocks"]),
                code="E_TRADE_BLOCKED",
                details={"passed": False, "blocks": list(r["blocks"]),
                         "warnings": list(r["warnings"]),
                         "findings": list(r["findings"])},
            )

        lm = LeaseManager(
            self.identity,
            revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
            usage_path=self.identity.data_dir / ".meta" / "usage.json",
            ledger_path=self.identity.data_dir / ".meta" / "leases.json",
        )
        try:
            cred = lm.issue(buyer, ref, purpose=purpose, ttl_hours=ttl,
                            limit=limit, terms=terms, view_spec=view_spec,
                            channel=channel, necessity=necessity)
        except ValueError as e:
            raise usage_error(f"签发失败: {e}")
        necd = (necessity_digest(necessity)
                if necessity is not None else None)
        record_event(self.vault, ref, AUDIT_LEASE, {
            "event": "issue", "credential_id": cred.id(), "aud": buyer,
            "purpose": purpose, "terms_basis": basis, "limit": limit,
            "ttl_hours": ttl, "exp": cred.exp, "channel": channel,
            "necessity_digest": necd,
            "view_kind": ((view_spec or {}).get("kind")
                          if isinstance(view_spec, dict) else None),
            "view_digest": (view_digest(view_spec)
                            if isinstance(view_spec, dict) else None),
        })
        print("\n✅ 授权凭证已签发（lease）")
        print(f"   凭证 ID: {cred.id()}")
        print(f"   被授权方 DID: {buyer[:24]}…")
        print(f"   用途限定: {purpose}")
        print(f"   交付通道: {channel}"
              + ("（在线点对点：撤销立即生效）" if channel == CHANNEL_ONLINE
                 else "（离线受限视图 bundle：落地即不可召回，撤销只约束后续）"))
        print(f"   有效期:   {ttl} 小时" if ttl else "   有效期:   不限时")
        print(f"   次数上限: {limit} 次（上限不是承诺，可随时撤销）" if limit else "   次数上限: 不限次")
        print(f"   授权条款: {basis}")
        if view_spec is not None:
            print(f"   披露规格: {view_spec.get('kind')}")
        if note:
            print(f"   条款说明: {note}")
        if necd:
            print(f"   必要性声明: 摘要 {necd[:24]}…（正文只留本机台账）")
        if save:
            # 凭证要交给对方（或自己留着打包用），只打印 ID 就没法交付
            p = Path(save)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(cred.to_json(), encoding="utf-8")
            print(f"   已保存:   {p}（交给对方，或用 trade fetch / export-bundle）")
        print("   （受权方凭凭证请求按规格生成的视图/结果，全程审计、可撤销）")
        return {"cap_id": cred.id(), "aud": buyer, "res": ref,
                "purpose": purpose, "exp": cred.exp, "limit": limit,
                "terms": terms, "channel": channel,
                "necessity_digest": necd,
                "view_kind": (view_spec or {}).get("kind"),
                "path": str(save) if save else None}

    # ---------------------------------------------------------------- bundle
    @staticmethod
    def _split_flags(args, valued=()):
        """拆 ``[位置参数...] + [--flag [值]]``。

        不用 ``_positionals``：它按约定跳过 ``cmd[0]``，而这里是子命令之后的
        参数（第一个就是真正的 ref），跳过去会把第一条数据丢掉。
        """
        pos, opts = [], {}
        i = 0
        while i < len(args):
            a = args[i]
            if a.startswith("--"):
                key = a.split("=", 1)[0]
                if "=" in a:
                    opts[key] = a.split("=", 1)[1]
                    i += 1
                elif key in valued and i + 1 < len(args):
                    opts[key] = args[i + 1]
                    i += 2
                else:
                    opts[key] = True
                    i += 1
            else:
                pos.append(a)
                i += 1
        return pos, opts

    def _trade_export_bundle(self, args):
        """按凭证披露规格导出受限视图 bundle（F48：只装受限视图 + 凭证引用）。

        顺序不能动：**先过闸门（不扣次数）→ 按规格本地执行视图 → 核销并写
        delivered 回执 → 加密打包**。视图执行失败时额度不扣；原始条目字节
        不出本机，包内 items 是视图 JSON（带 view_kind + view_digest）。
        离线 bundle 只接受 channel=offline 的凭证（在线凭证撤销立即生效，
        但包落地后无法召回，通道语义不能混）。
        """
        refs_in, opts = self._split_flags(
            args, valued=("--to", "--purpose", "--cap", "--out", "--uses",
                          "--expires", "--note"))
        to_did = opts.get("--to")
        purpose = opts.get("--purpose")
        cap_path = opts.get("--cap")
        if not refs_in or not to_did or not purpose or not cap_path:
            raise usage_error(
                "用法: trade export-bundle <引用...> --to <DID> --purpose <用途> "
                "--cap <凭证文件> [--out 目录] [--uses N] [--expires ISO] "
                "[--no-reshare]",
                hint="凭证用 `trade lease <引用> --to <DID> --purpose <用途> "
                     "--channel offline --view JSON --save cap.json` 签发",
            )
        if purpose not in PURPOSES:
            raise usage_error(
                f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")

        try:
            cap = Capability.from_json(Path(cap_path).read_text("utf-8"))
        except FileNotFoundError:
            raise not_found(f"凭证文件不存在: {cap_path}")
        except Exception as exc:
            raise usage_error(f"凭证文件无法解析: {exc}")

        if cap.aud != to_did:
            raise usage_error(
                f"凭证收件方是 {cap.aud[:24]}…，与 --to {to_did[:24]}… 不一致")
        if cap.iss != self.identity.did:
            raise CliError(
                "凭证签发方非本机：离线 bundle 只能由授权方本人签发并导出",
                code="E_TRADE_BLOCKED")
        channel = lease_channel(cap) or CHANNEL_ONLINE
        if channel != CHANNEL_OFFLINE:
            raise CliError(
                "离线 bundle 只接受 channel=offline 的授权凭证：在线凭证的语义是"
                "「撤销立即生效」，而包落地后不可召回",
                code="E_TRADE_BLOCKED",
                hint="改用 `trade lease <引用> --to <DID> --purpose <用途> "
                     "--channel offline --view JSON --save cap.json` 重新签发；"
                     "或走在线路径 `trade serve` + `trade fetch`")
        view_spec = lease_view(cap)
        if not isinstance(view_spec, dict):
            raise CliError(
                "凭证缺少披露规格（无规格不交付，不能默认全给）",
                code="E_TRADE_BLOCKED",
                hint="重新签发凭证并带 --view JSON（ViewSpec）")
        cap_purpose = lease_purpose(cap)
        if cap_purpose != purpose:
            raise CliError(
                f"凭证用途为 {cap_purpose!r}，与 --purpose {purpose!r} 不一致",
                code="E_TRADE_BLOCKED")

        no_reshare = bool(opts.get("--no-reshare"))
        out_dir = opts.get("--out") or f"bundle-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        from dsai.core.ports import EgressPort, EgressDenied
        from dsai.core.egress import ACTION_BUNDLE_EXPORT, TARGET_TRADE
        from dsai.trading.bundle import export_bundle
        from dsai.trading.delivery import ViewRejected, execute_view_for_ref

        lm = LeaseManager(
            self.identity,
            revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
            usage_path=self.identity.data_dir / ".meta" / "usage.json",
            ledger_path=self.identity.data_dir / ".meta" / "leases.json",
        )
        port = EgressPort(self.udi, self.gate, target_type=TARGET_TRADE,
                          target_id=to_did, purpose=purpose)
        vd = view_digest(view_spec)
        packed = []
        for token in refs_in:
            ref = self._resolve_ref(token)
            if ref is None:
                raise not_found(f"数据不存在: {token}")
            meta = self.vault.get_meta(ref) or {}
            # 判定先行（consume=False）：视图执行失败时不该先扣一次额度
            decision = port.judge(ref, ACTION_BUNDLE_EXPORT, cap=cap,
                                  purpose=purpose,
                                  needs_reshare=not no_reshare,
                                  consume=False)
            if not decision["allowed"]:
                try:
                    lm.record_refusal(
                        cap, reason=decision.get("polreason")
                        or decision.get("reason_code") or "出站被拒",
                        channel=channel, view_digest_value=vd)
                    record_event(self.vault, ref, AUDIT_LEASE, {
                        "event": "refused", "credential_id": cap.id(),
                        "channel": channel,
                        "reason_code": decision.get("reason_code"),
                    })
                except Exception:
                    pass
                raise self._deny(decision, ACTION_BUNDLE_EXPORT,
                                 target=to_did)

            try:
                executed = execute_view_for_ref(
                    self.vault, ref, view_spec, purpose=purpose)
            except ViewRejected as exc:
                raise CliError(
                    f"披露规格执行被拒: {exc}", code="E_TRADE_BLOCKED",
                    details={"passed": False, "blocks": [str(exc)],
                             "warnings": [], "findings": []})

            # 核销在返回前：写 delivered 回执（含 seq / view_digest /
            # result_digest / rows / bytes），再加密打包
            receipt = lm.consume(
                cap, channel=channel, view_digest_value=executed["view_digest"],
                result_digest=executed["result_digest"],
                rows=executed["rows"], bytes_=len(executed["data"]))
            port.record_done(ACTION_BUNDLE_EXPORT, decision, ref=ref,
                             size=len(executed["data"]))
            record_event(self.vault, ref, AUDIT_LEASE, {
                "event": "deliver",
                "credential_id": cap.id(),
                "receipt_id": receipt["receipt_id"],
                "seq": receipt["seq"],
                "channel": channel,
                "aud": to_did,
                "purpose": purpose,
                "rows": executed["rows"],
                "bytes": len(executed["data"]),
                "view_kind": executed["view_kind"],
                "view_digest": executed["view_digest"],
                "result_digest": executed["result_digest"],
            })
            packed.append({
                "ref8": ref[:8], "name": meta.get("name") or f"{ref[:8]}.json",
                "mime": "application/json",
                "path": meta.get("path") or "/",
                "summary": meta.get("summary") or "",
                "data": executed["data"],
                "proof": executed["proof"],
                "view_kind": executed["view_kind"],
                "view_digest": executed["view_digest"],
            })

        license_terms = {
            "purpose": purpose,
            "no_reshare": no_reshare,
            "channel": channel,
            "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if opts.get("--uses"):
            license_terms["uses"] = int(opts["--uses"])
        if opts.get("--expires"):
            license_terms["expires"] = str(opts["--expires"])
        if opts.get("--note"):
            license_terms["note"] = str(opts["--note"])
        license_terms["cap_id"] = cap.id()

        result = export_bundle(
            out_dir, packed, sender_did=self.identity.did,
            recipient_did=to_did, master_key=self.identity.get_master_key(),
            license_terms=license_terms, cap=cap,
            overwrite=bool(opts.get("--overwrite")),
        )

        print("\n📦 受限视图 bundle 已生成（只装视图 + 凭证引用，不含原条目密文）")
        print(f"   目录:     {result['path']}")
        print(f"   视图:     {result['items']} 条（共 {result['bytes']} 字节）")
        print(f"   收件人:   {to_did[:24]}…")
        print(f"   用途:     {purpose}   通道: {channel}   "
              f"再分发: {'禁止' if no_reshare else '允许'}")
        print(f"   清单摘要: 见 {out_dir}/MANIFEST.sha256（`sha256sum -c` 可独立复核）")
        print("   提示: 离线包落地即不可召回，撤销只约束后续；需真正可撤销请走在线交付")
        result["cap_id"] = cap.id()
        result["view_kind"] = packed[0]["view_kind"]
        result["view_digest"] = packed[0]["view_digest"]
        result["channel"] = channel
        return result

    def _trade_serve(self, args):
        """临时开交付端点（F69：仅局域网/回环临时监听，无 NAT 穿透、无中继）。"""
        _pos, opts = self._split_flags(args, valued=("--host", "--port", "--ttl"))
        lan = bool(opts.get("--lan"))
        host = str(opts.get("--host") or ("0.0.0.0" if lan else "127.0.0.1"))
        port = self._opt_int(opts, "--port", 0) if "--port" in opts else 0
        ttl = self._opt_int(opts, "--ttl", 600) if "--ttl" in opts else 600
        if port < 0 or port > 65535:
            raise usage_error("--port 须在 0..65535")
        if ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：秒）")
        once = bool(opts.get("--once"))

        from dsai.trading.delivery import DeliveryService, DeliveryServer

        service = DeliveryService(self.vault, self.identity)
        server = DeliveryServer(service, host=host, port=port,
                                ttl_seconds=ttl, once=once)
        server.start_background()
        display_host = "127.0.0.1" if host == "0.0.0.0" else host
        print("\n🌐 在线授权交付端点已开启（临时监听）")
        print(f"   地址:   http://{host}:{server.port}/delivery")
        if host == "0.0.0.0":
            print(f"   局域网: 对方用 http://<本机局域网IP>:{server.port}/delivery 访问")
            print("   注意:  --lan 监听所有网卡——仅在你信任当前局域网时使用")
        else:
            print(f"   回环:   仅本机可访问；要让对方连入请显式加 --lan（仅局域网）")
        print(f"   身份:   {self.identity.did[:24]}…")
        print(f"   期限:   {ttl} 秒" + ("（处理一次请求后自动关闭）" if once else ""))
        print("   可达性: 仅局域网/回环临时监听（不做 NAT 穿透、不做中继）")
        print("   说明:   凭证在此实时校验；撤销后下一次请求立即被拒并写 refused 回执")
        try:
            served = server.serve_forever()
        except KeyboardInterrupt:
            server.stop()
            served = server.served
        print(f"\n🌐 交付端点已关闭（共处理 {served} 个请求）")
        return {"served": served, "host": host, "port": server.port,
                "url": f"http://{display_host}:{server.port}/delivery",
                "did": self.identity.did, "channel": "lan" if lan else "loopback"}

    def _trade_fetch(self, args):
        """买方持凭证向卖方端点请求一次在线交付（断网/撤销即失效）。"""
        pos, opts = self._split_flags(
            args, valued=("--cap", "--view", "--out", "--timeout"))
        if not pos or "--cap" not in opts:
            raise usage_error(
                "用法: trade fetch <端点URL> --cap <凭证文件> "
                "[--view JSON] [--out 结果文件] [--timeout 秒]")
        url = pos[0]
        cap_path = opts["--cap"]
        try:
            cap = Capability.from_json(Path(cap_path).read_text("utf-8"))
        except FileNotFoundError:
            raise not_found(f"凭证文件不存在: {cap_path}")
        except Exception as exc:
            raise usage_error(f"凭证文件无法解析: {exc}")
        view_spec = self._parse_view_arg(opts.get("--view"))
        timeout = float(self._opt_int(opts, "--timeout", 15)) \
            if "--timeout" in opts else 15.0
        if timeout <= 0:
            raise usage_error("--timeout 须为正数（秒）")

        from dsai.trading.delivery import DeliveryClient, DeliveryUnreachable

        client = DeliveryClient(self.identity)
        try:
            res = client.fetch(url, cap, view_spec=view_spec, timeout=timeout)
        except DeliveryUnreachable as exc:
            raise CliError(
                f"交付端点不可达（断网/未启动/端口已关闭）: {exc}",
                code="E_DELIVERY_UNREACHABLE",
                hint="在线交付要求端点可达；离线降级需另签 channel=offline 凭证走 bundle")
        if res.get("decision") != "delivered":
            receipt = res.get("receipt") or {}
            reason = res.get("reason") or receipt.get("reason") or "被拒绝"
            print("\n❌ 交付被拒（已写 refused 回执，不消耗次数）")
            print(f"   原因:   {reason}")
            print(f"   回执:   {receipt.get('receipt_id')}")
            raise CliError(
                f"交付被拒: {reason}", code="E_DELIVERY_REFUSED",
                details={"decision": "refused", "reason": reason,
                         "receipt": receipt})

        receipt = res["receipt"]
        out_path = opts.get("--out")
        if out_path:
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(res["result_bytes"])
        print("\n✅ 在线交付完成（结果已端到端加密，明文未上链路）")
        print(f"   回执:   {receipt.get('receipt_id')}  seq={receipt.get('seq')}")
        print(f"   披露:   {receipt.get('view_digest')}")
        print(f"   结果:   {receipt.get('rows')} 行 / {receipt.get('bytes')} 字节"
              f"  digest={str(receipt.get('result_digest'))[:23]}…")
        if receipt.get("remaining") is not None:
            print(f"   剩余:   {receipt.get('remaining')} 次")
        if out_path:
            print(f"   已保存: {out_path}")
        return {"decision": "delivered", "receipt": receipt,
                "result": res.get("result"),
                "path": str(out_path) if out_path else None}

    def _trade_envelope(self, args):
        """交易信封：listing / demand / match 跨端交换（先文件，HTTP 可选）。"""
        if not args:
            raise usage_error(
                "用法: trade envelope export listing|demand|match ... | "
                "trade envelope import <文件> | trade envelope peek <文件>")
        sub = str(args[0]).lower()
        rest = args[1:]
        from dsai.trading.envelope import (
            EnvelopeInvalid, build_envelope, read_envelope, verify_envelope,
            write_envelope,
        )

        if sub == "export":
            pos, opts = self._split_flags(rest, valued=("--to", "--out"))
            if not pos:
                raise usage_error(
                    "用法: trade envelope export listing|demand <ID> --to <DID> "
                    "[--out 文件] | trade envelope export match <挂牌ID> <需求ID> "
                    "--to <DID> [--out 文件]")
            kind = str(pos[0]).lower()
            to_did = opts.get("--to") or None
            out = opts.get("--out") or f"envelope-{kind}.json"
            platform = self._market_platform()
            if kind == "listing":
                if len(pos) < 2:
                    raise usage_error("用法: trade envelope export listing <挂牌ID> "
                                      "--to <DID> [--out 文件]")
                listing = platform.get_listing(pos[1])
                if listing is None:
                    raise CliError(f"挂牌不存在: {pos[1]}",
                                   code="E_NO_SUCH_LISTING")
                if listing.seller_did != self.identity.did:
                    raise CliError(
                        "只能导出本机挂牌的信封（导入的挂牌属于对方）",
                        code="E_TRADE_BLOCKED")
                payload = listing.to_dict()
                eid = listing.listing_id
            elif kind == "demand":
                if len(pos) < 2:
                    raise usage_error("用法: trade envelope export demand <需求ID> "
                                      "--to <DID> [--out 文件]")
                order = platform.get_order(pos[1])
                if order is None:
                    raise not_found(f"需求不存在: {pos[1]}")
                if order.buyer_did != self.identity.did:
                    raise CliError(
                        "只能导出本机登记的需求信封（导入的需求属于对方）",
                        code="E_TRADE_BLOCKED")
                payload = order.to_dict()
                eid = order.order_id
            elif kind == "match":
                if len(pos) < 3:
                    raise usage_error(
                        "用法: trade envelope export match <挂牌ID> <需求ID> "
                        "--to <DID> [--out 文件]")
                try:
                    preview = platform.check_pair(pos[1], pos[2])
                except KeyError as e:
                    msg = str(e).strip("'")
                    if "挂牌" in msg:
                        raise CliError(msg, code="E_NO_SUCH_LISTING")
                    raise not_found(msg)
                if not preview["ok"] or not preview["match"]:
                    raise CliError(
                        "条件不相容，不能导出匹配信封: "
                        + "；".join(u["detail"] for u in preview["unsatisfied"]),
                        code="E_TRADE_BLOCKED")
                match = preview["match"]
                if self.identity.did not in (match.get("seller_did"),
                                             match.get("buyer_did")):
                    raise CliError("匹配信封只能由当事一方导出",
                                   code="E_TRADE_BLOCKED")
                payload = match
                eid = f"{match['listing_id']}->{match['order_id']}"
            else:
                raise usage_error(
                    f"未知信封类型: {kind!r}（可选: listing / demand / match）")
            try:
                env = build_envelope(kind, payload, identity=self.identity,
                                     recipient_did=to_did)
            except EnvelopeInvalid as exc:
                raise CliError(f"信封构造失败: {exc}", code="E_ENVELOPE_INVALID")
            p = write_envelope(out, env)
            print(f"\n✉️  交易信封已导出（{kind}，已签名）")
            print(f"   标识:   {eid}")
            print(f"   来源:   {self.identity.did[:24]}…")
            print(f"   收件人: {(to_did or '不限')[:24]}…")
            print(f"   文件:   {p}")
            return {"kind": kind, "id": eid, "path": str(p),
                    "sender_did": env["sender_did"],
                    "recipient_did": env.get("recipient_did"),
                    "envelope_id": env.get("envelope_id")}

        if sub in ("import", "peek"):
            if not rest:
                raise usage_error(f"用法: trade envelope {sub} <文件>")
            path = rest[0]
            try:
                env = read_envelope(path)
                info = verify_envelope(env)
            except FileNotFoundError as exc:
                raise not_found(str(exc))
            except EnvelopeInvalid as exc:
                raise CliError(f"信封校验失败: {exc}", code="E_ENVELOPE_INVALID")
            if sub == "peek":
                print(f"\n✉️  信封校验通过（{info['kind']}）")
                print(f"   来源:   {info['sender_did'][:24]}…")
                print(f"   收件人: {(info['recipient_did'] or '不限')[:24]}…")
                print(f"   时间:   {info['created']}")
                return {"kind": info["kind"],
                        "envelope_id": info["envelope_id"],
                        "sender_did": info["sender_did"],
                        "recipient_did": info["recipient_did"],
                        "created": info["created"]}
            platform = self._market_platform()
            try:
                result = platform.import_envelope(
                    env, local_did=self.identity.did)
            except (EnvelopeInvalid, ValueError) as exc:
                raise CliError(f"信封导入被拒: {exc}", code="E_ENVELOPE_INVALID")
            state = "已导入" if result.get("imported") else "已存在（跳过重复）"
            print(f"\n✉️  交易信封 {state}（{result['kind']}）")
            print(f"   标识:   {result['id']}")
            print(f"   来源:   {result['sender_did'][:24]}…")
            return result

        raise usage_error(
            f"未知 envelope 子命令: {sub!r}（可选: export / import / peek）")

    # ---- 交易期 T5：授权撮合目录（首个服务端组件，只收元数据/摘要） ----
    def _trade_directory(self, args):
        """授权撮合目录：条件引荐 + 元数据登记；不定价、不托管资金、不见明文。"""
        if not args:
            raise usage_error(
                "用法: trade directory serve|status|publish|browse|refer|deal|deals ...")
        sub = str(args[0]).lower()
        rest = args[1:]
        if sub == "serve":
            return self._trade_directory_serve(rest)
        if sub == "status":
            return self._trade_directory_status(rest)
        if sub == "publish":
            return self._trade_directory_publish(rest)
        if sub == "browse":
            return self._trade_directory_browse(rest)
        if sub == "refer":
            return self._trade_directory_refer(rest)
        if sub == "deal":
            return self._trade_directory_deal(rest)
        if sub == "deals":
            return self._trade_directory_deals(rest)
        raise usage_error(
            f"未知 directory 子命令: {sub!r}"
            "（可选: serve / status / publish / browse / refer / deal / deals）")

    @staticmethod
    def _directory_client(url, timeout=15.0):
        from dsai.trading.directory import DirectoryClient, DirectoryUnreachable
        try:
            return DirectoryClient(url, timeout=timeout)
        except DirectoryUnreachable as exc:
            raise CliError(
                f"目录地址非法: {exc}", code="E_DIRECTORY_UNREACHABLE",
                hint="用法: --url http://127.0.0.1:<端口>")

    @staticmethod
    def _directory_error(exc):
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        if isinstance(exc, DirectoryUnreachable):
            return CliError(
                f"目录不可达（未启动/端口已关闭/地址错误）: {exc}",
                code="E_DIRECTORY_UNREACHABLE",
                hint="先在目录主机启动: dsai trade directory serve --port <端口>")
        status = getattr(exc, "status", 400)
        code = "E_NOT_FOUND" if status == 404 else "E_DIRECTORY_REJECTED"
        return CliError(f"目录拒绝: {exc}", code=code)

    @staticmethod
    def _directory_timeout(opts):
        timeout = float(DSAIOS._opt_int(opts, "--timeout", 15)) \
            if "--timeout" in opts else 15.0
        if timeout <= 0:
            raise usage_error("--timeout 须为正数（秒）")
        return timeout

    def _trade_directory_serve(self, args):
        """启动授权撮合目录服务（默认仅回环；无价格/余额/充值/提现/托管路由）。"""
        _pos, opts = self._split_flags(
            args, valued=("--host", "--port", "--ttl", "--store"))
        lan = bool(opts.get("--lan"))
        host = str(opts.get("--host") or ("0.0.0.0" if lan else "127.0.0.1"))
        port = self._opt_int(opts, "--port", 0) if "--port" in opts else 0
        ttl = self._opt_int(opts, "--ttl", 0) if "--ttl" in opts else 0
        if port < 0 or port > 65535:
            raise usage_error("--port 须在 0..65535")
        if ttl < 0:
            raise usage_error("--ttl 须为非负整数（单位：秒；0 表示不自动关闭）")
        once = bool(opts.get("--once"))
        store = str(opts.get("--store")
                    or (self.identity.data_dir / ".meta" / "directory.json"))

        from dsai.trading.directory import DirectoryService, DirectoryServer

        service = DirectoryService(store)
        server = DirectoryServer(service, host=host, port=port,
                                 ttl_seconds=ttl, once=once)
        server.start_background()
        display_host = "127.0.0.1" if host == "0.0.0.0" else host
        print("\n🗂️  授权撮合目录已开启（首个服务端组件）")
        print(f"   地址:   http://{host}:{server.port}")
        if host == "0.0.0.0":
            print(f"   局域网: 对方用 http://<本机局域网IP>:{server.port} 访问")
            print("   注意:  --lan 监听所有网卡——仅在你信任当前局域网时使用")
        else:
            print("   回环:   仅本机可访问；要跨机请显式加 --lan（仅局域网）")
        print(f"   存储:   {store}")
        print(f"   期限:   {'不自动关闭（Ctrl-C 停止）' if not ttl else str(ttl) + ' 秒'}"
              + ("（处理一次请求后自动关闭）" if once else ""))
        print("   边界:   只收元数据与披露摘要；不定价、不托管资金、不见明文")
        print("   路由:   GET /health /listings /demands /refer /deals；"
              "POST /listings /demands /deals（无价格/余额入口）")
        try:
            served = server.serve_forever()
        except KeyboardInterrupt:
            server.stop()
            served = server.served
        print(f"\n🗂️  目录已关闭（共处理 {served} 个请求）")
        return {"served": served, "host": host, "port": server.port,
                "url": f"http://{display_host}:{server.port}",
                "store": store, "listings": len(service.listings),
                "demands": len(service.demands), "deals": len(service.deals),
                "channel": "lan" if lan else "loopback"}

    def _trade_directory_status(self, args):
        _pos, opts = self._split_flags(args, valued=("--url", "--timeout"))
        if "--url" not in opts:
            raise usage_error("用法: trade directory status --url <目录URL>")
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        try:
            res = client.health()
        except (DirectoryRejected, DirectoryUnreachable) as exc:
            raise self._directory_error(exc)
        print("\n🗂️  目录状态")
        print(f"   协议:   {res.get('service')}")
        print(f"   开放:   挂牌 {res.get('listings')} 条 / 需求 {res.get('demands')} 条"
              f" / 成交事件 {res.get('deals')} 条")
        print(f"   定价:   {'有（异常）' if res.get('pricing') else '无（目录不定价）'}"
              f"   资金托管: {'有（异常）' if res.get('custody') else '无（不托管资金）'}")
        return res

    def _trade_directory_publish(self, args):
        pos, opts = self._split_flags(args, valued=("--url", "--timeout"))
        if len(pos) < 2 or "--url" not in opts:
            raise usage_error(
                "用法: trade directory publish listing <挂牌ID> --url <目录URL> | "
                "trade directory publish demand <需求ID> --url <目录URL>")
        kind = str(pos[0]).lower()
        ident = pos[1]
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        from dsai.trading.envelope import EnvelopeInvalid, build_envelope

        platform = self._market_platform()
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        if kind == "listing":
            listing = platform.get_listing(ident)
            if listing is None:
                raise CliError(f"挂牌不存在: {ident}", code="E_NO_SUCH_LISTING")
            if listing.seller_did != self.identity.did:
                raise CliError(
                    "只能发布本机挂牌到目录（导入的挂牌属于对方）",
                    code="E_TRADE_BLOCKED")
            if listing.status not in ("open", "withdrawn"):
                raise CliError(
                    f"目录只登记 open 状态的挂牌（当前 {listing.status}）",
                    code="E_TRADE_BLOCKED")
            payload = listing.to_dict()
            try:
                env = build_envelope("listing", payload, identity=self.identity)
                res = client.publish_listing(env)
            except EnvelopeInvalid as exc:
                raise CliError(f"信封构造失败: {exc}", code="E_ENVELOPE_INVALID")
            except (DirectoryRejected, DirectoryUnreachable) as exc:
                raise self._directory_error(exc)
            state = ("已撤回" if res.get("withdrawn")
                     else "已登记" if res.get("registered")
                     else "已存在（跳过重复）")
            print(f"\n🗂️  挂牌元数据{state}（无正文、无价格）")
            print(f"   挂牌:     {res.get('id')}")
            print(f"   引用摘要: {res.get('ref8')}（只存前 8 位，不存完整引用）")
            print(f"   披露摘要: {res.get('disclosure_digest')}")
            return {**res, "url": opts["--url"],
                    "envelope_id": env.get("envelope_id")}

        if kind == "demand":
            order = platform.get_order(ident)
            if order is None:
                raise not_found(f"需求不存在: {ident}")
            if order.buyer_did != self.identity.did:
                raise CliError(
                    "只能发布本机登记的需求到目录（导入的需求属于对方）",
                    code="E_TRADE_BLOCKED")
            if order.status not in ("open", "withdrawn"):
                raise CliError(
                    f"目录只登记 open 状态的需求（当前 {order.status}）",
                    code="E_TRADE_BLOCKED")
            payload = order.to_dict()
            try:
                env = build_envelope("demand", payload, identity=self.identity)
                res = client.publish_demand(env)
            except EnvelopeInvalid as exc:
                raise CliError(f"信封构造失败: {exc}", code="E_ENVELOPE_INVALID")
            except (DirectoryRejected, DirectoryUnreachable) as exc:
                raise self._directory_error(exc)
            state = ("已撤回" if res.get("withdrawn")
                     else "已登记" if res.get("registered")
                     else "已存在（跳过重复）")
            print(f"\n🗂️  需求元数据{state}（无正文、无价格；necessity 不入目录）")
            print(f"   需求:     {res.get('id')}")
            print(f"   披露摘要: {res.get('wanted_view_digest')}")
            return {**res, "url": opts["--url"],
                    "envelope_id": env.get("envelope_id")}

        raise usage_error(f"未知发布类型: {kind!r}（可选: listing / demand）")

    def _trade_directory_browse(self, args):
        _pos, opts = self._split_flags(
            args, valued=("--url", "--purpose", "--schema", "--domain",
                          "--classification", "--timeout"))
        if "--url" not in opts:
            raise usage_error(
                "用法: trade directory browse --url <目录URL> [--purpose 用途] "
                "[--schema S] [--domain 领域] [--classification 分类] [--demands]")
        if "--purpose" in opts and opts["--purpose"] not in PURPOSES:
            raise usage_error(
                f"用途非法: {opts['--purpose']!r}（可选: {', '.join(PURPOSES)}）")
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        try:
            if "--demands" in opts:
                res = client.browse_demands(
                    purpose=opts.get("--purpose"),
                    schema=opts.get("--schema"),
                    domain=opts.get("--domain"))
                rows = res.get("demands") or []
                print(f"\n🗂️  目录需求元数据（{len(rows)} 条；无正文、无价格）")
                for d in rows:
                    print(f"   {d['order_id']}  purpose={d.get('purpose')}  "
                          f"ttl={d.get('ttl_hours') or '不限'}  "
                          f"uses={d.get('uses') or '不限'}  "
                          f"domain={d.get('domain') or '-'}")
                return res
            res = client.browse_listings(
                purpose=opts.get("--purpose"),
                schema=opts.get("--schema"),
                domain=opts.get("--domain"),
                classification=opts.get("--classification"))
            rows = res.get("listings") or []
            print(f"\n🗂️  目录挂牌元数据（{len(rows)} 条；无正文、无价格）")
            for l in rows:
                print(f"   {l['listing_id']}  [{l.get('status')}]  "
                      f"class={l.get('classification')}  purpose={l.get('purpose')}  "
                      f"terms={(l.get('terms') or {}).get('basis')}  "
                      f"domain={l.get('domain') or '-'}  ref8={l.get('ref8')}")
            return res
        except (DirectoryRejected, DirectoryUnreachable) as exc:
            raise self._directory_error(exc)

    def _trade_directory_refer(self, args):
        _pos, opts = self._split_flags(
            args, valued=("--url", "--demand", "--listing", "--timeout"))
        if "--url" not in opts or (bool(opts.get("--demand"))
                                   == bool(opts.get("--listing"))):
            raise usage_error(
                "用法: trade directory refer --url <目录URL> "
                "(--demand <需求ID> | --listing <挂牌ID>)")
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        try:
            res = client.refer(order_id=opts.get("--demand"),
                               listing_id=opts.get("--listing"))
        except (DirectoryRejected, DirectoryUnreachable) as exc:
            raise self._directory_error(exc)
        matches = res.get("matches") or []
        if res.get("for") == "demand":
            print(f"\n🗂️  条件引荐：需求 {res.get('demand_id')} 的相容挂牌"
                  f"（{len(matches)} 条；不排序、无价格）")
            for m in matches:
                print(f"   {m['listing_id']}  seller={m['seller_did'][:24]}…  "
                      f"class={m.get('classification')}  purpose={m.get('purpose')}  "
                      f"domain={m.get('domain') or '-'}  "
                      f"disclosure={m.get('disclosure_digest')}")
        else:
            print(f"\n🗂️  条件引荐：挂牌 {res.get('listing_id')} 的相容需求"
                  f"（{len(matches)} 条；不排序、无价格）")
            for m in matches:
                print(f"   {m['order_id']}  buyer={m['buyer_did'][:24]}…  "
                      f"purpose={m.get('purpose')}  "
                      f"ttl={m.get('ttl_hours') or '不限'}  "
                      f"uses={m.get('uses') or '不限'}")
        return res

    def _trade_directory_deal(self, args):
        pos, opts = self._split_flags(
            args, valued=("--url", "--credential", "--timeout"))
        if len(pos) < 2 or "--url" not in opts or "--credential" not in opts:
            raise usage_error(
                "用法: trade directory deal <挂牌ID> <需求ID> "
                "--credential <凭证ID> --url <目录URL>")
        lid, oid = pos[0], pos[1]
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        from dsai.trading.envelope import EnvelopeInvalid, build_envelope

        platform = self._market_platform()
        if not platform.has_listing(lid):
            raise CliError(f"挂牌不存在: {lid}", code="E_NO_SUCH_LISTING")
        if platform.get_order(oid) is None:
            raise not_found(f"需求不存在: {oid}")
        try:
            preview = platform.check_pair(lid, oid)
        except KeyError as e:
            raise not_found(str(e).strip("'"))
        if not preview["ok"] or not preview["match"]:
            raise CliError(
                "条件不相容，不能登记成交事件: "
                + "；".join(u["detail"] for u in preview["unsatisfied"]),
                code="E_TRADE_BLOCKED")
        match = dict(preview["match"])
        if self.identity.did not in (match.get("seller_did"),
                                     match.get("buyer_did")):
            raise CliError("成交事件只能由当事一方登记", code="E_TRADE_BLOCKED")
        match["credential_id"] = opts["--credential"]
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        try:
            env = build_envelope("match", match, identity=self.identity)
            res = client.record_deal(env)
        except EnvelopeInvalid as exc:
            raise CliError(f"信封构造失败: {exc}", code="E_ENVELOPE_INVALID")
        except (DirectoryRejected, DirectoryUnreachable) as exc:
            raise self._directory_error(exc)
        state = "已登记" if res.get("registered") else "已存在（跳过重复）"
        print(f"\n🗂️  成交事件{state}（只记条款与凭证 ID，无金额）")
        print(f"   事件:     {res.get('id')}")
        print(f"   凭证:     {res.get('credential_id')}")
        return {**res, "url": opts["--url"],
                "envelope_id": env.get("envelope_id")}

    def _trade_directory_deals(self, args):
        _pos, opts = self._split_flags(args, valued=("--url", "--timeout"))
        if "--url" not in opts:
            raise usage_error("用法: trade directory deals --url <目录URL>")
        from dsai.trading.directory import (
            DirectoryRejected, DirectoryUnreachable,
        )
        client = self._directory_client(opts["--url"],
                                        self._directory_timeout(opts))
        try:
            res = client.deals()
        except (DirectoryRejected, DirectoryUnreachable) as exc:
            raise self._directory_error(exc)
        rows = res.get("deals") or []
        print(f"\n🗂️  目录成交事件（{len(rows)} 条；只含条款与凭证 ID，无金额）")
        for d in rows:
            print(f"   {d.get('deal_id')}  {d.get('listing_id')} ↔ "
                  f"{d.get('order_id')}  cred={d.get('credential_id')}  "
                  f"purpose={d.get('purpose')}  "
                  f"terms={(d.get('terms') or {}).get('basis')}")
        return res

    def _trade_inspect_bundle(self, args):
        path = args[0] if args else ""
        if not path:
            raise usage_error("用法: trade inspect-bundle <目录>")
        from dsai.trading.bundle import inspect_bundle
        try:
            info = inspect_bundle(path)
        except FileNotFoundError as exc:
            raise not_found(str(exc))
        except ValueError as exc:
            raise CliError(f"bundle 校验失败: {exc}", code="E_BUNDLE_INVALID")
        m = info["manifest"]
        print("\n📦 bundle 校验")
        print(f"   格式:     {m.get('format')}")
        print(f"   标识:     {m.get('bundle_id', '')[:24]}…")
        print(f"   发件人:   {(m.get('sender_did') or '')[:24]}…")
        print(f"   收件人:   {(m.get('recipient_did') or '')[:24]}…")
        print(f"   条目:     {len(m.get('items') or [])} 条")
        print(f"   用途:     {(m.get('license') or {}).get('purpose')}")
        print(f"   清单摘要: {'✅ 一致' if info['sums_ok'] else '❌ ' + info['sums_detail']}")
        return {"manifest": m, "sums_ok": info["sums_ok"]}

    def _trade_import_bundle(self, args):
        path = args[0] if args else ""
        if not path:
            raise usage_error("用法: trade import-bundle <目录>")
        from dsai.trading.bundle import import_bundle
        from dsai.core.ports import (IngressPort, InternalPort,
                                     IngressRejected, short_did)

        try:
            result = import_bundle(path, self.identity.get_master_key(),
                                   self.identity.did)
        except FileNotFoundError as exc:
            raise not_found(str(exc))
        except ValueError as exc:
            raise CliError(f"bundle 校验失败: {exc}", code="E_BUNDLE_INVALID")

        ingress = IngressPort(self.vault, InternalPort(self.udi),
                              local_did=self.identity.did)
        try:
            written = ingress.accept(result["envelope"], result["payloads"],
                                     source_label=str(path))
        except IngressRejected as exc:
            raise CliError(f"入站复核拒绝: {exc}", code="E_INGRESS_REJECTED",
                           hint="让发送方补齐脱敏证明/许可条款后重发")

        env = result["envelope"]
        print("\n📥 bundle 已入站（隔离落库）")
        print(f"   来源:   {env['source_did'][:24]}…")
        print(f"   用途:   {(env.get('license') or {}).get('purpose')}")
        print(f"   条目:   {len(written)} 条 → /ingress/{short_did(env['source_did'])}")
        print(f"   策略:   全部 gated（对方声明不作数，需你自己改档才能再导出）")
        if (env.get("license") or {}).get("no_reshare"):
            print("   再分发: 禁止（凭证带 no_reshare）")
        return {"imported": written, "source_did": env["source_did"],
                "purpose": (env.get("license") or {}).get("purpose"),
                "bytes": result["bytes"]}

    def _trade_anonymize(self, args):
        ref = args[0] if args else ""
        if not ref:
            raise usage_error("用法: trade anonymize <引用>")
        data = self.vault.get(ref)
        if data is None:
            raise not_found(f"数据不存在: {ref}")
        anon = Anonymizer()
        text = data.decode("utf-8", errors="ignore")
        copy = anon.sanitize_text(text, source_ref=ref)
        print("\n🧼 脱敏结果已生成（附重标识风险报告）")
        print(f"   源引用: {ref[:16]}…")
        print(f"   脱敏 PII: {copy.proof['pii_masked']} 处")
        if copy.proof["pii_types"]:
            print(f"   类型: {', '.join(copy.proof['pii_types'])}")
        print(f"   风险级别: {copy.risk_level}（可逆={copy.is_reversible}）")
        print(f"   报告: {copy.proof['note']}")
        print("   （原文明文未离开主权内核；交付只能是通过披露规格的受限视图）")
        return {"ref": ref, "pii_masked": copy.proof["pii_masked"],
                "pii_types": list(copy.proof["pii_types"]),
                "risk_level": copy.risk_level,
                "reversible": copy.is_reversible,
                "note": copy.proof["note"]}

    def _trade_revoke(self, args):
        if not args:
            raise usage_error("用法: trade revoke <凭证ID>")
        cid = args[0]
        lm = LeaseManager(
            self.identity,
            revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
            ledger_path=self.identity.data_dir / ".meta" / "leases.json",
        )
        if not lm.has_credential(cid):
            raise CliError(
                f"未找到授权凭证: {cid}（本机台账无记录，无有效授权可撤）",
                code="E_NO_VALID_LEASE",
            )
        lm.revoke(cid)
        print(f"\n✅ 已撤销凭证 {cid[:24]}…（立即失效）")
        return {"revoked": cid}

    def _trade_leases(self):
        lm = LeaseManager(
            self.identity,
            revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
            ledger_path=self.identity.data_dir / ".meta" / "leases.json",
        )
        active = lm.list_active()
        if not active:
            print("\n（暂无活跃 lease）")
            return {"leases": []}
        print(f"\n📜 活跃授权凭证（{len(active)} 张）")
        for rec in active:
            print(f"   {rec['id'][:16]}… → {rec['aud'][:20]}…")
            print(f"      用途={rec['purpose']}  次数上限={rec['limit']}  到期={rec['exp']}")
            if rec.get("terms"):
                print(f"      条款={rec['terms'].get('basis')}")
            if rec.get("view"):
                print(f"      披露规格={(rec['view'] or {}).get('kind')}")
        return {"leases": active}

    def _broker(self):
        """构造 TradeBroker（lease 凭证持久化到 .meta，与 trade lease/revoke/leases 共享）。"""
        lm = LeaseManager(
            self.identity,
            revocation_path=self.identity.data_dir / ".meta" / "revocations.json",
            usage_path=self.identity.data_dir / ".meta" / "usage.json",
            ledger_path=self.identity.data_dir / ".meta" / "leases.json",
        )
        return TradeBroker(self.vault, self.identity, lease_manager=lm)

    def _market_platform(self):
        """持久化撮合市场（.meta/market.json；重启后挂牌/需求/成交仍在）。"""
        return MarketPlatform(
            store_path=str(self.identity.data_dir / ".meta" / "market.json"),
            vault=self.vault,
        )

    @staticmethod
    def _default_view_for(classification, purpose):
        """演示流程默认披露规格（sensitive 必须给）；非 sensitive 返回 None。"""
        if classification != "sensitive":
            return None
        if purpose == "training":
            return {"kind": "model_update", "dp": {"epsilon": 1.0}}
        return {"kind": "aggregate", "group_by": ["group"],
                "metrics": [{"name": "count"}], "min_group": 20,
                "dp": {"epsilon": 1.0}}

    def _trade_flow(self, trade_type, purpose=None, ttl=None, limit=None,
                    view_spec=None):
        """交易编排器全闭环演示：预检 → 审查 → 挂牌 → 匹配 → 复审 → 凭证 → 成交。

        返回结构化结果（``settled`` 表示是否完成一笔授权成交）。
        """
        if trade_type == "copy":
            print("❌ 副本交易不提供：个人数据不可交易，只做授权使用（lease）")
            return {"settled": False, "reason": "副本交易不提供"}
        if trade_type != "lease":
            print("❌ 交易类型非法：仅支持 lease 授权")
            return {"settled": False, "reason": "交易类型非法"}
        items = list(self.vault.query())
        if not items:
            print("❌ 保险箱为空，请先 put 数据再交易")
            return {"settled": False, "reason": "保险箱为空"}
        ref = items[0]["ref"]
        meta = self.vault.get_meta(ref) or {}
        if view_spec is None:
            view_spec = self._default_view_for(meta.get("classification"), purpose)

        broker = self._broker()
        prep = broker.prepare_listing(ref, trade_type, purpose=purpose,
                                      ttl_hours=ttl, limit=limit,
                                      view_spec=view_spec)
        if not prep["passed"]:
            print("❌ 合规审查拦截，无法挂牌：")
            for b in prep["review"]["blocks"]:
                print(f"   {b}")
            for w in prep["review"]["warnings"]:
                print(f"   ⚠️  {w}")
            return {"settled": False, "reason": "合规审查拦截",
                    "blocks": prep["review"]["blocks"]}

        listing = prep["listing"]
        platform = MarketPlatform(vault=self.vault)
        lid = platform.list(listing)
        print("\n🔗 交易编排器闭环（TradeBroker：预检 → 审查 → 挂牌 → 匹配 → 复审 → 凭证 → 成交记录）")
        print(f"   ① 预检通过 + 挂牌 {lid[:16]}…")
        print(f"      schema={listing.schema} 分类={listing.classification} "
              f"类型={trade_type}  条款={listing.terms.get('basis')}")

        buyer = "did:dsai:buyer-demo"
        basis = (listing.terms or {}).get("basis", "none")
        accepts = {"attribution": basis == "attribution",
                   "reciprocal": basis == "reciprocal"}
        oid = platform.bid(Order(
            buyer_did=buyer, listing_id=lid, schema=listing.schema,
            trade_type=trade_type, purpose=purpose,
            ttl_hours=ttl, uses=limit, wanted_view=view_spec,
            accepts=accepts, domain=listing.domain,
        ))
        print(f"   ② 需求登记 {oid[:16]}…  用途={listing.purpose}")

        matches = platform.match()
        if not matches:
            print("   ❌ 未撮合（条件不相容）")
            return {"settled": False, "reason": "未撮合"}
        try:
            m = platform.select_pair(lid, oid)
        except ValueError as exc:
            print(f"   ❌ 选定匹配被拒绝：{exc}")
            return {"settled": False, "reason": str(exc)}
        cred, deal = broker.settle_lease(platform, m, ttl_hours=ttl,
                                        limit=limit, view_spec=view_spec)
        print(f"   ③ 条件相容 → 成交前复审 → 签发授权凭证（条款 basis={deal.terms.get('basis')}）")
        print(f"   ④ 授权凭证 {cred.id()}")
        print(f"      被授权方 {buyer[:24]}…  用途={m.purpose}  "
              f"有效期={ttl or '不限'}h  次数={limit or '不限'}")
        print(f"   ⑤ 成交记录 {deal.deal_id[:16]}…（无明文，只留凭证/条款/时间戳）")
        print("   （明文全程未离开主权内核，市场仅见 ref+元数据+凭证）")
        return {"settled": True, "cap_id": cred.id(), "deal_id": deal.deal_id,
                "offer_id": lid, "demand_id": oid, "terms": deal.terms}

    # ------------------------------------------------------------------
    # 授权撮合市场子命令（持久化；全部返回结构化数据）
    # ------------------------------------------------------------------
    def _trade_market(self, args):
        """授权撮合市场：offer / offers / withdraw / demand / match / accept / deals / demo。"""
        sub = args[0].lower() if args else "demo"
        rest = args[1:] if args else []
        if sub == "demo":
            return self._trade_flow("lease", purpose="analysis", ttl=24, limit=10)
        if sub == "offer":
            return self._trade_market_offer(rest)
        if sub == "offers":
            return self._trade_market_offers(rest)
        if sub == "withdraw":
            return self._trade_market_withdraw(rest)
        if sub == "demand":
            return self._trade_market_demand(rest)
        if sub == "demands":
            return self._trade_market_demands(rest)
        if sub == "match":
            return self._trade_market_match(rest)
        if sub == "accept":
            return self._trade_market_accept(rest)
        if sub == "deals":
            return self._trade_market_deals(rest)
        raise usage_error(
            f"未知 market 子命令: {sub}（候选: offer/offers/withdraw/demand/"
            "demands/match/accept/deals/demo）")

    def _trade_market_offer(self, args):
        pos, opts = self._split_flags(
            args, valued=("--purpose", "--ttl", "--limit", "--terms",
                          "--desc", "--view", "--domain", "--claim"))
        if not pos or "--purpose" not in opts:
            raise usage_error(
                "用法: trade market offer <引用> --purpose <用途> "
                "[--ttl H] [--limit N] [--terms 条款] [--view JSON] "
                "[--desc 说明] [--domain 领域] [--claim 分类]")
        ref = self._resolve_ref(pos[0]) or pos[0]
        if self.vault.get_meta(ref) is None:
            raise not_found(f"数据不存在: {ref}")
        purpose = opts["--purpose"]
        if purpose not in PURPOSES:
            raise usage_error(
                f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._opt_int(opts, "--ttl")
        limit = self._opt_int(opts, "--limit")
        if ttl is not None and ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise usage_error("--limit 须为正整数")
        terms = {"basis": opts.get("--terms", "none")}
        try:
            validate_terms(terms)
        except ValueError as e:
            raise usage_error(f"条款非法: {e}")
        view_spec = self._parse_view_arg(opts.get("--view"))

        broker = self._broker()
        prep = broker.prepare_listing(
            ref, "lease", purpose=purpose, ttl_hours=ttl, limit=limit,
            terms=terms, description=str(opts.get("--desc", "")),
            claimed_classification=opts.get("--claim"),
            view_spec=view_spec, domain=str(opts.get("--domain", "")),
        )
        if not prep["passed"]:
            raise CliError(
                "合规审查拦截，无法挂牌: " + "；".join(prep["review"]["blocks"]),
                code="E_TRADE_BLOCKED",
                details={"passed": False,
                         "blocks": list(prep["review"]["blocks"]),
                         "warnings": list(prep["review"]["warnings"]),
                         "findings": list(prep["review"]["findings"])},
            )
        platform = self._market_platform()
        try:
            lid = platform.list(prep["listing"])
        except ValueError as e:
            raise CliError(f"挂牌被拒绝: {e}", code="E_TRADE_BLOCKED")
        listing = prep["listing"]
        print("\n🏷️  挂牌成功（Offer：无价格、无明文）")
        print(f"   挂牌 ID: {lid}")
        print(f"   分类:    {listing.classification}（由 vault 元数据派生）")
        print(f"   用途:    {listing.purpose}   条款: {listing.terms.get('basis')}")
        print(f"   上限:    期限={ttl or '不限'}h  次数={limit or '不限'}")
        return {
            "offer_id": lid, "listing_id": lid,
            "classification": listing.classification,
            "terms": listing.terms, "disclosure": listing.disclosure,
            "constraints": listing.constraints,
            "preflight": prep["preflight"], "review": prep["review"],
        }

    def _trade_market_offers(self, args):
        platform = self._market_platform()
        offers = platform.list_listings()
        if not offers:
            print("\n（暂无挂牌）")
            return {"offers": []}
        print(f"\n🏷️  挂牌列表（{len(offers)} 条）")
        for o in offers:
            print(f"   {o['listing_id']}  [{o['status']}]  "
                  f"class={o.get('classification')} purpose={o.get('purpose')} "
                  f"terms={(o.get('terms') or {}).get('basis')}")
        return {"offers": offers}

    def _trade_market_withdraw(self, args):
        if not args:
            raise usage_error("用法: trade market withdraw <挂牌ID>")
        lid = args[0]
        platform = self._market_platform()
        if not platform.has_listing(lid):
            raise CliError(f"挂牌不存在: {lid}", code="E_NO_SUCH_LISTING")
        if not platform.cancel_listing(lid):
            raise CliError(
                f"挂牌 {lid} 当前状态不可撤回（已成交/已撤回）",
                code="E_TRADE_BLOCKED")
        print(f"\n✅ 已撤回挂牌 {lid}（未成交，状态 withdrawn）")
        return {"withdrawn": lid, "status": "withdrawn"}

    def _trade_market_demand(self, args):
        pos, opts = self._split_flags(
            args, valued=("--to", "--schema", "--purpose", "--ttl", "--uses",
                          "--listing", "--domain", "--view", "--necessity"))
        if "--to" not in opts or "--purpose" not in opts:
            raise usage_error(
                "用法: trade market demand --to <DID> --purpose <用途> "
                "[--schema S] [--ttl H] [--uses N] [--listing 挂牌ID] "
                "[--domain 领域] [--view JSON] [--accept-attribution] "
                "[--accept-reciprocal] [--necessity JSON]")
        purpose = opts["--purpose"]
        if purpose not in PURPOSES:
            raise usage_error(
                f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._opt_int(opts, "--ttl")
        uses = self._opt_int(opts, "--uses")
        if ttl is not None and ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：小时）")
        if uses is not None and uses <= 0:
            raise usage_error("--uses 须为正整数")
        view_spec = self._parse_view_arg(opts.get("--view"))
        necessity = {}
        if opts.get("--necessity"):
            try:
                necessity = json.loads(str(opts["--necessity"]))
            except json.JSONDecodeError as exc:
                raise usage_error(f"--necessity 须为 JSON 对象: {exc}")
            if not isinstance(necessity, dict):
                raise usage_error("--necessity 须为 JSON 对象")
        accepts = {
            "attribution": "--accept-attribution" in opts,
            "reciprocal": "--accept-reciprocal" in opts,
        }
        order = Order(
            buyer_did=opts["--to"],
            listing_id=opts.get("--listing"),
            schema=str(opts.get("--schema", "")),
            trade_type="lease", purpose=purpose, ttl_hours=ttl, uses=uses,
            wanted_view=view_spec, necessity=necessity, accepts=accepts,
            domain=str(opts.get("--domain", "")),
        )
        platform = self._market_platform()
        try:
            oid = platform.bid(order)
        except ValueError as e:
            raise usage_error(f"需求登记失败: {e}")
        print("\n📨 需求已登记（Demand：无价格、无金额）")
        print(f"   需求 ID: {oid}")
        print(f"   用途:    {purpose}  期限={ttl or '不限'}h  次数={uses or '不限'}")
        return {"demand_id": oid, "order_id": oid, "purpose": purpose,
                "ttl_hours": ttl, "uses": uses, "accepts": accepts,
                "wanted_view_kind": (view_spec or {}).get("kind")}

    def _trade_market_demands(self, args):
        """需求（Demand）列表——只读，供界面「收到的需求」与终端复查。"""
        platform = self._market_platform()
        demands = platform.list_orders()
        if not demands:
            print("\n（暂无需求）")
            return {"demands": []}
        print(f"\n📨 需求列表（{len(demands)} 条，无价格、无金额）")
        for o in demands:
            print(f"   {o['order_id']}  [{o['status']}]  → {o.get('buyer_did', '')[:24]}…  "
                  f"purpose={o.get('purpose')}  ttl={o.get('ttl_hours') or '不限'}  "
                  f"uses={o.get('uses') or '不限'}")
        return {"demands": demands}

    def _trade_market_match(self, args):
        platform = self._market_platform()
        matches = platform.match()
        if not matches:
            print("\n（暂无相容匹配）")
            return {"matches": []}
        print(f"\n🔗 条件相容匹配（{len(matches)} 对，不排序、无价格）")
        for m in matches:
            print(f"   {m.listing_id} ↔ {m.order_id}  purpose={m.purpose}  "
                  f"terms={(m.terms or {}).get('basis')}")
        return {"matches": [m.to_dict() for m in matches]}

    def _trade_market_accept(self, args):
        pos, opts = self._split_flags(
            args, valued=("--ttl", "--limit", "--terms", "--view", "--save",
                          "--channel"))
        if len(pos) < 2:
            raise usage_error(
                "用法: trade market accept <挂牌ID> <需求ID> [--ttl H] "
                "[--limit N] [--terms 条款] [--view JSON] "
                "[--channel online|offline] [--save 凭证文件]")
        lid, oid = pos[0], pos[1]
        channel = opts.get("--channel") or CHANNEL_ONLINE
        if channel not in CHANNELS:
            raise usage_error(
                f"--channel 非法: {channel!r}（可选: {', '.join(CHANNELS)}）")
        platform = self._market_platform()
        if not platform.has_listing(lid):
            raise CliError(f"挂牌不存在: {lid}", code="E_NO_SUCH_LISTING")
        order = platform.get_order(oid)
        if order is None:
            raise not_found(f"需求不存在: {oid}")
        ttl = self._opt_int(opts, "--ttl")
        limit = self._opt_int(opts, "--limit")
        if ttl is not None and ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise usage_error("--limit 须为正整数")
        terms = None
        if "--terms" in opts:
            terms = {"basis": opts["--terms"]}
            try:
                validate_terms(terms)
            except ValueError as e:
                raise usage_error(f"条款非法: {e}")
        view_spec = self._parse_view_arg(opts.get("--view"))

        listing = platform.get_listing(lid)
        # 先用登记信息做一次【成交前复审】（F11）：不合规不推进状态机
        match_stub = Match(
            listing_id=listing.listing_id, order_id=order.order_id,
            seller_did=listing.seller_did, buyer_did=order.buyer_did,
            data_ref=listing.data_ref, trade_type=listing.trade_type,
            purpose=listing.purpose or order.purpose,
            terms=dict(listing.terms or {"basis": "none"}),
        )
        broker = self._broker()
        review, effective_view = broker.precheck_settlement(
            platform, match_stub, ttl_hours=ttl, limit=limit,
            view_spec=view_spec)
        if not review["passed"]:
            raise CliError(
                "成交前复审拦截: " + "；".join(review["blocks"]),
                code="E_TRADE_BLOCKED",
                details={"passed": False, "blocks": list(review["blocks"]),
                         "warnings": list(review["warnings"]),
                         "findings": list(review["findings"])})
        try:
            match = platform.select_pair(lid, oid)
        except KeyError as e:
            msg = str(e).strip("'")
            if "挂牌" in msg:
                raise CliError(msg, code="E_NO_SUCH_LISTING")
            raise not_found(msg)
        except ValueError as e:
            raise CliError(f"撮合选定被拒绝: {e}", code="E_TRADE_BLOCKED")
        try:
            cred, deal = broker.settle_lease(
                platform, match, ttl_hours=ttl, limit=limit, terms=terms,
                view_spec=effective_view, channel=channel, pre_reviewed=True)
        except ValueError as e:
            raise CliError(f"成交被拒绝: {e}", code="E_TRADE_BLOCKED")

        save = opts.get("--save")
        if save:
            p = Path(save)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(cred.to_json(), encoding="utf-8")
        print("\n✅ 成交完成：已签发授权凭证并记录成交（无金额、无明文）")
        print(f"   凭证 ID: {cred.id()}")
        print(f"   成交记录: {deal.deal_id}")
        print(f"   受权方:  {match.buyer_did[:24]}…  用途={match.purpose}")
        print(f"   条款:    {deal.terms.get('basis')}   通道: {channel}")
        if save:
            print(f"   凭证已保存: {p}")
        return {
            "cap_id": cred.id(), "deal_id": deal.deal_id,
            "offer_id": lid, "demand_id": oid,
            "aud": match.buyer_did, "res": match.data_ref,
            "purpose": match.purpose, "exp": cred.exp, "limit": limit,
            "terms": deal.terms, "channel": channel,
            "view_digest": deal.view_digest,
            "path": str(save) if save else None,
        }

    def _trade_market_deals(self, args):
        platform = self._market_platform()
        deals = platform.list_deals()
        if not deals:
            print("\n（暂无成交记录）")
            return {"deals": []}
        print(f"\n🧾 成交记录（{len(deals)} 条，只含凭证/条款/时间戳）")
        for d in deals:
            print(f"   {d['deal_id']}  cap={d['credential_id']}  "
                  f"terms={(d.get('terms') or {}).get('basis')}  "
                  f"at={d.get('recorded_at')}")
        return {"deals": deals}

    def _trade_broker_demo(self, args):
        """交易编排器演示：预检 → 审查 → 挂牌 → 匹配 → 复审 → 凭证 → 成交记录。"""
        pos, opts = self._split_flags(
            args, valued=("--type", "--purpose", "--ttl", "--limit", "--view"))
        trade_type = str(opts.get("--type", "lease"))
        if trade_type == "copy":
            raise CliError(
                "副本交易不提供：个人数据不可交易，只做授权使用（lease）",
                code="E_TRADE_FORBIDDEN",
            )
        if trade_type != "lease":
            raise usage_error(f"--type 仅支持 lease（收到 {trade_type!r}）")
        purpose = opts.get("--purpose")
        if not purpose:
            raise usage_error(
                "lease 授权须指定 --purpose（analysis/modeling/training）")
        if purpose not in PURPOSES:
            raise usage_error(
                f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._opt_int(opts, "--ttl")
        limit = self._opt_int(opts, "--limit")
        if ttl is not None and ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise usage_error("--limit 须为正整数")
        view_spec = self._parse_view_arg(opts.get("--view"))
        return self._trade_flow("lease", purpose=purpose, ttl=ttl,
                                limit=limit, view_spec=view_spec)

    def _trade_fed(self, args):
        """隐私计算：联邦演示 / 跨设备端点 / 取本地更新 / 阈值聚合（T6）。"""
        sub = (args[0].lower() if args else "demo")
        if sub == "demo":
            return self._trade_fed_demo(args[1:])
        if sub == "serve":
            return self._trade_fed_serve(args[1:])
        if sub == "fetch":
            return self._trade_fed_fetch(args[1:])
        if sub == "aggregate":
            return self._trade_fed_aggregate(args[1:])
        raise usage_error(
            "用法: trade fed demo | serve --data <JSON> ... | "
            "fetch <URL> --cap <凭证文件> ... | aggregate <更新文件...> ...")

    def _trade_fed_demo(self, args):
        """联邦学习演示（横向 FedAvg，数据不出本地 + 联合建模授权校验）。"""
        import numpy as np
        broker = self._broker()

        print("\n🧠 联邦学习演示（横向 FedAvg + 联合建模授权校验）")
        # 授权校验：联合建模须持 modeling/training 用途 lease（federated ↔ lease 整合）
        items = list(self.vault.query())
        auth = {}
        if items:
            ref = items[0]["ref"]
            modeling_cred = broker.lease_manager.issue(
                "did:dsai:modeler", ref, purpose="modeling",
                terms={"basis": "grant"})
            analysis_cred = broker.lease_manager.issue(
                "did:dsai:analyst", ref, purpose="analysis",
                terms={"basis": "grant"})
            for _c, _p in ((modeling_cred, "modeling"),
                           (analysis_cred, "analysis")):
                record_event(self.vault, ref, AUDIT_LEASE, {
                    "event": "issue", "credential_id": _c.id(),
                    "aud": _c.aud, "purpose": _p,
                    "terms_basis": "grant", "source": "fed",
                })
            r_m = broker.authorize_federation(modeling_cred)
            r_a = broker.authorize_federation(analysis_cred)
            auth["modeling"] = r_m["authorized"]
            auth["analysis"] = r_a["authorized"]
            print(f"   [授权] modeling 用途 → {'✅ 通过' if r_m['authorized'] else '❌ 拒绝'}")
            print(f"   [授权] analysis 用途 → {'✅ 通过' if r_a['authorized'] else '❌ 拒绝'}（{r_a['reason']}）")
            broker.lease_manager.revoke(modeling_cred.id())
            r_r = broker.authorize_federation(modeling_cred)
            auth["modeling_after_revoke"] = r_r["authorized"]
            print(f"   [授权] 撤销后 modeling → {'❌ 拒绝' if not r_r['authorized'] else '✅'}（{r_r['reason']}）")
        else:
            print("   ⚠️  保险箱为空，跳过授权签发演示（不影响 FedAvg 训练演示）")

        # FedAvg 训练（数据不出本地）
        rng = np.random.default_rng(42)
        true_w = np.array([2.0, -1.0, 0.5])
        X_a = rng.normal(size=(40, 3))
        y_a = X_a @ true_w + 0.1 * rng.normal(size=40)
        X_b = rng.normal(size=(60, 3))
        y_b = X_b @ true_w + 0.1 * rng.normal(size=60)

        client_a = FedClient(X_a, y_a)
        client_b = FedClient(X_b, y_b)
        server = FedServer()

        init = LinearModel(3)
        before = (init.loss(X_a, y_a) + init.loss(X_b, y_b)) / 2
        last_loss = None
        for round_i in range(1, 6):
            res = server.run_round([client_a, client_b], local_steps=5, lr=0.1)
            m = LinearModel(3)
            m.set_weights(res["weights"], res["bias"])
            last_loss = (m.loss(X_a, y_a) + m.loss(X_b, y_b)) / 2
            if round_i in (1, 5):
                print(f"   第 {round_i} 轮: 平均损失 {last_loss:.4f}")
        print(f"   （初始损失 {before:.4f} → 5 轮聚合后 {last_loss:.4f}，显著下降）")
        print(f"   不变式：各 client 只上传权重/样本数，原始数据 X/y 从未离开本地")
        return {"authorization": auth, "rounds": 5,
                "initial_loss": before, "final_loss": last_loss}

    def _trade_fed_serve(self, args):
        """跨设备联邦端点：本机持本地数据，只返回权重与样本数。"""
        import numpy as np
        _pos, opts = self._split_flags(
            args, valued=("--data", "--host", "--port", "--ttl"))
        if "--data" not in opts:
            raise usage_error(
                "用法: trade fed serve --data <本地训练数据JSON> "
                "[--host H] [--port P] [--lan] [--ttl 秒] [--once]")
        data_path = Path(opts["--data"])
        if not data_path.is_file():
            raise not_found(f"训练数据文件不存在: {data_path}")
        try:
            obj = json.loads(data_path.read_text("utf-8"))
            X = np.asarray(obj["X"], dtype=np.float64)
            y = np.asarray(obj["y"], dtype=np.float64)
            local_client = FedClient(X, y)
        except Exception as exc:
            raise usage_error(
                f"训练数据文件无法解析（需为含 X / y 的 JSON）: {exc}")
        lan = bool(opts.get("--lan"))
        host = str(opts.get("--host") or ("0.0.0.0" if lan else "127.0.0.1"))
        port = self._opt_int(opts, "--port", 0) if "--port" in opts else 0
        ttl = self._opt_int(opts, "--ttl", 600) if "--ttl" in opts else 600
        if port < 0 or port > 65535:
            raise usage_error("--port 须在 0..65535")
        if ttl <= 0:
            raise usage_error("--ttl 须为正整数（单位：秒）")
        once = bool(opts.get("--once"))

        service = FederationService(self.identity, local_client,
                                    broker=self._broker(), vault=self.vault)
        server = FederationServer(service, host=host, port=port,
                                  ttl_seconds=ttl, once=once)
        server.start_background()
        display_host = "127.0.0.1" if host == "0.0.0.0" else host
        print("\n🧠 联邦学习端点已开启（跨设备握手，只返回权重与样本数）")
        print(f"   地址:   http://{host}:{server.port}/federation")
        if host == "0.0.0.0":
            print(f"   局域网: 对方用 http://<本机局域网IP>:{server.port}/federation 访问")
            print("   注意:  --lan 监听所有网卡——仅在你信任当前局域网时使用")
        else:
            print("   回环:   仅本机可访问；要让对方连入请显式加 --lan（仅局域网）")
        print(f"   身份:   {self.identity.did[:24]}…")
        print("   数据:   本地训练数据仅在本机参与计算，原始 X/y 不出本机")
        print("   鉴权:   每次请求须持本机签发的 modeling/training lease（channel=online）")
        print(f"   期限:   {ttl} 秒" + ("（处理一次请求后自动关闭）" if once else ""))
        print("   可达性: 仅局域网/回环临时监听（不做 NAT 穿透、不做中继）")
        try:
            served = server.serve_forever()
        except KeyboardInterrupt:
            server.stop()
            served = server.served
        print(f"\n🧠 联邦端点已关闭（共处理 {served} 个请求）")
        return {"served": served, "host": host, "port": server.port,
                "url": f"http://{display_host}:{server.port}/federation",
                "did": self.identity.did,
                "channel": "lan" if lan else "loopback"}

    def _trade_fed_fetch(self, args):
        """持 lease 向联邦端点取回一方本地更新（只含权重与样本数）。"""
        pos, opts = self._split_flags(
            args, valued=("--cap", "--steps", "--lr", "--round", "--out",
                          "--timeout"))
        if not pos or "--cap" not in opts:
            raise usage_error(
                "用法: trade fed fetch <联邦端点URL> --cap <凭证文件> "
                "[--steps N] [--lr X] [--round R] [--out 更新文件] [--timeout 秒]")
        url = pos[0]
        cap_path = opts["--cap"]
        try:
            cred = Capability.from_json(Path(cap_path).read_text("utf-8"))
        except FileNotFoundError:
            raise not_found(f"凭证文件不存在: {cap_path}")
        except Exception as exc:
            raise usage_error(f"凭证文件无法解析: {exc}")
        steps = self._opt_int(opts, "--steps", 1) if "--steps" in opts else 1
        if steps < 0:
            raise usage_error("--steps 须为非负整数")
        lr = 0.1
        if "--lr" in opts:
            try:
                lr = float(opts["--lr"])
            except (TypeError, ValueError):
                raise usage_error("--lr 须为正数")
            if not (lr > 0):
                raise usage_error("--lr 须为正数")
        round_id = opts.get("--round")
        if "--round" in opts:
            try:
                round_id = int(round_id)
            except (TypeError, ValueError):
                pass
        timeout = float(self._opt_int(opts, "--timeout", 15)) \
            if "--timeout" in opts else 15.0
        if timeout <= 0:
            raise usage_error("--timeout 须为正数（秒）")

        client = FederationClient(self.identity)
        try:
            res = client.fetch(url, cred, steps=steps, lr=lr,
                               round_id=round_id, timeout=timeout)
        except FederationUnreachable as exc:
            raise CliError(
                f"联邦端点不可达（断网/未启动/端口关闭）: {exc}",
                code="E_FEDERATION_UNREACHABLE",
                hint="请先在对端启动: dsai trade fed serve --data <本地数据JSON>")
        if res.get("decision") != "updated":
            receipt = res.get("receipt") or {}
            reason = res.get("reason") or receipt.get("reason") or "被拒绝"
            print("\n❌ 联邦握手被拒（已写 refused 回执，不消耗次数）")
            print(f"   原因:   {reason}")
            print(f"   回执:   {receipt.get('receipt_id')}")
            raise CliError(
                f"联邦握手被拒: {reason}", code="E_FEDERATION_REFUSED",
                details={"decision": "refused", "reason": reason,
                         "receipt": receipt})
        receipt = res["receipt"]
        update = res["update"]
        out_path = opts.get("--out")
        if out_path:
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(update, ensure_ascii=False, indent=2),
                         encoding="utf-8")
        print("\n✅ 联邦本地更新已取回（只含权重与样本数，原始 X/y 未出本机）")
        print(f"   回执:   {receipt.get('receipt_id')}  seq={receipt.get('seq')}")
        print(f"   样本数: {update.get('n')}  维度: {len(update.get('weights') or [])}")
        if receipt.get("remaining") is not None:
            print(f"   剩余:   {receipt.get('remaining')} 次")
        if out_path:
            print(f"   已保存: {out_path}")
        return {"decision": "updated", "receipt": receipt, "update": update,
                "path": str(out_path) if out_path else None}

    def _trade_fed_aggregate(self, args):
        """聚合多方本地更新（FedAvg + 披露阈值 + 可选 DP 种子可复现）。"""
        pos, opts = self._split_flags(
            args, valued=("--min-group", "--dp-epsilon", "--seed", "--out"))
        if not pos:
            raise usage_error(
                "用法: trade fed aggregate <更新文件...> [--min-group N] "
                "[--dp-epsilon E] [--seed S] [--out 模型文件]")
        min_group = (self._opt_int(opts, "--min-group", 20)
                     if "--min-group" in opts else 20)
        if min_group < 20:
            raise usage_error("--min-group 须为 ≥ 20 的整数（披露阈值下限）")
        dp_epsilon = None
        if "--dp-epsilon" in opts:
            try:
                dp_epsilon = float(opts["--dp-epsilon"])
            except (TypeError, ValueError):
                raise usage_error("--dp-epsilon 须为正数")
            if not (dp_epsilon > 0):
                raise usage_error("--dp-epsilon 须为正数")
        seed = self._opt_int(opts, "--seed") if "--seed" in opts else None
        updates = []
        for p in pos:
            path = Path(p)
            if not path.is_file():
                raise not_found(f"更新文件不存在: {p}")
            try:
                obj = json.loads(path.read_text("utf-8"))
            except Exception as exc:
                raise usage_error(f"更新文件无法解析（{p}）: {exc}")
            if isinstance(obj, dict) and isinstance(obj.get("update"), dict):
                obj = obj["update"]
            try:
                updates.append(FederationClient.validate_update(obj))
            except FederationRequestError as exc:
                raise usage_error(f"更新文件非法（{p}）: {exc}")
        try:
            result = FederationClient().aggregate(
                updates, min_group=min_group, dp_epsilon=dp_epsilon,
                seed=seed)
        except DisclosureThresholdError as exc:
            print("\n❌ 聚合被拒：样本数低于披露阈值")
            print(f"   原因:   {exc}")
            raise CliError(
                str(exc), code="E_DISCLOSURE_THRESHOLD",
                details={"min_group": min_group,
                         "samples": sum(u["n"] for u in updates)})
        weights = [float(w) for w in result["weights"]]
        out_obj = {"weights": weights, "bias": float(result["bias"]),
                   "n": int(result["n"])}
        out_path = opts.get("--out")
        if out_path:
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2),
                         encoding="utf-8")
        print("\n✅ 联邦聚合完成（FedAvg 按样本数加权"
              + ("，DP 噪声已叠加" if dp_epsilon is not None else "") + "）")
        print(f"   参与方: {len(updates)} 方 / 聚合样本数 {out_obj['n']}"
              f"（披露阈值 {min_group}）")
        print(f"   维度:   {len(weights)}  偏置 {out_obj['bias']:.6f}")
        if out_path:
            print(f"   已保存: {out_path}")
        return {"weights": weights, "bias": out_obj["bias"], "n": out_obj["n"],
                "participants": len(updates), "min_group": min_group,
                "dp_epsilon": dp_epsilon, "seed": seed,
                "path": str(out_path) if out_path else None}

    def _cmd_oblivion(self, cmd):
        """消亡期：冷数据识别 + 不可逆销毁（遗忘权）"""
        if self.vault is None:
            print("❌ 请先登录")
            return
        if len(cmd) < 2:
            self._oblivion_help()
            return
        sub = cmd[1].lower()
        if sub == "scan":
            self._oblivion_scan()
        elif sub == "mark":
            self._oblivion_mark(cmd[2:])
        elif sub == "suggest":
            self._oblivion_suggest()
        elif sub == "archive":
            self._oblivion_archive(cmd[2:])
        elif sub == "restore":
            self._oblivion_restore(cmd[2:])
        elif sub == "archives":
            self._oblivion_archives()
        elif sub == "obliterate":
            self._oblivion_obliterate(cmd[2:])
        elif sub == "destroy":
            self._oblivion_destroy(cmd[2:])
        elif sub == "tombstones":
            self._oblivion_tombstones(cmd[2:])
        else:
            self._oblivion_help()

    def _oblivion_help(self):
        print("""
oblivion 用法（消亡期 — 冷数据识别/遗忘建议/冷归档/不可逆销毁，遗忘权）：
  oblivion scan              扫描冷数据（连续 180 天未访问）
  oblivion mark <引用>       标记冷数据（进入 cold 态）
  oblivion suggest           遗忘建议（冷数据 + 低价值 + 无活跃授权，可追溯）
  oblivion archive <引用> [--yes]   冷归档（密文打包，本地+网络冷存储，须 --yes）
  oblivion restore <引用> [--yes]   从归档恢复（须 --yes）
  oblivion archives          列出冷归档
  oblivion obliterate <引用> [--reason 理由] [--yes]
                            端到端遗忘（清理依赖 + 不可逆销毁，须 --yes）
  oblivion destroy <引用> [--reason 理由] [--yes]
                            不可逆销毁（高风险，须 --yes 二次确认）
  oblivion tombstones [条数] 查看删除审计（指纹留痕，不存原文）
    """)

    def _oblivion_scan(self):
        ls = LifecycleStage(self.vault)
        r = ls.scan()
        print(f"\n🥶 冷数据扫描（阈值 {r['threshold_days']} 天未访问）")
        if not r["cold"]:
            print("   ✅ 无冷数据")
            return
        for c in r["cold"]:
            print(f"   🧊 {c['ref'][:16]}…  [{c['schema']}] {c['size']}B  "
                  f"最近访问={c['last_access']}")
        print(f"\n   共 {r['count']} 条冷数据，可 oblivion mark <引用> 标记，"
              f"或 oblivion destroy <引用> --yes 销毁")

    def _oblivion_mark(self, args):
        if not args:
            print("用法: oblivion mark <引用>")
            return
        ls = LifecycleStage(self.vault)
        try:
            ls.transition(args[0], STAGE_COLD)
        except (ValueError, PermissionError) as e:
            print(f"❌ {e}")
            return
        print(f"✅ 已标记冷数据 {args[0][:16]}…")

    def _oblivion_suggest(self):
        ob = Oblivion(self.vault)
        lm = self._broker().lease_manager
        suggestions = ob.suggest(lease_manager=lm)
        print("\n💡 遗忘建议（冷数据 + 低价值 + 无活跃授权，来源可追溯）")
        if not suggestions:
            print("   ✅ 无可遗忘建议")
            return
        for s in suggestions:
            print(f"   🧊 {s['ref'][:16]}…  [{s['schema']}] "
                  f"{s['classification']} 得分={s['score']}")
            for r in s["reasons"]:
                print(f"       · {r}")
        print(f"\n   共 {len(suggestions)} 条，可 oblivion obliterate <引用> --yes 遗忘")

    def _oblivion_archive(self, args):
        if not args:
            print("用法: oblivion archive <引用> [--yes]")
            return
        ref = args[0]
        if "--yes" not in args:
            print(f"⚠️  冷归档 {ref[:16]}… 将把密文打包移出活跃存储（可恢复）")
            print("   确认请追加 --yes 再次执行")
            return
        ca = ColdArchive(self.vault, guards=[_lease_guard(self._broker())])
        try:
            r = ca.archive(ref, authorized=True)
        except (PermissionError, KeyError, ValueError, RuntimeError) as e:
            print(f"❌ {e}")
            return
        print(f"📦 已冷归档 {ref[:16]}…（本地+网络冷存储，checksum={r['checksum'][:16]}…）")
        print(f"   可 oblivion restore {ref[:16]}… --yes 恢复")
        self._refresh_ai()

    def _oblivion_restore(self, args):
        if not args:
            print("用法: oblivion restore <引用> [--yes]")
            return
        ref = args[0]
        if "--yes" not in args:
            print(f"⚠️  从归档恢复 {ref[:16]}…（校验 checksum 后解密恢复）")
            print("   确认请追加 --yes 再次执行")
            return
        ca = ColdArchive(self.vault)
        try:
            r = ca.restore(ref, authorized=True)
        except (PermissionError, KeyError, ValueError) as e:
            print(f"❌ {e}")
            return
        print(f"♻️  已从归档恢复 {ref[:16]}…（回到 active）")
        self._refresh_ai()

    def _oblivion_archives(self):
        ca = ColdArchive(self.vault)
        archives = ca.list_archives()
        if not archives:
            print("\n（暂无冷归档）")
            return
        print(f"\n📦 冷归档（共 {len(archives)} 份）")
        for a in archives:
            print(f"   {a['ref'][:16]}…  checksum={a['checksum'][:16]}…")

    def _oblivion_obliterate(self, args):
        if not args:
            print("用法: oblivion obliterate <引用> [--reason 理由] [--yes]")
            return
        ref = args[0]
        reason = ""
        confirmed = "--yes" in args
        for i, a in enumerate(args):
            if a == "--reason":
                if i + 1 < len(args):
                    reason = args[i + 1]
            elif a.startswith("--reason="):
                reason = a.split("=", 1)[1]

        if not confirmed:
            print(f"⚠️  端到端遗忘 {ref[:16]}… 将撤销授权+下架挂牌并不可逆销毁！")
            print("   确认请追加 --yes 再次执行（二次确认）")
            return

        ob = Oblivion(self.vault)
        lm = self._broker().lease_manager
        try:
            r = ob.obliterate(ref, reason=reason, authorized=True,
                              lease_manager=lm)
        except (PermissionError, KeyError, ValueError, RuntimeError) as e:
            print(f"❌ {e}")
            return
        deps = r["dependencies"]
        print(f"🗑️  已遗忘 {ref[:16]}…（撤销 {len(deps['revoked_leases'])} 张凭证、"
              f"下架 {len(deps['cancelled_listings'])} 个挂牌）")
        if r.get("tombstone") and r["tombstone"].get("fingerprint"):
            print(f"   审计指纹: {r['tombstone']['fingerprint'][:24]}…")
        self._refresh_ai()

    def _oblivion_destroy(self, args):
        if not args:
            print("用法: oblivion destroy <引用> [--reason 理由] [--yes]")
            return
        ref = args[0]
        reason = ""
        confirmed = "--yes" in args
        for i, a in enumerate(args):
            if a == "--reason":
                if i + 1 < len(args):
                    reason = args[i + 1]
            elif a.startswith("--reason="):
                reason = a.split("=", 1)[1]

        if not confirmed:
            print(f"⚠️  不可逆销毁 {ref[:16]}… 将彻底删除（不可恢复）！")
            print("   确认请追加 --yes 再次执行（二次确认）")
            return

        sh = Shredder(self.vault)
        try:
            r = sh.destroy(ref, reason=reason, authorized=True)
        except (PermissionError, KeyError, RuntimeError) as e:
            print(f"❌ {e}")
            return
        print(f"🗑️  已不可逆销毁 {ref[:16]}…")
        if reason:
            print(f"   理由: {reason}")
        print(f"   审计指纹: {r['tombstone']['fingerprint'][:24]}…")
        self._refresh_ai()

    def _oblivion_tombstones(self, args):
        limit = 50
        if args and args[0].isdigit():
            limit = int(args[0])
        rows = Shredder(self.vault).tombstones(limit=limit)
        if not rows:
            print("\n（暂无删除审计）")
            return
        print(f"\n🪦 删除审计（最近 {len(rows)} 条，指纹留痕不存原文）")
        for t in rows:
            print(f"   {t['ref'][:16]}…  [{t['schema']}] {t['size']}B  "
                  f"{t['deleted_at']}")
            print(f"      指纹={t['fingerprint'][:24]}…  "
                  f"理由={t['reason'] or '（未填）'}")

    def _cmd_doctor(self, cmd):
        """环境 / 数据 / 凭证自检。只读，不改任何东西。

        这一条**不要求能解锁**：装在别人的机器上、密码忘了、密钥坏了，
        恰恰是最需要诊断的时候。所以 ``run()`` 里对它做了前置拦截。
        """
        from dsai.core.doctor import Doctor, FAIL, WARN

        report = Doctor(self.identity, self.vault, self._egress_gate_or_none()).run()
        _render_doctor(report, as_json=self.json_mode)
        # 退出码不新增：有硬故障按通用错误（1），只有警告按部分成功（5）。
        if report["summary"][FAIL]:
            raise CliError("自检发现需要处理的问题",
                           hint="见上方 ❌ 项的建议")
        if report["summary"][WARN]:
            raise partial_error("自检完成，但有需要注意的项",
                                hint="见上方 ⚠️ 项；不影响继续使用")
        return report

    def _egress_gate_or_none(self):
        """闸门实例：解锁状态才拿得到，未解锁时返回 ``None``。"""
        try:
            return self.gate
        except Exception:
            return None

    def _cmd_debug(self, cmd):
        """调试信息"""
        if "--system-info" in cmd:
            import platform
            info = {
                "os": f"{platform.system()} {platform.release()}",
                "python": platform.python_version(),
                "data_dir": str(self.identity.data_dir),
                "did": self.identity.did,
                "unlocked": self.identity.is_unlocked,
                "version": __import__("dsai").__version__,
            }
            print("\n系统信息:")
            print(f"   OS: {info['os']}")
            print(f"   Python: {info['python']}")
            print(f"   数据目录: {info['data_dir']}")
            print(f"   DID: {info['did']}")
            print(f"   解锁状态: {info['unlocked']}")
            return info
        return {"usage": True}


    def _format_size(self, size: int) -> str:
        """格式化文件大小"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024:
                return f"{size:.1f}{unit}"
            size /= 1024
        return f"{size:.1f}TB"


_DOCTOR_ICON = {"ok": "✅", "warn": "⚠️ ", "fail": "❌", "skip": "⏭️ "}


def _render_doctor(report, as_json=False):
    """把诊断报告打成给人看的文本。``--json`` 下不打印（由外层输出结构体）。"""
    if as_json:
        return
    print("\n🩺 DSAI-OS 自检")
    print("-" * 74)
    for c in report["checks"]:
        icon = _DOCTOR_ICON.get(c["level"], "  ")
        title = c["title"]
        pad = " " * max(2, 22 - _text_width(title))
        print(f"{icon} {title}{pad}{c.get('detail') or ''}")
        if c.get("hint"):
            print(f"   └─ {c['hint']}")
    s = report["summary"]
    print("-" * 74)
    verdict = {"ok": "全部正常", "warn": "能继续用，但有需要注意的项",
               "fail": "有需要处理的问题"}[report["status"]]
    print(f"结果：{verdict}　（正常 {s['ok']} · 注意 {s['warn']} · "
          f"需处理 {s['fail']} · 跳过 {s['skip']}）")
    if report["status"] != "ok":
        print("提示：doctor 只诊断不改数据。按上面 └─ 的建议逐条处理即可。")


def _text_width(s):
    """终端显示宽度：CJK 与全角符号按 2 计。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in str(s))


_GLOBAL_HELP = """
DSAI-OS — 数据主权 AI 操作系统

用法：
  dsai                         进入交互式命令行（REPL）
  dsai <命令> [参数...]         执行一次后退出，退出码见下
  dsai --version | --help

全局开关（可放在命令前后）：
  --json              输出 {"ok":bool,"data":...} —— 供脚本解析，stdout 只含 JSON
  --password-stdin    从 stdin 读主密码（自动化首选）
  --no-prompt         禁止任何交互提示，缺失信息直接失败（退出码 4）
  --yes               跳过二次确认（等价于多数命令的 --yes）
  --offline           禁止一切出站动作（模型下载等）
  -v, --verbose       额外诊断信息（输出到 stderr）

环境变量：
  DSAI_PASSWORD       主密码。注意：同机进程可读取，仅限本机自动化使用

退出码：
  0 成功   1 通用错误   2 参数错误   3 数据不存在/引用无法解析
  4 认证失败   5 部分成功   6 策略拒绝（never 档 / --offline / 缺凭证或凭证失效）

常用命令：
  ls [分类]          列出条目          stats           统计
  search <关键词>    搜索              get <引用>      读取
  put <文件>         存入              export <引用>   导出
  doctor             自检（环境/数据/凭证，只读）
  llm status         AI 能力阶梯       model list      模型状态
  sync status        同步状态          audit           访问审计
  help               命令明细
"""


def main(argv=None):
    """命令行入口。返回进程退出码（``console_scripts`` 会 sys.exit 它）。"""
    _configure_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = parse_global(argv)

    from dsai import __version__

    if opts.show_version:
        if opts.json:
            emit_json(json_envelope_ok({"version": __version__, "name": "dsai-os"}))
        else:
            print(f"DSAI-OS v{__version__}")
        return 0

    if opts.show_help:
        if opts.json:
            emit_json(json_envelope_ok({"help": _GLOBAL_HELP.strip()}))
        else:
            print(_GLOBAL_HELP.strip())
        return 0

    app = DSAIOS(opts)
    if opts.interactive:
        app.start()
        return 0
    return app.run(opts)



def _configure_console():
    """在 Windows 上启用 UTF-8，并修复打包 exe 双击时失效的标准输入输出句柄。

    PyInstaller onefile 打包的控制台程序，由资源管理器双击启动时，子进程的
    stdin/stdout 句柄可能未被正确继承，导致 input() 与 getpass 读不到键盘
    （表现为停在「设置主密码:」敲键盘无反应）。这里检测并重连到当前控制台
    （CONIN$/CONOUT$）恢复交互。仅在打包运行（sys.frozen）时重连，避免干扰
    源码运行与测试环境。
    """
    import sys
    if sys.platform == "win32":
        frozen = bool(getattr(sys, "frozen", False))
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            # 打包后若没有控制台（理论上 console=True 会分配），防御性补一个
            if frozen and k32.GetConsoleWindow() == 0:
                k32.AllocConsole()
            k32.SetConsoleOutputCP(65001)
            k32.SetConsoleCP(65001)
        except Exception:
            pass
        if frozen:
            for name, mode, dev in (("stdin", "r", "CONIN$"),
                                    ("stdout", "w", "CONOUT$"),
                                    ("stderr", "w", "CONOUT$")):
                stream = getattr(sys, name, None)
                bad = stream is None
                if not bad:
                    try:
                        if stream.fileno() < 0:
                            bad = True
                    except Exception:
                        bad = True
                if bad:
                    try:
                        setattr(sys, name, open(
                            dev, mode, encoding="utf-8", errors="replace",
                            buffering=1 if mode == "w" else -1,
                        ))
                    except Exception:
                        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            pass


def _read_password(prompt):
    """读取密码。

    Windows 下直接走控制台（msvcrt.getwch 逐字符读取并回显 ``*``），
    不依赖 getpass 对 sys.stdin 的判定——打包 exe 双击时 stdin 可能失效，
    getpass 会回退读 stdin 而卡死。控制台不可用或非 Windows 时回退 getpass，
    最后回退 input()。三者都失败才抛异常。
    """
    if sys.platform == "win32":
        try:
            import msvcrt
            sys.stdout.write(prompt)
            sys.stdout.flush()
            chars = []
            while True:
                ch = msvcrt.getwch()
                if ch in ("\r", "\n"):
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    return "".join(chars)
                if ch == "\x08":  # 退格
                    if chars:
                        chars.pop()
                        sys.stdout.write("\b \b")
                        sys.stdout.flush()
                elif ch in ("\x00", "\xe0"):  # 功能键/方向键前缀，吞掉下一字节
                    msvcrt.getwch()
                elif ch == "\x03":  # Ctrl-C
                    raise KeyboardInterrupt
                else:
                    chars.append(ch)
                    sys.stdout.write("*")
                    sys.stdout.flush()
        except KeyboardInterrupt:
            raise
        except Exception:
            pass
    try:
        return getpass.getpass(prompt)
    except Exception:
        return input(prompt)


if __name__ == "__main__":
    sys.exit(main())
