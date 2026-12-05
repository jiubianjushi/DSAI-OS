#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 统一数据接口 (UDI)
所有数据操作的唯一入口
"""

import json
from enum import Enum
from typing import Optional, Iterator, List, Callable
from dataclasses import dataclass, field


class DataSchema(Enum):
    """标准数据模式"""
    CONTACT = "contact"
    MESSAGE = "message"
    FILE = "file"
    NOTE = "note"
    HEALTH = "health"
    LOCATION = "location"
    PHOTO = "photo"
    CUSTOM = "custom"


class Classification(Enum):
    """数据分类"""
    CRITICAL = "critical"
    SENSITIVE = "sensitive"
    PERSONAL = "personal"
    PUBLIC = "public"


@dataclass
class UDIPacket:
    """统一数据包"""
    schema: str
    payload: bytes
    classification: str = "personal"
    tags: List[str] = field(default_factory=list)
    source: str = "user"
    summary: str = ""
    pii: List[str] = field(default_factory=list)

    def __post_init__(self):
        if self.tags is None:
            self.tags = []
        if self.pii is None:
            self.pii = []


class UDI:
    """统一数据接口"""

    def __init__(self, vault, acl=None):
        self.vault = vault
        self.acl = acl
        self._handlers = {}
        self._hooks = []
        self._register_handlers()

    def _register_handlers(self):
        """注册数据模式处理器"""
        self._handlers = {
            "contact": self._handle_contact,
            "message": self._handle_message,
            "file": self._handle_file,
            "note": self._handle_note,
            "health": self._handle_health,
            "location": self._handle_location,
            "photo": self._handle_photo,
        }

    def create(self, packet: UDIPacket) -> str:
        """创建数据"""
        if not self._validate(packet):
            raise ValueError("Invalid packet")

        handler = self._handlers.get(packet.schema, self._handle_generic)
        processed = handler(packet)

        for hook in self._hooks:
            hook("before_create", processed)

        ref = self.vault.put(
            schema=processed.schema,
            raw_data=processed.payload,
            classification=processed.classification,
            tags=processed.tags,
            summary=processed.summary,
            pii=processed.pii,
        )

        for hook in self._hooks:
            hook("after_create", ref, processed)

        return ref

    def read(self, ref: str) -> Optional[bytes]:
        """读取数据"""
        return self.vault.get(ref)

    def read_with(self, ref: str, credential, verifier) -> bytes:
        """带授权凭证读取数据（凭证校验入口）。

        校验顺序：验签 → 查撤销 → 查过期 → 查资源匹配 → 本地 ACL 分级 →
        读取 → 审计联动 → 消耗额度。任何一步失败即抛 PermissionError
        （默认拒绝，显式授权）。
        """
        if not verifier.verify(credential):
            raise PermissionError("Credential verification failed")
        if not self._credential_matches(credential, ref):
            raise PermissionError("Credential not authorized for this resource")
        if not self._acl_allows(credential, ref, "read"):
            raise PermissionError("ACL denied read for this subject")

        data = self.read(ref)
        if data is not None:
            # 审计联动：记录「用哪张凭证、何时、访问了什么」
            self.vault._log_access(
                ref,
                "CREDENTIAL_READ",
                f"iss={credential.iss} aud={credential.aud} cap={','.join(credential.cap)}",
            )
            # 消耗一次额度（lease 的 limit 用完即撤）
            if hasattr(verifier, "consume"):
                verifier.consume(credential)
        return data

    def write_with(self, ref: str, packet: UDIPacket, credential, verifier) -> str:
        """带授权凭证写入（协作修改 / 变异），凭证须含 mutate 能力。

        校验顺序：验签 → 查撤销/过期/约束 → 查 mutate 能力 → 查资源匹配 →
        本地 ACL 写分级 → 写入（不可变，产出新版本并标记旧版 deprecated）。
        任何一步失败即抛 PermissionError（默认拒绝，显式授权）。
        """
        if not verifier.verify(credential):
            raise PermissionError("Credential verification failed")
        caps = set(getattr(credential, "cap", []) or [])
        if "mutate" not in caps:
            raise PermissionError("Credential lacks mutate capability")
        if not self._credential_matches(credential, ref):
            raise PermissionError("Credential not authorized for this resource")
        if not self._acl_allows(credential, ref, "write"):
            raise PermissionError("ACL denied write for this subject")
        return self.update(ref, packet)

    def check_access(self, subject: str, action: str, ref: str = None,
                     schema: str = None, classification: str = None) -> bool:
        """直接查询本地 ACL 权限（不涉及凭证），供本地策略查询与 CLI 使用。"""
        if self.acl is None:
            return False
        return self.acl.check(
            subject, action, ref=ref, schema=schema, classification=classification
        )

    def _acl_allows(self, credential, ref: str, action: str) -> bool:
        """本地 ACL 分级检查（凭证之外的本地策略层）。

        未启用 ACL 时退回仅凭证校验（向后兼容）；启用后以凭证持有者 aud
        为主体，按数据元数据判定其分级是否满足该动作。
        """
        if self.acl is None:
            return True
        subject = getattr(credential, "aud", None)
        if not subject:
            return False
        meta = self.vault.get_meta(ref)
        return self.acl.check(
            subject, action, ref=ref,
            schema=meta["schema"] if meta else None,
            classification=meta["classification"] if meta else None,
        )

    def _credential_matches(self, credential, ref: str) -> bool:
        """资源匹配：single 精确匹配；schema / classification 按数据元数据匹配。

        collection（集合）作用域当前无对应原语，默认拒绝，留待后续阶段。
        """
        res_type = getattr(credential, "res_type", "single")
        if res_type == "single":
            return credential.res == ref

        meta = self.vault.get_meta(ref)
        if meta is None:
            return False
        if res_type == "schema":
            return credential.res == meta["schema"]
        if res_type == "classification":
            return credential.res == meta["classification"]
        return False

    def update(self, ref: str, packet: UDIPacket) -> str:
        """更新数据（不可变：创建新版本）"""
        old_data = self.read(ref)
        if old_data is None:
            raise KeyError(f"Data not found: {ref}")

        new_ref = self.create(packet)
        self._mark_deprecated(ref, new_ref)
        return new_ref

    def delete(self, ref: str, reason: str = "") -> bool:
        """删除数据"""
        return self.vault.delete(ref, reason)

    def find(self, schema: str = None,
             classification: str = None,
             tag: str = None) -> Iterator[dict]:
        """发现数据（仅元数据）"""
        return self.vault.query(schema, classification, tag)

    def search(self, query: str) -> Iterator[dict]:
        """语义搜索（成长期：简单关键词）"""
        return self.vault.query(tag=query)

    def on(self, event: str, callback: Callable):
        """注册生命周期钩子"""
        def wrapper(evt, *args):
            if evt == event:
                callback(*args)
        self._hooks.append(wrapper)

    def _handle_contact(self, packet: UDIPacket) -> UDIPacket:
        packet.tags.append("person")
        packet.classification = "personal"
        return packet

    def _handle_message(self, packet: UDIPacket) -> UDIPacket:
        packet.tags.append("communication")
        packet.classification = "personal"
        return packet

    def _handle_file(self, packet: UDIPacket) -> UDIPacket:
        packet.tags.append("document")
        return packet

    def _handle_note(self, packet: UDIPacket) -> UDIPacket:
        packet.tags.append("knowledge")
        packet.classification = "personal"
        return packet

    def _handle_health(self, packet: UDIPacket) -> UDIPacket:
        packet.classification = "sensitive"
        packet.tags.extend(["health", "protected"])
        return packet

    def _handle_location(self, packet: UDIPacket) -> UDIPacket:
        packet.classification = "sensitive"
        packet.tags.extend(["location", "privacy"])
        return packet

    def _handle_photo(self, packet: UDIPacket) -> UDIPacket:
        packet.tags.append("media")
        packet.classification = "personal"
        return packet

    def _handle_generic(self, packet: UDIPacket) -> UDIPacket:
        return packet

    def _validate(self, packet: UDIPacket) -> bool:
        if not packet.schema or not packet.payload:
            return False
        if len(packet.payload) > 100 * 1024 * 1024:
            return False
        return True

    def _mark_deprecated(self, old_ref: str, new_ref: str):
        """标记旧版本"""
        import sqlite3
        conn = sqlite3.connect(str(self.vault.db_path))
        conn.execute("""
            UPDATE items SET tags = ? WHERE ref = ?
        """, (json.dumps({"deprecated": True, "replaced_by": new_ref}), old_ref))
        conn.commit()
        conn.close()
