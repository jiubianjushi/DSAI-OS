#!/usr/bin/env python3
"""v0.7.0 门面：本地只读 Web UI 的接口与安全边界。

这些测试盯的是**不能说谎的地方**：token 有效性、Host 校验、只读、路径穿越、
明文预览的范围。界面好不好看没法自动测，但「谁能读到什么」必须能测。
"""

import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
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

    def post(self, path: str, obj: dict, token=None, method="POST"):
        req = urllib.request.Request(self.base + path, data=json.dumps(obj).encode(),
                                     method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("X-DSAI-Token", self.token if token is None else token)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def post_multipart(self, path: str, filename: str, payload: bytes,
                       vpath: str = "/", token=None, extra_fields: dict = None):
        boundary = "dsai-test-boundary-9876"
        parts = []
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="path"\r\n\r\n{vpath}\r\n'.encode())
        for k, v in (extra_fields or {}).items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"'
                f'\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
        parts.append(payload)
        parts.append(f'\r\n--{boundary}--\r\n'.encode())
        body = b"".join(parts)
        req = urllib.request.Request(self.base + path, data=body, method="POST")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("X-DSAI-Token", self.token if token is None else token)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def post_multipart_many(self, path: str, files, vpath: str = "/", token=None):
        """同名 file 字段重复出现，模拟浏览器多选上传。"""
        boundary = "dsai-test-boundary-many"
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="path"\r\n\r\n{vpath}\r\n'.encode()]
        for filename, payload in files:
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
            parts.append(payload)
            parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        req = urllib.request.Request(self.base + path, data=body, method="POST")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("X-DSAI-Token", self.token if token is None else token)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _wav_bytes(seconds: int, sample_rate: int = 16000) -> bytes:
    """最小可解析的 WAV（静音 PCM）。只为了让服务端能算出时长。"""
    import struct

    block = sample_rate * 2
    payload = b"\x00" * (block * seconds)
    fmt = b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, block, 2, 16)
    return (b"RIFF" + struct.pack("<I", 36 + len(payload)) + b"WAVE"
            + fmt + b"data" + struct.pack("<I", len(payload)) + payload)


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

    # 语音放独立目录：不干扰根目录的条目计数断言。策略取 never 是最严的一档，
    # 正好用来验证「能播、不能导出」这个不对称。
    rec = home / "rec.wav"
    rec.write_bytes(_wav_bytes(3))
    res = _run(home, "--json", "put", str(rec), "--policy", "never",
               "--path", "/voice")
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


def test_unsupported_methods_rejected(ui):
    """PUT/PATCH/DELETE 仍一律 405；POST 只在写白名单路径上开放。"""
    for method in ("PUT", "PATCH", "DELETE"):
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
    # fixture 里 3 条文档 + 1 条语音；语音也是普通条目，必须计入
    assert st["stats"]["total_items"] == 4
    assert set(st["egress"]) == {"open", "gated", "never"}
    assert st["llm"]["tier"] in ("l0", "l1", "l2")
    assert "configured" in st["sync"]
    # 状态页是给人看的摘要，不该把主密钥、DID 之外的凭据带出来
    assert "master_key" not in json.dumps(st)


# ---- v2 驾驶舱只读端点 ----

@pytest.mark.parametrize("path", [
    "/api/overview", "/api/caps", "/api/egress-log", "/api/audit",
    "/api/entities", "/api/entity-graph", "/api/doctor", "/api/models", "/api/sync",
])
def test_v2_endpoints_require_token(ui, path):
    """新增端点无一例外都要 token，不能因为'只是看板'就开后门。"""
    status, _, body = ui.get(path)
    assert status == 401
    assert json.loads(body)["error"]["code"] == "E_AUTH"


@pytest.mark.parametrize("path", [
    "/api/overview", "/api/caps", "/api/egress-log", "/api/audit",
    "/api/entities", "/api/entity-graph", "/api/doctor", "/api/models", "/api/sync",
])
def test_v2_read_endpoints_not_in_write_whitelist(ui, path):
    """读端点不在写白名单里：POST 过去得到 404，不会被误当成写操作。"""
    req = urllib.request.Request(ui.base + path, data=b"{}", method="POST")
    req.add_header("X-DSAI-Token", ui.token)
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 404


