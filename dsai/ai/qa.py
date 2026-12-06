#!/usr/bin/env python3
"""DSAI-OS 提炼层 — 知识库问答（v0.8.0 M7 / F10）。

**这个模块最重的设计不是「怎么答」，是「不许编」**

本地 0.5B 模型编造事实的能力远强于它判断「资料里有没有」的能力。所以这里
把答案的每个事实句和证据 ref 绑在一起，并在两个位置强制拦截：

1. **生成前**：prompt 明确只允许用给定资料，并要求每句末尾标 ``[ref:xxxxxxxx]``；
2. **生成后**：:func:`AskEngine._audit` 复查——答案里出现的 ref 必须是证据集合
   的前缀，不在集合里的一律剔除并计入 ``unsupported_refs``；没有任何 ref 的
   句子单列进 ``unattributed``。**剔除不等于修好**——它是诚实标记，告诉用户
   「这句没依据」，而不是假装整段都有依据。

**没有神经模型时不生成**

``mode="retrieval"`` 时 ``answer`` 为 ``None``，只给检索结果 + 各条目自带摘要。
这不是降级体验，是边界：宁可让用户自己看证据，也不让规则模板冒充「问答」。
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from dsai.core.vector import cosine_similarity

#: 单条证据送进 prompt 的最大字符数。给多了没用——0.5B 模型吃不下长上下文，
#: prompt 越长，它越容易忽略「只依据资料」这条约束。
EVIDENCE_CHARS = 480

#: 读正文的上限（字节）。检索要的是片段，不是全文。
EXCERPT_BYTES = 16 * 1024

#: RRF 常数：越大越平坦。60 是文献常用值，这里保留它以免调参变成玄学。
RRF_K = 60

#: 通道权重。实体通道精度最高（用户明确提了某个实体），关键词次之，
#: 语义最泛——向量相似但主题无关的条目不少。
CHANNEL_WEIGHT = {"entity": 1.3, "keyword": 1.0, "semantic": 0.9}

_REF_TAG = re.compile(r"\[ref[:：]\s*([0-9a-fA-F]{6,64})\s*\]")
_SENT_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]?")

_PROMPT = """你是本机知识库的问答助手。只能依据下面的资料回答，不得使用资料以外的知识，不得推测或补全。

规则：
1. 每个陈述事实的句子末尾用 [ref:前8位] 标注来源。
2. 资料不足以回答时，直接回答「资料中没有足够信息」，不要猜。
3. 不要罗列资料原文，要给出直接回答。

资料：
{evidence}

问题：{question}

