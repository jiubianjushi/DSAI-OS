#!/usr/bin/env python3
"""F6 模型离线包（``model export`` / ``model import``）。

重点不是「能不能打包」，而是三件容易糊弄过去的事：

1. **校验真的挡得住**：包内文件被替换/截断必须拒绝，且拒绝时不得把模型
   目录改成半新半旧。
2. **路径真的不能穿越**：``../`` 与绝对路径在包里出现时一律拒收。
3. **不出站**：导入导出全程本地 IO，断网可完成（这里用「没有调用过
   urllib」间接证明：方法签名里根本没有网络参数）。

测试用临时注册表项（几十字节的假权重），不依赖真实权重下载。
"""
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import dsai.ai.model_store as ms
from dsai.ai.model_store import ModelStore

REPO = Path(__file__).resolve().parent.parent
ENTRY = REPO / "dsai.py"
PASSWORD = "model-pkg-test-771"


@pytest.fixture
def tiny(monkeypatch):
    """注册一个 test-tiny 模型：100 + 20 字节，带子目录。"""
    monkeypatch.setitem(ms.MODEL_REGISTRY, "test-tiny", {
        "kind": "embedding",
        "description": "测试用小模型",
        "files": [
            {"remote": "a.bin", "local": "a.bin", "size": 100},
            {"remote": "sub/b.json", "local": "sub/b.json", "size": 20},
        ],
        "mirrors": {"huggingface": "https://huggingface.co/x/y/resolve/main"},
    })
    return "test-tiny"


@pytest.fixture
def seeded(tmp_path, tiny):
    store = ModelStore(tmp_path / "models")
    base = store.base_dir / tiny
    (base / "sub").mkdir(parents=True)
    (base / "a.bin").write_bytes(b"x" * 100)
    (base / "sub" / "b.json").write_bytes(b"y" * 20)
    return store


