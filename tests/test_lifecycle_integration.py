"""DSAI-OS 六阶段端到端整合测试

聚焦「跨阶段数据流闭环」——单阶段内部加固无法暴露的断裂：

1. **删除路径统一**：成长期 ``rm`` 命令与消亡期 ``Shredder`` 同一不可逆销毁语义
   （tombstone 审计留痕），不再有「rm 删了但无指纹、凭证悬空」的双轨。
2. **AI 能力阶梯双向联动**（成熟期 ↔ 消亡期）：数据量增加解锁、删除/归档后
   **回退**（决策 #1「随数据量自动解锁」的另一半——数据没了，能力阶梯应回落）。
3. **rm 拒绝活跃授权**：有在途 lease 的数据须走 ``oblivion obliterate``
   端到端遗忘（撤销凭证 + 销毁），普通 rm 拦截凭证悬空。
"""

import pytest

from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.extinction import Shredder
from dsai.trading.lease import LeaseManager


def _app(tmp_path):
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / "seller"))
    s.register("pw")
    d = tmp_path / "vault"
    d.mkdir(exist_ok=True)
    app.identity = s
    app.vault = DataVault(d, b"0" * 32)
    return app


def _fill(vault, n):
    """放入 n 条数据（每条 ref 因随机 nonce 各不相同），返回 refs。"""
    return [vault.put("note", f"data {i}".encode("utf-8"),
                      classification="personal") for i in range(n)]


def _confirm(monkeypatch, answer="y"):
    monkeypatch.setattr("builtins.input", lambda _: answer)


class TestDeleteUnifiedPath:
    def test_rm_leaves_tombstone(self, tmp_path, monkeypatch, capsys):
        """rm 删除走 Shredder，留 tombstone 审计（成长期/消亡期删除双轨已统一）。"""
        app = _app(tmp_path)
        ref = _fill(app.vault, 1)[0]
        _confirm(monkeypatch)

        app._cmd_delete(["rm", ref])

        assert app.vault.get(ref) is None
        tombstones = Shredder(app.vault).tombstones()
        assert any(t["ref"] == ref for t in tombstones)

    def test_rm_refuses_active_lease(self, tmp_path, monkeypatch, capsys):
        """有活跃授权凭证的数据，rm 拦截（凭证会悬空），须走 oblivion obliterate。

        v0.6.0 起 rm 的拒绝改为抛 ``CliError``（退出码而非静默返回），
        这样才能被 shell 感知。用户可见性由 hint 保证。
        """
        from dsai.cli_contract import CliError

        app = _app(tmp_path)
        ref = _fill(app.vault, 1)[0]
        lm = LeaseManager(
            app.identity,
            revocation_path=app.identity.data_dir / ".meta" / "revocations.json",
            usage_path=app.identity.data_dir / ".meta" / "usage.json",
            ledger_path=app.identity.data_dir / ".meta" / "leases.json",
        )
        lm.issue("did:dsai:buyer", ref, purpose="analysis", ttl_hours=24)
        _confirm(monkeypatch)

        with pytest.raises(CliError) as exc:
            app._cmd_delete(["rm", ref])

        # 数据未被删，且提示走端到端遗忘
        assert app.vault.get(ref) is not None
        assert "活跃授权凭证" in exc.value.message
        assert "oblivion obliterate" in (exc.value.hint or "")
        assert exc.value.exit_code == 1

    def test_rm_refresh_tier_after_delete(self, tmp_path, monkeypatch, capsys):
        """删除后 AI 能力阶梯随数据量回退（成熟期 ↔ 消亡期闭环）。"""
        app = _app(tmp_path)
        refs = _fill(app.vault, 50)
        app._refresh_ai()
        assert app.ai.tier == "l1"  # ≥50 条解锁轻量神经

        _confirm(monkeypatch)
        app._cmd_delete(["rm", refs[0]])

        assert app.ai.tier == "l0"  # 回落到 49 条 → 规则引擎
        assert app.ai.item_count == 49


class TestTierBidirectional:
    def test_archive_and_restore_drive_tier(self, tmp_path, monkeypatch, capsys):
        """归档移出活跃清单 → tier 回退；恢复 → tier 回升（数据量双向联动）。"""
        app = _app(tmp_path)
        refs = _fill(app.vault, 50)
        app._refresh_ai()
        assert app.ai.tier == "l1"

        app._oblivion_archive([refs[0], "--yes"])
        assert app.ai.item_count == 49
        assert app.ai.tier == "l0"

        app._oblivion_restore([refs[0], "--yes"])
        assert app.ai.item_count == 50
        assert app.ai.tier == "l1"

    def test_oblivion_destroy_drives_tier(self, tmp_path, monkeypatch, capsys):
        """oblivion destroy 销毁后 tier 回退。"""
        app = _app(tmp_path)
        refs = _fill(app.vault, 50)
        app._refresh_ai()
        assert app.ai.tier == "l1"

        app._oblivion_destroy([refs[0], "--yes"])

        assert app.ai.item_count == 49
        assert app.ai.tier == "l0"
