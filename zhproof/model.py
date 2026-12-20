"""基础数据结构：错误条目、规则元信息、类别/级别的规范化。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 数值越大，级别越高；用于 --min-severity / --fail-on 比较。
SEVERITY_ORDER = {"hint": 1, "warning": 2, "error": 3}
SEVERITY_LABELS = {"error": "错误", "warning": "警告", "hint": "提示"}

CATEGORY_LABELS = {
    "typo": "错别字",
    "punctuation": "标点符号",
    "collocation": "词语搭配",
    "redundancy": "语义重复",
    "grammar": "语法/句式",
    "logic": "逻辑/数量",
    "style": "格式/风格",
}

CATEGORY_ALIASES = {
    "typo": "typo",
    "错别字": "typo",
    "错字": "typo",
    "punctuation": "punctuation",
    "标点": "punctuation",
    "标点符号": "punctuation",
    "collocation": "collocation",
    "搭配": "collocation",
    "词语搭配": "collocation",
    "redundancy": "redundancy",
    "冗余": "redundancy",
    "语义重复": "redundancy",
    "重复": "redundancy",
    "grammar": "grammar",
    "语法": "grammar",
    "句式": "grammar",
    "语病": "grammar",
    "logic": "logic",
    "逻辑": "logic",
    "逻辑/数量": "logic",
    "数量": "logic",
    "style": "style",
    "格式": "style",
    "风格": "style",
}

SEVERITY_ALIASES = {
    "error": "error",
    "错误": "error",
    "错": "error",
    "warning": "warning",
    "warn": "warning",
    "警告": "warning",
    "hint": "hint",
    "info": "hint",
    "提示": "hint",
    "建议": "hint",
}


def normalize_category(value: str) -> str:
    """把中文/英文类别名统一为内部键；未知值抛出 ValueError。"""
    key = CATEGORY_ALIASES.get(str(value).strip().lower())
    if key is None:
        raise ValueError(f"未知错误类别：{value!r}")
    return key


def normalize_severity(value: str) -> str:
    """把中文/英文严重级别统一为内部键；未知值抛出 ValueError。"""
    key = SEVERITY_ALIASES.get(str(value).strip().lower())
    if key is None:
        raise ValueError(f"未知严重级别：{value!r}")
    return key


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category)


def severity_label(severity: str) -> str:
    return SEVERITY_LABELS.get(severity, severity)


def severity_at_least(severity: str, minimum: str) -> bool:
    return SEVERITY_ORDER.get(severity, 0) >= SEVERITY_ORDER.get(minimum, 0)


@dataclass(frozen=True)
class Issue:
    """一条校对结果。

    start/end 是相对全文（0 基、左闭右开）的字符偏移；
    replacement 为 None 时表示不建议自动改写。
    """

    rule_id: str
    category: str
    severity: str
    start: int
    end: int
    excerpt: str
    message: str
    suggestion: str = ""
    replacement: str | None = None
    rule_name: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if self.start < 0 or self.end <= self.start:
            raise ValueError(f"非法的错误区间：[{self.start}, {self.end})")

    @property
    def fixable(self) -> bool:
        return self.replacement is not None

    @property
    def length(self) -> int:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "category_label": category_label(self.category),
            "severity": self.severity,
            "severity_label": severity_label(self.severity),
            "start": self.start,
            "end": self.end,
            "excerpt": self.excerpt,
            "message": self.message,
            "suggestion": self.suggestion,
            "replacement": self.replacement,
            "fixable": self.fixable,
            "rule_name": self.rule_name,
            "note": self.note,
        }


@dataclass(frozen=True)
class RuleInfo:
    """供 `zhproof rules` 展示的规则元信息。"""

    rule_id: str
    category: str
    severity: str
    description: str
    source: str = "内置"

    def to_dict(self) -> dict[str, str]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "category_label": category_label(self.category),
            "severity": self.severity,
            "severity_label": severity_label(self.severity),
            "description": self.description,
            "source": self.source,
        }


def make_issue(
    *,
    rule_id: str,
    category: str,
    severity: str,
    start: int,
    end: int,
    text: str,
    message: str,
    suggestion: str = "",
    replacement: str | None = None,
    rule_name: str = "",
    note: str = "",
) -> Issue:
    """构造 Issue 的便捷函数，顺带规范化类别/级别并校验区间。"""
    category = normalize_category(category)
    severity = normalize_severity(severity)
    if start < 0 or end > len(text) or end <= start:
        raise ValueError(f"非法的错误区间：[{start}, {end})，文本长度 {len(text)}")
    return Issue(
        rule_id=rule_id,
        category=category,
        severity=severity,
        start=start,
        end=end,
        excerpt=text[start:end],
        message=message,
        suggestion=suggestion,
        replacement=replacement,
        rule_name=rule_name,
        note=note,
    )
