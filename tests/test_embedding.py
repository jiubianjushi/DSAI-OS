"""DSAI-OS 成熟期 — 语义向量化与语义搜索测试。"""

import pytest

from dsai.ai.embedding import (
    LocalEmbedder, HashEmbeddingBackend, MiniLMBackend, cosine_similarity
)


class TestCosineSimilarity:
    """余弦相似度（纯 Python）。"""

    def test_identical(self):
        assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)

    def test_orthogonal(self):
        assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_empty_returns_zero(self):
        assert cosine_similarity([], [1.0]) == 0.0
        assert cosine_similarity([1.0], []) == 0.0

    def test_dim_mismatch_returns_zero(self):
        assert cosine_similarity([1.0, 2.0], [1.0]) == 0.0


class TestHashBackend:
    """词袋哈希向量化 fallback。"""

    def test_deterministic(self):
        be = HashEmbeddingBackend()
        assert be.embed("血压偏高") == be.embed("血压偏高")

    def test_dim(self):
        be = HashEmbeddingBackend()
        assert len(be.embed("任意文本")) == 256

    def test_similar_text_higher_than_unrelated(self):
        be = HashEmbeddingBackend()
        related = cosine_similarity(be.embed("血压偏高，注意饮食"), be.embed("血压有点高，医生建议少吃盐"))
        unrelated = cosine_similarity(be.embed("血压偏高"), be.embed("天气不错适合散步"))
        assert related > unrelated
        assert related > 0

    def test_short_cjk_fallback(self):
        """极短中文文本也能产生非零向量。"""
        be = HashEmbeddingBackend()
        vec = be.embed("好")
        assert sum(vec) > 0


class TestMiniLMBackend:
    """MiniLM 后端（纯 NumPy 推理，无模型时降级）。"""

    def test_type(self):
        be = MiniLMBackend()
        assert be.is_neural is True
        # 维度随所加载模型而定：bge-small-zh=512，minilm=384
        assert be.dim in (384, 512)


class TestLocalEmbedder:
    """统一接口与降级探测。"""

    def test_default_detects_available_backend(self):
        emb = LocalEmbedder()
        # 默认探测：有模型 → bge-small-zh / minilm；无模型 → hash 兜底
        assert emb.backend_name in ("hash", "bge-small-zh", "minilm")

    def test_explicit_hash(self):
        emb = LocalEmbedder(prefer="hash")
        assert emb.backend_name == "hash"
        assert emb.is_neural is False

    def test_similarity_method(self):
        emb = LocalEmbedder(prefer="hash")
        s = emb.similarity("血压偏高", "血压偏高")
        assert s == pytest.approx(1.0, abs=1e-6)


class TestSemanticSearchIntegration:
    """UDI 语义搜索集成。"""

    def _setup(self, tmp_path):
        from dsai.core.vault import DataVault
        from dsai.core.udi import UDI, UDIPacket
        vault = DataVault(tmp_path, b"0" * 32)
        emb = LocalEmbedder(prefer="hash")
        udi = UDI(vault, embedder=emb)
        udi.create(UDIPacket(schema="health", payload="血压偏高，需要注意饮食".encode()))
        udi.create(UDIPacket(schema="note", payload="今天天气不错，适合散步".encode()))
        udi.create(UDIPacket(schema="health", payload="血压有点高，医生建议少吃盐".encode()))
        return udi

    def test_semantic_search_ranks_related_first(self, tmp_path):
        udi = self._setup(tmp_path)
        results = list(udi.semantic_search("血压", top_k=5))
        assert results, "应有结果"
        assert all(r["schema"] == "health" for r in results)
        assert results[0]["score"] >= results[-1]["score"]

    def test_semantic_search_returns_score(self, tmp_path):
        udi = self._setup(tmp_path)
        results = list(udi.semantic_search("血压"))
        assert all("score" in r for r in results)

    def test_search_uses_semantic_when_embedder_enabled(self, tmp_path):
        udi = self._setup(tmp_path)
        results = list(udi.search("血压"))
        assert results
        assert all("score" in r for r in results)

    def test_search_falls_back_to_keyword_without_embedder(self, tmp_path):
        from dsai.core.vault import DataVault
        from dsai.core.udi import UDI, UDIPacket
        vault = DataVault(tmp_path, b"0" * 32)
        udi = UDI(vault)  # 无 embedder
        udi.create(UDIPacket(schema="note", payload="内容".encode(), tags=["person"]))
        results = list(udi.search("person"))
        assert results

    def test_vector_persisted_and_deleted(self, tmp_path):
        from dsai.core.vault import DataVault
        from dsai.core.udi import UDI, UDIPacket
        vault = DataVault(tmp_path, b"0" * 32)
        emb = LocalEmbedder(prefer="hash")
        udi = UDI(vault, embedder=emb)
        ref = udi.create(UDIPacket(schema="note", payload="测试向量持久化".encode()))
        assert vault.get_embedding(ref) is not None
        assert len(vault.get_embedding(ref)) == 256
        # 删除后向量一并清理
        vault.delete(ref)
        assert vault.get_embedding(ref) is None
