#!/usr/bin/env python3
"""本机驾驶舱服务（v0.7.0 只读门面 → v2 受控写入 → v3 P1/P2/P3 扩展）。

**约束（路线图 §3.3 / §6，逐条落地）**

| 约束 | 实现 |
|---|---|
| 仅绑定 ``127.0.0.1`` | ``ThreadingHTTPServer`` 固定 loopback；没有绑定外部地址的开关 |
| 一次性 token | ``secrets.token_urlsafe(24)``，进程内唯一，退出即失效 |
| 空闲自动退出 | 默认 30 分钟无请求则关闭进程 |
| 复用命令层 | 每个视图都调 ``DSAIApp._dispatch(..., capture=True)``，不新开业务逻辑 |
| UI 不直接访问 vault | 服务端只认命令名，所有条目读取都走 ``ls`` / ``inspect`` / ``preview`` |
| 写操作受控 | 只开放白名单内的 POST（上传/建目录/移动/删除/复制/导出/设置/档案/会话/归档/bundle/撤销），其余 POST 一律 404；``PUT`` / ``PATCH`` / ``DELETE`` 405 |
| 破坏性操作需确认 | 删除必须带 ``confirm: true``，删目录还要手输目录名 |
| 写操作有审计 | 全部经命令层，落 ``access_log`` / ``egress_log`` / 同步墓碑 |

**为什么写入面这么窄**

浏览器里渲染的就是解密后的明文。它没有离开本机，但它离开了进程边界——
截图、录屏、共享窗口都会把它带出去。所以定位是「本机可信环境下的一扇窗」，
不是「把保险箱搬到网上的服务器」：不绑外部地址、不做多用户、写端点逐个列名。

**DNS rebinding 与 CSRF**

只绑 loopback 还不够：任意网页都能向 ``127.0.0.1`` 发请求，恶意域名还能把自己的
A 记录改指 127.0.0.1（DNS rebinding）。两道防线：

1. ``Host`` 头必须是 ``127.0.0.1:<port>`` 或 ``localhost:<port>``，否则 403；
2. 数据端点要求 ``HttpOnly`` cookie（`SameSite=Strict`）或 ``X-DSAI-Token`` 头，
   第三方页面既读不到 cookie 也加不上头。
"""

import hmac
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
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
    "E_POLICY_NEVER": 403,      # 导出被闸门拒（never / 无凭证）
    "E_CONFIRM_REQUIRED": 400,  # 破坏性操作缺少确认标志或确认串不匹配
    "E_CAP_IN_USE": 409,        # 条目仍被活跃授权凭证引用，删除会让凭证悬空
    "E_TARGET_BLOCKED": 403,    # 归档目标被 SSRF 防护拒（内网/本机/元数据端点）
    "E_ARCHIVE_DISABLED": 403,  # 网页归档开关未打开
    # v3 P4 互联：数据侧标签先于凭证，任何凭证都解不开
    "E_RESHARE_FORBIDDEN": 403,
    "E_BUNDLE_INVALID": 400,    # 包结构/摘要/密钥不对
    "E_INGRESS_REJECTED": 400,  # 入站复核拒绝（缺证明、可逆脱敏、不是发给我）
    # v3 P5 语音：格式认不出 / 时长超限。这是「这条不收」，不是服务器坏了——
    # 500 会让前端以为重试有用，而换个文件才有用。
    "E_AUDIO_FORMAT": 400,
    "E_AUDIO_TOO_LONG": 400,
    "E_AUDIO_UNKNOWN_DURATION": 400,
    "E_NO_CAP": 403,            # 出站没有凭证
    "E_CAP_INVALID": 403,
    "E_CAP_SCOPE": 403,
    "E_CAP_EXPIRED": 403,
    "E_CAP_REVOKED": 403,
    "E_USES_EXCEEDED": 403,
    # T3 交易界面：合规拦截/作废交易类型是策略拒绝（403）；找不到挂牌或授权
    # 凭证是 404——都不该让前端当 5xx 去重试。
    "E_TRADE_BLOCKED": 403,
    "E_TRADE_FORBIDDEN": 403,
    "E_NO_VALID_LEASE": 404,
    "E_NO_SUCH_LISTING": 404,
}

# 上传限制：与命令层 UDI 的 100MB 上限对齐，稍留余量由命令层做最终裁决
MAX_UPLOAD = 100 * 1024 * 1024
MAX_BATCH = 500        # 单次批量操作上限：再多就该用命令行，不该点网页
WRITE_TMP_PREFIX = "dsai-ui-write-"

# bundle 暂存：导入必须先看清单再落库，两次请求之间文件放在本进程的临时目录里。
# 30 分钟没用就删——「用户关掉页面」是这个功能最正常的结局，不能留一屋子密文。
BUNDLE_STAGE_TTL = 1800.0
#: bundle 顶层只认这四个文件。白名单而非黑名单：清单之外的一切都不该被读进来。
_BUNDLE_TOP_FILES = frozenset({"MANIFEST.json", "MANIFEST.sha256",
                               "LICENSE.json", "CAPABILITY.json"})
_BUNDLE_SUBDIRS = ("items", "proofs")
#: 段落名：字母数字开头，只允许字母数字点横线下划线。``..`` 连第一个字符都过不了。
_SEGMENT_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _bundle_relpath(raw: str):
    """把上传时的相对路径收敛成 bundle 内的合法相对路径，不合法返回 ``None``。

    浏览器给的是客户端可控字符串，可能是 ``../../.keys/identity.json``、
    ``C:\\x`` 或 ``items/../../x``。这里只认 ``顶层四个文件`` 与
    ``items/``、``proofs/`` 下的一层文件名——**形状不对就不落盘**，
    而不是「清洗一下再落盘」：清洗规则总有想不到的边界。
    """
    txt = str(raw or "").replace("\\", "/").strip()
    while txt.startswith("./"):
        txt = txt[2:]
    if not txt or txt.startswith("/"):
        return None
    if ":" in txt.split("/")[0]:          # Windows 盘符
        return None
    parts = [p for p in txt.split("/") if p not in ("", ".")]
    if len(parts) == 1 and parts[0] in _BUNDLE_TOP_FILES:
        return parts[0]
    if (len(parts) == 2 and parts[0] in _BUNDLE_SUBDIRS
            and _SEGMENT_OK.match(parts[1])):
        return f"{parts[0]}/{parts[1]}"
    return None


def _copy_name(name: str) -> str:
    """复制时的默认新名字：``报告.pdf`` → ``报告 - 副本.pdf``。"""
    from pathlib import Path
    stem, suffix = Path(str(name or "")).stem, Path(str(name or "")).suffix
    if not stem:
        return "副本"
    return f"{stem} - 副本{suffix}"


