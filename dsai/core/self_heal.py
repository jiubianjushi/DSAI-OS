#!/usr/bin/env python3
"""
DSAI-OS 自愈期 — 规则化自主执行引擎 + 自愈审计留痕

实现自愈期核心能力（决策 #1/#4/#5 已拍板）：

- **规则引擎，非 AI 黑箱**：自主执行由确定性规则驱动（可审计、可预测、
  可回滚），神经网络不直接触发写操作——它只负责「建议」，规则负责「执行」。
- **中低风险按规则自动执行，高风险授权**：低风险规则（孤儿密文清理、
  标签规范化）在 ``run()`` 时自动执行；高风险（孤儿索引、密文长度漂移）
  仅在 ``check()`` 中报告，不自动修复。
- **每条规则附「可回滚」标记**：不可回滚的操作不允许入规则。每次自动执行
  前记录 ``before_state`` 快照，可经 ``rollback()`` 回滚。
- **自愈审计留痕**：每次自动执行写入 ``selfheal_log`` 表（规则/动作/影响
  条目/回滚点/状态），任意动作可追溯、可回滚。

存储一致性自检（决策 #2 本地部分）：
- 孤儿密文：raw 目录有密文、索引无记录（put 中断残留）→ 可自动清理（移回收区）
- 孤儿索引：索引有记录、密文文件缺失（数据损坏）→ 仅报告（应经 sync pull 从远端恢复）
- 密文长度漂移：文件长度 ≠ 明文长度 + 28（nonce 12 + AES-GCM tag 16）→ 仅报告

全部「长」在 DataVault 之上，经同一 index.db 留痕，不另起炉灶。
"""

import json
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

RISK_LOW = "low"
RISK_HIGH = "high"

# AES-GCM 密文 = nonce(12) + ciphertext(明文 + tag 16)，故密文长度 = 明文 + 28
_CIPHERTEXT_OVERHEAD = 12 + 16

# 合法 ref = 64 位十六进制（DataVault 用 sha256(密文) 寻址）
_REF_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_valid_ref(s: str) -> bool:
    """判断字符串是否为合法 ref（64 位 hex）。"""
    return bool(_REF_RE.match(s))


@dataclass
class HealRule:
    """一条自愈规则。

    - ``risk``：low 自动执行 / high 仅报告（须用户显式授权）
    - ``reversible``：是否可回滚——不可回滚的操作不允许入规则（决策 #4）
    - ``detect``：检测问题，返回 issue 列表
    - ``apply``：执行修复，返回 ``{summary, affected, before_state}``
    - ``rollback``：按 ``before_state`` 回滚，返回 ``{summary}``
    """

    rule_id: str
    name: str
    risk: str
    reversible: bool
    description: str
    detect: Callable[["SelfHealEngine"], List[dict]]
    apply: Callable[["SelfHealEngine", dict], dict]
    rollback: Callable[["SelfHealEngine", dict], dict]


# ----------------------------------------------------------------------
# 内置规则：孤儿密文清理（低风险，可回滚）
# ----------------------------------------------------------------------
def _scan_orphan_ciphertext(engine: "SelfHealEngine") -> List[dict]:
    """扫描孤儿密文：raw 目录有文件但 items 索引无记录（put 中断残留）。

    仅认 64 位 hex 命名的密文文件，忽略临时/隐藏文件（如编辑器 swap、.DS_Store），
    避免误清理非密文文件。
    """
    indexed = engine._all_indexed_refs()
    issues = []
    for sub in engine.vault.raw_dir.iterdir():
        if not sub.is_dir():
            continue
        for f in sub.iterdir():
            if not f.is_file():
                continue
            ref = sub.name + f.name
            if not _is_valid_ref(ref):
                continue  # 忽略非密文文件
            if ref not in indexed:
                issues.append({"ref": ref, "path": str(f)})
    return issues


