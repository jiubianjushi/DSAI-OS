#!/usr/bin/env python3
"""
DSAI-OS 地基期 — 同步合并语义（v0.6.0 F7）

这一层只做一件事：**给定本地与远端的条目/墓碑，算出唯一的合并结果**。
不碰磁盘、不碰网络、不碰 CLI——纯函数，因此可以拿两个内存字典反复跑
来证明「同一组输入在任何一端都算出同一个答案」。

为什么要单独一层：``push`` 与 ``pull`` 必须用**同一套**规则。若 push 按
「本地优先」而 pull 按「远端优先」，两台设备交替同步就会来回覆盖，永远
收敛不了，而每一次覆盖看起来都像成功。合并规则只有一份，两个方向共用。

规则（per ref）：

1. 有墓碑，且条目 ``rev > 墓碑 rev``  → 墓碑作废、条目复生（删完又改算新事实）
2. 有墓碑，其余情形                  → 条目移除（``墓碑 rev >= 条目 rev`` 即移除）
3. 两侧都有条目、无墓碑              → ``rev`` 大者胜；``rev`` 相同则
   ``updated_at`` 新者胜；仍相同则 ``origin_device`` 字典序小者胜
4. 只在本地有                        → 保留并上传
5. 只在远端有                        → 保留（不因对端缺失而删），等 ``pull`` 取内容

第 3 条的最后一级兜底不是「本地优先」：同一份输入在 A、B 两端必须选出
同一个赢家，否则 B 收到 A 的结果后又会在下一次同步里反过来赢一次。
若三级都相同而元数据仍不同（并发修改、时钟也一致），落败版本写入
``sync_conflicts``，可查可回，不静默丢弃。
"""

import json
from typing import Dict, Optional, Tuple

# 参与冲突判定与「内容是否相同」比较的元数据字段。
# ``fingerprint`` 由明文派生，同一 ref 必同内容，理论上不会有分歧；
# 放进比较是为了让「旧清单没有该字段」的情况也说得出差异。
META_FIELDS = (
    "schema", "size", "classification", "tags", "summary", "pii",
    "name", "mime", "path", "egress_policy", "created", "fingerprint",
)

# 出站字段名集合：写清单时只挑这些，避免把本地私有字段（如 access_count）
# 顺着合并逻辑漏到远端。
SYNC_FIELDS = META_FIELDS + ("ref", "rev", "updated_at", "origin_device")


def _norm_list(v) -> list:
    """列表类元数据按集合比较：``tags`` 顺序不同不该算冲突。"""
    if isinstance(v, (list, tuple, set)):
        return sorted(str(x) for x in v)
    return [] if v is None else [str(v)]


def canonical(item: dict) -> str:
    """元数据的规范序列化（键排序、列表排序），用于相等判定与最终兜底。"""
    payload = {}
    for f in META_FIELDS:
        v = item.get(f)
        payload[f] = _norm_list(v) if f in ("tags", "pii") else v
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _ts(v) -> str:
    """时间戳归一为可比较字符串（旧数据可能是 ISO8601 带 T）。"""
    return str(v or "").replace("T", " ").split(".")[0][:19]


def item_key(item: dict) -> Tuple[int, str]:
    """条目的版本主键：``(rev, updated_at)``。

    设备不放进主键：设备是平局时的**裁决**依据，不是「谁改了几次」的度量。
    混在一起会让「rev 相同、设备不同」被当成不同版本，冲突判定就失效了。
    """
    return (int(item.get("rev") or 0), _ts(item.get("updated_at")))


def tomb_key(tomb: dict) -> Tuple[int, str, str]:
    return (int(tomb.get("rev") or 0), _ts(tomb.get("deleted_at")),
            str(tomb.get("origin_device") or ""))


def _device_rank(item: dict) -> Tuple[bool, str]:
    """设备字典序**小者胜**；空设备（旧数据）排最后，不让「未知」赢过「已知」。"""
    dev = str(item.get("origin_device") or "")
    return (dev == "", dev)


def pick_item(a: Optional[dict], b: Optional[dict]) -> Optional[dict]:
    """按规则 3 选赢家；完全并列时用规范序列化兜底（仍是对称的）。"""
    if a is None:
        return b
    if b is None:
        return a
    ka, kb = item_key(a), item_key(b)
    if ka != kb:
        return a if ka > kb else b
    da, db = _device_rank(a), _device_rank(b)
    if da != db:
        return a if da < db else b
    return a if canonical(a) >= canonical(b) else b


def is_concurrent(a: dict, b: dict) -> bool:
    """两侧版本主键相同、元数据不同 → 真并发，记冲突副本。"""
    return item_key(a) == item_key(b) and canonical(a) != canonical(b)


def pick_tomb(a: Optional[dict], b: Optional[dict]) -> Optional[dict]:
    if a is None:
        return b
    if b is None:
        return a
    return a if tomb_key(a) >= tomb_key(b) else b


def _public(item: dict) -> dict:
    """剥成可出站/可落库的纯元数据字典。"""
    out = {f: item.get(f) for f in SYNC_FIELDS if f in item}
    out["ref"] = item["ref"]
    out["rev"] = int(item.get("rev") or 0)
    out["updated_at"] = item.get("updated_at") or ""
    out["origin_device"] = item.get("origin_device") or ""
    out["tags"] = _norm_list(item.get("tags"))
    out["pii"] = _norm_list(item.get("pii"))
    return out


