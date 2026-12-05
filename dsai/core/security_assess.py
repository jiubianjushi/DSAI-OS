#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 安全评估常态化

三类评估（决策 #4 已拍板：写入时 + 每日 + 每周，全自动）：
1. ``assess_on_write``：写入时敏感扫描（PII + 分类），告警 + 脱敏建议
2. ``assess_daily``：每日异常访问（越权尝试 / 高频主体）→ 风险分级
3. ``assess_weekly``：每周全面报告（规模 / PII / 重复 / 异常）→ 处置清单

复用成长期底座（audit_log 访问审计、monitor_report 数据监控、
items.pii 元数据），不另起炉灶——全部「长」在 UDI 之上。
"""

import json
from typing import List, Optional

# 风险分级（从低到高）
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
RISK_CRITICAL = "critical"

_RISK_ORDER = {RISK_LOW: 0, RISK_MEDIUM: 1, RISK_HIGH: 2, RISK_CRITICAL: 3}

# 每日异常检测阈值（可在调用时覆盖）
DEFAULT_DENIED_THRESHOLD = 1    # 任意一次越权尝试即告警
DEFAULT_HIGH_FREQ_THRESHOLD = 20  # 主体凭证访问次数阈值


class SecurityAssessor:
    """安全评估器：对 DataVault 做常态化安全评估。

    只读评估，不做任何删除/修改——评估产出建议，处置由用户决策
    （遵循「代理 + 授权」原则）。
    """

    def __init__(self, vault):
        self.vault = vault

    # ------------------------------------------------------------------
    # 风险分级
    # ------------------------------------------------------------------
    @staticmethod
    def risk_order(level: str) -> int:
        """风险级别的序数值，用于取最高风险。"""
        return _RISK_ORDER.get(level, 0)

    @classmethod
    def aggregate(cls, levels: List[str]) -> str:
        """取一组风险级别中的最高者。"""
        if not levels:
            return RISK_LOW
        return max(levels, key=cls.risk_order)

    # ------------------------------------------------------------------
    # 1. 写入时敏感扫描
    # ------------------------------------------------------------------
    def assess_on_write(self, ref: str) -> dict:
        """写入时敏感扫描：基于 PII 元数据 + 分类判定风险。

        写入流程已把 PII 检测结果持久化到 items.pii 列，此处无需重新
        解密扫描，直接读元数据（「一次检测、处处可用」）。

        返回 ``{level, findings, suggestions}``。
        """
        meta = self.vault.get_meta(ref)
        if meta is None:
            return {"level": RISK_LOW, "findings": [], "suggestions": []}

        findings = []
        suggestions = []
        classification = meta.get("classification", "")
        pii = meta.get("pii") or []

        if classification in ("critical", "sensitive"):
            findings.append(f"数据分类为 {classification}（高敏）")
            suggestions.append("确认已用主密钥加密存储（默认已加密）")

        if pii:
            findings.append(f"含 {len(pii)} 类敏感信息：{', '.join(sorted(pii))}")
            suggestions.append("共享前用 mask 生成脱敏副本")
            suggestions.append("检查 ACL 是否对该数据最小授权")

        if classification == "public" and pii:
            findings.append("⚠️ 分类为 public 却含敏感信息（分类可能不当）")
            suggestions.append("建议将分类升级为 sensitive / critical")

        return {
            "level": self._write_risk(classification, pii),
            "findings": findings,
            "suggestions": suggestions,
        }

    @staticmethod
    def _write_risk(classification: str, pii: List[str]) -> str:
        """写入时的风险派生规则。"""
        if classification == "critical":
            return RISK_CRITICAL
        if classification == "sensitive":
            return RISK_HIGH
        if pii:
            # 非高敏分类却含敏感信息
            return RISK_HIGH if classification == "public" else RISK_MEDIUM
        return RISK_LOW

    # ------------------------------------------------------------------
    # 2. 每日异常访问
    # ------------------------------------------------------------------
    def assess_daily(self,
                     denied_threshold: int = DEFAULT_DENIED_THRESHOLD,
                     high_freq_threshold: int = DEFAULT_HIGH_FREQ_THRESHOLD) -> dict:
        """每日异常访问检测。

        分析访问审计日志，识别两类异常：
        - 越权尝试（ACCESS_DENIED 留痕）→ 高风险
        - 高频凭证访问主体（CREDENTIAL_READ 次数超阈值）→ 中风险

        返回 ``{level, anomalies, suggestions}``。
        """
        logs = self.vault.audit_log(limit=10000)
        anomalies = []
        suggestions = []

        # 1. 越权尝试
        denied = [l for l in logs if l["action"] == "ACCESS_DENIED"]
        if len(denied) >= denied_threshold:
            anomalies.append({
                "type": "access_denied",
                "severity": RISK_HIGH,
                "count": len(denied),
                "detail": f"检测到 {len(denied)} 次被拒绝的访问尝试（可能为越权探测）",
            })
            suggestions.append("核查 ACCESS_DENIED 明细，确认是否存在恶意越权")

        # 2. 高频凭证访问主体
        subject_counts = {}
        for l in logs:
            if l["action"] == "CREDENTIAL_READ":
                aud = self._extract_field(l.get("details", ""), "aud")
                if aud:
                    subject_counts[aud] = subject_counts.get(aud, 0) + 1

        for aud, count in subject_counts.items():
            if count >= high_freq_threshold:
                anomalies.append({
                    "type": "high_freq_subject",
                    "severity": RISK_MEDIUM,
                    "subject": aud,
                    "count": count,
                    "detail": f"主体 {aud[:20]}... 高频凭证访问（{count} 次）",
                })
                suggestions.append(f"复核主体 {aud[:20]}... 的授权是否仍必要")

        levels = [a["severity"] for a in anomalies]
        return {
            "level": self.aggregate(levels),
            "anomalies": anomalies,
            "suggestions": suggestions,
        }

    @staticmethod
    def _extract_field(details: str, key: str) -> Optional[str]:
        """从 details 字符串（``k=v k=v ...``）提取字段值。"""
        if not details:
            return None
        for part in details.split():
            if part.startswith(key + "="):
                return part[len(key) + 1:]
        return None

    # ------------------------------------------------------------------
    # 3. 每周全面报告
    # ------------------------------------------------------------------
    def assess_weekly(self) -> dict:
        """每周全面报告：汇总规模 / PII / 重复 / 访问 / 异常，产出处置清单。

        返回 ``{level, summary, anomalies, suggestions, generated_at}``。
        """
        report = self.vault.monitor_report()
        daily = self.assess_daily()

        suggestions = list(daily["suggestions"])

        # 敏感数据暴露面
        if report.get("sensitive_count", 0) > 0:
            suggestions.append(
                f"存在 {report['sensitive_count']} 条敏感数据，建议定期复核其 ACL 授权范围"
            )

        # 重复数据（精确 / 疑似 / 语义）
        dup_total = (
            report.get("exact_duplicates", 0)
            + report.get("suspected_duplicates", 0)
            + report.get("semantic_duplicates", 0)
        )
        if dup_total > 0:
            suggestions.append(
                f"检测到 {dup_total} 组重复数据，建议用 dedup 查看并按需清理"
            )

        # 高频访问的敏感数据（访问热点）
        hotspots = self.vault.access_hotspots()
        sensitive_hotspots = [
            h for h in hotspots
            if h["classification"] in ("critical", "sensitive") and h["access_count"] >= 10
        ]
        for h in sensitive_hotspots:
            suggestions.append(
                f"敏感数据 {h['ref'][:16]}... 被访问 {h['access_count']} 次，建议复核必要性"
            )

        # 综合风险：取每日异常 + 热点 + 敏感暴露的最高级
        levels = [daily["level"]]
        if sensitive_hotspots:
            levels.append(RISK_MEDIUM)
        if report.get("sensitive_count", 0) > 0:
            levels.append(RISK_LOW)  # 有敏感数据本身不必然高风险，仅作提醒

        import datetime
        return {
            "level": self.aggregate(levels),
            "summary": {
                "total_items": report.get("total_items", 0),
                "total_size": report.get("total_size", 0),
                "sensitive_count": report.get("sensitive_count", 0),
                "pii_items": report.get("pii_items", 0),
                "exact_duplicates": report.get("exact_duplicates", 0),
                "suspected_duplicates": report.get("suspected_duplicates", 0),
                "semantic_duplicates": report.get("semantic_duplicates", 0),
            },
            "anomalies": daily["anomalies"],
            "suggestions": suggestions,
            "generated_at": datetime.datetime.now().isoformat(),
        }
