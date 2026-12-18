#!/usr/bin/env python3
"""CLI 对外契约：全局参数、退出码、结构化错误。

这个模块只放「被脚本依赖的东西」——退出码、JSON 包络、错误码字符串。
命令实现在 ``cli.py``，两者分开是为了让契约能被单独测试与引用：
一旦退出码变了，外部脚本就会坏，改动代价必须显式可见。

退出码表见 ``docs/delivery-roadmap.md`` §5.3，此处是唯一实现来源。
"""

import os
import sys

# ---- 退出码（§5.3）----
EXIT_OK = 0        # 成功
EXIT_ERROR = 1     # 通用错误
EXIT_USAGE = 2     # 参数错误
EXIT_NOT_FOUND = 3 # 数据不存在 / 引用无法解析
EXIT_AUTH = 4      # 认证失败
EXIT_PARTIAL = 5   # 部分成功（批量操作有失败项）
EXIT_POLICY = 6    # 策略拒绝（出站 never 档 / --offline / 域名不在白名单）

# 错误码字符串 → 退出码。字符串进 JSON，退出码进 shell。
_CODE_TO_EXIT = {
    "E_ERROR": EXIT_ERROR,
    "E_USAGE": EXIT_USAGE,
    "E_NOT_FOUND": EXIT_NOT_FOUND,
    "E_AUTH": EXIT_AUTH,
    "E_PARTIAL": EXIT_PARTIAL,
    "E_POLICY_NEVER": EXIT_POLICY,
    "E_POLICY_INVALID": EXIT_POLICY,
    "E_OFFLINE": EXIT_POLICY,
    "E_HOST_NOT_ALLOWED": EXIT_POLICY,
    # v0.9.0 凭证层：这些同样是「不做这件事」，不是「做不了」——
    # 落到 E_ERROR(1) 会让脚本把它当临时失败去重试，重试一万次也不会有凭证。
    "E_NO_CAP": EXIT_POLICY,
    "E_CAP_INVALID": EXIT_POLICY,
    "E_CAP_SCOPE": EXIT_POLICY,
    "E_CAP_EXPIRED": EXIT_POLICY,
    "E_CAP_REVOKED": EXIT_POLICY,
    "E_USES_EXCEEDED": EXIT_POLICY,
    "E_RESHARE_FORBIDDEN": EXIT_POLICY,
    # v3 P3 网页归档：目标被 SSRF 防护拒绝、或开关没开——都是「不做」，
    # 不是临时故障。归到 6 才能让脚本区分「换一个 URL」与「重试同一件事」。
    "E_TARGET_BLOCKED": EXIT_POLICY,
    "E_ARCHIVE_DISABLED": EXIT_POLICY,
    # v3 P4 互联：坏包与入站复核拒绝同样不是临时故障——重发同一个包不会有结果，
    # 得让发送方修包或补证明。
    "E_BUNDLE_INVALID": EXIT_POLICY,
    "E_INGRESS_REJECTED": EXIT_POLICY,
    # 交易期：副本交易已作废（不是「暂时没开」），合规拦截同样不是临时故障——
    # 换参数重试也不会过，脚本不该把它当可重试失败。
    "E_TRADE_FORBIDDEN": EXIT_POLICY,
    "E_TRADE_BLOCKED": EXIT_POLICY,
    # T4 双主体：交付被拒（撤销/过期/次数用尽/规格不符/通道不对）与信封非法
    # 都是「不做这件事」，重试同一请求不会有结果；端点不可达才是可重试错误（1）。
    "E_DELIVERY_REFUSED": EXIT_POLICY,
    "E_ENVELOPE_INVALID": EXIT_POLICY,
    "E_DELIVERY_UNREACHABLE": EXIT_ERROR,
    # T5 撮合目录：目录拒收（带正文/密钥/映射/价格字段、签名不符、未声明字段、
    # 找不到对象）同样不是临时故障——重发同一个包不会有结果；目录不可达才是
    # 可重试错误（1）。
    "E_DIRECTORY_REJECTED": EXIT_POLICY,
    "E_DIRECTORY_UNREACHABLE": EXIT_ERROR,
    # T6 隐私计算：联邦握手被拒（用途不符/无效/撤销/过期/次数用尽/通道不对）
    # 与聚合样本数低于披露阈值都是「不做这件事」（6）；端点不可达可重试（1）。
    "E_FEDERATION_REFUSED": EXIT_POLICY,
    "E_FEDERATION_UNREACHABLE": EXIT_ERROR,
    "E_DISCLOSURE_THRESHOLD": EXIT_POLICY,
    # T2 补齐：撤销/成交时找不到有效授权、撤回/成交时挂牌不存在——
    # 同属「不做这件事」（策略拒绝），不是临时故障。
    "E_NO_VALID_LEASE": EXIT_POLICY,
    "E_NO_SUCH_LISTING": EXIT_POLICY,
    # v3 P5 语音：格式/时长不合规是**输入问题**（改文件即可重试），不是策略拒绝，
    # 所以归 2 而不是 6——脚本不该把它当"换个说法再试一次"。
    "E_AUDIO_FORMAT": EXIT_USAGE,
    "E_AUDIO_TOO_LONG": EXIT_USAGE,
    "E_AUDIO_UNKNOWN_DURATION": EXIT_USAGE,
}


