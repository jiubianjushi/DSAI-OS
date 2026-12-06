"""DSAI-OS 交易期 — CLI 演示整合测试

验证 `trade market demo` / `trade broker demo` / `trade fed demo` 走 TradeBroker
全闭环（合规 → 挂牌 → 撮合 → 清算 → 交付），以及授权校验、拦截路径不抛异常。
"""

from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault


def _app(tmp_path):
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / "seller"))
    s.register("pw")
    d = tmp_path / "vault"
    d.mkdir(exist_ok=True)
    app.identity = s
    app.vault = DataVault(d, b"0" * 32)
    return app


def _put_pii(vault):
    """写入含 PII 的数据（copy 脱敏后副本可交付）。"""
    text = "张三 手机号 13812345678，邮箱 zhangsan@example.com"
    return vault.put("contact", text.encode("utf-8"),
                     classification="sensitive", pii=["MOBILE", "EMAIL"])


class TestCliTradingIntegration:
    def test_trade_flow_copy(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        assert app._trade_flow("copy") is True

    def test_trade_flow_lease(self, tmp_path, capsys):
        app = _app(tmp_path)
        app.vault.put("note", b"hello", classification="personal", pii=[])
        assert app._trade_flow("lease", purpose="analysis", ttl=24, limit=5) is True

    def test_trade_flow_copy_blocked_no_pii(self, tmp_path, capsys):
        """无 PII 数据 copy 交易被拦（副本可逆），返回 False 而非抛异常。"""
        app = _app(tmp_path)
        app.vault.put("note", b"hello world", classification="personal", pii=[])
        assert app._trade_flow("copy") is False

    def test_market_and_broker_demo(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        app._trade_market([])
        app._trade_broker_demo(["--type", "copy"])
        app._trade_broker_demo(["--type", "lease", "--purpose", "modeling"])

    def test_broker_demo_lease_requires_purpose(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        # 缺 --purpose 应友好提示并返回，而非抛异常
        app._trade_broker_demo(["--type", "lease"])

    def test_fed_demo_with_authorization(self, tmp_path, capsys):
        app = _app(tmp_path)
        _put_pii(app.vault)
        app._trade_fed([])
