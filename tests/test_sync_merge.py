#!/usr/bin/env python3
"""F7 同步合并语义（rev / updated_at / origin_device / 墓碑 / 冲突副本）。

分两层测：

- **纯函数层**：直接喂两个字典给 ``sync_merge.plan``，逐条验证五条规则。
  合并是这套系统的正确性核心，用内存字典能穷举到「并发、复生、平局」这类
  真实双设备很难稳定复现的组合。
- **集成层**：两台设备交替 ``pull → push``，验证条目集合、``rev`` 与墓碑
  收敛一致，且删除能传播、编辑不会被旧墓碑吃掉。
"""
import os
import sqlite3
from pathlib import Path

import pytest

from dsai.core import sync_merge
from dsai.core.sync import NetworkSync, FilesystemRemoteStore
from dsai.core.sync_recovery import ResilientSync
from dsai.core.udi import UDI, UDIPacket
from dsai.core.vault import DataVault, now_ts
from dsai.extinction import Shredder


def item(ref, rev=1, updated="2026-01-01 00:00:00", dev="d1", **meta):
    base = {
        "ref": ref, "schema": "note", "size": 3, "classification": "personal",
        "created": "2026-01-01 00:00:00", "tags": [], "summary": "",
        "pii": [], "name": "", "mime": "text/plain", "path": "/",
        "egress_policy": "gated", "fingerprint": "f" * 8,
        "rev": rev, "updated_at": updated, "origin_device": dev,
    }
    base.update(meta)
    return base


# ----------------------------------------------------------------------
# 纯函数层：五条规则
# ----------------------------------------------------------------------
class TestMergeRules:

    def test_only_local_is_uploaded(self):
        p = sync_merge.plan({"r1": item("r1")}, {}, {}, {})
        assert p["upload"] == ["r1"]
        assert p["items"]["r1"]["ref"] == "r1"

    def test_only_remote_is_kept_not_deleted(self):
        """「本地没有」不能推断成「删了」——默认保留远端。"""
        p = sync_merge.plan({}, {"r1": item("r1")}, {}, {})
        assert p["remote_delete"] == []
        assert p["kept"] == ["r1"]
        assert p["pending_prune"] == ["r1"]

    def test_higher_rev_wins_both_directions(self):
        L = item("r1", rev=3, updated="2026-01-02 00:00:00", dev="a",
                 name="local.txt")
        R = item("r1", rev=1, updated="2026-01-01 00:00:00", dev="b",
                 name="remote.txt")
        p = sync_merge.plan({"r1": L}, {"r1": R}, {}, {})
        assert p["items"]["r1"]["name"] == "local.txt"
        assert p["upload"] == ["r1"]          # 本地版本要发布出去
        assert p["conflicts"] == []

        # 反过来：远端 rev 更高 → 本地要跟着改，且不重传密文
        p2 = sync_merge.plan({"r1": R}, {"r1": L}, {}, {})
        assert p2["items"]["r1"]["name"] == "local.txt"
        assert p2["upload"] == []
        assert [w["ref"] for w in p2["write_local"]] == ["r1"]

    def test_same_rev_newer_updated_at_wins(self):
        L = item("r1", rev=2, updated="2026-01-03 00:00:00", dev="a", name="L")
        R = item("r1", rev=2, updated="2026-01-04 00:00:00", dev="b", name="R")
        p = sync_merge.plan({"r1": L}, {"r1": R}, {}, {})
        assert p["items"]["r1"]["name"] == "R"

    def test_tie_broken_by_device_lexicographic(self):
        """rev 与时间都相同 → 字典序小的设备胜，且两端算出同一个结果。"""
        a = item("r1", rev=2, dev="aaa", name="A")
        b = item("r1", rev=2, dev="zzz", name="Z")
        forward = sync_merge.plan({"r1": a}, {"r1": b}, {}, {})
        reverse = sync_merge.plan({"r1": b}, {"r1": a}, {}, {})
        assert forward["items"]["r1"]["name"] == "A"
        assert reverse["items"]["r1"]["name"] == "A"

    def test_true_concurrent_metadata_goes_to_conflicts(self):
        """三级全平但元数据不同 → 不静默丢弃，落败版本留副本。"""
        a = item("r1", rev=2, updated="2026-01-01 00:00:00", dev="aaa", name="A")
        b = item("r1", rev=2, updated="2026-01-01 00:00:00", dev="zzz", name="Z")
        p = sync_merge.plan({"r1": a}, {"r1": b}, {}, {})
        assert len(p["conflicts"]) == 1
        c = p["conflicts"][0]
        assert c["winner"]["name"] == "A"
        assert c["loser"]["name"] == "Z"

    def test_tag_order_is_not_a_conflict(self):
        L = item("r1", rev=2, tags=["b", "a"])
        R = item("r1", rev=2, tags=["a", "b"])
        p = sync_merge.plan({"r1": L}, {"r1": R}, {}, {})
        assert p["conflicts"] == []
        assert p["unchanged"] == ["r1"]

    def test_tombstone_beats_equal_or_lower_rev(self):
        L = item("r1", rev=2)
        T = {"ref": "r1", "rev": 2, "deleted_at": "2026-01-05 00:00:00",
             "origin_device": "d2"}
        p = sync_merge.plan({"r1": L}, {"r1": L}, {}, {"r1": T})
        assert "r1" not in p["items"]
        assert p["tombstones"]["r1"]["rev"] == 2
        assert p["local_delete"] == ["r1"]
        assert p["remote_delete"] == ["r1"]

    def test_edit_after_delete_resurrects(self):
        L = item("r1", rev=3, name="edited")
        T = {"ref": "r1", "rev": 2, "deleted_at": "2026-01-05 00:00:00",
             "origin_device": "d2"}
        p = sync_merge.plan({"r1": L}, {}, {"r1": T}, {})
        assert p["items"]["r1"]["name"] == "edited"
        assert p["resurrected"] == ["r1"]
        assert p["tomb_clear"] == ["r1"]
        assert p["tombstones"] == {}

    def test_newer_tombstone_of_two_wins(self):
        LT = {"ref": "r1", "rev": 2, "deleted_at": "2026-01-05 00:00:00",
              "origin_device": "d1"}
        RT = {"ref": "r1", "rev": 4, "deleted_at": "2026-01-07 00:00:00",
              "origin_device": "d2"}
        p = sync_merge.plan({}, {}, {"r1": LT}, {"r1": RT})
        assert p["tombstones"]["r1"]["rev"] == 4

    def test_never_item_never_leaves(self):
        L = item("r1", egress_policy="never")
        R = item("r1", egress_policy="gated")
        p = sync_merge.plan({"r1": L}, {"r1": R}, {}, {},
                            never={"r1"})
        assert "r1" not in p["items"]
        assert p["egress_blocked"] == ["r1"]
        assert p["egress_retracted"] == ["r1"]
        assert p["remote_delete"] == ["r1"]

    def test_prune_refs_is_the_only_delete_without_tombstone(self):
        p = sync_merge.plan({"r1": item("r1")}, {"r1": item("r1"), "r2": item("r2")},
                            {}, {}, prune_refs={"r2"})
        assert p["remote_delete"] == ["r2"]
        assert "r2" not in p["items"]

    def test_allow_prune_mirrors_remote(self):
        p = sync_merge.plan({}, {"r1": item("r1")}, {}, {}, allow_prune=True)
        assert p["remote_delete"] == ["r1"]
        assert p["items"] == {}


