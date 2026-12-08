#!/usr/bin/env python3
"""本机多档案（v3 P1）。

一台机器上多个互不可见的保险库。设计上有三条硬约束：

1. **默认档案沿用 ``~/.dsai`` 本身**，命名档案放 ``~/.dsai/profiles/<slug>/``。
   这样升级不会搬动任何既有数据，老安装零感知。
2. **档案之间零共享**：没有跨档案引用、没有跨档案搜索、没有凭证复用。
   档案的边界就是主密钥的边界。
3. **档案名不写进审计明文**。登记表只存 slug 与 DID 前 8 位——它必须能在
   解锁前读取（档案选择页要列出来），所以只能是明文，那就更不能放敏感信息。

登记表 ``~/.dsai/registry.json`` 只回答三个问题：有哪些档案、当前是哪个、
各自何时创建。密钥材料一概不在里面。
"""

import json
import os
import re
import secrets
import shutil
from pathlib import Path

DEFAULT_SLUG = "default"
REGISTRY_NAME = "registry.json"
PROFILES_SUBDIR = "profiles"

# slug 会落到目录名，所以只收 ASCII 小写。中文名不做支持——不是歧视，
# 是 Windows 上混合编码的目录名会在备份/同步环节出各种意外。
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

RESERVED = {DEFAULT_SLUG, PROFILES_SUBDIR, "profiles", "keys", "meta", "rules"}


class ProfileError(Exception):
    """档案操作被拒绝。消息直接给用户看。"""

    def __init__(self, message, hint=None):
        super().__init__(message)
        self.message = message
        self.hint = hint


# ---- 路径 ----

def root() -> Path:
    """档案体系根目录（即默认档案的数据目录）。"""
    return Path.home() / ".dsai"


def resolve(slug: str) -> Path:
    """slug → 数据目录。``default`` 就是根目录自身。"""
    slug = (slug or DEFAULT_SLUG).strip() or DEFAULT_SLUG
    if slug == DEFAULT_SLUG:
        return root()
    if not _SLUG_RE.match(slug):
        raise ProfileError(
            f"档案名不合法: {slug!r}",
            hint="只允许小写字母、数字、连字符与下划线，长度 1-32，且不能以连字符开头",
        )
    return root() / PROFILES_SUBDIR / slug


def _registry_path() -> Path:
    return root() / REGISTRY_NAME


# ---- 登记表 ----

def _blank() -> dict:
    return {"version": 1, "current": DEFAULT_SLUG, "profiles": {}}


def load() -> dict:
    """读登记表；不存在或损坏时返回一份空表（不抛错，档案体系必须可用）。"""
    path = _registry_path()
    if not path.exists():
        return _blank()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _blank()
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        return _blank()
    data.setdefault("version", 1)
    data.setdefault("current", DEFAULT_SLUG)
    return data


def save(reg: dict) -> None:
    path = _registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def ensure_default() -> dict:
    """确保默认档案已登记。

    老安装的 ``~/.dsai`` 里只有 ``.keys/identity.json``，没有登记表。
    这里把它补登记进去，而不是要求用户迁移——升级即用。
    """
    reg = load()
    entry = reg["profiles"].get(DEFAULT_SLUG)
    if entry is None:
        ident = root() / ".keys" / "identity.json"
        did8 = ""
        created = ""
        if ident.exists():
            try:
                kf = json.loads(ident.read_text(encoding="utf-8"))
                did8 = (kf.get("did") or "")[-8:]
                created = kf.get("created") or ""
            except Exception:
                pass
        reg["profiles"][DEFAULT_SLUG] = {"created": created, "did8": did8}
        save(reg)
    return reg


def slugs() -> list:
    """已存在的档案 slug（按 default 优先、其余字母序）。"""
    reg = ensure_default()
    found = [s for s in reg["profiles"] if resolve(s).exists()]
    found.sort(key=lambda s: (s != DEFAULT_SLUG, s))
    return found


def current() -> str:
    reg = ensure_default()
    cur = reg.get("current") or DEFAULT_SLUG
    if cur not in reg["profiles"] or not resolve(cur).exists():
        return DEFAULT_SLUG
    return cur


def set_current(slug: str) -> None:
    """切换当前档案。

    只改登记表，不碰任何密钥。调用方必须自己负责「切换后重新解锁」——
    缓存主密钥会让「切了档案却还在读旧库」这种事故变得可能。
    """
    if slug not in slugs():
        raise ProfileError(f"档案不存在: {slug}")
    reg = load()
    reg["current"] = slug
    save(reg)


# ---- 生命周期 ----

def describe(slug: str) -> dict:
    """单个档案的展示信息（不含任何密钥材料）。"""
    path = resolve(slug)
    reg = load()
    entry = reg["profiles"].get(slug) or {}
    did8 = entry.get("did8") or ""
    if not did8:
        ident = path / ".keys" / "identity.json"
        if ident.exists():
            try:
                did8 = (json.loads(ident.read_text(encoding="utf-8")).get("did") or "")[-8:]
            except Exception:
                pass
    return {
        "slug": slug,
        "path": str(path),
        "created": entry.get("created") or "",
        "did8": did8,
        "exists": path.exists(),
        "is_current": slug == current(),
    }