回答："""


class AskEngine:
    """混合召回 + 受约束生成。

    ``llm`` 可以是 :class:`dsai.ai.llm.LocalLLM`，也可以是任何有
    ``is_neural`` / ``generate(prompt)`` 的对象（测试注入用）。
    """

    def __init__(self, vault, llm=None, embedder=None, kb=None,
                 top_k: int = 8):
        self.vault = vault
        self.llm = llm
        self.embedder = embedder
        self.kb = kb
        self.top_k = top_k

    # ---- 对外 ----

    def ask(self, question: str, top_k: Optional[int] = None,
            allow_llm: bool = True) -> Dict[str, Any]:
        question = (question or "").strip()
        k = int(top_k or self.top_k)
        if not question:
            return {"ok": False, "reason": "empty_question", "question": ""}

        items = list(self.vault.query())
        if not items:
            return {"ok": False, "reason": "empty_vault", "question": question,
                    "evidence": [], "mode": "retrieval",
                    "note": "库中还没有数据，无法回答。"}

        channels = self._channels(question, items, k)
        fused = self._fuse(channels, k)
        items_by_ref = {it["ref"]: it for it in items}
        evidence = [self._evidence(ref, details, items_by_ref)
                    for ref, details in fused]
        evidence = [e for e in evidence if e]

        mode, answer, model_name, gen_error = "retrieval", None, "", ""
        if allow_llm and evidence and self._llm_ready():
            try:
                prompt = self._build_prompt(question, evidence)
                raw = (self.llm.generate(prompt, max_tokens=320) or "").strip()
                if raw:
                    answer, mode, model_name = raw, "generated", self._model_name()
            except Exception as exc:                     # 模型出错不许变成「没答案」
                gen_error = f"{type(exc).__name__}: {exc}"

        audit: Dict[str, Any] = {"unsupported_refs": [], "unattributed": [],
                                 "claims": []}
        if answer:
            audit = self._audit(answer, evidence)

        digest = self._digest(evidence) if mode == "retrieval" else ""
        warnings = []
        if mode == "retrieval":
            warnings.append(
                "无可用的本地生成模型，本结果只做检索，未生成任何文字。"
            )
        if gen_error:
            warnings.append(f"生成失败，已降级为检索：{gen_error}")
        if audit.get("unsupported_refs"):
            warnings.append(
                f"{len(audit['unsupported_refs'])} 处引用不在本次证据集合内，已剔除。"
            )
        if audit.get("unattributed"):
            warnings.append(
                f"{len(audit['unattributed'])} 个句子没有标注来源，请自行核对。"
            )

        return {
            "ok": True,
            "question": question,
            "mode": mode,
            "answer": answer,
            "digest": digest,
            "claims": audit.get("claims", []),
            "unsupported_refs": audit.get("unsupported_refs", []),
            "unattributed": audit.get("unattributed", []),
            "evidence": evidence,
            "channels": {name: len(rows) for name, rows in channels.items()},
            "model": model_name,
            "embedding": self._embedder_name(),
            "top_k": k,
            "warnings": warnings,
        }

    # ---- 召回 ----

    def _channels(self, question: str, items: List[dict],
                  k: int) -> Dict[str, List[str]]:
        """三路召回，每路返回按相关度排序的 ref 列表（不在这里打分）。"""
        return {
            "entity": self._entity_hits(question, k),
            "keyword": self._keyword_hits(question, items, k),
            "semantic": self._semantic_hits(question, k),
        }

    def _entity_hits(self, question: str, k: int) -> List[str]:
        if self.kb is None:
            return []
        refs: List[str] = []
        seen = set()
        try:
            probes = self.kb.probe(question, limit=k)
        except Exception:
            return []
        for probe in probes:
            for it in probe.get("items") or []:
                if it["ref"] not in seen:
                    seen.add(it["ref"])
                    refs.append(it["ref"])
        return refs[: k * 2]

    @staticmethod
    def _tokens(question: str) -> List[str]:
        """中文用 2-gram（无分词器时的稳妥做法），英文/数字整词。"""
        tokens: List[str] = []
        for word in re.findall(r"[A-Za-z][A-Za-z0-9_.-]*|\d+", question):
            if len(word) >= 2:
                tokens.append(word.lower())
        han = re.findall(r"[\u4e00-\u9fa5]+", question)
        stop = {"什么", "怎么", "如何", "哪些", "哪个", "多少", "是否", "有没",
                "我们", "你们", "他们", "这个", "那个", "一下", "关于", "以及"}
        for run in han:
            for i in range(len(run) - 1):
                gram = run[i:i + 2]
                if gram not in stop:
                    tokens.append(gram)
            if len(run) == 1:
                tokens.append(run)
        # 去重保序
        seen, out = set(), []
        for t in tokens:
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out

    def _keyword_hits(self, question: str, items: List[dict], k: int) -> List[str]:
        tokens = self._tokens(question)
        if not tokens:
            return []
        scored: List[Tuple[float, str]] = []
        for it in items:
            hay_name = (it.get("name") or "").lower()
            hay_sum = (it.get("summary") or "").lower()
            hay_tags = " ".join(it.get("tags") or []).lower()
            hay_cls = (it.get("classification") or "").lower()
            score = 0.0
            for t in tokens:
                if t in hay_name:
                    score += 2.0
                if t in hay_tags:
                    score += 1.5
                if t in hay_sum:
                    score += 1.0
                if t == hay_cls:
                    score += 1.0
            if score > 0:
                scored.append((score, it["ref"]))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [ref for _, ref in scored[: k * 2]]

    def _semantic_hits(self, question: str, k: int) -> List[str]:
        if self.embedder is None:
            return []
        try:
            qv = self.embedder.embed(question)
        except Exception:
            return []
        if not qv:
            return []
        scored: List[Tuple[float, str]] = []
        try:
            for pair in self.vault.all_embeddings():
                ref, vec = pair[0], pair[1]
                sim = cosine_similarity(qv, vec)
                if sim > 0.05:
                    scored.append((sim, ref))
        except Exception:
            return []
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [ref for _, ref in scored[: k * 2]]

    @staticmethod
    def _fuse(channels: Dict[str, List[str]],
              k: int) -> List[Tuple[str, Dict[str, Any]]]:
        """Reciprocal Rank Fusion：只比名次，不比分数尺度。

        三路分数量纲完全不同（关键词是计数、余弦是 0~1、实体是「命中与否」），
        直接加权求和要靠调参才能勉强凑合，换个数据集就崩。RRF 不需要校准。
        """
        stats: Dict[str, Dict[str, Any]] = {}
        for name, refs in channels.items():
            weight = CHANNEL_WEIGHT.get(name, 1.0)
            for rank, ref in enumerate(refs, start=1):
                slot = stats.setdefault(ref, {"score": 0.0, "channels": []})
                slot["score"] += weight / (RRF_K + rank)
                if name not in slot["channels"]:
                    slot["channels"].append(name)
        ordered = sorted(stats.items(), key=lambda kv: (-kv[1]["score"], kv[0]))
        return [(ref, details) for ref, details in ordered[:k]]

    # ---- 证据 ----

    def _evidence(self, ref: str, details: Dict[str, Any],
                  items_by_ref: Dict[str, dict]) -> Optional[dict]:
        meta = items_by_ref.get(ref)
        if meta is None:
            return None
        excerpt = ""
        summary = meta.get("summary") or ""
        if not summary:
            excerpt = self._excerpt(ref)
        return {
            "ref": ref,
            "ref8": ref[:8],
            "name": meta.get("name") or "",
            "path": meta.get("path") or "/",
            "classification": meta.get("classification") or "",
            "tags": meta.get("tags") or [],
            "summary": summary,
            "excerpt": excerpt,
            "score": round(float(details.get("score") or 0.0), 6),
            "channels": details.get("channels") or [],
        }

    def _excerpt(self, ref: str) -> str:
        raw = self.vault.get(ref)
        if raw is None:
            return ""
        try:
            return raw[:EXCERPT_BYTES].decode("utf-8", errors="ignore").strip()
        except Exception:
            return ""

    def _build_prompt(self, question: str, evidence: List[dict]) -> str:
        lines = []
        for i, ev in enumerate(evidence, start=1):
            body = (ev["summary"] or ev["excerpt"] or "").replace("\n", " ")
            body = body[:EVIDENCE_CHARS]
            lines.append(
                f"[{i}] ref:{ev['ref8']} | {ev['name'] or '(未命名)'} | "
                f"{ev['classification']} | {ev['path']}\n{body}"
            )
        return _PROMPT.format(evidence="\n\n".join(lines), question=question)

    # ---- 回源审计 ----

    def _audit(self, answer: str, evidence: List[dict]) -> Dict[str, Any]:
        """把答案拆成「有据的句子」与「没据的句子」，并剔除假引用。

        不能先按句子切再找标签：模型的排版通常是「……15 万元。 [ref:abc12345]」，
        标签落在句号**后面**，按句子切会把标签划给下一句。所以这里反过来——
        先取全部句子区间和全部标签区间，再把每个标签归给「结束位置在它之前
        的最后一个句子」。位置关系是唯一可靠的归属依据。
        """
        known = {ev["ref"]: ev["ref8"] for ev in evidence}
        by_prefix = {ev["ref8"]: ev["ref"] for ev in evidence}

        def _resolve(token: str) -> Optional[str]:
            token = token.lower()
            target = by_prefix.get(token) or by_prefix.get(token[:8])
            if target is not None:
                return target
            for full, p8 in known.items():
                if full.startswith(token) or p8.startswith(token):
                    return full
            return None

        sents = [{"start": m.start(), "end": m.end(),
                  "text": m.group(0).strip()}
                 for m in _SENT_RE.finditer(answer or "")]

        refs_by_sent: Dict[int, List[str]] = {i: [] for i in range(len(sents))}
        unsupported: List[str] = []
        for m in _REF_TAG.finditer(answer or ""):
            idx = -1
            for i, s in enumerate(sents):
                if s["end"] <= m.start():
                    idx = i
                else:
                    break
            target = _resolve(m.group(1))
            if target is None:
                unsupported.append(m.group(1).lower())
                continue
            if idx < 0:
                unsupported.append(m.group(1).lower())
                continue
            if target not in refs_by_sent[idx]:
                refs_by_sent[idx].append(target)

        claims: List[dict] = []
        unattributed: List[str] = []
        for i, s in enumerate(sents):
            text = _REF_TAG.sub("", s["text"]).strip()
            if not text:
                continue
            if refs_by_sent[i]:
                claims.append({"text": text, "refs": refs_by_sent[i]})
            else:
                unattributed.append(text)

        return {"claims": claims, "unsupported_refs": sorted(set(unsupported)),
                "unattributed": unattributed}

    @staticmethod
    def _digest(evidence: List[dict]) -> str:
        """降级模式下给「检索结果摘要」——直接拼条目自带摘要，不生成新句子。"""
        chunks = []
        for ev in evidence:
            body = ev["summary"] or ev["excerpt"][:200]
            if body:
                chunks.append(f"· ({ev['ref8']}) {ev['name'] or '未命名'}：{body}")
        return "\n".join(chunks)

    # ---- 能力探测 ----

    def _llm_ready(self) -> bool:
        if self.llm is None:
            return False
        try:
            if hasattr(self.llm, "is_neural") and not self.llm.is_neural:
                return False
        except Exception:
            return False
        return hasattr(self.llm, "generate")

    def _model_name(self) -> str:
        try:
            return getattr(self.llm, "backend_name", "") or "local"
        except Exception:
            return "local"

    def _embedder_name(self) -> str:
        if self.embedder is None:
            return ""
        try:
            return self.embedder.backend_name()
        except Exception:
            return ""
