#!/usr/bin/env python3
"""设置存储（v3 P1）。

三项设计决定，每条都对应一个具体的失效模式：

1. **白名单，不是宽松合并。** 未知键直接拒绝。宽松合并会让一个拼错的键
   静默写进存储、永远不生效，而用户以为自己改了。
2. **安全档与互联档改之前要密码。** 设置面板是驾驶舱里唯一能改变「数据能去哪」
   的地方，它必须比文件删除更难触发。
3. **新条目出站下限只允许往严改**（``open → gated → never``）。一键放宽等于给
   历史数据开后门：昨天标了 gated 的两千条记录会在今天全部变成可外传。
   往松必须逐条改单个条目，这是 `egress policy` 的职责，不是设置页的。

关于 ``security.default_egress_policy`` 的确切语义（v1.1.0 修正）

这一项是**新条目的出站下限**，不是「默认档位」。两者的差别很具体：

- 当默认档位讲，它必须能表达「公开内容仍是 open、其余 gated」——那正是按分类
  定档的结果，设置项本身就没有存在意义了；而如果让它**覆盖**分类定档，一个
  ``open`` 就能把带 PII 的条目一并变成可外传，这比没有设置项更危险。
- 当下限讲，它只做一件事：把自动定档的结果往上抬。默认值因此必须是 ``open``
  （= 不额外加严，行为与 v1.0 完全一致）；选 ``gated`` / ``never`` 才会把新条目
  整体抬严。收紧由 ``egress.tighten()`` 执行，放宽在这里永远做不到。

存储走身份层的主密钥（AES-256-GCM），文件是 ``<data_dir>/.meta/settings.enc``。
"""

import json
from pathlib import Path

from dsai.core.egress import POLICY_RANK

SETTINGS_FILE = "settings.enc"

SCHEMA = {
    # ---- 常规 ----
    "ui.theme": {
        "tier": "general", "type": "enum", "default": "dark",
        "choices": ["dark", "light"], "label": "界面主题",
    },
    "ui.page_size": {
        "tier": "general", "type": "int", "default": 50,
        "min": 10, "max": 500, "label": "每页条数",
    },
    "ui.time_format": {
        "tier": "general", "type": "enum", "default": "24h",
        "choices": ["24h", "12h"], "label": "时间格式",
    },
    "ui.landing": {
        "tier": "general", "type": "enum", "default": "overview",
        "choices": ["overview", "browse", "sessions"], "label": "默认落地页",
    },
    "ai.mode": {
        "tier": "general", "type": "enum", "default": "auto",
        "choices": ["auto", "local", "rules"], "label": "推理模式",
    },
    # ---- 安全（改动需密码） ----
    "security.idle_timeout_min": {
        "tier": "security", "type": "int", "default": 30,
        "min": 1, "max": 240, "label": "界面空闲退出（分钟）",
    },
    "security.allow_plaintext_preview": {
        "tier": "security", "type": "bool", "default": True,
        "label": "允许界面内预览明文",
    },
    "security.default_egress_policy": {
        "tier": "security", "type": "enum", "default": "open",
        "choices": ["open", "gated", "never"], "label": "新条目出站下限",
        "hint": "只抬高新条目的默认档，不放宽；open = 不额外加严（公开内容 open、其余 gated）",
    },
    # ---- 互联（改动需密码） ----
    "interconnect.archive_enabled": {
        "tier": "interconnect", "type": "bool", "default": False,
        "label": "允许网页归档抓取",
    },
    "interconnect.model_source": {
        "tier": "interconnect", "type": "enum", "default": "modelscope",
        "choices": ["modelscope", "hf-mirror", "huggingface"],
        "label": "模型下载源",
    },
}

_GATED_TIERS = ("security", "interconnect")


class SettingsError(Exception):
    def __init__(self, message, hint=None):
        super().__init__(message)
        self.message = message
        self.hint = hint


