#!/usr/bin/env python3
"""v0.7.0 门面：本地只读 Web UI 的接口与安全边界。

这些测试盯的是**不能说谎的地方**：token 有效性、Host 校验、只读、路径穿越、
明文预览的范围。界面好不好看没法自动测，但「谁能读到什么」必须能测。
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

REPO = Path(__file__).resolve().parent.parent
PASSWORD = "ui-test-password-77"


def _env(home: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "DSAI_PASSWORD"}
    env.update(HOME=str(home), USERPROFILE=str(home),
               PYTHONIOENCODING="utf-8", DSAI_PASSWORD=PASSWORD)
    return env


def _run(home: Path, *args):
    return subprocess.run([sys.executable, "dsai.py", *args], cwd=str(REPO),
                          env=_env(home), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


class Ui:
    """一次真实启动的 UI 进程 + 若干断言用的请求包装。"""

    def __init__(self, home: Path, extra=()):
        self.home = home
        self.proc = subprocess.Popen(
            [sys.executable, "dsai.py", "ui", "--port", "0", "--no-browser",
             "--idle", "5", *extra],
            cwd=str(REPO), env=_env(home), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        )
        self.url = self._wait_url()
        parts = urlsplit(self.url)
        self.base = f"http://{parts.netloc}"
        self.token = parse_qs(parts.query)["t"][0]

    def _wait_url(self) -> str:
        deadline = time.time() + 90
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            if "http://127.0.0.1:" in line:
                return line.strip()
        self.proc.kill()
        err = self.proc.stderr.read()
        raise AssertionError(f"UI 未能启动: {err[:800]}")

    def get(self, path: str, token=None, cookie=None, host=None):
        req = urllib.request.Request(self.base + path)
        if token is not None:
            req.add_header("X-DSAI-Token", token)
        if cookie is not None:
            req.add_header("Cookie", cookie)
        if host is not None:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def raw_get(self, path: str, headers: dict = None):
        """不跟随重定向的请求：302 与 Set-Cookie 必须能被看见。"""
        import http.client
        host, port = urlsplit(self.base).hostname, urlsplit(self.base).port
        conn = http.client.HTTPConnection(host, port, timeout=10)
        try:
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def data(self, path: str, **kw):
        status, _, body = self.get(path, token=self.token, **kw)
        assert status == 200, f"{path} -> {status}: {body[:300]!r}"
        return json.loads(body)["data"]

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    home = tmp_path_factory.mktemp("ui-home")
    assert _run(home, "--json", "stats").returncode == 0
    docs = home / "docs"
    docs.mkdir()
    (docs / "季度报告.md").write_text("# 季度报告\n第二行内容\n", encoding="utf-8")
    (docs / "todo.txt").write_text("买牛奶\n", encoding="utf-8")
    blob = home / "image.bin"
    blob.write_bytes(bytes(range(256)) * 8)
    for f in (docs / "季度报告.md", docs / "todo.txt", blob):
        res = _run(home, "--json", "put", str(f) if f.parent == home
                   else str(f), "--path", "/docs")
        assert res.returncode == 0, res.stdout[-400:]

    server = Ui(home)
    yield server
    server.close()


# ---- 安全边界 ----

def test_api_requires_token(ui):
    status, _, body = ui.get("/api/stats")
    assert status == 401
    assert json.loads(body)["error"]["code"] == "E_AUTH"


def test_wrong_token_rejected(ui):
    status, _, _ = ui.get("/api/stats", token="x" * 43)
    assert status == 401


def test_host_header_must_be_loopback(ui):
    """DNS rebinding：恶意域名指向 127.0.0.1 时 Host 会变，必须拒绝。"""
    status, _, body = ui.get("/api/stats", token=ui.token, host="evil.example")
    assert status == 403
    assert json.loads(body)["error"]["code"] == "E_HOST_NOT_ALLOWED"


def test_read_only_rejects_writes(ui):
    for method in ("POST", "PUT", "DELETE"):
        req = urllib.request.Request(ui.base + "/api/stats", data=b"{}",
                                     method=method)
        req.add_header("X-DSAI-Token", ui.token)
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=10)
        assert exc.value.code == 405
        payload = json.loads(exc.value.read())
        assert payload["error"]["code"] == "E_READ_ONLY"


def test_index_sets_httponly_cookie_and_strips_token(ui):
    """URL 里的 token 必须换成 HttpOnly cookie，且跳转到不带 token 的地址。"""
    status, headers, _ = ui.raw_get(f"/?t={ui.token}")
    assert status == 302
    assert headers.get("Location") == "/"
    cookie = headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert ui.token in cookie


def test_index_without_token_is_401(ui):
    status, _, body = ui.get("/")
    assert status == 401
    assert b"<html" in body.lower()


# ---- 只读视图 ----

def test_tree_returns_dirs_and_items(ui):
    data = ui.data("/api/tree?path=/docs")
    assert data["path"] == "/docs"
    names = {i["name"] for i in data["items"]}
    assert {"季度报告.md", "todo.txt", "image.bin"} <= names
    assert data["count"] == len(data["items"])


def test_ls_traversal_rejected(ui):
    """``..`` 不能穿越到根目录之外（vpath 已有规则，UI 不能绕过）。"""
    status, _, body = ui.get("/api/tree?path=/../etc", token=ui.token)
    assert status in (400, 404), body[:200]


def test_inspect_exposes_preview_capability(ui):
    tree = ui.data("/api/tree?path=/docs")
    ref = next(i["ref"] for i in tree["items"] if i["name"] == "季度报告.md")
    item = ui.data(f"/api/item?ref={ref}")
    assert item["previewable"] is True
    assert item["preview_note"] == ""
    assert item["path"] == "/docs"
    assert isinstance(item["audit"], list) and item["audit"]
    assert any(a["action"] in ("CREATE", "READ", "PREVIEW") for a in item["audit"])
    assert "content" not in item and "text" not in item   # 元数据端点不夹带明文


def test_binary_item_is_not_previewable(ui):
    tree = ui.data("/api/tree?path=/docs")
    ref = next(i["ref"] for i in tree["items"] if i["name"] == "image.bin")
    item = ui.data(f"/api/item?ref={ref}")
    assert item["previewable"] is False
    assert "二进制" in item["preview_note"]
    text = ui.data(f"/api/item/text?ref={ref}")
    assert text["binary"] is True
    assert text["text"] == ""


def test_preview_returns_text_and_logs_access(ui):
    tree = ui.data("/api/tree?path=/docs")
    ref = next(i["ref"] for i in tree["items"] if i["name"] == "todo.txt")
    text = ui.data(f"/api/item/text?ref={ref}")
    assert "买牛奶" in text["text"]
    assert text["truncated"] is False
    # 预览会留痕：本机读明文也该有审计记录
    item = ui.data(f"/api/item?ref={ref}")
    assert any(a["action"] == "PREVIEW" for a in item["audit"])


def test_preview_respects_byte_limit(ui):
    tree = ui.data("/api/tree?path=/docs")
    ref = next(i["ref"] for i in tree["items"] if i["name"] == "季度报告.md")
    text = ui.data(f"/api/item/text?ref={ref}&bytes=8")
    assert text["truncated"] is True
    assert len(text["text"].encode("utf-8")) <= 8


def test_missing_ref_is_404(ui):
    status, _, body = ui.get("/api/item?ref=deadbeefdeadbeef", token=ui.token)
    assert status == 404
    assert json.loads(body)["error"]["code"] == "E_NOT_FOUND"


def test_search_and_timeline(ui):
    found = ui.data("/api/search?q=" + quote("季度"))
    assert found["count"] >= 1
    tl = ui.data("/api/timeline?limit=50")
    assert tl["count"] >= 3
    assert sum(g["count"] for g in tl["groups"]) == tl["count"]
    assert all(len(g["date"]) == 10 for g in tl["groups"])


def test_status_is_read_only_summary(ui):
    st = ui.data("/api/status")
    assert st["version"]
    assert st["stats"]["total_items"] == 3
    assert set(st["egress"]) == {"open", "gated", "never"}
    assert st["llm"]["tier"] in ("l0", "l1", "l2")
    assert "configured" in st["sync"]
    # 状态页是给人看的摘要，不该把主密钥、DID 之外的凭据带出来
    assert "master_key" not in json.dumps(st)


def test_unknown_api_is_404(ui):
    status, _, body = ui.get("/api/nope", token=ui.token)
    assert status == 404
    assert json.loads(body)["error"]["code"] == "E_NOT_FOUND"


def test_search_requires_query(ui):
    status, _, body = ui.get("/api/search", token=ui.token)
    assert status == 400
    assert json.loads(body)["error"]["code"] == "E_USAGE"


def test_static_assets_are_self_contained(ui):
    """页面不许引用外部 CDN：CSP 是 default-src 'self'，外链会直接不加载。"""
    status, headers, html = ui.get("/", cookie=f"dsai_ui={ui.token}")
    assert status == 200
    text = html.decode("utf-8")
    assert "/app.js" in text and "/app.css" in text
    assert "http://" not in text.replace("http://www.w3.org", "")
    assert "https://" not in text

    for path, ctype in (("/app.css", "text/css"), ("/app.js", "javascript")):
        s, h, body = ui.get(path, token=ui.token)
        assert s == 200 and ctype in h.get("Content-Type", "")
        assert len(body) > 500

    csp = headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    assert headers.get("X-Frame-Options") == "DENY"


# ---- 启动参数 ----

def test_short_token_refused(tmp_path):
    res = _run(tmp_path, "ui", "--token", "abc", "--no-browser")
    assert res.returncode == 2
    assert "16" in (res.stdout + res.stderr)


def test_bad_port_refused(tmp_path):
    res = _run(tmp_path, "ui", "--port", "70000")
    assert res.returncode == 2


def test_json_mode_refused(tmp_path):
    res = _run(tmp_path, "--json", "ui")
    assert res.returncode == 2
    assert "长驻" in (res.stdout + res.stderr)


def test_cannot_bind_external_address():
    """接口层面就不给「绑 0.0.0.0」这条路，而不是靠文档劝阻。"""
    sys.path.insert(0, str(REPO))
    from dsai.ui_server import UiServer
    with pytest.raises(ValueError):
        UiServer(app=None, host="0.0.0.0")


def test_idle_timeout_shuts_down():
    sys.path.insert(0, str(REPO))
    from dsai.ui_server import UiServer

    server = UiServer(app=object(), port=0, idle_timeout=0.3)
    server.start(background=True)
    port = server.port
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not server._closing.is_set():
            time.sleep(0.05)
        assert server._closing.is_set(), "空闲超时未触发关闭"
    finally:
        server.stop()
    with pytest.raises(OSError):
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            pass
