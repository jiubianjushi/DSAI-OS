"""CLI 短引用解析测试

CLI 展示给用户的 ref 是前 16 位 + '...'，用户复制回来常是短前缀。
验证 get / mask / summarize 行为一致：支持短前缀、精确优先、歧义拦截。
"""

from dsai.cli import DSAIOS
from dsai.core.udi import UDI
from dsai.core.vault import DataVault

KEY = b"0" * 32


def _app(tmp_path):
    app = DSAIOS()
    d = tmp_path / "vault"
    d.mkdir(exist_ok=True)
    app.vault = DataVault(d, KEY)
    app.udi = UDI(app.vault)
    return app


class TestResolveRef:
    def test_full_ref_exact(self, tmp_path):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"hello")
        assert app._resolve_ref(ref) == ref

    def test_short_prefix(self, tmp_path):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"hello")
        assert app._resolve_ref(ref[:16]) == ref
        assert app._resolve_ref(ref[:8]) == ref

    def test_unknown(self, tmp_path):
        app = _app(tmp_path)
        app.vault.put("note", b"hello")
        assert app._resolve_ref("f" * 16) is None

    def test_empty(self, tmp_path):
        app = _app(tmp_path)
        assert app._resolve_ref("") is None

    def test_ambiguous_refuses(self, tmp_path, capsys):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"hello")
        original = app.udi.find
        app.udi.find = lambda **kw: [{"ref": ref}, {"ref": ref[:16] + "a" * 48}]
        try:
            assert app._resolve_ref(ref[:8]) is None
            assert "匹配到 2 条" in capsys.readouterr().out
        finally:
            app.udi.find = original


class TestCommandsWithShortRef:
    def test_get(self, tmp_path, capsys):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"hello from short ref")
        app._cmd_get(["get", ref[:12]])
        out = capsys.readouterr().out
        assert "hello from short ref" in out
        assert "数据不存在" not in out

    def test_mask(self, tmp_path, capsys):
        app = _app(tmp_path)
        ref = app.vault.put(
            "contact", "张三 13812345678".encode("utf-8"),
            classification="sensitive", pii=["MOBILE"],
        )
        app._cmd_mask(["mask", ref[:12]])
        out = capsys.readouterr().out
        assert "数据不存在" not in out
        assert "脱敏" in out

    def test_summarize(self, tmp_path, capsys):
        app = _app(tmp_path)
        ref = app.vault.put("note", b"hello", summary="测试摘要内容")
        app._cmd_summarize(["summarize", ref[:12]])
        out = capsys.readouterr().out
        assert "测试摘要内容" in out