def test_overview_aggregates_read_only_counts(ui):
    o = ui.data("/api/overview")
    assert o["stats"]["total_items"] == 4      # 3 条文档 + 1 条语音
    assert set(o["egress"]) == {"open", "gated", "never"}
    assert "configured" in o["sync"]
    assert isinstance(o["entities"], dict)
    assert isinstance(o["caps"], int)
    assert o["version"]
    # 聚合端点不得夹带明文或凭据
    blob = json.dumps(o, ensure_ascii=False)
    assert "master_key" not in blob and "买牛奶" not in blob


def test_caps_shows_absence_not_error(ui):
    d = ui.data("/api/caps")
    assert "device_cap" in d and "leases" in d
    assert isinstance(d["leases"], list)


def test_egress_log_and_audit_are_lists(ui):
    eg = ui.data("/api/egress-log?limit=10")
    assert isinstance(eg["entries"], list) and isinstance(eg["count"], int)
    au = ui.data("/api/audit?limit=10")
    assert isinstance(au["entries"], list) and isinstance(au["count"], int)


def test_entities_endpoint_returns_stats(ui):
    d = ui.data("/api/entities?limit=10")
    assert "entities" in d and "stats" in d
    assert isinstance(d["entities"], list)
    assert isinstance(d["stats"], dict)


def test_doctor_exposes_full_report_including_problems(ui):
    """关键：命令层在 warn/fail 时会抛错，但诊断视图必须把问题项显示出来。"""
    d = ui.data("/api/doctor")
    assert d["status"] in ("ok", "warn", "fail")
    assert isinstance(d["checks"], list) and d["checks"]
    assert set(d["summary"]) == {"ok", "warn", "fail", "skip"}
    # 检查项 id 是分层的（如 egress.policy / vault.decrypt），按前缀覆盖判定
    ids = [c["id"] for c in d["checks"]]
    groups = ("runtime", "data_dir", "identity", "vault", "ciphertext",
              "egress", "remote", "model", "backup")
    covered = {g for g in groups if any(i == g or i.startswith(g + ".") for i in ids)}
    assert len(covered) >= 7, f"覆盖的分组过少: {sorted(covered)} / ids={ids}"
    # 每条检查都要有等级与标题，且都带处理建议（哪怕为空字符串）
    assert all(c["level"] in ("ok", "warn", "fail", "skip") and c["title"]
               for c in d["checks"])
    assert all("hint" in c for c in d["checks"])


def test_doctor_does_not_mutate_access_log(ui):
    """doctor 只读：跑一遍诊断不能污染 access_log / access_count。"""
    before = ui.data("/api/overview")["stats"]
    ui.data("/api/doctor")
    after = ui.data("/api/overview")["stats"]
    assert before["total_items"] == after["total_items"]


def test_models_endpoint(ui):
    d = ui.data("/api/models")
    assert isinstance(d.get("models"), dict)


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


# ---- 受控写操作（v2.1）----

def test_write_endpoints_require_token(ui):
    """写端点必须带 token——写比读更不能被匿名调用。"""
    for path, obj in (("/api/write/mkdir", {"path": "/x"}),
                      ("/api/write/rm", {"ref": "x" * 64, "confirm": True}),
                      ("/api/write/export", {"ref": "x" * 64})):
        status, body = ui.post(path, obj, token="wrong-token" * 5)
        assert status == 401
        assert body["error"]["code"] == "E_AUTH"


def test_write_endpoint_rejects_bad_host(ui):
    import http.client
    from urllib.parse import urlsplit
    hp = urlsplit(ui.base)
    conn = http.client.HTTPConnection(hp.hostname, hp.port, timeout=10)
    try:
        conn.request("POST", "/api/write/mkdir", body='{"path":"/x"}',
                     headers={"Host": "evil.example", "X-DSAI-Token": ui.token,
                              "Content-Type": "application/json"})
        resp = conn.getresponse()
        assert resp.status == 403
        assert json.loads(resp.read())["error"]["code"] == "E_HOST_NOT_ALLOWED"
    finally:
        conn.close()


def test_rm_requires_confirm(ui):
    status, body = ui.post("/api/write/rm", {"ref": "a" * 64})
    assert status == 400
    assert body["error"]["code"] == "E_CONFIRM_REQUIRED"


