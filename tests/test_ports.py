#!/usr/bin/env python3
"""UDI 三端口测试（v0.9.0 M8）。

重点不是「能不能读」，而是**能不能绕过**：内部端口不该提供出站能力，
出站端口不该在判定之前解密，入站端口不该继承对方的声明。
"""

from datetime import datetime, timedelta, timezone

import pytest

from dsai.core.capability import Capability
from dsai.core.egress import (
    ACTION_BUNDLE_EXPORT,
    ACTION_EXPORT,
    TARGET_HUMAN,
    TARGET_TRADE,
    EgressGate,
)
from dsai.core.identity import SovereignIdentity
from dsai.core.ports import (
    EgressDenied,
    EgressPort,
    IngressPort,
    IngressRejected,
    InternalPort,
)
from dsai.core.udi import UDI, UDIPacket
from dsai.core.vault import DataVault


@pytest.fixture
def env(tmp_path):
    me = SovereignIdentity(str(tmp_path / "me"))
    me.register("pw-ports-9x")
    peer = SovereignIdentity(str(tmp_path / "peer"))
    peer.register("pw-peer-9x")
    vault = DataVault(tmp_path / "vault", me.get_master_key())
    udi = UDI(vault)
    return {"me": me, "peer": peer, "vault": vault, "udi": udi,
            "internal": InternalPort(udi),
            "gate": EgressGate(vault, me.get_master_key())}


def _envelope(source_did, recipient_did, **over):
    env = {
        "source_did": source_did,
        "recipient_did": recipient_did,
        "license": {"purpose": "analysis", "no_reshare": True},
        "items": [{
            "ref8": "abcd1234", "name": "报告.txt", "mime": "text/plain",
            "summary": "外部交付",
            "proof": {"mode": "text", "pii_masked": 1,
                      "pii_types": ["MOBILE"], "reversible": False,
                      "risk_level": "low"},
        }],
    }
    env.update(over)
    return env


class TestInternalPort:
    def test_read_and_create(self, env):
        ref = env["internal"].create(UDIPacket(schema="note", payload=b"hi"))
        assert env["internal"].read(ref) == b"hi"

    def test_has_no_egress_method(self, env):
        """内部端口不提供 read_for：想出站只能换端口，绕不过去。"""
        assert not hasattr(env["internal"], "read_for")
        assert not hasattr(env["internal"], "judge")


class TestEgressPort:
    def test_denied_before_decrypt(self, env):
        ref = env["vault"].put("note", b"secret", classification="personal")
        port = EgressPort(env["udi"], env["gate"], TARGET_TRADE,
                          target_id=env["peer"].did, purpose="analysis")
        with pytest.raises(EgressDenied) as exc:
            port.read_for(ref, ACTION_BUNDLE_EXPORT)
        assert exc.value.code == "E_NO_CAP"
        # 拒绝必须留下审计记录
        assert env["gate"].entries(1)[0]["decision"] == "deny"

    def test_allowed_with_valid_cap(self, env):
        ref = env["vault"].put("note", b"payload", classification="personal")
        cap = Capability(iss=env["me"].did, aud=env["peer"].did, res=ref,
                         cap=["compute"],
                         exp=(datetime.now(timezone.utc)
                              + timedelta(hours=1)).isoformat())
        cap.sign(env["me"])
        port = EgressPort(env["udi"], env["gate"], TARGET_TRADE,
                          target_id=env["peer"].did, purpose="analysis")
        data, decision = port.fetch(ref, ACTION_BUNDLE_EXPORT, cap=cap)
        assert data == b"payload"
        assert decision["cap_id"] == cap.id()

    def test_human_target_needs_no_cap(self, env):
        ref = env["vault"].put("note", b"mine", classification="personal")
        port = EgressPort(env["udi"], env["gate"], TARGET_HUMAN,
                          target_id="local-disk", purpose="export_file")
        assert port.read_for(ref, ACTION_EXPORT) == b"mine"


class TestIngressPort:
    def test_accept_lands_in_isolated_path(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        written = ingress.accept(
            _envelope(env["peer"].did, env["me"].did),
            {"abcd1234": b"from outside"},
        )
        ref = written[0]["ref"]
        meta = env["vault"].get_meta(ref)
        assert meta["path"].startswith("/ingress/")
        assert meta["classification"] == "shared"
        # 对方说「可公开」也不算数：入站一律 gated
        assert meta["egress_policy"] == "gated"
        assert "ingress" in meta["tags"]
        assert any(t.startswith("from:") for t in meta["tags"])

    def test_ingress_cannot_be_exported_without_cap(self, env):
        """隔离不只在目录上：进来的东西要出去，仍然得自己签凭证。"""
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        ref = ingress.accept(_envelope(env["peer"].did, env["me"].did),
                             {"abcd1234": b"x"})[0]["ref"]
        port = EgressPort(env["udi"], env["gate"], TARGET_TRADE,
                          target_id=env["peer"].did, purpose="analysis")
        with pytest.raises(EgressDenied):
            port.read_for(ref, ACTION_BUNDLE_EXPORT)

    def test_rejects_wrong_recipient(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        with pytest.raises(IngressRejected) as exc:
            ingress.review(_envelope(env["peer"].did, env["peer"].did))
        assert "不是发给本机" in str(exc.value)

    def test_rejects_unparseable_source(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        with pytest.raises(IngressRejected):
            ingress.review(_envelope("did:dsai:not-a-real-key", env["me"].did))

    def test_rejects_missing_proof(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        env2 = _envelope(env["peer"].did, env["me"].did)
        env2["items"][0].pop("proof")
        with pytest.raises(IngressRejected) as exc:
            ingress.review(env2)
        assert "脱敏证明" in str(exc.value)

    def test_rejects_reversible_masking_when_pii_found(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        env2 = _envelope(env["peer"].did, env["me"].did)
        env2["items"][0]["proof"]["reversible"] = True
        with pytest.raises(IngressRejected) as exc:
            ingress.review(env2)
        assert "可逆" in str(exc.value)

    def test_rejects_no_pii_reversible_as_raw(self, env):
        """reversible=True 且未检出 PII：视图等于原文，协议 §7.2 收紧后一律拒收。"""
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        env2 = _envelope(env["peer"].did, env["me"].did)
        env2["items"][0]["proof"] = {"mode": "text", "pii_masked": 0,
                                     "pii_types": [], "reversible": True,
                                     "risk_level": "medium"}
        with pytest.raises(IngressRejected) as exc:
            ingress.review(env2)
        assert "原文" in str(exc.value)

    def test_rejects_critical_risk(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        env2 = _envelope(env["peer"].did, env["me"].did)
        env2["items"][0]["proof"]["risk_level"] = "critical"
        with pytest.raises(IngressRejected):
            ingress.review(env2)

    def test_rejects_missing_purpose(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        with pytest.raises(IngressRejected) as exc:
            ingress.review(_envelope(env["peer"].did, env["me"].did,
                                     license={}))
        assert "用途" in str(exc.value)

    def test_sanitizes_incoming_filename(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        env2 = _envelope(env["peer"].did, env["me"].did)
        env2["items"][0]["name"] = "../../etc/passwd"
        ref = ingress.accept(env2, {"abcd1234": b"x"})[0]["ref"]
        name = env["vault"].get_meta(ref)["name"]
        assert "/" not in name and ".." not in name

    def test_rejects_missing_payload(self, env):
        ingress = IngressPort(env["vault"], env["internal"],
                             local_did=env["me"].did)
        with pytest.raises(IngressRejected):
            ingress.accept(_envelope(env["peer"].did, env["me"].did), {})
