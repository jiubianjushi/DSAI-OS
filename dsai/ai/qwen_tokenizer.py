#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — Qwen2.5 BPE 分词器（纯 Python 手写，零原生依赖）

不依赖 ``tokenizers``（Rust 扩展，Windows 无 cp313 wheel）与 ``transformers``，
直接从 vocab.json + merges.txt 实现 Qwen2.5 的 byte-level BPE 分词。

设计要点：
1. ``bytes_to_unicode``：GPT-2 标准映射（空格 → ``Ġ``、换行 → ``Ċ``、``\\r`` → ``ĉ`` 等），
   与 Qwen 官方 tokenizer 的 ByteLevel decoder 一致。
2. pre_tokenizer 正则：GPT-2 标准 Split 正则，``\\p{L}``/``\\p{N}`` 用 Python ``re``
   等价表达（``[^\\W\\d_]`` 表 Unicode 字母、``\\d`` 表 Unicode 数字）。
3. BPE merge：merges.txt 行号为 rank，对每个片段贪心合并相邻最小 rank 对。
4. special tokens：``<|im_start|>`` / ``<|im_end|>`` / ``<|endoftext|>`` 等
   （id 151643 起），encode 时优先整体匹配，decode 时整体还原。
"""

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# --------------------------------------------------------------------------
# GPT-2 byte-level 映射
# --------------------------------------------------------------------------

def bytes_to_unicode() -> Dict[int, str]:
    """GPT-2 标准 byte → unicode 映射（可见 ASCII 保留，其余映射到 U+0100 起）。"""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    cs = [chr(c) for c in cs]
    return dict(zip(bs, cs))


_BYTE_ENCODER = bytes_to_unicode()
_BYTE_DECODER = {v: k for k, v in _BYTE_ENCODER.items()}

# GPT-2 标准 pre-tokenizer 正则（\p{L}/\p{N} 用 Python re 等价表达）
_PAT = re.compile(
    r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|"
    r"[^\r\n\w]?[^\W\d_]+|"
    r"\d|"
    r" ?[^\s\w]+[\r\n]*|"
    r"\s*[\r\n]+|"
    r"\s+(?!\S)|\s+"
)


def _token_to_bytes(token: str) -> bytes:
    """unicode token → 原始 bytes（bytes_to_unicode 的逆）。"""
    return bytes(_BYTE_DECODER[c] for c in token)


def _bytes_to_token(bs: bytes) -> str:
    """原始 bytes → unicode token。"""
    return "".join(_BYTE_ENCODER[b] for b in bs)


# --------------------------------------------------------------------------
# BPE 分词器
# --------------------------------------------------------------------------

class QwenTokenizer:
    """Qwen2.5 byte-level BPE 分词器。

    模型目录需包含：vocab.json + merges.txt（tokenizer.json 可选，仅用于校验）。
    """

    # 特殊 token（Qwen2.5-Instruct）
    IM_START = "<|im_start|>"
    IM_END = "<|im_end|>"
    ENDOFTEXT = "<|endoftext|>"

    def __init__(self, model_dir, max_len: int = 2048):
        model_dir = Path(model_dir)
        self.max_len = max_len

        with open(model_dir / "vocab.json", encoding="utf-8") as f:
            self.vocab: Dict[str, int] = json.load(f)
        self.id_to_token: Dict[int, str] = {v: k for k, v in self.vocab.items()}

        # merges.txt：行号为 rank
        self.bpe_ranks: Dict[Tuple[str, str], int] = {}
        with open(model_dir / "merges.txt", encoding="utf-8") as f:
            for rank, line in enumerate(f):
                line = line.rstrip("\n")
                if not line:
                    continue
                a, b = line.split(" ")
                self.bpe_ranks[(a, b)] = rank
        self.merge_count = len(self.bpe_ranks)

        # special tokens：encode 时整体优先匹配
        self.special_tokens: Dict[str, int] = {}
        for tok, tid in self.vocab.items():
            if tok.startswith("<|") and tok.endswith("|>"):
                self.special_tokens[tok] = tid
        # 显式补齐 Qwen 的 im 系列（可能不在 vocab.json 而在 added_tokens）
        self.special_tokens[self.IM_START] = self.vocab.get(self.IM_START, 151644)
        self.special_tokens[self.IM_END] = self.vocab.get(self.IM_END, 151645)
        self.special_tokens[self.ENDOFTEXT] = self.vocab.get(self.ENDOFTEXT, 151643)

        self.im_start_id = self.special_tokens[self.IM_START]
        self.im_end_id = self.special_tokens[self.IM_END]
        self.eos_id = self.special_tokens[self.IM_END]
        self.pad_id = self.special_tokens[self.IM_END]

    # ---- 编码 ----

    def _bpe(self, token: str) -> List[str]:
        """对单个（已 bytes→unicode 的）片段做 BPE merge。"""
        if len(token) <= 1:
            return [token]
        word = list(token)
        while True:
            # 找 rank 最小的相邻对
            best_rank = None
            best_i = -1
            best_pair = None
            for i in range(len(word) - 1):
                rank = self.bpe_ranks.get((word[i], word[i + 1]))
                if rank is not None and (best_rank is None or rank < best_rank):
                    best_rank = rank
                    best_i = i
                    best_pair = (word[i], word[i + 1])
            if best_rank is None:
                break
            word = word[:best_i] + [best_pair[0] + best_pair[1]] + word[best_i + 2:]
        return word

    def _encode_segment(self, text: str) -> List[int]:
        """编码一段普通文本（不含 special token）。"""
        ids: List[int] = []
        for match in _PAT.finditer(text):
            seg = match.group(0)
            token = _bytes_to_token(seg.encode("utf-8"))
            merged = self._bpe(token)
            for t in merged:
                tid = self.vocab.get(t)
                if tid is not None:
                    ids.append(tid)
                else:
                    # byte fallback：逐字节编码
                    for b in _token_to_bytes(t):
                        ids.append(self.vocab.get(_BYTE_ENCODER[b], 0))
        return ids

    def encode(self, text: str, add_special: bool = True) -> List[int]:
        """文本 → token ids。add_special 时在开头补 <|endoftext|>。"""
        ids: List[int] = []
        if add_special:
            ids.append(self.special_tokens[self.ENDOFTEXT])

        # 先按 special tokens 切分（整体匹配优先）
        pattern = "|".join(re.escape(t) for t in sorted(
            self.special_tokens, key=len, reverse=True))
        parts = re.split(f"({pattern})", text) if pattern else [text]
        for part in parts:
            if not part:
                continue
            if part in self.special_tokens:
                ids.append(self.special_tokens[part])
            else:
                ids.extend(self._encode_segment(part))
        return ids[: self.max_len]

    # ---- 解码 ----

    def decode(self, ids: List[int], skip_special: bool = True) -> str:
        """token ids → 文本。"""
        parts: List[bytes] = []
        for tid in ids:
            tok = self.id_to_token.get(tid)
            if tok is None:
                continue
            if skip_special and tok in self.special_tokens:
                continue
            parts.append(_token_to_bytes(tok))
        return b"".join(parts).decode("utf-8", errors="replace")

    # ---- chat template ----

    def apply_chat_template(self, messages: List[Dict[str, str]],
                            add_generation_prompt: bool = True) -> List[int]:
        """Qwen2.5 chat 模板：<|im_start|>role\\ncontent<|im_end|>\\n ..."""
        parts: List[int] = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            parts.append(self.im_start_id)
            parts.extend(self.encode(f"{role}\n{content}", add_special=False))
            parts.append(self.im_end_id)
            parts.append(self._newline_id())
        if add_generation_prompt:
            parts.append(self.im_start_id)
            parts.extend(self.encode("assistant\n", add_special=False))
        return parts

    def _newline_id(self) -> int:
        """换行符 ``\\n`` 对应的 token id（``Ċ``）。"""
        return self.vocab.get(_BYTE_ENCODER[ord("\n")], 198)

    def eos_token_id(self) -> int:
        return self.eos_id

    @staticmethod
    def available(model_dir) -> bool:
        model_dir = Path(model_dir)
        return all((model_dir / f).is_file() for f in ("vocab.json", "merges.txt"))
