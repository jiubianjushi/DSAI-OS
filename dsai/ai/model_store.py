#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 本地模型下载与分发

把「真实模型权重」按需下载到本地模型目录，供 embedding / LLM 后端懒加载。
设计原则（承接 maturity-phase-boundary.md 决策 #1 / #2 / #7）：

1. 默认离线：仅在显式 `model update` 时联网，其余代码路径永不联网。
2. 镜像回退：ModelScope（国内直连）→ hf-mirror → HuggingFace 依次尝试，
   任一源可用即止（决策 #7 已拍板）。
3. 零硬依赖：仅用 stdlib urllib 下载，不引入 requests。
4. 可校验：下载后核对文件大小；预留 sha256 清单字段供未来强化完整性。

模型目录布局（默认 ``~/.dsai/models``，可用 ``DSAI_MODEL_DIR`` 覆盖）：:

    ~/.dsai/models/
    ├── minilm/            # embedding 档
    │   ├── model.onnx
    │   ├── tokenizer.json
    │   └── vocab.txt
    └── qwen2.5-1.5b/      # LLM 档（下载后可配 llama.cpp 运行时使用）
        └── qwen2.5-1.5b-instruct-q4_k_m.gguf
"""

import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Callable

import urllib.request
from urllib.parse import urlsplit

# 默认模型目录（可用 DSAI_MODEL_DIR 覆盖）
DEFAULT_MODEL_DIR = Path(os.environ.get("DSAI_MODEL_DIR", str(Path.home() / ".dsai" / "models")))

# 镜像回退顺序（决策 #7：ModelScope → hf-mirror → HuggingFace）
MIRROR_ORDER = ["modelscope", "hf-mirror", "huggingface"]

# 模型注册表：name -> {kind, description, files, mirrors}
# files 中 remote 为源端相对路径，local 为本地文件名，size 为期望字节数（None 则不校验）
MODEL_REGISTRY: Dict[str, dict] = {
    # 中文默认档（决策 #2 的升级：all-MiniLM-L6-v2 英文为主、中文语义弱，
    # 改用 BGE 中文模型，见 docs/ 说明）
    "bge-small-zh": {
        "kind": "embedding",
        "description": "BGE small-zh-v1.5（中文语义向量，512 维，CLS 池化）— 中文默认",
        "files": [
            {"remote": "model.safetensors", "local": "model.safetensors", "size": 95827648},
            {"remote": "config.json", "local": "config.json", "size": 776},
            {"remote": "vocab.txt", "local": "vocab.txt", "size": 109540},
            {"remote": "1_Pooling/config.json", "local": "1_Pooling/config.json", "size": 190},
        ],
        "mirrors": {
            "huggingface": "https://huggingface.co/BAAI/bge-small-zh-v1.5/resolve/main",
            "hf-mirror": "https://hf-mirror.com/BAAI/bge-small-zh-v1.5/resolve/main",
            "modelscope": "https://www.modelscope.cn/models/AI-ModelScope/bge-small-zh-v1.5/resolve/master",
        },
    },
    "minilm": {
        "kind": "embedding",
        "description": "MiniLM 多语言均衡（all-MiniLM-L6-v2），384 维，均值池化 — 英文/多语备用",
        "files": [
            {"remote": "model.safetensors", "local": "model.safetensors", "size": 90868376},
            {"remote": "config.json", "local": "config.json", "size": 612},
            {"remote": "vocab.txt", "local": "vocab.txt", "size": 231508},
        ],
        "mirrors": {
            "huggingface": "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main",
            "hf-mirror": "https://hf-mirror.com/sentence-transformers/all-MiniLM-L6-v2/resolve/main",
            "modelscope": "https://www.modelscope.cn/models/AI-ModelScope/all-MiniLM-L6-v2/resolve/master",
        },
    },
    # LLM 档位：下载器只负责取回权重文件；运行推理还需单独安装 llama.cpp 运行时
    # （llama-cpp-python）。文件名以官方 GGUF 仓库为准，未做端到端校验。
    # qwen2.5-0.5b 为纯 NumPy 推理（safetensors，零原生运行时），本机默认档。
    "qwen2.5-0.5b": {
        "kind": "llm",
        "description": "Qwen2.5-0.5B-Instruct safetensors（bf16，约 988MB，纯 NumPy 推理，零原生运行时）",
        "files": [
            {"remote": "model.safetensors", "local": "model.safetensors", "size": 988097824},
            {"remote": "config.json", "local": "config.json", "size": 659},
            {"remote": "vocab.json", "local": "vocab.json", "size": 2776833},
            {"remote": "merges.txt", "local": "merges.txt", "size": 1671839},
        ],
        "mirrors": {
            "huggingface": "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/main",
            "hf-mirror": "https://hf-mirror.com/Qwen/Qwen2.5-0.5B-Instruct/resolve/main",
            "modelscope": "https://www.modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct/resolve/master",
        },
    },
    "qwen2.5-1.5b": {
        "kind": "llm",
        "description": "Qwen2.5-1.5B-Instruct GGUF（Q4_K_M，CPU 可跑，约 1.1GB）",
        "files": [
            {"remote": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
             "local": "qwen2.5-1.5b-instruct-q4_k_m.gguf", "size": None},
        ],
        "mirrors": {
            "huggingface": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main",
            "hf-mirror": "https://hf-mirror.com/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main",
            "modelscope": "https://www.modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/master",
        },
    },
    "qwen2.5-7b": {
        "kind": "llm",
        "description": "Qwen2.5-7B-Instruct GGUF（Q4_K_M，进阶档，约 4.7GB）",
        "files": [
            {"remote": "qwen2.5-7b-instruct-q4_k_m.gguf",
             "local": "qwen2.5-7b-instruct-q4_k_m.gguf", "size": None},
        ],
        "mirrors": {
            "huggingface": "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main",
            "hf-mirror": "https://hf-mirror.com/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main",
            "modelscope": "https://www.modelscope.cn/models/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/master",
        },
    },
}


class ModelStore:
    """本地模型下载与分发入口。

    用法：
        store = ModelStore()
        store.pull("minilm")          # 按回退顺序下载缺失文件
        store.status("minilm")        # 查看就绪状态
        store.is_ready("minilm")      # 是否全部文件就绪
    """

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = Path(base_dir) if base_dir is not None else DEFAULT_MODEL_DIR
        self.base_dir.mkdir(parents=True, exist_ok=True)

    # ---- 查询 ----

    def list_models(self) -> Dict[str, dict]:
        """返回注册表概览（含就绪状态）。"""
        out = {}
        for name, spec in MODEL_REGISTRY.items():
            st = self.status(name)
            out[name] = {
                "kind": spec["kind"],
                "description": spec["description"],
                "ready": st["ready"],
                "missing": len(st["missing"]),
            }
        return out

    def status(self, name: str) -> dict:
        """返回某模型的文件就绪状态。"""
        spec = self._require(name)
        model_dir = self.base_dir / name
        present, missing = [], []
        for f in spec["files"]:
            path = model_dir / f["local"]
            ok = path.is_file() and (f["size"] is None or path.stat().st_size == f["size"])
            (present if ok else missing).append(f["local"])
        return {"ready": not missing, "present": present, "missing": missing}

    def is_ready(self, name: str) -> bool:
        return self.status(name)["ready"]

    def model_path(self, name: str) -> Path:
        """返回模型目录（不保证文件已就绪，调用前应先 is_ready / status）。"""
        return self.base_dir / name

    @staticmethod
    def mirror_hosts() -> set:
        """全部镜像域名（出站白名单的唯一来源）。

        白名单不能写死在别处再手动同步——那样改了镜像忘了改白名单，出站就
        被自己的配置挡住，或者反过来白名单形同虚设。这里从注册表推导。
        """
        hosts = set()
        for spec in MODEL_REGISTRY.values():
            for base in spec.get("mirrors", {}).values():
                host = (urlsplit(base).hostname or "").lower()
                if host:
                    hosts.add(host)
        return hosts

    # ---- 下载 ----

    def pull(self, name: str, mirror: Optional[str] = None,
             force: bool = False,
             progress: Optional[Callable[[str, int, int], None]] = None,
             guard: Optional[Callable[[str], None]] = None) -> dict:
        """下载缺失（或 force 时全部）文件，镜像回退。

        progress(file_name, downloaded_bytes, total_bytes) 可选回调。

        ``guard(url)`` 在**每次真正发请求前**回调，抛异常即中止（出站闸门
        的白名单校验挂在这里）。它刻意放在 try 之外：策略拒绝不该触发
        「换下一个镜像再试」——镜像回退是网络问题的事，不是策略的事。

        返回 ``{"downloaded": [...], "skipped": [...], "failed": [...]}``。
        """
        spec = self._require(name)
        model_dir = self.base_dir / name
        model_dir.mkdir(parents=True, exist_ok=True)

        order = [mirror] if mirror else MIRROR_ORDER
        # 校验指定 mirror 是否在注册表中
        for m in order:
            if m not in spec["mirrors"]:
                raise ValueError(f"unknown mirror: {m} (available: {list(spec['mirrors'])})")

        downloaded, skipped, failed = [], [], []

        for f in spec["files"]:
            dest = model_dir / f["local"]
            already = dest.is_file() and (f["size"] is None or dest.stat().st_size == f["size"])
            if already and not force:
                skipped.append(f["local"])
                continue

            ok = False
            last_err: Optional[Exception] = None
            for m in order:
                url = spec["mirrors"][m] + "/" + f["remote"]
                if guard is not None:
                    guard(url)
                try:
                    self._fetch(url, dest, f["size"],
                                progress and (lambda done, total, _n=f["local"]: progress(_n, done, total)))
                    ok = True
                    downloaded.append(f["local"])
                    break
                except Exception as e:  # noqa: BLE001 — 镜像回退需捕获所有网络异常
                    last_err = e
                    continue

            if not ok:
                failed.append({"file": f["local"], "error": str(last_err)})

        return {"downloaded": downloaded, "skipped": skipped, "failed": failed}

    def _fetch(self, url: str, dest: Path,
               expected_size: Optional[int],
               progress: Optional[Callable[[int, int], None]] = None) -> None:
        """下载单个文件，流式写盘，完成后核对大小。

        网络异常、HTTP 错误、大小不符均抛异常（由上层切换下一镜像）。
        """
        req = urllib.request.Request(url, headers={"User-Agent": "dsai-os/0.3"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            total = resp.headers.get("Content-Length")
            total = int(total) if total else (expected_size or 0)

            tmp = dest.with_suffix(dest.suffix + ".part")
            done = 0
            with open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)

            actual = tmp.stat().st_size
            if expected_size is not None and actual != expected_size:
                tmp.unlink(missing_ok=True)
                raise IOError(
                    f"size mismatch for {dest.name}: expected {expected_size}, got {actual}"
                )

            tmp.replace(dest)

    # ---- 内部 ----

    def _require(self, name: str) -> dict:
        if name not in MODEL_REGISTRY:
            raise KeyError(
                f"unknown model: {name!r} (available: {sorted(MODEL_REGISTRY)})"
            )
        return MODEL_REGISTRY[name]