# ----------------------------------------------------------------------
# 集成层：两台设备
# ----------------------------------------------------------------------
@pytest.fixture
def pair(tmp_path):
    mk = os.urandom(32)
    remote = FilesystemRemoteStore(tmp_path / "remote")
    a = ResilientSync(NetworkSync(DataVault(tmp_path / "a", mk), remote, mk))
    b = ResilientSync(NetworkSync(DataVault(tmp_path / "b", mk), remote, mk))
    return a, b, mk


def cycle(sync, data_dir):
    try:
        sync.pull_resilient(data_dir)
    except RuntimeError as e:          # 远端还没有清单 = 无可拉取
        if "nothing to pull" not in str(e):
            raise
    r = sync.push_resilient()
    assert not r.get("blocked"), r.get("reason")
    return r


def state(vault):
    return sorted(
        (it["ref"], it["rev"], it["updated_at"], it["name"], it["path"],
         it["egress_policy"])
        for it in vault.query()
    )


class TestTwoDevice:

    def test_offline_writes_merge_without_loss(self, pair, tmp_path):
        a, b, _ = pair
        va, vb = a.vault, b.vault
        for i in range(10):
            UDI(va).create(UDIPacket(schema="note", payload=f"a{i}".encode()))
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")
        assert vb.stats()["total_items"] == 10

        for i in range(5):
            UDI(vb).create(UDIPacket(schema="note", payload=f"b{i}".encode()))
        cycle(b, tmp_path / "b")
        cycle(a, tmp_path / "a")

        assert va.stats()["total_items"] == 15
        assert vb.stats()["total_items"] == 15
        assert state(va) == state(vb)

    def test_delete_propagates_as_tombstone(self, pair, tmp_path):
        a, b, _ = pair
        va, vb = a.vault, b.vault
        refs = [UDI(va).create(UDIPacket(schema="note", payload=f"x{i}".encode()))
                for i in range(3)]
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")

        Shredder(va).destroy(refs[0], authorized=True, reason="测试删除")
        cycle(a, tmp_path / "a")
        assert va.stats()["total_items"] == 2

        cycle(b, tmp_path / "b")
        assert vb.stats()["total_items"] == 2, "B 必须跟着消失"
        assert refs[0] in vb.list_tombstones(), "B 本地要转墓碑"
        # 墓碑随清单上传：A 也仍然记着它
        assert refs[0] in va.list_tombstones()

    def test_delete_is_not_undone_by_stale_device(self, pair, tmp_path):
        """离线设备没有墓碑时推进来：要么被版本向量挡住，要么被墓碑吃掉，
        绝不能把删掉的条目重新送回远端。"""
        a, b, _ = pair
        va = a.vault
        ref = UDI(va).create(UDIPacket(schema="note", payload=b"keep"))
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")

        Shredder(va).destroy(ref, authorized=True, reason="删")
        cycle(a, tmp_path / "a")
        r = b.push_resilient()          # 未 pull 就推
        assert r.get("blocked") or b.vault.stats()["total_items"] == 0
        cycle(b, tmp_path / "b")
        assert b.vault.stats()["total_items"] == 0
        assert ref in b.vault.list_tombstones()

    def test_metadata_edit_survives_round_trips(self, pair, tmp_path):
        a, b, _ = pair
        va, vb = a.vault, b.vault
        ref = UDI(va).create(UDIPacket(schema="note", payload=b"meta",
                                       name="old.txt", path="/"))
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")
        assert vb.get_meta(ref)["name"] == "old.txt"

        va.rename(ref, "new.txt")
        va.set_path(ref, "/docs")
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")

        meta = vb.get_meta(ref)
        assert meta["name"] == "new.txt"
        assert meta["path"] == "/docs"
        # rev 是合并的判据，不能因同步来回被"重置"
        assert meta["rev"] == va.get_meta(ref)["rev"] >= 2

    def test_five_rounds_converge(self, pair, tmp_path):
        a, b, _ = pair
        for i in range(3):
            UDI(a.vault).create(UDIPacket(schema="note", payload=f"r{i}".encode()))
        cycle(a, tmp_path / "a")
        cycle(b, tmp_path / "b")
        for _ in range(5):
            cycle(a, tmp_path / "a")
            cycle(b, tmp_path / "b")
        assert state(a.vault) == state(b.vault)
        assert a.vault.list_tombstones() == b.vault.list_tombstones()
        st = a.status()
        assert st["behind"] == []

    def test_pull_preserves_name_and_path(self, pair, tmp_path):
        """M2 的元数据三列必须在 pull 后还在（曾漏写 INSERT 列）。"""
        a, _, mk = pair
        va = a.vault
        ref = UDI(va).create(UDIPacket(schema="note", payload=b"n",
                                       name="报告.txt", path="/work"))
        cycle(a, tmp_path / "a")
        pulled = a.pull_resilient(tmp_path / "fresh")
        meta = pulled.get_meta(ref)
        assert meta["name"] == "报告.txt"
        assert meta["path"] == "/work"


