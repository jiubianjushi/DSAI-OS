"""DSAI-OS 成熟期 — 深度分析与个性化洞察测试。

用 hash embedder + rule llm 做确定性测试，不依赖模型权重。
"""

import pytest

from dsai.ai.embedding import LocalEmbedder
from dsai.ai.llm import LocalLLM
from dsai.ai.insights import DeepAnalyzer, Insight, Evidence


@pytest.fixture
def analyzer(tmp_path):
    from dsai.core.vault import DataVault
    from dsai.core.udi import UDI, UDIPacket

    vault = DataVault(tmp_path, b"0" * 32)
    emb = LocalEmbedder(prefer="hash")
    udi = UDI(vault, embedder=emb)

    udi.create(UDIPacket(schema="health", payload="血压偏高，注意饮食".encode(),
                         classification="sensitive", pii=["health"]))
    udi.create(UDIPacket(schema="health", payload="血压有点高，少吃盐".encode(),
                         classification="sensitive", pii=["health"]))
    udi.create(UDIPacket(schema="note", payload="今天天气不错".encode()))
    udi.create(UDIPacket(schema="finance", payload="银行卡余额五千".encode(),
                         pii=["bank_card"]))

    return DeepAnalyzer(vault, llm=LocalLLM(prefer="rule"), embedder=emb)


class TestAnalyze:
    def test_report_structure(self, analyzer):
        r = analyzer.analyze()
        for key in ("overview", "clusters", "topics", "risks", "summary"):
            assert key in r, f"missing key {key}"
        assert r["overview"]["total_items"] == 4

    def test_overview_counts(self, analyzer):
        r = analyzer.analyze()
        ov = r["overview"]
        assert ov["by_classification"]["sensitive"] == 2
        assert ov["pii_items"] == 3

    def test_risks_flag_pii(self, analyzer):
        r = analyzer.analyze()
        levels = [risk["level"] for risk in r["risks"]]
        assert "high" in levels  # PII 集中 → high

    def test_topics_have_lineage(self, analyzer):
        r = analyzer.analyze()
        topics = r["topics"]
        assert topics
        # 每个主题都附血缘 refs
        for t in topics:
            assert "refs" in t and isinstance(t["refs"], list)


class TestSuggest:
    def test_suggest_returns_insights(self, analyzer):
        insights = analyzer.suggest()
        assert insights
        for i in insights:
            assert isinstance(i, Insight)
            assert i.title and i.kind and i.summary

    def test_sensitive_schema_insight_has_evidence(self, analyzer):
        insights = analyzer.suggest()
        risk = [i for i in insights if i.kind == "risk"]
        assert risk
        assert all(i.evidence for i in risk)

    def test_suggest_sorted_by_score(self, analyzer):
        insights = analyzer.suggest()
        scores = [i.score for i in insights]
        assert scores == sorted(scores, reverse=True)


class TestFormatting:
    def test_format_report(self, analyzer):
        r = analyzer.analyze()
        text = analyzer.format_report(r)
        assert "深度分析" in text or "DSAI-OS" in text
        assert "总体结论" in text

    def test_format_insights(self, analyzer):
        ins = analyzer.suggest()
        text = analyzer.format_insights(ins)
        assert "洞察" in text
        assert "血缘" in text
