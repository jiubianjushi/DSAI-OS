#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 本地模型下载与分发

把「真实模型权重」按需下载到本地模型目录，供 embedding / LLM 后端懒加载。
设计原则（承接 maturity-phase-boundary.md 决策 #1 / #2 / #7）：

1. 默认离线：仅在显式 `model update` 时联网，其余代码路径永不联网。
2. 镜像回退：ModelScope（国内直连）→ hf-mirror → HuggingFace 依次尝试，
   任一源可用即止（决策 #7 已拍板）。
3. 零硬依赖：仅用 stdlib urllib 下载，不引入 requests。
4. 可校验：在线下载核对文件大小（注册表声明 sha256 时一并核对）；离线包
   **总是**用包内 `MANIFEST.sha256` 逐文件校验——`sha256sum -c` 可直接复核，
   不需要本工具在场。

离线包（v0.6.0 F6）与在线下载共用同一份 ``MODEL_REGISTRY``：注册表决定
「这个模型应该有哪些文件、多大」，包里的清单决定「这次拷来的字节是不是
原件」。两者都对得上才算导入成功——只对一半意味着包被截断或来源不对。

模型目录布局（默认 ``~/.dsai/models``，可用 ``DSAI_MODEL_DIR`` 覆盖）：:

    ~/.dsai/models/
    ├── bge-small-zh/
    │   ├── model.safetensors
    │   ├── config.json
    │   └── ...
    └── qwen2.5-0.5b/
        └── model.safetensors
