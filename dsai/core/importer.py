#!/usr/bin/env python3
"""DSAI-OS 批量导入 — 递归扫描、内容指纹去重、可解释报告

设计约束（路线图 §3.2）：

- **幂等**：同一目录重复导入，新增数为 0。靠内容指纹（HMAC-SHA256(master_key,
  明文)）判定，不靠路径、不靠 ``ref``（``ref`` 每次加密 nonce 不同）。
- **不静默丢弃**：不支持的类型、读不了的文件、非文本文件都进报告，逐类计数。
- **默认先看后做**：``plan()`` 产出计划，CLI 打印后要求确认；``run()`` 才写库。
- **零外部依赖**：PDF 没有解析器就明说「未内置解析器」，不引入 pypdf——单文件
  分发是硬约束（引入即破坏 14MB 单二进制）。
"""

import os
import time
from pathlib import Path
from typing import Optional

from dsai.core import vpath

#: 单文件上限，与 ``UDI._validate`` 保持一致（超了直接拒，别等入库才报错）
MAX_FILE_BYTES = 100 * 1024 * 1024

#: 探测敏感信息/分类/摘要时最多看多少字节。全文扫 1GB 文件不现实，
#: 而 PII 集中在文档前部是常见情形。
PROBE_BYTES = 100 * 1024

#: 递归时默认跳过的目录。``import ~`` 扫到 .git / node_modules 会产生几千条
#: 垃圾条目，首次体验直接毁掉。要导入它们就 ``--include-hidden``。
NOISE_DIRS = {
    ".git", ".hg", ".svn", ".bzr",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".venv", "venv", "env", ".tox",
    ".idea", ".vscode",
    "build", "dist", "target", ".next", ".cache",
}

#: 扩展名 → schema。同族扩展归一类，避免「.markdown 不算笔记」这种荒谬。
_SCHEMA_BY_EXT = {
    ".md": "note", ".markdown": "note", ".txt": "note", ".text": "note",
    ".rst": "note", ".log": "note", ".org": "note",
    ".csv": "table", ".tsv": "table",
    ".json": "json", ".jsonl": "json", ".ndjson": "json",
    ".pdf": "doc",
}

#: 显式 MIME 表优先于 ``mimetypes``：后者在 Windows 上读注册表，同一文件
#: 在不同机器上可能给出不同结果，导出选择打开方式时会不一致。
_MIME_BY_EXT = {
    ".md": "text/markdown", ".markdown": "text/markdown",
    ".txt": "text/plain", ".text": "text/plain", ".log": "text/plain",
    ".rst": "text/x-rst", ".org": "text/org",
    ".csv": "text/csv", ".tsv": "text/tab-separated-values",
    ".json": "application/json", ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".pdf": "application/pdf",
}


def infer_schema(name: str) -> Optional[str]:
    """按扩展名推断 schema；``None`` 表示不支持（调用方计入跳过）。"""
    return _SCHEMA_BY_EXT.get(Path(name).suffix.lower())


def infer_mime(name: str) -> str:
    """推断内容类型；未知一律通用二进制，不猜。"""
    ext = Path(name).suffix.lower()
    if ext in _MIME_BY_EXT:
        return _MIME_BY_EXT[ext]
    import mimetypes
    guessed = mimetypes.guess_type(name)[0]
    return guessed or "application/octet-stream"


def is_noise_dir(path: Path, include_hidden: bool) -> bool:
    name = path.name
    if name in NOISE_DIRS:
        return True
    return not include_hidden and name.startswith(".")


def iter_files(root: Path, include_hidden: bool = False):
    """遍历待导入文件，返回 ``(files, skipped_dirs)``。

    符号链接目录不跟随——否则一个指向上级的软链就能把整台机器拖进来。
    """
    files = []
    skipped_dirs = []

    if root.is_file():
        return [root], skipped_dirs

    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        kept = []
        for d in sorted(dirnames):
            full = current / d
            if full.is_symlink():
                skipped_dirs.append((str(full), "符号链接目录（不跟随）"))
                continue
            if is_noise_dir(full, include_hidden):
                skipped_dirs.append((str(full), "噪声/隐藏目录"))
                continue
            kept.append(d)
        dirnames[:] = kept
        for f in sorted(filenames):
            files.append(current / f)

    return files, skipped_dirs


