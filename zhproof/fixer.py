"""自动修正：仅应用带 replacement 的规则，绝不覆盖原文件。"""

from __future__ import annotations

from typing import Sequence

from .model import Issue


def apply_fixes(text: str, issues: Sequence[Issue]) -> tuple[str, list[Issue]]:
    """按位置应用可自动修正的 Issue，返回 (修正后文本, 已应用的 Issue)。

    规则：从前往后选取互不重叠的修正区间；同一位置优先保留更长区间。
    """
    candidates = [issue for issue in issues if issue.replacement is not None]
    candidates.sort(key=lambda issue: (issue.start, -issue.end))

    selected: list[Issue] = []
    last_end = -1
    for issue in candidates:
        if issue.start < last_end:
            continue
        selected.append(issue)
        last_end = issue.end

    fixed = text
    for issue in reversed(selected):
        replacement = issue.replacement or ""
        fixed = fixed[: issue.start] + replacement + fixed[issue.end :]
    return fixed, selected
