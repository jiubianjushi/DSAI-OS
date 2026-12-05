"""DSAI-OS 成熟期 — 语义去重（第三档）测试。"""

import pytest


class TestSemanticDedup:
    """find_duplicates 第三档：embedding 相似度去重。"""

    def _setup(self, tmp_path, payloads, threshold=None):
        from dsai.core.vault import DataVault
        from dsai.core.udi import UDI, UDIPacket
        from dsai.ai.embedding import LocalEmbedder
        vault = DataVault(tmp_path, b"0" * 32)
        emb = LocalEmbedder(prefer="hash")
        udi = UDI(vault, embedder=emb)
        for payload in payloads:
            udi.create(UDIPacket(schema="note", payload=payload.encode()))
        if threshold is not None:
            return vault.find_duplicates(semantic_threshold=threshold)
        return vault.find_duplicates()

    def test_returns_three_keys(self, tmp_path):
        dups = self._setup(tmp_path, ["血压偏高需要控制"])
        assert set(dups.keys()) == {"exact", "suspected", "semantic"}

    def test_identical_text_captured_semantic(self, tmp_path):
        """完全相同文本：相似度 1.0 ≥ 0.90，被语义去重捕获。"""
        dups = self._setup(tmp_path, ["血压偏高需要控制", "血压偏高需要控制"])
        assert len(dups["semantic"]) >= 1
        assert dups["semantic"][0]["similarity"] == pytest.approx(1.0)

    def test_low_threshold_captures_paraphrase(self, tmp_path):
        """低阈值下「改几个字」的近重复被捕获（验证机制本身）。"""
        dups = self._setup(
            tmp_path,
            ["血压偏高需要控制", "血压偏高需要注意饮食"],
            threshold=0.2,
        )
        assert len(dups["semantic"]) >= 1

    def test_no_vectors_returns_empty_semantic(self, tmp_path):
        """无 embedder（无向量）时语义去重为空，不影响精确/疑似。"""
        from dsai.core.vault import DataVault
        vault = DataVault(tmp_path, b"0" * 32)
        # 直接 put，不经过 UDI（无 embedder），无向量
        vault.put("note", "血压偏高需要控制".encode())
        vault.put("note", "血压偏高需要控制".encode())
        dups = vault.find_duplicates()
        assert dups["semantic"] == []
        assert len(dups["exact"]) == 1  # 精确去重仍工作

    def test_monitor_report_includes_semantic(self, tmp_path):
        from dsai.core.vault import DataVault
        from dsai.core.udi import UDI, UDIPacket
        from dsai.ai.embedding import LocalEmbedder
        vault = DataVault(tmp_path, b"0" * 32)
        udi = UDI(vault, embedder=LocalEmbedder(prefer="hash"))
        udi.create(UDIPacket(schema="note", payload="相同内容".encode()))
        udi.create(UDIPacket(schema="note", payload="相同内容".encode()))
        report = vault.monitor_report()
        assert "semantic_duplicates" in report
        assert report["semantic_duplicates"] >= 1


class TestCosineSimilarityInCore:
    """core.vector 纯函数（ai 层 re-export）。"""

    def test_core_vector_importable(self):
        from dsai.core.vector import cosine_similarity
        assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)

    def test_ai_reexport_matches_core(self):
        from dsai.core.vector import cosine_similarity as core_cs
        from dsai.ai.embedding import cosine_similarity as ai_cs
        assert core_cs is ai_cs
