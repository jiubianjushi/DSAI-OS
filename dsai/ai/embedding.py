#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 本地语义向量化（embedding）抽象层
为语义搜索与语义去重提供统一的向量化能力。

设计原则（承接 maturity-phase-boundary.md §6.2，决策 #2 已拍板）：
1. 已拍板选型：MiniLM 多语言均衡（all-MiniLM-L6-v2）。
2. 默认离线、无模型可跑：无 sentence-transformers / onnxruntime 时，
   降级到 HashEmbeddingBackend（词袋 + 字符 bigram 哈希），保证确定性向量
   与基于词重叠的召回。
3. 纯 Python 实现余弦相似度，不引入 numpy 硬依赖。
4. MiniLM 后端懒加载，库/模型缺失时静默降级。
"""

import hashlib
import math
import re
from typing import List, Optional

from dsai.core.vector import cosine_similarity

# 默认维度：哈希向量固定 256 维；MiniLM 输出 384 维
HASH_DIM = 256


__all__ = [
    "cosine_similarity",
    "HashEmbeddingBackend",
    "MiniLMBackend",
    "LocalEmbedder",
]


class HashEmbeddingBackend:
    """词袋 + 字符 bigram 哈希向量化（无模型 fallback）。

    不依赖任何模型，产出确定性 256 维向量。中文用相邻字符 bigram 捕获
    词序局部性，英文用单词，数字串直接哈希。L2 归一化后可用于余弦相似度。
    语义召回能力弱于 MiniLM，但保证「相同/高度重叠文本 → 高相似度」。
    """

    name = "hash"
    is_neural = False
    dim = HASH_DIM

    def _tokens(self, text: str) -> List[str]:
        tokens: List[str] = []
        # 英文单词（小写）
        tokens.extend(re.findall(r"[a-z0-9]+", text.lower()))
        # 中文字符 bigram（相邻两字，捕获词序局部性）
        cjk = re.findall(r"[\u4e00-\u9fff]", text)
        for i in range(len(cjk) - 1):
            tokens.append(cjk[i] + cjk[i + 1])
        # 单个中文字符兜底（极短文本）
        if not tokens and cjk:
            tokens.extend(cjk)
        return tokens or [text]

    def embed(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        for tok in self._tokens(text):
            idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % self.dim
            vec[idx] += 1.0
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            vec = [x / norm for x in vec]
        return vec


class MiniLMBackend:
    """MiniLM 多语言均衡后端（all-MiniLM-L6-v2）。懒加载。

    依赖 sentence-transformers（或 onnxruntime），模型/库缺失时
    available() 为 False，由上层降级到 HashEmbeddingBackend。
    """

    name = "minilm"
    is_neural = True
    dim = 384
    _lib_import = "sentence_transformers"

    def __init__(self, model_name: str = "all-MiniLM-L6-v2",
                 model_path: Optional[str] = None):
        self.model_name = model_name
        self.model_path = model_path
        self._model = None
        self._load_error: Optional[str] = None

    def available(self) -> bool:
        try:
            __import__(self._lib_import)
        except ImportError:
            self._load_error = f"backend library not installed: {self._lib_import}"
            return False
        return True

    def _load(self):
        from sentence_transformers import SentenceTransformer
        if self.model_path:
            self._model = SentenceTransformer(self.model_path)
        else:
            self._model = SentenceTransformer(self.model_name)

    def embed(self, text: str) -> List[float]:
        if self._model is None:
            self._load()
        return self._model.encode(text, normalize_embeddings=True).tolist()


class LocalEmbedder:
    """本地语义向量化统一接口。

    用法：
        emb = LocalEmbedder()            # 自动探测，无模型 → hash
        vec = emb.embed(text)            # 向量
        emb.similarity(a, b)             # 余弦相似度
        emb.backend_name                 # 当前后端名
    """

    def __init__(self, backend=None, prefer: Optional[str] = None):
        self._backend = backend if backend is not None else self._detect(prefer)

    @staticmethod
    def _detect(prefer: Optional[str] = None):
        if prefer in ("hash", "bag"):
            return HashEmbeddingBackend()
        if prefer in ("minilm", "sentence-transformers", "st"):
            return MiniLMBackend()
        # 默认：尝试 MiniLM，不可用则降级 hash
        mini = MiniLMBackend()
        return mini if mini.available() else HashEmbeddingBackend()

    def embed(self, text: str) -> List[float]:
        return self._backend.embed(text)

    def similarity(self, a: str, b: str) -> float:
        return cosine_similarity(self.embed(a), self.embed(b))

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def is_neural(self) -> bool:
        return self._backend.is_neural

    @property
    def dim(self) -> int:
        return getattr(self._backend, "dim", HASH_DIM)
