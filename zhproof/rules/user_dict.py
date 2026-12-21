"""用户词库检测规则：自定义错词表（USER_WRONG_WORD）与敏感词提醒（USER_SENSITIVE_WORD）。"""

from __future__ import annotations

import re
from typing import Sequence

from ..dictionaries import Entry
from ..model import Issue, RuleInfo, make_issue, normalize_severity


def _compile_entry_pattern(entry: Entry) -> re.Pattern[str] | None:
    if not entry.enabled or not entry.text:
        return None
    try:
        if entry.match == "regex":
            pattern = entry.text
        elif entry.match == "word":
            pattern = (
                r"(?<![0-9A-Za-z_])"
                + re.escape(entry.text)
                + r"(?![0-9A-Za-z_])"
            )
        else:
            pattern = re.escape(entry.text)
        return re.compile(pattern)
    except re.error:
        return None


class UserWrongWordRule:
    """用户自定义错词库匹配。"""

    infos = (
        RuleInfo(
            rule_id="USER_WRONG_WORD",
            category="typo",
            severity="error",
            description="用户自定义错词库匹配（错词→正词）",
            source="用户词库",
        ),
    )

    def __init__(self, entries: Sequence[Entry]) -> None:
        compiled: list[tuple[Entry, re.Pattern[str]]] = []
        for entry in entries:
            if entry.kind != "wrong":
                continue
            regex = _compile_entry_pattern(entry)
            if regex is not None:
                compiled.append((entry, regex))
        self._compiled = tuple(compiled)

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for entry, regex in self._compiled:
            if entry.match != "regex" and entry.text not in text:
                continue
            for match in regex.finditer(text):
                if match.start() == match.end():
                    continue
                matched = match.group(0)
                replacement = entry.replacement.strip() if entry.replacement else ""
                severity = "error"
                if entry.severity:
                    try:
                        severity = normalize_severity(entry.severity)
                    except ValueError:
                        severity = "error"
                message = (
                    f"自定义错词：「{matched}」应为「{replacement}」"
                    if replacement
                    else f"自定义错词：「{matched}」请核对修改"
                )
                issues.append(
                    make_issue(
                        rule_id="USER_WRONG_WORD",
                        category="typo",
                        severity=severity,
                        start=match.start(),
                        end=match.end(),
                        text=text,
                        message=message,
                        suggestion=replacement or "请核对并修改",
                        replacement=replacement or None,
                        rule_name="自定义错词库",
                        note=entry.note,
                    )
                )
        return issues


class SensitiveWordRule:
    """用户自定义敏感词提醒。"""

    infos = (
        RuleInfo(
            rule_id="USER_SENSITIVE_WORD",
            category="style",
            severity="warning",
            description="用户自定义敏感词提醒",
            source="用户词库",
        ),
    )

    def __init__(self, entries: Sequence[Entry]) -> None:
        compiled: list[tuple[Entry, re.Pattern[str]]] = []
        for entry in entries:
            if entry.kind != "sensitive":
                continue
            regex = _compile_entry_pattern(entry)
            if regex is not None:
                compiled.append((entry, regex))
        self._compiled = tuple(compiled)

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for entry, regex in self._compiled:
            if entry.match != "regex" and entry.text not in text:
                continue
            for match in regex.finditer(text):
                if match.start() == match.end():
                    continue
                matched = match.group(0)
                replacement = entry.replacement.strip() if entry.replacement else ""
                severity = "warning"
                if entry.severity:
                    try:
                        severity = normalize_severity(entry.severity)
                    except ValueError:
                        severity = "warning"
                message = (
                    f"敏感词提醒：「{matched}」（建议改为「{replacement}」）"
                    if replacement
                    else f"敏感词提醒：「{matched}」（请核对合规性）"
                )
                issues.append(
                    make_issue(
                        rule_id="USER_SENSITIVE_WORD",
                        category="style",
                        severity=severity,
                        start=match.start(),
                        end=match.end(),
                        text=text,
                        message=message,
                        suggestion=replacement or "请核对并修改或删除该敏感表述",
                        replacement=replacement or None,
                        rule_name="敏感词库",
                        note=entry.note,
                    )
                )
        return issues