def list_all() -> list:
    return [describe(s) for s in slugs()]


def create(slug: str) -> Path:
    """建目录并登记。真正的 register（生成主密钥）由身份层完成。"""
    slug = (slug or "").strip()
    if not slug:
        raise ProfileError("档案名不能为空")
    if slug in RESERVED:
        raise ProfileError(f"{slug!r} 是保留名，换个名字")
    if not _SLUG_RE.match(slug):
        raise ProfileError(
            f"档案名不合法: {slug!r}",
            hint="只允许小写字母、数字、连字符与下划线，长度 1-32",
        )
    path = resolve(slug)
    if path.exists():
        raise ProfileError(f"档案已存在: {slug}")
    path.mkdir(parents=True, exist_ok=False)
    reg = ensure_default()
    reg["profiles"][slug] = {"created": _now(), "did8": ""}
    save(reg)
    return path


def backfill_did(slug: str, did: str) -> None:
    """注册完成后回填 DID 后 8 位，供档案列表展示。"""
    reg = ensure_default()
    entry = reg["profiles"].get(slug)
    if entry is None:
        entry = {"created": _now()}
        reg["profiles"][slug] = entry
    entry["did8"] = (did or "")[-8:]
    save(reg)


def rename(old: str, new: str) -> Path:
    """改档案名（移动目录）。默认档案不允许改名。"""
    if old == DEFAULT_SLUG:
        raise ProfileError("默认档案不能改名")
    if old not in slugs():
        raise ProfileError(f"档案不存在: {old}")
    new = (new or "").strip()
    if new in RESERVED or not _SLUG_RE.match(new or ""):
        raise ProfileError(f"档案名不合法: {new!r}")
    if resolve(new).exists():
        raise ProfileError(f"目标档案已存在: {new}")
    src, dst = resolve(old), resolve(new)
    src.rename(dst)
    reg = ensure_default()
    entry = reg["profiles"].pop(old, {})
    reg["profiles"][new] = entry
    if reg.get("current") == old:
        reg["current"] = new
    save(reg)
    return dst


def destroy(slug: str) -> dict:
    """删除档案目录（**调用方必须先销毁条目**）。

    这里只做两件事：覆写文件、删目录、从登记表移除。
    「先逐条 rm 再删目录」的顺序由命令层保证——反过来会留下
    「目录没了但密文还在」的孤儿数据，那比不删更糟。
    """
    if slug == DEFAULT_SLUG:
        raise ProfileError(
            "默认档案不能删除",
            hint="它是 ~/.dsai 本身。要换库请新建一个档案并切换过去",
        )
    if slug not in slugs():
        raise ProfileError(f"档案不存在: {slug}")
    path = resolve(slug)
    files = secure_remove_tree(path)
    reg = ensure_default()
    reg["profiles"].pop(slug, None)
    if reg.get("current") == slug:
        reg["current"] = DEFAULT_SLUG
    save(reg)
    return {"slug": slug, "files_overwritten": files}


def secure_remove_tree(path: Path) -> int:
    """三次随机覆写后 unlink，再删空目录。

    不声称 SSD 上物理不可恢复——那需要 ATA Secure Erase 或整盘加密，
    不是应用层能保证的事。这里做到的是「文件系统层面不留原字节」。
    """
    path = Path(path)
    if not path.exists():
        return 0
    count = 0
    files = [p for p in path.rglob("*") if p.is_file()]
    for p in files:
        try:
            size = p.stat().st_size
            if size:
                with open(p, "r+b") as f:
                    for _ in range(3):
                        f.seek(0)
                        f.write(secrets.token_bytes(size))
                        f.flush()
                        os.fsync(f.fileno())
            p.unlink()
            count += 1
        except OSError:
            try:
                p.unlink()
                count += 1
            except OSError:
                pass
    for p in sorted(path.rglob("*"), key=lambda x: len(str(x)), reverse=True):
        if p.is_dir():
            try:
                p.rmdir()
            except OSError:
                pass
    try:
        path.rmdir()
    except OSError:
        pass
    return count


# ---- 密码校验（切档案 / 改安全设置都要用） ----

def verify_password(identity, password: str) -> bool:
    """用已解锁身份的主密钥校验口令，不新建身份、不落任何状态。"""
    if not identity or not getattr(identity, "is_unlocked", False):
        return False
    key_path = Path(identity.keys_dir) / "identity.json"
    if not key_path.exists():
        return False
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:
        return False
    try:
        kf = json.loads(key_path.read_text(encoding="utf-8"))
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32,
            salt=bytes.fromhex(kf["salt"]), iterations=500000,
        )
        enc_key = kdf.derive((password or "").encode())
        master = AESGCM(enc_key).decrypt(
            bytes.fromhex(kf["nonce"]), bytes.fromhex(kf["encrypted_key"]), None
        )
    except Exception:
        return False
    return secrets.compare_digest(master, identity.get_master_key())


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
