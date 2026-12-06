#!/usr/bin/env python3
"""出站策略与最小闸门（v0.6.0 M3 / F5）。

**三档策略**（存在 ``items.egress_policy`` 上，闸门先看策略再谈别的）：

| 档 | 适用 | 行为 |
|---|---|---|
| ``open`` | 公开笔记、非敏感资料 | 可直接出，仅留痕 |
| ``gated`` | 默认档，绝大多数个人数据 | 逐次授权 + 凭证 |
| ``never`` | 主密钥、私钥、原始 PII 明文、未脱敏健康数据 | 任何凭证都拒绝，密文也不上传 |

策略由系统按分类给默认值 → AI 可就个案建议 → 用户可改；``never`` 只能由
用户设定/解除，AI 无权提升（本模块不提供「AI 自动改策略」的入口）。

**M3 的诚实边界（必须写在代码里，而不是只写在文档里）**

本模块只做「策略判定 + 留痕」，**不做**凭证签发/校验/配额/吊销。因此
``gated`` 档当前是放行的，但日志里 ``enforced=0``、``reason_code=E_OK_UNENFORCED``
——不假装「无凭证不放行」已经成立。v0.9 的完整 ``EgressGate`` 补上凭证层后，
同一处才会产生 ``E_OK`` / ``E_NO_CAP``。这个字段就是留给那一天的验收凭据：
将来只要有一条 M3 时期的 ``enforced=0`` 记录，就能证明它当时确实没被拦。

**审计表为什么存 ref 摘要而不是 ref**

路线图 §5.1 F5 的验收线明写「``egress_log`` 有记录且**不含明文 ref**」。
本模块存 ``HMAC(master_key, ref)`` 前 32 位：本机持主密钥可重算比对（真要
追某一条仍追得到），但日志文件本身泄露不出条目身份。§3.4 规范表里写的是
``ref``，这里按更严的验收线执行，属故意偏离。
"""

import hashlib
import hmac
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlsplit

# ---- 三档策略 ----
POLICY_OPEN = "open"
POLICY_GATED = "gated"
POLICY_NEVER = "never"
POLICIES = (POLICY_OPEN, POLICY_GATED, POLICY_NEVER)

# ---- 出站对象三分法（规则不同，不可混用）----
TARGET_HUMAN = "human"       # 人：导出文件、打印 → 留痕 + 提示，不拦
TARGET_STORAGE = "storage"   # 外部系统：远端存储方 → 凭证（v0.9）
TARGET_MODEL = "model"       # 外部 AI：模型仓库 → 域名白名单 + 凭证（v0.9）

# ---- 动作 ----
ACTION_EXPORT = "export"
ACTION_SYNC_PUSH = "sync_push"
ACTION_MODEL_UPDATE = "model_update"

# 需要联网的动作：``--offline`` 一律拒绝
NETWORK_ACTIONS = (ACTION_SYNC_PUSH, ACTION_MODEL_UPDATE)

# ---- 拒绝码（§3.4）----
R_OK = "E_OK"
R_OK_UNENFORCED = "E_OK_UNENFORCED"   # gated 放行但凭证层未实现（M3 专有）
R_POLICY_NEVER = "E_POLICY_NEVER"
R_OFFLINE = "E_OFFLINE"
R_POLICY_INVALID = "E_POLICY_INVALID"
R_HOST_NOT_ALLOWED = "E_HOST_NOT_ALLOWED"

# 只有这些分类算「公开资料」，其余一律 gated 起。宁可多拦，不可少拦：
# 把私密数据默认放开的代价，远大于让用户多点一次授权。
_OPEN_CLASSES = frozenset({"public", "shareable"})


def default_policy(classification: str, pii=None) -> str:
    """按分类给默认策略。

    - ``public`` / ``shareable`` → ``open``
    - 其余（含 ``sensitive`` 与任何带 PII 的条目）→ ``gated``

    ``never`` 不按分类自动设：一旦自动，用户会莫名其妙发现自己的备份少了一半，
    而 ``never`` 的语义（连密文都不出本机）必须由人明确承担。
    """
    if (classification or "").strip().lower() in _OPEN_CLASSES:
        return POLICY_OPEN
    return POLICY_GATED


def normalize_policy(value) -> str:
    """校验并归一策略名；非法值抛 ``ValueError``（由调用方转成 CLI 错误）。"""
    pol = (value or "").strip().lower()
    if pol not in POLICIES:
        raise ValueError(
            f"未知出站策略: {value!r}（可选: {', '.join(POLICIES)}）"
        )
    return pol


