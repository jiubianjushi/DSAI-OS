"""DSAI-OS 成熟期 — 本地 LLM 抽象层测试。"""

import pytest

from dsai.ai.llm import (
    LocalLLM, RuleBackend, LlamaCppBackend, OnnxBackend, MODEL_REGISTRY
)


class TestBackendDetection:
    """后端探测与降级。"""

    def test_default_detects_rule_when_no_model(self, monkeypatch):
        """无模型环境：默认降级到规则后端。"""
        # 隔离本机模型目录，强制 numpy-decoder 探测失败
        monkeypatch.setattr(
            "dsai.ai.llm.NumPyDecoderBackend._default_dir",
            staticmethod(lambda: "/nonexistent/qwen"),
        )
        llm = LocalLLM()
        assert llm.backend_name == "rule"
        assert llm.is_neural is False

    def test_is_local_always_true(self):
        """本地 LLM 恒为本地推理。"""
        assert LocalLLM().is_local is True

    def test_explicit_rule_backend(self):
        llm = LocalLLM(prefer="rule")
        assert isinstance(llm._backend, RuleBackend)

    def test_explicit_llama_backend_type(self):
        """显式指定 llama.cpp：即使库/模型缺失也能构造（available 为 False）。"""
        llm = LocalLLM(prefer="llama.cpp", model_path="/nonexistent/model.gguf")
        assert isinstance(llm._backend, LlamaCppBackend)
        assert llm._backend.available() is False

    def test_explicit_onnx_backend_type(self):
        llm = LocalLLM(prefer="onnx", model_path="/nonexistent/model.onnx")
        assert isinstance(llm._backend, OnnxBackend)

    def test_model_path_ext_infers_backend(self):
        llm = LocalLLM(model_path="/tmp/x.gguf")
        assert isinstance(llm._backend, LlamaCppBackend)
        llm2 = LocalLLM(model_path="/tmp/x.onnx")
        assert isinstance(llm2._backend, OnnxBackend)


class TestBackendAvailability:
    """后端可用性探测。"""

    def test_llama_unavailable_without_model(self):
        be = LlamaCppBackend("/nonexistent/model.gguf")
        assert be.available() is False
        assert be._load_error is not None

    def test_onnx_unavailable_without_model(self):
        be = OnnxBackend("/nonexistent/model.onnx")
        assert be.available() is False

    def test_model_registry_has_lite_and_pro_tiers(self):
        tiers = {v["tier"] for v in MODEL_REGISTRY.values()}
        assert "lite" in tiers and "pro" in tiers


class TestRuleBackend:
    """规则后端能力（无模型可推理）。"""

    def test_classify_returns_probabilities(self):
        scores = RuleBackend().classify("身份证11010519491231002X")
        assert isinstance(scores, dict)
        assert "critical" in scores and "sensitive" in scores

    def test_summarize_short_text_returns_original(self):
        text = "这是一条短文本"
        assert RuleBackend().summarize(text) == text

    def test_suggest_tags_returns_list(self):
        assert isinstance(RuleBackend().suggest_tags("今天天气不错"), list)

    def test_analyze_structure(self):
        """深度分析产出可解释结构化结果。"""
        result = RuleBackend().analyze("身份证11010519491231002X，血压偏高，最近有些焦虑")
        for key in ("summary", "classification", "top_keywords",
                    "sentiment", "stats", "pii_count", "pii_types"):
            assert key in result
        assert result["sentiment"] in ("positive", "negative", "neutral")
        assert result["pii_count"] >= 1
        assert "CHINA_ID" in result["pii_types"]
        assert result["stats"]["chars"] > 0


class TestLocalLLMInterface:
    """统一接口一致性。"""

    def test_all_methods_exist(self):
        llm = LocalLLM()
        for name in ("classify", "summarize", "suggest_tags", "analyze",
                     "detect_sensitive", "mask_sensitive"):
            assert callable(getattr(llm, name, None))

    def test_detect_sensitive_delegates_to_classifier(self):
        llm = LocalLLM()
        findings = llm.detect_sensitive("手机13812345678")
        assert any(f["type"] == "MOBILE" for f in findings)

    def test_mask_sensitive_preserves_structure(self):
        llm = LocalLLM()
        masked = llm.mask_sensitive("手机13812345678")
        assert "13812345678" not in masked
        assert masked.startswith("手机")


class TestCLIIntegration:
    """CLI 已接线 LocalLLM。"""

    def test_cli_uses_local_llm(self):
        from dsai.cli import DSAIOS
        app = DSAIOS()
        from dsai.ai.llm import LocalLLM
        assert isinstance(app.ai, LocalLLM)
        # 后端名取决于环境（有无 qwen 模型），此处只验证已接线 LocalLLM
        assert app.ai.backend_name in ("rule", "numpy-decoder", "llama.cpp", "onnxruntime")
