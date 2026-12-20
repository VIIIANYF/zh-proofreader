"""校对引擎：运行规则、应用白名单、去重排序。"""

from __future__ import annotations

from typing import Iterable, Sequence

from .dictionaries import DictionaryStore
from .model import (
    CATEGORY_ALIASES,
    SEVERITY_ORDER,
    Issue,
    RuleInfo,
    normalize_severity,
)
from .protection import ProtectionIndex
from .rules import build_rules


def _normalize_scope_token(token: str) -> str:
    value = str(token).strip().lower()
    return CATEGORY_ALIASES.get(value, value)


def _dedupe_overlaps(issues: Sequence[Issue]) -> list[Issue]:
    """重叠结果只保留“更严重、更长、更靠前”的一条。"""
    ordered = sorted(
        issues,
        key=lambda issue: (
            -SEVERITY_ORDER.get(issue.severity, 0),
            -issue.length,
            issue.start,
            issue.rule_id,
        ),
    )
    kept: list[Issue] = []
    for issue in ordered:
        overlaps = any(
            not (issue.end <= existing.start or issue.start >= existing.end)
            for existing in kept
        )
        if not overlaps:
            kept.append(issue)
    kept.sort(key=lambda issue: (issue.start, issue.end, issue.rule_id))
    return kept


class ProofreadEngine:
    def __init__(
        self,
        store: DictionaryStore,
        *,
        disabled: Iterable[str] = (),
        min_severity: str = "hint",
    ) -> None:
        self.store = store
        self.min_severity = normalize_severity(min_severity)
        self._disabled = {_normalize_scope_token(item) for item in disabled if str(item).strip()}
        self.protection = ProtectionIndex(store.entries)
        self.rules = build_rules(store)
        self.rule_infos: tuple[RuleInfo, ...] = tuple(
            info for rule in self.rules for info in rule.infos
        )

    @property
    def warnings(self) -> list[str]:
        return [*self.store.warnings, *self.protection.warnings]

    def _is_disabled(self, issue: Issue) -> bool:
        return issue.rule_id.lower() in self._disabled or issue.category in self._disabled

    def check(self, text: str) -> list[Issue]:
        raw: list[Issue] = []
        for rule in self.rules:
            raw.extend(rule.check(text))

        hits = self.protection.scan(text)
        minimum = SEVERITY_ORDER[self.min_severity]
        filtered: list[Issue] = []
        for issue in raw:
            if SEVERITY_ORDER.get(issue.severity, 0) < minimum:
                continue
            if self._is_disabled(issue):
                continue
            if self.protection.suppresses(issue, hits):
                continue
            filtered.append(issue)
        return _dedupe_overlaps(filtered)