class EgressGate:
    """最小出站闸门：判策略、留痕、卡 ``never`` 与 ``--offline``。

    与 v0.9 完整实现的差别只在「凭证」这一层，其余（策略来源、拒绝码、
    审计字段）都按同一份规范长，避免将来推倒重写。
    """

    def __init__(self, vault, master_key: bytes, offline: bool = False):
        self.vault = vault
        self.master_key = master_key
        self.offline = bool(offline)

    # ---------------------------------------------------------------- 策略读写
    def ref_digest(self, ref: str) -> str:
        """ref 的本地摘要，写日志用。第三方无主密钥无法反推条目身份。"""
        if not ref:
            return ""
        return hmac.new(
            self.master_key, ref.encode("utf-8"), hashlib.sha256
        ).hexdigest()[:32]

    def policy_of(self, ref: str) -> str:
        """取某条目的策略；查不到条目时保守按 ``gated`` 处理。"""
        meta = self.vault.get_meta(ref) if ref else None
        if not meta:
            return POLICY_GATED
        return normalize_policy(meta.get("egress_policy") or POLICY_GATED)

    def set_policy(self, ref: str, policy: str) -> str:
        """用户改策略（唯一合法入口）。条目不存在返回 ``None`` 之外由调用方判定。"""
        pol = normalize_policy(policy)
        if not self.vault.set_egress_policy(ref, pol):
            return None
        return pol

    # ---------------------------------------------------------------- 判定
    def judge(self, action: str, ref: str = "", policy: str = None,
              target_id: str = "", target_type: str = TARGET_HUMAN,
              purpose: str = "") -> dict:
        """只判定不写日志。

        ``policy`` 显式给出时优先（如 ``model update`` 固定 ``gated``，
        它没有对应条目）；否则按 ``ref`` 查库。
        """
        pol = policy or (self.policy_of(ref) if ref else POLICY_GATED)
        try:
            pol = normalize_policy(pol)
        except ValueError as exc:
            return self._decision(False, R_POLICY_INVALID, pol or "(空)", str(exc))

        if action in NETWORK_ACTIONS and self.offline:
            return self._decision(
                False, R_OFFLINE, pol,
                f"{action} 需要联网，已指定 --offline",
            )
        if pol == POLICY_NEVER:
            return self._decision(
                False, R_POLICY_NEVER, pol,
                "该条目为 never 档：不上传、不导出，任何凭证都不放行"
                "（如需放行，先把它改成 gated）",
            )
        if pol == POLICY_OPEN:
            return self._decision(True, R_OK, pol, "", enforced=True)
        return self._decision(
            True, R_OK_UNENFORCED, pol, "",
            enforced=False,
            note="gated 档当前放行，但凭证层要 v0.9 才实现（本次只落策略与留痕）",
        )

    def _decision(self, allowed, code, policy, reason,
                  enforced=True, note="") -> dict:
        return {
            "allowed": allowed,
            "decision": "allow" if allowed else "deny",
            "reason_code": code,
            "polreason": reason,
            "policy": policy,
            "enforced": enforced,
            "cap_id": None,        # 凭证层 v0.9；字段先占位，不编造
            "note": note,
        }

    def check(self, action, ref: str = "", policy: str = None,
              target_id: str = "", target_type: str = TARGET_HUMAN,
              purpose: str = "", size: int = 0, result: str = "ok") -> dict:
        """判定 + 落日志。返回判定结果（含 ``allowed``）。"""
        d = self.judge(action, ref=ref, policy=policy, target_id=target_id,
                       target_type=target_type, purpose=purpose)
        self.record(action, d, ref=ref, target_id=target_id,
                    target_type=target_type, purpose=purpose,
                    size=size, result=result)
        return d

    def check_host(self, action: str, url: str, allowed_hosts,
                   purpose: str = "") -> dict:
        """域名白名单校验（模型下载用）。

        这不是装饰：``model_store._fetch`` 真正发请求前会回调这里，白名单外
        的地址根本不会建立连接。
        """
        host = (urlsplit(url).hostname or "").lower()
        allowed = {h.lower() for h in allowed_hosts}
        if host in allowed:
            return self._decision(True, R_OK, POLICY_GATED, "", enforced=True)
        msg = (f"拒绝出站到 {host or '(未知域名)'}：不在模型仓库白名单 "
               f"{', '.join(sorted(allowed))} 内")
        d = self._decision(False, R_HOST_NOT_ALLOWED, POLICY_GATED, msg)
        self.record(action, d, target_id=url, target_type=TARGET_MODEL,
                    purpose=purpose or "model_download", result="denied")
        return d

    # ---------------------------------------------------------------- 审计
    def record(self, action, decision: dict, ref: str = "",
               target_id: str = "", target_type: str = TARGET_HUMAN,
               purpose: str = "", size: int = 0, result: str = "ok") -> int:
        """写一条 ``egress_log``，返回行号。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            cur = conn.execute(
                """
                INSERT INTO egress_log
                (action, ref_digest, policy, target_id, target_type, purpose,
                 decision, reason_code, enforced, cap_id, ts, bytes, result)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action,
                    self.ref_digest(ref),
                    decision.get("policy") or "",
                    target_id or "",
                    target_type or "",
                    purpose or "",
                    decision.get("decision") or "",
                    decision.get("reason_code") or "",
                    1 if decision.get("enforced") else 0,
                    decision.get("cap_id"),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    int(size or 0),
                    result,
                ),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def entries(self, limit: int = 20, action: str = None) -> list:
        """读审计记录（按时间倒序）。"""
        sql = ("SELECT id, action, ref_digest, policy, target_id, target_type, "
               "purpose, decision, reason_code, enforced, ts, bytes, result "
               "FROM egress_log")
        params = []
        if action:
            sql += " WHERE action = ?"
            params.append(action)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        return [
            {
                "id": r[0], "action": r[1], "ref_digest": r[2], "policy": r[3],
                "target_id": r[4], "target_type": r[5], "purpose": r[6],
                "decision": r[7], "reason_code": r[8], "enforced": bool(r[9]),
                "ts": r[10], "bytes": r[11], "result": r[12],
            }
            for r in rows
        ]

    def policy_summary(self) -> dict:
        """各档条目数，供 ``egress policy`` 概览。"""
        conn = sqlite3.connect(str(self.vault.db_path))
        try:
            rows = conn.execute(
                "SELECT COALESCE(egress_policy, ?) AS p, COUNT(*) "
                "FROM items GROUP BY p", (POLICY_GATED,),
            ).fetchall()
        finally:
            conn.close()
        summary = {p: 0 for p in POLICIES}
        for p, c in rows:
            summary[p] = summary.get(p, 0) + c
        return summary