class CliError(Exception):
    """命令失败的结构化表达。

    携带机器可读的 ``code`` 与人类可读的 ``message``。``exit_code`` 可由
    code 推导，也可显式指定（少数命令需要 5 而 code 仍是 E_ERROR）。
    ``details`` 是可选的机器可读附加上下文（例如合规拦截的 ``blocks`` 列表），
    仅供调用方（UI 服务端 / 脚本）展示具体原因，不改变退出码或错误码。
    """

    def __init__(self, message, code="E_ERROR", exit_code=None, hint=None,
                 details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint
        self.details = details
        self.exit_code = (
            exit_code if exit_code is not None else _CODE_TO_EXIT.get(code, EXIT_ERROR)
        )


def _error_details(result) -> dict:
    """把合规审查/预检结论压成 ``CliError.details``（不含明文）。"""
    if not isinstance(result, dict):
        return {}
    return {
        "passed": bool(result.get("passed")),
        "blocks": list(result.get("blocks") or []),
        "warnings": list(result.get("warnings") or []),
        "findings": list(result.get("findings") or []),
    }


def auth_error(message, hint=None):
    return CliError(message, code="E_AUTH", hint=hint)


def usage_error(message, hint=None):
    return CliError(message, code="E_USAGE", hint=hint)


def not_found(message, hint=None):
    return CliError(message, code="E_NOT_FOUND", hint=hint)


def partial_error(message, hint=None):
    """部分成功：动作执行了，但有子项没达到预期（退出码 5）。

    典型场景是批量导入/离线包导入——「写了 12 个文件、2 个没写」既不是
    成功也不是失败，脚本按 0 继续会带着半个状态往下跑。
    """
    return CliError(message, code="E_PARTIAL", hint=hint)


def policy_denied(message, code="E_POLICY_NEVER", hint=None):
    """出站被策略拒绝。

    与「参数错了」「数据不存在」分开成独立退出码：脚本常常需要区分
    「我不会做这件事」和「这件事做不了」——前者不该重试，后者可以。
    """
    return CliError(message, code=code, hint=hint)


# ---- 全局参数 ----

class GlobalOptions:
    """一次性执行时的全局开关。

    与命令自己的 positional 参数分离：命令实现只看 ``rest``，
    不需要知道 ``--json`` 这种东西存在。
    """

    __slots__ = (
        "json", "password_stdin", "no_prompt", "assume_yes",
        "offline", "verbose", "show_version", "show_help", "command",
        "profile",
    )

    def __init__(self):
        self.json = False
        self.password_stdin = False
        self.no_prompt = False
        self.assume_yes = False
        self.offline = False
        self.verbose = False
        self.show_version = False
        self.show_help = False
        self.command = []
        self.profile = None

    @property
    def interactive(self):
        """无命令 → 进 REPL。"""
        return not self.command

    @property
    def password_from_env(self):
        return os.environ.get("DSAI_PASSWORD") or None


# 这些开关可以从 argv 任意位置抽出；``--`` 之后一律不动。
_BOOL_FLAGS = {
    "--json": "json",
    "--password-stdin": "password_stdin",
    "--no-prompt": "no_prompt",
    "--yes": "assume_yes",
    "-y": "assume_yes",
    "--offline": "offline",
    "--verbose": "verbose",
    "-v": "verbose",
}


def parse_global(argv):
    """把全局开关从 argv 里剥出来。

    返回 ``GlobalOptions``。设计约束：

    - ``--yes`` **同时**保留在命令参数中——已有命令（``oblivion``/``rm``）
      自己在 args 里查 ``--yes``，不能因为收编全局开关而让它们回归成交互确认。
    - ``--help`` / ``--version`` 在任意位置都识别：``dsai --json --version``
      必须能正常工作，按位置判断会让它退化成一个要密码的命令。
    - ``--`` 之后全部原样传递给命令，用于关键词里恰好含 ``--json`` 的极端场景。
    """
    opts = GlobalOptions()
    rest = []
    passthrough = False

    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if passthrough:
            rest.append(arg)
            continue
        if arg == "--":
            passthrough = True
            continue
        if arg in ("-h", "--help"):
            opts.show_help = True
            continue
        if arg == "--version":
            opts.show_version = True
            continue
        # --profile 需要取值，不能当布尔开关处理；也保留在命令参数之外。
        if arg == "--profile":
            if i < len(argv):
                opts.profile = argv[i]
                i += 1
            continue
        if arg.startswith("--profile="):
            opts.profile = arg.split("=", 1)[1]
            continue
        if arg in _BOOL_FLAGS:
            setattr(opts, _BOOL_FLAGS[arg], True)
            # --yes 需要同时留在命令参数里（见上方约束）
            if arg in ("--yes", "-y"):
                rest.append("--yes")
            continue
        rest.append(arg)

    opts.command = rest
    return opts


def json_envelope_ok(data):
    return {"ok": True, "data": data}


def json_envelope_error(err):
    out = {"ok": False, "error": {"code": err.code, "message": err.message}}
    if err.hint:
        out["error"]["hint"] = err.hint
    return out


def emit_json(obj):
    """把结果写到 stdout，确保 UTF-8 且不带任何额外文本。"""
    import json
    text = json.dumps(obj, ensure_ascii=False, default=str)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.stdout.write(text + "\n")
    sys.stdout.flush()
