#!/usr/bin/env python3
"""模型下载的出站数据规则：只带 URL 与 UA，代理要真的起作用。

模型下载是全系统唯二的联网动作之一（另一处是网页归档）。用户要求「联网时的
数据交互规则要能查、代理机制要起作用」，所以这里做两件事：

1. **逐项断言请求头**——不是看代码觉得它干净，而是抓下来看。
2. **证明代理真的被使用**——配置被读到不算数，请求真的到了代理才算。
"""

import http.server
import os
import socketserver
import threading
import urllib.error
from pathlib import Path

import pytest

from dsai.ai.model_store import (
    USER_AGENT,
    ModelStore,
    build_opener,
    proxy_for,
)


# --------------------------------------------------------------------------
# 抓包用的假服务器
# --------------------------------------------------------------------------

class _Recorder(http.server.BaseHTTPRequestHandler):
    """把收到的请求行与请求头记下来，然后回一小段字节。"""

    seen: list = []

    def do_GET(self):                                  # noqa: N802
        _Recorder.seen.append({
            "path": self.path,
            "headers": {k: v for k, v in self.headers.items()},
        })
        body = b"x" * 16
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def recorder():
    _Recorder.seen = []
    srv = socketserver.TCPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv, f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture(autouse=True)
def _no_ambient_proxy(monkeypatch):
    """测试环境里装的全局代理会干扰抓包；显式直连（空串）也顺带验证语义。"""
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DSAI_PROXY", "")


# --------------------------------------------------------------------------
# 请求头
# --------------------------------------------------------------------------

def test_download_request_carries_nothing_but_user_agent(recorder, tmp_path):
    """请求里只有 UA。没有 ref、没有统计、没有 DID、没有 Cookie。"""
    srv, base = recorder
    store = ModelStore(tmp_path)
    dest = tmp_path / "weights.bin"

    store._fetch(base + "/model.safetensors", dest, 16)

    assert len(_Recorder.seen) == 1
    headers = _Recorder.seen[0]["headers"]
    lowered = {k.lower(): v for k, v in headers.items()}

    # 只允许协议栈自己加的头（Host / Accept-Encoding / Connection / Content-Length）
    allowed = {"host", "accept-encoding", "connection", "content-length",
               "user-agent"}
    assert set(lowered) <= allowed, f"多带了请求头: {set(lowered) - allowed}"

    assert lowered["user-agent"] == USER_AGENT

    # 任何用户数据的痕迹都不该出现
    blob = repr(headers).lower()
    for leak in ("cookie", "authorization", "referer", "x-dsai", "did:dsai"):
        assert leak not in blob


def test_user_agent_carries_no_version():
    """版本号是可追踪指纹，而排查问题并不需要它（真实版本在 dsai --version）。"""
    assert USER_AGENT == "dsai-os"
    assert not any(ch.isdigit() for ch in USER_AGENT)


def test_download_path_only_contains_the_registry_filename(recorder, tmp_path):
    """请求路径来自注册表，不该拼进任何本地信息。"""
    srv, base = recorder
    store = ModelStore(tmp_path)
    store._fetch(base + "/qwen2.5-0.5b/model.safetensors",
                 tmp_path / "m.bin", 16)
    assert _Recorder.seen[0]["path"] == "/qwen2.5-0.5b/model.safetensors"


# --------------------------------------------------------------------------
# 代理
# --------------------------------------------------------------------------

def test_proxy_precedence():
    assert proxy_for("https://a/x", {"DSAI_PROXY": "http://p:1"}) == ("http://p:1", True)
    assert proxy_for("https://a/x", {"HTTPS_PROXY": "http://p:2"}) == ("http://p:2", False)
    assert proxy_for("https://a/x", {"ALL_PROXY": "socks5://p:3"})[0] == "socks5://p:3"
    assert proxy_for("https://a/x", {}) == (None, False)


def test_protocol_specific_variable_wins_over_all_proxy():
    env = {"HTTPS_PROXY": "http://https-proxy:1", "ALL_PROXY": "http://all:9"}
    assert proxy_for("https://a/x", env)[0] == "http://https-proxy:1"
    # http 目标不该被 HTTPS_PROXY 影响
    assert proxy_for("http://a/x", env)[0] == "http://all:9"


def test_empty_dsai_proxy_means_explicit_direct():
    """「我不想走代理」和「我没配代理」是两件事：空串要压掉其他环境变量。"""
    env = {"DSAI_PROXY": "", "HTTPS_PROXY": "http://p:1", "ALL_PROXY": "http://p:2"}
    proxy, explicit = proxy_for("https://a/x", env)
    assert proxy is None and explicit is True


def test_proxy_is_actually_used(monkeypatch, tmp_path):
    """配置被读到不算数——请求真的到了代理才算。

    目标域名故意用 ``.invalid``（DNS 保证解析失败）。如果没走代理，
    这里会直接抛网络异常；走通了就说明代理链路是活的。
    """
    _Recorder.seen = []
    srv = socketserver.TCPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    proxy = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        monkeypatch.setenv("DSAI_PROXY", proxy)
        store = ModelStore(tmp_path)
        dest = tmp_path / "via-proxy.bin"
        store._fetch("http://model.invalid/weights.bin", dest, 16)

        assert _Recorder.seen, "请求没有经过代理"
        # 走代理时请求行是绝对 URL，这正是「代理确实在工作」的证据
        assert _Recorder.seen[0]["path"] == "http://model.invalid/weights.bin"
        assert dest.exists() and dest.stat().st_size == 16
    finally:
        srv.shutdown()
        srv.server_close()


def test_direct_mode_does_not_touch_proxy(monkeypatch, recorder, tmp_path):
    """显式直连时不能被环境里的代理劫走。"""
    srv, base = recorder
    monkeypatch.setenv("DSAI_PROXY", "")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")   # 指向一个必然失败的地方
    store = ModelStore(tmp_path)
    store._fetch(base + "/ok.bin", tmp_path / "ok.bin", 16)
    assert _Recorder.seen[0]["path"] == "/ok.bin"            # 相对路径 = 直连


def test_build_opener_returns_callable_for_both_modes(monkeypatch):
    assert build_opener("https://a/x") is not None
    monkeypatch.setenv("DSAI_PROXY", "http://p:1")
    assert build_opener("https://a/x") is not None
