"""DSAI-OS 成熟期 — Shamir 秘密分片（2/3 门限）测试"""

import os
import json
import itertools

import pytest

from dsai.core.shamir import (
    Share,
    split_secret,
    recover_secret,
    protect_share,
    unprotect_share,
    share_to_json,
    share_from_json,
    share_to_file,
    share_from_file,
    share_to_qr_payload,
    share_from_qr_payload,
)


class TestSplitRecover:
    """拆分与恢复的核心正确性"""

    def test_2of3_any_two_recover(self):
        secret = os.urandom(32)
        shares = split_secret(secret, 2, 3, "did:dsai:test")
        assert len(shares) == 3
        for pair in itertools.combinations(shares, 2):
            assert recover_secret(list(pair)) == secret

    def test_3of5_any_three_recover(self):
        secret = os.urandom(32)
        shares = split_secret(secret, 3, 5)
        for triple in itertools.combinations(shares, 3):
            assert recover_secret(list(triple)) == secret

    def test_recover_different_order(self):
        secret = os.urandom(16)
        shares = split_secret(secret, 2, 3)
        assert recover_secret([shares[2], shares[0]]) == secret

    def test_shares_distinct_and_do_not_leak(self):
        secret = os.urandom(32)
        shares = split_secret(secret, 2, 3)
        assert len({s.value for s in shares}) == 3
        # 单份分片不含原秘密
        assert secret not in {s.value for s in shares}

    def test_single_share_insufficient(self):
        shares = split_secret(os.urandom(32), 2, 3)
        with pytest.raises(ValueError):
            recover_secret([shares[0]])

    def test_duplicate_index_rejected(self):
        shares = split_secret(os.urandom(32), 2, 3)
        with pytest.raises(ValueError):
            recover_secret([shares[0], shares[0]])

    def test_empty_secret_rejected(self):
        with pytest.raises(ValueError):
            split_secret(b"")

    def test_invalid_threshold_rejected(self):
        with pytest.raises(ValueError):
            split_secret(b"x", 1, 3)
        with pytest.raises(ValueError):
            split_secret(b"x", 4, 3)


class TestIntegrity:
    """checksum 完整性校验"""

    def test_tampered_share_fails_checksum(self):
        secret = os.urandom(32)
        shares = split_secret(secret, 2, 3)
        bad = Share(
            index=shares[0].index,
            value=bytes([shares[0].value[0] ^ 0xFF]) + shares[0].value[1:],
            threshold=2,
            total=3,
            checksum=shares[0].checksum,
        )
        with pytest.raises(ValueError, match="checksum"):
            recover_secret([bad, shares[1]])

    def test_conflicting_checksums_rejected(self):
        secret = os.urandom(32)
        a = split_secret(secret, 2, 3)
        other = split_secret(os.urandom(32), 2, 3)
        a[0].checksum = other[0].checksum  # 人为注入冲突 checksum
        with pytest.raises(ValueError, match="conflicting"):
            recover_secret([a[0], a[1]])


class TestPasswordProtection:
    """口令保护分片"""

    def test_protect_unprotect_roundtrip(self):
        share = split_secret(os.urandom(32), 2, 3)[0]
        data = protect_share(share, "pw123")
        assert unprotect_share(data, "pw123") == share

    def test_wrong_password_rejected(self):
        share = split_secret(os.urandom(32), 2, 3)[0]
        data = protect_share(share, "pw123")
        with pytest.raises(ValueError):
            unprotect_share(data, "wrong")

    def test_tampered_metadata_rejected(self):
        share = split_secret(os.urandom(32), 2, 3)[0]
        data = protect_share(share, "pw123")
        data = dict(data)
        data["i"] = 3  # 篡改序号（AAD 绑定）
        with pytest.raises(ValueError):
            unprotect_share(data, "pw123")

    def test_empty_password_rejected(self):
        share = split_secret(os.urandom(32), 2, 3)[0]
        with pytest.raises(ValueError):
            protect_share(share, "")

    def test_protected_value_is_encrypted(self):
        secret = os.urandom(32)
        share = split_secret(secret, 2, 3)[0]
        data = protect_share(share, "pw123")
        # 密文负载不含明文分片值
        assert share.value not in data["p"].encode()


class TestSerialization:
    """载体序列化（JSON / 文件 / QR 载荷）"""

    def test_json_roundtrip(self):
        share = split_secret(os.urandom(32), 2, 3, "did:dsai:x")[0]
        text = share_to_json(share, "pw123")
        assert share_from_json(text, "pw123") == share

    def test_file_roundtrip(self, tmp_path):
        share = split_secret(os.urandom(32), 2, 3, "did:dsai:x")[0]
        path = tmp_path / "share-1.share"
        share_to_file(share, "pw123", path)
        assert path.is_file()
        assert share_from_file(path, "pw123") == share

    def test_qr_payload_roundtrip(self):
        share = split_secret(os.urandom(32), 2, 3, "did:dsai:x")[0]
        payload = share_to_qr_payload(share, "pw123")
        assert share_from_qr_payload(payload, "pw123") == share
        # 紧凑载荷较小（适合二维码）
        assert len(payload) < 400

    def test_full_recovery_flow(self, tmp_path):
        """端到端：拆分 → 写文件 → 任意 2 份文件恢复。"""
        secret = os.urandom(32)
        shares = split_secret(secret, 2, 3, "did:dsai:flow")
        paths = []
        for s in shares:
            p = tmp_path / f"s{s.index}.share"
            share_to_file(s, "recovery-pw", p)
            paths.append(p)

        # 用 1、3 两份恢复
        recovered = recover_secret([
            share_from_file(paths[0], "recovery-pw"),
            share_from_file(paths[2], "recovery-pw"),
        ])
        assert recovered == secret

    def test_file_wrong_password(self, tmp_path):
        share = split_secret(os.urandom(32), 2, 3)[0]
        path = tmp_path / "s.share"
        share_to_file(share, "right", path)
        with pytest.raises(ValueError):
            share_from_file(path, "wrong")
