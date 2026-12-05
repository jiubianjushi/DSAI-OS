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

        conn.execute("""
            CREATE TABLE IF NOT EXISTS embeddings (
                ref TEXT PRIMARY KEY,
                vector TEXT,
                dim INTEGER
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
            f"SELECT ref, schema, size, classification, created, tags, summary, pii, "
            f"fingerprint FROM items WHERE {where} ORDER BY created DESC",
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

    def _log_access(self, ref: str, action: str, details: str = ""):
        """记录访问日志"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            INSERT INTO access_log (ref, action, timestamp, details)
            VALUES (?, ?, datetime('now'), ?)
        """, (ref, action, details))
        conn.commit()
        conn.close()
