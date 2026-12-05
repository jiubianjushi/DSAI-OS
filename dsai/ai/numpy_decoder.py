#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 纯 NumPy decoder 推理引擎（NumPyDecoder）

用纯 NumPy 实现 Qwen2（Qwen2.5）decoder-only 前向推理，用于本地 LLM 生成。
**不依赖 torch / onnxruntime / llama.cpp**，仅需 numpy。

设计动机（与 dsai/ai/minilm.py 一致）：
- 原生运行时（onnxruntime / llama-cpp-python）在部分 Windows + 新 Python 环境
  下安装/初始化失败，是「本地优先、开箱即用」的脆弱点。
- 纯 NumPy 零原生依赖、确定性、跨平台；numpy 已链 OpenBLAS（多线程），
  0.5B 模型 CPU 上前向单 token 毫秒级，离线批处理（深度分析/摘要）完全可接受。

架构：Qwen2ForCausalLM
- RMSNorm（无 bias）、RoPE 旋转位置编码、GQA 分组查询注意力、SwiGLU FFN。
- tie_word_embeddings：lm_head 复用 embed_tokens 权重。
- 自回归解码 + KV cache。
- **批量 prefill**：整段 prompt 一次性前向（批量 GEMM + 因果掩码注意力），
  相比逐 token prefill 可提速 3–5 倍；生成阶段仍为逐 token 增量解码。
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from dsai.ai.minilm import load_safetensors
from dsai.ai.qwen_tokenizer import QwenTokenizer


# --------------------------------------------------------------------------
# 数值工具
# --------------------------------------------------------------------------

def _silu(x: np.ndarray) -> np.ndarray:
    return x / (1.0 + np.exp(-x))


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    x = x - np.max(x, axis=axis, keepdims=True)
    e = np.exp(x)
    return e / np.sum(e, axis=axis, keepdims=True)


def _rms_norm(x: np.ndarray, weight: np.ndarray, eps: float) -> np.ndarray:
    """RMSNorm：x / sqrt(mean(x^2)+eps) * weight。"""
    var = np.mean(x.astype(np.float32) * x, axis=-1, keepdims=True)
    return (x / np.sqrt(var + eps)).astype(np.float32) * weight


# --------------------------------------------------------------------------
# RoPE 旋转位置编码
# --------------------------------------------------------------------------

def _build_rope_cache(max_len: int, head_dim: int,
                      theta: float) -> Tuple[np.ndarray, np.ndarray]:
    """预计算 [max_len, head_dim/2] 的 cos/sin 表。"""
    inv_freq = 1.0 / (theta ** (np.arange(0, head_dim, 2) / head_dim))
    t = np.arange(max_len, dtype=np.float32)
    freqs = np.outer(t, inv_freq)  # [max_len, head_dim/2]
    return np.cos(freqs).astype(np.float32), np.sin(freqs).astype(np.float32)


def _apply_rotary(x: np.ndarray, cos: np.ndarray, sin: np.ndarray) -> np.ndarray:
    """对 [..., head_dim] 应用 RoPE。cos/sin 为 [..., head_dim/2]。"""
    half = x.shape[-1] // 2
    x1, x2 = x[..., :half], x[..., half:]
    return np.concatenate(
        [x1 * cos - x2 * sin, x1 * sin + x2 * cos], axis=-1
    ).astype(np.float32)


# --------------------------------------------------------------------------
# NumPyDecoder 模型
# --------------------------------------------------------------------------