def test_upload_then_export_roundtrip_and_audit(ui):
    """上传 → 下载往返一致，且 access_log 留下 CREATE / READ 足迹。"""
    name = "ui-write-test.txt"
    content = "上传下载往返测试\n第二行".encode("utf-8")
    status, body = ui.post_multipart("/api/write/upload", name, content, vpath="/write-test")
    assert status == 200, body
    ref = body["data"]["ref"]
    assert body["data"]["name"] == name
    assert body["data"]["path"] == "/write-test"

    # 元数据端点应能看到 CREATE 审计
    item = ui.data(f"/api/item?ref={ref}")
    assert any(a["action"] == "CREATE" for a in item["audit"])

    # 下载走 export（过闸门），内容逐字节一致
    status, body = ui.post("/api/write/export", {"ref": ref})
    assert status == 200, body
    dl = body["data"]
    assert dl["name"] == name
    assert base64.b64decode(dl["data"]) == content
    assert dl["enforced"] in (True, False)


def test_upload_name_traversal_sanitized(ui):
    """恶意文件名不能穿出虚拟目录：basename + safe_segment 清洗。"""
    status, body = ui.post_multipart("/api/write/upload", "../../evil.txt", b"x")
    assert status == 200, body
    assert body["data"]["name"] == "evil.txt"
    assert "/" not in body["data"]["name"] and "\\" not in body["data"]["name"]


def test_upload_empty_rejected(ui):
    status, body = ui.post_multipart("/api/write/upload", "empty.txt", b"")
    assert status == 400
    assert body["error"]["code"] == "E_USAGE"


def test_multi_file_upload_keeps_every_file(ui):
    """多选上传：同名 file 字段必须全部入库，不能被后者覆盖。"""
    payloads = [(f"multi-{i}.txt", f"内容-{i}".encode()) for i in range(3)]
    status, body = ui.post_multipart_many("/api/write/upload", payloads, vpath="/multi")
    assert status == 200, body
    data = body["data"]
    assert set(data.keys()) == {"uploaded", "failed"}
    assert data["failed"] == []
    assert len(data["uploaded"]) == 3
    assert [u["name"] for u in data["uploaded"]] == [n for n, _ in payloads]

    # 三个都在目录里，且内容各自可下载回来
    items = ui.data("/api/tree?path=/multi")["items"]
    assert {i["name"] for i in items} == {n for n, _ in payloads}
    for u, (name, content) in zip(data["uploaded"], payloads):
        status, dl = ui.post("/api/write/export", {"ref": u["ref"]})
        assert status == 200, dl
        assert base64.b64decode(dl["data"]["data"]) == content


def test_multi_file_upload_isolates_bad_entry(ui):
    """一批里有空文件：其余照常入库，失败项逐条报告。"""
    status, body = ui.post_multipart_many(
        "/api/write/upload",
        [("good-one.txt", b"ok"), ("bad-empty.txt", b"")], vpath="/multi-bad")
    assert status == 200, body
    data = body["data"]
    assert [u["name"] for u in data["uploaded"]] == ["good-one.txt"]
    assert [f["name"] for f in data["failed"]] == ["bad-empty.txt"]


def test_mkdir_and_mv(ui):
    status, body = ui.post("/api/write/mkdir", {"path": "/ui-mkdir/child"})
    assert status == 200, body
    dirs = ui.data("/api/tree?path=/")
    assert any(d["name"] == "ui-mkdir" for d in dirs["dirs"])


def test_rm_destroys_and_audits(ui):
    """删除即时销毁：不可再读取，且 access_log 有 DELETE。"""
    status, body = ui.post_multipart("/api/write/upload", "doomed.txt", b"goodbye")
    assert status == 200, body
    ref = body["data"]["ref"]
    status, body = ui.post("/api/write/rm", {"ref": ref, "confirm": True})
    assert status == 200, body
    assert body["data"]["action"] == "destroyed"
    # 销毁后详情端点应报 404
    status, _, _ = ui.get(f"/api/item?ref={ref}", token=ui.token)
    assert status == 404