class ApiError(Exception):
    def __init__(self, status, code, message, hint=None, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint
        # 结构化附加信息（例如「哪几条带 no-reshare」）：界面要靠它高亮具体行，
        # 只塞进 message 的话前端只能整段打印，点不到具体条目。
        self.details = details


def _parse_multipart(body: bytes, content_type: str):
    """最小的 multipart/form-data 解析器。

    Python 3.13 移除了 ``cgi``，而本项目不引入第三方依赖（打包链路保持干净），
    所以这里只解析 UI 自己发出的那一种：若干 ``name=...`` 的文本字段 + 一或多个
    ``name=file`` 的文件字段。返回 ``(fields: dict[str, str], files: dict[str, list[(name, bytes)]])``
    ——同名文件字段按出现顺序聚成列表，多选上传不会被后者覆盖。
    解析不了就抛 ApiError(400)，不让畸形请求打穿服务。
    """
    params = {}
    for part in content_type.split(";")[1:]:
        if "=" in part:
            k, v = part.strip().split("=", 1)
            params[k.lower()] = v.strip('"')
    boundary = params.get("boundary")
    if not boundary:
        raise ApiError(400, "E_USAGE", "multipart 缺少 boundary")
    delim = b"--" + boundary.encode("ascii", "strict")
    fields, files = {}, {}
    # 按分隔符切段；每段形如  headers\r\n\r\n body \r\n
    for raw in body.split(delim):
        if not raw or raw in (b"--", b"--\r\n"):
            continue
        chunk = raw[2:] if raw.startswith(b"\r\n") else raw
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        head, sep, data = chunk.partition(b"\r\n\r\n")
        if not sep:
            continue
        head_text = head.decode("utf-8", "replace")
        disp = ""
        for line in head_text.split("\r\n"):
            if line.lower().startswith("content-disposition:"):
                disp = line
                break
        name = ""
        filename = None
        for tok in disp.split(";"):
            tok = tok.strip()
            if tok.startswith("name="):
                name = tok[5:].strip('"')
            elif tok.startswith("filename="):
                filename = tok[9:].strip('"')
        if not name:
            continue
        if filename is not None:
            files.setdefault(name, []).append((filename, data))
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def _safe_upload_name(raw: str) -> str:
    """清洗浏览器传来的文件名：先取 basename 去掉路径分隔符，再走 vpath。

    命令层的 --name 未做落盘清洗，后续 export 会用它拼落盘路径；
    这里不洗干净，恶意文件名（含 ../ 或 Windows 盘符）就能穿出导出目录。
    """
    from pathlib import Path
    from dsai.core.vpath import safe_segment
    base = Path(str(raw or "upload")).name
    return safe_segment(base)


def _default_policy(app) -> str:
    """当前档案的**新条目出站下限**。

    直接借 ``egress.floor_policy()``，不在 UI 层重算一遍——界面上显示的下限
    与入库时真正生效的下限必须是同一个值，否则用户按界面预期存数据会落空。
    """
    from dsai.core.egress import floor_policy
    return floor_policy(getattr(app, "identity", None))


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
        # RLock 而非 Lock：档案切换与会话写入需要在持锁期间再调命令层，
        # 普通 Lock 会在这里自锁死。
        self._lock = threading.RLock()       # 命令层不是线程安全的，串行化
        self._last_seen = time.monotonic()
        self._httpd = None
        self._thread = None
        self._closing = threading.Event()
        # bundle 导入暂存（stage_id → {dir, created, preview}）与导出下载
        # （一次性 token → {path, name, created}）。两者都只在内存里登记，
        # 文件放系统临时目录：进程一退就没人认这些路径了。
        self._stages = {}
        self._bundles = {}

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
        self._purge_temp()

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

            def do_POST(self):
                outer._handle_write(self)

            def _reject(self):
                outer._send_json(self, 405, {
                    "ok": False,
                    "error": {"code": "E_READ_ONLY",
                              "message": "不支持该 HTTP 方法"},
                }, extra={"Allow": "GET, HEAD, POST"})

            do_PUT = do_PATCH = do_DELETE = _reject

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
            # 录音处理器：CSP 是 script-src 'self'，AudioWorklet 只能从同源加载
            # （blob: 会被拦）。放宽 CSP 去迁就它等于拆掉 XSS 防线，不值。
            if path == "/audio-worklet.js":
                return self._send(h, 200, ui_web.WORKLET.encode("utf-8"),
                                  "application/javascript; charset=utf-8", head_only)
            # 本机播放：二进制流 + Range。同样不能塞进 JSON 信封。
            if path.startswith("/api/media/"):
                self._check_token(h)
                return self._media(h, path[len("/api/media/"):], head_only)
            # bundle 下载走二进制回包，不能塞进 {ok, data} 的 JSON 信封
            if path.startswith("/api/bundle/"):
                self._check_token(h)
                return self._bundle_download(h, path[len("/api/bundle/"):],
                                             head_only)
            if path.startswith("/api/"):
                self._check_token(h)
                data = self._api(path, qs)
                return self._send_json(h, 200, {"ok": True, "data": data}, head_only)
            raise ApiError(404, "E_NOT_FOUND", f"未知路径: {path}")
        except ApiError as exc:
            payload = self._error_payload(exc)
            return self._send_json(h, exc.status, payload, head_only)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:      # 兜底：不让一个异常打穿服务
            payload = {"ok": False, "error": {"code": "E_ERROR", "message": str(exc)}}
            return self._send_json(h, 500, payload, head_only)

    # ---- 写端点（受控 POST）----

    def _handle_write(self, h) -> None:
        """处理 POST 写请求。

        与读端点共用 Host + token 两道校验；写操作额外走命令层（自带审计），
        并且只在明确列出的端点上开放。任何未列出的 POST 路径一律 404。
        """
        self._last_seen = time.monotonic()
        parts = urlsplit(h.path)
        path = parts.path
        qs = {k: v[0] for k, v in parse_qs(parts.query).items() if v}
        try:
            self._check_host(h)
            self._check_token(h)
            # Content-Length 上限：挡住超大上传把内存打爆
            try:
                length = int(h.headers.get("Content-Length") or "0")
            except (TypeError, ValueError):
                length = 0
            if length <= 0 or length > MAX_UPLOAD:
                raise ApiError(413, "E_USAGE",
                               f"请求体需在 1 字节到 {MAX_UPLOAD} 字节之间")
            body = h.rfile.read(length)
            data = self._api_write(path, qs, body,
                                   h.headers.get("Content-Type") or "")
            return self._send_json(h, 200, {"ok": True, "data": data})
        except ApiError as exc:
            payload = self._error_payload(exc)
            return self._send_json(h, exc.status, payload)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            payload = {"ok": False, "error": {"code": "E_ERROR", "message": str(exc)}}
            return self._send_json(h, 500, payload)

    def _api_write(self, path, qs, body, content_type):
        if path == "/api/write/upload":
            fields, files = _parse_multipart(body, content_type)
            parts = files.get("file") or []
            if not parts:
                raise ApiError(400, "E_USAGE", "缺少 file 字段")
            vpath = self._need(fields, "path") if "path" in fields else "/"
            # 策略随上传一起生效：语音用户在录音面板选 never 时，必须在入库
            # 那一次就定档，不能「先按默认存进去、回头再改」。
            policy = (fields.get("policy") or "").strip() or None
            # 单文件上传保持扁平的 put 结果（前端与既有调用方都按这个形状取值）；
            # 多选上传返回 {uploaded, failed}，逐个入库、单个失败不拖垮整批。
            if len(parts) == 1:
                raw_name, payload = parts[0]
                if not payload:
                    raise ApiError(400, "E_USAGE", "不能上传空文件")
                if len(payload) > MAX_UPLOAD:
                    raise ApiError(413, "E_USAGE", "文件超过 100MB 上限")
                return self._upload(payload, _safe_upload_name(
                    fields.get("name") or raw_name), vpath, policy)
            uploaded, failed = [], []
            for raw_name, payload in parts:
                name = _safe_upload_name(fields.get("name") or raw_name)
                if not payload:
                    failed.append({"name": name, "message": "不能上传空文件"})
                    continue
                if len(payload) > MAX_UPLOAD:
                    failed.append({"name": name, "message": "文件超过 100MB 上限"})
                    continue
                try:
                    uploaded.append(self._upload(payload, name, vpath, policy))
                except ApiError as exc:
                    failed.append({"name": name, "message": exc.message})
            return {"uploaded": uploaded, "failed": failed}

        # 其余写端点用 JSON 请求体
        if path == "/api/write/bundle/stage":
            # 这里不能先解析 JSON：上传的是 multipart，清单在文件里
            fields, files = _parse_multipart(body, content_type)
            return self._stage_bundle(fields, files)

        try:
            obj = json.loads(body.decode("utf-8", "strict"))
        except Exception:
            raise ApiError(400, "E_USAGE", "请求体必须是 JSON")
        if not isinstance(obj, dict):
            raise ApiError(400, "E_USAGE", "请求体必须是 JSON 对象")

        if path == "/api/write/mkdir":
            target = (obj.get("path") or "").strip()
            if not target:
                raise ApiError(400, "E_USAGE", "缺少 path")
            return self._cmd("mkdir", target)
        if path == "/api/write/mv":
            dst = (obj.get("dst") or "").strip()
            if not dst:
                raise ApiError(400, "E_USAGE", "缺少 dst")
            refs = obj.get("refs")
            # 单条：{src, dst}；批量（多选拖拽/剪切粘贴）：{refs: [...], dst}
            if refs is None:
                src = (obj.get("src") or "").strip()
                if not src:
                    raise ApiError(400, "E_USAGE", "缺少 src 或 dst")
                return self._cmd("mv", src, dst)
            return self._move_many(refs, dst)
        if path == "/api/write/copy":
            refs = obj.get("refs")
            if refs is None and obj.get("ref"):
                refs = [obj["ref"]]
            if not refs:
                raise ApiError(400, "E_USAGE", "缺少 refs")
            dst = (obj.get("dst") or "").strip() or "/"
            return self._copy_many(refs, dst)
        if path == "/api/write/rm":
            if obj.get("confirm") is not True:
                raise ApiError(400, "E_CONFIRM_REQUIRED",
                               "删除不可逆，必须显式确认")
            refs = obj.get("refs")
            if refs is None:
                ref = (obj.get("ref") or "").strip()
                if not ref:
                    raise ApiError(400, "E_USAGE", "缺少 ref")
                # 单条保持既有扁平形状，前端与旧调用方按 action 取值
                return self._cmd("rm", ref, "--yes")
            if not refs:
                raise ApiError(400, "E_USAGE", "缺少 refs")
            return self._destroy_many(refs)
        if path == "/api/write/rmdir":
            target = (obj.get("path") or "").strip()
            if not target:
                raise ApiError(400, "E_USAGE", "缺少 path")
            if obj.get("confirm") is not True:
                raise ApiError(400, "E_CONFIRM_REQUIRED",
                               "删除目录不可逆，必须显式确认")
            return self._remove_dir(target, str(obj.get("confirm_name") or ""))
        if path == "/api/write/export":
            ref = (obj.get("ref") or "").strip()
            if not ref:
                raise ApiError(400, "E_USAGE", "缺少 ref")
            return self._download(ref)

        # ---- v3 P1 / P2 ----
        if path == "/api/profile/switch":
            slug = (obj.get("slug") or "").strip()
            if not slug:
                raise ApiError(400, "E_USAGE", "缺少 slug")
            password = obj.get("password") or ""
            if not password:
                raise ApiError(401, "E_AUTH",
                               "切换档案需要输入该档案的主密码")
            return self._switch_profile(slug, password)
        if path == "/api/settings":
            updates = obj.get("updates")
            if not isinstance(updates, dict) or not updates:
                raise ApiError(400, "E_USAGE", "缺少 updates")
            return self._settings_apply(updates, obj.get("password") or None)
        if path == "/api/sessions":
            return self._session_new(obj.get("title"))
        if path == "/api/chat":
            return self._chat_send(obj)
        if path == "/api/write/archive":
            url = (obj.get("url") or "").strip()
            if not url:
                raise ApiError(400, "E_USAGE", "缺少 url")
            return self._archive(url, obj.get("path"), obj.get("name"),
                                 obj.get("policy"))

        # ---- v3 P4 互联 ----
        if path == "/api/write/bundle/import":
            return self._import_stage(obj.get("stage"), obj.get("confirm"))
        if path == "/api/write/bundle/export":
            return self._export_bundle(obj.get("refs"), obj.get("to"),
                                       obj.get("purpose"), obj.get("cap"),
                                       obj.get("no_reshare"))
        if path == "/api/write/cap/revoke":
            return self._revoke_cap(obj.get("cap_id"), obj.get("confirm_id"))

        # ---- T3 交易界面（全部走命令层或同一判定模块；不新开业务逻辑）----
        if path == "/api/write/trade/review":
            return self._trade_review(obj)
        if path == "/api/write/trade/offer":
            return self._trade_offer(obj)
        if path == "/api/write/trade/withdraw":
            return self._trade_withdraw(obj)
        if path == "/api/write/trade/demand":
            return self._trade_demand(obj)
        if path == "/api/write/trade/accept":
            return self._trade_accept(obj)
        if path == "/api/write/trade/cap/revoke":
            return self._trade_cap_revoke(obj)

        raise ApiError(404, "E_NOT_FOUND", f"未知写接口: {path}")

    # ---- 档案、设置与会话（v3 P1 / P2）----

    def _switch_profile(self, slug, password):
        """切换档案 = 换一个已解锁的 app 实例。

        必须重新输入该档案的主密码：主密钥不跨档案缓存，也不会做「记住密码」。
        切换成功后写登记表的 current，下次启动直接落在新档案。

        构造新实例失败时 ``self.app`` 保持原样——切换要么完整成功，要么完全没发生。
        """
        from dsai.cli import DSAIOS
        from dsai.cli_contract import GlobalOptions
        from dsai.core.identity import SovereignIdentity
        from dsai.core import profile as P

        if slug not in {item["slug"] for item in P.list_all()}:
            raise ApiError(404, "E_NOT_FOUND", f"档案不存在: {slug}")
        path = P.resolve(slug)
        ident = SovereignIdentity(str(path))
        if not ident.unlock(password):
            raise ApiError(401, "E_AUTH", "密码不正确，档案未切换")

        opts = GlobalOptions()
        opts.command = ["__ui__"]
        opts.profile = slug
        app = DSAIOS(opts)
        app._profile_slug = slug
        app._unlock(ident, password)      # 复用登录时那套完整初始化

        with self._lock:
            self.app = app
        P.set_current(slug)
        return {"current": slug}

    def _settings_apply(self, updates, password):
        from dsai.core import settings as S
        identity = getattr(self.app, "identity", None)
        if identity is None:
            raise ApiError(401, "E_AUTH", "保险箱未解锁")
        try:
            values = S.apply(identity, updates, password=password)
        except S.SettingsError as exc:
            raise ApiError(400, "E_USAGE", exc.message, exc.hint)
        return {"updated": {k: values[k] for k in updates}, "values": values}

    def _session_new(self, title):
        from dsai.core import session as S
        try:
            return S.new_session(self.app, title)
        except Exception as exc:
            raise ApiError(400, "E_USAGE", str(exc))

    def _chat_send(self, obj):
        from dsai.core import session as S
        path = (obj.get("session") or "").strip()
        text = (obj.get("text") or "").strip()
        if not path:
            raise ApiError(400, "E_USAGE", "缺少 session")
        if not text:
            raise ApiError(400, "E_USAGE", "消息不能为空")
        mode = (obj.get("mode") or "auto").strip()
        if mode not in ("auto", "rules"):
            mode = "auto"
        # 一轮对话会写两条条目再推理，必须串行，否则两条并发消息会抢同一个序号
        with self._lock:
            try:
                return S.chat(self.app, path, text, mode=mode)
            except ValueError as exc:
                raise ApiError(400, "E_USAGE", str(exc))
            except ApiError:
                raise
            except Exception as exc:
                raise ApiError(500, "E_ERROR", str(exc))

    # ---- 网页归档（v3 P3）----

    def _archive(self, url, path, name, policy):
        """抓取并入库。

        抓取最长 15 秒，期间持有命令层那把锁——vault 不是线程安全的，
        宁可让别的视图排一下队，也不能让「边抓边写」出现半条状态。
        SSRF 判定全在 ``dsai.core.webarchive``，这里只做错误码映射。
        """
        from dsai.core import webarchive as W

        with self._lock:
            try:
                return W.archive(self.app, url, path=path, name=name,
                                 policy=policy)
            except W.ArchiveError as exc:
                raise ApiError(_STATUS.get(exc.code, 400), exc.code,
                               exc.message, exc.hint)

    # ---- v3 P4 互联（bundle 导入/导出、凭证撤销）----

    def _purge_temp(self) -> None:
        """清掉本进程留下的暂存目录与待下载包。

        不做这一步的话，「关掉页面」会留下一屋子别人的密文——功能正常，
        垃圾永久。进程崩溃时残留落在系统临时目录里，操作系统会收。
        """
        for entry in list(self._stages.values()):
            shutil.rmtree(str(entry.get("dir") or ""), ignore_errors=True)
        self._stages.clear()
        for entry in list(self._bundles.values()):
            path = Path(str(entry.get("path") or ""))
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                path.parent.rmdir()
            except OSError:
                pass
        self._bundles.clear()

    def _sweep_stages(self) -> None:
        now = time.monotonic()
        for stage_id, entry in list(self._stages.items()):
            if now - entry["created"] > BUNDLE_STAGE_TTL:
                self._stages.pop(stage_id, None)
                shutil.rmtree(str(entry["dir"]), ignore_errors=True)

    def _stage_bundle(self, fields: dict, files: dict) -> dict:
        """接收 bundle 文件 → 落临时目录 → 校验并返回清单。**不写库**。

        导入分两步不是流程啰嗦：``import_bundle`` 一旦跑完，明文已经在内存里了。
        必须让用户先看到「谁给的、多少条、能不能再转发」，再决定要不要收。
        """
        parts = files.get("file") or []
        if not parts:
            raise ApiError(400, "E_USAGE",
                           "缺少 file 字段（bundle 的清单与条目文件）")
        try:
            paths = json.loads(fields.get("paths") or "[]")
        except Exception:
            raise ApiError(400, "E_USAGE", "paths 必须是 JSON 数组")
        if not isinstance(paths, list) or len(paths) != len(parts):
            raise ApiError(
                400, "E_USAGE",
                "paths 与文件数量不一致：每个文件都要带上它在 bundle 里的相对路径")
        total = sum(len(payload) for _, payload in parts)
        if total > MAX_UPLOAD:
            raise ApiError(413, "E_USAGE", f"bundle 总大小超过 {MAX_UPLOAD} 字节")

        self._sweep_stages()
        root = Path(tempfile.mkdtemp(prefix="dsai-bundle-stage-"))
        kept, ignored = [], []
        try:
            for raw, (fallback, payload) in zip(paths, parts):
                label = raw if isinstance(raw, str) and raw.strip() else fallback
                safe = _bundle_relpath(label)
                if safe is None:
                    ignored.append(str(label))
                    continue
                target = root / safe
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
                kept.append(safe)
            if not kept:
                raise ApiError(
                    400, "E_BUNDLE_INVALID", "没有可用的 bundle 文件",
                    hint="选中发出方给你的**整个 bundle 文件夹**（含 MANIFEST.json）")
            preview = self._preview_bundle(root, total, len(kept), ignored)
        except ApiError:
            shutil.rmtree(root, ignore_errors=True)
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            shutil.rmtree(root, ignore_errors=True)
            raise ApiError(400, "E_BUNDLE_INVALID", f"bundle 校验失败: {exc}")

        stage_id = secrets.token_hex(16)
        self._stages[stage_id] = {"dir": root, "created": time.monotonic(),
                                  "preview": preview}
        return dict(preview, stage=stage_id)

    def _preview_bundle(self, root: Path, uploaded: int, kept: int,
                        ignored: list) -> dict:
        from dsai.core.ports import short_did
        from dsai.trading.bundle import inspect_bundle

        try:
            info = inspect_bundle(root)
        except FileNotFoundError as exc:
            raise ApiError(400, "E_BUNDLE_INVALID", f"bundle 校验失败: {exc}")
        except ValueError as exc:
            raise ApiError(400, "E_BUNDLE_INVALID", f"bundle 校验失败: {exc}")

        manifest = info["manifest"]
        # 摘要不符就不往下走：清单本身被改过，后面所有字段都不可信
        if not info["sums_ok"]:
            raise ApiError(400, "E_BUNDLE_INVALID",
                           f"清单摘要不符：{info.get('sums_detail') or ''}".strip())

        lic = manifest.get("license") or {}
        items = [{"name": it.get("name") or "",
                  "mime": it.get("mime") or "",
                  "bytes": int(it.get("bytes") or 0)}
                 for it in (manifest.get("items") or [])]
        sender = manifest.get("sender_did") or ""
        recipient = manifest.get("recipient_did") or ""
        me = getattr(getattr(self.app, "identity", None), "did", "") or ""
        return {
            "bundle_id": manifest.get("bundle_id") or "",
            "created": manifest.get("created") or "",
            "sender": sender, "sender_short": short_did(sender),
            "recipient": recipient, "recipient_short": short_did(recipient),
            "purpose": lic.get("purpose") or "",
            "no_reshare": bool(lic.get("no_reshare")),
            "uses": lic.get("uses"), "expires": lic.get("expires"),
            "cap_id": manifest.get("cap_id"),
            "items": items, "count": len(items),
            "bytes": sum(i["bytes"] for i in items),
            "uploaded_bytes": uploaded,
            "files": kept, "ignored": ignored,
            "for_me": bool(me) and (not recipient or recipient == me),
        }

    def _import_stage(self, stage_id: str, confirm) -> dict:
        """确认后入站：验包 → 解密 → 入站复核 → 隔离落库到 ``/ingress/<did8>``。"""
        if confirm is not True:
            raise ApiError(400, "E_CONFIRM_REQUIRED",
                           "导入会把对方的数据落进本机库，必须显式确认")
        self._sweep_stages()
        entry = self._stages.pop(str(stage_id or ""), None)
        if entry is None:
            raise ApiError(404, "E_NOT_FOUND", "暂存已失效或已被导入",
                           hint="重新选择 bundle 文件夹")
        try:
            with self._lock:
                result = self._cmd("trade", "import-bundle", str(entry["dir"]))
        finally:
            shutil.rmtree(str(entry["dir"]), ignore_errors=True)

        from dsai.core.ports import short_did
        source = result.get("source_did") or ""
        return {"imported": result.get("imported") or [],
                "count": len(result.get("imported") or []),
                "source_did": source, "source_short": short_did(source),
                "purpose": result.get("purpose"),
                "bytes": result.get("bytes"),
                "path": f"/ingress/{short_did(source)}",
                "no_reshare": bool(entry["preview"].get("no_reshare"))}

    def _export_bundle(self, refs, to_did, purpose, cap_json, no_reshare) -> dict:
        """导出为 bundle 并打成 zip。

        顺序照抄命令层：**先过闸门、再读明文、再脱敏、最后加密**。这里多做的只有
        两件事——导出前把带 ``no-reshare`` 的条目**点名列出来**，以及把产物打成一个
        浏览器能下载的 zip（浏览器下载不了目录）。
        """
        refs = self._as_refs(refs)
        to_did = (to_did or "").strip()
        purpose = (purpose or "").strip()
        if not to_did:
            raise ApiError(400, "E_USAGE", "缺少目标 DID（收件人的 did:dsai:…）")
        if not purpose:
            raise ApiError(400, "E_USAGE", "缺少用途：许可条款里必须有它")
        cap_text = (cap_json or "").strip()
        if not cap_text:
            raise ApiError(
                403, "E_NO_CAP", "导出需要一张授权凭证（签发只在终端做）",
                hint="终端运行 trade lease <引用> --to <DID> --purpose <用途> "
                     "--save cap.json，再把 cap.json 的内容粘进来")

        vault = self._vault()
        blocked, missing = [], []
        for ref in refs:
            meta = vault.get_meta(ref) or {}
            if not meta:
                missing.append(ref)
                continue
            tags = [str(t).strip().lower() for t in (meta.get("tags") or [])]
            if "no-reshare" in tags:
                blocked.append({"ref": ref, "name": meta.get("name") or "",
                                "path": meta.get("path") or "/"})
        if missing:
            raise ApiError(404, "E_NOT_FOUND",
                           f"条目不存在: {missing[0][:8]}…")
        # 数据侧标签先于凭证：闸门里也会再判一次（那句才是权威），这里先判是为了
        # 能在界面上指出「具体哪几条」，而不是让用户对着一句「拒绝」猜。
        if blocked:
            raise ApiError(
                403, "E_RESHARE_FORBIDDEN",
                f"{len(blocked)} 条数据带 no-reshare 标签，不能导出",
                hint="入站交付默认带该标签：它表示「这条数据不属于你」。"
                     "要转发得先在终端显式去掉标签。",
                details={"blocked": blocked})

        tmp = Path(tempfile.mkdtemp(prefix=WRITE_TMP_PREFIX))
        cap_path = tmp / "cap.json"
        cap_path.write_text(cap_text, encoding="utf-8")
        out_dir = tmp / "bundle"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        args = ["trade", "export-bundle", *refs, "--to", to_did,
                "--purpose", purpose, "--cap", str(cap_path), "--out", str(out_dir)]
        if no_reshare:
            args.append("--no-reshare")
        try:
            with self._lock:
                result = self._cmd(*args)
            zip_path = tmp / f"bundle-{stamp}.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for path in sorted(out_dir.rglob("*")):
                    if path.is_file():
                        zf.write(path, path.relative_to(out_dir).as_posix())
        finally:
            cap_path.unlink(missing_ok=True)     # 凭证正文不留在盘上
            shutil.rmtree(out_dir, ignore_errors=True)

        token = secrets.token_urlsafe(18)
        name = f"bundle-{stamp}.zip"
        self._bundles[token] = {"path": zip_path, "name": name,
                                "created": time.monotonic()}
        return {"bundle_id": result.get("bundle_id"),
                "items": result.get("items"),
                "bytes": result.get("bytes"),
                "cap_id": result.get("cap_id"),
                "recipient_did": to_did, "purpose": purpose,
                "no_reshare": bool(no_reshare),
                "download": token, "name": name,
                "size": zip_path.stat().st_size}

    def _take_bundle(self, token: str):
        """取走待下载的包（一次性）。取走即登记失效，链接不能重放。"""
        entry = self._bundles.pop(str(token or ""), None)
        if entry is None:
            return None
        if time.monotonic() - entry["created"] > BUNDLE_STAGE_TTL:
            try:
                Path(entry["path"]).unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return entry

    def _bundle_download(self, h, token: str, head_only: bool = False) -> None:
        entry = self._take_bundle(token)
        if entry is None:
            raise ApiError(404, "E_NOT_FOUND", "下载链接已失效或已使用",
                           hint="重新生成一次 bundle")
        path = Path(entry["path"])
        try:
            body = path.read_bytes()
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                path.parent.rmdir()
            except OSError:
                pass
        self._send(h, 200, body, "application/zip", head_only,
                   extra={"Content-Disposition": f'attachment; filename="{entry["name"]}"'})

    def _revoke_cap(self, cap_id: str, confirm_id: str) -> dict:
        """撤销一张出站凭证。

        只允许撤销、不允许签发：撤销是收紧方向，签发是放宽方向，这个不对称是故意的。
        而且**只撤销本机台账里存在的凭证**——手打一个不存在的 ID 然后看到「已撤销」，
        比拒绝更危险：用户会以为那张真的废了。
        """
        cid = (cap_id or "").strip()
        typed = (confirm_id or "").strip()
        if not cid:
            raise ApiError(400, "E_USAGE", "缺少凭证 ID")
        if not typed:
            raise ApiError(400, "E_CONFIRM_REQUIRED",
                           "撤销会立刻让下一次出站被拒，请再输一次凭证 ID 确认")
        if not (cid.startswith(typed) or typed.startswith(cid[:16])):
            raise ApiError(400, "E_CONFIRM_REQUIRED", "确认串与凭证 ID 不匹配")

        known = self._known_cap_ids()
        exact = [k for k in known if k == cid]
        if not exact:
            prefixed = [k for k in known if k.startswith(cid)]
            if len(prefixed) != 1:
                raise ApiError(
                    404, "E_NOT_FOUND", "本机台账里没有这张凭证",
                    hint="凭证只在签发它的设备上可撤销；请到签发设备上操作")
            cid = prefixed[0]
        else:
            cid = exact[0]

        with self._lock:
            self._cmd("egress", "cap", "revoke", cid)
        return {"cap_id": cid, "revoked": True}

    def _known_cap_ids(self) -> list:
        """本机签发过的凭证 ID：设备凭证 + 活跃 lease + 已撤销。"""
        ids = []
        caps = self._cmd("egress", "cap", "list") or {}
        device = caps.get("device_cap") or {}
        if device.get("cap_id"):
            ids.append(device["cap_id"])
        for lease in caps.get("leases") or []:
            if lease.get("id"):
                ids.append(lease["id"])
        ids.extend(self._revoked_ids())
        return ids

    def _revoked_ids(self) -> list:
        from dsai.core.capability import RevocationRegistry
        identity = getattr(self.app, "identity", None)
        if identity is None:
            return []
        try:
            reg = RevocationRegistry(
                Path(identity.data_dir) / ".meta" / "revocations.json")
            return list(reg.list_revoked())
        except Exception:
            return []

    def _interconnect(self) -> dict:
        """互联总览：凭证、入站来源、被标为不可再转发的条目。"""
        from dsai.core.ports import short_did

        caps = self._cmd("egress", "cap", "list") or {}
        vault = self._vault()

        sources = []
        try:
            ingress = vault.list_dir("/ingress")
        except Exception:
            ingress = {"dirs": []}
        for child in ingress.get("dirs") or []:
            sources.append({"path": child["path"],
                            "did8": child["name"],
                            "items": child.get("item_count") or 0})

        blocked, total_blocked = [], 0
        try:
            for meta in vault.query():
                tags = [str(t).strip().lower() for t in (meta.get("tags") or [])]
                if "no-reshare" in tags:
                    total_blocked += 1
                    if len(blocked) < 100:
                        blocked.append({"ref": meta["ref"],
                                        "name": meta.get("name") or "",
                                        "path": meta.get("path") or "/"})
        except Exception:
            pass

        revoked = self._revoked_ids()
        return {
            "device": self._version(),
            "identity": short_did(getattr(self.app.identity, "did", "")),
            "device_cap": caps.get("device_cap"),
            "leases": caps.get("leases") or [],
            "revoked": revoked,
            "sources": sources,
            "no_reshare": {"count": total_blocked, "items": blocked},
            "ports": [
                {"name": "内部", "dir": "/", "rule":
                 "本机读写；不产生出站，不受闸门约束"},
                {"name": "出站", "dir": "—", "rule":
                 "判策略 → 查凭证 → 记账；never 档任何凭证都不放行"},
                {"name": "入站", "dir": "/ingress/<did8>", "rule":
                 "复核来源与脱敏证明；策略固定 gated，标签带 no-reshare"},
            ],
        }

    # ---- T3 交易界面 ----

    @staticmethod
    def _body_view(obj):
        raw = obj.get("view")
        if raw in (None, ""):
            return None
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except Exception:
                raise ApiError(400, "E_USAGE", "view 须为 JSON 对象（ViewSpec）")
            if isinstance(parsed, dict):
                return parsed
        raise ApiError(400, "E_USAGE", "view 须为 JSON 对象（ViewSpec）")

    @staticmethod
    def _body_int(obj, key, label=None):
        raw = obj.get(key)
        if raw in (None, ""):
            return None
        name = label or key
        if isinstance(raw, bool) or isinstance(raw, float):
            raise ApiError(400, "E_USAGE", f"{name} 须为整数")
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ApiError(400, "E_USAGE", f"{name} 须为整数（收到 {raw!r}）")

    def _trade_snapshot(self) -> dict:
        """交易视图快照（只出证明与摘要，不出明文与视图内容）。

        - ``tradable_items``：预检通过、可挂牌的条目（含预检结论与价值档）
        - ``blocked_items``：不可挂牌的条目与原因（never / 缺 media_meta / 已销毁…）
        - ``listings`` / ``demands`` / ``matches`` / ``deals``：挂牌、需求、相容对、成交
        - ``credentials``：授权凭证（剩余次数 / 到期 / 是否撤销；只给 kind + digest）
        - ``ledger``：台账四类事件时间线（issued / delivered / refused / revoked）
        """
        from datetime import datetime, timezone
        from dsai.trading.compliance import ComplianceReviewer
        from dsai.trading.pricing import PricingAssistant
        from dsai.trading.disclosure import view_digest

        vault = self._vault()
        reviewer = ComplianceReviewer(vault)
        pricer = PricingAssistant(vault)

        def _value_band(meta):
            try:
                return pricer.value_band(pricer.assess_value(meta))
            except Exception:
                return {"band": "", "band_label": "", "value_score": 0.0}

        def _clean_event(ev):
            out = dict(ev)
            view = out.pop("view", None)
            if isinstance(view, dict):
                out["view_kind"] = view.get("kind")
                out["view_digest"] = view_digest(view)
            return out

        with self._lock:
            tradable, blocked = [], []
            for meta in vault.query():
                ref = meta.get("ref")
                try:
                    pre = reviewer.preflight(ref)
                except Exception:
                    pre = {"tradable": False,
                           "classification": meta.get("classification") or "",
                           "blocks": ["预检失败（元数据不可读）"]}
                band = _value_band(meta)
                row = {
                    "ref": ref,
                    "name": meta.get("name") or "",
                    "path": meta.get("path") or "/",
                    "schema": meta.get("schema") or "",
                    "size": meta.get("size") or 0,
                    "classification": (pre.get("classification")
                                       or meta.get("classification") or ""),
                    "egress_policy": meta.get("egress_policy") or "gated",
                    "tags": meta.get("tags") or [],
                    "tradable": bool(pre.get("tradable")),
                    "blocks": list(pre.get("blocks") or []),
                    "value_band": band.get("band"),
                    "value_label": band.get("band_label"),
                    "value_score": band.get("value_score"),
                }
                (tradable if row["tradable"] else blocked).append(row)

            platform = self.app._market_platform()
            listings = []
            for raw in platform.list_listings():
                item = dict(raw)
                disc = item.pop("disclosure", None) or {}
                item["disclosure_report"] = {
                    "kinds": list(disc.get("kinds") or []),
                    "min_group": disc.get("min_group"),
                    "dp": disc.get("dp") or {},
                }
                listings.append(item)

            demands = []
            for raw in platform.list_orders():
                order = dict(raw)
                wv = order.pop("wanted_view", None)
                order["wanted_view_kind"] = (wv.get("kind")
                                             if isinstance(wv, dict) else None)
                order["wanted_view_digest"] = (view_digest(wv)
                                               if isinstance(wv, dict) else None)
                demands.append(order)

            matches = [m.to_dict() for m in platform.match()]
            deals = list(platform.list_deals())

            lm = self.app._broker().lease_manager
            events = lm.list_events()
            revoked_ids = set(lm.list_revoked())
            revoked_ids |= {e.get("id") for e in events
                            if e.get("event") == "revoked" and e.get("id")}
            now = datetime.now(timezone.utc)
            issued, seen = [], set()
            for ev in events:
                if ev.get("event") != "issued":
                    continue
                cid = ev.get("id")
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                cls_view = ev.get("view")
                exp = ev.get("exp")
                expired = False
                if exp:
                    try:
                        exp_dt = datetime.fromisoformat(
                            str(exp).replace("Z", "+00:00"))
                        expired = now >= exp_dt
                    except ValueError:
                        expired = False
                revoked = cid in revoked_ids
                try:
                    delivered = int(lm.usage.used(cid))
                except Exception:
                    delivered = 0
                limit = ev.get("limit")
                issued.append({
                    "cap_id": cid,
                    "aud": ev.get("aud") or "",
                    "res": ev.get("res") or "",
                    "purpose": ev.get("purpose"),
                    "terms": ev.get("terms") or {},
                    "channel": ev.get("channel") or "online",
                    "limit": limit,
                    "delivered": delivered,
                    "remaining": (max(0, limit - delivered)
                                  if limit is not None else None),
                    "exp": exp,
                    "issued_at": ev.get("issued_at") or ev.get("at"),
                    "revoked": revoked,
                    "expired": expired,
                    "active": (not revoked) and (not expired),
                    "view_kind": (cls_view.get("kind")
                                  if isinstance(cls_view, dict) else None),
                    "view_digest": (view_digest(cls_view)
                                    if isinstance(cls_view, dict) else None),
                    "refusals": sum(
                        1 for e in events
                        if e.get("event") == "refused"
                        and e.get("id") == cid),
                })

            ledger = [_clean_event(e) for e in events[-100:]]

        return {
            "did": getattr(getattr(self.app, "identity", None), "did", "") or "",
            "tradable_items": tradable,
            "blocked_items": blocked,
            "listings": listings,
            "demands": demands,
            "matches": matches,
            "deals": deals,
            "credentials": issued,
            "revoked": sorted(revoked_ids),
            "ledger": ledger,
            "counts": {
                "tradable": len(tradable),
                "blocked": len(blocked),
                "listings": len(listings),
                "demands": len(demands),
                "matches": len(matches),
                "deals": len(deals),
                "credentials": len(issued),
                "active_credentials": sum(1 for c in issued if c["active"]),
            },
        }

    def _trade_review(self, obj: dict) -> dict:
        """「看合规」：与 CLI 同一个 ComplianceReviewer（写 REVIEW 审计）。"""
        from dsai.trading.compliance import ComplianceReviewer
        from dsai.trading.lease import PURPOSES

        ref = str(obj.get("ref") or "").strip()
        if not ref:
            raise ApiError(400, "E_USAGE", "缺少 ref")
        purpose = obj.get("purpose")
        if purpose in (None, ""):
            purpose = None
        elif purpose not in PURPOSES:
            raise ApiError(400, "E_USAGE",
                           f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._body_int(obj, "ttl", "--ttl")
        limit = self._body_int(obj, "limit", "--limit")
        if ttl is not None and ttl <= 0:
            raise ApiError(400, "E_USAGE", "ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise ApiError(400, "E_USAGE", "limit 须为正整数")
        view = self._body_view(obj)
        claim = obj.get("claim") or None
        with self._lock:
            return ComplianceReviewer(self._vault()).review(
                ref, "lease", purpose=purpose, ttl_hours=ttl,
                limit=limit, view_spec=view,
                claimed_classification=claim)

    def _trade_offer(self, obj: dict) -> dict:
        """挂牌（复用命令层 `trade market offer`：预检→审查→LIST 审计→落盘）。"""
        from dsai.trading.lease import PURPOSES, TERMS_BASIS

        ref = str(obj.get("ref") or "").strip()
        if not ref:
            raise ApiError(400, "E_USAGE", "缺少 ref")
        purpose = str(obj.get("purpose") or "").strip()
        if purpose not in PURPOSES:
            raise ApiError(400, "E_USAGE",
                           f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._body_int(obj, "ttl", "--ttl")
        limit = self._body_int(obj, "limit", "--limit")
        if ttl is not None and ttl <= 0:
            raise ApiError(400, "E_USAGE", "ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise ApiError(400, "E_USAGE", "limit 须为正整数")
        terms = str(obj.get("terms") or "none").strip() or "none"
        if terms not in TERMS_BASIS:
            raise ApiError(400, "E_USAGE",
                           f"条款非法: {terms!r}（可选: {', '.join(TERMS_BASIS)}）")
        view = self._body_view(obj)
        args = ["trade", "market", "offer", ref, "--purpose", purpose,
                "--terms", terms]
        if ttl is not None:
            args += ["--ttl", str(ttl)]
        if limit is not None:
            args += ["--limit", str(limit)]
        if obj.get("desc"):
            args += ["--desc", str(obj["desc"])]
        if obj.get("domain"):
            args += ["--domain", str(obj["domain"])]
        if obj.get("claim"):
            args += ["--claim", str(obj["claim"])]
        if view is not None:
            args += ["--view", json.dumps(view, ensure_ascii=False)]
        return self._cmd(*args)

    def _trade_withdraw(self, obj: dict) -> dict:
        lid = str(obj.get("listing_id") or obj.get("offer_id") or "").strip()
        if not lid:
            raise ApiError(400, "E_USAGE", "缺少 listing_id")
        return self._cmd("trade", "market", "withdraw", lid)

    def _trade_demand(self, obj: dict) -> dict:
        """登记需求（复用命令层 `trade market demand`）。"""
        from dsai.trading.lease import PURPOSES

        to_did = str(obj.get("to") or obj.get("buyer_did") or "").strip()
        if not to_did:
            raise ApiError(400, "E_USAGE", "缺少 to（受权方 DID）")
        purpose = str(obj.get("purpose") or "").strip()
        if purpose not in PURPOSES:
            raise ApiError(400, "E_USAGE",
                           f"用途非法: {purpose!r}（可选: {', '.join(PURPOSES)}）")
        ttl = self._body_int(obj, "ttl", "--ttl")
        uses = self._body_int(obj, "uses", "--uses")
        if ttl is not None and ttl <= 0:
            raise ApiError(400, "E_USAGE", "ttl 须为正整数（单位：小时）")
        if uses is not None and uses <= 0:
            raise ApiError(400, "E_USAGE", "uses 须为正整数")
        accepts = obj.get("accepts") or {}
        if not isinstance(accepts, dict):
            raise ApiError(400, "E_USAGE", "accepts 须为对象")
        necessity = obj.get("necessity") or {}
        if not isinstance(necessity, dict):
            raise ApiError(400, "E_USAGE", "necessity 须为对象")
        view = self._body_view(obj)
        args = ["trade", "market", "demand", "--to", to_did,
                "--purpose", purpose]
        if obj.get("schema"):
            args += ["--schema", str(obj["schema"])]
        if obj.get("listing_id") or obj.get("listing"):
            args += ["--listing",
                     str(obj.get("listing_id") or obj.get("listing")).strip()]
        if obj.get("domain"):
            args += ["--domain", str(obj["domain"])]
        if ttl is not None:
            args += ["--ttl", str(ttl)]
        if uses is not None:
            args += ["--uses", str(uses)]
        if accepts.get("attribution"):
            args += ["--accept-attribution"]
        if accepts.get("reciprocal"):
            args += ["--accept-reciprocal"]
        if necessity:
            args += ["--necessity", json.dumps(necessity, ensure_ascii=False)]
        if view is not None:
            args += ["--view", json.dumps(view, ensure_ascii=False)]
        return self._cmd(*args)

    def _trade_accept(self, obj: dict) -> dict:
        """受理需求并完成成交（复用 `trade market accept`：复审→签发→成交记录）。"""
        lid = str(obj.get("listing_id") or obj.get("offer_id") or "").strip()
        oid = str(obj.get("demand_id") or obj.get("order_id") or "").strip()
        if not lid or not oid:
            raise ApiError(400, "E_USAGE", "缺少 listing_id 或 demand_id")
        if obj.get("confirm") is not True:
            raise ApiError(
                400, "E_CONFIRM_REQUIRED",
                "受理需求会签发授权凭证并记录成交，必须显式确认")
        ttl = self._body_int(obj, "ttl", "--ttl")
        limit = self._body_int(obj, "limit", "--limit")
        if ttl is not None and ttl <= 0:
            raise ApiError(400, "E_USAGE", "ttl 须为正整数（单位：小时）")
        if limit is not None and limit <= 0:
            raise ApiError(400, "E_USAGE", "limit 须为正整数")
        view = self._body_view(obj)
        # 界面交付走离线受限视图 bundle：凭证通道固定 offline（在线点对点
        # 交付在终端 `trade serve` + `trade fetch`，界面不签发在线通道）
        args = ["trade", "market", "accept", lid, oid, "--channel", "offline"]
        if ttl is not None:
            args += ["--ttl", str(ttl)]
        if limit is not None:
            args += ["--limit", str(limit)]
        if view is not None:
            args += ["--view", json.dumps(view, ensure_ascii=False)]
        return self._cmd(*args)

    def _trade_cap_revoke(self, obj: dict) -> dict:
        """撤销授权凭证（界面只撤销不签发；未知 ID 必须 404，不假装成功）。"""
        cid = str(obj.get("cap_id") or "").strip()
        if not cid:
            raise ApiError(400, "E_USAGE", "缺少 cap_id")
        typed = str(obj.get("confirm_id") or "").strip()
        if not typed:
            raise ApiError(400, "E_CONFIRM_REQUIRED",
                           "撤销会让下一次使用被拒，请再输一次凭证 ID 前 8 位确认")
        with self._lock:
            lm = self.app._broker().lease_manager
            known = [e.get("id") for e in lm.list_events()
                     if e.get("event") == "issued" and e.get("id")]
        exact = [k for k in known if k == cid]
        if not exact:
            prefixed = [k for k in known if k.startswith(cid)]
            if len(prefixed) != 1:
                raise ApiError(
                    404, "E_NOT_FOUND", "本机台账里没有这张授权凭证",
                    hint="凭证只在签发它的设备上可撤销；请到签发设备上操作")
            cid = prefixed[0]
        if not (cid.startswith(typed) or typed.startswith(cid[:16])):
            raise ApiError(400, "E_CONFIRM_REQUIRED", "确认串与凭证 ID 不匹配")
        return self._cmd("trade", "revoke", cid)

    def _media(self, h, ref: str, head_only: bool = False) -> None:
        """本机播放：把条目原始字节流回浏览器，支持单段 Range。

        与 ``/api/download`` 的差别是**语义**，不是实现细节：

        - ``download`` 走 ``export`` → 过 ``EgressGate``，``never`` 档直接 403，
          因为那是「把数据拿出库」；
        - ``media`` 走本地读取，与 ``preview`` 同类：用户听自己屏幕上的声音，
          数据没有离开本机，也没有离开进程边界的既有方式。

        所以 ``never`` 档的语音**能播、不能导出**。这个不对称是故意的：
        如果「不能出站」被理解成「不能听」，用户就只能把语音存成 ``gated``
        才敢用，等于把最严的那一档逼成摆设。
        """
        import urllib.parse

        ref = urllib.parse.unquote(ref or "").strip()
        if not ref:
            raise ApiError(400, "E_USAGE", "缺少 ref")

        try:
            data, meta = self.app.read_media(ref)
        except CliError as exc:
            raise ApiError(_STATUS.get(exc.code, 500), exc.code, exc.message)

        total = len(data)
        ctype = meta.get("mime") or "application/octet-stream"
        # 非音频也允许流式读（比如以后要内联看 PDF），但用 nosniff 挡住
        # 浏览器把它当 HTML 渲染——同源页面里的反射型内容是真实风险。
        rng = (h.headers.get("Range") or "").strip()

        if rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()      # 多段 Range 只服务第一段
            head, _, tail = spec.partition("-")
            try:
                if head:
                    start = int(head)
                    end = int(tail) if tail else total - 1
                else:
                    # bytes=-N：最后 N 字节
                    start = max(0, total - int(tail))
                    end = total - 1
            except ValueError:
                start, end = 0, total - 1

            if total == 0 or start >= total:
                return self._send_json(
                    h, 416,
                    {"ok": False, "error": {"code": "E_RANGE",
                                            "message": "Range 超出内容长度"}},
                    head_only, extra={"Content-Range": f"bytes */{total}"},
                )
            end = min(max(end, start), total - 1)
            return self._send(
                h, 206, data[start:end + 1], ctype, head_only,
                extra={"Accept-Ranges": "bytes",
                       "Content-Range": f"bytes {start}-{end}/{total}"},
            )

        return self._send(h, 200, data, ctype, head_only,
                          extra={"Accept-Ranges": "bytes"})

    # ---- 批量与目录操作 ----
    def _vault(self):
        vault = getattr(self.app, "vault", None)
        if vault is None:
            raise ApiError(503, "E_AUTH", "保险箱未解锁")
        return vault

    @staticmethod
    def _as_refs(refs) -> list:
        if not isinstance(refs, list):
            raise ApiError(400, "E_USAGE", "refs 必须是数组")
        out = [str(r).strip() for r in refs if str(r).strip()]
        if not out:
            raise ApiError(400, "E_USAGE", "refs 不能为空")
        if len(out) > MAX_BATCH:
            raise ApiError(413, "E_USAGE", f"单次最多操作 {MAX_BATCH} 条")
        return out

    def _move_many(self, refs, dst: str) -> dict:
        moved, failed = [], []
        for ref in self._as_refs(refs):
            try:
                moved.append(self._cmd("mv", ref, dst))
            except ApiError as exc:
                failed.append({"ref": ref, "message": exc.message})
        return {"moved": moved, "failed": failed}

    def _copy_many(self, refs, dst: str) -> dict:
        """库内真副本：内容重新加密入库，策略/分类/PII 全部继承源条目。

        关键：``never`` 档复制出来仍是 ``never``。若复制时给默认策略，
        一条 never 数据会立刻以 gated 的身份获得外传资格——这是绕过闸门最省事的路径。
        """
        vault = self._vault()
        copied, failed = [], []
        with self._lock:
            for ref in self._as_refs(refs):
                meta = vault.get_meta(ref)
                if not meta:
                    failed.append({"ref": ref, "message": "条目不存在"})
                    continue
                try:
                    new_ref = vault.duplicate(
                        ref, name=_copy_name(meta.get("name") or ""), path=dst)
                except Exception as exc:      # 单条失败不拖垮整批
                    failed.append({"ref": ref, "message": str(exc)})
                    continue
                if not new_ref:
                    failed.append({"ref": ref, "message": "复制失败"})
                    continue
                new_meta = vault.get_meta(new_ref) or {}
                copied.append({
                    "src": ref, "ref": new_ref,
                    "name": new_meta.get("name", ""),
                    "path": new_meta.get("path", dst),
                    "egress_policy": new_meta.get("egress_policy", ""),
                })
        return {"copied": copied, "failed": failed}

    def _destroy_many(self, refs) -> dict:
        destroyed, failed = [], []
        for ref in self._as_refs(refs):
            try:
                destroyed.append(self._cmd("rm", ref, "--yes"))
            except ApiError as exc:
                failed.append({"ref": ref, "message": exc.message})
        return {"destroyed": destroyed, "failed": failed}

    def _remove_dir(self, target: str, confirm_name: str) -> dict:
        """递归删除目录：先逐条密码学销毁，再清理目录行。

        顺序不可颠倒——``remove_dir`` 会拒绝删除还挂着条目的目录，这是刻意的护栏：
        先删目录行会留下「不存在的目录里的孤儿条目」，且不产生墓碑。
        要求手输目录名：目录删除一次带走 N 个条目，比单条删除更需要一次显式停顿。
        """
        from dsai.core import vpath as vp

        vault = self._vault()
        path = vp.normalize(target)
        if path == vp.ROOT:
            raise ApiError(400, "E_USAGE", "不能删除根目录")
        base = vp.basename(path)
        if confirm_name.strip() != base:
            raise ApiError(400, "E_CONFIRM_REQUIRED",
                           f"请手输目录名「{base}」以确认删除",
                           hint="目录下的全部条目都会被立即销毁，无法恢复")
        with self._lock:
            items = vault.items_under(path)
        # 预检活跃授权：有条目被凭证引用时整批拒绝，避免删到一半发现凭证悬空
        leased = self._leased_refs([it["ref"] for it in items])
        if leased:
            raise ApiError(409, "E_CAP_IN_USE",
                           f"{len(leased)} 个条目存在活跃授权凭证，删除会让凭证悬空",
                           hint="先用 oblivion obliterate 端到端遗忘，或先撤销相关凭证")

        destroyed, failed = [], []
        for it in items:
            try:
                destroyed.append(self._cmd("rm", it["ref"], "--yes"))
            except ApiError as exc:
                failed.append({"ref": it["ref"], "name": it.get("name", ""),
                               "message": exc.message})
        if failed:
            # 已销毁的如实报告，目录行保留（否则条目成了孤儿）
            return {"path": path, "destroyed": len(destroyed),
                    "failed": failed, "dirs": [],
                    "partial": True}
        with self._lock:
            result = vault.remove_dir(path, recursive=True)
        return {"path": path, "destroyed": len(destroyed), "failed": [],
                "dirs": result.get("removed", []), "partial": False}

    def _leased_refs(self, refs) -> list:
        """哪些 ref 还被活跃 lease 引用（拿不到 broker 就当没有，不阻塞删除）。"""
        if not refs:
            return []
        try:
            broker = self.app._broker()
            active = broker.lease_manager.list_active()
        except Exception:
            return []
        wanted = set(refs)
        return [a for a in active if a.get("res") in wanted]


    def _upload(self, payload: bytes, name: str, vpath: str,
                policy: str = None) -> dict:
        """把上传字节写到服务端专属临时文件，再交给 put 命令入库。

        源路径完全由服务端生成，前端无法指定——否则 put 可读本机任意文件。
        """
        import tempfile
        from pathlib import Path
        tmp_dir = tempfile.mkdtemp(prefix=WRITE_TMP_PREFIX)
        tmp_path = Path(tmp_dir) / ("upload-" + secrets.token_hex(8))
        try:
            tmp_path.write_bytes(payload)
            # 明文临时文件：仅本人可读写（Windows 上 chmod 语义有限，尽量收紧）
            try:
                tmp_path.chmod(0o600)
            except OSError:
                pass
            args = ["put", str(tmp_path), "--name", name, "--path", vpath]
            if policy:
                args += ["--policy", policy]
            return self._cmd(*args)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                Path(tmp_dir).rmdir()
            except OSError:
                pass

    def _download(self, ref: str) -> dict:
        """导出到服务端临时文件再读回，走 export（过闸门），不走 get。"""
        import base64
        import tempfile
        from pathlib import Path
        tmp_dir = tempfile.mkdtemp(prefix=WRITE_TMP_PREFIX)
        out = Path(tmp_dir) / ("export-" + secrets.token_hex(8))
        try:
            meta = self._cmd("export", ref, "--out", str(out))
            if not out.exists():
                raise ApiError(500, "E_ERROR", "导出未生成文件")
            payload = out.read_bytes()
            name = _safe_upload_name(meta.get("name") or ref[:8])
            return {
                "ref": ref,
                "name": name,
                "mime": meta.get("mime") or "application/octet-stream",
                "size": len(payload),
                "policy": meta.get("egress_policy"),
                "enforced": meta.get("enforced"),
                "data": base64.b64encode(payload).decode("ascii"),
            }
        finally:
            try:
                out.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                Path(tmp_dir).rmdir()
            except OSError:
                pass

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
        if path == "/api/profiles":
            from dsai.core import profile as P
            return {
                "current": P.current(),
                "active": getattr(self.app, "_profile_slug", None),
                "profiles": P.list_all(),
            }
        if path == "/api/settings":
            from dsai.core import settings as S
            return S.describe(getattr(self.app, "identity", None))
        if path == "/api/sessions":
            from dsai.core import session as S
            return {"sessions": S.list_sessions(self.app)}
        if path == "/api/session":
            from dsai.core import session as S
            target = self._need(qs, "path")
            return {"session": target,
                    "messages": S.transcript(self.app, target)}
        if path == "/api/ping":
            return {
                "ui": "cockpit",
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
        # ---- v2 驾驶舱：全部只读，复用命令层 ----
        if path == "/api/overview":
            return self._overview()
        if path == "/api/caps":
            return self._cmd("egress", "cap", "list")
        if path == "/api/interconnect":
            return self._interconnect()
        if path == "/api/trade":
            return self._trade_snapshot()
        if path == "/api/egress-log":
            return self._cmd("egress", "log", str(self._int(qs, "limit", 50, 1, 200)))
        if path == "/api/audit":
            return self._cmd("audit", str(self._int(qs, "limit", 50, 1, 200)))
        if path == "/api/entities":
            return self._cmd("entity", "list", "--limit",
                             str(self._int(qs, "limit", 50, 1, 500)))
        if path == "/api/entity-graph":
            return self._cmd("entity", "graph")
        if path == "/api/doctor":
            return self._doctor()
        if path == "/api/models":
            return self._cmd("model", "list")
        if path == "/api/sync":
            return self._sync_snapshot()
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

    def _overview(self) -> dict:
        """概览落地页：聚合多个轻量只读命令，一屏看懂本机状态。

        只取计数与摘要，不做全文检索或明文读取——聚合端点不该变成新的
        数据通道。任何单项取不到都给空值，不让整页因为一个子系统挂掉。
        """
        def safe(fn, default):
            try:
                return fn()
            except ApiError:
                return default

        stats = safe(lambda: self._cmd("stats"),
                     {"total_items": 0, "total_size": 0, "by_classification": {}})
        eg = safe(lambda: self._cmd("egress", "policy"),
                  {"counts": {}, "special": []})
        caps = safe(lambda: self._cmd("egress", "cap", "list"),
                    {"device_cap": None, "leases": []})
        entities = safe(lambda: self._cmd("entity", "list", "--limit", "1"),
                        {"entities": [], "stats": {}})
        sync = self._sync_snapshot()          # 内部已兜底未配置场景

        cap_count = 0
        if isinstance(caps, dict):
            if isinstance(caps.get("device_cap"), dict):
                cap_count += 1
            cap_count += len(caps.get("leases") or [])
        estats = (entities or {}).get("stats") or {} if isinstance(entities, dict) else {}
        counts = (eg or {}).get("counts") or {} if isinstance(eg, dict) else {}

        return {
            "stats": stats,
            "egress": counts,
            "sync": sync,
            "entities": {
                "total": estats.get("entities", 0),
                "links": estats.get("links", 0),
                "corrections": estats.get("corrections", 0),
            },
            "caps": cap_count,
            "did": getattr(getattr(self.app, "identity", None), "did", "") or "",
            "profile": getattr(self.app, "_profile_slug", None) or "default",
            # 徽章显示的是「新条目出站下限」：写死 gated 会和真实设置对不上
            "default_policy": _default_policy(self.app),
            "version": self._version(),
        }

    def _doctor(self) -> dict:
        """完整自检报告。

        这是 UI 里唯一不经命令层的视图（见 docs/ui-v2-plan.md §2.1）：
        `_cmd_doctor` 在 warn/fail 时故意抛错，拿不到报告；而驾驶舱必须
        把问题项显示出来。Doctor.run() 纯只读，不碰明文、不写库。
        """
        from dsai.core.doctor import Doctor

        identity = getattr(self.app, "identity", None)
        vault = getattr(self.app, "vault", None)
        gate_fn = getattr(self.app, "_egress_gate_or_none", None)
        gate = gate_fn() if callable(gate_fn) else None
        with self._lock:                       # 与命令层一致：串行化，避免并发读
            return Doctor(identity, vault, gate).run()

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
                               exc.message, exc.hint,
                               details=getattr(exc, "details", None))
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

    @staticmethod
    def _error_payload(exc: "ApiError") -> dict:
        err = {"code": exc.code, "message": exc.message}
        if exc.hint:
            err["hint"] = exc.hint
        if exc.details:
            err["details"] = exc.details
        return {"ok": False, "error": err}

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