def _detect_orphan_ciphertext(engine: "SelfHealEngine") -> List[dict]:
    """检测孤儿密文（供规则 detect 使用）。"""
    return _scan_orphan_ciphertext(engine)


def _apply_orphan_ciphertext(engine: "SelfHealEngine", issue: dict) -> dict:
    """清理孤儿密文：移动到回收区 ``.trash``（可回滚，不直接删除）。"""
    ref = issue["ref"]
    src = engine.vault.raw_dir / ref[:2] / ref[2:]
    dst = engine.vault.data_dir / ".trash" / ref[:2] / ref[2:]
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {
        "summary": f"孤儿密文 {ref[:12]}… 已移至回收区",
        "affected": [ref],
        "before_state": {"ref": ref, "from": str(src), "to": str(dst)},
    }


def _rollback_orphan_ciphertext(engine: "SelfHealEngine", before_state: dict) -> dict:
    """回滚：从回收区移回原始位置。

    若目标位置已被占用（如回滚后又写入了同 ref 数据），拒绝覆盖。
    """
    src = Path(before_state["to"])
    dst = Path(before_state["from"])
    if dst.exists():
        raise ValueError(f"回滚目标已存在，拒绝覆盖: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {"summary": f"已恢复孤儿密文 {before_state['ref'][:12]}…"}


# ----------------------------------------------------------------------
# 内置规则：标签规范化（低风险，可回滚）
# ----------------------------------------------------------------------
def _detect_tag_normalize(engine: "SelfHealEngine") -> List[dict]:
    """检测标签未规范化的条目（重复 / 空串 / 未排序）。"""
    issues = []
    for it in engine.vault.query():
        tags = it.get("tags") or []
        if not isinstance(tags, list):
            continue
        normalized = sorted({t for t in tags if isinstance(t, str) and t.strip()})
        if normalized != list(tags):
            issues.append({
                "ref": it["ref"],
                "tags": tags,
                "normalized": normalized,
            })
    return issues


def _apply_tag_normalize(engine: "SelfHealEngine", issue: dict) -> dict:
    """执行标签规范化：去重 + 去空 + 排序。"""
    ref = issue["ref"]
    conn = sqlite3.connect(str(engine.vault.db_path))
    conn.execute(
        "UPDATE items SET tags = ? WHERE ref = ?",
        (json.dumps(issue["normalized"]), ref),
    )
    conn.commit()
    conn.close()
    return {
        "summary": f"标签已规范化 {ref[:12]}…（{len(issue['normalized'])} 个标签）",
        "affected": [ref],
        "before_state": {"ref": ref, "tags": issue["tags"]},
    }


def _rollback_tag_normalize(engine: "SelfHealEngine", before_state: dict) -> dict:
    """回滚：恢复原始标签。"""
    ref = before_state["ref"]
    conn = sqlite3.connect(str(engine.vault.db_path))
    conn.execute(
        "UPDATE items SET tags = ? WHERE ref = ?",
        (json.dumps(before_state["tags"]), ref),
    )
    conn.commit()
    conn.close()
    return {"summary": f"标签已恢复 {ref[:12]}…"}


# 内置默认规则（决策 #4：内置低风险策略，可增删）
BUILTIN_RULES: List[HealRule] = [
    HealRule(
        rule_id="orphan-ciphertext-cleanup",
        name="孤儿密文清理",
        risk=RISK_LOW,
        reversible=True,
        description="清理 raw 目录中无索引记录的密文（put 中断残留），移至回收区可回滚",
        detect=_detect_orphan_ciphertext,
        apply=_apply_orphan_ciphertext,
        rollback=_rollback_orphan_ciphertext,
    ),
    HealRule(
        rule_id="tag-normalize",
        name="标签规范化",
        risk=RISK_LOW,
        reversible=True,
        description="规范化标签（去重 + 去空 + 排序），可回滚",
        detect=_detect_tag_normalize,
        apply=_apply_tag_normalize,
        rollback=_rollback_tag_normalize,
    ),
]


class SelfHealEngine:
    """规则化自主执行引擎。

    用法：:

        engine = SelfHealEngine(vault)
        report = engine.check()          # 只读自检（孤儿密文/孤儿索引/长度漂移）
        result = engine.run()            # 低风险规则自动执行 + 留痕
        engine.rollback(action_id)       # 回滚某次自动执行
        engine.log(limit=50)             # 查看自愈审计留痕
    """

    def __init__(self, vault):
        self.vault = vault
        self.rules: Dict[str, HealRule] = {
            r.rule_id: r for r in BUILTIN_RULES
        }
        self._init_log()

    # ------------------------------------------------------------------
    # 审计留痕（selfheal_log 表，复用 index.db）
    # ------------------------------------------------------------------
    def _init_log(self):
        conn = sqlite3.connect(str(self.vault.db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS selfheal_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT,
                rule_name TEXT,
                risk TEXT,
                action_summary TEXT,
                affected TEXT,
                before_state TEXT,
                status TEXT DEFAULT 'applied',
                timestamp TEXT
            )
        """)
        conn.commit()
        conn.close()

    def _all_indexed_refs(self) -> set:
        """items 索引中全部 ref（供孤儿检测一次性比对）。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        rows = conn.execute("SELECT ref FROM items").fetchall()
        conn.close()
        return {r[0] for r in rows}

    # ------------------------------------------------------------------
    # 存储一致性自检（只读，决策 #2）
    # ------------------------------------------------------------------
    def check(self) -> dict:
        """存储一致性自检（只读，不修改任何数据）。

        返回：:

            {
                "healthy": bool,
                "orphan_ciphertext": [{"ref", "path"}],        # 可自动清理
                "orphan_index": [{"ref", "schema"}],           # 数据损坏（仅报告）
                "size_mismatch": [{"ref", "expected", "actual"}],  # 长度漂移（仅报告）
            }
        """
        orphan_ciphertext = _scan_orphan_ciphertext(self)

        orphan_index = []
        size_mismatch = []
        for it in self.vault.query():
            ref = it["ref"]
            path = self.vault.raw_dir / ref[:2] / ref[2:]
            if not path.is_file():
                orphan_index.append({"ref": ref, "schema": it["schema"]})
                continue
            expected = it["size"] + _CIPHERTEXT_OVERHEAD
            actual = path.stat().st_size
            if actual != expected:
                size_mismatch.append({
                    "ref": ref, "expected": expected, "actual": actual,
                })

        healthy = not (orphan_ciphertext or orphan_index or size_mismatch)
        return {
            "healthy": healthy,
            "orphan_ciphertext": orphan_ciphertext,
            "orphan_index": orphan_index,
            "size_mismatch": size_mismatch,
        }

    # ------------------------------------------------------------------
    # 自主执行（决策 #1：中低风险按规则自动，高风险仅报告）
    # ------------------------------------------------------------------
    def run(self, rule_ids: Optional[List[str]] = None) -> dict:
        """执行自愈。

        - ``rule_ids=None``（默认）：执行所有低风险规则（自动），高风险项
          仅经 ``check()`` 报告、不在此自动执行。
        - ``rule_ids=[...]``：显式执行指定规则（可含未来新增的高风险规则，
          表示用户已授权）。

        返回 ``{executed, failed, reported}``。``executed`` 为已留痕的自动执行清单，
        ``failed`` 为执行失败（留痕 status='failed'，不中断整体），
        ``reported`` 为仅报告的高风险发现（孤儿索引 / 密文长度漂移）。
        """
        if rule_ids is None:
            rules_to_run = [
                r for r in self.rules.values() if r.risk == RISK_LOW
            ]
        else:
            rules_to_run = [
                self.rules[rid] for rid in rule_ids if rid in self.rules
            ]

        executed = []
        failed = []
        for rule in rules_to_run:
            for issue in rule.detect(self):
                if not rule.reversible:
                    # 不可回滚的操作不允许入规则（决策 #4 不变量）
                    continue
                try:
                    result = rule.apply(self, issue)
                except Exception as exc:  # noqa: BLE001 — 单条失败隔离
                    action_id = self._record_action(
                        rule, f"执行失败: {exc}", [], None, status="failed",
                    )
                    failed.append({
                        "action_id": action_id,
                        "rule_id": rule.rule_id,
                        "rule_name": rule.name,
                        "error": str(exc),
                    })
                    continue
                action_id = self._record_action(
                    rule, result["summary"], result.get("affected", []),
                    result.get("before_state"),
                )
                executed.append({
                    "action_id": action_id,
                    "rule_id": rule.rule_id,
                    "rule_name": rule.name,
                    "summary": result["summary"],
                    "affected": result.get("affected", []),
                })

        check = self.check()
        reported = {
            "orphan_index": check["orphan_index"],
            "size_mismatch": check["size_mismatch"],
        }
        return {"executed": executed, "failed": failed, "reported": reported}

    def _record_action(self, rule: HealRule, summary: str,
                       affected: List[str], before_state: Optional[dict],
                       status: str = "applied") -> int:
        """写入自愈审计留痕，返回 action_id。

        ``status`` 可选 ``applied``（默认）/ ``failed``。
        """
        conn = sqlite3.connect(str(self.vault.db_path))
        cur = conn.execute(
            """
            INSERT INTO selfheal_log
            (rule_id, rule_name, risk, action_summary, affected, before_state,
             status, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule.rule_id, rule.name, rule.risk, summary,
                json.dumps(affected),
                json.dumps(before_state) if before_state else None,
                status,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        action_id = cur.lastrowid
        conn.commit()
        conn.close()
        return action_id

    # ------------------------------------------------------------------
    # 回滚（决策 #1：可回滚）
    # ------------------------------------------------------------------
    def rollback(self, action_id: int) -> dict:
        """回滚某次自动执行（据 before_state 快照恢复）。

        仅 ``status='applied'`` 的记录可回滚；回滚后置为 ``rolled_back``，
        不可重复回滚。返回 ``{summary}``。
        """
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            row = conn.execute(
                "SELECT id, rule_id, before_state, status FROM selfheal_log WHERE id = ?",
                (action_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"自愈记录不存在: {action_id}")
            if row[3] != "applied":
                raise ValueError(f"该记录不可回滚（当前状态: {row[3]}）")

            rule = self.rules.get(row[1])
            if rule is None:
                raise ValueError(f"规则不存在或已移除: {row[1]}")

            before_state = json.loads(row[2]) if row[2] else {}
            result = rule.rollback(self, before_state)

            conn.execute(
                "UPDATE selfheal_log SET status = 'rolled_back' WHERE id = ?",
                (action_id,),
            )
            conn.commit()
            return result
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 审计留痕查询 + 规则管理
    # ------------------------------------------------------------------
    def log(self, limit: int = 50) -> list:
        """查看自愈审计留痕（最近 N 条）。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        rows = conn.execute(
            """
            SELECT id, rule_id, rule_name, risk, action_summary, affected,
                   status, timestamp
            FROM selfheal_log ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        conn.close()
        return [
            {
                "id": r[0],
                "rule_id": r[1],
                "rule_name": r[2],
                "risk": r[3],
                "action_summary": r[4],
                "affected": json.loads(r[5]) if r[5] else [],
                "status": r[6],
                "timestamp": r[7],
            }
            for r in rows
        ]

    def list_rules(self) -> list:
        """列出当前规则（供 CLI 展示与用户增删决策）。"""
        return [
            {
                "rule_id": r.rule_id,
                "name": r.name,
                "risk": r.risk,
                "reversible": r.reversible,
                "description": r.description,
            }
            for r in self.rules.values()
        ]
