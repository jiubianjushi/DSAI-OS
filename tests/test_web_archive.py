"""网页归档（v3 P3）——SSRF 防护与入库语义。

这里测的全是**不能靠代码注释保证的东西**：内网打不打得穿、重定向会不会绕过、
Cookie 会不会被顺手带出去、抓到的正文是不是真的变成了一条可销毁的条目。

判定层（``check_target``）用注入的解析器测；传输层（``_http_get``）对着真实的
本地 HTTP 服务测——前者证明「策略拒绝了」，后者证明「拒绝不是因为连不上」。
"""

import http.server
import threading

import pytest

from dsai.core import webarchive as W

PUBLIC = "93.184.216.34"


def _pub(host, port):
    return [PUBLIC]


def _transport(status=200, headers=None, body=b"", truncated=False):
    """假的传输层：只返回预置响应，不发任何网络请求。"""
    def transport(target, timeout, max_bytes):
        return {
            "status": status,
            "headers": headers if headers is not None
            else {"content-type": "text/html; charset=utf-8"},
            "body": body,
            "truncated": truncated,
        }
    return transport


HTML_DOC = (
    "<html><head><title>产品 &amp; 设计</title>"
    "<style>body{color:red}</style></head>"
    "<body><!-- 注释不该出现 -->"
    "<script>alert('不该出现')</script>"
    "<h1>标题</h1><p>第一段</p><p>第二段&nbsp;结束</p>"
    "<img src=x onerror=alert(1)></body></html>"
).encode("utf-8")


# ---- 目标判定矩阵 ----

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/",
    "http://127.0.0.1:8080/api/write/rm",
    "http://10.0.0.1/",
    "http://172.16.0.9/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",     # 云元数据端点
    "http://0.0.0.0/",
    "http://100.64.0.1/",                            # CGNAT：私有但不是 is_private
    "http://[::1]/",
    "http://[fe80::1]/",
    "http://[::ffff:127.0.0.1]/",                    # IPv4 映射地址不能绕过
])
def test_blocked_literal_targets(url):
    with pytest.raises(W.ArchiveError) as exc:
        W.check_target(url, resolver=_pub)
    assert exc.value.code == "E_TARGET_BLOCKED"


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://example.com/x",
    "javascript:alert(1)",
    "data:text/html,<b>x</b>",
    "gopher://example.com/",
])
def test_blocked_schemes(url):
    with pytest.raises(W.ArchiveError) as exc:
        W.check_target(url, resolver=_pub)
    assert exc.value.code == "E_TARGET_BLOCKED"


def test_rejects_credentials_in_url():
    with pytest.raises(W.ArchiveError, match="用户名或密码"):
        W.check_target("http://user:pw@example.com/", resolver=_pub)


def test_localhost_blocked_by_real_resolver():
    """真的解析 localhost：127.0.0.1 或 ::1，两条都得拒。"""
    with pytest.raises(W.ArchiveError) as exc:
        W.check_target("http://localhost:8000/")
    assert exc.value.code == "E_TARGET_BLOCKED"


def test_dns_rebinding_mixed_answers_rejected():
    """解析同时给公网和内网时**整体拒绝**，不是挑一个能用的。"""
    with pytest.raises(W.ArchiveError, match="DNS rebinding|回环"):
        W.check_target("http://evil.example/",
                       resolver=lambda h, p: [PUBLIC, "127.0.0.1"])


def test_dns_pointing_into_lan_rejected():
    with pytest.raises(W.ArchiveError, match="私有网段"):
        W.check_target("http://intranet.example/",
                       resolver=lambda h, p: ["192.168.0.5"])


def test_public_target_allowed_and_path_kept():
    target = W.check_target("https://example.com/a/b?q=1&r=2", resolver=_pub)
    assert target.ip == PUBLIC
    assert target.port == 443
    assert target.path == "/a/b?q=1&r=2"
    assert target.host_header == "example.com"


# ---- 重定向 ----

def test_redirect_to_internal_is_rejected():
    def transport(target, timeout, max_bytes):
        if target.host == "example.com":
            return {"status": 302,
                    "headers": {"location": "http://10.0.0.1/admin"},
                    "body": b"", "truncated": False}
        raise AssertionError("不该连到内网: " + target.ip)

    with pytest.raises(W.ArchiveError) as exc:
        W.fetch("https://example.com/", resolver=_pub, transport=transport)
    assert exc.value.code == "E_TARGET_BLOCKED"


def test_redirect_chain_limit():
    def transport(target, timeout, max_bytes):
        return {"status": 301, "headers": {"location": "/next"},
                "body": b"", "truncated": False}

    with pytest.raises(W.ArchiveError, match="重定向超过"):
        W.fetch("https://example.com/", resolver=_pub, transport=transport)


def test_redirect_without_location_is_an_error():
    def transport(target, timeout, max_bytes):
        return {"status": 302, "headers": {}, "body": b"", "truncated": False}

    with pytest.raises(W.ArchiveError, match="Location"):
        W.fetch("https://example.com/", resolver=_pub, transport=transport)


