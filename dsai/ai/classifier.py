#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 基础 AI 分类器
无外部依赖，纯本地运行
"""

import re
from collections import Counter
from typing import List, Dict


class SeedClassifier:
    """成长期 AI 分类器（规则式，成熟期升级为本地 LLM）"""

    def __init__(self):
        self.patterns = {
            "critical": [
                r"password", r"secret", r"private.?key",
                r"api.?key", r"token", r"credit.?card",
                r"ssn", r"social.?security"
            ],
            "sensitive": [
                r"health", r"medical", r"diagnosis", r"prescription",
                r"salary", r"income", r"bank", r"account",
                r"location", r"address", r"gps", r"coordinate",
                r"blood.?pressure", r"heart.?rate", r"weight"
            ],
            "personal": [
                r"contact", r"friend", r"family", r"message",
                r"email", r"phone", r"photo", r"video",
                r"birthday", r"anniversary"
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

    def detect_sensitive(self, text: str) -> List[Dict]:
        """敏感信息检测"""
        findings = []

        pii_patterns = [
            (r"\b\d{3}-\d{2}-\d{4}\b", "SSN"),
            (r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b", "CREDIT_CARD"),
            (r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b", "EMAIL"),
            (r"\b\d{3}-\d{3}-\d{4}\b", "PHONE"),
            (r"\b\d{17}[\dXx]\b", "CHINA_ID"),
        ]

        for pattern, pii_type in pii_patterns:
            for match in re.finditer(pattern, text):
                findings.append({
                    "type": pii_type,
                    "start": match.start(),
                    "end": match.end(),
                    "confidence": 0.95,
                    "suggestion": "encrypt_or_mask"
                })

        return findings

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