"""

import hashlib
import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Callable

import urllib.request
from urllib.parse import urlsplit

# 默认模型目录（可用 DSAI_MODEL_DIR 覆盖）
DEFAULT_MODEL_DIR = Path(os.environ.get("DSAI_MODEL_DIR", str(Path.home() / ".dsai" / "models")))

# 镜像回退顺序（决策 #7：ModelScope → hf-mirror → HuggingFace）
MIRROR_ORDER = ["modelscope", "hf-mirror", "huggingface"]

# --------------------------------------------------------------------------
# 出站数据规则（模型下载是全系统唯二的联网动作之一，另一处是网页归档）
# --------------------------------------------------------------------------
#: 下载请求只带 **URL 与 User-Agent**，不带任何用户数据：没有 ref、没有条目
#: 统计、没有 DID、没有本机名、没有 Cookie、没有自定义头。镜像站与代理能看到的
#: 只有「某个 IP 在某个时刻取了哪个模型文件」——这是入站动作的固有元数据，
#: 不是内容泄露。``tests/test_model_egress.py`` 对请求头做逐项断言。
#:
#: UA 不带版本号：版本是可追踪指纹，排查问题不需要它（真实版本走 ``dsai --version``）。
USER_AGENT = "dsai-os"

#: 代理优先级：``DSAI_PROXY`` > 协议对应变量 > ``ALL_PROXY``。
#: **``DSAI_PROXY`` 设为空串表示显式直连**——「我不想走代理」和「我没配代理」
#: 是两件事，混成一个会让排查代理问题时无法排除环境变量干扰。
_PROXY_KEYS = {
    "http": ("HTTP_PROXY", "http_proxy"),
    "https": ("HTTPS_PROXY", "https_proxy"),
}

def proxy_for(url: str, env: Optional[dict] = None):
    """解析该 URL 该走哪个代理，返回 ``(proxy, explicit)``。

    ``explicit=True`` 表示用户用 ``DSAI_PROXY`` 明确表过态（含「设为空串 = 直连」），
    此时不再参考其余环境变量。``explicit=False`` 且 ``proxy is None`` 表示按系统
    默认行为走（urllib 自己会读 ``http_proxy`` 等，与本函数同一套变量）。
    """
    env = os.environ if env is None else env
    if "DSAI_PROXY" in env:
        return (env["DSAI_PROXY"].strip() or None), True
    scheme = urlsplit(url).scheme.lower()
    for key in _PROXY_KEYS.get(scheme, ()) + ("ALL_PROXY", "all_proxy"):
        value = env.get(key)
        if value and value.strip():
            return value.strip(), False
    return None, False


def build_opener(url: str):
    """按代理规则构造 opener。

    走代理意味着**代理方能看到你取了哪个模型文件**（域名 + 路径），但看不到
    任何用户数据——请求里本来就没有。这是要如实告知的取舍，不是零成本。
    """
    proxy, explicit = proxy_for(url)
    if proxy is None and not explicit:
        return urllib.request.build_opener()
    if proxy is None:
        # 显式直连：连环境变量里的代理也不读
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    )


# 离线包格式
PACKAGE_FORMAT = 1
MANIFEST_JSON = "MANIFEST.json"     # 机器读：结构 + 每文件 sha256
MANIFEST_SUMS = "MANIFEST.sha256"   # 人读 / sha256sum -c 读：`<hash>  <path>`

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

    @staticmethod
    def _sha256_of(path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 256), b""):
                h.update(chunk)
        return h.hexdigest()

    @classmethod
    def _file_ok(cls, path, spec: dict) -> bool:
        """文件是否「就是注册表要的那一份」：大小必查，声明了 sha256 也查。"""
        path = Path(path)
        if not path.is_file():
            return False
        if spec.get("size") is not None and path.stat().st_size != spec["size"]:
            return False
        declared = spec.get("sha256")
        if declared and cls._sha256_of(path) != declared:
            return False
        return True

    def status(self, name: str) -> dict:
        """返回某模型的文件就绪状态。"""
        spec = self._require(name)
        model_dir = self.base_dir / name
        present, missing = [], []
        for f in spec["files"]:
            path = model_dir / f["local"]
            (present if self._file_ok(path, f) else missing).append(f["local"])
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
            already = self._file_ok(dest, f)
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
                    self._fetch(url, dest, f["size"], f.get("sha256"),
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
               expected_sha: Optional[str] = None,
               progress: Optional[Callable[[int, int], None]] = None) -> None:
        """下载单个文件，流式写盘，完成后核对大小（及声明的 sha256）。

        网络异常、HTTP 错误、大小或哈希不符均抛异常（由上层切换下一镜像）。
        """
        # 请求头只有 UA。不要在这里加任何自定义头——每加一个都可能是指纹，
        # 也可能被镜像站当作"客户端标识"记下来。见文件头的数据规则说明。
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with build_opener(url).open(req, timeout=60) as resp:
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
            if expected_sha and self._sha256_of(tmp) != expected_sha:
                tmp.unlink(missing_ok=True)
                raise IOError(f"sha256 mismatch for {dest.name}")

            tmp.replace(dest)

    # ---- 离线包：导出 / 导入（不出站，不过闸门） ----

    def export_package(self, names: List[str], out_path,
                       overwrite: bool = False) -> dict:
        """把已就绪模型打成离线包（``.zip`` 或目录）。

        包里两份清单：``MANIFEST.json``（机器读，含每个文件的 sha256 与大小）
        与 ``MANIFEST.sha256``（``sha256sum -c`` 可直接复核）。包只含权重，
        不含任何用户数据，因此这一步**不是出站动作**，不经过 ``EgressGate``。

        未就绪模型直接拒绝：打一个缺文件的包，接收方导入后仍然是缺的，
        与其让它「导入成功但用不了」，不如在源头说清楚缺哪几个文件。
        """
        out = Path(out_path)
        models: Dict[str, dict] = {}
        entries: List[dict] = []

        for name in names:
            spec = self._require(name)
            st = self.status(name)
            if not st["ready"]:
                raise ValueError(
                    f"模型 {name} 未就绪，缺少: {', '.join(st['missing'])}"
                    f"（先在有网机器上 model update 或导入其他包）"
                )
            files = []
            for f in spec["files"]:
                src = self.base_dir / name / f["local"]
                rel = f"{name}/{f['local']}".replace("\\", "/")
                files.append({
                    "path": rel,
                    "size": src.stat().st_size,
                    "sha256": self._sha256_of(src),
                })
            models[name] = {
                "kind": spec["kind"],
                "description": spec["description"],
                "files": files,
            }
            for ent in files:
                entries.append({"src": self.base_dir / ent["path"], **ent})

        manifest = {
            "format": PACKAGE_FORMAT,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "models": models,
        }
        sums = "".join(
            f"{e['sha256']}  {e['path']}\n"
            for e in sorted(entries, key=lambda d: d["path"])
        )

        as_zip = out.suffix.lower() == ".zip" or (
            out.exists() and out.is_file() and zipfile.is_zipfile(out)
        )
        if as_zip:
            if out.exists() and not overwrite:
                raise FileExistsError(f"目标已存在: {out}（加 --force 覆盖）")
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(out.suffix + ".part")
            # 权重本身已压缩，deflate 只是白烧 CPU：ZIP_STORED
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zf:
                zf.writestr(MANIFEST_JSON, json.dumps(manifest, indent=2,
                                                      ensure_ascii=False))
                zf.writestr(MANIFEST_SUMS, sums)
                for e in entries:
                    zf.write(e["src"], e["path"])
            tmp.replace(out)
        else:
            if out.exists() and any(out.iterdir()) and not overwrite:
                raise FileExistsError(f"目标目录非空: {out}（加 --force 覆盖）")
            out.mkdir(parents=True, exist_ok=True)
            (out / MANIFEST_JSON).write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
            (out / MANIFEST_SUMS).write_text(sums, encoding="utf-8")
            for e in entries:
                dest = out / e["path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(e["src"], dest)

        return {
            "out": str(out),
            "kind": "zip" if as_zip else "dir",
            "models": {n: {"files": len(m["files"]),
                           "bytes": sum(f["size"] for f in m["files"])}
                       for n, m in models.items()},
            "total_bytes": sum(e["size"] for e in entries),
        }

    def import_package(self, src, force: bool = False) -> dict:
        """导入离线包（``.zip`` 或目录）到模型目录。

        两步走：先把清单里的每个文件读进临时文件并核对 sha256，**全部通过
        才**落到正式路径。半途失败只会留下 ``.import`` 临时文件，不会把
        模型目录改成半新半旧——那是最难排查的状态。
        """
        src = Path(src)
        if not src.exists():
            raise FileNotFoundError(f"离线包不存在: {src}")

        zf = zipfile.ZipFile(src) if src.is_file() else None
        try:
            manifest = self._read_package_manifest(src, zf)
            if manifest.get("format") != PACKAGE_FORMAT:
                raise ValueError(
                    f"离线包格式不认识: {manifest.get('format')!r}"
                    f"（本版支持 {PACKAGE_FORMAT}）"
                )

            report = {"models": {}, "written": [], "skipped": [],
                      "unknown": [], "source": str(src)}
            staged: List[tuple] = []
            try:
                for name, minfo in sorted(manifest.get("models", {}).items()):
                    if name not in MODEL_REGISTRY:
                        # 前向兼容：新版本模型在旧版二进制里导得进来但用不上，
                        # 说清楚，不把它当成损坏包拒绝
                        report["unknown"].append(name)
                    for fmeta in minfo.get("files", []):
                        rel = self._safe_rel(fmeta["path"])
                        dest = self.base_dir / rel
                        want = fmeta["sha256"]
                        if not force and dest.is_file() and self._sha256_of(dest) == want:
                            report["skipped"].append(rel)
                            continue
                        tmp = dest.with_suffix(dest.suffix + ".import")
                        size, digest = self._copy_and_hash(src, zf, rel, tmp)
                        if digest != want:
                            tmp.unlink(missing_ok=True)
                            raise ValueError(
                                f"校验失败: {rel}（清单 {want[:12]}… / 实际 "
                                f"{digest[:12]}…）——包在传输中损坏或被改动"
                            )
                        if fmeta.get("size") is not None and size != fmeta["size"]:
                            tmp.unlink(missing_ok=True)
                            raise ValueError(
                                f"大小不符: {rel}（清单 {fmeta['size']} / 实际 {size}）"
                            )
                        staged.append((tmp, dest))
            except Exception:
                for tmp, _ in staged:
                    Path(tmp).unlink(missing_ok=True)
                raise

            for tmp, dest in staged:
                dest.parent.mkdir(parents=True, exist_ok=True)
                Path(tmp).replace(dest)
                report["written"].append(
                    Path(dest).relative_to(self.base_dir).as_posix())

            for name in manifest.get("models", {}):
                if name in MODEL_REGISTRY:
                    st = self.status(name)
                    report["models"][name] = {
                        "ready": st["ready"], "missing": st["missing"],
                    }
            return report
        finally:
            if zf is not None:
                zf.close()

    @staticmethod
    def _read_package_manifest(src: Path, zf) -> dict:
        if zf is not None:
            try:
                raw = zf.read(MANIFEST_JSON)
            except KeyError:
                raise ValueError(
                    f"包里没有 {MANIFEST_JSON}——不是本工具生成的离线包"
                )
        else:
            path = src / MANIFEST_JSON
            if not path.is_file():
                raise ValueError(f"目录里没有 {MANIFEST_JSON}: {src}")
            raw = path.read_bytes()
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError(f"{MANIFEST_JSON} 解析失败: {e}")

    @staticmethod
    def _safe_rel(rel: str) -> str:
        """包内路径安全检查：拒绝绝对路径与 ``..`` 穿越。

        只允许「相对、正斜杠、无空段、无上跳」的路径。这是离线包唯一的
        攻击面——一个被替换过的 zip 若能让文件写到模型目录之外，导入就
        变成了任意写。
        """
        if not rel or not isinstance(rel, str):
            raise ValueError(f"非法包内路径: {rel!r}")
        norm = rel.replace("\\", "/")
        if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
            raise ValueError(f"包内路径不得为绝对路径: {rel}")
        parts = norm.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise ValueError(f"包内路径含非法段: {rel}")
        return norm

    @classmethod
    def _copy_and_hash(cls, src: Path, zf, rel: str, tmp: Path) -> tuple:
        """把包里的一个成员写到临时文件，返回 ``(字节数, sha256)``。"""
        tmp.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        size = 0
        opener = (zf.open(rel) if zf is not None else open(src / rel, "rb"))
        try:
            with open(tmp, "wb") as out:
                while True:
                    chunk = opener.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
                    size += len(chunk)
        finally:
            opener.close()
        return size, h.hexdigest()

    # ---- 内部 ----

    def _require(self, name: str) -> dict:
        if name not in MODEL_REGISTRY:
            raise KeyError(
                f"unknown model: {name!r} (available: {sorted(MODEL_REGISTRY)})"
            )
        return MODEL_REGISTRY[name]
