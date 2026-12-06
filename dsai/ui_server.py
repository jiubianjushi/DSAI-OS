#!/usr/bin/env python3
"""本地只读 Web UI 服务（v0.7.0 门面）。

**约束（路线图 §3.3 / §6，逐条落地）**

| 约束 | 实现 |
|---|---|
| 仅绑定 ``127.0.0.1`` | ``ThreadingHTTPServer`` 固定 loopback；没有绑定外部地址的开关 |
| 一次性 token | ``secrets.token_urlsafe(24)``，进程内唯一，退出即失效 |
| 空闲自动退出 | 默认 30 分钟无请求则关闭进程 |
| 复用命令层 | 每个视图都调 ``DSAIApp._dispatch(..., capture=True)``，不新开业务逻辑 |
| UI 不直接访问 vault | 服务端只认命令名，所有条目读取都走 ``ls`` / ``inspect`` / ``preview`` |
| 只读 | 只注册 ``GET``；其余方法一律 405。没有任何写端点 |

**这里为什么还要一层"只读"的理由**

浏览器里渲染的就是解密后的明文。它没有离开本机，但它离开了进程边界——
截图、录屏、共享窗口都会把它带出去。所以定位是「本机可信环境下的一扇窗」，
不是「把保险箱搬到网上的服务器」：不绑外部地址、不带写操作、不做多用户。

**DNS rebinding 与 CSRF**

只绑 loopback 还不够：任意网页都能向 ``127.0.0.1`` 发请求，恶意域名还能把自己的
A 记录改指 127.0.0.1（DNS rebinding）。两道防线：

1. ``Host`` 头必须是 ``127.0.0.1:<port>`` 或 ``localhost:<port>``，否则 403；
2. 数据端点要求 ``HttpOnly`` cookie（`SameSite=Strict`）或 ``X-DSAI-Token`` 头，
   第三方页面既读不到 cookie 也加不上头。
"""

import hmac
import json
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from dsai import ui_web
from dsai.cli_contract import CliError

COOKIE_NAME = "dsai_ui"
TOKEN_HEADER = "X-DSAI-Token"
IDLE_TIMEOUT = 1800.0          # 30 分钟
_ALLOWED_HOSTS = ("127.0.0.1", "localhost")

# CLI 错误码 → HTTP 状态码。不改 CLI 语义，只做映射。
_STATUS = {
    "E_USAGE": 400,
    "E_AUTH": 401,
    "E_NOT_FOUND": 404,
    "E_PARTIAL": 207,
}


