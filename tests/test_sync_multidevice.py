"""v0.5.2 — 同一身份双设备的同步安全护栏

覆盖三条护栏：
1. push 默认不删除远端独有条目（无墓碑时不做推断）
2. push 写回清单前 merge 远端版本向量，不抹掉对端 counter
3. stale 被拦时给出待上传 / 待拉取条数，pull 后可继续
"""

import os
import sqlite3

import pytest

from dsai.core.udi import UDI, UDIPacket
from dsai.core.vault import DataVault
from dsai.core.sync import (
    NetworkSync,
    FilesystemRemoteStore,
    MANIFEST_KEY,
)
from dsai.core.sync_recovery import ResilientSync, RULE_SYNC_PRUNE


@pytest.fixture
def key():
    return os.urandom(32)


@pytest.fixture
def remote(tmp_path):
    return FilesystemRemoteStore(tmp_path / "remote")


def fill(vault, tag, n):
    udi = UDI(vault)
    refs = []
    for i in range(n):
        refs.append(udi.create(UDIPacket(
            schema="note", payload=f"{tag}-{i}".encode(),
            tags=[tag], summary=f"s-{tag}-{i}",
        )))
    return refs


def syncer(vault, remote, key):
    return ResilientSync(NetworkSync(vault, remote, key))


def remote_manifest(sync):
    return sync._remote_manifest() or {}


def remote_item_refs(sync):
    return {it["ref"] for it in remote_manifest(sync).get("items", [])}


# ---------------------------------------------------------------- 护栏 1
def test_push_keeps_remote_ciphertext_after_local_delete(tmp_path, remote, key):
    """本地删了、远端还有 → 默认保留远端密文，只报告 pending_prune。"""
    a = DataVault(tmp_path / "a", key)
    refs = fill(a, "a", 3)
    sa = syncer(a, remote, key)
    sa.push_resilient()
    assert len(remote_item_refs(sa)) == 3

    a.delete(refs[0], reason="user removed")
    r = sa.push_resilient()

    assert r["deleted"] == []
    assert r["pending_prune"] == [refs[0]]
    assert refs[0] in remote_item_refs(sa), "本地删除不得连带删掉远端备份"


def test_push_prune_deletes_only_when_explicit(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    refs = fill(a, "a", 3)
    sa = syncer(a, remote, key)
    sa.push_resilient()
    a.delete(refs[0], reason="user removed")

    r = sa.push_resilient(allow_prune=True)
    assert r["deleted"] == [refs[0]]
    assert r["pending_prune"] == []
    assert refs[0] not in remote_item_refs(sa)
    assert len(remote_item_refs(sa)) == 2


def test_pull_restores_locally_deleted_item(tmp_path, remote, key):
    """本地删掉的条目，靠远端清单的并集仍能被新设备 pull 回来。"""
    a = DataVault(tmp_path / "a", key)
    refs = fill(a, "a", 3)
    sa = syncer(a, remote, key)
    sa.push_resilient()
    a.delete(refs[0], reason="user removed")
    sa.push_resilient()

    c = syncer(a, remote, key).pull_resilient(tmp_path / "c")
    assert len(list(c.query())) == 3
    assert refs[0] in {it["ref"] for it in c.query()}


def test_pending_prune_is_audited(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    refs = fill(a, "a", 2)
    sa = syncer(a, remote, key)
    sa.push_resilient()
    a.delete(refs[0], reason="user removed")
    sa.push_resilient()

    conn = sqlite3.connect(str(a.db_path))
    rows = conn.execute(
        "SELECT rule_id FROM selfheal_log WHERE rule_id = ?", (RULE_SYNC_PRUNE,)
    ).fetchall()
    conn.close()
    assert rows, "保留远端独有条目应留痕"


# ---------------------------------------------------------------- 护栏 2
def test_push_does_not_regress_other_device_counter(tmp_path, remote, key):
    """push 写清单时必须 merge 远端 vv，不能把 A 的 counter 抹成旧值。"""
    a = DataVault(tmp_path / "a", key)
    fill(a, "a", 5)
    sa = syncer(a, remote, key)
    sa.push_resilient()
    dev_a = sa.device_id
    vv_after_a = remote_manifest(sa)["vv"]
    assert vv_after_a[dev_a] == 1

    sb_boot = syncer(a, remote, key)
    b = sb_boot.pull_resilient(tmp_path / "b")
    sb = ResilientSync(NetworkSync(b, remote, key))
    dev_b = sb.device_id
    assert dev_b != dev_a

    fill(b, "b", 2)
    r = sb.push_resilient()
    assert not r.get("blocked")

    vv = remote_manifest(sb)["vv"]
    assert vv[dev_a] == 1, "A 的 counter 不得倒退"
    assert vv[dev_b] == 1
    assert set(vv) == {dev_a, dev_b}


# ---------------------------------------------------------------- 护栏 3
def test_stale_push_blocked_with_actionable_counts(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    fill(a, "a", 5)
    sa = syncer(a, remote, key)
    sa.push_resilient()

    b = DataVault(tmp_path / "b", key)      # 新设备，从未 pull
    fill(b, "b", 2)
    sb = syncer(b, remote, key)

    r = sb.push_resilient()
    assert r["blocked"] is True
    assert r["reason"] == "stale"
    assert len(r["behind"]) == 5, "应报出远端有而本地缺失的 5 条"
    assert len(r["ahead"]) == 2, "应报出本地待上传的 2 条"
    assert len(remote_item_refs(sb)) == 5, "被拦时远端不得被改动"


def test_pull_then_push_converges(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    fill(a, "a", 5)
    sa = syncer(a, remote, key)
    sa.push_resilient()

    b = DataVault(tmp_path / "b", key)
    fill(b, "b", 2)
    sb = syncer(b, remote, key)
    assert sb.push_resilient()["blocked"] is True

    sync_for_pull = ResilientSync(NetworkSync(a, remote, key))
    sync_for_pull.pull_resilient(tmp_path / "b")
    sb = ResilientSync(NetworkSync(b, remote, key))
    assert not sb.push_resilient().get("blocked")

    final = remote_item_refs(sb)
    assert len(final) == 7, "追平后应包含 A 的 5 条 + B 的 2 条"


# ---------------------------------------------------------------- 可辨性
def test_status_reports_device_identity(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    fill(a, "a", 2)
    sa = syncer(a, remote, key)
    sa.push_resilient()

    st_a = sa.status()
    assert st_a["same_device"] is True
    assert st_a["remote_device_id"] == sa.device_id

    b = DataVault(tmp_path / "b", key)
    sb = syncer(b, remote, key)
    st_b = sb.status()
    assert st_b["same_device"] is False
    assert st_b["device_id"] != st_b["remote_device_id"]
    assert len(st_b["behind"]) == 2


def test_manifest_carries_device_id(tmp_path, remote, key):
    a = DataVault(tmp_path / "a", key)
    fill(a, "a", 1)
    sa = syncer(a, remote, key)
    sa.push_resilient()

    raw = remote.get(MANIFEST_KEY) or sa.store.download(MANIFEST_KEY)
    m = sa.sync._decrypt_manifest(raw)
    assert m["device_id"] == sa.device_id
    assert isinstance(m["vv"], dict)
