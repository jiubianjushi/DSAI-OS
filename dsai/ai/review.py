#!/usr/bin/env python3
"""DSAI-OS 提炼层 — 周期回顾（v0.8.0 M7 / F11）。

和 ``insights`` 的分工：

| | 看什么 | 输出 |
|---|---|---|
| ``analyze`` | 全库结构（主题聚类、风险、血缘） | 报告 |
| ``insights`` | 全库该做什么（去重、补标签、敏感处理） | 建议 |
| ``review`` | **一段时间内的增量**（这周新增了什么、多了谁、动了哪些） | 可导出的 Markdown |

「周报」的价值全在**增量**上：全库统计每周都一样，只有增量能回答「这周干了什么」。
所以这里所有数字都带时间窗口，窗口外的数据一律不参与。
"""

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

#: 支持的窗口名 → 天数（滚动窗口，不是自然周/自然月）。
#: 用滚动窗口是有意的：自然月在月初跑出来几乎全空，「这周」在周一跑也一样。
PERIODS = {"week": 7, "month": 30, "quarter": 90}


def _parse_ts(value: str) -> Optional[datetime]:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class ReviewBuilder:
    """按时间窗口汇总增量，并渲染成 Markdown。"""

    def __init__(self, vault, kb=None, now: Optional[datetime] = None):
        self.vault = vault
        self.kb = kb
        self.now = now or datetime.now()

    # ---- 主体 ----

    def build(self, period: str = "week", days: Optional[int] = None,
              limit: int = 10) -> Dict[str, Any]:
        period = (period or "week").lower()
        # days=0 是「刚发生」的合法意图，不能用真值判断把它当成「没给」。
        span = int(days) if days is not None else PERIODS.get(period, 7)
        span = max(1, min(span, 3650))
        start = self.now - timedelta(days=span)
        start_str = start.strftime("%Y-%m-%d %H:%M:%S")

        added = [it for it in self.vault.query()
                 if (_parse_ts(it.get("created") or "") or datetime.min) >= start]

        by_class: Dict[str, int] = {}
        by_path: Dict[str, int] = {}
        pii_items: List[dict] = []
        for it in added:
            cls = it.get("classification") or "unknown"
            by_class[cls] = by_class.get(cls, 0) + 1
            path = it.get("path") or "/"
            by_path[path] = by_path.get(path, 0) + 1
            if it.get("pii"):
                pii_items.append(it)

        entity_stats = self.vault.entity_stats()
        new_entities = self._new_entities(start_str, limit=limit)
        top_relations = self._new_relations(limit=limit)
        hotspots = self._hotspots(start_str, limit=limit)
        total = len(added)
        size = sum(int(it.get("size") or 0) for it in added)

        return {
            "ok": True,
            "period": period if not days else f"{span}d",
            "days": span,
            "start": start.strftime("%Y-%m-%d"),
            "end": self.now.strftime("%Y-%m-%d"),
            "added": total,
            "bytes": size,
            "by_class": dict(sorted(by_class.items(), key=lambda kv: -kv[1])),
            "by_path": dict(sorted(by_path.items(), key=lambda kv: -kv[1])),
            "pii_items": [{"ref": it["ref"], "name": it.get("name") or "",
                           "pii": it.get("pii") or []} for it in pii_items[:limit]],
            "pii_count": len(pii_items),
            "new_entities": new_entities,
            "top_relations": top_relations,
            "hotspots": hotspots,
            "entity_stats": entity_stats,
            "latest": [{"ref": it["ref"], "name": it.get("name") or "",
                        "path": it.get("path") or "/",
                        "created": it.get("created") or "",
                        "classification": it.get("classification") or ""}
                       for it in added[:limit]],
        }

    # ---- 明细查询 ----

    def _new_entities(self, start_str: str, limit: int) -> List[dict]:
        """窗口内首次出现的实体（按 first_seen 过滤）。"""
        cutoff = start_str
        out = []
        for ent in self.vault.list_entities(limit=500, min_items=1):
            if (ent.get("first_seen") or "") >= cutoff:
                out.append({"name": ent["name"], "kind": ent["kind"],
                            "item_count": ent["item_count"]})
        out.sort(key=lambda e: (-e["item_count"], e["name"]))
        return out[:limit]

    def _new_relations(self, limit: int) -> List[dict]:
        """共现关系没有时间戳（派生数据不落库），所以给「当前最强关系」，
        并在报告里如实标注它不受窗口限制。"""
        if self.kb is None:
            return []
        try:
            return self.kb.graph(limit=limit, min_shared=2)
        except Exception:
            return []

    def _hotspots(self, start_str: str, limit: int) -> List[dict]:
        """窗口内被读得最多的条目（access_log 有真实时间戳，可以按窗口算）。"""
        rows = self.vault.audit_log(limit=500)
        counts: Dict[str, int] = {}
        names: Dict[str, str] = {}
        for row in rows:
            ts = row.get("timestamp") or ""
            if ts < start_str:
                continue
            if row.get("action") not in ("READ", "PREVIEW"):
                continue
            ref = row.get("ref") or ""
            if not ref:
                continue
            counts[ref] = counts.get(ref, 0) + 1
            if ref not in names:
                meta = self.vault.get_meta(ref) or {}
                names[ref] = meta.get("name") or ""
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [{"ref": ref, "name": names.get(ref, ""), "reads": n}
                for ref, n in ordered]

    # ---- 渲染 ----

    def to_markdown(self, report: Dict[str, Any]) -> str:
        if not report.get("ok"):
            return "# 周期回顾\n\n（无法生成：库中暂无数据）\n"
        lines = [
            f"# 周期回顾 {report['start']} → {report['end']}",
            "",
            f"> 窗口：最近 {report['days']} 天（滚动窗口，不是自然周/月）",
            f"> 新增条目：**{report['added']}** 条，{_human_size(report['bytes'])}",
            "",
            "## 新增分布",
            "",
        ]
        if report["by_class"]:
            lines += ["| 分类 | 条数 |", "|---|---|"]
            lines += [f"| {k} | {v} |" for k, v in report["by_class"].items()]
            lines.append("")
        else:
            lines += ["窗口内没有新增条目。", ""]
        if report["by_path"]:
            lines += ["| 目录 | 条数 |", "|---|---|"]
            lines += [f"| {k} | {v} |" for k, v in report["by_path"].items()]
            lines.append("")

        if report["new_entities"]:
            lines += ["## 新出现的实体", "", "| 实体 | 类别 | 关联条目 |", "|---|---|---|"]
            lines += [f"| {e['name']} | {_kind_label(e['kind'])} | {e['item_count']} |"
                      for e in report["new_entities"]]
            lines.append("")

        if report["top_relations"]:
            lines += ["## 最强关系", "",
                      "> 共现关系是派生数据、没有时间戳，这里给的是**当前**最强的几对，"
                      "不受窗口限制。", "",
                      "| A | B | 共同条目 |", "|---|---|---|"]
            lines += [f"| {r['a']['name']} | {r['b']['name']} | {r['shared']} |"
                      for r in report["top_relations"]]
            lines.append("")

        if report["pii_items"]:
            lines += ["## 窗口内的敏感条目", "", "| 条目 | PII |", "|---|---|"]
            lines += [f"| {p['name'] or p['ref'][:8]} | {', '.join(p['pii'])} |"
                      for p in report["pii_items"]]
            lines.append("")

        if report["hotspots"]:
            lines += ["## 窗口内读得最多", "", "| 条目 | 读取次数 |", "|---|---|"]
            lines += [f"| {h['name'] or h['ref'][:8]} | {h['reads']} |"
                      for h in report["hotspots"]]
            lines.append("")

        if report["latest"]:
            lines += ["## 最近新增", "", "| 时间 | 条目 | 目录 |", "|---|---|---|"]
            lines += [f"| {x['created']} | {x['name'] or x['ref'][:8]} | {x['path']} |"
                      for x in report["latest"]]
            lines.append("")

        st = report.get("entity_stats") or {}
        if st.get("entities"):
            lines += ["## 知识库概览", "",
                      f"- 实体 {st['entities']} 个（" + "、".join(
                          f"{_kind_label(k)} {v}" for k, v in st.get("by_kind", {}).items()
                      ) + f"），关系 {st['links']} 条，其中人工纠正 {st['manual_links']} 条",
                      f"- 已抽取条目 {st['extracted_items']} 条，显式引用 {st['explicit_refs']} 条",
                      ""]

        lines += ["---", "",
                  "由 `dsai review` 生成。所有数字都来自本机索引，未联网。"]
        return "\n".join(lines) + "\n"


def _kind_label(kind: str) -> str:
    return {"person": "人", "org": "组织", "money": "金额", "date": "日期"}.get(
        kind, kind)


def _human_size(n: int) -> str:
    n = int(n or 0)
    for unit, div in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n} B"