class ApiError(Exception):
    def __init__(self, status, code, message, hint=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint


class UiServer:
    """只读视图服务。

    ``app`` 是已登录的 ``DSAIApp``。服务端着它只为调命令层——除了
    ``app.vault.data_dir`` 这类展示用字段，不读库、不解密。
    """

    def __init__(self, app, host: str = "127.0.0.1", port: int = 0,
                 token: str = None, idle_timeout: float = IDLE_TIMEOUT,
                 quiet: bool = True):
        if host not in _ALLOWED_HOSTS:
            raise ValueError(
                f"只允许绑定 127.0.0.1 / localhost，不接受 {host!r}"
                "（远端访问会让明文暴露在网络上）"
            )
        self.app = app
        self.host = host
        self.port = port
        self.token = token or secrets.token_urlsafe(24)
        self.idle_timeout = float(idle_timeout)
        self.quiet = quiet
        self._lock = threading.Lock()       # 命令层不是线程安全的，串行化
        self._last_seen = time.monotonic()
        self._httpd = None
        self._thread = None
        self._closing = threading.Event()

    # ---- 生命周期 ----

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/?t={self.token}"

    def start(self, background: bool = False) -> str:
        """绑定端口并开始服务，返回带 token 的一次性 URL。"""
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._last_seen = time.monotonic()
        threading.Thread(target=self._watchdog, daemon=True,
                         name="dsai-ui-idle").start()
        if background:
            self._thread = threading.Thread(target=self._serve, daemon=True,
                                            name="dsai-ui")
            self._thread.start()
        return self.url

    def _serve(self) -> None:
        try:
            self._httpd.serve_forever(poll_interval=0.3)
        finally:
            self._closing.set()

    def serve_forever(self) -> None:
        if self._httpd is None:
            self.start()
        try:
            self._httpd.serve_forever(poll_interval=0.3)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        self._closing.set()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
            except Exception:
                pass
            try:
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    def _watchdog(self) -> None:
        """空闲超时自动退出：进程消失 = token 消失。"""
        interval = min(5.0, max(0.05, self.idle_timeout / 4.0))
        while not self._closing.wait(interval):
            if time.monotonic() - self._last_seen >= self.idle_timeout:
                self.stop()
                return

    # ---- 请求处理 ----

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "dsai-ui"
            sys_version = ""

            def log_message(self, fmt, *args):   # 不把 URL（含 token）写进日志
                if not outer.quiet:
                    print(f"[ui] {fmt % args}")

            def do_GET(self):
                outer._handle(self)

            def do_HEAD(self):
                outer._handle(self, head_only=True)

            def _reject(self):
                outer._send_json(self, 405, {
                    "ok": False,
                    "error": {"code": "E_READ_ONLY",
                              "message": "本视图只读，不接受写操作"},
                }, extra={"Allow": "GET, HEAD"})

            do_POST = do_PUT = do_PATCH = do_DELETE = _reject

        return Handler

    def _handle(self, h, head_only: bool = False) -> None:
        self._last_seen = time.monotonic()
        parts = urlsplit(h.path)
        path = parts.path
        qs = {k: v[0] for k, v in parse_qs(parts.query).items() if v}

        try:
            self._check_host(h)
            if path == "/":
                return self._serve_index(h, qs, head_only)
            if path == "/app.css":
                return self._send(h, 200, ui_web.CSS.encode("utf-8"),
                                  "text/css; charset=utf-8", head_only)
            if path == "/app.js":
                return self._send(h, 200, ui_web.JS.encode("utf-8"),
                                  "application/javascript; charset=utf-8", head_only)
            if path.startswith("/api/"):
                self._check_token(h)
                data = self._api(path, qs)
                return self._send_json(h, 200, {"ok": True, "data": data}, head_only)
            raise ApiError(404, "E_NOT_FOUND", f"未知路径: {path}")
        except ApiError as exc:
            payload = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
            if exc.hint:
                payload["error"]["hint"] = exc.hint
            return self._send_json(h, exc.status, payload, head_only)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:      # 兜底：不让一个异常打穿服务
            payload = {"ok": False, "error": {"code": "E_ERROR", "message": str(exc)}}
            return self._send_json(h, 500, payload, head_only)

    # ---- 安全校验 ----

    def _check_host(self, h) -> None:
        host = (h.headers.get("Host") or "").strip().lower()
        ok = any(host == f"{d}:{self.port}" or host == d for d in _ALLOWED_HOSTS)
        if not ok:
            raise ApiError(403, "E_HOST_NOT_ALLOWED",
                           f"Host 头不被接受: {host or '(空)'}",
                           hint="只允许通过 127.0.0.1 / localhost 访问")

    def _check_token(self, h) -> None:
        header = h.headers.get(TOKEN_HEADER) or ""
        cookie = self._cookie_token(h)
        if not (hmac.compare_digest(header, self.token)
                or hmac.compare_digest(cookie, self.token)):
            raise ApiError(401, "E_AUTH", "缺少或错误的访问令牌",
                           hint="用 dsai ui 启动时输出的一次性链接打开")

    def _cookie_token(self, h) -> str:
        raw = h.headers.get("Cookie") or ""
        if not raw:
            return ""
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return ""
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else ""

    # ---- 首页：把 URL 里的 token 换成 HttpOnly cookie ----

    def _serve_index(self, h, qs, head_only: bool) -> None:
        given = qs.get("t") or ""
        cookie = self._cookie_token(h)
        authorized = (hmac.compare_digest(given, self.token)
                      or hmac.compare_digest(cookie, self.token))
        if not authorized:
            page = (
                "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
                "<title>需要一次性访问链接</title>"
                "<div class='page-fatal'><h1>需要一次性访问链接</h1>"
                "<p>请回到终端，用 <code>dsai ui</code> 输出的链接打开本页。</p></div>"
                "</html>"
            )
            return self._send(h, 401, page.encode("utf-8"),
                              "text/html; charset=utf-8", head_only)

        extra = {}
        if given:
            # 令牌进 URL 会被历史记录、截图、录屏带走。换成 HttpOnly cookie 后
            # 立刻 302 到不带 token 的地址，地址栏里只留 http://127.0.0.1:port/
            extra["Set-Cookie"] = (
                f"{COOKIE_NAME}={self.token}; HttpOnly; SameSite=Strict; Path=/; "
                f"Max-Age={int(self.idle_timeout)}"
            )
            extra["Location"] = "/"
            return self._send(h, 302, b"", "text/html; charset=utf-8",
                              head_only, extra=extra)

        return self._send(h, 200, ui_web.HTML.encode("utf-8"),
                          "text/html; charset=utf-8", head_only)

    # ---- 路由 ----

    def _api(self, path: str, qs: dict):
        if path == "/api/ping":
            return {
                "ui": "read-only",
                "version": self._version(),
                "port": self.port,
            }
        if path == "/api/stats":
            return self._cmd("stats")
        if path == "/api/tree":
            return self._cmd("ls", qs.get("path") or "/")
        if path == "/api/item":
            ref = self._need(qs, "ref")
            return self._cmd("inspect", ref)
        if path == "/api/item/text":
            ref = self._need(qs, "ref")
            args = ["preview", ref]
            if qs.get("bytes"):
                args += ["--bytes", str(self._int(qs, "bytes", 65536, 1, 262144))]
            return self._cmd(*args)
        if path == "/api/search":
            q = (qs.get("q") or "").strip()
            if not q:
                raise ApiError(400, "E_USAGE", "搜索词不能为空")
            return self._cmd("search", q, "--limit", str(self._int(qs, "limit", 100, 1, 500)))
        if path == "/api/timeline":
            return self._cmd("timeline", "--limit",
                             str(self._int(qs, "limit", 200, 1, 1000)))
        if path == "/api/status":
            return self._status()
        if path == "/api/egress":
            return self._cmd("egress", "log", str(self._int(qs, "limit", 20, 1, 200)))
        if path == "/api/ask":
            # 只读视图里「提问」也是一次读：GET 带参数，不破「只有 GET」的约束。
            # 返回结构和 shell 里的 dsai ask --json 完全一致。
            q = (qs.get("q") or "").strip()
            if not q:
                raise ApiError(400, "E_USAGE", "问题不能为空")
            args = ["ask", q, "--top-k", str(self._int(qs, "top_k", 8, 1, 50))]
            if (qs.get("no_llm") or "") not in ("", "0", "false"):
                args.append("--no-llm")
            return self._cmd(*args)
        raise ApiError(404, "E_NOT_FOUND", f"未知接口: {path}")

    def _status(self) -> dict:
        stats = self._cmd("stats")
        eg = self._cmd("egress", "policy")
        sync = self._sync_snapshot()
        llm = self._llm_snapshot()
        return {
            "version": self._version(),
            "did": getattr(self.app.identity, "did", "") or "",
            "data_dir": str(getattr(self.app.vault, "data_dir", "")),
            "stats": stats,
            "egress": (eg or {}).get("counts") or {},
            "sync": sync,
            "llm": llm,
            "models": self._models_snapshot(),
            "entities": self._entity_snapshot(),
        }

    def _entity_snapshot(self) -> dict:
        """提炼层规模：实体/关系/纠正次数。取不到就给空字典，不打断整页。"""
        vault = getattr(self.app, "vault", None)
        if vault is None:
            return {}
        try:
            return vault.entity_stats()
        except Exception:
            return {}

    def _sync_snapshot(self) -> dict:
        """同步状态：无远端时返回 ``configured: False``，不是错误。

        只读看板不该因为「没配远端」就整页报错——那是正常状态，不是故障。
        """
        try:
            data = self._cmd("sync", "status")
        except ApiError as exc:
            return {"configured": False, "reason": exc.message}
        if not isinstance(data, dict):
            return {"configured": False}
        keep = ("local_count", "remote_count", "ahead", "behind", "vv_status",
                "tombstones", "conflicts", "device_id", "same_device")
        snap = {k: data.get(k) for k in keep if k in data}
        snap["configured"] = True
        for k in ("ahead", "behind"):
            if isinstance(snap.get(k), list):
                snap[k] = len(snap[k])
        return snap

    def _llm_snapshot(self) -> dict:
        try:
            data = self._cmd("llm", "status")
        except ApiError:
            return {"tier": getattr(self.app.ai, "tier", "unknown")}
        if isinstance(data, dict):
            return {"tier": data.get("tier") or getattr(self.app.ai, "tier", "unknown")}
        return {"tier": getattr(self.app.ai, "tier", "unknown")}

    def _models_snapshot(self) -> list:
        try:
            data = self._cmd("model", "list")
        except ApiError:
            return []
        out = []
        for name, info in (data or {}).get("models", {}).items():
            missing = info.get("missing")
            # ``model list`` 有时给数量、有时给列表，两种都得认
            if isinstance(missing, list):
                missing = len(missing)
            out.append({
                "name": name,
                "kind": info.get("kind"),
                "ready": bool(info.get("ready")),
                "missing": int(missing or 0),
            })
        return out

    # ---- 命令层封装 ----

    def _cmd(self, *args):
        """调命令层并捕获其人类可读输出。

        命令层会 ``print`` 面向终端的文本（``capture=True`` 时被收走），
        返回值才是结构化数据。列表类命令已全部结构化。
        """
        with self._lock:
            try:
                data = self.app._dispatch(list(args), capture=True)
            except CliError as exc:
                raise ApiError(_STATUS.get(exc.code, 500), exc.code,
                               exc.message, exc.hint)
        if data is None:
            return {}
        return data

    # ---- 工具 ----

    @staticmethod
    def _need(qs: dict, key: str) -> str:
        val = (qs.get(key) or "").strip()
        if not val:
            raise ApiError(400, "E_USAGE", f"缺少参数: {key}")
        return val

    @staticmethod
    def _int(qs: dict, key: str, default: int, lo: int, hi: int) -> int:
        try:
            val = int(qs.get(key, default))
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, val))

    @staticmethod
    def _version() -> str:
        from dsai import __version__
        return __version__

    # ---- 响应 ----

    def _send_json(self, h, status: int, payload: dict,
                   head_only: bool = False, extra: dict = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(h, status, body, "application/json; charset=utf-8",
                   head_only, extra)

    def _send(self, h, status: int, body: bytes, ctype: str,
              head_only: bool = False, extra: dict = None) -> None:
        h.send_response(status)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-Content-Type-Options", "nosniff")
        h.send_header("X-Frame-Options", "DENY")
        h.send_header("Referrer-Policy", "no-referrer")
        h.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'",
        )
        for k, v in (extra or {}).items():
            h.send_header(k, v)
        h.end_headers()
        if not head_only:
            h.wfile.write(body)