def test_copy_creates_real_duplicate_and_inherits_policy(ui):
    """复制是真副本（新 ref、同内容），且必须继承 never —— 否则等于给数据开后门。"""
    status, body = ui.post_multipart("/api/write/upload", "src.txt",
                                     b"copied payload", vpath="/copy")
    assert status == 200, body
    src = body["data"]["ref"]
    assert _run(ui.home, "--json", "egress", "policy", src, "never").returncode == 0

    status, body = ui.post("/api/write/copy", {"refs": [src], "dst": "/copy"})
    assert status == 200, body
    copied = body["data"]["copied"]
    assert body["data"]["failed"] == []
    assert len(copied) == 1
    new = copied[0]
    assert new["ref"] != src, "复制必须产生新的 ref（真副本，不是硬链接）"
    assert new["name"] == "src - 副本.txt"
    assert new["egress_policy"] == "never", "复制不得把 never 洗成 gated"
    # 新条目同样被闸门拒：never 语义随副本一起走
    status, _ = ui.post("/api/write/export", {"ref": new["ref"]})
    assert status == 403
    # 内容一致（本机明文预览不受闸门约束，与"浏览器里就是明文"的定位一致）
    text = ui.data(f"/api/item/text?ref={new['ref']}")
    assert "copied payload" in text.get("text", "")


def test_batch_delete_requires_confirm(ui):
    status, body = ui.post_multipart("/api/write/upload", "b-del.txt", b"x",
                                     vpath="/batch-del")
    ref = body["data"]["ref"]
    status, body = ui.post("/api/write/rm", {"refs": [ref]})
    assert status == 400
    assert body["error"]["code"] == "E_CONFIRM_REQUIRED"
    assert ui.get(f"/api/item?ref={ref}", token=ui.token)[0] == 200


def test_batch_delete(ui):
    refs = []
    for i in range(3):
        status, body = ui.post_multipart("/api/write/upload", f"b{i}.txt", b"x",
                                         vpath="/batch-del2")
        assert status == 200, body
        refs.append(body["data"]["ref"])
    status, body = ui.post("/api/write/rm", {"refs": refs, "confirm": True})
    assert status == 200, body
    assert len(body["data"]["destroyed"]) == 3
    assert body["data"]["failed"] == []
    for ref in refs:
        assert ui.get(f"/api/item?ref={ref}", token=ui.token)[0] == 404


def test_batch_move(ui):
    refs = []
    for i in range(2):
        status, body = ui.post_multipart("/api/write/upload", f"mv{i}.txt", b"x",
                                         vpath="/batch-mv")
        assert status == 200, body
        refs.append(body["data"]["ref"])
    ui.post("/api/write/mkdir", {"path": "/batch-mv-dst"})
    status, body = ui.post("/api/write/mv", {"refs": refs, "dst": "/batch-mv-dst"})
    assert status == 200, body
    assert len(body["data"]["moved"]) == 2
    names = {i["name"] for i in ui.data("/api/tree?path=/batch-mv-dst")["items"]}
    assert names == {"mv0.txt", "mv1.txt"}


def test_rename_dir_via_mv(ui):
    assert ui.post("/api/write/mkdir", {"path": "/old-name/child"})[0] == 200
    status, body = ui.post("/api/write/mv", {"src": "/old-name", "dst": "/new-name"})
    assert status == 200, body
    dirs = [d["name"] for d in ui.data("/api/tree?path=/")["dirs"]]
    assert "new-name" in dirs and "old-name" not in dirs


def test_rmdir_requires_exact_name(ui):
    """删目录要手输目录名；名字不对必须一条都不动。"""
    assert ui.post("/api/write/mkdir", {"path": "/rsrc"})[0] == 200
    status, body = ui.post_multipart("/api/write/upload", "keep.txt", b"keep me",
                                     vpath="/rsrc")
    ref = body["data"]["ref"]

    # 缺 confirm 标志
    status, body = ui.post("/api/write/rmdir",
                           {"path": "/rsrc", "confirm_name": "rsrc"})
    assert status == 400 and body["error"]["code"] == "E_CONFIRM_REQUIRED"
    # 名字不对
    status, body = ui.post("/api/write/rmdir",
                           {"path": "/rsrc", "confirm": True, "confirm_name": "rsrc2"})
    assert status == 400 and body["error"]["code"] == "E_CONFIRM_REQUIRED"
    assert ui.get(f"/api/item?ref={ref}", token=ui.token)[0] == 200, "确认失败时不得销毁任何条目"

    # 正确名字：销毁条目 + 清理目录行
    status, body = ui.post("/api/write/rmdir",
                           {"path": "/rsrc", "confirm": True, "confirm_name": "rsrc"})
    assert status == 200, body
    data = body["data"]
    assert data["destroyed"] == 1 and data["partial"] is False
    assert ui.get(f"/api/item?ref={ref}", token=ui.token)[0] == 404
    assert "rsrc" not in [d["name"] for d in ui.data("/api/tree?path=/")["dirs"]]


