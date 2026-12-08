#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 本地 LLM 抽象层
统一推理接口 + 可插拔后端，明文不出主权内核。

设计原则（承接 maturity-phase-boundary.md §6）：
1. 默认离线：模型推理完全本地，无任何联网路径。
2. 无模型可用：降级到 RuleBackend（成长期 SeedClassifier），保证开箱即用。
3. 后端懒加载：llama.cpp / onnxruntime 仅在后端库与模型文件都就绪时才导入，
   否则静默降级，不引入硬依赖。
4. 模型分发：轻量档随 release 独立分发；进阶档首次联网按需下载（见模型注册表）。
"""

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from dsai.ai.classifier import SeedClassifier

# 模型注册表：各能力阶梯对应的模型（能力随版本更新下发，非用户可选）
# 决策 #1（2026-12-06 修订）：AI 推理能力随用户数据量自动升级解锁，
# 用户不可自选档位；模型权重随版本更新下发。
MODEL_REGISTRY = {
    # 轻量档（L1 轻量神经，50~500 条目）：纯 NumPy 推理（零原生运行时）
    "qwen2.5-0.5b": {"family": "qwen", "tier": "lite", "format": "numpy",
                     "backend": "numpy-decoder"},
    "qwen2.5-1.5b": {"family": "qwen", "tier": "lite", "format": "gguf"},
    "phi-3-mini":   {"family": "phi",  "tier": "lite", "format": "onnx"},
    # 进阶档（L2 深度神经，500+ 条目，按需下载）
    "qwen2.5-7b":   {"family": "qwen", "tier": "pro",  "format": "gguf"},
    "llama-3.1-8b": {"family": "llama", "tier": "pro", "format": "gguf"},
}

# 数据量阶梯解锁阈值（决策 #1 修订）：vault 条目数达到即自动升级能力
UNLOCK_THRESHOLDS = {
    "l1": 50,   # ≥50 条解锁轻量神经（0.5B）
    "l2": 500,  # ≥500 条解锁深度神经（7B）
}

# 深度神经（L2）默认模型名（gguf，走 llama.cpp）
PRO_MODEL_NAME = "qwen2.5-7b"


def resolve_tier(item_count: Optional[int]) -> str:
    """按 vault 条目数解析 AI 能力阶梯：l0 规则 / l1 轻量神经 / l2 深度神经。"""
    n = item_count if item_count is not None else 0
    if n >= UNLOCK_THRESHOLDS["l2"]:
        return "l2"
    if n >= UNLOCK_THRESHOLDS["l1"]:
        return "l1"
    return "l0"


class RuleBackend:
    """规则式后端：基于成长期 SeedClassifier 的确定性 fallback。

    无外部依赖、无模型文件即可运行，是「无模型可推理」的兜底实现。
    深度分析 analyze() 提供可解释的启发式结果（主题/情感/统计/敏感概览）。
    """

    name = "rule"
    is_neural = False

    def __init__(self):
        self._classifier = SeedClassifier()

    def classify(self, text: str) -> Dict[str, float]:
        return self._classifier.classify(text)

    def summarize(self, text: str, max_sentences: int = 3) -> str:
        return self._classifier.summarize(text, max_sentences=max_sentences)

    def suggest_tags(self, text: str) -> List[str]:
        return self._classifier.suggest_tags(text)

    def analyze(self, text: str) -> Dict[str, Any]:
        """启发式深度分析：不依赖模型的可解释结构化洞察。"""
        findings = self._classifier.detect_sensitive(text)
        words = [w for w in __import__("re").findall(r"\w+", text.lower())
                 if w not in self._classifier.stopwords]
        word_freq: Dict[str, int] = {}
        for w in words:
            word_freq[w] = word_freq.get(w, 0) + 1
        top_keywords = sorted(word_freq, key=word_freq.get, reverse=True)[:10]

        positive = sum(text.count(w) for w in ("好", "爱", "喜欢", "开心", "幸福", "健康"))
        negative = sum(text.count(w) for w in ("病", "痛", "焦虑", "风险", "抑郁", "负债"))
        sentiment = "positive" if positive > negative else (
            "negative" if negative > positive else "neutral"
        )

        return {
            "summary": self._classifier.summarize(text),
            "classification": self._classifier.classify(text),
            "top_keywords": top_keywords,
            "sentiment": sentiment,
            "stats": {
                "chars": len(text),
                "words": len(words),
                "sentences": len(__import__("re").split(r"[.!?。！？]+", text)),
            },
            "pii_count": len(findings),
            "pii_types": sorted({f["type"] for f in findings}),
        }


class _NeuralBackendBase:
    """神经网络后端基类：仅实现 generate()，高层能力由 prompt 模板封装。

    子类（LlamaCppBackend / OnnxBackend）负责：依赖探测、模型加载、文本生成。
    """

    name = "neural"
    is_neural = True
    _lib_import = None  # 子类指定 import 路径
    _format = "bin"

    def __init__(self, model_path: Optional[str] = None):
        self.model_path = model_path
        self._model = None
        self._load_error: Optional[str] = None

    # ---- 可用性探测 ----

    def available(self) -> bool:
        """依赖库与模型文件是否都已就绪。

        先做**纯 Python 的廉价检查**（模型文件是否存在），再做库探测。
        这既避免了对必然不可用的模型（如 /nonexistent）白白加载原生库，
        也把 onnxruntime 在 Windows 导入期的原生崩溃风险挡在门外。
        """
        if not self.model_path or not os.path.isfile(self.model_path):
            self._load_error = f"model file not found: {self.model_path}"
            return False
        if not self._lib_available():
            self._load_error = f"backend library not installed: {self._lib_import}"
            return False
        return True

    def _lib_available(self) -> bool:
        """探测后端库是否已安装——只查模块规格，**不执行模块代码**。

        原生库（onnxruntime / llama_cpp）在导入时会加载 DLL，Windows 上
        偶发 ``Windows fatal exception: access violation`` 进程级崩溃，
        这种崩溃发生在 Python 层之下，``try/except ImportError`` 捕获不到。
        改用 ``importlib.util.find_spec`` 只定位模块文件、不触发模块初始化
        （不加载 DLL），将真正的加载推迟到 ``_load()``（模型确需使用时）。
        探测与加载分离后，可用性探测在任何平台都不会因原生库崩溃。
        """
        if not self._lib_import:
            return False
        try:
            import importlib.util
            return importlib.util.find_spec(self._lib_import) is not None
        except (ImportError, ValueError, AttributeError):
            return False

    # ---- 文本生成（子类实现） ----

    def generate(self, prompt: str, max_tokens: int = 256) -> str:
        raise NotImplementedError

    # ---- 高层能力（prompt 模板 + 解析） ----

    def classify(self, text: str) -> Dict[str, float]:
        prompt = (
            "Classify this text into exactly one of: critical, sensitive, "
            "personal, public. Reply with only the single word.\n\n" + text
        )
        label = self.generate(prompt, max_tokens=8).strip().lower()
        scores = {"critical": 0.0, "sensitive": 0.0,
                  "personal": 0.0, "public": 0.0}
        if label in scores:
            scores[label] = 1.0
        else:
            scores["personal"] = 0.5
        return scores

    def summarize(self, text: str, max_sentences: int = 3) -> str:
        prompt = f"Summarize the following text in at most {max_sentences} sentences:\n\n{text}"
        return self.generate(prompt, max_tokens=256).strip()

    def suggest_tags(self, text: str) -> List[str]:
        prompt = "List up to 5 short tags for this text, comma-separated, no explanation:\n\n" + text
        raw = self.generate(prompt, max_tokens=64).strip()
        return [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()][:5]

    def analyze(self, text: str) -> Dict[str, Any]:
        prompt = (
            "Analyze this text. Reply in JSON with keys: summary (string), "
            "sentiment (positive/neutral/negative), topics (list of strings), "
            "risks (list of strings).\n\n" + text
        )
        raw = self.generate(prompt, max_tokens=512).strip()
        try:
            import json as _json
            return _json.loads(raw)
        except Exception:
            return {"summary": raw, "sentiment": "neutral",
                    "topics": [], "risks": []}


class LlamaCppBackend(_NeuralBackendBase):
    """llama.cpp 后端（GGUF 模型，CPU 可跑，支持量化）。懒加载。"""

    name = "llama.cpp"
    _lib_import = "llama_cpp"
    _format = "gguf"

    def generate(self, prompt: str, max_tokens: int = 256) -> str:
        if self._model is None:
            self._load()
        out = self._model(prompt, max_tokens=max_tokens, echo=False)
        return out["choices"][0]["text"]

    def _load(self):
        import llama_cpp
        self._model = llama_cpp.Llama(model_path=self.model_path, n_ctx=2048, verbose=False)


class OnnxBackend(_NeuralBackendBase):
    """ONNX Runtime 后端（量化模型，跨平台）。懒加载。"""

    name = "onnxruntime"
    _lib_import = "onnxruntime"
    _format = "onnx"

    def generate(self, prompt: str, max_tokens: int = 256) -> str:
        if self._model is None:
            self._load()
        # ONNX 文本生成需 tokenizer + 推理循环；此处为接口占位，
        # 具体推理循环随模型结构实现，返回空串并由上层判定为不可用。
        return ""

    def _load(self):
        import onnxruntime as ort
        self._model = ort.InferenceSession(self.model_path)


class NumPyDecoderBackend(_NeuralBackendBase):
    """纯 NumPy decoder 后端（safetensors，零原生运行时）。

    加载本地 Qwen2.5 模型目录（model.safetensors + config.json + vocab.json +
    merges.txt），走 dsai.ai.numpy_decoder 的纯 NumPy 推理。本机默认档
    （qwen2.5-0.5b）。

    高层能力用**中文 prompt + chat 模板**（适配中文场景），覆盖基类英文版。
    """

    name = "numpy-decoder"
    is_neural = True
    _format = "safetensors"

    def __init__(self, model_dir: Optional[str] = None):
        super().__init__(model_dir)
        self.model_dir = model_dir or self._default_dir()
        self._gen = None

    @staticmethod
    def _default_dir() -> str:
        try:
            from dsai.ai.model_store import DEFAULT_MODEL_DIR
            return str(Path(DEFAULT_MODEL_DIR) / "qwen2.5-0.5b")
        except Exception:
            return str(Path.home() / ".dsai" / "models" / "qwen2.5-0.5b")

    def available(self) -> bool:
        try:
            from dsai.ai.numpy_decoder import NumPyDecoderGenerator
            if not NumPyDecoderGenerator.available(self.model_dir):
                self._load_error = f"model files incomplete in {self.model_dir}"
                return False
            return True
        except Exception as e:  # noqa: BLE001 — 降级判定，捕获所有异常
            self._load_error = str(e)
            return False

    def _load(self):
        from dsai.ai.numpy_decoder import NumPyDecoderGenerator
        self._gen = NumPyDecoderGenerator(self.model_dir)

    def generate(self, prompt: str, max_tokens: int = 256) -> str:
        if self._gen is None:
            self._load()
        return self._gen.chat(
            [{"role": "user", "content": prompt}], max_new_tokens=max_tokens
        )

    # ---- 高层能力（中文 prompt + chat 模板） ----

    def summarize(self, text: str, max_sentences: int = 3) -> str:
        prompt = f"请用不超过 {max_sentences} 句话概括以下内容，直接输出概括结果：\n\n{text}"
        return self.generate(prompt, max_tokens=256)

    def suggest_tags(self, text: str) -> List[str]:
        prompt = f"请为以下内容列出最多 5 个简短标签，用逗号分隔，不要解释：\n\n{text}"
        raw = self.generate(prompt, max_tokens=64)
        return [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()][:5]

    def analyze(self, text: str) -> Dict[str, Any]:
        prompt = (
            "请分析以下内容，仅回复一个 JSON 对象，键为 summary(字符串)、"
            "sentiment(positive/neutral/negative)、topics(字符串列表)、"
            "risks(字符串列表)，不要输出 JSON 以外的内容：\n\n" + text
        )
        raw = self.generate(prompt, max_tokens=512)
        try:
            import json as _json
            start, end = raw.find("{"), raw.rfind("}")
            if start >= 0 and end > start:
                return _json.loads(raw[start:end + 1])
        except Exception:
            pass
        return {"summary": raw, "sentiment": "neutral", "topics": [], "risks": []}

    def classify(self, text: str) -> Dict[str, float]:
        prompt = (
            "请将以下内容分类到 critical/sensitive/personal/public 之一，"
            "仅回复一个单词：\n\n" + text
        )
        label = self.generate(prompt, max_tokens=8).strip().lower()
        scores = {"critical": 0.0, "sensitive": 0.0,
                  "personal": 0.0, "public": 0.0}
        for key in scores:
            if key in label:
                scores[key] = 1.0
                return scores
        scores["personal"] = 0.5
        return scores


class LocalLLM:
    """本地大模型统一推理接口。

    能力阶梯随用户数据量自动解锁（决策 #1 修订，非用户可选）：
        L0 规则引擎（<50 条）→ L1 轻量神经 0.5B（50~500 条）→ L2 深度神经 7B（500+ 条）
    ``prefer`` 仅用于开发/测试显式指定，产品路径由数据量决定。

    用法：
        llm = LocalLLM(item_count=120)      # 按数据量解析能力阶梯
        llm.classify(text)                  # 分类
        llm.analyze(text)                   # 深度分析
        llm.tier                            # 'l0' | 'l1' | 'l2'
        llm.backend_name                    # 当前后端名
        llm.is_local                        # 是否纯本地（恒为 True）
        llm.refresh(600)                    # 数据量变化后重新解锁
    """

    def __init__(self, backend=None, model_path: Optional[str] = None,
                 prefer: Optional[str] = None, item_count: Optional[int] = None):
        self.item_count = item_count
        self._backend = backend if backend is not None else self._detect(
            model_path=model_path, prefer=prefer, item_count=item_count
        )

    # ---- 能力阶梯 ----

    @property
    def tier(self) -> str:
        """当前能力阶梯（l0/l1/l2），由 vault 条目数决定。"""
        return resolve_tier(self.item_count)

    def refresh(self, item_count: Optional[int]) -> None:
        """数据量变化后重新解析能力阶梯并切换后端。"""
        self.item_count = item_count
        self._backend = self._detect(item_count=item_count)

    # ---- 后端选择 ----

    @staticmethod
    def _detect(model_path: Optional[str] = None,
                prefer: Optional[str] = None,
                item_count: Optional[int] = None):
        """后端选择：显式 prefer / 显式模型路径 > 数据量阶梯自动解锁 > 规则兜底。"""
        if prefer == "rule":
            return RuleBackend()
        if prefer in ("llama.cpp", "llama_cpp", "llamacpp"):
            return LlamaCppBackend(model_path)
        if prefer in ("onnx", "onnxruntime"):
            return OnnxBackend(model_path)
        if prefer in ("numpy-decoder", "numpy", "decoder", "numpydecoder",
                      "qwen2-numpy", "qwen2.5"):
            return NumPyDecoderBackend(model_path)

        # 显式模型路径：按扩展名推断
        if model_path:
            if str(model_path).endswith(".gguf"):
                return LlamaCppBackend(model_path)
            if str(model_path).endswith(".onnx"):
                return OnnxBackend(model_path)

        # 数据量阶梯自动解锁（默认路径，非用户可选）
        return LocalLLM._backend_for_tier(resolve_tier(item_count))

    @staticmethod
    def _backend_for_tier(tier: str):
        """按能力阶梯选择后端，能力不可用时逐级回退。"""
        if tier == "l0":
            return RuleBackend()
        if tier == "l1":
            b = NumPyDecoderBackend(None)
            return b if b.available() else RuleBackend()
        # l2：深度神经（7B gguf）→ 回退轻量神经（0.5B）→ 回退规则
        pro = LlamaCppBackend(LocalLLM._pro_model_path())
        if pro.available():
            return pro
        b = NumPyDecoderBackend(None)
        return b if b.available() else RuleBackend()

    @staticmethod
    def _pro_model_path() -> str:
        """返回深度神经（L2）默认模型（qwen2.5-7b gguf）的本地路径。"""
        from dsai.ai.model_store import DEFAULT_MODEL_DIR as MS_DIR
        from dsai.ai.model_store import MODEL_REGISTRY as MS_REGISTRY
        spec = MS_REGISTRY.get(PRO_MODEL_NAME)
        fname = spec["files"][0]["local"] if spec else "qwen2.5-7b-instruct-q4_k_m.gguf"
        return str(Path(MS_DIR) / PRO_MODEL_NAME / fname)

    # ---- 统一接口（委托后端） ----

    def classify(self, text: str) -> Dict[str, float]:
        return self._backend.classify(text)

    def summarize(self, text: str, max_sentences: int = 3) -> str:
        return self._backend.summarize(text, max_sentences=max_sentences)

    def suggest_tags(self, text: str) -> List[str]:
        return self._backend.suggest_tags(text)

    def analyze(self, text: str) -> Dict[str, Any]:
        return self._backend.analyze(text)

    def generate(self, prompt: str, max_tokens: int = 512):
        """生成式推理。后端不支持或不可用时返回 ``None``。

        这里**不抛异常、也不返回替身文本**：调用方（会话层）要靠 ``None``
        判断该降级到规则模式并如实告知用户。返回一段「看起来像回答」的假
        文本是最坏的选择——用户会拿它做判断。
        """
        fn = getattr(self._backend, "generate", None)
        if fn is None:
            return None
        probe = getattr(self._backend, "available", None)
        if callable(probe):
            try:
                if not probe():
                    return None
            except Exception:
                return None
        try:
            out = fn(prompt, max_tokens=max_tokens)
        except Exception:
            return None
        if not isinstance(out, str):
            return None
        out = out.strip()
        return out or None

    # ---- 确定性能力（恒用 SeedClassifier，不经过神经网络） ----

    def detect_sensitive(self, text: str) -> List[Dict]:
        return SeedClassifier().detect_sensitive(text)

    def mask_sensitive(self, text: str) -> str:
        return SeedClassifier().mask_sensitive(text)

    # ---- 元信息 ----

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def is_local(self) -> bool:
        """本地 LLM 恒为本地推理（不联网），此属性恒为 True。"""
        return True

    @property
    def is_neural(self) -> bool:
        """当前后端是否为神经网络模型（False 表示规则 fallback）。"""
        return self._backend.is_neural
