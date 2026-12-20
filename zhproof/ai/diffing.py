"""文本差异 → EditItem。

使用 Google Diff Match Patch（DMP，Apache-2.0）算法，而不是
Python difflib。DMP 源码以 Apache-2.0 许可内嵌于 ``_dmp.py``。
"""

from __future__ import annotations

from ._dmp import diff_match_patch
from .types import EditItem

# 这些 rune 视为句子边界；这里先用于结果分段的辅助判断。
# DMP 通常已经把标点留在 equal 段中。
SENTENCE_BOUNDARIES = set("\n!,. ;?。！，；？")


def _make_dmp() -> diff_match_patch:
    dmp = diff_match_patch()
    # go-diff 常用默认参数。
    dmp.Diff_Timeout = 1.0
    dmp.Diff_EditCost = 4
    dmp.Match_Distance = 1000
    dmp.Match_MaxBits = 32
    dmp.Patch_Margin = 4
    return dmp


def _dmp_ops(original: str, revised: str) -> list[tuple[int, str]]:
    dmp = _make_dmp()
    diffs = dmp.diff_main(original, revised, False)
    dmp.diff_cleanupSemantic(diffs)
    return diffs


def diff_to_items(paragraph_index: int, original: str, revised: str) -> list[EditItem]:
    """生成段内编辑项；插入项的 start == end。

    先按 DMP 的 -1/0/1 操作分组，再把相邻的 delete+insert 合并成 replace，
    对外统一返回可应用的 EditItem（replace/insert/delete）。
    """
    if original == revised:
        return []

    diffs = _dmp_ops(original, revised)
    items: list[EditItem] = []
    original_pos = 0
    pending_start: int | None = None
    pending_delete = ""
    pending_insert = ""

    def flush() -> None:
        nonlocal pending_start, pending_delete, pending_insert
        if pending_start is None:
            return
        start = pending_start
        end = start + len(pending_delete)
        before = original[start:end] if end > start else ""
        after = pending_insert
        if before or after:
            if before and after:
                item_type = "replace"
            elif after:
                item_type = "insert"
            else:
                item_type = "delete"
            items.append(
                EditItem(
                    paragraph_index=paragraph_index,
                    start=start,
                    end=end,
                    original=before,
                    revised=after,
                    type=item_type,
                    source="ai",
                    reason="AI 校对建议",
                    severity="warning",
                    fixable=True,
                )
            )
        pending_start = None
        pending_delete = ""
        pending_insert = ""

    for op, text in diffs:
        if op == 0:
            flush()
            original_pos += len(text)
        elif op == -1:
            if pending_start is None:
                pending_start = original_pos
            pending_delete += text
            original_pos += len(text)
        elif op == 1:
            if pending_start is None:
                pending_start = original_pos
            pending_insert += text
    flush()
    return items
