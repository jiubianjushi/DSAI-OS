#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 深度分析与个性化洞察

解锁 maturity-phase-boundary.md 剩余两项 DoD：

- 深度分析：跨条目关联分析，产出**可解释报告**（每条结论附证据 ref，可回源）
- 个性化洞察：**主动建议**，且每项建议可追溯数据来源（血缘）

设计原则：

1. 无模型可跑：基于 embedder 的语义聚类 + 标签/时间交叉，配合 LocalLLM
   （RuleBackend 启发式）产出可解释结果。
2. 神经权重就绪：LocalLLM 切换为神经网络后端后，主题摘要/洞察文字自动升级，
   接口与结构不变。
3. 血缘可追溯：所有结论/建议均携带 ``evidence``（引用的 ref 列表 + 理由），
   任何洞察都能回溯到具体数据条目。
4. 隐私优先：默认优先用元数据（summary/tags/schema/classification/pii），
   仅在聚合摘要时按需读取少量正文，且不跨用户、不出本机。
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from dsai.core.vector import cosine_similarity

# 语义聚类阈值：低于去重 0.90，用于发现「相关但不同」的主题群
CLUSTER_THRESHOLD = 0.50


@dataclass
class Evidence:
    """证据：一段结论所依赖的数据条目引用（血缘）。"""
    refs: List[str]
    reason: str = ""


@dataclass
class Insight:
    """一条个性化洞察 / 主动建议。"""
    title: str
    kind: str  # dedup | risk | access | gap | trend
    summary: str
    evidence: List[Evidence] = field(default_factory=list)
    score: float = 0.0


