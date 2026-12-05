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
                last_access TEXT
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

        conn.execute("""
            CREATE TABLE IF NOT EXISTS access_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ref TEXT,
                action TEXT,
                timestamp TEXT,
                details TEXT
            )
        """)

        conn.commit()
        conn.close()

    def put(self, schema: str, raw_data: bytes,
            classification: str = "personal",
            tags: List[str] = None,
            summary: str = "",
            pii: List[str] = None) -> str:
        """存入数据：分类 → 加密 → 哈希寻址 → 索引"""
        if tags is None:
            tags = []
        if pii is None:
            pii = []

        encrypted = self._encrypt(raw_data)
        ref = hashlib.sha256(encrypted).hexdigest()
        fingerprint = self._content_fingerprint(raw_data)

        subdir = self.raw_dir / ref[:2]
        subdir.mkdir(exist_ok=True)

        file_path = subdir / ref[2:]
        with open(file_path, "wb") as f:
            f.write(encrypted)

        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            INSERT OR REPLACE INTO items
            (ref, schema, size, classification, created, tags, summary, fingerprint, pii)
            VALUES (?, ?, ?, ?, datetime('now'), ?, ?, ?, ?)
        """, (ref, schema, len(raw_data), classification, json.dumps(tags),
              summary, fingerprint, json.dumps(pii)))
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
            "SELECT ref, schema, size, classification, created, tags, summary, pii "
            "FROM items WHERE ref = ?", (ref,),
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
        }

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
        conn.commit()
        conn.close()

        self._log_access(ref, "DELETE", reason)
        return True

    def query(self, schema: str = None,
              classification: str = None,
              tag: str = None) -> Iterator[dict]:
        """查询数据（仅返回元数据）"""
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

        where = " AND ".join(conditions) if conditions else "1=1"

        cursor = conn.execute(
            f"SELECT ref, schema, size, classification, created, tags, summary, pii "
            f"FROM items WHERE {where} ORDER BY created DESC",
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
            }

        conn.close()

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

    def audit_log(self, limit: int = 50, action: str = None) -> list:
        """访问审计：返回访问日志（最近 N 条，可按 action 过滤）。

        action 可选：CREATE / READ / DELETE / CREDENTIAL_READ。
        """
        conn = sqlite3.connect(str(self.db_path))
        if action:
            cursor = conn.execute(
                "SELECT id, ref, action, timestamp, details FROM access_log "
                "WHERE action = ? ORDER BY id DESC LIMIT ?",
                (action, limit),
            )
        else:
            cursor = conn.execute(
                "SELECT id, ref, action, timestamp, details FROM access_log "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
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
            "pii_items": len(pii_rows),
            "pii_by_type": pii_by_type,
        }

    def find_duplicates(self) -> dict:
        """冗余检测：精确重复 + 疑似重复。

        - exact：fingerprint 相同 → 内容完全一致（与随机加密产生的 ref 无关）
        - suspected：同 schema + 同 size 但 fingerprint 不同 → 大小碰巧相同，可能误报

        返回 ``{"exact": [...], "suspected": [...]}``。精确重复由 HMAC 密钥化
        内容指纹判定（见 ``_content_fingerprint``），完整语义去重（embedding
        相似度）留待成熟期接入本地 AI。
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

        return {"exact": exact, "suspected": suspected}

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

    def _log_access(self, ref: str, action: str, details: str = ""):
        """记录访问日志"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            INSERT INTO access_log (ref, action, timestamp, details)
            VALUES (?, ?, datetime('now'), ?)
        """, (ref, action, details))
        conn.commit()
        conn.close()
