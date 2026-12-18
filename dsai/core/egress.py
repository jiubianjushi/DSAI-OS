#!/usr/bin/env python3
"""出站策略与闸门（v0.6.0 M3 建骨架 → v0.9.0 M8 补凭证层）。

**三档策略**（存在 ``items.egress_policy`` 上，闸门先看策略再谈别的）：

| 档 | 适用 | 行为 |
|---|---|---|
| ``open`` | 公开笔记、非敏感资料 | 可直接出，仅留痕 |
| ``gated`` | 默认档，绝大多数个人数据 | 外部目标需凭证；人向导出留痕 + 提示 |
| ``never`` | 主密钥、私钥、原始 PII 明文、未脱敏健康数据 | 任何凭证都拒绝，密文也不上传 |

策略由系统按分类给默认值 → AI 可就个案建议 → 用户可改；``never`` 只能由
用户设定/解除，AI 无权提升（本模块不提供「AI 自动改策略」的入口）。

用户在设置里定的**新条目出站下限**（``security.default_egress_policy``）只作用
在「没有显式指定策略」时的自动定档这一步，由 ``tighten()`` 执行：只能把新条目
抬得更严，绝不放宽。显式 ``--policy`` 永远优先——那是用户对**这一条**说的话，
而下限是对**默认值**说的话。

**v0.9.0 补上的那一层：凭证**

M3 时期 ``gated`` 是放行的，日志刻意写 ``enforced=0`` / ``E_OK_UNENFORCED``
——不假装「无凭证不放行」已经成立。M8 起：

- 目标为**外部系统/外部 AI**（``storage`` / ``trade`` / ``model``）时，
  ``gated`` 必须持有效 ``Capability``：验签 → 撤销 → 生效/过期 → 次数 → 范围
  （``aud`` / ``res`` / ``cap``）→ 再分发约束。任一不过即拒绝，退出码 6。
- 目标为**人**（``export`` 落本地盘）时按 §3.4 对象三分法「留痕 + 敏感项提示，
  不拦」：判定完整执行（``enforced=1``）但 ``cap_required=0``。这是规范的
  刻意设计，不是漏子——真正要防的是「数据离开本机」，而落本地盘没有离开。

``enforced`` 与 ``cap_required`` 是两个字段，别混着读：

| 组合 | 含义 |
|---|---|
| ``enforced=1, cap_required=1`` | 凭证层生效且凭证有效（``cap_id`` 非空） |
| ``enforced=1, cap_required=0`` | 该档/该目标按规范不需要凭证，判定完整 |
| ``enforced=0`` | 只出现在 M3 时期的历史日志与本版 ``model_update`` 的联网动作上 |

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
from pathlib import Path
from urllib.parse import urlsplit

# ---- 三档策略 ----
POLICY_OPEN = "open"
POLICY_GATED = "gated"
POLICY_NEVER = "never"
POLICIES = (POLICY_OPEN, POLICY_GATED, POLICY_NEVER)

# ---- 出站对象三分法（规则不同，不可混用）----
TARGET_HUMAN = "human"       # 人：导出文件、打印 → 留痕 + 提示，不拦
TARGET_STORAGE = "storage"   # 外部系统：远端存储方 → 必须凭证
TARGET_TRADE = "trade"       # 外部系统：bundle 交付 / 交易对手方 → 必须凭证
TARGET_MODEL = "model"       # 外部 AI：模型仓库 → 域名白名单（下载是入站，不是导出）

# 需要凭证的目标（人向导出按规范不拦）
CAP_TARGETS = frozenset({TARGET_STORAGE, TARGET_TRADE, TARGET_MODEL})

# ---- 动作 ----
ACTION_EXPORT = "export"
ACTION_SYNC_PUSH = "sync_push"
ACTION_MODEL_UPDATE = "model_update"
ACTION_BUNDLE_EXPORT = "bundle_export"
ACTION_BUNDLE_IMPORT = "bundle_import"

# 需要联网的动作：``--offline`` 一律拒绝
NETWORK_ACTIONS = (ACTION_SYNC_PUSH, ACTION_MODEL_UPDATE)

# ---- 拒绝码（§3.4 + v0.9 补充）----
R_OK = "E_OK"
R_OK_UNENFORCED = "E_OK_UNENFORCED"   # 仅 M3 历史记录与 model_update 会用到
R_POLICY_NEVER = "E_POLICY_NEVER"
R_OFFLINE = "E_OFFLINE"
R_POLICY_INVALID = "E_POLICY_INVALID"
R_HOST_NOT_ALLOWED = "E_HOST_NOT_ALLOWED"
R_NO_CAP = "E_NO_CAP"                 # 该目标需要凭证，但没给
R_CAP_INVALID = "E_CAP_INVALID"       # 验签失败 / 结构非法
R_CAP_SCOPE = "E_CAP_SCOPE"           # aud / res / cap 与本次请求不匹配
R_CAP_EXPIRED = "E_CAP_EXPIRED"
R_CAP_REVOKED = "E_CAP_REVOKED"
R_USES_EXCEEDED = "E_USES_EXCEEDED"
R_RESHARE_FORBIDDEN = "E_RESHARE_FORBIDDEN"

#: 入站交付默认携带的标签。带这个标签的条目**不许再转发**——
#: 这是数据侧的限制，与凭证侧的 ``inherit.no_reshare`` 各管一件事。
NO_RESHARE_TAG = "no-reshare"

# 拒绝码 → 人话（CLI 提示与文档共用，避免两处写两份）
REASON_TEXT = {
    R_POLICY_NEVER: "条目为 never 档：不上传、不导出，任何凭证都不放行",
    R_OFFLINE: "该动作需要联网，已指定 --offline",
    R_POLICY_INVALID: "出站策略值非法",
    R_HOST_NOT_ALLOWED: "目标域名不在白名单内",
    R_NO_CAP: "外部目标必须持授权凭证（gated 档：无凭证不放行）",
    R_CAP_INVALID: "凭证验签失败或结构非法",
    R_CAP_SCOPE: "凭证与本次请求不匹配（收件方 / 资源 / 能力对不上）",
    R_CAP_EXPIRED: "凭证已过期或尚未生效",
    R_CAP_REVOKED: "凭证已被撤销",
    R_USES_EXCEEDED: "凭证使用次数已用尽",
    R_RESHARE_FORBIDDEN: "凭证禁止再分发，而本次交付要求允许再分发",
}

# 只有这些分类算「公开资料」，其余一律 gated 起。宁可多拦，不可少拦：
# 把私密数据默认放开的代价，远大于让用户多点一次授权。
_OPEN_CLASSES = frozenset({"public", "shareable"})

# 设备凭证（同一身份多设备同步用）的存放路径，相对 ``vault.db_path.parent``
# ——那是 ``data_dir/.meta``，与 lease 的 revocations/usage 同一处。
DEVICE_CAP_FILE = "egress-device-cap.json"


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


# 三档严格度排序。定档、设置校验、UI 都读这一份——两套优先级早晚漂移。
POLICY_RANK = {POLICY_OPEN: 0, POLICY_GATED: 1, POLICY_NEVER: 2}

# 设置读不出来时的下限。取 ``open`` 而不是 ``gated``：``open`` 的意思是
# 「不额外加严」，此时新条目完全按分类定档；若按 ``gated`` 兜底，一次读设置
# 失败就会静默把公开内容也抬成 gated，而用户从没这样选过。
FLOOR_FALLBACK = POLICY_OPEN


def tighten(policy: str, floor: str) -> str:
    """把「下限」作用到策略上：只能收紧，不放宽。

    下限比策略松时什么都不做（``gated`` 遇 ``open`` 下限仍是 ``gated``），
    更严时抬上去。放宽永远不发生在这一层——那要用户逐条改条目。
    """
    base = normalize_policy(policy)
    low = normalize_policy(floor)
    return low if POLICY_RANK[low] > POLICY_RANK[base] else base


def floor_policy(identity) -> str:
    """读设置里的「新条目出站下限」。

    这是设置项 ``security.default_egress_policy`` 唯一的作用面：**新条目的默认
    定档**。它不管历史条目（那些要逐条改），也不管票据/凭证。
    """
    try:
        from dsai.core import settings as S
        stored = S.load(identity).get("security.default_egress_policy")
        return normalize_policy(stored) if stored else FLOOR_FALLBACK
    except Exception:
        return FLOOR_FALLBACK


class EgressGate:
    """出站闸门：判策略、验凭证、留痕、卡 ``never`` 与 ``--offline``。

    凭证层复用成长期就有的 ``Capability`` / ``CredentialVerifier``——交易期已经
    在用同一套「谁给谁、对什么、做什么、什么条件下、如何验证」，闸门再写一套
    校验就是这个仓库里第二份权限语义，早晚漂移。
    """

    def __init__(self, vault, master_key: bytes, offline: bool = False,
                 verifier=None, device_cap_path=None):
        self.vault = vault
        self.master_key = master_key
        self.offline = bool(offline)
        self._verifier = verifier
        self._device_cap_path = (
            Path(device_cap_path) if device_cap_path
            else Path(vault.db_path).parent / DEVICE_CAP_FILE
        )
        self._caps_consumed = set()   # 同一次判定不重复扣额度

    # ---------------------------------------------------------------- 凭证校验
    @property
    def verifier(self):
        """惰性构造校验器：撤销表与次数表都在 ``.meta/`` 下，和 lease 共用。"""
        if self._verifier is None:
            from dsai.core.capability import (
                CredentialVerifier, RevocationRegistry, UsageTracker,
            )
            # ``vault.db_path.parent`` 就是 ``data_dir/.meta``，不再加一层
            # ``.meta``——v0.9 首版写成 ``parent/".meta"``，于是一路长出
            # ``.meta/.meta``，凭证「签发成功但下次读不到」。
            meta = Path(self.vault.db_path).parent
            self._verifier = CredentialVerifier(
                revocation_registry=RevocationRegistry(meta / "revocations.json"),
                usage_tracker=UsageTracker(meta / "usage.json"),
            )
        return self._verifier

    def load_device_cap(self):
        """读设备凭证（同身份同步用）。没有就返回 ``None``——不自动签发。

        自动签发等于「闸门自己给自己发通行证」，第 2 条硬规矩当场作废。
        """
        p = self._device_cap_path
        if not p.exists():
            return None
        try:
            from dsai.core.capability import Capability
            return Capability.from_json(p.read_text("utf-8"))
        except Exception:
            return None

    def issue_device_cap(self, identity, ttl_hours=None, limit=None,
                         audience=None):
        """签发设备凭证（用户显式执行，闸门不代劳）。

        ``res="*"`` + ``res_type="all"``：覆盖本机全部条目。同步是**同一身份**的
        多设备一致性问题（§3.4 末尾那张表），不是交易，所以凭证的 aud 默认是
        自己的 DID、资源是全部。
        """
        from datetime import timedelta
        from dsai.core.capability import Capability

        now = datetime.now(timezone.utc)
        exp = (now + timedelta(hours=ttl_hours)).isoformat() if ttl_hours else None
        cred = Capability(
            iss=identity.did,
            aud=audience or identity.did,
            res="*",
            res_type="all",
            cap=["read"],
            exp=exp,
            limit=limit,
            privacy=0,
            inherit={"device": True},
        )
        cred.sign(identity)

        p = self._device_cap_path
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(cred.to_json(), encoding="utf-8")
        tmp.replace(p)
        return cred

    @staticmethod
    def _required_cap(action: str) -> str:
        """该动作要求凭证具备的能力。

        交易交付（bundle 导出）要求 ``compute``：授权交付的是「按规格算出的
        视图/结果」，不是读条目字节——要求 ``read`` 会诱导实现者开一条读
        条目的路（docs/trade-model.md §3.4）。其余出站仍要求 ``read``。
        """
        return "compute" if action == ACTION_BUNDLE_EXPORT else "read"

    def _check_cap(self, cap, ref: str, target_id: str,
                   needs_reshare: bool = False, action: str = "",
                   consume: bool = True) -> tuple:
        """返回 ``(ok, code, msg, cap_id)``。默认拒绝，逐条给理由。"""
        if cap is None:
            return False, R_NO_CAP, REASON_TEXT[R_NO_CAP], None

        cap_id = None
        try:
            cap_id = cap.id()
        except Exception:
            return False, R_CAP_INVALID, REASON_TEXT[R_CAP_INVALID], None

        # 1. 验签 + 撤销 + 生效/过期 + 次数（口径与交易期完全一致）
        try:
            valid = self.verifier.verify(cap)
        except Exception:
            valid = False
        if not valid:
            # 细分失败原因：只说「无效」用户没法修
            if self.verifier._registry is not None and \
                    self.verifier._registry.is_revoked(cap_id):
                return False, R_CAP_REVOKED, REASON_TEXT[R_CAP_REVOKED], cap_id
            if self._expired(cap):
                return False, R_CAP_EXPIRED, REASON_TEXT[R_CAP_EXPIRED], cap_id
            if self._uses_exceeded(cap):
                return False, R_USES_EXCEEDED, REASON_TEXT[R_USES_EXCEEDED], cap_id
            return False, R_CAP_INVALID, REASON_TEXT[R_CAP_INVALID], cap_id

        # 2. 范围：收件方 / 资源 / 能力
        #    设备凭证（同身份多设备同步）不绑具体远端：它覆盖本机全部条目，
        #    aud 就是自己的 DID，绑远端路径会让换一个存储后端就整批失效。
        if not cap.inherit.get("device"):
            if target_id and cap.aud and cap.aud != target_id:
                return False, R_CAP_SCOPE, (
                    f"凭证收件方为 {cap.aud[:24]}…，本次目标为 {target_id[:24]}…"
                ), cap_id
            if cap.res_type != "all" and ref and cap.res != ref:
                return False, R_CAP_SCOPE, (
                    "凭证资源与本条目不一致（该凭证不是给这条数据的）"
                ), cap_id
        need = self._required_cap(action)
        if need not in (cap.cap or []):
            return False, R_CAP_SCOPE, (
                f"凭证能力为 {cap.cap}，缺少 {need}"
            ), cap_id

        # 3. 再分发：凭证写了 no_reshare，就不能拿它做允许再分发的交付
        if needs_reshare and cap.inherit.get("no_reshare"):
            return False, R_RESHARE_FORBIDDEN, REASON_TEXT[R_RESHARE_FORBIDDEN], cap_id

        # 4. 放行并消耗额度（有 limit 时）。判定即使用：调用方拿到 allowed
        #    之后一定会读数据，不存在「判了不用」的合法路径。
        #    ``consume=False`` 用于「判定先行 → 执行视图 → 核销写回执」的交付
        #    路径：视图执行失败时不应提前扣掉一次额度（核销由调用方在返回前做）。
        if consume and cap.limit is not None and cap_id not in self._caps_consumed:
            try:
                self.verifier.consume(cap)
                self._caps_consumed.add(cap_id)
            except Exception:
                pass
        return True, R_OK, "", cap_id

    @staticmethod
    def _expired(cap) -> bool:
        from dsai.core.capability import _parse_iso
        now = datetime.now(timezone.utc)
        for field in ("nbf", "exp"):
            raw = getattr(cap, field, None)
            if not raw:
                continue
            try:
                t = _parse_iso(raw)
            except ValueError:
                return True
            if field == "nbf" and now < t:
                return True
            if field == "exp" and now >= t:
                return True
        return False

    def _uses_exceeded(self, cap) -> bool:
        try:
            reg = self.verifier._usage
            return bool(cap.limit is not None and reg is not None
                        and reg.used(cap.id()) >= cap.limit)
        except Exception:
            return False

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
        """用户改策略（唯一合法入口）。条目不存在返回 ``None``。"""
        pol = normalize_policy(policy)
        if not self.vault.set_egress_policy(ref, pol):
            return None
        return pol

    def forbids_reshare(self, ref: str) -> bool:
        """条目是否带 ``no-reshare`` 标签（入站交付默认携带）。

        这是**数据侧**的限制，与凭证侧的 ``inherit.no_reshare`` 各管一件事：
        凭证管「这张凭证能不能用来做可再分发的交付」，标签管「这条数据本身
        允不允许被转发」。只看凭证会漏掉一整类入站数据——B 收到时标签就在，
        但 B 完全可以给自己签一张允许再分发的 lease，然后原样转给 C。
        """
        if not ref:
            return False
        try:
            meta = self.vault.get_meta(ref) or {}
        except Exception:
            return False
        tags = meta.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        return any(str(t).strip().lower() == NO_RESHARE_TAG for t in tags)

    # ---------------------------------------------------------------- 判定
    def judge(self, action: str, ref: str = "", policy: str = None,
              target_id: str = "", target_type: str = TARGET_HUMAN,
              purpose: str = "", cap=None, needs_reshare: bool = False,
              consume: bool = True) -> dict:
        """只判定不写日志。

        ``policy`` 显式给出时优先（``model update`` 固定 ``gated``，它没有对应条目）；
        否则按 ``ref`` 查库。``cap`` 为 ``None`` 且目标是外部系统时，**自动读取
        设备凭证**——同身份同步不该每次 push 都手打一张凭证路径。
        """
        pol = policy or (self.policy_of(ref) if ref else POLICY_GATED)
        try:
            pol = normalize_policy(pol)
        except ValueError as exc:
            return self._decision(False, R_POLICY_INVALID, pol or "(空)", str(exc))

        if action in NETWORK_ACTIONS and self.offline:
            return self._decision(
                False, R_OFFLINE, pol, f"{action} 需要联网，已指定 --offline",
            )
        if pol == POLICY_NEVER:
            return self._decision(
                False, R_POLICY_NEVER, pol,
                "该条目为 never 档：不上传、不导出，任何凭证都不放行"
                "（如需放行，先把它改成 gated）",
            )
        if pol == POLICY_OPEN:
            return self._decision(True, R_OK, pol, "", enforced=True,
                                  cap_required=False)

        # gated：人向导出按规范不拦，外部目标必须凭证
        need_cap = target_type in CAP_TARGETS
        if not need_cap:
            return self._decision(
                True, R_OK, pol, "", enforced=True, cap_required=False,
                note="gated 档导出到本机：按 §3.4 对象三分法留痕不拦"
                     "（数据未离开本机）",
            )

        # 数据侧的再分发限制先于凭证：一张允许再分发的 lease 也解不开这个标签，
        # 因为标签说的是「这条数据不属于你」。要转发得先显式去掉标签。
        if self.forbids_reshare(ref):
            return self._decision(
                False, R_RESHARE_FORBIDDEN, pol,
                "该条目带 no-reshare 标签（入站交付默认携带）：不许再转发。"
                "任何允许再分发的凭证都解不开这个标签——它说的是「这条数据不属于你」",
                cap_required=True,
            )

        if cap is None:
            cap = self.load_device_cap()
        ok, code, msg, cap_id = self._check_cap(
            cap, ref=ref, target_id=target_id, needs_reshare=needs_reshare,
            action=action, consume=consume,
        )
        if not ok:
            return self._decision(False, code, pol, msg, cap_id=cap_id,
                                  cap_required=True)
        return self._decision(True, R_OK, pol, "", enforced=True,
                              cap_id=cap_id, cap_required=True)

    def _decision(self, allowed, code, policy, reason,
                  enforced=True, note="", cap_id=None,
                  cap_required=False) -> dict:
        return {
            "allowed": allowed,
            "decision": "allow" if allowed else "deny",
            "reason_code": code,
            "polreason": reason,
            "policy": policy,
            "enforced": enforced,
            "cap_required": cap_required,
            "cap_id": cap_id,
            "note": note,
        }

    def check(self, action, ref: str = "", policy: str = None,
              target_id: str = "", target_type: str = TARGET_HUMAN,
              purpose: str = "", size: int = 0, result: str = "ok",
              cap=None, needs_reshare: bool = False) -> dict:
        """判定 + 落日志。返回判定结果（含 ``allowed``）。"""
        d = self.judge(action, ref=ref, policy=policy, target_id=target_id,
                       target_type=target_type, purpose=purpose, cap=cap,
                       needs_reshare=needs_reshare)
        self.record(action, d, ref=ref, target_id=target_id,
                    target_type=target_type, purpose=purpose,
                    size=size, result=result)
        return d

    def check_host(self, action: str, url: str, allowed_hosts,
                   purpose: str = "") -> dict:
        """域名白名单校验（模型下载用）。

        这不是装饰：``model_store._fetch`` 真正发请求前会回调这里，白名单外
        的地址根本不会建立连接。

        模型**下载**是入站（把权重拉进来），不是数据出站，所以这里不要求凭证；
        但审计照样落在 ``egress_log``——它确实是唯一真实联网的动作。
        """
        host = (urlsplit(url).hostname or "").lower()
        allowed = {h.lower() for h in allowed_hosts}
        if host in allowed:
            d = self._decision(True, R_OK, POLICY_GATED, "", enforced=False,
                               cap_required=False,
                               note="下载是入站动作：域名白名单硬校验，不要求导出凭证")
            self.record(action, d, target_id=url, target_type=TARGET_MODEL,
                        purpose=purpose or "model_download", result="ok")
            return d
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
               "purpose, decision, reason_code, enforced, cap_id, ts, bytes, result "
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
                "cap_id": r[10], "ts": r[11], "bytes": r[12], "result": r[13],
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
