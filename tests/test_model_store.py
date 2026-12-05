"""DSAI-OS 成熟期 — 本地模型下载器（model_store）测试。

仅测试注册表 / 状态 / 校验等纯逻辑，不触发真实网络下载。
"""

import pytest

from dsai.ai.model_store import ModelStore, MODEL_REGISTRY, MIRROR_ORDER


class TestRegistry:
    def test_known_models(self):
        assert "bge-small-zh" in MODEL_REGISTRY
        assert "minilm" in MODEL_REGISTRY
        assert MODEL_REGISTRY["bge-small-zh"]["kind"] == "embedding"
        assert MODEL_REGISTRY["minilm"]["kind"] == "embedding"

    def test_mirror_order(self):
        # 决策 #7：ModelScope → hf-mirror → HuggingFace
        assert MIRROR_ORDER == ["modelscope", "hf-mirror", "huggingface"]

    def test_all_mirrors_present(self):
        for spec in MODEL_REGISTRY.values():
            for m in MIRROR_ORDER:
                assert m in spec["mirrors"], f"{spec} missing mirror {m}"

    def test_files_have_size(self):
        for name, spec in MODEL_REGISTRY.items():
            for f in spec["files"]:
                assert f["remote"] and f["local"], f"{name} file entry incomplete"


class TestStatus:
    def test_status_empty(self, tmp_path):
        store = ModelStore(tmp_path)
        st = store.status("minilm")
        assert st["ready"] is False
        assert st["present"] == []
        assert len(st["missing"]) == 3  # model.safetensors + config.json + vocab.txt

    def test_status_ready_when_files_present(self, tmp_path):
        store = ModelStore(tmp_path)
        model_dir = tmp_path / "minilm"
        model_dir.mkdir()
        for f in MODEL_REGISTRY["minilm"]["files"]:
            (model_dir / f["local"]).write_bytes(b"x" * (f["size"] or 1))
        st = store.status("minilm")
        assert st["ready"] is True
        assert st["missing"] == []

    def test_is_ready(self, tmp_path):
        store = ModelStore(tmp_path)
        assert store.is_ready("minilm") is False

    def test_unknown_model_raises(self, tmp_path):
        store = ModelStore(tmp_path)
        with pytest.raises(KeyError):
            store.status("nope")


class TestPull:
    def test_pull_unknown_model(self, tmp_path):
        store = ModelStore(tmp_path)
        with pytest.raises(KeyError):
            store.pull("nope")

    def test_pull_invalid_mirror(self, tmp_path):
        store = ModelStore(tmp_path)
        with pytest.raises(ValueError):
            store.pull("minilm", mirror="bogus")

    def test_list_models(self, tmp_path):
        store = ModelStore(tmp_path)
        lst = store.list_models()
        assert "bge-small-zh" in lst
        assert lst["bge-small-zh"]["kind"] == "embedding"