class BulkImporter:
    """两阶段导入：``plan()`` 只读不动，``run()`` 才写库。"""

    def __init__(self, vault, udi, ai):
        self.vault = vault
        self.udi = udi
        self.ai = ai

    # ---------------------------------------------------------------- plan
    def plan(self, root, into: str = "/", keep_tree: bool = True,
             include_hidden: bool = False) -> dict:
        """扫描并分类，不写任何数据。

        返回的计划里每一项都带 ``action``：

        - ``import``：待入库
        - ``duplicate``：内容已存在（库内或本批更早的文件）
        - ``skipped``：不支持/读不了/非文本/超大，``reason`` 说明原因
        """
        root_path = Path(root).expanduser()
        if not root_path.exists():
            raise FileNotFoundError(f"路径不存在: {root_path}")

        base_dir = vpath.normalize(into)
        files, skipped_dirs = iter_files(root_path, include_hidden)

        items = []
        seen_fingerprints = {}
        pii_hits = {}

        for src in files:
            entry = self._inspect(src, root_path, base_dir, keep_tree)

            if entry["action"] == "import":
                fingerprint = self.vault._content_fingerprint(entry["_payload"])
                entry["fingerprint"] = fingerprint

                existing = self.vault.find_by_fingerprint(fingerprint)
                if existing is not None:
                    entry.update(
                        action="duplicate",
                        reason="库内已存在",
                        existing_ref=existing["ref"],
                        existing_path=existing["path"],
                        existing_name=existing["name"],
                    )
                elif fingerprint in seen_fingerprints:
                    first = seen_fingerprints[fingerprint]
                    entry.update(
                        action="duplicate",
                        reason=f"本批重复（同 {first['name']}）",
                        existing_ref="",
                        existing_path=first["path"],
                        existing_name=first["name"],
                    )
                else:
                    seen_fingerprints[fingerprint] = entry
                    for pii_type in entry["pii"]:
                        pii_hits[pii_type] = pii_hits.get(pii_type, 0) + 1

            items.append(entry)

        return {
            "root": str(root_path),
            "into": base_dir,
            "keep_tree": keep_tree,
            "scanned": len(files),
            "skipped_dirs": skipped_dirs,
            "items": items,
            "counts": self._count(items),
            "pii_hits": pii_hits,
        }

    def _inspect(self, src: Path, root_path: Path, base_dir: str,
                 keep_tree: bool) -> dict:
        """看一个文件，判断该不该导入、导到哪、什么类型。"""
        name = src.name
        try:
            size = src.stat().st_size
        except OSError as exc:
            return self._skip(src, name, f"无法读取: {exc}")

        if src.is_symlink():
            return self._skip(src, name, "符号链接（不跟随）")
        if size > MAX_FILE_BYTES:
            return self._skip(src, name, f"超过 {MAX_FILE_BYTES // (1024 * 1024)} MB 上限")

        schema = infer_schema(name)
        if schema is None:
            ext = src.suffix.lower() or "(无扩展名)"
            return self._skip(src, name, f"不支持的类型 {ext}")

        # PDF：没有内置解析器，取不到文本就无法分类与摘要。与其塞一坨乱码，
        # 不如明说——用户仍可用 put 单文件原样存入。放在读文件之前，别白读。
        if schema == "doc":
            return self._skip(src, name, "未内置 PDF 解析器（可用 put 单文件原样存入）")

        try:
            payload = src.read_bytes()
        except OSError as exc:
            return self._skip(src, name, f"无法读取: {exc}")

        # 文本类必须真能解码：扩展名对了但内容是二进制，入库后搜索/摘要全是乱码
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return self._skip(src, name, "非 UTF-8 文本")

        if keep_tree and root_path.is_dir():
            rel_parent = src.parent.relative_to(root_path)
            directory = vpath.join(base_dir, str(rel_parent).replace("\\", "/"))
        else:
            directory = base_dir

        probe = text[:PROBE_BYTES]
        findings = self.ai.detect_sensitive(probe)
        pii_types = sorted({f["type"] for f in findings})
        scores = self.ai.classify(probe)
        classification = max(scores, key=scores.get) if scores else "personal"

        return {
            "src": str(src),
            "name": name,
            "path": directory,
            "size": size,
            "schema": schema,
            "mime": infer_mime(name),
            "action": "import",
            "reason": "",
            "classification": classification,
            "pii": pii_types,
            "pii_count": len(findings),
            "_payload": payload,
            "_text": probe,
        }

    @staticmethod
    def _skip(src: Path, name: str, reason: str) -> dict:
        return {
            "src": str(src),
            "name": name,
            "path": "/",
            "size": 0,
            "schema": "",
            "mime": "",
            "action": "skipped",
            "reason": reason,
            "classification": "",
            "pii": [],
            "pii_count": 0,
            "_payload": None,
            "_text": "",
        }

    @staticmethod
    def _count(items) -> dict:
        counts = {"import": 0, "duplicate": 0, "skipped": 0}
        for it in items:
            counts[it["action"]] = counts.get(it["action"], 0) + 1
        return counts

    # ----------------------------------------------------------------- run
    def run(self, plan: dict, progress=None) -> dict:
        """执行计划。``duplicate`` / ``skipped`` 一律不写库。

        ``progress(index, total, name)`` 可选，供 CLI 打进度点——1000 个文件
        静默跑十几秒，用户会以为卡死。
        """
        started = time.time()
        imported = []
        failed = []

        pending = [it for it in plan["items"] if it["action"] == "import"]
        for index, entry in enumerate(pending, 1):
            payload = entry.get("_payload")
            if payload is None:
                try:
                    payload = Path(entry["src"]).read_bytes()
                except OSError as exc:
                    failed.append({"src": entry["src"], "error": str(exc)})
                    continue
            try:
                packet = _packet(entry, payload, self.ai)
                ref = self.udi.create(packet)
            except Exception as exc:  # 单条失败不该中断整批
                failed.append({"src": entry["src"], "error": str(exc)})
                continue

            imported.append({
                "ref": ref,
                "name": entry["name"],
                "path": entry["path"],
                "size": entry["size"],
                "schema": entry["schema"],
            })
            if progress is not None:
                progress(index, len(pending), entry["name"])

        elapsed = time.time() - started
        return {
            "root": plan["root"],
            "imported": imported,
            "failed": failed,
            "counts": {
                "imported": len(imported),
                "duplicate": plan["counts"]["duplicate"],
                "skipped": plan["counts"]["skipped"],
                "failed": len(failed),
            },
            "scanned": plan["scanned"],
            "pii_hits": plan["pii_hits"],
            "elapsed": round(elapsed, 2),
            "rate": round(len(imported) / elapsed, 1) if elapsed > 0 else 0.0,
        }


def _packet(entry: dict, payload: bytes, ai):
    """把计划项转成 UDI 数据包。

    摘要与标签在这里现算：``plan`` 阶段不做，是为了让 dry-run 更快、也避免
    对最终不入库的条目白算一遍。
    """
    from dsai.core.udi import UDIPacket
    text = entry.get("_text") or ""
    tags = ai.suggest_tags(text) if text else []
    summary = ai.summarize(text) if text else ""
    return UDIPacket(
        schema=entry["schema"],
        payload=payload,
        classification=entry["classification"] or "personal",
        tags=tags,
        summary=summary,
        pii=entry["pii"],
        name=entry["name"],
        mime=entry["mime"],
        path=entry["path"],
    )