def _path(identity) -> Path:
    return Path(identity.data_dir) / ".meta" / SETTINGS_FILE


def defaults() -> dict:
    return {k: spec["default"] for k, spec in SCHEMA.items()}


def load(identity) -> dict:
    """读设置。身份未解锁或存储损坏时返回默认值——设置读取不能把界面卡死。"""
    values = defaults()
    if identity is None or not getattr(identity, "is_unlocked", False):
        return values
    path = _path(identity)
    if not path.exists():
        return values
    try:
        raw = identity._decrypt(path.read_bytes(), identity.get_master_key())
        stored = json.loads(raw.decode("utf-8"))
    except Exception:
        return values
    if isinstance(stored, dict):
        for key, value in stored.items():
            if key in SCHEMA:
                values[key] = value
    return values


def _save(identity, values: dict) -> None:
    path = _path(identity)
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = identity._encrypt(
        json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        identity.get_master_key(),
    )
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(blob)
    tmp.replace(path)


def _coerce(key: str, value):
    spec = SCHEMA[key]
    kind = spec["type"]
    if kind == "enum":
        text = str(value).strip()
        if text not in spec["choices"]:
            raise SettingsError(
                f"{spec['label']} 只接受 {'/'.join(spec['choices'])}，收到 {text!r}"
            )
        return text
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
        raise SettingsError(f"{spec['label']} 需要布尔值，收到 {value!r}")
    if kind == "int":
        try:
            num = int(value)
        except (TypeError, ValueError):
            raise SettingsError(f"{spec['label']} 需要整数，收到 {value!r}")
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and num < lo:
            raise SettingsError(f"{spec['label']} 不能小于 {lo}")
        if hi is not None and num > hi:
            raise SettingsError(f"{spec['label']} 不能大于 {hi}")
        return num
    raise SettingsError(f"未实现的设置类型: {kind}")


def apply(identity, updates: dict, password: str = None) -> dict:
    """校验并写入。返回写入后的完整设置。"""
    if not isinstance(updates, dict) or not updates:
        raise SettingsError("没有要修改的设置项")
    unknown = sorted(k for k in updates if k not in SCHEMA)
    if unknown:
        raise SettingsError(
            f"未知设置项: {', '.join(unknown)}",
            hint="只接受白名单内的键；拼错的键不会静默生效",
        )

    current = load(identity)
    tiers = {SCHEMA[k]["tier"] for k in updates}
    if tiers & set(_GATED_TIERS):
        if not password:
            raise SettingsError("修改安全或互联设置需要输入密码")
        from dsai.core.profile import verify_password
        if not verify_password(identity, password):
            raise SettingsError("密码不正确")

    updated = dict(current)
    for key, value in updates.items():
        updated[key] = _coerce(key, value)

    old_policy = current["security.default_egress_policy"]
    new_policy = updated["security.default_egress_policy"]
    if POLICY_RANK[new_policy] < POLICY_RANK[old_policy]:
        raise SettingsError(
            f"新条目出站下限只能往严改：{old_policy} → {new_policy} 是放宽",
            hint="放宽下限会让新条目整体变得更可外传。"
                 "要放宽请用 `dsai egress policy <ref> <policy>` 逐条改",
        )

    _save(identity, updated)
    return updated


def describe(identity) -> dict:
    """给界面用的分组视图：值 + 元信息（类型、范围、可选项、中文名）。"""
    values = load(identity)
    groups = {"general": [], "security": [], "interconnect": []}
    for key, spec in SCHEMA.items():
        item = {
            "key": key,
            "label": spec["label"],
            "tier": spec["tier"],
            "type": spec["type"],
            "value": values[key],
        }
        for extra in ("choices", "min", "max", "hint"):
            if extra in spec:
                item[extra] = spec[extra]
        groups[spec["tier"]].append(item)
    return {"values": values, "groups": groups,
            "needs_password": list(_GATED_TIERS)}
