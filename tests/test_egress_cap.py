#!/usr/bin/env python3
"""v0.9.0 M8 闸门凭证层的测试。

分三层：

- **判定层**：直接建 ``DataVault`` + ``EgressGate`` + 手签 ``Capability``，
  测每个拒绝码是否真的按规范触发（而不是笼统地「拒绝」）。
- **设备凭证层**：同身份同步用的长期凭证，签发 / 放行 / 撤销。
- **审计层**：放行必须留痕，且 ``cap_id`` 与 ``enforced`` 要对得上。

进程层的退出码在 ``test_bundle.py`` 的端到端里覆盖。
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from dsai.core.capability import Capability, RevocationRegistry
from dsai.core.egress import (
    ACTION_BUNDLE_EXPORT,
    ACTION_EXPORT,
    ACTION_SYNC_PUSH,
    POLICY_GATED,
    POLICY_NEVER,
    POLICY_OPEN,
    TARGET_HUMAN,
    TARGET_STORAGE,
    TARGET_TRADE,
    EgressGate,
)
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

KEY = b"k" * 32


def _iso(dt):
    return dt.isoformat()


@pytest.fixture
def env(tmp_path):
    """一个卖家身份 + 一个买家身份 + 一条 gated 条目。"""
    seller = SovereignIdentity(str(tmp_path / "seller"))
    seller.register("pw-seller-9x")
    buyer = SovereignIdentity(str(tmp_path / "buyer"))
    buyer.register("pw-buyer-9x")
    # 与生产布局一致：vault 就建在身份目录下，于是 ``vault.db_path.parent``
    # 正是 ``data_dir/.meta``，撤销表与用法表天然同源。分开建会让「撤销」
    # 写到一个闸门看不见的文件里——测试通过、线上失效。
    vault = DataVault(seller.data_dir, seller.get_master_key())
    ref = vault.put("note", b"content", classification="personal")
    gate = EgressGate(vault, seller.get_master_key())
    return {"seller": seller, "buyer": buyer, "vault": vault,
            "ref": ref, "gate": gate}


def _cap(seller, buyer_did, ref, **kw):
    now = datetime.now(timezone.utc)
    cred = Capability(
        iss=seller.did,
        aud=kw.pop("aud", buyer_did),
        res=kw.pop("res", ref),
        cap=kw.pop("cap", ["compute"]),
        exp=kw.pop("exp", _iso(now + timedelta(hours=1))),
        limit=kw.pop("limit", None),
        inherit=kw.pop("inherit", {}),
        cav=kw.pop("cav", [{"op": "purpose", "value": "analysis"}]),
    )
    cred.sign(seller)
    return cred


class TestJudgeNeedsCap:
    def test_gated_storage_without_cap_is_denied(self, env):
        d = env["gate"].judge(ACTION_SYNC_PUSH, ref=env["ref"],
                              target_type=TARGET_STORAGE, target_id="remote")
        assert not d["allowed"]
        assert d["reason_code"] == "E_NO_CAP"
        assert d["cap_required"] is True
        assert d["cap_id"] is None

    def test_gated_human_export_does_not_need_cap(self, env):
        d = env["gate"].judge(ACTION_EXPORT, ref=env["ref"],
                              target_type=TARGET_HUMAN)
        assert d["allowed"]
        assert d["cap_required"] is False
        assert d["enforced"] is True

    def test_open_policy_needs_no_cap(self, env):
        env["vault"].set_egress_policy(env["ref"], POLICY_OPEN)
        d = env["gate"].judge(ACTION_SYNC_PUSH, ref=env["ref"],
                              target_type=TARGET_STORAGE, target_id="remote")
        assert d["allowed"] and d["cap_required"] is False

    def test_never_beats_valid_cap(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        env["vault"].set_egress_policy(env["ref"], POLICY_NEVER)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"]
        assert d["reason_code"] == "E_POLICY_NEVER"

    def test_valid_cap_allows_and_reports_cap_id(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert d["allowed"]
        assert d["reason_code"] == "E_OK"
        assert d["cap_id"] == cap.id()
        assert d["enforced"] is True and d["cap_required"] is True


class TestCapRejections:
    def test_wrong_audience_is_scope_error(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"],
                   aud="did:dsai:" + "1" * 40)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_SCOPE"

    def test_wrong_resource_is_scope_error(self, env):
        other = env["vault"].put("note", b"other", classification="personal")
        cap = _cap(env["seller"], env["buyer"].did, other)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_SCOPE"

    def test_cap_without_compute_is_scope_error(self, env):
        """bundle 交付要求 compute 能力；只有 read 的凭证不放行（T1 #2 矫正）。"""
        cap = _cap(env["seller"], env["buyer"].did, env["ref"], cap=["read"])
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_SCOPE"

    def test_expired_cap(self, env):
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        cap = _cap(env["seller"], env["buyer"].did, env["ref"], exp=_iso(past))
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_EXPIRED"

    def test_revoked_cap(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        RevocationRegistry(
            str(env["seller"].data_dir / ".meta" / "revocations.json")
        ).revoke(cap.id())
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_REVOKED"

    def test_tampered_signature(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        # 改一个字节让签名对不上；字段级篡改是最常见的越权尝试
        cap.exp = _iso(datetime.now(timezone.utc) + timedelta(days=9))
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap)
        assert not d["allowed"] and d["reason_code"] == "E_CAP_INVALID"

    def test_uses_limit_consumed_once_per_call(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"], limit=1)
        args = dict(ref=env["ref"], target_type=TARGET_TRADE,
                    target_id=env["buyer"].did, cap=cap)
        first = env["gate"].judge(ACTION_BUNDLE_EXPORT, **args)
        assert first["allowed"]
        second = env["gate"].judge(ACTION_BUNDLE_EXPORT, **args)
        assert not second["allowed"]
        assert second["reason_code"] == "E_USES_EXCEEDED"

    def test_no_reshare_blocks_reshare_delivery(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"],
                   inherit={"no_reshare": True})
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=True)
        assert not d["allowed"] and d["reason_code"] == "E_RESHARE_FORBIDDEN"

    def test_no_reshare_allows_non_reshare_delivery(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"],
                   inherit={"no_reshare": True})
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=False)
        assert d["allowed"]


