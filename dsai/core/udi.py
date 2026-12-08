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
    AUDIO = "audio"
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
    #: 原文件名（含扩展名）。空表示来源不明，展示与导出回退到 ref 前缀。
    name: str = ""
    #: 内容类型。空由 vault 落通用二进制类型。
    mime: str = ""
    #: 所在虚拟目录（绝对路径，``/`` 为根）。
    path: str = "/"
    #: 出站策略。空表示按分类取默认（见 ``egress.default_policy``）；
    #: 显式给出时以给出值为准（用户/上层命令的决定优先于分类猜测）。
    egress_policy: str = ""
    #: 媒体元数据（音频的时长/采样率/声道/位深）。空表示非媒体或未探测。
    media_meta: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.tags is None:
            self.tags = []
        if self.pii is None:
            self.pii = []


def _has_text_payload(packet: "UDIPacket") -> bool:
    """这条数据值不值得算语义向量。音频 / 图像 / 视频一律否。

    判据是「内容能不能被当成文本读」：先看 schema，再看 MIME。两者都只用来
    **排除**，不用来下结论——排除错了最多少一个向量，而错算一次要几十秒。
    """
    if packet.schema in ("audio", "photo"):
        return False
    mime = (packet.mime or "").lower()
    return not mime.startswith(("audio/", "video/", "image/"))


class UDI:
    """统一数据接口"""

    def __init__(self, vault, acl=None, embedder=None):
        self.vault = vault
        self.acl = acl
        self.embedder = embedder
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
            "audio": self._handle_audio,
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
            name=processed.name,
            mime=processed.mime,
            path=processed.path,
            egress_policy=processed.egress_policy or None,
            media_meta=processed.media_meta or None,
        )

        # 语义向量：若启用 embedder，则随写入存储向量（供语义搜索/去重）
        #
        # **只对文本做**。把一条 19MB 的 WAV（或图片）解成字符串再送进编码器，
        # 算出来的是一堆对噪声的向量：既检索不到东西，又把入库拖到几十秒。
        # 这不是优化，是正确性——「这条数据的语义」对音频来说不在它的字节里。
        if self.embedder is not None and _has_text_payload(processed):
            try:
                text = processed.payload.decode("utf-8", errors="ignore")
                vector = self.embedder.embed(text)
                self.vault.set_embedding(ref, vector)
            except Exception:
                pass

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
        subject = getattr(credential, "aud", "unknown")
        if not verifier.verify(credential):
            self._deny(ref, subject, "credential verification failed")
        if not self._credential_matches(credential, ref):
            self._deny(ref, subject, "credential not authorized for this resource")
        if not self._acl_allows(credential, ref, "read"):
            self._deny(ref, subject, "ACL denied read")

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
        subject = getattr(credential, "aud", "unknown")
        if not verifier.verify(credential):
            self._deny(ref, subject, "credential verification failed")
        caps = set(getattr(credential, "cap", []) or [])
        if "mutate" not in caps:
            self._deny(ref, subject, "credential lacks mutate capability")
        if not self._credential_matches(credential, ref):
            self._deny(ref, subject, "credential not authorized for this resource")
        if not self._acl_allows(credential, ref, "write"):
            self._deny(ref, subject, "ACL denied write")
        return self.update(ref, packet)

    def check_access(self, subject: str, action: str, ref: str = None,
                     schema: str = None, classification: str = None) -> bool:
        """直接查询本地 ACL 权限（不涉及凭证），供本地策略查询与 CLI 使用。"""
        if self.acl is None:
            return False
        return self.acl.check(
            subject, action, ref=ref, schema=schema, classification=classification
        )

    def _deny(self, ref: str, subject: str, reason: str):
        """记录一次被拒绝的访问尝试，并抛出 PermissionError。

        越权尝试留痕是「每日异常访问」安全评估的数据基础——
        默认拒绝的原则下，被拒的访问本身即是有价值的信号。
        """
        self.vault._log_access(ref, "ACCESS_DENIED", f"subject={subject} reason={reason}")
        raise PermissionError(reason)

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
             tag: str = None,
             path: str = None) -> Iterator[dict]:
        """发现数据（仅元数据）。``path`` 给值则只返回该目录直属条目。"""
        return self.vault.query(schema, classification, tag, path)

    def search(self, query: str, top_k: int = 10) -> Iterator[dict]:
        """搜索：启用 embedder 时语义检索，否则关键词匹配（向后兼容）。"""
        if self.embedder is not None:
            yield from self.semantic_search(query, top_k=top_k)
        else:
            yield from self.vault.query(tag=query)

    def semantic_search(self, query: str, top_k: int = 10) -> Iterator[dict]:
        """语义搜索：向量化查询 → 与全库向量余弦相似度比对 → 降序返回。

        返回条目含 ``score``（相似度 0~1）。无向量存储或未启用 embedder
        时，退回关键词匹配。
        """
        if self.embedder is None:
            yield from self.vault.query(tag=query)
            return

        from dsai.core.vector import cosine_similarity
        qvec = self.embedder.embed(query)

        scored = []
        for ref, vec in self.vault.all_embeddings():
            score = cosine_similarity(qvec, vec)
            if score > 0:
                scored.append((ref, score))

        scored.sort(key=lambda x: x[1], reverse=True)

        for ref, score in scored[:top_k]:
            meta = self.vault.get_meta(ref)
            if meta is None:
                continue
            meta["score"] = round(score, 4)
            yield meta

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

    def _handle_audio(self, packet: UDIPacket) -> UDIPacket:
        """语音。分类走 ``sensitive`` 而不是 ``personal``。

        理由不是「听起来更严重」，而是分类要能反映**脱敏的可行性**：文本里的
        手机号可以打码，语音里的声纹不能——一段原始录音导出去，说话人身份就
        永久跟着走了。分类只影响默认策略（→ ``gated``），真正的判断在
        ``egress.default_policy`` 与用户显式选择；这里不为它自动设 ``never``
        （那会违反「never 只能人显式给」这条不变式）。
        """
        packet.tags.extend(["audio", "voiceprint"])
        packet.classification = "sensitive"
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
