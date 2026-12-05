"""DSAI-OS 成长期 — 统一数据接口测试"""

import pytest

from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket


@pytest.fixture
def udi(tmp_path):
    """初始化 UDI 实例"""
    vault = DataVault(tmp_path, b"1" * 32)
    return UDI(vault)


def test_create_and_read(udi):
    """创建后能读取"""
    ref = udi.create(UDIPacket(schema="note", payload=b"hello"))
    assert udi.read(ref) == b"hello"


def test_update_creates_new_version(udi):
    """更新创建新版本且可读"""
    ref1 = udi.create(UDIPacket(schema="note", payload=b"v1"))
    ref2 = udi.update(ref1, UDIPacket(schema="note", payload=b"v2"))

    assert ref2 != ref1
    assert udi.read(ref2) == b"v2"


def test_delete(udi):
    """删除后不可读"""
    ref = udi.create(UDIPacket(schema="note", payload=b"x"))
    assert udi.delete(ref) is True
    assert udi.read(ref) is None


def test_find_and_search(udi):
    """按 schema 查询与按标签搜索"""
    udi.create(UDIPacket(schema="contact", payload=b"contact data", tags=["person"]))

    found = list(udi.find(schema="contact"))
    assert len(found) == 1

    results = list(udi.search("person"))
    assert len(results) == 1