class DeepAnalyzer:
    """跨条目深度分析 + 个性化洞察引擎。

    用法：
        da = DeepAnalyzer(vault, llm=LocalLLM(item_count=vault.stats()["total_items"]),
                          embedder=LocalEmbedder())
        report = da.analyze()          # 深度分析报告
        insights = da.suggest()        # 个性化建议（含血缘）
    """

    def __init__(self, vault, llm=None, embedder=None,
                 cluster_threshold: float = CLUSTER_THRESHOLD):
        self.vault = vault
        self.llm = llm
        self.embedder = embedder
        self.cluster_threshold = cluster_threshold

    # ---- 元数据加载 ----

    def _items(self) -> List[dict]:
        """加载全库条目元数据（不解密正文）。"""
        return list(self.vault.query())

    def _text_of(self, item: dict, max_chars: int = 400) -> str:
        """取条目的可读文本：优先 summary，否则读正文截断（用于聚合摘要）。"""
        if item.get("summary"):
            return item["summary"]
        raw = self.vault.get(item["ref"])
        if raw is None:
            return ""
        text = raw.decode("utf-8", errors="ignore")
        return text[:max_chars]

    # ---- 语义聚类 ----

    def _semantic_groups(self) -> List[Dict[str, Any]]:
        """对已存向量做连通分量聚类（阈值 0.50），返回相关主题群。"""
        if self.embedder is None:
            return []

        vecs = list(self.vault.all_embeddings())
        if len(vecs) < 2:
            return []

        pairs = []
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                ref_i, vec_i = vecs[i]
                ref_j, vec_j = vecs[j]
                score = cosine_similarity(vec_i, vec_j)
                if score >= self.cluster_threshold:
                    pairs.append((ref_i, ref_j, score))

        groups: List[Dict[str, Any]] = []
        group_by_ref: Dict[str, int] = {}
        for ref_i, ref_j, score in pairs:
            gi = group_by_ref.get(ref_i)
            gj = group_by_ref.get(ref_j)
            if gi is None and gj is None:
                idx = len(groups)
                groups.append({"refs": [ref_i, ref_j], "scores": [score]})
                group_by_ref[ref_i] = idx
                group_by_ref[ref_j] = idx
            elif gi is None:
                groups[gj]["refs"].append(ref_i)
                groups[gj]["scores"].append(score)
                group_by_ref[ref_i] = gj
            elif gj is None:
                groups[gi]["refs"].append(ref_j)
                groups[gi]["scores"].append(score)
                group_by_ref[ref_j] = gi
            elif gi != gj:
                groups[gi]["refs"].extend(groups[gj]["refs"])
                groups[gi]["scores"].extend(groups[gj]["scores"])
                for r in groups[gj]["refs"]:
                    group_by_ref[r] = gi
                groups[gj] = None

        result = []
        for g in groups:
            if g is None:
                continue
            refs = sorted(set(g["refs"]))
            if len(refs) < 2:
                continue
            result.append({
                "refs": refs,
                "size": len(refs),
                "similarity": round(max(g["scores"]), 4),
            })
        result.sort(key=lambda x: x["similarity"], reverse=True)
        return result

    # ---- 深度分析 ----

    def analyze(self) -> Dict[str, Any]:
        """产出可解释的深度分析报告。"""
        items = self._items()
        meta_by_ref = {i["ref"]: i for i in items}

        overview = self._overview(items)
        groups = self._semantic_groups()
        topics = self._topics(items)
        risks = self._risks(items)
        clusters = self._describe_clusters(groups, meta_by_ref)

        # 总体结论（RuleBackend 用启发式拼装；神经后端可替换为真实生成）
        summary = self._overall_summary(overview, clusters, risks)

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "backend": getattr(self.llm, "backend_name", "none"),
            "embedding_backend": getattr(self.embedder, "backend_name", "none"),
            "overview": overview,
            "clusters": clusters,
            "topics": topics,
            "risks": risks,
            "summary": summary,
            "lineage_note": "各结论中的 refs 即数据血缘，可用 get/query 回源核实。",
        }

    def _overview(self, items: List[dict]) -> Dict[str, Any]:
        by_class: Dict[str, int] = defaultdict(int)
        by_schema: Dict[str, int] = defaultdict(int)
        pii_items = 0
        dates = []
        for i in items:
            by_class[i["classification"]] += 1
            by_schema[i["schema"]] += 1
            if i.get("pii"):
                pii_items += 1
            if i.get("created"):
                dates.append(i["created"][:10])

        return {
            "total_items": len(items),
            "total_size": sum(i["size"] for i in items),
            "by_classification": dict(by_class),
            "by_schema": dict(by_schema),
            "pii_items": pii_items,
            "date_range": {"first": min(dates) if dates else None,
                           "last": max(dates) if dates else None},
        }

    def _topics(self, items: List[dict]) -> List[Dict[str, Any]]:
        """按 schema + tag 聚合主题，附血缘 refs。"""
        by_topic: Dict[str, List[str]] = defaultdict(list)
        for i in items:
            key = i["schema"]
            by_topic[f"schema:{key}"].append(i["ref"])
            for t in i.get("tags") or []:
                by_topic[f"tag:{t}"].append(i["ref"])

        topics = []
        for topic, refs in sorted(by_topic.items(), key=lambda kv: -len(kv[1])):
            topics.append({"topic": topic, "count": len(refs), "refs": refs})
        return topics

    def _risks(self, items: List[dict]) -> List[Dict[str, Any]]:
        """风险扫描：敏感数据集中、含 PII 的条目、访问热点。"""
        risks = []

        critical = [i for i in items if i["classification"] == "critical"]
        if critical:
            risks.append({
                "level": "critical",
                "desc": f"{len(critical)} 条关键数据，建议复核最小化留存",
                "refs": [i["ref"] for i in critical],
            })

        pii = [i for i in items if i.get("pii")]
        if pii:
            risks.append({
                "level": "high",
                "desc": f"{len(pii)} 条含个人敏感信息（PII），注意最小权限与脱敏",
                "refs": [i["ref"] for i in pii],
            })

        hotspots = self.vault.access_hotspots(limit=5)
        if hotspots:
            risks.append({
                "level": "medium",
                "desc": "存在高频访问热点（可能为活跃使用或异常）",
                "refs": [h["ref"] for h in hotspots],
            })

        return risks

    def _describe_clusters(self, groups: List[Dict[str, Any]],
                           meta_by_ref: Dict[str, dict]) -> List[Dict[str, Any]]:
        """为每个语义聚类生成主题摘要（用 llm 聚合代表条目正文）。"""
        clusters = []
        for idx, g in enumerate(groups, 1):
            metas = [meta_by_ref[r] for r in g["refs"] if r in meta_by_ref]
            if not metas:
                continue
            # 取相似度最高/条目较短的若干代表做摘要，避免解密过多
            sample = metas[:3]
            joined = " ".join(self._text_of(m, 300) for m in sample).strip()
            theme = ""
            if joined and self.llm is not None:
                try:
                    theme = self.llm.summarize(joined, max_sentences=1).strip()
                except Exception:
                    theme = ""
            if not theme:
                schemas = sorted({m["schema"] for m in metas})
                theme = " / ".join(schemas)

            clusters.append({
                "id": idx,
                "size": g["size"],
                "similarity": g["similarity"],
                "theme": theme,
                "schemas": sorted({m["schema"] for m in metas}),
                "refs": g["refs"],
            })
        return clusters

    def _overall_summary(self, overview: Dict[str, Any],
                         clusters: List[Dict[str, Any]],
                         risks: List[Dict[str, Any]]) -> str:
        parts = [
            f"共 {overview['total_items']} 条数据、{overview['total_size']} 字节",
            f"涉及 {len(clusters)} 个语义主题群",
            f"{len(risks)} 项风险提示",
        ]
        return "；".join(parts) + "。"

    # ---- 个性化洞察 ----

    def suggest(self, top_k: int = 6) -> List[Insight]:
        """产出个性化洞察（主动建议），每项均附血缘证据。"""
        items = self._items()
        insights: List[Insight] = []

        # 1) 去重建议
        dups = self.vault.find_duplicates()
        for kind, key in (("exact", "精确重复"), ("semantic", "语义近重复")):
            for d in dups[kind]:
                refs = d["refs"]
                insights.append(Insight(
                    title=f"存在{key}数据，可合并清理",
                    kind="dedup",
                    summary=f"{d['count']} 条内容{key}，建议确认后删除冗余副本",
                    evidence=[Evidence(refs=refs, reason=f"{key}（{kind}）")],
                    score=0.9 if kind == "exact" else 0.6,
                ))

        # 2) 敏感集中建议
        sensitive = [i for i in items if i["classification"] in ("critical", "sensitive")]
        if sensitive:
            by_schema = defaultdict(list)
            for i in sensitive:
                by_schema[i["schema"]].append(i["ref"])
            for schema, refs in by_schema.items():
                insights.append(Insight(
                    title=f"{schema} 类敏感数据集中",
                    kind="risk",
                    summary=f"{len(refs)} 条 {schema} 数据为敏感/关键级，建议启用 ACL 最小授权",
                    evidence=[Evidence(refs=refs, reason=f"classification ∈ critical/sensitive, schema={schema}")],
                    score=0.7,
                ))

        # 3) 访问异常（被拒绝访问）
        denied = self.vault.audit_log(action="ACCESS_DENIED", limit=20)
        if denied:
            refs = sorted({d["ref"] for d in denied})
            insights.append(Insight(
                title="检测到越权访问尝试",
                kind="access",
                summary=f"近期 {len(denied)} 次访问被拒绝，涉及 {len(refs)} 条数据",
                evidence=[Evidence(refs=refs, reason="ACCESS_DENIED 审计留痕")],
                score=0.8,
            ))

        # 4) 主题空白 / 稀疏建议（冷启动提示）
        overview = self._overview(items)
        if overview["total_items"] < 5:
            insights.append(Insight(
                title="数据积累较少，建议丰富主题",
                kind="gap",
                summary="当前条目偏少，语义分析与洞察的置信度有限",
                evidence=[Evidence(refs=[], reason="total_items < 5")],
                score=0.3,
            ))

        # 按 score 降序，限制条数
        insights.sort(key=lambda x: -x.score)
        return insights[:top_k]

    # ---- 输出辅助 ----

    def format_report(self, report: Dict[str, Any]) -> str:
        """将分析报告格式化为可读文本（供 CLI / 演示脚本打印）。"""
        lines = ["=" * 60, "DSAI-OS 深度分析报告", "=" * 60]
        ov = report["overview"]
        lines.append(f"条目 {ov['total_items']} · 字节 {ov['total_size']} · "
                     f"语义主题群 {len(report['clusters'])}")
        lines.append(f"分类分布 {ov['by_classification']}")
        lines.append(f"后端：LLM={report['backend']} · Embedding={report['embedding_backend']}")
        lines.append("")
        lines.append("── 语义主题聚类 ──")
        if report["clusters"]:
            for c in report["clusters"]:
                lines.append(f"  [{c['id']}] {c['theme']} (相似度 {c['similarity']}, "
                             f"{c['size']} 条)")
                lines.append(f"      血缘 refs: {', '.join(c['refs'][:4])}"
                             + ("…" if len(c['refs']) > 4 else ""))
        else:
            lines.append("  （无相关主题群：向量未就绪或数据无重叠）")
        lines.append("")
        lines.append("── 风险提示 ──")
        if report["risks"]:
            for r in report["risks"]:
                lines.append(f"  [{r['level']}] {r['desc']}")
        else:
            lines.append("  （无明显风险）")
        lines.append("")
        lines.append(f"总体结论：{report['summary']}")
        lines.append("=" * 60)
        return "\n".join(lines)

    def format_insights(self, insights: List[Insight]) -> str:
        """格式化个性化洞察列表（含血缘）。"""
        if not insights:
            return "（暂无洞察）"
        lines = ["── 个性化洞察（主动建议，均可回源）──"]
        for n, ins in enumerate(insights, 1):
            lines.append(f"{n}. [{ins.kind}] {ins.title} (score={ins.score})")
            lines.append(f"   {ins.summary}")
            for ev in ins.evidence:
                refs = ", ".join(ev.refs[:4]) + ("…" if len(ev.refs) > 4 else "")
                lines.append(f"   血缘：{refs or '(无，仅提示)'}" +
                             (f" · {ev.reason}" if ev.reason else ""))
        return "\n".join(lines)
