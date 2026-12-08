#!/usr/bin/env python3
"""网页归档（v3 P3）——把网页正文收进库，不做浏览器。

这是系统里第一个**由用户触发的通用出站连接**（同步与模型下载的目标由白名单或
用户配置决定，这里的目标由用户随手输入的 URL 决定）。所以本模块的重点不是
「能不能抓到」，而是**抓取器不能被当成打内网的跳板**。

SSRF 防护逐条对应 ``docs/ui-v3-plan.md`` §2.5：

| 规则 | 落点 |
|---|---|
| 只允许 http / https | :func:`check_target` 的 scheme 判定 |
| 拒绝回环 / 私有 / 链路本地 / 元数据端点 | :func:`_blocked_reason` |
| 解析后对 IP 二次校验 | :func:`check_target`（字面 IP 也走同一判定） |
| 用校验过的 IP 建连 | ``_PinnedConnection`` / ``_PinnedHTTPSConnection`` |
| 每次重定向重新校验 | :func:`fetch` 循环里每跳都调 :func:`check_target` |
| 不发 Cookie / Referer / 身份 | :func:`_http_get` 只发固定几个头 |
| 不执行 JS，只取文本 | :func:`extract_text` |
| 5MB / 15s | ``MAX_BYTES`` / ``TIMEOUT``，读满即截断并标记 |

**为什么必须固定 IP 建连**

只校验一次解析结果、然后让 ``http.client`` 自己再解析一次，中间存在一个
rebinding 窗口：第一次解析返回公网 IP 通过校验，连接时第二次解析返回
127.0.0.1。这里把 TCP 目标固定成校验过的 IP，Host 头与 TLS SNI/证书校验
仍然用域名——两者不可分离，就没有窗口了。

**明确不做**：通用浏览器、多标签、登录态、JS 渲染、视频流、图片下载。
SPA 站点只能拿到骨架文本，这是要如实告知的限制，不是缺陷。
"""

import html as _html
import http.client
import ipaddress
import re
import socket
import ssl
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 5 * 1024 * 1024        # 响应体上限
TIMEOUT = 15.0                     # 连接与读取各自的上限
MAX_REDIRECTS = 3
DEFAULT_DIR = "/网页"

#: 不发任何可能标识本机或会话的请求头。UA 只说明是什么工具，不含身份。
USER_AGENT = "dsai-archive/1.0"
_ALLOWED_SCHEMES = ("http", "https")
_TEXT_PREFIXES = ("text/html", "application/xhtml", "text/plain",
                  "text/xml", "application/xml", "text/markdown")
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class ArchiveError(Exception):
    """抓取被拒或失败。``code`` 直接映射到命令层错误码。"""

    def __init__(self, message, hint=None, code="E_USAGE"):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


# ---- 目标地址判定 ----

def _blocked_reason(ip) -> str:
    """返回拒绝理由；空字符串表示可放行。

    用「不是全球可路由」当主判据（``ipaddress`` 的 ``is_global`` 已经覆盖面很广），
    再对几类高危网段显式命名，好让报错能说清是被哪一条挡住的——
    「目标不可达」式的笼统报错会让人反复重试。
    """
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        # ::ffff:127.0.0.1 这类映射地址必须按内层 IPv4 判，否则绕过所有 IPv4 规则
        return _blocked_reason(ip.ipv4_mapped)
    named = (
        (ip.is_loopback, "本机回环地址"),
        (ip.is_link_local, "链路本地地址（含 169.254.169.254 云元数据端点）"),
        (ip.is_private, "私有网段"),
        (ip.is_multicast, "组播地址"),
        (ip.is_reserved, "保留地址"),
        (ip.is_unspecified, "未指定地址（0.0.0.0 / ::）"),
    )
    for hit, label in named:
        if hit:
            return label
    if not ip.is_global:
        # 100.64/10（CGNAT）、192.0.0.0/24、198.18/15 等：不是私有段但不能出网
        return "非全球可路由地址"
    return ""


