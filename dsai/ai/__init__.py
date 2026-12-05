#!/usr/bin/env python3
"""DSAI-OS AI 模块：本地分类器、敏感检测、本地 LLM、语义向量化、深度分析。"""

from dsai.ai.classifier import SeedClassifier
from dsai.ai.llm import (
    LocalLLM, RuleBackend, LlamaCppBackend, OnnxBackend, NumPyDecoderBackend,
    resolve_tier,
)
from dsai.ai.embedding import (
    LocalEmbedder, HashEmbeddingBackend, MiniLMBackend, cosine_similarity
)
from dsai.ai.minilm import MiniLMEncoder
from dsai.ai.model_store import ModelStore, MODEL_REGISTRY
from dsai.ai.insights import DeepAnalyzer, Insight, Evidence
from dsai.ai.numpy_decoder import NumPyDecoderGenerator, NumPyDecoderModel
from dsai.ai.qwen_tokenizer import QwenTokenizer

__all__ = [
    "SeedClassifier",
    "LocalLLM",
    "RuleBackend",
    "LlamaCppBackend",
    "OnnxBackend",
    "NumPyDecoderBackend",
    "resolve_tier",
    "LocalEmbedder",
    "HashEmbeddingBackend",
    "MiniLMBackend",
    "cosine_similarity",
    "MiniLMEncoder",
    "ModelStore",
    "MODEL_REGISTRY",
    "DeepAnalyzer",
    "Insight",
    "Evidence",
    "NumPyDecoderGenerator",
    "NumPyDecoderModel",
    "QwenTokenizer",
]
