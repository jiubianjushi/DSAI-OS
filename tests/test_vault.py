"""DSAI-OS 种子期 — 数据保险箱测试"""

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