class TestExport:

    def test_zip_has_both_manifests(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        r = seeded.export_package([tiny], out)
        assert r["kind"] == "zip" and r["total_bytes"] == 120
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        assert {"MANIFEST.json", "MANIFEST.sha256", f"{tiny}/a.bin",
                f"{tiny}/sub/b.json"} <= names

        manifest = json.loads(zipfile.ZipFile(out).read("MANIFEST.json"))
        assert manifest["format"] == ms.PACKAGE_FORMAT
        assert manifest["models"][tiny]["files"][0]["sha256"]

    def test_sums_file_is_sha256sum_compatible(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        seeded.export_package([tiny], out)
        text = zipfile.ZipFile(out).read("MANIFEST.sha256").decode()
        lines = [ln for ln in text.splitlines() if ln.strip()]
        assert len(lines) == 2
        for ln in lines:
            digest, path = ln.split("  ", 1)
            assert len(digest) == 64 and "/" in path

    def test_refuses_not_ready_model(self, tmp_path, tiny):
        store = ModelStore(tmp_path / "m")
        with pytest.raises(ValueError, match="未就绪"):
            store.export_package([tiny], tmp_path / "pkg.zip")

    def test_refuses_overwrite_without_force(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        seeded.export_package([tiny], out)
        with pytest.raises(FileExistsError):
            seeded.export_package([tiny], out)
        seeded.export_package([tiny], out, overwrite=True)   # --force 才行

    def test_dir_package(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkgdir"
        r = seeded.export_package([tiny], out)
        assert r["kind"] == "dir"
        assert (out / "MANIFEST.json").is_file()
        assert (out / tiny / "sub" / "b.json").read_bytes() == b"y" * 20


class TestImport:

    def test_zip_roundtrip(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        seeded.export_package([tiny], out)
        other = ModelStore(tmp_path / "other")
        r = other.import_package(out)
        assert other.status(tiny)["ready"] is True
        assert r["models"][tiny]["ready"] is True
        assert (other.base_dir / tiny / "sub" / "b.json").read_bytes() == b"y" * 20

    def test_dir_roundtrip(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkgdir"
        seeded.export_package([tiny], out)
        other = ModelStore(tmp_path / "other")
        other.import_package(out)
        assert other.status(tiny)["ready"] is True

    def test_second_import_skips_identical_files(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        seeded.export_package([tiny], out)
        other = ModelStore(tmp_path / "other")
        other.import_package(out)
        r = other.import_package(out)
        assert r["written"] == [] and len(r["skipped"]) == 2

    def test_tampered_member_rejected_before_any_write(self, seeded, tmp_path, tiny):
        out = tmp_path / "pkg.zip"
        seeded.export_package([tiny], out)
        bad = tmp_path / "bad.zip"
        shutil.copy(out, bad)
        with zipfile.ZipFile(bad, "a") as zf:      # 追加同名成员 = 覆盖内容
            zf.writestr(f"{tiny}/a.bin", b"z" * 100)

        other = ModelStore(tmp_path / "other")
        with pytest.raises(ValueError, match="校验失败"):
            other.import_package(bad)
        # 两步走：校验没过，正式路径一个文件都不该出现
        leftovers = [p for p in other.base_dir.rglob("*") if p.is_file()]
        assert leftovers == []

    def test_missing_manifest_rejected(self, tmp_path):
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("x/y.bin", b"1")
        with pytest.raises(ValueError, match="MANIFEST.json"):
            ModelStore(tmp_path / "m").import_package(bad)

    def test_path_traversal_rejected(self, tmp_path):
        bad = tmp_path / "evil.zip"
        payload = (b"1" * 4)
        manifest = {"format": ms.PACKAGE_FORMAT, "models": {"evil": {"files": [
            {"path": "../escape.txt", "size": 4,
             "sha256": __import__("hashlib").sha256(payload).hexdigest()},
        ]}}}
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("MANIFEST.json", json.dumps(manifest))
            zf.writestr("../escape.txt", payload)
        with pytest.raises(ValueError, match="非法"):
            ModelStore(tmp_path / "m").import_package(bad)
        assert not (tmp_path / "escape.txt").exists()

    def test_missing_source(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            ModelStore(tmp_path / "m").import_package(tmp_path / "nope.zip")

    def test_unknown_model_is_imported_but_flagged(self, tmp_path):
        """新版本模型在旧二进制里：导得进来、用不上，要说清楚而不是拒收。"""
        payload = b"1" * 8
        digest = __import__("hashlib").sha256(payload).hexdigest()
        pkg = tmp_path / "future.zip"
        manifest = {"format": ms.PACKAGE_FORMAT, "models": {
            "future-model": {"files": [
                {"path": "future-model/w.bin", "size": 8, "sha256": digest},
            ]}}}
        with zipfile.ZipFile(pkg, "w") as zf:
            zf.writestr("MANIFEST.json", json.dumps(manifest))
            zf.writestr("future-model/w.bin", payload)
        other = ModelStore(tmp_path / "other")
        r = other.import_package(pkg)
        assert r["unknown"] == ["future-model"]
        assert (other.base_dir / "future-model" / "w.bin").read_bytes() == payload


class TestOnlineVerify:
    """注册表声明 sha256 时，本地文件与下载都必须对上（现在只校验 size）。"""

    def test_declared_sha256_enforced(self, tmp_path, monkeypatch):
        monkeypatch.setitem(ms.MODEL_REGISTRY, "sha-model", {
            "kind": "embedding", "description": "x",
            "files": [{"remote": "w.bin", "local": "w.bin", "size": 3,
                       "sha256": "0" * 64}],
            "mirrors": {"huggingface": "https://huggingface.co/x/y/resolve/main"},
        })
        store = ModelStore(tmp_path / "m")
        p = store.base_dir / "sha-model" / "w.bin"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"abc")          # 大小对、哈希不对
        assert store.status("sha-model")["ready"] is False


# ----------------------------------------------------------------------
# CLI 层：退出码与 JSON
# ----------------------------------------------------------------------
def _cli_env(home, model_dir):
    env = {k: v for k, v in os.environ.items() if k != "DSAI_PASSWORD"}
    env.update({
        "HOME": str(home), "USERPROFILE": str(home),
        "DSAI_MODEL_DIR": str(model_dir), "DSAI_PASSWORD": PASSWORD,
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def _run(args, home, model_dir):
    return subprocess.run([sys.executable, str(ENTRY), *args],
                          cwd=str(REPO), env=_cli_env(home, model_dir),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)


@pytest.fixture
def cli_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    p = _run(["--json", "stats"], home, tmp_path / "models")
    assert p.returncode == 0, p.stderr[-600:]
    return home


class TestImportCli:

    def _future_pkg(self, path):
        payload = b"abc"
        digest = __import__("hashlib").sha256(payload).hexdigest()
        manifest = {"format": ms.PACKAGE_FORMAT, "models": {
            "future-model": {"files": [
                {"path": "future-model/w.bin", "size": 3, "sha256": digest},
            ]}}}
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("MANIFEST.json", json.dumps(manifest))
            zf.writestr("future-model/w.bin", payload)

    def test_import_success_exit_zero(self, cli_home, tmp_path):
        pkg = tmp_path / "future.zip"
        self._future_pkg(pkg)
        model_dir = tmp_path / "models"
        p = _run(["--json", "model", "import", str(pkg)], cli_home, model_dir)
        assert p.returncode == 0, p.stdout[-800:]
        doc = json.loads(p.stdout)
        assert doc["ok"] is True
        assert doc["data"]["written"] == ["future-model/w.bin"]
        assert (model_dir / "future-model" / "w.bin").read_bytes() == b"abc"

    def test_missing_package_exit_3(self, cli_home, tmp_path):
        p = _run(["--json", "model", "import", str(tmp_path / "nope.zip")],
                 cli_home, tmp_path / "models")
        assert p.returncode == 3
        assert json.loads(p.stdout)["error"]["code"] == "E_NOT_FOUND"

    def test_corrupt_package_exit_1(self, cli_home, tmp_path):
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("junk.txt", b"x")
        p = _run(["--json", "model", "import", str(bad)], cli_home,
                 tmp_path / "models")
        assert p.returncode == 1
        assert "离线包不可用" in json.loads(p.stdout)["error"]["message"]

    def test_export_unknown_model_exit_3(self, cli_home, tmp_path):
        p = _run(["--json", "model", "export", "no-such-model",
                  "--out", str(tmp_path / "x.zip")], cli_home, tmp_path / "models")
        assert p.returncode == 3

    def test_export_not_ready_exit_1(self, cli_home, tmp_path):
        p = _run(["--json", "model", "export", "bge-small-zh",
                  "--out", str(tmp_path / "x.zip")], cli_home, tmp_path / "models")
        assert p.returncode == 1
        assert "未就绪" in json.loads(p.stdout)["error"]["message"]
