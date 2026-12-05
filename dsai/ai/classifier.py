#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 本地 AI 分类器与敏感信息检测
无外部依赖，纯本地运行
"""

import re
from collections import Counter
from typing import List, Dict


class SeedClassifier:
    """成长期分类器（规则式，成熟期升级为本地 LLM）。

    能力：
    1. 分类（classify）：按关键词打分，输出 critical/sensitive/personal 概率
    2. 摘要（summarize）：词频加权句选择
    3. 标签（suggest_tags）：英文大写字词频
    4. 敏感检测（detect_sensitive）：中英文 PII，含校验位验证
    5. 脱敏（mask_sensitive）：将检测到的 PII 就地打码
    """

    # 身份证校验位权重（GB 11643）
    _ID_WEIGHTS = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    _ID_CHECK = "10X98765432"

    # 统一社会信用代码字符集（GB 32100，排除 I/O/S/V/Z）
    _USCC_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
    _USCC_WEIGHTS = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]

    def __init__(self):
        self.patterns = {
            "critical": [
                r"password", r"secret", r"private.?key",
                r"api.?key", r"token", r"credit.?card",
                r"ssn", r"social.?security", r"身份证", r"银行卡"
            ],
            "sensitive": [
                r"health", r"medical", r"diagnosis", r"prescription",
                r"salary", r"income", r"bank", r"account",
                r"location", r"address", r"gps", r"coordinate",
                r"blood.?pressure", r"heart.?rate", r"weight",
                r"手机号", r"电话", r"病历", r"诊断"
            ],
            "personal": [
                r"contact", r"friend", r"family", r"message",
                r"email", r"phone", r"photo", r"video",
                r"birthday", r"anniversary", r"姓名", r"生日"
            ]
        }

        self.stopwords = set([
            "the", "a", "is", "are", "was", "were", "be", "been",
            "的", "了", "在", "是", "和", "有", "我", "你", "他"
        ])

    def classify(self, text: str) -> Dict[str, float]:
        """自动分类"""
        text_lower = text.lower()
        scores = {}

        for category, patterns in self.patterns.items():
            score = 0
            for pattern in patterns:
                matches = len(re.findall(pattern, text_lower))
                score += matches * len(pattern)
            scores[category] = score

        total = sum(scores.values())
        if total > 0:
            scores = {k: v / total for k, v in scores.items()}

        if max(scores.values(), default=0) < 0.3:
            scores["personal"] = 0.5

        return scores

    # ------------------------------------------------------------------
    # 敏感信息检测（含校验位验证）
    # ------------------------------------------------------------------

    def detect_sensitive(self, text: str) -> List[Dict]:
        """敏感信息检测：中英文 PII。

        中文场景（带校验位，降低误报）：
        - 身份证号（18 位，地区码 + 出生日期 + 校验位）
        - 手机号（1[3-9] 开头 11 位）
        - 银行卡号（Luhn 校验，13-19 位）
        - 统一社会信用代码（GB 32100，18 位）
        - 车牌号（含新能源 8 位）
        英文场景：
        - SSN / 信用卡 / 邮箱 / 电话

        返回列表，每项含 type / start / end / confidence / suggestion。
        """
        findings = []

        # 身份证号（18 位，带校验位验证）
        # 用 (?<!\d)/(?!\d) 而非 \b：紧跟中文（如"身份证110..."）时
        # \b 在 Unicode 下不匹配中文边界，会漏检
        for match in re.finditer(r"(?<!\d)\d{17}[\dXx](?!\d)", text):
            if self._valid_cn_id(match.group()):
                findings.append(self._finding("CHINA_ID", match))

        # 手机号（1[3-9] 开头 11 位）
        for match in re.finditer(r"(?<!\d)1[3-9]\d{9}(?!\d)", text):
            findings.append(self._finding("MOBILE", match))

        # 银行卡号（Luhn 校验，13-19 位）
        for match in re.finditer(r"(?<!\d)\d{13,19}(?!\d)", text):
            digits = match.group()
            if self._valid_luhn(digits):
                findings.append(self._finding("BANK_CARD", match))

        # 统一社会信用代码（GB 32100）
        for match in re.finditer(
            r"(?<![0-9A-Za-z])[0-9A-HJ-NP-RT-UW-Y]{18}(?![0-9A-Za-z])", text
        ):
            if self._valid_uscc(match.group()):
                findings.append(self._finding("USCC", match))

        # 车牌号（含新能源 8 位）
        for match in re.finditer(
            r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼"
            r"使领][A-HJ-NP-Z][A-HJ-NP-Z0-9]{4,5}[A-HJ-NP-Z0-9挂学警港澳]?",
            text,
        ):
            findings.append(self._finding("PLATE", match))

        # 邮箱
        for match in re.finditer(
            r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b", text
        ):
            findings.append(self._finding("EMAIL", match))

        # 英文 SSN / 信用卡 / 电话
        for pattern, pii_type in [
            (r"\b\d{3}-\d{2}-\d{4}\b", "SSN"),
            (r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b", "CREDIT_CARD"),
            (r"\b\d{3}-\d{3}-\d{4}\b", "PHONE"),
        ]:
            for match in re.finditer(pattern, text):
                findings.append(self._finding(pii_type, match))

        # 按位置排序，避免重叠输出乱序
        findings.sort(key=lambda f: f["start"])
        return findings

    @staticmethod
    def _finding(pii_type: str, match) -> Dict:
        return {
            "type": pii_type,
            "start": match.start(),
            "end": match.end(),
            "confidence": 0.95,
            "suggestion": "encrypt_or_mask",
        }

    # ---- 校验位算法 ----

    @classmethod
    def _valid_cn_id(cls, id_no: str) -> bool:
        """身份证号校验：长度 + 地区码 + 出生日期 + 校验位。"""
        if len(id_no) != 18:
            return False
        body, check = id_no[:17], id_no[17].upper()
        if not body.isdigit():
            return False

        # 地区码（前 6 位）：前 2 位省码 11-82，后 4 位不能全 0
        province = int(body[:2])
        if not (11 <= province <= 82):
            return False
        if body[2:6] == "0000":
            return False

        # 出生日期（第 7-14 位）：YYYYMMDD
        try:
            import datetime
            datetime.datetime.strptime(body[6:14], "%Y%m%d")
        except ValueError:
            return False

        # 校验位
        total = sum(int(c) * w for c, w in zip(body, cls._ID_WEIGHTS))
        return check == cls._ID_CHECK[total % 11]

    @staticmethod
    def _valid_luhn(digits: str) -> bool:
        """Luhn 校验（银行卡）。"""
        total = 0
        for i, ch in enumerate(reversed(digits)):
            n = int(ch)
            if i % 2 == 1:
                n *= 2
                if n > 9:
                    n -= 9
            total += n
        return total % 10 == 0

    @classmethod
    def _valid_uscc(cls, code: str) -> bool:
        """统一社会信用代码校验（GB 32100）。"""
        if len(code) != 18:
            return False
        total = 0
        for i in range(17):
            if code[i] not in cls._USCC_CHARS:
                return False
            total += cls._USCC_CHARS.index(code[i]) * cls._USCC_WEIGHTS[i]
        expected = (31 - total % 31) % 31
        return cls._USCC_CHARS[expected] == code[17]

    # ------------------------------------------------------------------
    # 脱敏
    # ------------------------------------------------------------------

    def mask_sensitive(self, text: str) -> str:
        """将检测到的敏感信息就地打码（不改变长度外的方式，保留首尾结构）。

        脱敏规则：
        - 身份证：保留前 4 后 4，中间 `****`
        - 手机号：保留前 3 后 4，中间 `****`
        - 银行卡：保留前 4 后 4，中间 `****`
        - 邮箱：保留首字符与域名，本地部分打码
        - 其他：全打码
        """
        findings = self.detect_sensitive(text)
        if not findings:
            return text

        # 从后往前替换，避免位置偏移
        masked = list(text)
        for f in reversed(findings):
            start, end = f["start"], f["end"]
            token = text[start:end]
            replacement = self._mask_token(token, f["type"])
            masked[start:end] = replacement

        return "".join(masked)

    @staticmethod
    def _mask_token(token: str, pii_type: str) -> str:
        """按类型脱敏单个 token（保持可读的首尾结构）。"""
        if pii_type == "CHINA_ID":
            return token[:4] + "*" * (len(token) - 8) + token[-4:]
        if pii_type in ("MOBILE", "PHONE"):
            return token[:3] + "*" * (len(token) - 7) + token[-4:]
        if pii_type in ("BANK_CARD", "CREDIT_CARD"):
            return token[:4] + "*" * (len(token) - 8) + token[-4:]
        if pii_type == "EMAIL":
            local, _, domain = token.partition("@")
            return local[:1] + "*" * (len(local) - 1) + "@" + domain
        return "*" * len(token)

    # ------------------------------------------------------------------
    # 摘要与标签
    # ------------------------------------------------------------------

    def summarize(self, text: str, max_sentences: int = 3) -> str:
        """简单摘要"""
        sentences = re.split(r'[.!?。！？]+', text)
        sentences = [s.strip() for s in sentences if len(s.strip()) > 10]

        if len(sentences) <= max_sentences:
            return text

        words = re.findall(r'\w+', text.lower())
        word_freq = Counter(w for w in words if w not in self.stopwords)

        sentence_scores = []
        for sent in sentences:
            score = sum(word_freq.get(w, 0) for w in re.findall(r'\w+', sent.lower()))
            sentence_scores.append((score, sent))

        sentence_scores.sort(reverse=True)
        selected = sentence_scores[:max_sentences]
        selected.sort(key=lambda x: sentences.index(x[1]))

        return ". ".join(s[1] for s in selected) + "."

    def suggest_tags(self, text: str) -> List[str]:
        """自动标签建议"""
        words = re.findall(r'\b[A-Z][a-z]+\b', text)
        freq = Counter(words)
        return [word for word, count in freq.most_common(5) if count > 1]
