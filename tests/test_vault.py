"""DSAI-OS 成长期 — 数据保险箱测试"""

import pytest

from dsai.core.vault import DataVault


@pytest.fixture
def vault(tmp_path):
    """初始化一个可用保险箱实例"""
    return DataVault(tmp_path, b"0" * 32)


def test_put_and_get_roundtrip(vault):
    """写入后能原样读取"""
    ref = vault.put("note", b"hello sovereign data")
    assert vault.get(ref) == b"hello sovereign data"


def test_get_missing_returns_none(vault):
    """读取不存在的数据返回 None"""
    assert vault.get("deadbeef") is None


def test_delete_removes_data(vault):
    """删除后数据不可读"""
    ref = vault.put("note", b"to be deleted")
    assert vault.delete(ref) is True
    assert vault.get(ref) is None


def test_query_filters_by_schema(vault):
    """按 schema 查询"""
    vault.put("note", b"note data")
    vault.put("file", b"file data")

    notes = list(vault.query(schema="note"))
    assert len(notes) == 1
    assert notes[0]["schema"] == "note"


def test_stats_counts_items(vault):
    """统计条目与原始大小"""
    vault.put("note", b"12345")

    stats = vault.stats()
    assert stats["total_items"] == 1
    assert stats["total_size"] == 5


# ---- 资源管理器式文件操作所需的底层能力 ----


def test_duplicate_is_real_copy_and_inherits_policy(vault):
    """复制：新 ref、同内容，且策略/分类/标签/PII 全部继承。

    继承出站策略是安全红线——否则复制一条 never 数据会得到 gated 的新条目，
    等于给数据开了一条绕开闸门的后门。
    """
    src = vault.put("file", b"payload", name="a.txt", mime="text/plain",
                    path="/docs", egress_policy="never",
                    tags=["contract"], pii=["phone"], classification="personal")

    new = vault.duplicate(src, name="a - 副本.txt")
    assert new and new != src
    assert vault.get(new) == b"payload"

    m_src, m_new = vault.get_meta(src), vault.get_meta(new)
    assert m_new["egress_policy"] == "never"
    assert m_new["classification"] == m_src["classification"]
    assert m_new["tags"] == m_src["tags"]
    assert m_new["pii"] == m_src["pii"]
    assert m_new["name"] == "a - 副本.txt"
    assert m_new["path"] == "/docs"


def test_duplicate_missing_ref_returns_none(vault):
    assert vault.duplicate("deadbeef") is None


def test_items_under_covers_subtree(vault):
    vault.put("file", b"1", path="/x")
    vault.put("file", b"2", path="/x/y")
    vault.put("file", b"3", path="/other")

    paths = sorted(it["path"] for it in vault.items_under("/x"))
    assert paths == ["/x", "/x/y"]
    assert len(vault.items_under("/")) == 3


def test_remove_dir_refuses_while_items_remain(vault):
    vault.put("file", b"data", path="/keep/me")
    with pytest.raises(ValueError):
        vault.remove_dir("/keep")
    # 递归也一样：条目没销毁就删目录行会被拒绝
    with pytest.raises(ValueError):
        vault.remove_dir("/keep", recursive=True)
    assert vault.has_dir("/keep/me")


def test_remove_dir_clears_subtree_after_items_gone(vault):
    ref = vault.put("file", b"data", path="/keep/me")
    assert vault.has_dir("/keep/me")
    vault.delete(ref)

    result = vault.remove_dir("/keep", recursive=True)
    assert set(result["removed"]) == {"/keep", "/keep/me"}
    assert not vault.has_dir("/keep") and not vault.has_dir("/keep/me")


def test_remove_dir_refuses_root(vault):
    with pytest.raises(ValueError):
        vault.remove_dir("/", recursive=True)
    assert vault.has_dir("/")
