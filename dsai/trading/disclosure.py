#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 披露规格（ViewSpec）事前判定

回答「这个颗粒度能不能给」——**先判能不能给，再算怎么给**。
真正把视图算出来（脱敏/聚合/加噪）由 ``anonymize.py`` 在交付时执行；
本模块只做纯函数判定，不读密文、不连网络、不调 LLM/UI。

披露规格只有三类 kind（见 docs/trade-model.md §4.1）：
    - ``record_view``  逐条记录的若干字段（可带泛化/打码）
    - ``aggregate``    分组统计值，必须 ``min_group ≥ 20``
    - ``model_update`` 模型参数/梯度（可带 DP）

**没有第四类**：出现未知 kind 一律拒绝（默认拒绝、显式授权）。

判定链（任一步失败即拒，``unsatisfied`` 返回全部失败原因）：
    1. kind 必须在三类之内（未知 → ``unknown_kind``）
    2. 引用字段须在 Offer 字段白名单内（越界 → ``field_not_allowed``）
    3. 字段不得含直接标识符（→ ``direct_identifier``，不是打码问题，是不该进视图）
    4. 非 public 的 ``record_view`` 字段须带 transform（→ ``transform_required``）
    5. ``aggregate`` 的 ``min_group`` 须 ≥ 20（可用行数不足也拒）
    6. sensitive（或 Offer 要求）的聚合/模型更新须开 DP 且 ε ≤ 1.0
    7. 分类 × 用途矩阵（§4.3；如 sensitive + modeling 一律拒）
    8. 披露分类不得越过 Offer 声明的上限（更粗可以、更细不行）

