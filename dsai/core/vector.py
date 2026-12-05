#!/usr/bin/env python3
"""
DSAI-OS 核心 — 向量数学工具
纯 Python 实现，零第三方依赖，供 core 层（vault）与 ai 层共用。
"""

import math
from typing import List


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """余弦相似度（纯 Python，无 numpy 依赖）。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
