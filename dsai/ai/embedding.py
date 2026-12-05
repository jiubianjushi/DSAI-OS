#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 本地语义向量化（embedding）抽象层
为语义搜索与语义去重提供统一的向量化能力。

设计原则（承接 maturity-phase-boundary.md §6.2）：
1. 默认离线、无模型可跑：无模型文件时降级到 HashEmbeddingBackend
   （词袋 + 字符 bigram 哈希），保证确定性向量与基于词重叠的召回。
2. 语义后端走**纯 NumPy 推理**（dsai.ai.minilm），不依赖 onnxruntime /
   torch / sentence-transformers，仅需 numpy，避免原生运行时脆弱性。
3. 兼容任意 BertModel 型 embedding 模型，默认 bge-small-zh（中文）优先，
   minilm（all-MiniLM-L6-v2，英文/多语）备用；可用 DSAI_EMBED_MODEL 覆盖。
4. 纯 Python 实现余弦相似度（numpy 之外不引入额外硬依赖）。
"""

import hashlib
import math
import os
import re
from pathlib import Path
from typing import List, Optional

from dsai.core.vector import cosine_similarity

# 默认维度：哈希向量固定 256 维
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
    """本地 BERT 架构语义向量后端（纯 NumPy 推理）。

    兼容 any BertModel 型 sentence-embedding 模型，默认按优先级探测：
    ``DSAI_EMBED_MODEL`` 环境变量 → bge-small-zh（中文默认）→ minilm（英文备用）。
    从本地模型目录加载 model.safetensors + config.json + vocab.txt，
    无 onnxruntime / torch 依赖。模型缺失时 available() 为 False，
    由上层降级到 HashEmbeddingBackend。
    """

    name = "minilm"
    is_neural = True

    def __init__(self, model_dir: Optional[str] = None):
        self._explicit_dir = model_dir
        self.model_dir: Optional[str] = None
        self._encoder = None
        self._load_error: Optional[str] = None

    @property
    def backend_label(self) -> str:
        """返回实际加载的模型名（bge-small-zh / minilm / bert-local）。"""
        d = (self.model_dir or "").lower()
        if "bge" in d:
            return "bge-small-zh"
        if "minilm" in d:
            return "minilm"
        return "bert-local"

    def _candidates(self) -> List[str]:
        if self._explicit_dir:
            return [self._explicit_dir]
        try:
            from dsai.ai.model_store import DEFAULT_MODEL_DIR
            base = Path(DEFAULT_MODEL_DIR)
        except Exception:
            base = Path.home() / ".dsai" / "models"
        order = []
        env = os.environ.get("DSAI_EMBED_MODEL")
        if env:
            order.append(env)
        order += ["bge-small-zh", "minilm"]
        return [str(base / n) for n in order]

    def _resolve_dir(self) -> Optional[str]:
        from dsai.ai.minilm import MiniLMEncoder
        for d in self._candidates():
            if MiniLMEncoder.available(d):
                return d
        return None

    def available(self) -> bool:
        try:
            resolved = self._resolve_dir()
            if resolved:
                self.model_dir = resolved
                return True
            self._load_error = (
                "no embedding model files found; run: dsai model pull bge-small-zh"
            )
            return False
        except Exception as e:  # noqa: BLE001 — 降级判定，捕获所有异常
            self._load_error = str(e)
            return False

    def _load(self):
        from dsai.ai.minilm import MiniLMEncoder
        self.model_dir = self._resolve_dir() or self.model_dir
        if not self.model_dir:
            raise RuntimeError(self._load_error or "model dir not resolved")
        self._encoder = MiniLMEncoder(self.model_dir)

    def embed(self, text: str) -> List[float]:
        if self._encoder is None:
            self._load()
        return self._encoder.encode(text)

    @property
    def dim(self) -> int:
        return int(getattr(self._encoder, "dim", 512))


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
        if prefer in ("minilm", "bge", "bge-small-zh", "sentence-transformers", "st"):
            return MiniLMBackend()
        # 默认：尝试本地模型（bge-small-zh 优先），不可用则降级 hash
        mini = MiniLMBackend()
        return mini if mini.available() else HashEmbeddingBackend()

    def embed(self, text: str) -> List[float]:
        return self._backend.embed(text)

    def similarity(self, a: str, b: str) -> float:
        return cosine_similarity(self.embed(a), self.embed(b))

    @property
    def backend_name(self) -> str:
        return getattr(self._backend, "backend_label", self._backend.name)

    @property
    def is_neural(self) -> bool:
        return self._backend.is_neural

    @property
    def dim(self) -> int:
        return getattr(self._backend, "dim", HASH_DIM)