def plan(local_items: Dict[str, dict],
         remote_items: Dict[str, dict],
         local_tombs: Dict[str, dict],
         remote_tombs: Dict[str, dict],
         never=frozenset(),
         allow_prune: bool = False,
         prune_refs=()) -> dict:
    """算出合并方案。

    ``never`` 是本地 ``egress_policy == "never"`` 的 ref 集合：它们不参与
    合并，也不出现在清单里（连墓碑都不出——墓碑等于承认「这条存在过」）。
    """
    out = {
        "items": {},          # 出站/落库的最终条目
        "tombstones": {},     # 出站/落库的最终墓碑
        "upload": [],         # 需要上传密文
        "write_local": [],    # 需要用远端版本覆盖本地元数据
        "local_delete": [],   # 本地条目被远端墓碑移除
        "remote_delete": [],  # 远端密文被墓碑移除
        "tomb_clear": [],     # 本地墓碑作废（复生）
        "conflicts": [],      # 并发元数据冲突（附带落败版本）
        "resurrected": [],    # 墓碑之后又被更高 rev 编辑
        "kept": [],           # 远端独有、保留
        "pending_prune": [],  # 远端独有且未被 --prune 清掉
        "egress_blocked": [], # never 档
        "egress_retracted": [],  # 远端仍留着 never 档的密文
        "unchanged": [],      # 两侧版本一致
    }

    prune_set = set(prune_refs or ())
    refs = (set(local_items) | set(remote_items)
            | set(local_tombs) | set(remote_tombs))

    for ref in sorted(refs):
        L, R = local_items.get(ref), remote_items.get(ref)
        LT, RT = local_tombs.get(ref), remote_tombs.get(ref)

        if ref in never:
            out["egress_blocked"].append(ref)
            if R is not None:
                # 远端还留着策略生效前推上去的密文 → 撤回（不是 prune：
                # prune 是「本地删了什么」的推断，撤回是执行用户定下的策略）
                out["egress_retracted"].append(ref)
                out["remote_delete"].append(ref)
            continue

        T = pick_tomb(LT, RT)
        if T is not None:
            W = pick_item(L, R)
            # 规则 1：删除之后又出现了更高的 rev —— 以编辑为准
            if W is not None and int(W.get("rev") or 0) > int(T.get("rev") or 0):
                out["resurrected"].append(ref)
                out["items"][ref] = _public(W)
                if L is None or canonical(W) != canonical(L):
                    out["write_local"].append(_public(W))
                if R is None or canonical(W) != canonical(R):
                    out["upload"].append(ref)
            else:
                # 规则 2：墓碑权威
                out["tombstones"][ref] = T
                if L is not None:
                    out["local_delete"].append(ref)
                if R is not None:
                    out["remote_delete"].append(ref)
            continue

        # 规则 3–5
        if L is not None and R is not None:
            W = pick_item(L, R)
            out["items"][ref] = _public(W)
            # 密文只在「远端那一份的元数据不是最终态」时重传：同一 ref 的密文
            # 必然相同（内容寻址），这里要传的是随密文一起过去的那份元数据。
            if canonical(W) != canonical(R):
                out["upload"].append(ref)
            if canonical(W) != canonical(L):
                out["write_local"].append(_public(W))
            if is_concurrent(L, R):
                loser = R if W is L else L
                out["conflicts"].append(
                    {"ref": ref, "winner": _public(W), "loser": _public(loser)}
                )
            if canonical(L) == canonical(R):
                out["unchanged"].append(ref)
        elif L is not None:
            out["items"][ref] = _public(L)
            out["upload"].append(ref)
        elif R is not None:
            # 只在远端有：默认保留（删除只能由墓碑证明，不能由「本地没有」推断）
            if allow_prune:
                out["remote_delete"].append(ref)
            else:
                out["items"][ref] = _public(R)
                out["kept"].append(ref)
                out["pending_prune"].append(ref)

    # 本地墓碑在合并结果里不再存在 → 撤销（复生、或远端墓碑更旧被忽略）
    for ref in sorted(set(local_tombs) - set(out["tombstones"])):
        if ref not in never:
            out["tomb_clear"].append(ref)

    # 显式 prune：调用方点名要删的远端密文（消亡期精确补充）。这里是
    # **唯一**允许「没有墓碑也删远端」的入口，所以它必须被点名，不能推断。
    for ref in sorted(prune_set):
        if ref in never:
            continue
        out["items"].pop(ref, None)
        for key in ("kept", "pending_prune", "unchanged"):
            out[key] = [r for r in out[key] if r != ref]
        if ref not in out["remote_delete"]:
            out["remote_delete"].append(ref)

    for key in ("upload", "local_delete", "remote_delete", "tomb_clear",
                "kept", "pending_prune", "egress_blocked", "egress_retracted",
                "resurrected", "unchanged"):
        out[key] = sorted(out[key])
    # write_local / conflicts 装的是字典，按 ref 稳定排序即可
    out["write_local"] = sorted(out["write_local"], key=lambda d: d["ref"])
    out["conflicts"] = sorted(out["conflicts"], key=lambda d: d["ref"])
    return out


def merge_vv(a: Dict[str, int], b: Dict[str, int]) -> Dict[str, int]:
    """版本向量逐设备取 max —— 收敛后各设备 counter 不被对端抹回旧值。"""
    return {k: max(int(a.get(k, 0)), int(b.get(k, 0)))
            for k in set(a) | set(b)}