def _resolve(host: str, port: int) -> list:
    """解析域名到 IP 列表（去重，保留顺序）。解析失败抛 ArchiveError。"""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise ArchiveError(f"域名解析失败: {host}（{exc}）",
                           hint="确认域名拼写与网络连通性") from exc
    out = []
    for info in infos:
        addr = info[4][0]
        if addr not in out:
            out.append(addr)
    return out


class Target:
    """一次抓取的目标：域名、端口、**已校验**的 IP、请求路径。"""

    __slots__ = ("scheme", "host", "port", "ip", "path", "url")

    def __init__(self, scheme, host, port, ip, path, url):
        self.scheme = scheme
        self.host = host
        self.port = port
        self.ip = ip
        self.path = path
        self.url = url

    @property
    def host_header(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return self.host if self.port == default else f"{self.host}:{self.port}"

    def __repr__(self):        # 便于测试失败时看清是哪一跳
        return f"<Target {self.scheme}://{self.host}:{self.port} -> {self.ip}>"


def check_target(url: str, resolver=None) -> Target:
    """校验 URL 并返回可连接目标。

    **任何一条解析结果落在禁区内都整体拒绝**（不是挑一个能用的）：
    攻击者可以让 DNS 同时返回一个公网 IP 和一个 127.0.0.1，挑着用就正好中招。
    """
    raw = (url or "").strip()
    if not raw:
        raise ArchiveError("URL 不能为空")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise ArchiveError(f"URL 解析失败: {exc}") from exc

    scheme = (parts.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise ArchiveError(
            f"只支持 http / https，收到 {scheme or '(空)'}",
            hint="file:// ftp:// javascript: 这类 scheme 一律拒绝",
            code="E_TARGET_BLOCKED",
        )
    if parts.username or parts.password or "@" in parts.netloc:
        raise ArchiveError(
            "URL 不允许携带用户名或密码",
            hint="带凭据的 URL 多数是钓鱼构造，且会让请求带上身份信息",
            code="E_TARGET_BLOCKED",
        )
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise ArchiveError("URL 缺少主机名", code="E_TARGET_BLOCKED")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise ArchiveError("端口不合法", code="E_TARGET_BLOCKED")
    if not 1 <= port <= 65535:
        raise ArchiveError("端口不合法", code="E_TARGET_BLOCKED")

    # 字面 IP 也走同一套判定：http://10.0.0.1/ 不经过 DNS，不能被漏掉
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        reason = _blocked_reason(literal)
        if reason:
            raise ArchiveError(
                f"拒绝抓取 {host}：{reason}",
                hint="归档只能访问公网地址，内网/本机/元数据端点一律拒绝",
                code="E_TARGET_BLOCKED",
            )
        ips = [str(literal)]
    else:
        ips = (resolver or _resolve)(host, port)
        if not ips:
            raise ArchiveError(f"域名没有解析结果: {host}",
                               code="E_TARGET_BLOCKED")
        for addr in ips:
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:
                raise ArchiveError(f"解析结果不是合法 IP: {addr}",
                                   code="E_TARGET_BLOCKED")
            reason = _blocked_reason(ip)
            if reason:
                raise ArchiveError(
                    f"拒绝抓取 {host}：解析到{reason} {addr}",
                    hint="域名指向内网同样拒绝——这正是 DNS rebinding 的形态",
                    code="E_TARGET_BLOCKED",
                )

    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return Target(scheme, host, port, ips[0], path, raw)


# ---- 传输层 ----

class _PinnedConnection(http.client.HTTPConnection):
    """TCP 连到校验过的 IP，HTTP 层仍认为自己在跟域名说话。"""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._pin_ip = ip

    def _create_connection(self, address, timeout=None, source_address=None):
        return socket.create_connection(
            (self._pin_ip, address[1]), timeout or self.timeout, source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """同上，但 TLS 的 SNI 与证书校验用域名——固定 IP 不等于放弃证书校验。"""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout,
                         context=ssl.create_default_context())
        self._pin_ip = ip

    def _create_connection(self, address, timeout=None, source_address=None):
        return socket.create_connection(
            (self._pin_ip, address[1]), timeout or self.timeout, source_address)


def _http_get(target: Target, timeout: float = TIMEOUT,
              max_bytes: int = MAX_BYTES) -> dict:
    """发一次 GET，返回 ``{status, headers, body, truncated}``。

    只发下面列出的头：没有 Cookie、没有 Referer、没有 Authorization——
    否则「抓个网页」会顺手把本机的会话凭据送出去。
    """
    cls = _PinnedHTTPSConnection if target.scheme == "https" else _PinnedConnection
    conn = cls(target.host, target.port, target.ip, timeout)
    try:
        conn.putrequest("GET", target.path, skip_host=True,
                        skip_accept_encoding=True)
        conn.putheader("Host", target.host_header)
        conn.putheader("User-Agent", USER_AGENT)
        conn.putheader("Accept", "text/html,application/xhtml+xml,"
                                "text/plain;q=0.9,*/*;q=0.1")
        conn.putheader("Accept-Encoding", "identity")
        conn.putheader("Connection", "close")
        conn.endheaders()
        resp = conn.getresponse()
        # 多读 1 字节用来判断是否超限，超了就截断并如实标记
        body = resp.read(max_bytes + 1)
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return {
            "status": resp.status,
            "headers": headers,
            "body": body[:max_bytes],
            "truncated": len(body) > max_bytes,
        }
    except (socket.timeout, TimeoutError):
        raise ArchiveError(f"抓取超时（{timeout:.0f}s）",
                           hint="目标站点可能不可达或响应过慢") from None
    except ssl.SSLError as exc:
        raise ArchiveError(f"TLS 校验失败: {exc}",
                           hint="证书无效的目标不抓——归档不该训练用户忽略证书告警") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ArchiveError(f"抓取失败: {exc}") from exc
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ---- 正文提取 ----

_COMMENT = re.compile(r"(?s)<!--.*?-->")
_HEAD = re.compile(r"(?is)<head\b.*?</head>")
_DROP = re.compile(r"(?is)<(script|style|noscript|svg|iframe|template|canvas)\b"
                   r".*?</\1\s*>")
_BREAK = re.compile(r"(?i)<(?:br|/p|/div|/li|/tr|/h[1-6]|/section|/article|"
                    r"/blockquote|/pre)\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_META_CHARSET = re.compile(r"""charset=["']?\s*([\w.:-]+)""", re.I)


def _plain(text: str) -> str:
    """压平空白：行内多空格合一，丢空行，最多留一个空行分隔段落。"""
    lines = []
    for line in (text or "").replace("\xa0", " ").replace("\u3000", " ").splitlines():
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


def _charset(headers: dict, body: bytes) -> str:
    ctype = headers.get("content-type") or ""
    match = _META_CHARSET.search(ctype)
    if match:
        return match.group(1)
    head = body[:2048].decode("latin-1", "ignore")
    match = _META_CHARSET.search(head)
    return match.group(1) if match else "utf-8"


def _decode(body: bytes, headers: dict) -> str:
    """按声明编码解，解不动再退到 utf-8 / gb18030，最后 replace。"""
    charset = _charset(headers, body)
    for enc in (charset, "utf-8", "gb18030"):
        try:
            return body.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode(charset if charset else "utf-8", "replace")


def extract_text(markup: str, content_type: str = "") -> dict:
    """HTML → 纯文本。返回 ``{title, text}``，不做任何 JS 求值。"""
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in ("text/plain", "text/markdown", "text/x-markdown"):
        return {"title": "", "text": _plain(markup)}

    title = ""
    match = _TITLE.search(markup or "")
    if match:
        title = _plain(_html.unescape(_TAG.sub("", match.group(1))))

    body = _COMMENT.sub("", markup or "")
    body = _HEAD.sub(" ", body)        # head 里只留 title，其余（meta/link）无用
    body = _DROP.sub(" ", body)        # 脚本/样式整段扔掉，别把 JS 当正文
    body = _BREAK.sub("\n", body)
    body = _TAG.sub("", body)
    return {"title": title[:200], "text": _plain(_html.unescape(body))}


# ---- 抓取（含重定向） ----

def fetch(url: str, timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES,
          max_redirects: int = MAX_REDIRECTS, resolver=None,
          transport=None) -> dict:
    """抓一个 URL，返回 ``{url, final_url, host, title, text, ...}``。

    ``resolver`` / ``transport`` 是测试注入口：策略判定与正文提取必须能在
    不联网的前提下被逐条验证。生产路径不传这两个参数。
    """
    current = url
    hops = []
    for index in range(max_redirects + 1):
        target = check_target(current, resolver=resolver)   # 每一跳都重新校验
        resp = (transport or _http_get)(target, timeout, max_bytes)

        if resp["status"] in _REDIRECT_CODES:
            location = (resp.get("headers") or {}).get("location") or ""
            if not location.strip():
                raise ArchiveError(f"HTTP {resp['status']} 重定向缺少 Location")
            nxt = urljoin(current, location.strip())
            hops.append({"from": current, "to": nxt, "status": resp["status"]})
            if index >= max_redirects:
                raise ArchiveError(
                    f"重定向超过 {max_redirects} 次",
                    hint="短链套短链的情况不追——每一跳都要重新过安全检查，不设上限等于放弃这条约束",
                )
            current = nxt
            continue

        if resp["status"] >= 400:
            raise ArchiveError(f"目标返回 HTTP {resp['status']}")
        headers = {k.lower(): v for k, v in (resp.get("headers") or {}).items()}
        ctype = (headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype and not any(ctype.startswith(p) for p in _TEXT_PREFIXES):
            raise ArchiveError(
                f"只归档文本内容，目标返回 {ctype}",
                hint="图片、视频、压缩包不抓——归档不是下载器",
            )
        text = _decode(resp["body"], headers)
        extracted = extract_text(text, ctype)
        return {
            "url": url,
            "final_url": current,
            "host": target.host,
            "title": extracted["title"],
            "text": extracted["text"],
            "content_type": ctype or "text/html",
            "bytes": len(resp["body"]),
            "truncated": bool(resp.get("truncated")),
            "redirects": hops,
        }
    raise ArchiveError("重定向处理异常")     # 理论上不可达


# ---- 入库 ----

def _doc_name(title: str, host: str) -> str:
    """文件名：优先标题，其次站点；统一加 .txt，长度压到 60 字符内。"""
    from dsai.core.vpath import safe_segment

    base = safe_segment((title or "").strip()) if title else ""
    if not base or base == "_":
        base = safe_segment(host) or "网页"
    return f"{base[:60]}.txt"


def _compose(result: dict) -> str:
    """落库正文：来源与抓取时间写进内容本身，导出/迁移都不丢出处。"""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    head = [
        f"来源: {result['final_url']}",
        f"抓取时间: {stamp}",
        f"标题: {result['title'] or '(无)'}",
        f"字数: {len(result['text'])}",
    ]
    if result.get("truncated"):
        head.append(f"注意: 响应体超过 {MAX_BYTES // (1024 * 1024)}MB，正文已截断")
    if result.get("redirects"):
        head.append(f"重定向: {len(result['redirects'])} 次")
    return "\n".join(head) + "\n\n---\n\n" + result["text"] + "\n"


def _policy_for(app, explicit) -> str:
    """归档条目的出站策略。

    默认按内容分类走（网页正文一般是 ``gated``，故 ``default_policy("personal")``），
    再叠上设置里的**新条目出站下限**——归档条目也是新条目，不是例外。
    放宽只能显式 ``--policy`` 逐条做，绝不由设置反推。

    这里曾经自己写了一份 rank 表与「抬高」逻辑，与 ``put`` 各算一遍。现统一走
    ``egress.tighten()``：同一个「下限」在两处算出不同结果，比下限本身失效更难查。
    """
    from dsai.core.egress import default_policy, floor_policy, normalize_policy, tighten

    if explicit:
        try:
            return normalize_policy(explicit)
        except ValueError as exc:
            # 非法档名是参数问题，不是抓取失败——别让它以 500/退出码 1 冒出来
            raise ArchiveError(str(exc), code="E_USAGE") from exc
    return tighten(default_policy("personal", []),
                   floor_policy(getattr(app, "identity", None)))


def archive(app, url: str, path: str = None, name: str = None,
            policy: str = None, timeout: float = TIMEOUT,
            max_bytes: int = MAX_BYTES, resolver=None,
            transport=None) -> dict:
    """抓取 URL 并作为普通加密条目入库。

    走命令层 ``put`` 而不是直接写 vault：这样「入库」这件事的审计（``CREATE``）
    与其它来源完全一致，不需要第二套记账。抓取动作本身另记一条 ``ARCHIVE``，
    **只记 host 不记完整 URL**——URL 的路径与查询串里常有 token 与会话标识。
    """
    from dsai.core import settings as S
    from dsai.core import vpath as vp

    values = S.load(getattr(app, "identity", None))
    if not values.get("interconnect.archive_enabled"):
        raise ArchiveError(
            "网页归档未启用",
            hint="先打开开关（需主密码）：dsai settings set "
                 "interconnect.archive_enabled=true",
            code="E_ARCHIVE_DISABLED",
        )
    if getattr(getattr(app, "opts", None), "offline", False):
        raise ArchiveError(
            "已指定 --offline：网页归档需要联网",
            hint="去掉 --offline 后再抓取",
            code="E_TARGET_BLOCKED",
        )

    result = fetch(url, timeout=timeout, max_bytes=max_bytes,
                   resolver=resolver, transport=transport)
    if not result["text"].strip():
        raise ArchiveError(
            "没有从页面提取到正文",
            hint="目标可能是 JS 渲染的页面（SPA）或纯图片页；本工具不执行脚本",
        )

    chosen = _policy_for(app, policy)
    try:
        target_dir = vp.normalize(path or DEFAULT_DIR)
    except vp.PathError as exc:
        raise ArchiveError(f"目录不合法: {exc}", code="E_USAGE") from exc
    doc_name = _doc_name(name or result["title"], result["host"])
    doc = _compose(result)

    tmpdir = Path(tempfile.mkdtemp(prefix="dsai-archive-"))
    try:
        src = tmpdir / "archive.txt"
        src.write_text(doc, encoding="utf-8")
        stored = app._dispatch(
            ["put", str(src), "--name", doc_name, "--path", target_dir,
             "--policy", chosen],
            capture=True,
        ) or {}
    finally:
        try:
            (tmpdir / "archive.txt").unlink(missing_ok=True)
        except OSError:
            pass
        try:
            tmpdir.rmdir()
        except OSError:
            pass

    ref = stored.get("ref")
    vault = getattr(app, "vault", None)
    if ref and vault is not None:
        try:
            vault.note_access(ref, "ARCHIVE", f"host={result['host']}")
        except Exception:
            pass        # 记不上账不影响入库结果，但 put 的 CREATE 一定在

    return {
        "ref": ref,
        "name": doc_name,
        "path": stored.get("path") or target_dir,
        "url": result["final_url"],
        "input_url": result["url"],
        "host": result["host"],
        "title": result["title"],
        "chars": len(result["text"]),
        "bytes": result["bytes"],
        "truncated": result["truncated"],
        "redirects": result["redirects"],
        "policy": stored.get("policy") or chosen,
        "classification": stored.get("classification"),
    }