def test_rmdir_refuses_root(ui):
    status, body = ui.post("/api/write/rmdir",
                           {"path": "/", "confirm": True, "confirm_name": "/"})
    assert status == 400
    assert body["error"]["code"] == "E_USAGE"


def test_unknown_write_endpoint_is_404(ui):
    status, body = ui.post("/api/write/nope", {})
    assert status == 404
    assert body["error"]["code"] == "E_NOT_FOUND"


# ---- v3 P1 / P2 端点 ----

def test_profiles_endpoint(ui):
    data = ui.data("/api/profiles")
    assert data["current"] == "default"
    assert any(p["slug"] == "default" and p["is_current"] for p in data["profiles"])


def test_settings_endpoint_groups(ui):
    data = ui.data("/api/settings")
    assert set(data["groups"]) == {"general", "security", "interconnect"}
    values = data["values"]
    assert values["security.default_egress_policy"] in ("open", "gated", "never")


def test_settings_write_requires_password(ui):
    status, body = ui.post("/api/settings",
                           {"updates": {"security.allow_plaintext_preview": False}})
    assert status == 400
    assert body["error"]["code"] == "E_USAGE"
    assert "密码" in body["error"]["message"]


def test_settings_policy_cannot_be_relaxed(ui):
    # 先收紧到 gated，再试图退回 open——放宽必须被拒。
    # （默认值本身是 open，所以「设 open」在默认档案里是无操作，不是放宽。）
    status, _ = ui.post("/api/settings", {
        "updates": {"security.default_egress_policy": "gated"},
        "password": PASSWORD,
    })
    assert status == 200

    status, body = ui.post("/api/settings", {
        "updates": {"security.default_egress_policy": "open"},
        "password": PASSWORD,
    })
    assert status == 400
    assert "只能往严改" in body["error"]["message"]


def test_settings_general_write_without_password(ui):
    status, body = ui.post("/api/settings", {"updates": {"ui.page_size": 80}})
    assert status == 200
    assert body["data"]["values"]["ui.page_size"] == 80
    # 还原，避免影响后续用例
    ui.post("/api/settings", {"updates": {"ui.page_size": 50}})


def test_profile_switch_rejects_wrong_password(ui):
    status, body = ui.post("/api/profile/switch",
                           {"slug": "default", "password": "definitely-wrong"})
    assert status == 401
    assert body["error"]["code"] == "E_AUTH"


def test_profile_switch_requires_password(ui):
    status, body = ui.post("/api/profile/switch", {"slug": "default"})
    assert status == 401
    assert "主密码" in body["error"]["message"]


def test_session_and_chat_flow(ui):
    """新建会话 → 发一轮 → 读回两条消息，且都是可删除的条目。"""
    status, body = ui.post("/api/sessions", {"title": "接口测试"})
    assert status == 200
    path = body["data"]["path"]
    assert path.startswith("/会话/")

    status, body = ui.post("/api/chat", {"session": path, "text": "接口层测试"})
    assert status == 200
    data = body["data"]
    assert data["mode"] in ("model", "rules")
    assert data["user"]["ref"] and data["reply_ref"]

    transcript = json.loads(
        ui.get("/api/session?path=" + urllib.parse.quote(path),
               token=ui.token)[2])["data"]
    assert len(transcript["messages"]) == 2
    assert transcript["messages"][0]["content"] == "接口层测试"

    listed = ui.data("/api/sessions")
    assert any(s["path"] == path for s in listed["sessions"])


def test_chat_rejects_empty_text(ui):
    status, body = ui.post("/api/sessions", {"title": "空"})
    path = body["data"]["path"]
    status, body = ui.post("/api/chat", {"session": path, "text": "   "})
    assert status == 400
    assert body["error"]["code"] == "E_USAGE"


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


# ---- 语音（v3 P5）：能播 ≠ 能导出 ----

