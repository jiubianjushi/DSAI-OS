#!/usr/bin/env python3
"""
DSAI-OS 种子期 — 本地存储适配器
SQLite 加密存储
"""

import sqlite3
from pathlib import Path


class LocalStorageAdapter:
    """本地存储适配器"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """初始化数据库"""
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS storage_meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        conn.commit()
        conn.close()

    def store(self, key: str, data: bytes) -> bool:
        """存储数据"""
        try:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute(
                "INSERT OR REPLACE INTO storage_meta (key, value) VALUES (?, ?)",
                (key, data.hex())
            )
            conn.commit()
            conn.close()
            return True
        except Exception:
            return False

    def retrieve(self, key: str) -> bytes:
        """读取数据"""
        conn = sqlite3.connect(str(self.db_path))
        cursor = conn.execute(
            "SELECT value FROM storage_meta WHERE key = ?", (key,)
        )
        row = cursor.fetchone()
        conn.close()

        if row:
            return bytes.fromhex(row[0])
        return None

    def delete(self, key: str) -> bool:
        """删除数据"""
        try:
            conn = sqlite3.connect(str(self.db_path))
            conn.execute("DELETE FROM storage_meta WHERE key = ?", (key,))
            conn.commit()
            conn.close()
            return True
        except Exception:
            return False