# ----------------------------------------------------------------------
# 冲突副本的落库与处理
# ----------------------------------------------------------------------
class TestConflictStore:

    def test_conflict_recorded_once_and_resolvable(self, tmp_path):
        mk = os.urandom(32)
        v = DataVault(tmp_path / "v", mk)
        ref = v.put("note", b"conflict", name="a.txt")
        winner = v.get_meta(ref)
        loser = dict(winner, name="b.txt")

        c1 = v.record_conflict(ref, winner, loser)
        c2 = v.record_conflict(ref, winner, loser)   # 重复检测不得重复落库
        assert c1 == c2
        rows = v.list_conflicts()
        assert len(rows) == 1 and rows[0]["loser_meta"]["name"] == "b.txt"

        adopted = dict(loser)
        adopted["rev"] = int(winner["rev"]) + 1
        adopted["updated_at"] = now_ts()
        adopted["origin_device"] = v.device_id
        v.apply_meta(adopted)
        assert v.get_meta(ref)["name"] == "b.txt"
        assert v.drop_conflict(c1) is True
        assert v.list_conflicts() == []


# ----------------------------------------------------------------------
# 旧库迁移
# ----------------------------------------------------------------------
class TestMigration:

    def test_old_db_gets_rev_defaults(self, tmp_path):
        mk = os.urandom(32)
        v = DataVault(tmp_path / "v", mk)
        ref = v.put("note", b"x")
        # 模拟 M3 时代的库：把三列抹成"从未有过"
        conn = sqlite3.connect(str(v.db_path))
        conn.execute("UPDATE items SET rev = 0, updated_at = '' , "
                     "origin_device = '' WHERE ref = ?", (ref,))
        conn.commit()
        conn.close()

        v2 = DataVault(tmp_path / "v", mk)      # 重新打开触发迁移回填
        meta = v2.get_meta(ref)
        assert meta["rev"] == 1
        assert meta["updated_at"]
