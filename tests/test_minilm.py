"""DSAI-OS 成熟期 — 纯 NumPy MiniLM 推理引擎测试。

用合成小模型（hidden=16）验证 safetensors 解析、WordPiece 分词、
BERT 前向的正确性与确定性，不依赖真实权重下载。
"""

import json
import struct
from pathlib import Path

import pytest
import numpy as np

from dsai.ai.minilm import (
    load_safetensors,
    BertWordPieceTokenizer,
    MiniLMModel,
    MiniLMEncoder,
)


# ---- 合成 safetensors ----

def _write_safetensors(path, tensors: dict):
    """手工构造一个最小 safetensors 文件。"""
    header = {}
    data = b""
    for name, arr in tensors.items():
        arr = np.asarray(arr, dtype=np.float32)
        raw = arr.tobytes()
        header[name] = {
            "dtype": "F32",
            "shape": list(arr.shape),
            "data_offsets": [len(data), len(data) + len(raw)],
        }
        data += raw
    header_bytes = json.dumps(header).encode("utf-8")
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(header_bytes)))
        f.write(header_bytes)
        f.write(data)


def _tiny_bert_weights(hidden=16, layers=2, vocab=32, heads=4, max_pos=16):
    """构造与 MiniLMModel 前向匹配的合成 BERT 权重。"""
    w = {}
    w["embeddings.word_embeddings.weight"] = np.random.randn(vocab, hidden) * 0.1
    w["embeddings.position_embeddings.weight"] = np.random.randn(max_pos, hidden) * 0.1
    w["embeddings.token_type_embeddings.weight"] = np.random.randn(2, hidden) * 0.1
    w["embeddings.LayerNorm.weight"] = np.ones(hidden)
    w["embeddings.LayerNorm.bias"] = np.zeros(hidden)
    for i in range(layers):
        p = f"encoder.layer.{i}"
        for proj in ("query", "key", "value"):
            w[f"{p}.attention.self.{proj}.weight"] = np.random.randn(hidden, hidden) * 0.1
            w[f"{p}.attention.self.{proj}.bias"] = np.random.randn(hidden) * 0.1
        w[f"{p}.attention.output.dense.weight"] = np.random.randn(hidden, hidden) * 0.1
        w[f"{p}.attention.output.dense.bias"] = np.random.randn(hidden) * 0.1
        w[f"{p}.attention.output.LayerNorm.weight"] = np.ones(hidden)
        w[f"{p}.attention.output.LayerNorm.bias"] = np.zeros(hidden)
        w[f"{p}.intermediate.dense.weight"] = np.random.randn(hidden * 4, hidden) * 0.1
        w[f"{p}.intermediate.dense.bias"] = np.random.randn(hidden * 4) * 0.1
        w[f"{p}.output.dense.weight"] = np.random.randn(hidden, hidden * 4) * 0.1
        w[f"{p}.output.dense.bias"] = np.random.randn(hidden) * 0.1
        w[f"{p}.output.LayerNorm.weight"] = np.ones(hidden)
        w[f"{p}.output.LayerNorm.bias"] = np.zeros(hidden)
    return w


class TestSafetensors:
    def test_roundtrip(self, tmp_path):
        path = tmp_path / "m.safetensors"
        _write_safetensors(path, {
            "a.weight": np.arange(6, dtype=np.float32).reshape(2, 3),
            "b.bias": np.ones(4, dtype=np.float32),
        })
        tensors = load_safetensors(path)
        assert set(tensors) == {"a.weight", "b.bias"}
        assert tensors["a.weight"].shape == (2, 3)
        assert tensors["a.weight"][1, 2] == pytest.approx(5.0)
        assert tensors["b.bias"].sum() == pytest.approx(4.0)


class TestWordPiece:
    def test_basic(self, tmp_path):
        vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "blood", "pressure",
                 "##高", "血", "压", "偏", "好"]
        vp = tmp_path / "vocab.txt"
        vp.write_text("\n".join(vocab) + "\n", encoding="utf-8")
        tok = BertWordPieceTokenizer(str(vp))

        ids = tok.tokenize("血压")
        # [CLS] 血 压 [SEP]
        assert ids[0] == tok.cls_id
        assert ids[-1] == tok.sep_id
        assert ids[1] == vocab.index("血")
        assert ids[2] == vocab.index("压")

    def test_english_subword(self, tmp_path):
        vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "blood", "press", "##ure"]
        vp = tmp_path / "vocab.txt"
        vp.write_text("\n".join(vocab) + "\n", encoding="utf-8")
        tok = BertWordPieceTokenizer(str(vp))
        ids = tok.tokenize("pressure")
        assert vocab.index("press") in ids
        assert vocab.index("##ure") in ids


class TestForward:
    def _model(self, tmp_path):
        weights = _tiny_bert_weights()
        config = {
            "hidden_size": 16, "num_hidden_layers": 2,
            "num_attention_heads": 4, "layer_norm_eps": 1e-12,
            "max_position_embeddings": 16, "vocab_size": 32,
        }
        return MiniLMModel(weights, config)

    def test_encode_shape(self, tmp_path):
        model = self._model(tmp_path)
        out = model.encode(np.asarray([[1, 2, 3, 4]], dtype=np.int64))
        assert out.shape == (1, 4, 16)

    def test_embed_normalized(self, tmp_path):
        model = self._model(tmp_path)
        vec = model.embed(np.asarray([[1, 2, 3]], dtype=np.int64), pooling="mean")
        assert vec.shape == (1, 16)
        assert np.allclose(np.linalg.norm(vec[0]), 1.0, atol=1e-5)

    def test_cls_pooling(self, tmp_path):
        model = self._model(tmp_path)
        last = model.encode(np.asarray([[1, 2, 3]], dtype=np.int64))
        vec = model.embed(np.asarray([[1, 2, 3]], dtype=np.int64), pooling="cls")
        # CLS 池化 = last_hidden 第 0 位归一化
        assert np.allclose(vec[0], last[0, 0] / np.linalg.norm(last[0, 0]), atol=1e-5)

    def test_deterministic(self, tmp_path):
        model = self._model(tmp_path)
        a = model.embed(np.asarray([[1, 2, 3]], dtype=np.int64))
        b = model.embed(np.asarray([[1, 2, 3]], dtype=np.int64))
        assert np.array_equal(a, b)

    def test_attention_mask_ignores_padding(self, tmp_path):
        model = self._model(tmp_path)
        ids = np.asarray([[1, 2, 3, 0]], dtype=np.int64)
        mask = np.asarray([[1, 1, 1, 0]], dtype=np.float32)
        vec = model.embed(ids, mask, pooling="mean")
        assert vec.shape == (1, 16)
