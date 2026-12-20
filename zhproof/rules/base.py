"""规则接口定义。"""

from __future__ import annotations

from typing import Protocol, Sequence

from ..model import Issue, RuleInfo


class Rule(Protocol):
    infos: Sequence[RuleInfo]

    def check(self, text: str) -> list[Issue]:  # pragma: no cover - 协议定义
        ...
