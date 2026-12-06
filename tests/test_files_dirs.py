#!/usr/bin/env python3
"""M2 文件与目录层测试（F2 元数据三列 / F3 虚拟目录 / F4 批量导入）。

分两层：

1. **纯函数与 core 层**（快）：路径规范化、三列迁移、目录方法。
   这些不需要进程，直接断言返回值。
2. **真实子进程端到端**（慢）：``import`` → ``ls`` → ``mv`` → ``export --tree``
   → ``get --out``。为什么必须起进程：导出往返是否真的把文件按原样写回磁盘、
   ``--json`` 有没有被报告文本污染，只有真跑才测得出来。
"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from dsai.core import vpath
from dsai.core.vault import DataVault

REPO = Path(__file__).resolve().parent.parent
ENTRY = REPO / "dsai.py"
PASSWORD = "m2-files-pass-123"


# ---------------------------------------------------------------- vpath 纯函数

def test_normalize_accepts_relaxed_input():
    assert vpath.normalize("") == "/"
    assert vpath.normalize(".") == "/"
    assert vpath.normalize("/") == "/"
    assert vpath.normalize("a/b") == "/a/b"
    assert vpath.normalize("/a/b/") == "/a/b"
    assert vpath.normalize("//a//b//") == "/a/b"
    assert vpath.normalize("a\\b") == "/a/b", "Windows 分隔符必须归一"


def test_normalize_rejects_traversal():
    with pytest.raises(vpath.PathError):
        vpath.normalize("/a/../etc/passwd")
    with pytest.raises(vpath.PathError):
        vpath.normalize("../")
    with pytest.raises(vpath.PathError):
        vpath.normalize("/a/\x00b")


def test_normalize_rejects_too_deep():
    deep = "/" + "/".join("d" for _ in range(vpath.MAX_DEPTH + 1))
    with pytest.raises(vpath.PathError):
        vpath.normalize(deep)


def test_ancestors_includes_root_and_self():
    assert vpath.ancestors("/a/b") == ["/", "/a", "/a/b"]
    assert vpath.ancestors("/") == ["/"]


def test_rebase_rewrites_prefix():
    assert vpath.rebase("/a/b/c", "/a/b", "/x") == "/x/c"
    assert vpath.rebase("/a/b", "/a/b", "/x") == "/x"
    assert vpath.rebase("/a/b/c", "/", "/x") == "/x/a/b/c"


def test_safe_segment_strips_dangerous_chars():
    assert vpath.safe_segment("a:b*c?.md") == "abc.md"
    assert vpath.safe_segment("..") == "_", "纯点段不能留下"
    assert vpath.safe_segment("CON.txt") == "_CON.txt", "Windows 保留名要避开"
    assert vpath.safe_segment("") == "_"


# ---------------------------------------------------------------- 三列与迁移

@pytest.fixture
def key():
    return b"k" * 32


def test_new_item_has_all_three_columns(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    ref = vault.put("note", b"hello", name="a.md", mime="text/markdown",
                    path="/work/docs")

    meta = vault.get_meta(ref)
    assert meta["name"] == "a.md"
    assert meta["mime"] == "text/markdown"
    assert meta["path"] == "/work/docs"

    row = next(vault.query())
    assert row["name"] == "a.md" and row["mime"] == "text/markdown"
    assert row["path"] == "/work/docs"


def test_put_without_metadata_falls_back(tmp_path, key):
    """不传三列时不能留空：path 落根，mime 落通用二进制。"""
    vault = DataVault(tmp_path / "v", key)
    ref = vault.put("note", b"hello")
    meta = vault.get_meta(ref)
    assert meta["path"] == "/"
    assert meta["mime"] == "application/octet-stream"
    assert meta["name"] == "", "没有原名就是空，不编造"


def test_put_registers_ancestor_dirs(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    vault.put("note", b"x", name="a.md", path="/a/b/c")
    assert {"/", "/a", "/a/b", "/a/b/c"} <= set(vault.list_dirs())


def test_legacy_db_migrates_three_columns(tmp_path, key):
    """旧库（无 name/mime/path）打开后必须自动补列，且旧条目能正常读取。"""
    data_dir = tmp_path / "v"
    vault = DataVault(data_dir, key)
    ref = vault.put("note", b"legacy payload", name="old.md", path="/old")

    # 把 items 表退回成 v0.5 的形态（三列不存在）
    conn = sqlite3.connect(str(data_dir / ".meta" / "index.db"))
    conn.execute("ALTER TABLE items RENAME TO items_new")
    conn.execute("""
        CREATE TABLE items (
            ref TEXT PRIMARY KEY, schema TEXT, size INTEGER, classification TEXT,
            created TEXT, tags TEXT, summary TEXT, fingerprint TEXT, pii TEXT,
            access_count INTEGER DEFAULT 0, last_access TEXT
        )
    """)
    conn.execute("""
        INSERT INTO items (ref, schema, size, classification, created, tags,
                           summary, fingerprint, pii, access_count, last_access)
        SELECT ref, schema, size, classification, created, tags, summary,
               fingerprint, pii, access_count, last_access FROM items_new
    """)
    conn.execute("DROP TABLE items_new")
    conn.commit()
    conn.close()

    reopened = DataVault(data_dir, key)
    meta = reopened.get_meta(ref)
    assert meta is not None
    assert meta["path"] == "/", "旧条目回填根目录"
    assert meta["mime"] == "application/octet-stream"
    assert meta["name"] == ""
    assert reopened.get(ref) == b"legacy payload", "补列不能影响内容读取"


def test_migration_is_idempotent(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    vault.put("note", b"x", name="a.md", path="/p")
    for _ in range(2):
        DataVault(tmp_path / "v", key)  # 反复打开不应报错
    assert vault.get_meta(next(vault.query())["ref"])["path"] == "/p"


# ---------------------------------------------------------------- 目录方法

def test_list_dir_separates_dirs_and_items(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    vault.put("note", b"1", name="root.md", path="/")
    vault.put("note", b"2", name="a.md", path="/work")
    vault.put("note", b"3", name="b.md", path="/work/deep")

    root = vault.list_dir("/")
    assert [d["path"] for d in root["dirs"]] == ["/work"]
    assert root["item_count"] == 1
    assert root["items"][0]["name"] == "root.md"

    work = vault.list_dir("/work")
    assert [d["name"] for d in work["dirs"]] == ["deep"]
    assert work["dirs"][0]["item_count"] == 1, "子目录数应含整棵子树"
    assert work["item_count"] == 1


def test_list_dir_shows_entries_without_dirs_row(tmp_path, key):
    """``dirs`` 表被清过也不能漏条目——目录集合是两处并集。"""
    vault = DataVault(tmp_path / "v", key)
    vault.put("note", b"1", name="a.md", path="/only")
    conn = sqlite3.connect(str(vault.db_path))
    conn.execute("DELETE FROM dirs WHERE path != '/'")
    conn.commit()
    conn.close()
    assert [d["path"] for d in vault.list_dir("/")["dirs"]] == ["/only"]


def test_ensure_dir_returns_created_only_once(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    first = vault.ensure_dir("/a/b/c")
    assert first == ["/a", "/a/b", "/a/b/c"]
    assert vault.ensure_dir("/a/b/c") == [], "重复创建不得再报新建"


def test_move_path_moves_whole_subtree(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    ref = vault.put("note", b"1", name="a.md", path="/work/docs")
    vault.put("note", b"2", name="b.md", path="/work/docs/deep")

    result = vault.move_path("/work/docs", "/archive/docs")
    assert result["items"] == 2
    assert vault.get_meta(ref)["path"] == "/archive/docs"
    assert vault.list_dir("/archive/docs")["dirs"][0]["name"] == "deep"
    assert vault.list_dir("/work/docs")["items"] == []


def test_move_path_refuses_own_subtree(tmp_path, key):
    vault = DataVault(tmp_path / "v", key)
    vault.ensure_dir("/a/b")
    with pytest.raises(ValueError):
        vault.move_path("/a", "/a/b")
    with pytest.raises(ValueError):
        vault.move_path("/", "/x")


# ---------------------------------------------------------------- 端到端（子进程）

def _env(home: Path):
    env = {k: v for k, v in os.environ.items() if k != "DSAI_PASSWORD"}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    env["DSAI_PASSWORD"] = PASSWORD
    return env


def run_cli(args, home, timeout=180):
    return subprocess.run(
        [sys.executable, str(ENTRY), *args],
        cwd=str(REPO), env=_env(home),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )


def run_json(args, home, expect=0):
    p = run_cli(["--json", *args], home)
    text = p.stdout.strip()
    assert text, f"stdout 为空（stderr: {p.stderr[-600:]}）"
    doc = json.loads(text)
    assert p.returncode == expect, f"退出码 {p.returncode} != {expect}: {doc}"
    return doc


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    h = tmp_path_factory.mktemp("dsai-m2")
    run_json(["stats"], h)
    return h


@pytest.fixture(scope="module")
def source_tree(tmp_path_factory):
    root = tmp_path_factory.mktemp("m2-source") / "src"
    (root / "notes" / "deep").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".git" / "config.md").write_text("noise", encoding="utf-8")

    for i in range(6):
        folder = root / "notes" / ("deep" if i % 2 else "")
        (folder / f"n{i}.md").write_text(
            f"# 标题 {i}\n联系 1380013800{i}\n", encoding="utf-8"
        )
    (root / "table.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (root / "data.json").write_text('{"k": 1}', encoding="utf-8")
    (root / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    (root / "fake.md").write_bytes(b"\xff\xfe\x00bin")
    return root


def test_import_end_to_end(home, source_tree):
    doc = run_json(["import", str(source_tree), "--into", "/in", "--yes"], home)
    data = doc["data"]
    # notes 6 + csv 1 + json 1 = 8；png、fake.md 跳过；.git 整目录不扫
    assert data["imported"] == 8, data
    assert data["skipped"] == 2
    assert data["scanned"] == 10
    assert data["imported"] + data["skipped"] == data["scanned"]


def test_import_is_idempotent(home, source_tree):
    data = run_json(["import", str(source_tree), "--into", "/in", "--yes"], home)["data"]
    assert data["imported"] == 0, "二次导入必须新增 0"
    assert data["duplicate"] == 8


def test_import_refuses_without_yes(home, tmp_path):
    """非交互下不给 --yes 必须明确失败，而不是静默跳过确认。

    用独立源目录：已导入过的源会走「没有新文件」提前返回，测不到确认逻辑。
    """
    src = tmp_path / "fresh"
    src.mkdir()
    (src / "only.md").write_text("# 新文件\n", encoding="utf-8")

    doc = run_json(["import", str(src), "--into", "/zzz"], home, expect=2)
    assert doc["ok"] is False
    assert doc["error"]["code"] == "E_USAGE"
    # 拒绝后不能留下任何痕迹
    assert run_json(["ls", "/zzz"], home)["data"]["count"] == 0


def test_ls_shows_directory_view(home):
    view = run_json(["ls", "/in"], home)["data"]
    assert view["path"] == "/in"
    assert view["count"] == 2, "csv + json 在 /in 根下"
    assert [d["name"] for d in view["dirs"]] == ["notes"]
    assert view["dirs"][0]["item_count"] == 6


def test_every_item_has_metadata(home):
    items = run_json(["ls", "/in/notes"], home)["data"]["items"]
    assert items, "notes 下应有条目"
    for item in items:
        assert item["name"].endswith(".md")
        assert item["mime"] == "text/markdown"
        assert item["path"].startswith("/in")


def test_export_tree_round_trip(home, source_tree, tmp_path):
    out = tmp_path / "restored"
    data = run_json(["export", "--tree", str(out)], home)["data"]
    assert data["exported"] == 8
    assert data["tree"] is True

    # 目录结构必须与导入前的源目录一致
    assert (out / "in" / "notes" / "deep" / "n1.md").is_file()
    assert (out / "in" / "notes" / "n0.md").is_file()
    assert (out / "in" / "table.csv").is_file()
    assert not (out / "in" / "pic.png").exists(), "不支持的类型不该凭空出现"

    # 字节级一致：导出不是「差不多」，是能拿回原文件
    for name in ["n0.md", "n2.md", "n4.md"]:
        assert (out / "in" / "notes" / name).read_bytes() == \
               (source_tree / "notes" / name).read_bytes()


def test_export_flat_keeps_old_behaviour(home, tmp_path):
    out = tmp_path / "flat"
    data = run_json(["export", "--flat", str(out)], home)["data"]
    assert data["tree"] is False
    assert data["exported"] == 8
    flat_files = list(out.rglob("*"))
    assert all(p.is_file() for p in flat_files if p.exists())
    assert not (out / "in").is_dir(), "平铺不该产生目录层级"


def test_mkdir_and_mv(home):
    run_json(["mkdir", "/lib/2026"], home)
    moved = run_json(["mv", "/in/notes", "/lib/2026"], home)["data"]
    assert moved["items"] == 6

    view = run_json(["ls", "/lib/2026/notes"], home)["data"]
    assert view["count"] == 3, "notes 直属 3 条，deep 下 3 条"
    assert [d["name"] for d in view["dirs"]] == ["deep"]
    assert view["dirs"][0]["item_count"] == 3


def test_mv_absent_target_means_rename(home):
    """目标不存在时目标就是新路径——跟 shell 的 mv 一致，不是「搬进同名子目录」。

    这一条曾经出错：`mv /demo /archive/demo` 得到 `/archive/demo/demo`，
    等于凭空多一层。用户说「移成 /archive/demo」就是改名 + 移动一步完成。
    """
    run_json(["mkdir", "/rename/src"], home)
    run_json(["mv", "/rename/src", "/rename/dst"], home)

    paths = {r["path"] for r in run_json(["paths"], home)["data"]["dirs"]}
    assert "/rename/dst" in paths
    assert "/rename/src" not in paths, "源目录必须消失，不能留下空壳"


def test_mv_existing_target_moves_inside(home):
    """目标已存在 → 搬进去保持原名（这才是 mv 的另一半语义）。"""
    run_json(["mkdir", "/hold"], home)
    run_json(["mkdir", "/hold/parent/child"], home)
    run_json(["mv", "/hold/parent/child", "/hold"], home)

    paths = {r["path"] for r in run_json(["paths"], home)["data"]["dirs"]}
    assert "/hold/child" in paths
    assert "/hold/parent/child" not in paths


def test_get_out_restores_original_name(home, tmp_path):
    items = run_json(["ls", "/lib/2026/notes"], home)["data"]["items"]
    ref = items[0]["ref"]
    out = tmp_path / "single"
    out.mkdir()

    data = run_json(["get", ref, "--out", str(out)], home)["data"]
    written = Path(data["path"])
    assert written.parent == out
    assert written.name == items[0]["name"], "必须恢复原名与扩展名"
    assert written.stat().st_size == data["size"]
    assert written.suffix == ".md", "扩展名不能丢成 .bin"


def test_paths_lists_tree(home):
    rows = run_json(["paths"], home)["data"]["dirs"]
    paths = {r["path"] for r in rows}
    assert "/lib/2026/notes" in paths
    assert "/" in paths


def test_ls_unknown_target_fails_cleanly(home):
    doc = run_json(["ls", "/no/such/dir"], home)
    # 目录不存在返回空结构而不是异常——列出空目录是合法操作
    assert doc["ok"] is True
    assert doc["data"]["count"] == 0

    doc = run_json(["ls", "nosuchtype"], home, expect=3)
    assert doc["ok"] is False
    assert doc["error"]["code"] == "E_NOT_FOUND"