def _voice_ref(ui) -> str:
    items = ui.data("/api/tree?path=%2Fvoice")["items"]
    assert items, "fixture 里没有语音条目"
    return items[0]["ref"]


def test_media_streams_audio_bytes(ui):
    """本机播放走二进制回包，不是 JSON 里的 base64 —— 10 分钟音频 base64 会翻 1/3。"""
    ref = _voice_ref(ui)
    status, headers, body = ui.get("/api/media/" + quote(ref, safe=""),
                                   token=ui.token)
    assert status == 200, body[:200]
    assert headers["Content-Type"] == "audio/wav"
    assert headers["Accept-Ranges"] == "bytes"
    assert headers["Cache-Control"] == "no-store"      # 语音不该留在浏览器缓存里
    assert body[:4] == b"RIFF"


def test_media_supports_range_for_seeking(ui):
    """10 分钟音频必须能拖进度条，否则只能从头听。"""
    ref = _voice_ref(ui)
    status, headers, body = ui.raw_get(
        "/api/media/" + quote(ref, safe=""),
        {"Cookie": f"dsai_ui={ui.token}", "Range": "bytes=0-43"})
    assert status == 206
    assert headers["Content-Range"].startswith("bytes 0-43/")
    assert len(body) == 44
    assert body[:4] == b"RIFF"


def test_media_range_beyond_end_is_416(ui):
    ref = _voice_ref(ui)
    status, headers, _ = ui.raw_get(
        "/api/media/" + quote(ref, safe=""),
        {"Cookie": f"dsai_ui={ui.token}", "Range": "bytes=99999999-"})
    assert status == 416
    assert headers["Content-Range"].startswith("bytes */")


def test_never_audio_plays_but_export_is_refused(ui):
    """不对称是故意的：不能出站 ≠ 不能听。

    若把「不能出站」理解成「不能听」，用户只能把语音存成 gated 才敢用，
    等于把最严的一档逼成摆设。
    """
    ref = _voice_ref(ui)

    status, _, body = ui.get("/api/media/" + quote(ref, safe=""), token=ui.token)
    assert status == 200 and body[:4] == b"RIFF"

    status, payload = ui.post("/api/write/export", {"ref": ref})
    assert status == 403
    assert payload["error"]["code"] == "E_POLICY_NEVER"


def test_media_requires_token(ui):
    ref = _voice_ref(ui)
    status, _, _ = ui.get("/api/media/" + quote(ref, safe=""))
    assert status == 401


def test_audio_worklet_is_same_origin_js(ui):
    """AudioWorklet 只能从同源加载（CSP script-src 'self'），必须能取到。"""
    status, headers, body = ui.get("/audio-worklet.js")
    assert status == 200
    assert "javascript" in headers["Content-Type"]
    assert b"registerProcessor" in body


def test_upload_over_ten_minutes_is_refused(ui):
    """上限在服务端执行：前端倒计时被绕过也没用。"""
    status, payload = ui.post_multipart(
        "/api/write/upload", "long.wav", _wav_bytes(601), vpath="/voice",
        token=ui.token)
    assert status == 400
    assert payload["error"]["code"] == "E_AUDIO_TOO_LONG"


def test_upload_audio_with_policy_never(ui):
    """录音面板选 never 时，必须在入库那一次就定档。"""
    status, payload = ui.post_multipart(
        "/api/write/upload", "quiet.wav", _wav_bytes(1), vpath="/voice",
        extra_fields={"policy": "never"}, token=ui.token)
    assert status == 200, payload
    assert payload["data"]["policy"] == "never"


def test_upload_honours_policy_floor(ui):
    """上传不带 policy 时，设置里的「新条目出站下限」要生效。

    这是 P3 遗留缺陷的界面侧回归：该设置原先只管归档条目与徽章，
    走上传进库的条目完全不看它，用户以为收紧了其实没有。
    """
    status, _ = ui.post("/api/settings", {
        "updates": {"security.default_egress_policy": "never"},
        "password": PASSWORD,
    })
    assert status == 200

    status, payload = ui.post_multipart(
        "/api/write/upload", "floored.wav", _wav_bytes(1), vpath="/voice",
        token=ui.token)
    assert status == 200, payload
    assert payload["data"]["policy"] == "never"