class NumPyDecoderModel:
    """纯 NumPy decoder-only 模型（Qwen2 架构）。

    weights 为 ``load_safetensors`` 的返回（Qwen2.5 HF 命名）；config 为 config.json。
    """

    def __init__(self, weights: Dict[str, np.ndarray], config: dict,
                 max_seq_len: int = 2048):
        self.w = weights
        self.hidden = int(config["hidden_size"])
        self.n_layers = int(config["num_hidden_layers"])
        self.n_heads = int(config["num_attention_heads"])
        self.n_kv_heads = int(config.get("num_key_value_heads", config["num_attention_heads"]))
        self.head_dim = self.hidden // self.n_heads
        self.n_rep = self.n_heads // self.n_kv_heads
        self.intermediate = int(config["intermediate_size"])
        self.vocab_size = int(config["vocab_size"])
        self.eps = float(config.get("rms_norm_eps", 1e-6))
        self.theta = float(config.get("rope_theta", 1000000.0))
        self.max_seq_len = max_seq_len

        # tie_word_embeddings：lm_head 复用 embed_tokens
        self.embed = self.w["model.embed_tokens.weight"]
        self.lm_head = self.w.get("lm_head.weight", self.embed)
        self.norm_w = self.w["model.norm.weight"]

        self._cos, self._sin = _build_rope_cache(max_seq_len, self.head_dim, self.theta)

    # ---- 单层（增量解码） ----

    def _layer(self, hidden: np.ndarray, i: int, position: int,
               kv_cache: Optional[Tuple[np.ndarray, np.ndarray]]) -> Tuple[np.ndarray, tuple]:
        """单层前向（单 token）。hidden: [H]；返回 (out [H], 更新后的 kv_cache)。"""
        base = f"model.layers.{i}"
        # attention 前置 RMSNorm
        h = _rms_norm(hidden, self.w[f"{base}.input_layernorm.weight"], self.eps)

        # q/k/v 投影（Qwen2.5 部分模型的 q/k/v 带 bias，o_proj 与 mlp 无 bias）
        q = self._proj(h, f"{base}.self_attn.q_proj").reshape(self.n_heads, self.head_dim)
        k = self._proj(h, f"{base}.self_attn.k_proj").reshape(self.n_kv_heads, self.head_dim)
        v = self._proj(h, f"{base}.self_attn.v_proj").reshape(self.n_kv_heads, self.head_dim)

        # RoPE
        c = self._cos[position]
        s = self._sin[position]
        q = _apply_rotary(q, c, s)
        k = _apply_rotary(k, c, s)

        # KV cache
        if kv_cache is None:
            k_cache, v_cache = k[None, :, :], v[None, :, :]   # [1, nkv, hd]
        else:
            k_cache = np.concatenate([kv_cache[0], k[None, :, :]], axis=0)
            v_cache = np.concatenate([kv_cache[1], v[None, :, :]], axis=0)

        # repeat KV（GQA：每个 KV head 供 n_rep 个 Q head）
        k_rep = np.repeat(k_cache[:, :, None, :], self.n_rep, axis=2).reshape(
            k_cache.shape[0], self.n_heads, self.head_dim)
        v_rep = np.repeat(v_cache[:, :, None, :], self.n_rep, axis=2).reshape(
            v_cache.shape[0], self.n_heads, self.head_dim)

        # 注意力（自回归增量：KV 只含过去 token，天然因果）
        # scores[h, t] = q[h] · k_rep[t, h]；ctx[h] = Σ_t attn[h, t] · v_rep[t, h]
        scores = np.einsum("hd,shd->hs", q, k_rep) / np.sqrt(self.head_dim)  # [nh, seq]
        attn = _softmax(scores, axis=-1)
        ctx = np.einsum("hs,shd->hd", attn, v_rep)                          # [nh, hd]
        ctx = ctx.reshape(self.hidden)
        attn_out = self._proj(ctx, f"{base}.self_attn.o_proj")

        hidden = hidden + attn_out

        # FFN（SwiGLU）
        h2 = _rms_norm(hidden, self.w[f"{base}.post_attention_layernorm.weight"], self.eps)
        gate = self._proj(h2, f"{base}.mlp.gate_proj")
        up = self._proj(h2, f"{base}.mlp.up_proj")
        ffn = (_silu(gate) * up) @ self.w[f"{base}.mlp.down_proj.weight"].T
        hidden = hidden + ffn

        return hidden.astype(np.float32), (k_cache, v_cache)

    # ---- 单层（批量 prefill） ----

    def _layer_prefill(self, hidden: np.ndarray, i: int,
                       positions: np.ndarray) -> Tuple[np.ndarray, tuple]:
        """批量单层前向（prefill）。hidden: [S, H]；positions: [S]。

        一次处理整段 prompt：投影/FFN 走批量 GEMM（命中 BLAS），注意力一次
        因果掩码矩阵乘，KV cache 一步到位（[S, nkv, hd]）。
        返回 (out [S, H], KV cache)。
        """
        base = f"model.layers.{i}"
        S = hidden.shape[0]
        h = _rms_norm(hidden, self.w[f"{base}.input_layernorm.weight"], self.eps)  # [S, H]

        q = self._proj(h, f"{base}.self_attn.q_proj").reshape(S, self.n_heads, self.head_dim)
        k = self._proj(h, f"{base}.self_attn.k_proj").reshape(S, self.n_kv_heads, self.head_dim)
        v = self._proj(h, f"{base}.self_attn.v_proj").reshape(S, self.n_kv_heads, self.head_dim)

        # RoPE：positions [S] → cos/sin [S, 1, hd/2]，广播到各 head
        c = self._cos[positions][:, None, :]
        s = self._sin[positions][:, None, :]
        q = _apply_rotary(q, c, s)
        k = _apply_rotary(k, c, s)

        k_cache, v_cache = k, v  # [S, nkv, hd]：整段 prefill 的 KV

        # GQA repeat
        k_rep = np.repeat(k[:, :, None, :], self.n_rep, axis=2).reshape(
            S, self.n_heads, self.head_dim)
        v_rep = np.repeat(v[:, :, None, :], self.n_rep, axis=2).reshape(
            S, self.n_heads, self.head_dim)

        # 因果注意力：scores[t,h,s] = q[t,h]·k[s,h]，仅 s≤t 有效
        scores = np.einsum("thd,shd->ths", q, k_rep) / np.sqrt(self.head_dim)  # [S, nh, S]
        mask = np.triu(np.full((S, S), -np.inf, dtype=np.float32), k=1)
        attn = _softmax(scores + mask[:, None, :], axis=-1)                    # [S, nh, S]
        ctx = np.einsum("ths,shd->thd", attn, v_rep)                           # [S, nh, hd]
        ctx = ctx.reshape(S, self.hidden)
        attn_out = self._proj(ctx, f"{base}.self_attn.o_proj")

        hidden = hidden + attn_out

        # FFN（SwiGLU）
        h2 = _rms_norm(hidden, self.w[f"{base}.post_attention_layernorm.weight"], self.eps)
        gate = self._proj(h2, f"{base}.mlp.gate_proj")
        up = self._proj(h2, f"{base}.mlp.up_proj")
        ffn = (_silu(gate) * up) @ self.w[f"{base}.mlp.down_proj.weight"].T
        hidden = hidden + ffn

        return hidden.astype(np.float32), (k_cache, v_cache)

    def _proj(self, x: np.ndarray, name: str) -> np.ndarray:
        """线性投影：y = x @ W.T + b（b 可选）。"""
        y = x @ self.w[f"{name}.weight"].T
        b = self.w.get(f"{name}.bias")
        if b is not None:
            y = y + b
        return y

    # ---- 前向 ----

    def forward_token(self, token_id: int, position: int, kv_caches: list) -> np.ndarray:
        """单 token 前向，返回 logits [vocab]，并原地更新 kv_caches。"""
        hidden = self.embed[token_id].astype(np.float32)  # [H]
        for i in range(self.n_layers):
            hidden, cache = self._layer(hidden, i, position, kv_caches[i])
            kv_caches[i] = cache
        hidden = _rms_norm(hidden, self.norm_w, self.eps)
        return (hidden @ self.lm_head.T).astype(np.float32)  # [vocab]

    def forward_prefill(self, input_ids: List[int], kv_caches: list) -> np.ndarray:
        """批量 prefill：一次前向整段 prompt，返回末位 logits [vocab]，原地填 kv_caches。"""
        ids = np.asarray(input_ids, dtype=np.int64)
        hidden = self.embed[ids].astype(np.float32)  # [S, H]
        positions = np.arange(len(ids), dtype=np.int64)
        for i in range(self.n_layers):
            hidden, cache = self._layer_prefill(hidden, i, positions)
            kv_caches[i] = cache
        hidden = _rms_norm(hidden, self.norm_w, self.eps)
        logits = (hidden @ self.lm_head.T).astype(np.float32)  # [S, vocab]
        return logits[-1]

    # ---- 生成 ----

    def generate(self, input_ids: List[int], max_new_tokens: int = 256,
                 temperature: float = 0.0, top_k: Optional[int] = None,
                 stop_id: Optional[int] = None, rng: Optional[np.random.Generator] = None) -> List[int]:
        """自回归生成，返回完整 token 序列（含 prompt）。

        temperature=0 为贪心（确定性）；>0 采样。stop_id 命中即停（含入结果）。
        prefill 用批量前向（整段 prompt 一次算完），生成阶段逐 token 增量。
        """
        if rng is None:
            rng = np.random.default_rng(0)
        ids = list(input_ids)
        kv_caches: list = [None] * self.n_layers

        # prefill：批量前向整段 prompt，累积 KV，得到 prompt 末位的 logits
        logits = self.forward_prefill(ids, kv_caches)

        # 自回归生成
        n_new = 0
        while n_new < max_new_tokens:
            next_id = self._sample(logits, temperature, top_k, rng)
            ids.append(next_id)
            n_new += 1
            if stop_id is not None and next_id == stop_id:
                break
            position = len(ids) - 1
            logits = self.forward_token(ids[-1], position, kv_caches)
        return ids

    @staticmethod
    def _sample(logits: np.ndarray, temperature: float,
                top_k: Optional[int], rng: np.random.Generator) -> int:
        if temperature <= 0:
            return int(np.argmax(logits))
        logits = logits / temperature
        if top_k:
            k = min(top_k, len(logits))
            idx = np.argpartition(logits, -k)[-k:]
            mask = np.full_like(logits, -np.inf)
            mask[idx] = logits[idx]
            logits = mask
        probs = _softmax(logits)
        return int(rng.choice(len(probs), p=probs))


