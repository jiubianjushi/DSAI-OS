#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 加密数据保险箱
"""

import os
import json
import hmac
import hashlib
import secrets
import sqlite3
from pathlib import Path
from typing import Optional, Iterator, List
from dataclasses import dataclass

from dsai.core import vpath


def now_ts() -> str:
    """统一时间戳格式（UTC，与 SQLite ``datetime('now')`` 同格式）。

    合并时按字符串比较先后，格式必须一致——一半 ``datetime('now')``、
    一半 ISO8601 带 ``T``，字典序会对不上真实先后，静默选出错的赢家。
    """
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class DataItem:
    """统一数据项"""
    ref: str
    schema: str
    payload: bytes
    meta: dict

    @property
    def size(self) -> int:
        return len(self.payload)


class DataVault:
    """最小数据保险箱 — 所有数据加密存储，通过内容寻址"""

    def __init__(self, data_dir: Path, master_key: bytes):
        self.data_dir = Path(data_dir)
        self.raw_dir = self.data_dir / "raw"
        self.meta_dir = self.data_dir / ".meta"
        self.master_key = master_key

        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self._init_index()

    @property
    def device_id(self) -> str:
        """本机在该保险箱下的设备标识（``.sync_device_id``，首次访问即生成）。

        ``origin_device`` 要与同步看到的 ``device_id`` 是同一个东西，否则
        合并时的「设备字典序」会拿两个不同的命名空间比较，结果不可复现。
        因此这里和 ``ResilientSync`` 共用同一个文件，只此一处生成。
        """
        path = self.data_dir / ".sync_device_id"
        if path.is_file():
            did = path.read_text(encoding="utf-8").strip()
            if did:
                return did
        did = secrets.token_hex(16)
        path.write_text(did, encoding="utf-8")
        return did

    def _init_index(self):
        """初始化 SQLite 索引"""
        self.db_path = self.meta_dir / "index.db"
        conn = sqlite3.connect(str(self.db_path))

        conn.execute("""
            CREATE TABLE IF NOT EXISTS items (
                ref TEXT PRIMARY KEY,
                schema TEXT,
                size INTEGER,
                classification TEXT,
                created TEXT,
                tags TEXT,
                summary TEXT,
                fingerprint TEXT,
                pii TEXT,
                access_count INTEGER DEFAULT 0,
                last_access TEXT,
                media_meta TEXT
            )
        """)

        # 迁移：为旧库补成长期新增列
        cols = [r[1] for r in conn.execute("PRAGMA table_info(items)")]
        if "summary" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN summary TEXT")
        if "fingerprint" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN fingerprint TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_items_fingerprint "
                "ON items(fingerprint)"
            )
        if "pii" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN pii TEXT")

        # v0.6.0 M2：元数据三列。没有这三列，入库即丢失「它是什么文件、
        # 放在哪」，列表认不出、导出还原不了、更无法组织成目录。
        added_name = "name" not in cols
        if added_name:
            conn.execute("ALTER TABLE items ADD COLUMN name TEXT")
        if "mime" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN mime TEXT")
        if "path" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN path TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_items_path ON items(path)")

        # v0.6.0 M3：出站策略档位（open / gated / never）。
        # 先落库的好处是避免二次迁移：v0.9 的完整闸门只需要读这一列，
        # 不必再动一次全库。
        if "egress_policy" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN egress_policy TEXT")
        # 旧条目回填：只有 public/shareable 给 open，其余（含 sensitive 与带
        # PII 的）一律 gated 起。never 不自动设——「连密文都不出本机」这种
        # 代价必须由用户明确承担，不能由迁移替人决定。
        conn.execute("""
            UPDATE items SET egress_policy = CASE
                WHEN lower(COALESCE(classification, '')) IN ('public', 'shareable')
                    THEN 'open'
                ELSE 'gated'
            END
            WHERE egress_policy IS NULL OR egress_policy = ''
        """)

        # v0.6.0 M4：合并语义需要「谁改的、改了几次、什么时候改的」。
        # 没有这三列，两台设备对同一 ref 的元数据分歧只能靠「本地优先」蒙，
        # 而本地优先在双向同步里必然产生两种结果——两端各留一份自己的版本。
        if "rev" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN rev INTEGER DEFAULT 0")
        if "updated_at" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN updated_at TEXT")
        if "origin_device" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN origin_device TEXT")
        # 媒体元数据（时长/采样率/声道…）单独一列存 JSON：塞进 tags 会污染搜索，
        # 塞进 summary 会污染摘要，两者都是用户可见的语义字段。
        if "media_meta" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN media_meta TEXT")
        # 旧条目回填：rev 从 1 起（0 无法与「远端没有版本号」区分），
        # updated_at 退回 created，origin_device 留空（未知写入设备）。
        conn.execute("UPDATE items SET rev = 1 WHERE rev IS NULL OR rev = 0")
        conn.execute(
            "UPDATE items SET updated_at = COALESCE(NULLIF(created, ''), "
            "datetime('now')) WHERE updated_at IS NULL OR updated_at = ''"
        )

        # 旧条目回填：name 保持空（显示与导出回退到 ref 前缀，不编造假文件名），
        # mime 用通用二进制类型，path 落根目录。
        conn.execute(
            "UPDATE items SET path = ? WHERE path IS NULL OR path = ''", ("/",)
        )
        conn.execute(
            "UPDATE items SET mime = 'application/octet-stream' "
            "WHERE mime IS NULL OR mime = ''"
        )

        # 虚拟目录表：只记录「显式存在但可能没有条目」的目录。有父无子、
        # 有子无父都算坏状态，因此 ensure_dir 会把祖先一并登记。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dirs (
                path TEXT PRIMARY KEY,
                created TEXT
            )
        """)
        conn.execute(
            "INSERT OR IGNORE INTO dirs (path, created) VALUES (?, datetime('now'))",
            ("/",),
        )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS access_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ref TEXT,
                action TEXT,
                timestamp TEXT,
                details TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS embeddings (
                ref TEXT PRIMARY KEY,
                vector TEXT,
                dim INTEGER
            )
        """)

        # 出站审计（F5）。刻意存 ref_digest 而非明文 ref：日志本身不该成为
        # 一份「哪些条目被导出过」的明文索引。cap_id / enforced 是给 v0.9
        # 凭证层预留的——M3 时期 enforced 恒为 0 或 1（open 档），
        # 而那批 enforced=0 的记录正是「当时确实没凭证」的证据。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS egress_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT,
                ref_digest TEXT,
                policy TEXT,
                target_id TEXT,
                target_type TEXT,
                purpose TEXT,
                decision TEXT,
                reason_code TEXT,
                enforced INTEGER DEFAULT 0,
                cap_id TEXT,
                ts TEXT,
                bytes INTEGER DEFAULT 0,
                result TEXT
            )
        """)

        # 同步墓碑（v0.6.0 M4）。它和消亡期的 ``tombstone`` 审计表不是一回事：
        # 那张表记的是「销毁了什么」（含指纹、原因，只在本机），这张表记的是
        # 「这个 ref 在同步世界里已经死了」——只带最小字段，随清单上传，是
        # 跨设备删除的唯一权威。名字分开（sync_）避免两套语义混用。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sync_tombstones (
                ref TEXT PRIMARY KEY,
                deleted_at TEXT,
                rev INTEGER DEFAULT 0,
                origin_device TEXT,
                reason TEXT
            )
        """)

        # 元数据冲突副本（M4）。刻意不写进 items：ref 是密文哈希，往 items
        # 里塞 ``ref.conflict.xxx`` 这种伪条目，会让 pull 去找一份并不存在的
        # 密文，也破坏「ref 即内容」的不变式。落败版本原样存这里，可查可查回。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sync_conflicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ref TEXT,
                winner_device TEXT,
                loser_device TEXT,
                loser_meta TEXT,
                detected_at TEXT
            )
        """)

        # ---- 提炼层：实体、关系与抽取足迹（v0.8.0 M7）----
        #
        # 三张表的分工不许混：
        #   entities        实体本身（去重后唯一），``norm`` 是合并口径
        #   item_entities   条目 ↔ 实体 多对多，带 source 区分「规则抽的」与
        #                   「人手工改的」——人工纠正必须能压过规则重抽
        #   item_refs       条目正文里显式写下的 ``ref:`` 引用（显式边）
        #
        # entities 刻意不存 mentions：计数一旦物化就会和 item_entities 漂移
        # （删条目、重抽、人工纠正都要同步减），而 COUNT 聚合在几千条量级
        # 是毫秒级的。派生数据不落库，只落「事实」。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                norm TEXT NOT NULL,
                first_seen TEXT,
                UNIQUE(kind, norm)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS item_entities (
                ref TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                source TEXT DEFAULT 'rule',
                confidence REAL DEFAULT 1.0,
                PRIMARY KEY (ref, entity_id)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_item_entities_entity "
            "ON item_entities(entity_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_item_entities_ref "
            "ON item_entities(ref)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS item_refs (
                src TEXT NOT NULL,
                dst TEXT NOT NULL,
                source TEXT DEFAULT 'body',
                PRIMARY KEY (src, dst)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_item_refs_dst ON item_refs(dst)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS entity_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ref TEXT,
                entity_id INTEGER,
                action TEXT,
                detail TEXT,
                ts TEXT
            )
        """)
        # 抽取足迹：0 实体的条目也必须留痕，否则「没抽到」与「还没抽」
        # 分不开，每次 ``extract --missing`` 都会把同一批空条目重扫一遍。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS entity_extracted (
                ref TEXT PRIMARY KEY,
                at TEXT,
                entities INTEGER DEFAULT 0
            )
        """)
        # 人工否定：用户删掉的实体关系若只删 item_entities，下次重抽会原样
        # 加回来——「我改过了」变成「改了也白改」。否定必须是持久事实。
        conn.execute("""
            CREATE TABLE IF NOT EXISTS entity_exclusions (
                ref TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                ts TEXT,
                PRIMARY KEY (ref, entity_id)
            )
        """)

        conn.commit()
        conn.close()

    def put(self, schema: str, raw_data: bytes,
            classification: str = "personal",
            tags: List[str] = None,
            summary: str = "",
            pii: List[str] = None,
            name: str = "",
            mime: str = "",
            path: str = "/",
            egress_policy: str = None,
            media_meta: dict = None) -> str:
        """存入数据：分类 → 加密 → 哈希寻址 → 索引

        ``name`` / ``mime`` / ``path`` 是 v0.6.0 起记录的来源信息：文件名、
        内容类型、所在虚拟目录。它们只是元数据，不参与 ``ref`` 计算——
        内容寻址的权威始终是密文哈希，改路径不会改变条目身份。

        ``egress_policy`` 不给时按分类取默认值（见
        :func:`dsai.core.egress.default_policy`）。入库即定档，避免「先存进来、
        回头再补策略」的那段无策略窗口。
        """
        if tags is None:
            tags = []
        if pii is None:
            pii = []

        if egress_policy is None:
            from dsai.core.egress import default_policy
            egress_policy = default_policy(classification, pii)

        encrypted = self._encrypt(raw_data)
        ref = hashlib.sha256(encrypted).hexdigest()
        fingerprint = self._content_fingerprint(raw_data)

        dirpath = vpath.normalize(path)

        subdir = self.raw_dir / ref[:2]
        subdir.mkdir(exist_ok=True)

        file_path = subdir / ref[2:]
        with open(file_path, "wb") as f:
            f.write(encrypted)

        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            INSERT OR REPLACE INTO items
            (ref, schema, size, classification, created, tags, summary, fingerprint,
             pii, name, mime, path, egress_policy, rev, updated_at, origin_device,
             media_meta)
            VALUES (?, ?, ?, ?, datetime('now'), ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
        """, (ref, schema, len(raw_data), classification, json.dumps(tags),
              summary, fingerprint, json.dumps(pii),
              name or "", mime or "application/octet-stream", dirpath,
              egress_policy, now_ts(), self.device_id,
              json.dumps(media_meta, ensure_ascii=False) if media_meta else None))
        # 目录登记与写入同一事务连接：否则并发下会出现「有父无子」的悬空目录
        for ancestor in vpath.ancestors(dirpath):
            conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) "
                "VALUES (?, datetime('now'))", (ancestor,),
            )
        conn.commit()
        conn.close()

        self._log_access(ref, "CREATE", f"schema={schema}")
        return ref

    def _content_fingerprint(self, raw_data: bytes) -> str:
        """内容指纹：HMAC-SHA256(master_key, 明文)。

        用于精确内容去重（相同明文 → 相同指纹，与随机加密产生的 ref 无关）。

        为何不用裸 sha256(明文)：低熵数据（身份证号、银行卡、手机号）可被
        字典/彩虹表攻击还原。HMAC 以 master_key 为密钥，指纹仅在用户侧可计算，
        第三方无法枚举，且不同用户的主密钥不同，无法跨用户比对——符合数据主权。
        """
        return hmac.new(self.master_key, raw_data, hashlib.sha256).hexdigest()

    def get(self, ref: str) -> Optional[bytes]:
        """读取数据"""
        file_path = self.raw_dir / ref[:2] / ref[2:]
        if not file_path.exists():
            return None

        with open(file_path, "rb") as f:
            encrypted = f.read()

        data = self._decrypt(encrypted)
        self._update_access(ref)
        self._log_access(ref, "READ")
        return data

    def get_meta(self, ref: str) -> Optional[dict]:
        """读取单条数据的元数据（不解密内容）。

        供 ACL / 凭证资源作用域匹配使用：给定 ref，返回其 schema、
        classification、summary 等元信息，用于判定 single / schema /
        classification 类作用域是否命中。
        """
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute(
            "SELECT ref, schema, size, classification, created, tags, summary, pii, "
            "name, mime, path, egress_policy, rev, updated_at, origin_device, "
            "fingerprint, media_meta FROM items WHERE ref = ?", (ref,),
        ).fetchone()
        conn.close()

        if not row:
            return None
        return {
            "ref": row[0],
            "schema": row[1],
            "size": row[2],
            "classification": row[3],
            "created": row[4],
            "tags": json.loads(row[5]) if row[5] else [],
            "summary": row[6] or "",
            "pii": json.loads(row[7]) if row[7] else [],
            "name": row[8] or "",
            "mime": row[9] or "application/octet-stream",
            "path": row[10] or "/",
            "egress_policy": row[11] or "gated",
            "rev": int(row[12] or 0),
            "updated_at": row[13] or "",
            "origin_device": row[14] or "",
            "fingerprint": row[15],
            "media_meta": json.loads(row[16]) if row[16] else {},
        }

    def duplicate(self, ref: str, name: str = "", path: str = "") -> Optional[str]:
        """库内复制一条数据，返回新条目的 ref（源不存在返回 ``None``）。

        加密是随机的，所以同一份明文再次入库会得到**不同的 ref**——这是真副本，
        不是硬链接。关键约束：**出站策略、分类、PII 标记、标签一律继承源条目**。
        否则复制一条 ``never`` 的数据会得到 ``gated`` 的新条目，等于给数据开了
        一个绕开闸门的后门（复制是逃逸出站策略最省事的路径）。
        """
        meta = self.get_meta(ref)
        if not meta:
            return None
        raw = self.get(ref)
        if raw is None:
            return None
        return self.put(
            meta.get("schema") or "file",
            raw,
            classification=meta.get("classification") or "personal",
            tags=list(meta.get("tags") or []),
            summary=meta.get("summary") or "",
            pii=list(meta.get("pii") or []),
            name=name or meta.get("name") or "",
            mime=meta.get("mime") or "application/octet-stream",
            path=path or meta.get("path") or vpath.ROOT,
            egress_policy=meta.get("egress_policy") or "gated",
            # 媒体元数据是内容属性（时长/采样率），复制时必须一并带走——
            # 少了它，副本在界面上会显示成「时长未知」，而字节明明一样。
            media_meta=meta.get("media_meta") or None,
        )

    def set_egress_policy(self, ref: str, policy: str) -> bool:
        """改某条目的出站策略；条目不存在返回 ``False``。
        只改元数据，不重写密文、不改 ``ref``——策略是「怎么对待它」的意见，
        不是「它是什么」的事实。改元数据即 ``rev + 1``：这是合并时判断
        「谁的版本更新」的唯一依据，藏在策略里的改动也得算一次写入。
        """
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "UPDATE items SET egress_policy = ?, rev = COALESCE(rev, 0) + 1, "
                "updated_at = ?, origin_device = ? WHERE ref = ?",
                (policy, now_ts(), self.device_id, ref),
            )
            conn.commit()
            ok = cur.rowcount > 0
        finally:
            conn.close()
        if ok:
            self._log_access(ref, "EGRESS_POLICY", f"policy={policy}")
        return ok

    # ---- 同步墓碑与冲突（v0.6.0 M4） ----

    def record_tombstone(self, ref: str, rev: Optional[int] = None,
                         reason: str = "") -> dict:
        """写入同步墓碑：标记「这个 ref 在同步世界里已删除」。

        ``rev`` 不给时取条目当前版次 +1——删除是比任何一次编辑都新的一次
        「修改」，否则一条 rev 更高的编辑会让墓碑失效、把删掉的东西复活。
        条目已不在库里（如重复写墓碑）就沿用旧墓碑的 rev。
        """
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute("SELECT rev FROM items WHERE ref = ?", (ref,)).fetchone()
            old = conn.execute(
                "SELECT rev FROM sync_tombstones WHERE ref = ?", (ref,)
            ).fetchone()
            if rev is None:
                base = int(row[0] or 0) if row else int(old[0] or 0) if old else 0
                rev = base + 1
            ts = now_ts()
            conn.execute(
                "INSERT OR REPLACE INTO sync_tombstones "
                "(ref, deleted_at, rev, origin_device, reason) VALUES (?, ?, ?, ?, ?)",
                (ref, ts, rev, self.device_id, reason),
            )
            conn.commit()
        finally:
            conn.close()
        return {"ref": ref, "deleted_at": ts, "rev": rev,
                "origin_device": self.device_id, "reason": reason}

    def list_tombstones(self) -> dict:
        """全部同步墓碑，``{ref: {...}}``。"""
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT ref, deleted_at, rev, origin_device, reason FROM sync_tombstones"
        ).fetchall()
        conn.close()
        return {
            r[0]: {"ref": r[0], "deleted_at": r[1] or "", "rev": int(r[2] or 0),
                   "origin_device": r[3] or "", "reason": r[4] or ""}
            for r in rows
        }

    def clear_tombstone(self, ref: str) -> bool:
        """撤销墓碑（条目在更高 rev 上被重新编辑过）。"""
        conn = sqlite3.connect(str(self.db_path))
        cur = conn.execute("DELETE FROM sync_tombstones WHERE ref = ?", (ref,))
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def apply_tombstone(self, tomb: dict) -> None:
        """原样写入一条合并后的墓碑（rev 由合并结果决定，不在此 +1）。"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            "INSERT OR REPLACE INTO sync_tombstones "
            "(ref, deleted_at, rev, origin_device, reason) VALUES (?, ?, ?, ?, ?)",
            (tomb["ref"], tomb.get("deleted_at") or now_ts(),
             int(tomb.get("rev") or 0), tomb.get("origin_device") or "",
             tomb.get("reason") or ""),
        )
        conn.commit()
        conn.close()

    def drop_item(self, ref: str) -> None:
        """只摘索引、不动密文：墓碑落地的执行动作。

        密文留着是有意的——``rm`` 仍走 Shredder 立即销毁，但「别的设备删了
        这一条」的本地落地没必要做密码学擦除（数据本来就有另一份），
        留给 ``sync gc`` 统一清理，避免 pull 时长时间占用。
        """
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("DELETE FROM items WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM embeddings WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM item_entities WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM item_refs WHERE src = ? OR dst = ?", (ref, ref))
        conn.execute("DELETE FROM entity_extracted WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM entity_exclusions WHERE ref = ?", (ref,))
        conn.commit()
        conn.close()
        self._log_access(ref, "SYNC_DELETE", "tombstone applied")

    def record_conflict(self, ref: str, winner: dict, loser: dict) -> int:
        """落败的元数据版本另存一行（不静默丢弃）。

        同一条冲突会被两端、以及反复 push 重复检测到。按 ``(ref, loser_meta)``
        去重：否则每同步一次就多一条副本，用户看到的是「冲突越来越多」，
        实际上只有一次。
        """
        payload = json.dumps(loser, ensure_ascii=False, sort_keys=True)
        conn = sqlite3.connect(str(self.db_path))
        try:
            for row in conn.execute(
                "SELECT id, loser_meta FROM sync_conflicts WHERE ref = ?", (ref,)
            ):
                if row[1] and json.dumps(
                    json.loads(row[1]), ensure_ascii=False, sort_keys=True
                ) == payload:
                    return row[0]
            cur = conn.execute(
                "INSERT INTO sync_conflicts "
                "(ref, winner_device, loser_device, loser_meta, detected_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (ref, winner.get("origin_device") or "",
                 loser.get("origin_device") or "",
                 payload, now_ts()),
            )
            cid = cur.lastrowid
            conn.commit()
            return cid
        finally:
            conn.close()

    def list_conflicts(self) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT id, ref, winner_device, loser_device, loser_meta, detected_at "
            "FROM sync_conflicts ORDER BY id"
        ).fetchall()
        conn.close()
        return [
            {"id": r[0], "ref": r[1], "winner_device": r[2] or "",
             "loser_device": r[3] or "", "detected_at": r[5] or "",
             "loser_meta": json.loads(r[4]) if r[4] else {}}
            for r in rows
        ]

    def drop_conflict(self, conflict_id: int) -> bool:
        conn = sqlite3.connect(str(self.db_path))
        cur = conn.execute("DELETE FROM sync_conflicts WHERE id = ?", (conflict_id,))
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    # ---- 提炼层：实体与关系（v0.8.0 M7）----

    def upsert_entity(self, kind: str, name: str, norm: str) -> int:
        """写入实体并返回 id。``(kind, norm)`` 唯一——同一实体的不同写法
        在归一化后落到一行，靠调用方给对 ``norm``，这里不猜。"""
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute(
                "SELECT id FROM entities WHERE kind = ? AND norm = ?",
                (kind, norm),
            ).fetchone()
            if row:
                return int(row[0])
            cur = conn.execute(
                "INSERT INTO entities (kind, name, norm, first_seen) "
                "VALUES (?, ?, ?, ?)",
                (kind, name, norm, now_ts()),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def link_entity(self, ref: str, entity_id: int,
                    source: str = "rule", confidence: float = 1.0) -> None:
        """建立条目↔实体关系。

        ``source`` 有实质作用：重抽时只清理 ``source='rule'`` 的旧关系，
        人工纠正（``manual``）必须留下来——否则用户改一次、下次抽取就抹一次。
        """
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT OR REPLACE INTO item_entities "
                "(ref, entity_id, source, confidence) VALUES (?, ?, ?, ?)",
                (ref, entity_id, source, float(confidence)),
            )
            conn.commit()
        finally:
            conn.close()

    def unlink_entity(self, ref: str, entity_id: int) -> bool:
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "DELETE FROM item_entities WHERE ref = ? AND entity_id = ?",
                (ref, entity_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def clear_rule_links(self, ref: str) -> int:
        """清掉某条目的全部规则关系（保留人工关系），供重抽前使用。"""
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "DELETE FROM item_entities WHERE ref = ? AND source = 'rule'",
                (ref,),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def exclude_entity(self, ref: str, entity_id: int) -> None:
        """记下「这条目不认这个实体」，重抽时按此表过滤。"""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT OR REPLACE INTO entity_exclusions (ref, entity_id, ts) "
                "VALUES (?, ?, ?)",
                (ref, entity_id, now_ts()),
            )
            conn.commit()
        finally:
            conn.close()

    def excluded_ids(self, ref: str) -> set:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT entity_id FROM entity_exclusions WHERE ref = ?", (ref,)
        ).fetchall()
        conn.close()
        return {int(r[0]) for r in rows}

    def unexclude_entity(self, ref: str, entity_id: int) -> bool:
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "DELETE FROM entity_exclusions WHERE ref = ? AND entity_id = ?",
                (ref, entity_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def mark_extracted(self, ref: str, count: int) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT OR REPLACE INTO entity_extracted (ref, at, entities) "
                "VALUES (?, ?, ?)",
                (ref, now_ts(), int(count)),
            )
            conn.commit()
        finally:
            conn.close()

    def extracted_refs(self) -> set:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute("SELECT ref FROM entity_extracted").fetchall()
        conn.close()
        return {r[0] for r in rows}

    def missing_extraction(self, limit: Optional[int] = None) -> List[str]:
        """尚未抽取过实体的条目（含「抽过但 0 实体」——它已有足迹）。"""
        conn = sqlite3.connect(str(self.db_path))
        sql = (
            "SELECT i.ref FROM items i "
            "LEFT JOIN entity_extracted e ON e.ref = i.ref "
            "WHERE e.ref IS NULL ORDER BY i.created DESC"
        )
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = conn.execute(sql).fetchall()
        conn.close()
        return [r[0] for r in rows]

    def record_item_ref(self, src: str, dst: str, source: str = "body") -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "INSERT OR IGNORE INTO item_refs (src, dst, source) VALUES (?, ?, ?)",
                (src, dst, source),
            )
            conn.commit()
        finally:
            conn.close()

    def clear_item_refs(self, src: str) -> int:
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute("DELETE FROM item_refs WHERE src = ?", (src,))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def item_refs_out(self, ref: str) -> List[str]:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT dst FROM item_refs WHERE src = ? ORDER BY dst", (ref,)
        ).fetchall()
        conn.close()
        return [r[0] for r in rows]

    def item_refs_in(self, ref: str) -> List[str]:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT src FROM item_refs WHERE dst = ? ORDER BY src", (ref,)
        ).fetchall()
        conn.close()
        return [r[0] for r in rows]

    def find_ref_by_prefix(self, token: str) -> Optional[str]:
        """按前缀解析 ref：唯一命中才返回，歧义（多于一个）返回 ``None``。

        ``ref`` 是 64 位十六进制，8 位前缀在实际量级下不会撞；但接口不假设
        这一点，宁可返回「没有」也不替用户挑一个。
        """
        t = (token or "").strip().lower()
        if not t:
            return None
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT ref FROM items WHERE ref = ? OR ref LIKE ? LIMIT 3",
            (t, t + "%"),
        ).fetchall()
        conn.close()
        if not rows:
            return None
        for r in rows:
            if r[0] == t:
                return r[0]
        return rows[0][0] if len(rows) == 1 else None

    def find_entity(self, kind: str, norm: str) -> Optional[dict]:
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute(
            "SELECT id, kind, name, norm, first_seen FROM entities "
            "WHERE kind = ? AND norm = ?",
            (kind, norm),
        ).fetchone()
        conn.close()
        if not row:
            return None
        return {"id": row[0], "kind": row[1], "name": row[2],
                "norm": row[3], "first_seen": row[4] or ""}

    def resolve_entity(self, name: str, kind: str = None) -> List[dict]:
        """按名称找实体：先精确，再忽略大小写与空白的包含匹配。

        返回列表而不是单个：``张伟`` 可能同时是人名与公司名的一部分，
        让调用方看到歧义，而不是替它选一个。
        """
        needle = (name or "").strip()
        if not needle:
            return []
        conn = sqlite3.connect(str(self.db_path))
        params = [needle]
        cond = "(name = ? OR norm = ?)"
        params = [needle, needle.lower()]
        sql = (f"SELECT id, kind, name, norm, first_seen FROM entities "
               f"WHERE {cond}")
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        rows = conn.execute(sql, tuple(params)).fetchall()
        if not rows:
            sql = ("SELECT id, kind, name, norm, first_seen FROM entities "
                   "WHERE norm LIKE ?")
            params = [f"%{needle.lower()}%"]
            if kind:
                sql += " AND kind = ?"
                params.append(kind)
            rows = conn.execute(sql + " LIMIT 20", tuple(params)).fetchall()
        conn.close()
        return [
            {"id": r[0], "kind": r[1], "name": r[2], "norm": r[3],
             "first_seen": r[4] or ""}
            for r in rows
        ]

    def list_entities(self, kind: str = None, limit: int = 50,
                      min_items: int = 1) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        sql = (
            "SELECT e.id, e.kind, e.name, COUNT(ie.ref) AS n, e.first_seen "
            "FROM entities e JOIN item_entities ie ON ie.entity_id = e.id "
        )
        params = []
        if kind:
            sql += "WHERE e.kind = ? "
            params.append(kind)
        sql += "GROUP BY e.id HAVING n >= ? ORDER BY n DESC, e.name LIMIT ?"
        params.extend([int(min_items), int(limit)])
        rows = conn.execute(sql, tuple(params)).fetchall()
        conn.close()
        return [
            {"id": r[0], "kind": r[1], "name": r[2],
             "item_count": r[3], "first_seen": r[4] or ""}
            for r in rows
        ]

    def entity_items(self, entity_id: int, limit: int = 200) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT i.ref, i.schema, i.size, i.classification, i.created, "
            "i.tags, i.summary, i.name, i.path, ie.source, ie.confidence "
            "FROM item_entities ie JOIN items i ON i.ref = ie.ref "
            "WHERE ie.entity_id = ? ORDER BY i.created DESC LIMIT ?",
            (entity_id, int(limit)),
        ).fetchall()
        conn.close()
        return [
            {"ref": r[0], "schema": r[1], "size": r[2], "classification": r[3],
             "created": r[4], "tags": json.loads(r[5]) if r[5] else [],
             "summary": r[6] or "", "name": r[7] or "", "path": r[8] or "/",
             "source": r[9] or "rule", "confidence": r[10]}
            for r in rows
        ]

    def entity_cooccurrence(self, entity_id: int, limit: int = 10) -> List[dict]:
        """共现关系：与给定实体出现在同一条目里的其他实体，按共同条目数排序。"""
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT e.id, e.kind, e.name, COUNT(*) AS shared "
            "FROM item_entities a "
            "JOIN item_entities b ON b.ref = a.ref AND b.entity_id <> a.entity_id "
            "JOIN entities e ON e.id = b.entity_id "
            "WHERE a.entity_id = ? "
            "GROUP BY e.id ORDER BY shared DESC, e.name LIMIT ?",
            (entity_id, int(limit)),
        ).fetchall()
        conn.close()
        return [
            {"id": r[0], "kind": r[1], "name": r[2], "shared": r[3]}
            for r in rows
        ]

    def top_cooccurrence(self, min_shared: int = 2, limit: int = 20) -> List[dict]:
        """全局共现排行：哪两个实体最常在同一批条目里一起出现。

        只统计 ``a < b`` 一侧，避免同一对出现两次；``min_shared`` 默认 2，
        因为「一起出现过一次」几乎不构成关系。
        """
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT a.entity_id, b.entity_id, COUNT(*) AS n "
            "FROM item_entities a "
            "JOIN item_entities b ON b.ref = a.ref AND b.entity_id > a.entity_id "
            "GROUP BY a.entity_id, b.entity_id HAVING n >= ? "
            "ORDER BY n DESC LIMIT ?",
            (int(min_shared), int(limit)),
        ).fetchall()
        out = []
        for x, y, n in rows:
            ea = conn.execute(
                "SELECT kind, name FROM entities WHERE id = ?", (x,)
            ).fetchone()
            eb = conn.execute(
                "SELECT kind, name FROM entities WHERE id = ?", (y,)
            ).fetchone()
            if not ea or not eb:
                continue
            out.append({
                "shared": n,
                "a": {"id": x, "kind": ea[0], "name": ea[1]},
                "b": {"id": y, "kind": eb[0], "name": eb[1]},
            })
        conn.close()
        return out

    def prune_orphan_entities(self) -> int:
        """删除没有任何条目引用的实体（条目被删/被纠正后留下的空壳）。

        只删「零引用」的，不删「引用少」的：少不等于无效，可能是唯一一次
        提及，正好是用户要找的那条。
        """
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "DELETE FROM entities WHERE id NOT IN "
                "(SELECT DISTINCT entity_id FROM item_entities)"
            )
            conn.execute(
                "DELETE FROM entity_exclusions WHERE entity_id NOT IN "
                "(SELECT id FROM entities)"
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def entity_stats(self) -> dict:
        conn = sqlite3.connect(str(self.db_path))
        total = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        by_kind = dict(conn.execute(
            "SELECT kind, COUNT(*) FROM entities GROUP BY kind"
        ).fetchall())
        links = conn.execute("SELECT COUNT(*) FROM item_entities").fetchone()[0]
        manual = conn.execute(
            "SELECT COUNT(*) FROM item_entities WHERE source = 'manual'"
        ).fetchone()[0]
        refs = conn.execute("SELECT COUNT(*) FROM item_refs").fetchone()[0]
        corrections = conn.execute(
            "SELECT COUNT(*) FROM entity_corrections"
        ).fetchone()[0]
        extracted = conn.execute(
            "SELECT COUNT(*) FROM entity_extracted"
        ).fetchone()[0]
        conn.close()
        return {
            "entities": total,
            "by_kind": by_kind,
            "links": links,
            "manual_links": manual,
            "explicit_refs": refs,
            "corrections": corrections,
            "extracted_items": extracted,
        }

    def record_correction(self, ref: str, entity_id: int, action: str,
                          detail: dict) -> int:
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "INSERT INTO entity_corrections (ref, entity_id, action, detail, ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (ref, entity_id, action,
                 json.dumps(detail, ensure_ascii=False, sort_keys=True), now_ts()),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def list_corrections(self, limit: int = 50) -> List[dict]:
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT id, ref, entity_id, action, detail, ts FROM entity_corrections "
            "ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        conn.close()
        out = []
        for r in rows:
            try:
                detail = json.loads(r[4]) if r[4] else {}
            except Exception:
                detail = {"raw": r[4]}
            out.append({"id": r[0], "ref": r[1], "entity_id": r[2],
                        "action": r[3], "detail": detail, "ts": r[5] or ""})
        return out

    def apply_meta(self, item: dict) -> None:
        """写入一条来自远端的元数据（不改密文、不加 rev）。

        合并结果直接落库，所以这里必须原样写 ``rev``/``updated_at``/
        ``origin_device``——若走普通 UPDATE 顺手 +1，每次同步都会造出
        新版本，两端会永远在「谁更新」上打转。
        """
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            """
            INSERT OR REPLACE INTO items
            (ref, schema, size, classification, created, tags, summary, fingerprint,
             pii, name, mime, path, egress_policy, rev, updated_at, origin_device)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item["ref"], item.get("schema"), item.get("size"),
             item.get("classification"), item.get("created"),
             json.dumps(item.get("tags") or []), item.get("summary") or "",
             item.get("fingerprint"), json.dumps(item.get("pii") or []),
             item.get("name") or "", item.get("mime") or "application/octet-stream",
             vpath.normalize(item.get("path") or vpath.ROOT),
             item.get("egress_policy") or "gated",
             int(item.get("rev") or 0), item.get("updated_at") or "",
             item.get("origin_device") or ""),
        )
        for ancestor in vpath.ancestors(
                vpath.normalize(item.get("path") or vpath.ROOT)):
            conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) "
                "VALUES (?, datetime('now'))", (ancestor,),
            )
        conn.commit()
        conn.close()

    def set_embedding(self, ref: str, vector: List[float]) -> None:
        """存储语义向量（供语义搜索/去重）。

        向量为明文衍生元数据（不含原文），存 SQLite embeddings 表，
        由 UDI 在 create 时调用。core 层只负责存取，相似度计算在 ai 层。
        """
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            "INSERT OR REPLACE INTO embeddings (ref, vector, dim) VALUES (?, ?, ?)",
            (ref, json.dumps(vector), len(vector)),
        )
        conn.commit()
        conn.close()

    def get_embedding(self, ref: str) -> Optional[List[float]]:
        """读取单条数据的语义向量。"""
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute(
            "SELECT vector FROM embeddings WHERE ref = ?", (ref,),
        ).fetchone()
        conn.close()
        if not row or not row[0]:
            return None
        return json.loads(row[0])

    def all_embeddings(self) -> Iterator:
        """遍历所有 (ref, vector)，供语义搜索逐条比对。"""
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.execute("SELECT ref, vector FROM embeddings")
        for ref, raw in cursor:
            if raw:
                try:
                    yield ref, json.loads(raw)
                except (TypeError, ValueError):
                    continue
        conn.close()

    def delete(self, ref: str, reason: str = "") -> bool:
        """删除数据（密码学销毁）"""
        file_path = self.raw_dir / ref[:2] / ref[2:]
        if not file_path.exists():
            return False

        size = file_path.stat().st_size
        with open(file_path, "r+b") as f:
            for _ in range(3):
                f.seek(0)
                f.write(secrets.token_bytes(size))
                f.flush()
                os.fsync(f.fileno())

        file_path.unlink()

        conn = sqlite3.connect(str(self.db_path))
        conn.execute("DELETE FROM items WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM embeddings WHERE ref = ?", (ref,))
        # 提炼层不留悬空关系：条目没了，指向它的实体链接、它自己的显式
        # 引用、以及抽取足迹都该一起走（否则 ``entity show`` 会列出一堆
        # 点不进去的 ref）。
        conn.execute("DELETE FROM item_entities WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM item_refs WHERE src = ? OR dst = ?", (ref, ref))
        conn.execute("DELETE FROM entity_extracted WHERE ref = ?", (ref,))
        conn.execute("DELETE FROM entity_exclusions WHERE ref = ?", (ref,))
        conn.commit()
        conn.close()

        self._log_access(ref, "DELETE", reason)
        return True

    def query(self, schema: str = None,
              classification: str = None,
              tag: str = None,
              path: str = None) -> Iterator[dict]:
        """查询数据（仅返回元数据）。

        ``path`` 为``None`` 时全库；给值则只返回该目录**直属**条目（不含
        子目录），目录浏览由 :meth:`list_dir` 组装，两者语义不同不混用。
        """
        conn = sqlite3.connect(str(self.db_path))

        conditions = []
        params = []

        if schema:
            conditions.append("schema = ?")
            params.append(schema)
        if classification:
            conditions.append("classification = ?")
            params.append(classification)
        if tag:
            conditions.append("tags LIKE ?")
            params.append(f"%{tag}%")
        if path is not None:
            conditions.append("path = ?")
            params.append(vpath.normalize(path))

        where = " AND ".join(conditions) if conditions else "1=1"

        cursor = conn.execute(
            f"SELECT ref, schema, size, classification, created, tags, summary, pii, "
            f"fingerprint, name, mime, path, egress_policy, rev, updated_at, "
            f"origin_device, media_meta FROM items WHERE {where} "
            f"ORDER BY created DESC",
            params
        )

        for row in cursor:
            yield {
                "ref": row[0],
                "schema": row[1],
                "size": row[2],
                "classification": row[3],
                "created": row[4],
                "tags": json.loads(row[5]),
                "summary": row[6] or "",
                "pii": json.loads(row[7]) if row[7] else [],
                "fingerprint": row[8],
                "name": row[9] or "",
                "mime": row[10] or "application/octet-stream",
                "path": row[11] or "/",
                "egress_policy": row[12] or "gated",
                "rev": int(row[13] or 0),
                "updated_at": row[14] or "",
                "origin_device": row[15] or "",
                "media_meta": json.loads(row[16]) if row[16] else {},
            }

        conn.close()

    def find_by_fingerprint(self, fingerprint: str) -> Optional[dict]:
        """按内容指纹找已存在的条目（导入去重用）。

        去重权威是**内容指纹**，不是 ``ref``：``ref`` 每次加密都用新 nonce，
        同一份明文两次入库得到不同 ``ref``，但指纹相同。也不是 ``path``——
        同一内容出现在不同路径仍算重复。
        """
        if not fingerprint:
            return None
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute(
            "SELECT ref, name, path FROM items WHERE fingerprint = ? LIMIT 1",
            (fingerprint,),
        ).fetchone()
        conn.close()
        if not row:
            return None
        return {"ref": row[0], "name": row[1] or "", "path": row[2] or "/"}

    def ensure_dir(self, path) -> List[str]:
        """创建目录（含全部祖先），返回本次新建的路径列表。"""
        target = vpath.normalize(path)
        conn = sqlite3.connect(str(self.db_path))
        created = []
        for ancestor in vpath.ancestors(target):
            cur = conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) VALUES (?, datetime('now'))",
                (ancestor,),
            )
            if cur.rowcount > 0:
                created.append(ancestor)
        conn.commit()
        conn.close()
        return created

    def has_dir(self, path) -> bool:
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute(
            "SELECT 1 FROM dirs WHERE path = ?", (vpath.normalize(path),)
        ).fetchone()
        conn.close()
        return row is not None

    def items_under(self, path) -> List[dict]:
        """某目录**整棵子树**下的全部条目（含子目录里的），供删目录前清点。"""
        target = vpath.normalize(path)
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT ref, name, path FROM items"
        ).fetchall()
        conn.close()
        return [
            {"ref": ref, "name": name or "", "path": vpath.normalize(p or vpath.ROOT)}
            for ref, name, p in rows
            if vpath.is_under(p or vpath.ROOT, target)
        ]

    def remove_dir(self, path, recursive: bool = False) -> dict:
        """删除虚拟目录行（**只清目录树，不碰任何条目密文**）。

        条目销毁必须走 ``Shredder``（``rm`` 的密码学销毁语义不可降级为「删行」），
        所以非递归模式下目录里还有条目或子目录就报错，由调用方决定怎么处理。
        递归模式也只删除**已经没有条目挂着**的目录行——调用方要先销毁条目，
        再调这里收尾，顺序反了会留下指向空目录的条目。
        """
        target = vpath.normalize(path)
        if target == vpath.ROOT:
            raise ValueError("不能删除根目录")

        conn = sqlite3.connect(str(self.db_path))
        all_dirs = [r[0] for r in conn.execute("SELECT path FROM dirs")]
        subtree = sorted({p for p in all_dirs
                          if p and vpath.is_under(p, target)})
        item_rows = conn.execute("SELECT ref, path FROM items").fetchall()
        remaining = [(ref, vpath.normalize(p or vpath.ROOT))
                     for ref, p in item_rows
                     if vpath.is_under(p or vpath.ROOT, target)]

        if remaining and not recursive:
            conn.close()
            raise ValueError(
                f"目录 {target} 下还有 {len(remaining)} 个条目，"
                "需先销毁条目或改用递归删除"
            )

        # 递归模式下若还有条目挂着，说明调用方没有先销毁，直接拒绝——
        # 静默删目录会把这些条目变成「不存在的目录里的孤儿」，且不产生墓碑。
        if remaining:
            conn.close()
            raise ValueError(
                f"目录 {target} 下仍有 {len(remaining)} 个条目未销毁，"
                "拒绝删除目录行（先销毁条目，再删目录）"
            )

        for p in subtree:
            conn.execute("DELETE FROM dirs WHERE path = ?", (p,))
        conn.commit()
        conn.close()
        return {"removed": subtree}

    def list_dirs(self) -> List[str]:
        """全部目录（排序后），供 ``paths`` 展示。"""
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute("SELECT path FROM dirs").fetchall()
        conn.close()
        return sorted({vpath.normalize(r[0] or "/") for r in rows})

    def item_counts(self) -> dict:
        """每个目录的**直属**条目数（不含子目录）。"""
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT path, COUNT(*) FROM items GROUP BY path"
        ).fetchall()
        conn.close()
        return {vpath.normalize(p or "/"): c for p, c in rows}

    def list_dir(self, path: str = "/") -> dict:
        """列目录：直属条目 + 直属子目录（含子树条目数）。

        子目录来源是 ``dirs`` 表与 ``items.path`` 的并集再补祖先——只信一边
        都会漏：``dirs`` 可能被手工清理过，旧数据也可能没有对应 ``dirs`` 行。
        """
        target = vpath.normalize(path)
        counts = self.item_counts()

        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT ref, schema, size, classification, created, name, mime, path, "
            "pii, egress_policy, media_meta "
            "FROM items WHERE path = ? ORDER BY name, created DESC", (target,)
        ).fetchall()
        conn.close()

        items = [
            {
                "ref": r[0],
                "schema": r[1],
                "size": r[2],
                "classification": r[3],
                "created": r[4],
                "name": r[5] or "",
                "mime": r[6] or "application/octet-stream",
                "path": r[7] or "/",
                "pii": json.loads(r[8]) if r[8] else [],
                "egress_policy": r[9] or "gated",
                "media_meta": json.loads(r[10]) if r[10] else {},
            }
            for r in rows
        ]

        tree = set(self.list_dirs()) | set(counts)
        for p in list(tree):
            tree.update(vpath.ancestors(p))
        children = sorted(
            p for p in tree if p != target and vpath.parent(p) == target
        )

        def subtree_count(directory: str) -> int:
            prefix = directory.rstrip("/") + "/"
            return sum(
                c for p, c in counts.items()
                if p == directory or p.startswith(prefix)
            )

        return {
            "path": target,
            "dirs": [
                {"path": d, "name": vpath.basename(d), "item_count": subtree_count(d)}
                for d in children
            ],
            "items": items,
            "item_count": len(items),
        }

    def set_path(self, ref: str, path: str) -> bool:
        """单条条目改所在目录（不改内容、不改 ref）。"""
        target = vpath.normalize(path)
        conn = sqlite3.connect(str(self.db_path))
        cur = conn.execute(
            "UPDATE items SET path = ?, rev = COALESCE(rev, 0) + 1, "
            "updated_at = ?, origin_device = ? WHERE ref = ?",
            (target, now_ts(), self.device_id, ref),
        )
        for ancestor in vpath.ancestors(target):
            conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) VALUES (?, datetime('now'))",
                (ancestor,),
            )
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def rename(self, ref: str, name: str) -> bool:
        """单条条目改名（name 是展示名，不参与寻址）。"""
        conn = sqlite3.connect(str(self.db_path))
        cur = conn.execute(
            "UPDATE items SET name = ?, rev = COALESCE(rev, 0) + 1, "
            "updated_at = ?, origin_device = ? WHERE ref = ?",
            (name, now_ts(), self.device_id, ref),
        )
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def move_path(self, src: str, dst: str) -> dict:
        """移动整棵子树：把 ``src`` 及其下所有条目/子目录改挂到 ``dst`` 下。"""
        s = vpath.normalize(src)
        d = vpath.normalize(dst)
        if s == vpath.ROOT:
            raise ValueError("不能移动根目录")
        if vpath.is_under(d, s):
            raise ValueError(f"不能把 {s} 移动到它自己的子目录 {d}")

        conn = sqlite3.connect(str(self.db_path))
        dir_rows = [r[0] for r in conn.execute("SELECT path FROM dirs")]
        item_rows = conn.execute("SELECT ref, path FROM items").fetchall()

        moving_dirs = [p for p in dir_rows if p and vpath.is_under(p, s)]
        moving_items = [(ref, p) for ref, p in item_rows
                        if vpath.is_under(p or vpath.ROOT, s)]

        # 先删再插：目标路径可能与源子树内某路径重合（如 /a 移入 /a/b）
        for p in moving_dirs:
            conn.execute("DELETE FROM dirs WHERE path = ?", (p,))
        for p in moving_dirs:
            conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) VALUES (?, datetime('now'))",
                (vpath.rebase(p, s, d),),
            )
        for ancestor in vpath.ancestors(d):
            conn.execute(
                "INSERT OR IGNORE INTO dirs (path, created) VALUES (?, datetime('now'))",
                (ancestor,),
            )
        for ref, p in moving_items:
            conn.execute(
                "UPDATE items SET path = ?, rev = COALESCE(rev, 0) + 1, "
                "updated_at = ?, origin_device = ? WHERE ref = ?",
                (vpath.rebase(p or vpath.ROOT, s, d), now_ts(),
                 self.device_id, ref),
            )
        conn.commit()
        conn.close()
        return {
            "src": s,
            "dst": d,
            "dirs": len(moving_dirs),
            "items": len(moving_items),
        }

    def stats(self) -> dict:
        """数据统计"""
        conn = sqlite3.connect(str(self.db_path))

        total = conn.execute(
            "SELECT COUNT(*), SUM(size) FROM items"
        ).fetchone()

        by_class = conn.execute(
            "SELECT classification, COUNT(*), SUM(size) "
            "FROM items GROUP BY classification"
        ).fetchall()

        conn.close()

        return {
            "total_items": total[0] or 0,
            "total_size": total[1] or 0,
            "by_classification": {
                row[0]: {"count": row[1], "size": row[2]}
                for row in by_class
            }
        }

    def access_hotspots(self, limit: int = 10) -> list:
        """访问热点：按访问次数降序返回条目（含 schema/classification/access_count）。

        供安全评估识别「哪些数据被频繁访问」，尤其敏感数据。
        仅返回 access_count > 0 的条目。
        """
        conn = sqlite3.connect(str(self.db_path))
        rows = conn.execute(
            "SELECT ref, schema, classification, access_count FROM items "
            "WHERE access_count > 0 ORDER BY access_count DESC LIMIT ?",
            (limit,),
        ).fetchall()
        conn.close()
        return [
            {"ref": r[0], "schema": r[1], "classification": r[2],
             "access_count": r[3]}
            for r in rows
        ]

    def audit_log(self, limit: int = 50, action: str = None,
                  ref: str = None) -> list:
        """访问审计：返回访问日志（最近 N 条，可按 action / ref 过滤）。

        action 可选：CREATE / READ / DELETE / CREDENTIAL_READ。
        ``ref`` 用于单条条目的「审计足迹」——v0.7 的详情视图要能看到
        「这条什么时候被谁读过」，而不是只能翻全库日志。
        """
        conn = sqlite3.connect(str(self.db_path))
        clauses, params = [], []
        if action:
            clauses.append("action = ?")
            params.append(action)
        if ref:
            clauses.append("ref = ?")
            params.append(ref)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        cursor = conn.execute(
            f"SELECT id, ref, action, timestamp, details FROM access_log"
            f"{where} ORDER BY id DESC LIMIT ?",
            tuple(params),
        )
        rows = [
            {
                "id": r[0],
                "ref": r[1],
                "action": r[2],
                "timestamp": r[3],
                "details": r[4],
            }
            for r in cursor
        ]
        conn.close()
        return rows

    def monitor_report(self) -> dict:
        """数据监控报告：规模 + 分类 + 访问模式 + 敏感 + 疑似重复。

        成长期起常态化的「守卫」视图，供用户掌握数据健康度。
        """
        conn = sqlite3.connect(str(self.db_path))

        total = conn.execute(
            "SELECT COUNT(*), SUM(size) FROM items"
        ).fetchone()

        by_class = conn.execute(
            "SELECT classification, COUNT(*), SUM(size) "
            "FROM items GROUP BY classification"
        ).fetchall()

        access_counts = dict(conn.execute(
            "SELECT action, COUNT(*) FROM access_log GROUP BY action"
        ).fetchall())

        sensitive = conn.execute(
            "SELECT COUNT(*) FROM items "
            "WHERE classification IN ('critical','sensitive')"
        ).fetchone()[0]

        pii_rows = conn.execute(
            "SELECT pii FROM items WHERE pii IS NOT NULL AND pii != '[]' AND pii != ''"
        ).fetchall()

        conn.close()

        dups = self.find_duplicates()

        # PII 统计：含 PII 的条目数 + 各类型出现次数
        pii_by_type = {}
        for (raw,) in pii_rows:
            try:
                types = json.loads(raw)
            except (TypeError, ValueError):
                continue
            for t in types:
                pii_by_type[t] = pii_by_type.get(t, 0) + 1

        return {
            "total_items": total[0] or 0,
            "total_size": total[1] or 0,
            "by_classification": {
                row[0]: {"count": row[1], "size": row[2]}
                for row in by_class
            },
            "access": {
                "total": sum(access_counts.values()),
                "by_action": access_counts,
            },
            "sensitive_count": sensitive,
            "exact_duplicates": len(dups["exact"]),
            "suspected_duplicates": len(dups["suspected"]),
            "semantic_duplicates": len(dups["semantic"]),
            "pii_items": len(pii_rows),
            "pii_by_type": pii_by_type,
        }

    def find_duplicates(self, semantic_threshold: float = 0.90) -> dict:
        """冗余检测：精确重复 + 疑似重复 + 语义去重（成熟期第三档）。

        - exact：fingerprint 相同 → 内容完全一致（与随机加密产生的 ref 无关）
        - suspected：同 schema + 同 size 但 fingerprint 不同 → 大小碰巧相同，可能误报
        - semantic：embedding 余弦相似度 ≥ 阈值 → 「改几个字」的近重复
          （阈值默认 0.90，决策 #5 已拍板；仅建议不自动删）

        返回 ``{"exact": [...], "suspected": [...], "semantic": [...]}``。
        语义去重仅在存在向量（启用 embedder 写入）时生效，无向量返回空列表。
        """
        conn = sqlite3.connect(str(self.db_path))

        exact_rows = conn.execute("""
            SELECT fingerprint, GROUP_CONCAT(ref) AS refs,
                   GROUP_CONCAT(DISTINCT schema) AS schemas, COUNT(*) AS c
            FROM items WHERE fingerprint IS NOT NULL
            GROUP BY fingerprint HAVING c > 1
        """).fetchall()

        suspected_rows = conn.execute("""
            SELECT schema, size, GROUP_CONCAT(ref) AS refs,
                   GROUP_CONCAT(COALESCE(fingerprint, '')) AS fps, COUNT(*) AS c
            FROM items WHERE size > 0
            GROUP BY schema, size HAVING c > 1
        """).fetchall()

        conn.close()

        exact = [
            {
                "fingerprint": r[0],
                "refs": r[1].split(","),
                "schemas": sorted(set(r[2].split(","))),
                "count": r[3],
            }
            for r in exact_rows
        ]

        suspected = []
        for r in suspected_rows:
            schema, size, refs, fps, count = r
            fp_list = fps.split(",")
            nonempty = [f for f in fp_list if f]
            # 组内所有条目指纹相同且非空 → 属精确重复（已归入 exact），不算疑似
            if len(nonempty) == count and len(set(nonempty)) == 1:
                continue
            suspected.append({
                "schema": schema,
                "size": size,
                "refs": refs.split(","),
                "count": count,
            })

        semantic = self._find_semantic_duplicates(semantic_threshold)

        return {"exact": exact, "suspected": suspected, "semantic": semantic}

    def _find_semantic_duplicates(self, threshold: float) -> list:
        """语义去重：对已存向量两两计算余弦相似度，≥ 阈值归为一组。

        仅建议不自动删（返回候选 + 相似度 + 差异元数据），删除由用户决策。
        无向量或向量少于 2 条时返回空列表。
        """
        from dsai.core.vector import cosine_similarity

        vecs = list(self.all_embeddings())
        if len(vecs) < 2:
            return []

        # 两两比对，相似度 ≥ 阈值视为近重复
        pairs = []
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                ref_i, vec_i = vecs[i]
                ref_j, vec_j = vecs[j]
                score = cosine_similarity(vec_i, vec_j)
                if score >= threshold:
                    pairs.append((ref_i, ref_j, score))

        # 按连通分量合并（传递聚类）
        groups = []
        group_by_ref = {}
        for ref_i, ref_j, score in pairs:
            gi = group_by_ref.get(ref_i)
            gj = group_by_ref.get(ref_j)
            if gi is None and gj is None:
                idx = len(groups)
                groups.append({"refs": [ref_i, ref_j], "scores": [score]})
                group_by_ref[ref_i] = idx
                group_by_ref[ref_j] = idx
            elif gi is None:
                groups[gj]["refs"].append(ref_i)
                groups[gj]["scores"].append(score)
                group_by_ref[ref_i] = gj
            elif gj is None:
                groups[gi]["refs"].append(ref_j)
                groups[gi]["scores"].append(score)
                group_by_ref[ref_j] = gi
            elif gi != gj:
                # 合并两组
                groups[gi]["refs"].extend(groups[gj]["refs"])
                groups[gi]["scores"].extend(groups[gj]["scores"])
                for r in groups[gj]["refs"]:
                    group_by_ref[r] = gi
                groups[gj] = None

        result = []
        for g in groups:
            if g is None:
                continue
            refs = sorted(set(g["refs"]))
            if len(refs) < 2:
                continue
            result.append({
                "refs": refs,
                "count": len(refs),
                "similarity": round(max(g["scores"]), 4),
                "schemas": sorted({
                    (self.get_meta(r) or {}).get("schema", "")
                    for r in refs
                }),
            })

        # 相似度降序
        result.sort(key=lambda x: x["similarity"], reverse=True)
        return result

    def _encrypt(self, data: bytes) -> bytes:
        """使用主密钥派生的数据密钥加密。

        数据密钥 = SHA256(master_key + nonce)，nonce 随密文保存，
        解密时可用相同 nonce 重现密钥（见 SECURITY.md 密钥层级 L3）。
        """
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = secrets.token_bytes(12)
        data_key = hashlib.sha256(self.master_key + nonce).digest()
        aesgcm = AESGCM(data_key)
        return nonce + aesgcm.encrypt(nonce, data, None)

    def _decrypt(self, data: bytes) -> bytes:
        """解密：用密文中的 nonce 重现数据密钥。"""
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce, ciphertext = data[:12], data[12:]
        data_key = hashlib.sha256(self.master_key + nonce).digest()
        aesgcm = AESGCM(data_key)
        return aesgcm.decrypt(nonce, ciphertext, None)

    def _update_access(self, ref: str):
        """更新访问计数"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            UPDATE items
            SET access_count = access_count + 1,
                last_access = datetime('now')
            WHERE ref = ?
        """, (ref,))
        conn.commit()
        conn.close()

    def note_access(self, ref: str, action: str, details: str = ""):
        """写一条审计足迹（供上层模块记录自有动作，如 ``ARCHIVE``）。

        只写 ``access_log``，不动 ``access_count`` / ``last_access``：
        计数表示「被读过几次」，抓取入库不是读，混在一起会让热点统计失真
        （``doctor`` 也要求只读，这条边界同样适用）。
        """
        self._log_access(ref, action, details)

    def _log_access(self, ref: str, action: str, details: str = ""):
        """记录访问日志"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            INSERT INTO access_log (ref, action, timestamp, details)
            VALUES (?, ?, datetime('now'), ?)
        """, (ref, action, details))
        conn.commit()
        conn.close()
