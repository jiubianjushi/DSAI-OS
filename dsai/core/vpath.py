#!/usr/bin/env python3
"""DSAI-OS 虚拟目录 — 路径规范化（纯函数，无 I/O）

虚拟目录不是文件系统投影：``path`` 只是 ``items`` 表上的一列元数据，
``ref`` 与内容寻址存储完全不变。因此这里不做任何 stat / mkdir 系统调用，
只负责把用户输入的路径串规范化成唯一形态。

规范形态（normalize 输出）：

- 绝对路径，以 ``/`` 开头
- 不以 ``/`` 结尾（根目录除外，根就是 ``/``）
- 无空段、无 ``.`` 段、无 ``//``
- 拒绝 ``..`` 段（目录穿越）

为什么统一用 ``/`` 而不用 ``os.sep``：路径存在数据库里、会随 sync 同步到
另一平台，用平台相关的分隔符会让同一份数据在两台机器上路径不一致。
出盘（``export --tree``）时才把 ``/`` 换成当前平台分隔符。
"""

ROOT = "/"

#: 单条路径最大层数。超过基本是程序算错或用户误输入，不是真实需求。
MAX_DEPTH = 32

_WINDOWS_ILLEGAL = set('<>:"|?*')

#: 导出到磁盘时必须清洗的段（Windows 保留设备名，创建即失败或变成别的文件）
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class PathError(ValueError):
    """路径非法（穿越、过深、含空字符）。"""


def normalize(path, default: str = ROOT) -> str:
    """把任意输入规范化为绝对目录路径。

    ``""`` / ``None`` / ``"."`` / ``"/"`` 一律返回根 ``/``；相对路径
    ``a/b`` 视为根下的 ``/a/b``（CLI 里用户不会自带前导斜杠）。
    """
    if path is None:
        return default
    text = str(path).strip()
    if not text:
        return default
    if "\x00" in text:
        raise PathError("路径包含空字符")

    # 反斜杠统一按分隔符处理：否则 Windows 用户粘 `C:\notes` 时会被当普通字符
    text = text.replace("\\", "/")

    parts = []
    for seg in text.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise PathError("路径不允许包含 '..'（不允许目录穿越）")
        parts.append(seg)

    if len(parts) > MAX_DEPTH:
        raise PathError(f"路径层数 {len(parts)} 超过上限 {MAX_DEPTH}")
    return ROOT + "/".join(parts)


def split(path) -> list:
    """规范路径 → 段列表（根返回空列表）。"""
    norm = normalize(path)
    return [] if norm == ROOT else norm[1:].split("/")


def join(dirpath, *names) -> str:
    """目录 + 若干名字 → 规范路径。"""
    buf = normalize(dirpath)
    for name in names:
        if name is None or name == "":
            continue
        buf = normalize(buf + "/" + str(name).replace("\\", "/"))
    return buf


def parent(path) -> str:
    """上级目录（根的上级仍是根）。"""
    norm = normalize(path)
    if norm == ROOT:
        return ROOT
    return norm.rsplit("/", 1)[0] or ROOT


def basename(path) -> str:
    """最后一段（根返回空串）。"""
    norm = normalize(path)
    return "" if norm == ROOT else norm.rsplit("/", 1)[1]


def ancestors(path) -> list:
    """从根到自身的全部目录路径，含根，含自身。

    ``ancestors("/a/b")`` → ``["/", "/a", "/a/b"]``。``put`` 靠它把父级目录
    一并登记进 ``dirs`` 表，避免「只建了子目录、父目录不存在」的悬空。
    """
    norm = normalize(path)
    out = [ROOT]
    acc = ""
    for seg in split(norm):
        acc += "/" + seg
        out.append(acc)
    return out


def is_under(path, prefix) -> bool:
    """``path`` 是否等于 ``prefix`` 或在其子树内。"""
    norm = normalize(path)
    base = normalize(prefix)
    if base == ROOT:
        return True
    return norm == base or norm.startswith(base + "/")


def rebase(path, src, dst) -> str:
    """把 ``path`` 里 ``src`` 前缀换成 ``dst``（移动子树时逐条改写 path）。"""
    norm = normalize(path)
    old = normalize(src)
    new = normalize(dst)
    if not is_under(norm, old):
        raise PathError(f"{norm} 不在 {old} 之下")
    if norm == old:
        return new
    suffix = norm[len(old):] if old != ROOT else norm
    return normalize(new + "/" + suffix)


def safe_segment(name: str, fallback: str = "_") -> str:
    """把单个名字清洗成可安全落盘的文件名段。

    虚拟路径里允许任意字符（只是元数据），但 ``export --tree`` 要写到真实
    文件系统：``..`` 会造成越界写入，``:`` ``*`` 在 Windows 建不出来，
    ``CON`` 之类的保留名会被系统改写成别的东西。导出前一律经过这里。
    """
    if name is None:
        return fallback
    text = str(name)
    text = "".join(ch for ch in text if ch not in _WINDOWS_ILLEGAL and ord(ch) >= 32)
    text = text.strip().strip(".").strip()
    if not text:
        return fallback
    stem = text.split(".")[0].upper()
    if stem in _RESERVED:
        text = "_" + text
    return text