def test_three_redirects_are_followed():
    hops = {"n": 0}

    def transport(target, timeout, max_bytes):
        hops["n"] += 1
        if hops["n"] <= 3:
            return {"status": 302, "headers": {"location": "/hop"},
                    "body": b"", "truncated": False}
        return {"status": 200,
                "headers": {"content-type": "text/html; charset=utf-8"},
                "body": HTML_DOC, "truncated": False}

    result = W.fetch("https://example.com/", resolver=_pub, transport=transport)
    assert len(result["redirects"]) == 3
    assert result["title"] == "产品 & 设计"


# ---- 正文提取 ----

def test_extract_text_drops_script_style_comment():
    result = W.fetch("https://example.com/", resolver=_pub,
                     transport=_transport(body=HTML_DOC))
    text = result["text"]
    assert "标题" in text and "第一段" in text
    assert "alert" not in text
    assert "color:red" not in text
    assert "注释" not in text
    assert result["title"] == "产品 & 设计"


def test_extract_text_plain_content_type():
    result = W.fetch("https://example.com/raw", resolver=_pub,
                     transport=_transport(
                         headers={"content-type": "text/plain; charset=gb18030"},
                         body="纯文本正文".encode("gb18030")))
    assert result["text"] == "纯文本正文"


def test_binary_content_is_refused():
    with pytest.raises(W.ArchiveError, match="只归档文本内容"):
        W.fetch("https://example.com/x.pdf", resolver=_pub,
                transport=_transport(headers={"content-type": "application/pdf"},
                                     body=b"%PDF-1.7"))


# ---- 真实传输层（本地 HTTP 服务）----

class _Recorder:
    requests = []


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        _Recorder.requests.append({k.lower(): v for k, v in self.headers.items()})
        if self.path.startswith("/big"):
            body = b"a" * 10000
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(HTML_DOC)))
        self.send_header("Set-Cookie", "session=should-not-be-resent")
        self.end_headers()
        self.wfile.write(HTML_DOC)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    _Recorder.requests = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def test_live_local_server_is_unreachable_through_fetch(local_server):
    """真实跑着的本机服务：``fetch`` 必须拒，且是在**连之前**拒。"""
    for url in (f"http://127.0.0.1:{local_server}/",
                f"http://localhost:{local_server}/"):
        with pytest.raises(W.ArchiveError) as exc:
            W.fetch(url, timeout=3)
        assert exc.value.code == "E_TARGET_BLOCKED"
    assert _Recorder.requests == []      # 一次请求都没发出去


def test_transport_primitive_works_but_policy_does_not(local_server):
    """同一条链路：原语能通，说明上面的拒绝是策略而不是「连不上」。"""
    target = W.Target("http", "127.0.0.1", local_server, "127.0.0.1", "/", "x")
    resp = W._http_get(target, timeout=5, max_bytes=1024)
    assert resp["status"] == 200
    assert b"<html>" in resp["body"]


def test_transport_sends_no_cookie_or_referer(local_server):
    target = W.Target("http", "127.0.0.1", local_server, "127.0.0.1", "/", "x")
    W._http_get(target, timeout=5, max_bytes=4096)
    sent = _Recorder.requests[-1]
    assert "cookie" not in sent
    assert "referer" not in sent
    assert "authorization" not in sent
    assert sent["host"] == f"127.0.0.1:{local_server}"


def test_transport_truncates_oversized_body(local_server):
    """5MB 上限在传输层就生效：多读 1 字节判断超限，然后截断。"""
    target = W.Target("http", "127.0.0.1", local_server, "127.0.0.1", "/big", "x")
    resp = W._http_get(target, timeout=5, max_bytes=256)
    assert len(resp["body"]) == 256
    assert resp["truncated"] is True


# ---- 入库（真 vault）----

PW = "archive-test-pw-31"


