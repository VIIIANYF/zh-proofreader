"""白名单/术语保护：抑制与受保护文本区间重叠的校对结果。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from .dictionaries import PROTECTION_KINDS, Entry
from .model import Issue


@dataclass(frozen=True)
class ProtectionHit:
    start: int
    end: int
    entry: Entry


class ProtectionIndex:
    def __init__(self, entries: Iterable[Entry]) -> None:
        self.warnings: list[str] = []
        self._compiled: list[tuple[Entry, re.Pattern[str]]] = []
        for entry in entries:
            if not entry.enabled or entry.kind not in PROTECTION_KINDS:
                continue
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
                regex = re.compile(pattern)
            except re.error as exc:
                self.warnings.append(f"白名单「{entry.text}」正则无效（{exc}），已跳过。")
                continue
            self._compiled.append((entry, regex))

    def scan(self, text: str) -> list[ProtectionHit]:
        hits: list[ProtectionHit] = []
        for entry, regex in self._compiled:
            if entry.match != "regex" and entry.text not in text:
                continue
            for match in regex.finditer(text):
                if match.start() == match.end():
                    continue
                hits.append(ProtectionHit(match.start(), match.end(), entry))
        return hits

    @staticmethod
    def scope_allows(entry: Entry, issue: Issue) -> bool:
        if not entry.rules:
            return True
        scope = {item.lower() for item in entry.rules}
        return issue.rule_id.lower() in scope or issue.category in scope

    @staticmethod
    def suppresses(issue: Issue, hits: Sequence[ProtectionHit]) -> bool:
        for hit in hits:
            if hit.start < issue.end and issue.start < hit.end:
                if ProtectionIndex.scope_allows(hit.entry, issue):
                    return True
        return False