class TestDeviceCap:
    def test_device_cap_roundtrip(self, env):
        gate = env["gate"]
        assert gate.load_device_cap() is None
        cap = gate.issue_device_cap(env["seller"], ttl_hours=1)
        loaded = gate.load_device_cap()
        assert loaded is not None and loaded.id() == cap.id()
        # 设备凭证覆盖全部条目（res_type=all）
        d = gate.judge(ACTION_SYNC_PUSH, ref=env["ref"],
                       target_type=TARGET_STORAGE, target_id="remote-a")
        assert d["allowed"]
        # 换个远端地址仍然有效：它绑身份不绑存储后端
        d2 = gate.judge(ACTION_SYNC_PUSH, ref=env["ref"],
                        target_type=TARGET_STORAGE, target_id="remote-b")
        assert d2["allowed"]

    def test_device_cap_revocation_takes_effect(self, env):
        gate = env["gate"]
        cap = gate.issue_device_cap(env["seller"])
        RevocationRegistry(
            str(env["seller"].data_dir / ".meta" / "revocations.json")
        ).revoke(cap.id())
        d = gate.judge(ACTION_SYNC_PUSH, ref=env["ref"],
                       target_type=TARGET_STORAGE, target_id="remote")
        assert not d["allowed"] and d["reason_code"] == "E_CAP_REVOKED"

    def test_device_cap_not_auto_issued(self, env):
        """闸门绝不自己发证：没有就是没有。"""
        assert env["gate"].load_device_cap() is None
        d = env["gate"].judge(ACTION_SYNC_PUSH, ref=env["ref"],
                              target_type=TARGET_STORAGE, target_id="r")
        assert not d["allowed"]