def _build(tmp_path, monkeypatch, enable=True):
    """最小可用的真 app：真身份、真 vault、真命令层（不打桩）。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from dsai.cli import DSAIOS
    from dsai.cli_contract import parse_global
    from dsai.core import settings as S
    from dsai.core.identity import SovereignIdentity

    application = DSAIOS(parse_global(["archive"]))
    identity = SovereignIdentity(str(tmp_path / ".dsai"))
    identity.register(PW)
    application._unlock(identity, PW)
    if enable:
        S.apply(identity, {"interconnect.archive_enabled": True}, password=PW)
    return application, identity


@pytest.fixture
def app(tmp_path, monkeypatch):
    application, _ = _build(tmp_path, monkeypatch, enable=True)
    return application


def test_archive_stores_an_ordinary_encrypted_item(app):
    result = W.archive(app, "https://example.com/doc?id=1", resolver=_pub,
                       transport=_transport(body=HTML_DOC))
    meta = app.vault.get_meta(result["ref"])
    assert meta["path"] == "/网页"
    assert meta["name"].endswith(".txt")
    assert result["policy"] == "gated"
    assert meta["egress_policy"] == "gated"

    body = app.vault.get(result["ref"]).decode("utf-8")
    assert "来源: https://example.com/doc?id=1" in body
    assert "第一段" in body


def test_archive_audit_records_host_only(app):
    result = W.archive(app, "https://example.com/private?id=secret-token",
                       resolver=_pub, transport=_transport(body=HTML_DOC))
    entries = app.vault.audit_log(limit=20)
    actions = [(e["action"], e.get("details") or "") for e in entries]
    assert ("ARCHIVE", "host=example.com") in actions
    # URL 的路径与查询串可能带 token，审计里不该出现
    assert all("secret-token" not in detail for _, detail in actions)


def test_archive_requires_the_interconnect_switch(tmp_path, monkeypatch):
    application, _ = _build(tmp_path, monkeypatch, enable=False)
    with pytest.raises(W.ArchiveError) as exc:
        W.archive(application, "https://example.com/", resolver=_pub,
                  transport=_transport(body=HTML_DOC))
    assert exc.value.code == "E_ARCHIVE_DISABLED"


def test_archive_refuses_offline(app):
    app.opts.offline = True
    try:
        with pytest.raises(W.ArchiveError, match="--offline"):
            W.archive(app, "https://example.com/", resolver=_pub,
                      transport=_transport(body=HTML_DOC))
    finally:
        app.opts.offline = False


def test_archive_explicit_policy_wins(app):
    result = W.archive(app, "https://example.com/", policy="never",
                       resolver=_pub, transport=_transport(body=HTML_DOC))
    assert app.vault.get_meta(result["ref"])["egress_policy"] == "never"


def test_archive_follows_never_default(app):
    """设置把默认策略收到 never 时，新抓的网页也一并收严。"""
    from dsai.core import settings as S
    S.apply(app.identity, {"security.default_egress_policy": "never"},
            password=PW)
    result = W.archive(app, "https://example.com/", resolver=_pub,
                       transport=_transport(body=HTML_DOC))
    assert result["policy"] == "never"


def test_archive_without_body_text_is_an_error(app):
    with pytest.raises(W.ArchiveError, match="没有从页面提取到正文"):
        W.archive(app, "https://example.com/", resolver=_pub,
                  transport=_transport(body=b"<html><body> </body></html>"))


# ---- 命令层 ----

def test_put_accepts_policy_flag(app, tmp_path):
    src = tmp_path / "note.txt"
    src.write_text("hello", encoding="utf-8")
    data = app._dispatch(["put", str(src), "--policy", "never",
                          "--path", "/"], capture=True)
    assert data["policy"] == "never"
    assert app.vault.get_meta(data["ref"])["egress_policy"] == "never"


def test_put_rejects_unknown_policy(app, tmp_path):
    from dsai.cli_contract import CliError
    src = tmp_path / "note.txt"
    src.write_text("hello", encoding="utf-8")
    with pytest.raises(CliError) as exc:
        app._dispatch(["put", str(src), "--policy", "wide-open"], capture=True)
    assert exc.value.code == "E_USAGE"


def test_cli_archive_blocks_internal_target(app):
    from dsai.cli_contract import CliError
    with pytest.raises(CliError) as exc:
        app._dispatch(["archive", "http://169.254.169.254/latest/"], capture=True)
    assert exc.value.code == "E_TARGET_BLOCKED"


def test_cli_archive_when_disabled(tmp_path, monkeypatch):
    from dsai.cli_contract import CliError
    application, _ = _build(tmp_path, monkeypatch, enable=False)
    with pytest.raises(CliError) as exc:
        application._dispatch(["archive", "https://example.com/"], capture=True)
    assert exc.value.code == "E_ARCHIVE_DISABLED"


def test_ui_endpoint_maps_blocked_to_403(app):
    from dsai.ui_server import ApiError, UiServer
    server = UiServer(app)
    with pytest.raises(ApiError) as exc:
        server._archive("http://127.0.0.1:8000/api/write/rm", None, None, None)
    assert exc.value.status == 403
    assert exc.value.code == "E_TARGET_BLOCKED"


def test_archive_rejects_unknown_policy(app):
    with pytest.raises(W.ArchiveError) as exc:
        W.archive(app, "https://example.com/", policy="wide-open",
                  resolver=_pub, transport=_transport(body=HTML_DOC))
    assert exc.value.code == "E_USAGE"


def test_archive_rejects_bad_target_dir(app):
    with pytest.raises(W.ArchiveError) as exc:
        W.archive(app, "https://example.com/", path="../../escape",
                  resolver=_pub, transport=_transport(body=HTML_DOC))
    assert exc.value.code == "E_USAGE"


def test_archive_rejects_unknown_policy(app):
    with pytest.raises(W.ArchiveError) as exc:
        W.archive(app, "https://example.com/", policy="wide-open",
                  resolver=_pub, transport=_transport(body=HTML_DOC))
    assert exc.value.code == "E_USAGE"


def test_archive_rejects_bad_target_dir(app):
    with pytest.raises(W.ArchiveError) as exc:
        W.archive(app, "https://example.com/", path="../../escape",
                  resolver=_pub, transport=_transport(body=HTML_DOC))
    assert exc.value.code == "E_USAGE"
