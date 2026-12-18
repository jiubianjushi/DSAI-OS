#!/usr/bin/env python3
"""bundle 参考实现的测试（v0.9.0 M8）。

两类断言：

- **密码学自洽**：Ed25519→X25519 的换算必须与「主密钥派生」逐字节一致，
  否则 A 加密的 B 解不开——这条只靠端到端跑通也会暴露，但定位要慢得多。
- **拒绝坏包**：篡改、错身份、越界路径、超量解包，每条都要有明确拒绝，
  而不是「碰巧没崩」。
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from dsai.core.capability import Capability
from dsai.core.did import public_key_from_did
from dsai.core.identity import SovereignIdentity
from dsai.trading.bundle import (
    MANIFEST_NAME,
    SUMS_NAME,
    ed25519_public_to_x25519,
    ed25519_seed_to_x25519_private,
    export_bundle,
    import_bundle,
    inspect_bundle,
    manifest_digest,
    x25519_public_from_did,
    x25519_public_from_master_key,
)

PII_TEXT = "张伟 13800138000 的合同，金额 15万元。"


@pytest.fixture
def pair(tmp_path):
    a = SovereignIdentity(str(tmp_path / "a"))
    a.register("pw-a-bundle9")
    b = SovereignIdentity(str(tmp_path / "b"))
    b.register("pw-b-bundle9")
    return {"a": a, "b": b, "root": tmp_path}


def _items(text=PII_TEXT, ref8="abcd1234"):
    return [{
        "ref8": ref8, "name": "合同.txt", "mime": "text/plain", "path": "/",
        "summary": "摘要", "data": text.encode("utf-8"),
        "view_kind": "record_view", "view_digest": "sha256:" + "a" * 64,
        "proof": {"mode": "view", "pii_masked": 1, "pii_types": ["MOBILE"],
                  "reversible": False, "risk_level": "low"},
    }]


def _export(pair, out=None, **kw):
    out = out or pair["root"] / "bundle"
    return export_bundle(
        out, kw.pop("items", _items()),
        sender_did=pair["a"].did, recipient_did=pair["b"].did,
        master_key=pair["a"].get_master_key(),
        license_terms=kw.pop("license", {"purpose": "analysis", "uses": 1,
                                         "no_reshare": True}),
        **kw,
    )


class TestKeyConversion:
    def test_public_conversion_matches_derivation(self, pair):
        a = pair["a"]
        from_master = x25519_public_from_master_key(a.get_master_key())
        from_did = x25519_public_from_did(a.did)
        assert from_master == from_did

    def test_seed_clamping(self):
        priv = ed25519_seed_to_x25519_private(b"\x01" * 32)
        assert len(priv) == 32
        assert priv[0] & 7 == 0          # 低 3 位清零
        assert priv[31] & 128 == 0       # 最高位清零
        assert priv[31] & 64 == 64       # 次高位强制为 1

    def test_invalid_public_key_rejected(self):
        with pytest.raises(ValueError):
            ed25519_public_to_x25519(b"short")


class TestRoundTrip:
    def test_payload_survives(self, pair):
        info = _export(pair)
        assert info["items"] == 1
        res = import_bundle(pair["root"] / "bundle",
                            pair["b"].get_master_key(), pair["b"].did)
        assert res["payloads"]["abcd1234"] == PII_TEXT.encode("utf-8")

    def test_license_and_cap_are_carried(self, pair):
        cap = Capability(iss=pair["a"].did, aud=pair["b"].did, res="abcd1234",
                         cap=["compute"],
                         exp=(datetime.now(timezone.utc)
                              + timedelta(hours=2)).isoformat())
        cap.sign(pair["a"])
        _export(pair, cap=cap)
        root = pair["root"] / "bundle"
        assert (root / "CAPABILITY.json").exists()
        res = import_bundle(root, pair["b"].get_master_key(), pair["b"].did)
        assert res["envelope"]["cap_id"] == cap.id()
        assert res["envelope"]["license"]["no_reshare"] is True

    def test_manifest_sums_verify(self, pair):
        _export(pair)
        info = inspect_bundle(pair["root"] / "bundle")
        assert info["sums_ok"] is True

    def test_non_empty_dir_needs_overwrite(self, pair):
        _export(pair)
        with pytest.raises(FileExistsError):
            _export(pair)
        # 显式覆盖才继续
        _export(pair, overwrite=True)


class TestRejections:
    def test_wrong_identity_cannot_open(self, pair):
        _export(pair)
        with pytest.raises(ValueError) as exc:
            import_bundle(pair["root"] / "bundle",
                          pair["a"].get_master_key(), pair["a"].did)
        assert "不是给本机" in str(exc.value)

    def test_tampered_ciphertext_detected(self, pair):
        _export(pair)
        enc = pair["root"] / "bundle" / "items" / "abcd1234.enc"
        data = bytearray(enc.read_bytes())
        data[-1] ^= 0xFF
        enc.write_bytes(bytes(data))
        with pytest.raises(ValueError) as exc:
            import_bundle(pair["root"] / "bundle",
                          pair["b"].get_master_key(), pair["b"].did)
        assert "密文摘要不符" in str(exc.value)

    def test_tampered_manifest_detected(self, pair):
        _export(pair)
        mpath = pair["root"] / "bundle" / MANIFEST_NAME
        manifest = json.loads(mpath.read_text("utf-8"))
        manifest["license"]["no_reshare"] = False    # 偷偷放开再分发
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                         encoding="utf-8")
        with pytest.raises(ValueError) as exc:
            import_bundle(pair["root"] / "bundle",
                          pair["b"].get_master_key(), pair["b"].did)
        assert "清单摘要不符" in str(exc.value)

    def test_missing_sums_file(self, pair):
        _export(pair)
        (pair["root"] / "bundle" / SUMS_NAME).unlink()
        with pytest.raises(ValueError):
            import_bundle(pair["root"] / "bundle",
                          pair["b"].get_master_key(), pair["b"].did)

    def test_path_traversal_in_manifest_rejected(self, pair):
        _export(pair)
        root = pair["root"] / "bundle"
        manifest = json.loads((root / MANIFEST_NAME).read_text("utf-8"))
        manifest["items"][0]["ref8"] = "../../../etc/passwd"
        # 重算摘要，让「越界」成为唯一的问题——否则测的只是摘要校验
        (root / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / SUMS_NAME).write_text(
            f"{manifest_digest(manifest)}  {MANIFEST_NAME}\n", encoding="utf-8")
        with pytest.raises(ValueError) as exc:
            import_bundle(root, pair["b"].get_master_key(), pair["b"].did)
        assert "越界" in str(exc.value)

    def test_size_limit(self, pair):
        _export(pair, items=_items(text="x" * 5000))
        with pytest.raises(ValueError) as exc:
            import_bundle(pair["root"] / "bundle",
                          pair["b"].get_master_key(), pair["b"].did,
                          total_max_bytes=100)
        assert "上限" in str(exc.value)

    def test_unknown_format(self, pair):
        _export(pair)
        mpath = pair["root"] / "bundle" / MANIFEST_NAME
        manifest = json.loads(mpath.read_text("utf-8"))
        manifest["format"] = "dsai-bundle/99"
        mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(ValueError) as exc:
            import_bundle(pair["root"] / "bundle",
                          pair["b"].get_master_key(), pair["b"].did)
        assert "格式" in str(exc.value)


class TestTwoIdentityChain:
    """双身份闭环：A 出站 → B 入站，许可与限制不失真。"""

    def test_full_chain(self, pair, tmp_path):
        from dsai.core.egress import EgressGate
        from dsai.core.ports import IngressPort, InternalPort
        from dsai.core.udi import UDI
        from dsai.core.vault import DataVault

        a_vault = DataVault(tmp_path / "a-vault", pair["a"].get_master_key())
        b_vault = DataVault(tmp_path / "b-vault", pair["b"].get_master_key())
        a_udi = UDI(a_vault)
        b_udi = UDI(b_vault)
        gate = EgressGate(a_vault, pair["a"].get_master_key())

        from dsai.core.udi import UDIPacket
        ref = a_udi.create(UDIPacket(schema="note", payload=PII_TEXT.encode(),
                                     classification="personal", name="合同.txt"))

        cap = Capability(iss=pair["a"].did, aud=pair["b"].did, res=ref,
                         cap=["compute"],
                         exp=(datetime.now(timezone.utc)
                              + timedelta(hours=1)).isoformat(),
                         inherit={"no_reshare": True})
        cap.sign(pair["a"])
        # no_reshare 的凭证不能做「允许再分发」的交付
        from dsai.core.egress import ACTION_BUNDLE_EXPORT, TARGET_TRADE
        d = gate.judge(ACTION_BUNDLE_EXPORT, ref=ref, target_type=TARGET_TRADE,
                       target_id=pair["b"].did, cap=cap, needs_reshare=True)
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"
        d2 = gate.judge(ACTION_BUNDLE_EXPORT, ref=ref, target_type=TARGET_TRADE,
                        target_id=pair["b"].did, cap=cap, needs_reshare=False)
        assert d2["allowed"]

        export_bundle(
            tmp_path / "bundle",
            [{"ref8": ref[:8], "name": "合同.txt", "mime": "text/plain",
              "path": "/", "summary": "",
              "data": PII_TEXT.encode(),
              "view_kind": "record_view",
              "view_digest": "sha256:" + "b" * 64,
              "proof": {"mode": "view", "pii_masked": 1,
                        "pii_types": ["MOBILE"], "reversible": False,
                        "risk_level": "low"}}],
            sender_did=pair["a"].did, recipient_did=pair["b"].did,
            master_key=pair["a"].get_master_key(),
            license_terms={"purpose": "analysis", "uses": 1, "no_reshare": True},
            cap=cap,
        )

        res = import_bundle(tmp_path / "bundle", pair["b"].get_master_key(),
                            pair["b"].did)
        ingress = IngressPort(b_vault, InternalPort(b_udi),
                              local_did=pair["b"].did)
        written = ingress.accept(res["envelope"], res["payloads"])
        meta = b_vault.get_meta(written[0]["ref"])
        assert meta["egress_policy"] == "gated"
        assert "no-reshare" in meta["tags"]
        assert res["envelope"]["license"]["no_reshare"] is True
        assert b_udi.read(written[0]["ref"]) == PII_TEXT.encode()

        # 入站数据不许再转发：B 给自己签一张允许再分发的 lease 也没用，
        # 因为拦住它的是数据侧的标签，不是凭证。
        b_gate = EgressGate(b_vault, pair["b"].get_master_key())
        d = b_gate.judge(ACTION_BUNDLE_EXPORT, ref=written[0]["ref"],
                         target_type=TARGET_TRADE, target_id=pair["a"].did,
                         needs_reshare=True)
        assert not d["allowed"]
        assert d["reason_code"] == "E_RESHARE_FORBIDDEN"