分类派生（M2）：``derive_classification`` 从 vault 元数据取最高档；
调用方申报的分类只作比对（``claimed_matches``），不一致即拒。
"""

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional

from dsai.trading.constants import (
    CLASSIFICATION_PUBLIC,
    CLASSIFICATION_PERSONAL,
    CLASSIFICATION_SENSITIVE,
    CLASSIFICATION_CRITICAL,
    CLASSIFICATIONS,
)

# 披露规格的三类 kind —— 没有第四类
VIEW_RECORD = "record_view"
VIEW_AGGREGATE = "aggregate"
VIEW_MODEL_UPDATE = "model_update"
VIEW_KINDS = (VIEW_RECORD, VIEW_AGGREGATE, VIEW_MODEL_UPDATE)

# 聚合最小分组（可调高不可调低）
MIN_GROUP_FLOOR = 20

# sensitive 的差分隐私上限
SENSITIVE_EPSILON_MAX = 1.0

# 直接标识符：永不进视图（打码后的标识符仍是标识符）
DIRECT_IDENTIFIERS = frozenset({
    "name", "full_name", "real_name", "姓名", "真实姓名",
    "phone", "mobile", "tel", "telephone", "手机号", "手机", "电话",
    "id_card", "id_number", "idcard", "身份证", "身份证号", "证件号",
    "passport", "护照",
    "email", "e-mail", "邮箱", "电子邮箱",
    "address", "home_address", "住址", "家庭住址", "详细地址",
    "birth_date", "birthday", "dob", "出生日期", "生日",
    "bank_card", "bank_account", "银行卡", "银行账号", "账号",
    "lat", "lng", "latitude", "longitude", "gps", "经纬度",
    "ip", "ip_address", "mac", "device_id",
})

_RANK = {
    CLASSIFICATION_PUBLIC: 0,
    CLASSIFICATION_PERSONAL: 1,
    CLASSIFICATION_SENSITIVE: 2,
    CLASSIFICATION_CRITICAL: 3,
}

# 分类 × 用途矩阵（docs/trade-model.md §4.3）：
# classification -> purpose -> 允许的 view kind 集合
_MATRIX: Dict[str, Dict[str, frozenset]] = {
    CLASSIFICATION_PUBLIC: {
        "analysis": frozenset({VIEW_RECORD, VIEW_AGGREGATE}),
        "modeling": frozenset({VIEW_RECORD, VIEW_AGGREGATE}),
        "training": frozenset({VIEW_RECORD, VIEW_AGGREGATE}),
    },
    CLASSIFICATION_PERSONAL: {
        "analysis": frozenset({VIEW_RECORD, VIEW_AGGREGATE}),
        "modeling": frozenset({VIEW_AGGREGATE, VIEW_MODEL_UPDATE}),
        "training": frozenset({VIEW_MODEL_UPDATE}),
    },
    CLASSIFICATION_SENSITIVE: {
        "analysis": frozenset({VIEW_AGGREGATE}),
        "modeling": frozenset(),
        "training": frozenset({VIEW_MODEL_UPDATE}),
    },
    CLASSIFICATION_CRITICAL: {
        "analysis": frozenset(),
        "modeling": frozenset(),
        "training": frozenset(),
    },
}


# ----------------------------------------------------------------------
# 分类派生（M2：由 vault 元数据派生，不接受申报）
# ----------------------------------------------------------------------
def classification_rank(cls: Optional[str]) -> int:
    """分类档位（未知按 personal 保守处理）。"""
    return _RANK.get(cls or "", _RANK[CLASSIFICATION_PERSONAL])


def derive_classification(metas: Iterable[Optional[Dict[str, Any]]]) -> str:
    """由条目元数据取最高档派生分类（M2）。

    多个 refs 的混合档 Offer 按最高档派生（整包按最严档），
    不会悄悄降到最低档。
    """
    found: List[str] = []
    for meta in metas:
        if not meta:
            continue
        cls = meta.get("classification")
        if cls in CLASSIFICATIONS:
            found.append(cls)
    if not found:
        return CLASSIFICATION_PERSONAL
    return max(found, key=classification_rank)


def claimed_matches(derived: str, claimed: Optional[str]) -> bool:
    """调用方申报值只作比对：未申报（None/空）视为不冲突；申报了须一致。"""
    if claimed in (None, ""):
        return True
    return claimed == derived


def purpose_allowed(classification: str, purpose: Optional[str]) -> bool:
    """分类 × 用途是否允许（R1 的粗判；不涉及具体视图）。"""
    kinds = _MATRIX.get(classification, {}).get(purpose or "")
    return bool(kinds)


# ----------------------------------------------------------------------
# 字段提取
# ----------------------------------------------------------------------
def _field_name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return str(entry.get("name") or entry.get("field") or "")
    return ""


def _referenced_fields(view_spec: Dict[str, Any]) -> List[str]:
    """收集 ViewSpec 引用的全部字段名（去重、保序）。"""
    out: List[str] = []

    def add(name: str):
        if name and name not in out:
            out.append(name)

    kind = view_spec.get("kind")
    if kind == VIEW_RECORD:
        fields = view_spec.get("fields")
        if isinstance(fields, list):
            for f in fields:
                add(_field_name(f))
    elif kind == VIEW_AGGREGATE:
        for f in view_spec.get("group_by") or []:
            add(_field_name(f))
        for m in view_spec.get("metrics") or []:
            # metrics 的 name 是输出列名（count/avg），不是引用字段；
            # 只有 ``field`` 才指向原始条目里的字段（须受白名单/标识符约束）。
            if isinstance(m, dict) and m.get("field"):
                add(str(m["field"]))
    elif kind == VIEW_MODEL_UPDATE:
        for f in view_spec.get("features") or []:
            add(_field_name(f))
    return out


def _is_direct_identifier(name: str) -> bool:
    return (name or "").strip().lower() in DIRECT_IDENTIFIERS


def _dp_epsilon(view_spec: Dict[str, Any]) -> Optional[float]:
    dp = view_spec.get("dp")
    if not isinstance(dp, dict):
        return None
    if dp.get("enabled") is False:
        return None
    eps = dp.get("epsilon")
    if isinstance(eps, (int, float)) and not isinstance(eps, bool):
        return float(eps)
    return None


# ----------------------------------------------------------------------
# 披露分类计算（§4.4）
# ----------------------------------------------------------------------
def set_disclosure_class(view_spec: Dict[str, Any], *,
                         classification: str,
                         offer_disclosure: Optional[Dict[str, Any]] = None
                         ) -> str:
    """按 §4.4 计算视图的披露分类：public / personal / sensitive / illegal。

    - ``record_view`` → 所含字段敏感度取最高（含直接标识符 → illegal）
    - ``aggregate``   → ``min_group ≥ 20`` 且（sensitive 时 DP 已开）→ public，否则 personal
    - ``model_update`` → personal（模型可能记忆个体，不因 DP 降到 public）
    """
    kind = view_spec.get("kind")
    if kind == VIEW_RECORD:
        fields = _referenced_fields(view_spec)
        if any(_is_direct_identifier(f) for f in fields):
            return "illegal"
        sens = (offer_disclosure or {}).get("field_sensitivity") or {}
        cls = classification
        for f in fields:
            candidate = sens.get(f)
            if candidate in CLASSIFICATIONS and classification_rank(candidate) > classification_rank(cls):
                cls = candidate
        return cls
    if kind == VIEW_AGGREGATE:
        mg = view_spec.get("min_group")
        ok_group = isinstance(mg, int) and not isinstance(mg, bool) and mg >= MIN_GROUP_FLOOR
        dp_ok = True
        if classification == CLASSIFICATION_SENSITIVE:
            eps = _dp_epsilon(view_spec)
            dp_ok = eps is not None and eps <= SENSITIVE_EPSILON_MAX
        return CLASSIFICATION_PUBLIC if (ok_group and dp_ok) else CLASSIFICATION_PERSONAL
    if kind == VIEW_MODEL_UPDATE:
        return CLASSIFICATION_PERSONAL
    return "illegal"


# ----------------------------------------------------------------------
# 判定链（§4.4）
# ----------------------------------------------------------------------
def judge_view(view_spec: Any, *, classification: str, purpose: Optional[str],
               offer_disclosure: Optional[Dict[str, Any]] = None,
               available_rows: Optional[int] = None) -> Dict[str, Any]:
    """事前判定：这个 ViewSpec 能不能在给定分类/用途下给出。

    Returns:
        ``{"ok": bool, "view_digest": str, "disclosure_class": str,
           "unsatisfied": [{"rule": str, "detail": str}, ...]}``
    """
    unsat: List[Dict[str, str]] = []

    def fail(rule: str, detail: str):
        unsat.append({"rule": rule, "detail": detail})

    if not isinstance(view_spec, dict):
        fail("unknown_kind", "披露规格须为对象")
        return _result(view_spec, classification, offer_disclosure, unsat)

    kind = view_spec.get("kind")
    if kind not in VIEW_KINDS:
        fail("unknown_kind",
             f"未知披露类型: {kind!r}（仅支持 {'/'.join(VIEW_KINDS)}）")
        return _result(view_spec, classification, offer_disclosure, unsat)

    disclosure = offer_disclosure or {}
    fields = _referenced_fields(view_spec)

    # 2. 字段白名单（Offer 声明 fields 时）
    allowed_fields = disclosure.get("fields")
    if allowed_fields is not None:
        allowed_set = set(allowed_fields)
        over = [f for f in fields if f not in allowed_set]
        if over:
            fail("field_not_allowed",
                 f"字段不在披露白名单内: {', '.join(over)}")

    # 3. 直接标识符
    direct = [f for f in fields if _is_direct_identifier(f)]
    if direct:
        fail("direct_identifier",
             f"直接标识符不得进入视图: {', '.join(direct)}")

    # 4. 非 public record_view 的字段须带 transform
    if kind == VIEW_RECORD and classification != CLASSIFICATION_PUBLIC:
        raw_fields = set(disclosure.get("non_sensitive_fields") or [])
        entries = view_spec.get("fields") or []
        missing = []
        for f in entries:
            name = _field_name(f)
            if not name or name in raw_fields:
                continue
            has_transform = isinstance(f, dict) and bool(f.get("transform"))
            if not has_transform:
                missing.append(name)
        if missing:
            fail("transform_required",
                 f"非 public 的逐条字段须带 transform: {', '.join(missing)}")

    # 5/6. min_group 与 DP
    offer_min_group = disclosure.get("min_group")
    floor = MIN_GROUP_FLOOR
    if isinstance(offer_min_group, int) and not isinstance(offer_min_group, bool):
        floor = max(floor, offer_min_group)

    if kind == VIEW_AGGREGATE:
        mg = view_spec.get("min_group")
        if not isinstance(mg, int) or isinstance(mg, bool):
            fail("min_group_too_small",
                 f"aggregate 必须声明 min_group 且 ≥ {floor}")
        elif mg < floor:
            fail("min_group_too_small",
                 f"aggregate 的 min_group={mg} 小于下限 {floor}")
        elif available_rows is not None and mg > available_rows:
            fail("min_group_too_small",
                 f"aggregate 的 min_group={mg} 超过可用行数 {available_rows}")

    offer_dp = disclosure.get("dp") or {}
    dp_required = classification == CLASSIFICATION_SENSITIVE or bool(offer_dp.get("required"))
    eps_max = SENSITIVE_EPSILON_MAX
    if isinstance(offer_dp.get("epsilon_max"), (int, float)):
        eps_max = min(eps_max, float(offer_dp["epsilon_max"]))
    if dp_required and kind in (VIEW_AGGREGATE, VIEW_MODEL_UPDATE):
        eps = _dp_epsilon(view_spec)
        if eps is None:
            fail("dp_required",
                 f"{classification} 的 {kind} 强制开 DP（epsilon ≤ {eps_max}）")
        elif eps <= 0 or eps > eps_max:
            fail("dp_epsilon_too_large",
                 f"DP epsilon={eps} 须在 (0, {eps_max}]")

    # 7. 分类 × 用途矩阵
    allowed_kinds = _MATRIX.get(classification, {}).get(purpose or "", frozenset())
    if kind not in allowed_kinds:
        if not allowed_kinds:
            detail = f"分类 {classification} 在用途 {purpose!r} 下不允许任何披露"
        else:
            detail = (f"分类 {classification} + 用途 {purpose} 仅允许 "
                      f"{'/'.join(sorted(allowed_kinds))}，不接受 {kind}")
        fail("classification_purpose", detail)

    # 8. Offer 声明的 kinds 上限
    offer_kinds = disclosure.get("kinds")
    if offer_kinds is not None and kind not in offer_kinds:
        fail("exceeds_offer_disclosure",
             f"披露类型 {kind} 超出 Offer 允许范围 {'/'.join(offer_kinds)}")

    return _result(view_spec, classification, offer_disclosure, unsat)


def _result(view_spec: Any, classification: str,
            offer_disclosure: Optional[Dict[str, Any]],
            unsat: List[Dict[str, str]]) -> Dict[str, Any]:
    view_cls = "illegal" if not isinstance(view_spec, dict) else set_disclosure_class(
        view_spec, classification=classification, offer_disclosure=offer_disclosure)
    return {
        "ok": not unsat,
        "view_digest": view_digest(view_spec),
        "disclosure_class": view_cls,
        "unsatisfied": unsat,
    }


def view_digest(view_spec: Any) -> str:
    """披露规格摘要（写进 Grant / 回执，用于事后对账「给的是哪个规格」）。"""
    payload = json.dumps(view_spec, ensure_ascii=False, sort_keys=True,
                         default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = [
    "VIEW_RECORD", "VIEW_AGGREGATE", "VIEW_MODEL_UPDATE", "VIEW_KINDS",
    "MIN_GROUP_FLOOR", "SENSITIVE_EPSILON_MAX", "DIRECT_IDENTIFIERS",
    "classification_rank", "derive_classification", "claimed_matches",
    "purpose_allowed", "set_disclosure_class", "judge_view", "view_digest",
]
