#!/usr/bin/env python3
"""DSAI-OS AI 模块：本地分类器、敏感检测、本地 LLM 抽象层。"""

from dsai.ai.classifier import SeedClassifier
from dsai.ai.llm import LocalLLM, RuleBackend, LlamaCppBackend, OnnxBackend
from dsai.ai.embedding import (
    LocalEmbedder, HashEmbeddingBackend, MiniLMBackend, cosine_similarity
)

__all__ = [
    "SeedClassifier",
    "LocalLLM",
    "RuleBackend",
    "LlamaCppBackend",
    "OnnxBackend",
    "LocalEmbedder",
    "HashEmbeddingBackend",
    "MiniLMBackend",
    "cosine_similarity",
]
