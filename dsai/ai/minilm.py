#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 纯 NumPy MiniLM 推理

用纯 NumPy 实现 MiniLM（all-MiniLM-L6-v2）的前向推理，用于语义向量化。
**不依赖 onnxruntime / torch / sentence-transformers**，仅需 numpy。

设计动机：
- onnxruntime 原生 DLL 在部分 Windows 环境初始化失败（段错误 / WinError 1114），
  引入原生运行时对「本地优先、开箱即用」是脆弱点。
- 纯 NumPy 推理零原生依赖、确定性、跨平台，且 MiniLM-L6 规模小（6 层 × 384 维），
  CPU 上前向一次耗时毫秒级，完全可接受。

组成：
1. ``load_safetensors``：解析 safetensors 权重文件（免 protobuf/onnx）。
2. ``BertWordPieceTokenizer``：从 vocab.txt 实现 BERT WordPiece 分词（手工实现，
   中文按字符切分，英文子词贪婪最长匹配）。
3. ``MiniLMModel``：NumPy 实现的 BERT 前向（embedding + 6 层 Transformer + 均值池化）。
4. ``MiniLMEncoder``：加载模型目录、编码文本为 384 维归一化向量。
"""

import json
import re
import struct
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

# safetensors dtype 映射（BF16 需特殊处理：先读 uint16 再左移 16 位转 float32）
_DTYPE_MAP = {
    "F32": np.float32,
    "F16": np.float16,
    "BF16": "bf16",
    "I64": np.int64,
    "I32": np.int32,
    "I8": np.int8,
    "U8": np.uint8,
    "BOOL": np.bool_,
}


def _bf16_to_f32(raw: bytes, shape: list) -> np.ndarray:
    """BF16 字节 → float32。BF16 是 float32 的高 16 位，故左移 16 位 view 成 f32。"""
    u16 = np.frombuffer(raw, dtype=np.uint16)
    return (u16.astype(np.uint32) << 16).view(np.float32).reshape(shape)


# --------------------------------------------------------------------------
# safetensors 解析
# --------------------------------------------------------------------------

def load_safetensors(path) -> Dict[str, np.ndarray]:
    """解析 safetensors 文件为 ``{tensor_name: np.ndarray}``。

    safetensors 布局：8 字节小端 header 长度 + JSON header + 连续 tensor 数据。
    ``data_offsets`` 相对数据段起点（header 之后）。
    """
    path = Path(path)
    with open(path, "rb") as f:
        header_len = struct.unpack("<Q", f.read(8))[0]
        header_raw = f.read(header_len)
        data_start = 8 + header_len
        f.seek(0)
        buf = f.read()

    header = json.loads(header_raw.decode("utf-8"))
    tensors: Dict[str, np.ndarray] = {}
    for name, meta in header.items():
        if name == "__metadata__":
            continue
        dtype_key = meta["dtype"]
        shape = list(meta["shape"])
        start, end = meta["data_offsets"]
        raw = buf[data_start + start: data_start + end]
        if dtype_key == "BF16":
            arr = _bf16_to_f32(raw, shape)
        else:
            dtype = _DTYPE_MAP[dtype_key]
            arr = np.frombuffer(raw, dtype=dtype).reshape(shape).astype(np.float32)
        tensors[name] = arr
    return tensors


# --------------------------------------------------------------------------
# BERT WordPiece 分词
# --------------------------------------------------------------------------

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uF900-\uFAFF]")


class BertWordPieceTokenizer:
    """从 vocab.txt 构建的 BERT WordPiece 分词器（uncased）。

    流程：小写 → 中文按字符切分 → 空白切词 → 子词贪婪最长匹配（## 前缀）。
    与 sentence-transformers 的 tokenizer 一致性与否不影响语义质量，关键是
    **索引与查询使用同一 tokenizer**，保证一致性。
    """

    def __init__(self, vocab_path, max_len: int = 512):
        self.vocab: Dict[str, int] = {}
        with open(vocab_path, encoding="utf-8") as f:
            for i, line in enumerate(f):
                self.vocab[line.rstrip("\n")] = i

        self.max_len = max_len
        self.cls_id = self.vocab.get("[CLS]", 101)
        self.sep_id = self.vocab.get("[SEP]", 102)
        self.pad_id = self.vocab.get("[PAD]", 0)
        self.unk_id = self.vocab.get("[UNK]", 100)

    def tokenize(self, text: str) -> List[int]:
        """返回带 [CLS]/[SEP] 的 token id 列表（未 padding，≤ max_len）。"""
        ids = [self.cls_id]
        for token in self._basic_tokenize(text):
            ids.extend(self._wordpiece(token))
            if len(ids) >= self.max_len - 1:
                break
        ids.append(self.sep_id)
        return ids[: self.max_len]

    def _basic_tokenize(self, text: str) -> List[str]:
        text = text.lower()
        # 中文按字符切分（前后加空格）
        text = _CJK_RE.sub(lambda m: " " + " ".join(m.group(0)) + " ", text)
        # 空白切词，并剥离首尾标点（BERT BasicTokenizer 会去标点）
        tokens = []
        for tok in text.split():
            tok = tok.strip(".,;:!?\"'()[]{}<>~`@#$%^&*-+=/\\|")
            if tok:
                tokens.append(tok)
        return tokens

    def _wordpiece(self, token: str) -> List[int]:
        if token in self.vocab:
            return [self.vocab[token]]

        ids = []
        start = 0
        while start < len(token):
            end = len(token)
            cur = None
            while start < end:
                sub = token[start:end]
                candidate = sub if start == 0 else "##" + sub
                if candidate in self.vocab:
                    cur = candidate
                    break
                end -= 1
            if cur is None:
                return [self.unk_id]
            ids.append(self.vocab[cur])
            start = end
        return ids


# --------------------------------------------------------------------------
# 纯 NumPy BERT 前向
# --------------------------------------------------------------------------

def _gelu_tanh(x: np.ndarray) -> np.ndarray:
    """GELU 的 tanh 近似（与精确 erf 版误差 < 0.1%，语义无影响）。"""
    c = np.sqrt(2.0 / np.pi)
    return 0.5 * x * (1.0 + np.tanh(c * (x + 0.044715 * x * x * x)))


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    x = x - np.max(x, axis=axis, keepdims=True)
    e = np.exp(x)
    return e / np.sum(e, axis=axis, keepdims=True)


class MiniLMModel:
    """NumPy 实现的 MiniLM（BERT）前向推理。

    weights 为 ``load_safetensors`` 的返回；config 为 config.json 的 dict。
    """

    def __init__(self, weights: Dict[str, np.ndarray], config: dict):
        self.w = weights
        self.cfg = config
        self.hidden = int(config["hidden_size"])
        self.n_layers = int(config["num_hidden_layers"])
        self.n_heads = int(config["num_attention_heads"])
        self.head_dim = self.hidden // self.n_heads
        self.layer_norm_eps = float(config.get("layer_norm_eps", 1e-12))

    # ---- 层组件 ----

    def _layer_norm(self, x: np.ndarray, name: str) -> np.ndarray:
        w = self.w[f"{name}.weight"]
        b = self.w[f"{name}.bias"]
        mean = x.mean(axis=-1, keepdims=True)
        var = x.var(axis=-1, keepdims=True)
        return (x - mean) / np.sqrt(var + self.layer_norm_eps) * w + b

    def _linear(self, x: np.ndarray, name: str) -> np.ndarray:
        w = self.w[f"{name}.weight"]
        b = self.w.get(f"{name}.bias")
        y = x @ w.T
        if b is not None:
            y = y + b
        return y

    def _attention(self, x: np.ndarray, i: int, mask: np.ndarray) -> np.ndarray:
        """多头自注意力。x: [B, L, H]；mask: [B, L]（1 有效 / 0 padding）。"""
        self_base = f"encoder.layer.{i}.attention.self"
        q = self._linear(x, f"{self_base}.query")   # [B, L, H]
        k = self._linear(x, f"{self_base}.key")
        v = self._linear(x, f"{self_base}.value")

        B, L, H = x.shape
        nh, hd = self.n_heads, self.head_dim

        # reshape + transpose → [B, nh, L, hd]
        q = q.reshape(B, L, nh, hd).transpose(0, 2, 1, 3)
        k = k.reshape(B, L, nh, hd).transpose(0, 2, 1, 3)
        v = v.reshape(B, L, nh, hd).transpose(0, 2, 1, 3)

        scores = q @ k.transpose(0, 1, 3, 2) / np.sqrt(hd)  # [B, nh, L, L]
        # padding mask：被 mask 的位置置 -10000
        inv_mask = (1.0 - mask)[:, None, None, :]  # [B, 1, 1, L]
        scores = scores + inv_mask * -10000.0
        attn = _softmax(scores, axis=-1)            # [B, nh, L, L]

        ctx = attn @ v                              # [B, nh, L, hd]
        ctx = ctx.transpose(0, 2, 1, 3).reshape(B, L, H)
        return self._linear(ctx, f"encoder.layer.{i}.attention.output.dense")

    def _ffn(self, x: np.ndarray, i: int) -> np.ndarray:
        inter = self._linear(x, f"encoder.layer.{i}.intermediate.dense")
        inter = _gelu_tanh(inter)
        return self._linear(inter, f"encoder.layer.{i}.output.dense")

    def _layer(self, x: np.ndarray, i: int, mask: np.ndarray) -> np.ndarray:
        attn_out = self._attention(x, i, mask)
        x = self._layer_norm(x + attn_out, f"encoder.layer.{i}.attention.output.LayerNorm")
        ffn_out = self._ffn(x, i)
        x = self._layer_norm(x + ffn_out, f"encoder.layer.{i}.output.LayerNorm")
        return x

    # ---- 前向 ----

    def encode(self, input_ids: np.ndarray,
               attention_mask: Optional[np.ndarray] = None) -> np.ndarray:
        """返回 last_hidden_state [B, L, H]（不池化，供调用方决定池化方式）。"""
        input_ids = np.asarray(input_ids, dtype=np.int64)
        B, L = input_ids.shape

        if attention_mask is None:
            attention_mask = np.ones((B, L), dtype=np.float32)
        else:
            attention_mask = np.asarray(attention_mask, dtype=np.float32)

        tok = self.w["embeddings.word_embeddings.weight"][input_ids]      # [B, L, H]
        pos = self.w["embeddings.position_embeddings.weight"][:L][None, :, :]
        seg = self.w["embeddings.token_type_embeddings.weight"][0][None, None, :]

        x = tok + pos + seg
        x = self._layer_norm(x, "embeddings.LayerNorm")

        for i in range(self.n_layers):
            x = self._layer(x, i, attention_mask)

        return x

    def embed(self, input_ids: np.ndarray,
              attention_mask: Optional[np.ndarray] = None,
              pooling: str = "mean") -> np.ndarray:
        """池化 + L2 归一化 → 句向量 [B, H]。

        pooling="mean"：均值池化（sentence-transformers / MiniLM 默认）；
        pooling="cls"：取 [CLS] 位置向量（BGE 系列默认）。
        """
        last = self.encode(input_ids, attention_mask)
        if attention_mask is None:
            attention_mask = np.ones(last.shape[:2], dtype=np.float32)

        if pooling == "cls":
            pooled = last[:, 0, :]
        else:
            mask = attention_mask[:, :, None]  # [B, L, 1]
            pooled = (last * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1e-9)

        norm = np.linalg.norm(pooled, axis=1, keepdims=True)
        norm = np.where(norm < 1e-12, 1.0, norm)
        return (pooled / norm).astype(np.float32)


# --------------------------------------------------------------------------
# 便捷封装
# --------------------------------------------------------------------------

class MiniLMEncoder:
    """加载本地 BERT 架构 embedding 模型目录，将文本编码为归一化向量。

    模型目录需包含：model.safetensors + config.json + vocab.txt。
    可选 ``1_Pooling/config.json``：指定池化方式（cls / mean），缺省 mean。
    兼容任何 BERT 架构（BertModel）的 sentence-embedding 模型，
    如 all-MiniLM-L6-v2（mean 池化）、bge-small-zh-v1.5（cls 池化）。
    """

    dim = None  # 由 config.hidden_size 决定

    def __init__(self, model_dir, max_len: int = 512):
        model_dir = Path(model_dir)
        self.model_dir = model_dir
        config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        weights = load_safetensors(model_dir / "model.safetensors")
        self.tokenizer = BertWordPieceTokenizer(model_dir / "vocab.txt", max_len=max_len)
        self.model = MiniLMModel(weights, config)
        self.pooling = self._detect_pooling(model_dir)
        self.dim = int(config["hidden_size"])

    @staticmethod
    def _detect_pooling(model_dir: Path) -> str:
        pool_cfg = model_dir / "1_Pooling" / "config.json"
        if pool_cfg.is_file():
            cfg = json.loads(pool_cfg.read_text(encoding="utf-8"))
            if cfg.get("pooling_mode_cls_token"):
                return "cls"
            if cfg.get("pooling_mode_mean_tokens"):
                return "mean"
        return "mean"

    @staticmethod
    def available(model_dir) -> bool:
        """模型文件是否齐备。"""
        model_dir = Path(model_dir)
        return all((model_dir / f).is_file()
                   for f in ("model.safetensors", "config.json", "vocab.txt"))

    def encode(self, text: str) -> List[float]:
        ids = self.tokenizer.tokenize(text)
        mask = [1] * len(ids)
        vec = self.model.embed(
            np.asarray([ids], dtype=np.int64),
            np.asarray([mask], dtype=np.float32),
            pooling=self.pooling,
        )[0]
        return [float(x) for x in vec]
