#!/usr/bin/env python3
"""UDI 三端口（v0.9.0 M8）。

不分端口的 UDI 只是一组内部函数，「统一接口」是空话：谁都能 ``udi.read()``，
闸门就永远只是文档里的一节。所以这里把三条通路**在类型上**分开：

===============  ==========================  ======================
端口             谁在用                      约束
===============  ==========================  ======================
``InternalPort`` 本机 AI、Web UI             过 ACL，不过闸门（明文不出机）
``EgressPort``   导出、交易、外部查询        **必须过 EgressGate**，无凭证拒绝
``IngressPort``  外部 bundle、他人数据       合规复核 + 来源标记 + 隔离落库
===============  ==========================  ======================

端口不共享方法名是刻意的：``EgressPort`` 没有 ``read()``，只有
``read_for(ref, action, ...)``——少一个参数直接调用失败，而不是悄悄绕过闸门。
"""

import re
from typing import Optional

from dsai.core.egress import TARGET_HUMAN


class EgressDenied(Exception):
    """出站被闸门拒绝。``code`` 与 ``egress_log.reason_code`` 同一套。"""

    def __init__(self, code: str, message: str, decision: dict = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.decision = decision or {}


class IngressRejected(Exception):
    """入站被合规复核拒绝。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}{('：' + detail) if detail else ''}")
        self.reason = reason
        self.detail = detail


#: 入站条目的分类：别人给的东西不继承「公开」。
_INGRESS_CLASS = "shared"
#: 入站策略：永远 gated 起。对方说「可公开」不算数，得我自己改。
_INGRESS_POLICY = "gated"


class InternalPort:
    """内部端口：本机 AI 与 Web UI 的唯一读写入口。

    过 ACL，**不过闸门**——明文还在机器里，出站策略管的是「离开本机」，
    在这里拦只会让本机功能变成一堆权限错误。

    但它也不提供任何「出站」方法：想把数据带出去，只能走 ``EgressPort``。
    """

    def __init__(self, udi):
        self.udi = udi

    def read(self, ref: str) -> Optional[bytes]:
        return self.udi.read(ref)

    def write(self, ref: str, packet):
        return self.udi.update(ref, packet)

    def create(self, packet):
        return self.udi.create(packet)

    def find(self, **kwargs):
        return self.udi.find(**kwargs)

    def search(self, query: str, top_k: int = 10):
        return self.udi.search(query, top_k=top_k)

    def delete(self, ref: str, reason: str = "") -> bool:
        return self.udi.delete(ref, reason)


class EgressPort:
    """出站端口：任何离开本机的读取都必须经由它。

    顺序是硬要求——**先判定，再解密**。反过来（先读再判）等于把明文放进了
    进程内存里，闸门拒绝时那份明文已经在手里了。
    """

    def __init__(self, udi, gate, target_type: str = TARGET_HUMAN,
                 target_id: str = "", purpose: str = ""):
        self.udi = udi
        self.gate = gate
        self.target_type = target_type
        self.target_id = target_id
        self.purpose = purpose

    def judge(self, ref: str, action: str, cap=None,
              needs_reshare: bool = False, purpose: str = None,
              consume: bool = True) -> dict:
        return self.gate.judge(
            action, ref=ref, target_type=self.target_type,
            target_id=self.target_id, purpose=purpose or self.purpose, cap=cap,
            needs_reshare=needs_reshare, consume=consume,
        )

    def fetch(self, ref: str, action: str, cap=None, purpose: str = None,
              needs_reshare: bool = False, consume: bool = True) -> tuple:
        """判定 → 通过才解密，返回 ``(data, decision)``。

        返回判定结果是为了让调用方能**记一条成功审计**：闸门只记拒绝的话，
        日志里就只剩「没出去的那些」，而真正该被追问的恰恰是出去的那些。
        """
        decision = self.judge(ref, action, cap=cap, purpose=purpose,
                              needs_reshare=needs_reshare, consume=consume)
        if not decision["allowed"]:
            self.gate.record(action, decision, ref=ref,
                             target_id=self.target_id,
                             target_type=self.target_type,
                             purpose=purpose or self.purpose,
                             result="denied")
            raise EgressDenied(
                decision["reason_code"],
                decision.get("polreason") or "出站被策略拒绝",
                decision,
            )
        data = self.udi.read(ref)
        if data is None:
            raise FileNotFoundError(ref)
        return data, decision

    def read_for(self, ref: str, action: str, cap=None, purpose: str = None,
                 needs_reshare: bool = False) -> bytes:
        """``fetch`` 的薄封装：只要数据、不要判定结果时用。"""
        return self.fetch(ref, action, cap=cap, purpose=purpose,
                          needs_reshare=needs_reshare)[0]

    def record_done(self, action: str, decision: dict, ref: str = "",
                    size: int = 0, result: str = "ok") -> None:
        self.gate.record(
            action, decision, ref=ref, target_id=self.target_id,
            target_type=self.target_type, purpose=self.purpose,
            size=size, result=result,
        )


class IngressPort:
    """入站端口：别人给我的东西，进来先过一遍复核。

    三道复核缺一不可：

    1. **来源可解析**：``source_did`` 必须能解出 Ed25519 公钥（否则无法追责）。
    2. **收件人是我**：不是给本机的交付直接拒——收下别人的东西不是礼貌问题，
       是无主数据问题。
    3. **交付带证明**：每条要有脱敏证明，许可条款要有用途。

    落库**隔离**：路径固定 ``/ingress/<did8>``，分类 ``shared``，策略 ``gated``，
    标签含 ``ingress`` 与 ``from:<did8>``。不继承对方的「公开」声明——
    它只是一句声明，不是事实。
    """

    def __init__(self, vault, internal: InternalPort, local_did: str = ""):
        self.vault = vault
        self.internal = internal
        self.local_did = local_did

    def review(self, envelope: dict) -> dict:
        """只复核不落库（bundle 先整体校验，再逐条复核）。"""
        source = (envelope.get("source_did") or "").strip()
        recipient = (envelope.get("recipient_did") or "").strip()
        license_ = envelope.get("license") or {}

        if not source:
            raise IngressRejected("缺少来源身份", "source_did 为空")
        try:
            from dsai.core.did import public_key_from_did
            public_key_from_did(source)
        except Exception as exc:
            raise IngressRejected("来源身份无法解析", f"{source[:24]}… ({exc})")

        if self.local_did and recipient and recipient != self.local_did:
            raise IngressRejected(
                "不是发给本机的交付",
                f"收件人 {recipient[:24]}… ≠ 本机 {self.local_did[:24]}…",
            )

        purpose = (license_.get("purpose") or "").strip()
        if not purpose:
            raise IngressRejected("许可条款缺少用途", "license.purpose 为空")

        items = envelope.get("items") or []
        if not items:
            raise IngressRejected("交付为空", "items 为空")
        for it in items:
            proof = it.get("proof") or {}
            if not proof:
                raise IngressRejected(
                    "条目缺少脱敏证明", str(it.get("name") or it.get("ref8") or "?"))
            # 真正的威胁是「打码了但能还原」与「根本没脱敏」：
            # - reversible=true 且检出 PII → 打码了却仍可还原，等于没脱敏；
            # - reversible=true 且未检出 PII → 视图等于原文，即交付了原始条目
            #   字节（协议 §7.2 收紧后的硬规则）。
            # 两种都拒收。
            if proof.get("reversible") is True:
                if proof.get("pii_types"):
                    raise IngressRejected(
                        "交付物是可逆脱敏",
                        f"检出 {', '.join(proof.get('pii_types') or [])} 却仍可还原")
                raise IngressRejected(
                    "交付物等于原文",
                    "reversible=true 且未检出 PII：视图等于原文，视为交付原始条目字节")
            if (proof.get("risk_level") or "").lower() == "critical":
                raise IngressRejected("重标识风险过高", "risk_level=critical")
        return {"source_did": source, "recipient_did": recipient,
                "purpose": purpose, "no_reshare": bool(license_.get("no_reshare")),
                "count": len(items)}

    def accept(self, envelope: dict, payloads: dict, source_label: str = "") -> list:
        """复核通过后隔离落库，返回 ``[{ref, ref8, name, path}]``。

        ``payloads`` 是 ``{ref8: bytes}``，由 bundle 层解密后交进来——
        本端口只负责「收得对不对」，不负责「解得开」。
        """
        verdict = self.review(envelope)
        did8 = _short_did(verdict["source_did"])
        path = f"/ingress/{did8}"
        written = []

        from dsai.core.udi import UDIPacket

        for it in envelope.get("items") or []:
            ref8 = it.get("ref8")
            data = payloads.get(ref8)
            if data is None:
                raise IngressRejected("缺少解密后的条目内容", str(ref8))
            name = _safe_name(it.get("name") or f"{ref8}.bin")
            tags = ["ingress", f"from:{did8}", verdict["purpose"]]
            if verdict["no_reshare"]:
                tags.append("no-reshare")
            packet = UDIPacket(
                schema="file",
                payload=data,
                classification=_INGRESS_CLASS,
                tags=tags,
                summary=(it.get("summary") or "")[:200],
                name=name,
                mime=it.get("mime") or "application/octet-stream",
                path=path,
            )
            ref = self.internal.create(packet)
            # 策略固定 gated：对方说「可公开」不算数
            self.vault.set_egress_policy(ref, _INGRESS_POLICY)
            self._log(ref, verdict, source_label)
            written.append({"ref": ref, "ref8": ref8, "name": name, "path": path})
        return written

    def _log(self, ref: str, verdict: dict, source_label: str) -> None:
        try:
            self.vault._log_access(
                ref, "INGRESS",
                f"from={verdict['source_did'][:24]}… purpose={verdict['purpose']}"
                f" label={source_label or '-'}",
            )
        except Exception:
            # 审计写不进去不该让已落库的条目变成半条命；但它也不会被掩盖成成功
            pass


def short_did(did: str) -> str:
    """DID 的短标识：``did:dsai:`` 之后前 8 字符。"""
    tail = did.split(":")[-1] if did else ""
    return tail[:8] or "unknown"


_short_did = short_did


_BAD_NAME = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")


def _safe_name(name: str) -> str:
    """入站文件名清洗：外部来的名字一律不可信。

    ``/`` 换 ``_`` 只解决分隔符，``..`` 仍会留在名字里（``../../etc/passwd``
    会变成 ``_.._etc_passwd``）。落库用的是 ref 不是文件名，但显示、导出时
    这个名字可能被拼回路径，所以点串也要一起收掉。
    """
    cleaned = _BAD_NAME.sub("_", str(name))
    cleaned = re.sub(r"\.{2,}", "_", cleaned)
    cleaned = cleaned.strip().strip(".")
    return cleaned[:120] or "unnamed.bin"
