"""基于正则的上下文规则。"""

from __future__ import annotations

import re
from typing import Sequence

from ..dictionaries import PatternRuleSpec
from ..model import Issue, RuleInfo, make_issue


class RegexPatternRules:
    """把 patterns.json 中的每条正则编译成独立规则。"""

    def __init__(self, specs: Sequence[PatternRuleSpec]) -> None:
        self._compiled: list[tuple[PatternRuleSpec, re.Pattern[str]]] = []
        infos: list[RuleInfo] = []
        for spec in specs:
            try:
                regex = re.compile(spec.pattern)
            except re.error:
                # load_pattern_specs 已校验；这里兜底跳过，避免整轮校对失败。
                continue
            self._compiled.append((spec, regex))
            infos.append(
                RuleInfo(
                    rule_id=spec.rule_id,
                    category=spec.category,
                    severity=spec.severity,
                    description=spec.description or spec.message,
                )
            )
        self.infos = tuple(infos)

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for spec, regex in self._compiled:
            for match in regex.finditer(text):
                if match.start() == match.end():
                    continue
                replacement: str | None = None
                if spec.fixable:
                    if spec.replacement_template is not None:
                        try:
                            replacement = match.expand(spec.replacement_template)
                        except (re.error, IndexError):
                            replacement = None
                    elif spec.replacement is not None:
                        replacement = spec.replacement
                issues.append(
                    make_issue(
                        rule_id=spec.rule_id,
                        category=spec.category,
                        severity=spec.severity,
                        start=match.start(),
                        end=match.end(),
                        text=text,
                        message=spec.message,
                        suggestion=spec.suggestion,
                        replacement=replacement,
                        rule_name=spec.description or spec.rule_id,
                        note=spec.note,
                    )
                )
        return issues