class TestAudit:
    def test_allow_is_logged_with_cap_id(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"], limit=3)
        d = env["gate"].check(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              size=123)
        rows = env["gate"].entries(5)
        assert rows and rows[0]["decision"] == "allow"
        assert rows[0]["enforced"] is True
        assert rows[0]["cap_id"] == cap.id()
        assert rows[0]["bytes"] == 123

    def test_deny_is_logged_with_reason(self, env):
        env["gate"].check(ACTION_SYNC_PUSH, ref=env["ref"],
                          target_type=TARGET_STORAGE, target_id="remote")
        row = env["gate"].entries(1)[0]
        assert row["decision"] == "deny"
        assert row["reason_code"] == "E_NO_CAP"
        assert row["cap_id"] is None

    def test_log_has_no_plaintext_ref(self, env):
        env["gate"].check(ACTION_EXPORT, ref=env["ref"], size=7)
        row = env["gate"].entries(1)[0]
        assert env["ref"] not in json.dumps(row)


class TestItemReshare:
    """数据侧的 no-reshare 标签与凭证侧的 no_reshare 是两件事。

    只看凭证会漏掉一整类入站数据：B 收到时标签就在，但 B 完全可以给自己
    签一张允许再分发的 lease，然后原样转给 C。
    """

    def _tagged(self, env):
        """造一条带 no-reshare 标签的条目（模拟入站交付）。"""
        ref = env["vault"].put(
            "note", b"received from someone", classification="shared",
            tags=["ingress", "from:12345678", "analysis", "no-reshare"],
            path="/ingress/12345678",
        )
        return ref

    def test_tagged_item_blocks_export_even_with_permissive_cap(self, env):
        ref = self._tagged(env)
        cap = _cap(env["seller"], env["buyer"].did, ref)   # 故意不给 no_reshare
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=True)
        assert not d["allowed"]
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"
        assert d["cap_required"] is True

    def test_tagged_item_blocks_even_when_delivery_is_no_reshare(self, env):
        """降级成「本包不许再分发」也不行——转发就是转发。"""
        ref = self._tagged(env)
        cap = _cap(env["seller"], env["buyer"].did, ref)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=False)
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"

    def test_tag_check_precedes_cap_check(self, env):
        """没有凭证时报的是标签问题，而不是「缺凭证」。

        顺序反过来会把用户引去签一张根本用不上的凭证。
        """
        ref = self._tagged(env)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did)
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"

    def test_untagged_item_is_unaffected(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=True)
        assert d["allowed"]

    def test_human_export_of_tagged_item_is_still_allowed(self, env):
        """导出到本机文件不算转发：数据没离开这台机器。"""
        ref = self._tagged(env)
        d = env["gate"].judge(ACTION_EXPORT, ref=ref, target_type=TARGET_HUMAN)
        assert d["allowed"]

    def test_forbids_reshare_reads_tags(self, env):
        assert env["gate"].forbids_reshare(self._tagged(env)) is True
        assert env["gate"].forbids_reshare(env["ref"]) is False
        assert env["gate"].forbids_reshare("") is False


class TestItemReshare:
    """数据侧的 no-reshare 标签与凭证侧的 no_reshare 是两件事。

    只看凭证会漏掉一整类入站数据：B 收到时标签就在，但 B 完全可以给自己
    签一张允许再分发的 lease，然后原样转给 C。
    """

    def _tagged(self, env):
        """造一条带 no-reshare 标签的条目（模拟入站交付）。"""
        ref = env["vault"].put(
            "note", b"received from someone", classification="shared",
            tags=["ingress", "from:12345678", "analysis", "no-reshare"],
            path="/ingress/12345678",
        )
        return ref

    def test_tagged_item_blocks_export_even_with_permissive_cap(self, env):
        ref = self._tagged(env)
        cap = _cap(env["seller"], env["buyer"].did, ref)   # 故意不给 no_reshare
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=True)
        assert not d["allowed"]
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"
        assert d["cap_required"] is True

    def test_tagged_item_blocks_even_when_delivery_is_no_reshare(self, env):
        """降级成「本包不许再分发」也不行——转发就是转发。"""
        ref = self._tagged(env)
        cap = _cap(env["seller"], env["buyer"].did, ref)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=False)
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"

    def test_tag_check_precedes_cap_check(self, env):
        """没有凭证时报的是标签问题，而不是「缺凭证」。

        顺序反过来会把用户引去签一张根本用不上的凭证。
        """
        ref = self._tagged(env)
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=ref,
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did)
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"

    def test_untagged_item_is_unaffected(self, env):
        cap = _cap(env["seller"], env["buyer"].did, env["ref"])
        d = env["gate"].judge(ACTION_BUNDLE_EXPORT, ref=env["ref"],
                              target_type=TARGET_TRADE,
                              target_id=env["buyer"].did, cap=cap,
                              needs_reshare=True)
        assert d["allowed"]

    def test_human_export_of_tagged_item_is_still_allowed(self, env):
        """导出到本机文件不算转发：数据没离开这台机器。"""
        ref = self._tagged(env)
        d = env["gate"].judge(ACTION_EXPORT, ref=ref, target_type=TARGET_HUMAN)
        assert d["allowed"]

    def test_forbids_reshare_reads_tags(self, env):
        assert env["gate"].forbids_reshare(self._tagged(env)) is True
        assert env["gate"].forbids_reshare(env["ref"]) is False
        assert env["gate"].forbids_reshare("") is False