# --------------------------------------------------------------------------
# 便捷封装
# --------------------------------------------------------------------------

class NumPyDecoderGenerator:
    """加载本地 Qwen2.5 模型目录，提供文本生成接口。

    模型目录需包含：model.safetensors + config.json + vocab.json + merges.txt。
    """

    def __init__(self, model_dir, max_seq_len: int = 2048):
        model_dir = Path(model_dir)
        self.model_dir = model_dir
        config = __import__("json").loads((model_dir / "config.json").read_text(encoding="utf-8"))
        weights = load_safetensors(model_dir / "model.safetensors")
        self.tokenizer = QwenTokenizer(model_dir, max_len=max_seq_len)
        self.model = NumPyDecoderModel(weights, config, max_seq_len=max_seq_len)

    @staticmethod
    def available(model_dir) -> bool:
        model_dir = Path(model_dir)
        return all((model_dir / f).is_file()
                   for f in ("model.safetensors", "config.json", "vocab.json", "merges.txt"))

    def chat(self, messages: List[Dict[str, str]], max_new_tokens: int = 256,
             temperature: float = 0.0) -> str:
        """按 Qwen chat 模板对话，返回 assistant 文本。"""
        input_ids = self.tokenizer.apply_chat_template(messages, add_generation_prompt=True)
        out_ids = self.model.generate(
            input_ids, max_new_tokens=max_new_tokens, temperature=temperature,
            stop_id=self.tokenizer.im_end_id,
        )
        # 去掉 prompt 部分，只取新生成的 assistant 内容
        new_ids = out_ids[len(input_ids):]
        return self.tokenizer.decode(new_ids, skip_special=True).strip()

    def complete(self, prompt: str, max_new_tokens: int = 256,
                 temperature: float = 0.0) -> str:
        """直接文本续写（不套 chat 模板），返回生成文本。"""
        input_ids = self.tokenizer.encode(prompt, add_special=True)
        out_ids = self.model.generate(
            input_ids, max_new_tokens=max_new_tokens, temperature=temperature,
            stop_id=self.tokenizer.eos_id,
        )
        new_ids = out_ids[len(input_ids):]
        return self.tokenizer.decode(new_ids, skip_special=True).strip()
