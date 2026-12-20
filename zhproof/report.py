"""校对报告：终端文本与 JSON 输出。"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from . import __version__
from .model import CATEGORY_LABELS, Issue, category_label, severity_label
from .textio import Document


def line_col(text: str, offset: int) -> tuple[int, int]:
    """把字符偏移换算成 1 基的行号/列号。"""
    line = text.count("\n", 0, offset) + 1
    last_newline = text.rfind("\n", 0, offset)
    column = offset - last_newline
    return line, column


def context_snippet(text: str, issue: Issue, max_length: int = 140) -> str:
    line_start = text.rfind("\n", 0, issue.start) + 1
    line_end = text.find("\n", issue.end)
    if line_end == -1:
        line_end = len(text)
    line = text[line_start:line_end]
    relative_start = issue.start - line_start
    relative_end = min(issue.end - line_start, len(line))
    if relative_end <= relative_start:
        relative_end = min(relative_start + 1, len(line))

    marked = (
        line[:relative_start]
        + "【"
        + line[relative_start:relative_end]
        + "】"
        + line[relative_end:]
    )
    if len(marked) > max_length:
        marker_pos = marked.find("【")
        start = max(0, marker_pos - max_length // 3)
        end = min(len(marked), start + max_length)
        start = max(0, end - max_length)
        marked = ("…" if start > 0 else "") + marked[start:end] + ("…" if end < len(marked) else "")
    return marked.replace("\t", "  ")


def build_stats(issues: Sequence[Issue]) -> dict[str, Any]:
    by_severity = {"error": 0, "warning": 0, "hint": 0}
    by_category: dict[str, int] = {}
    fixable = 0
    for issue in issues:
        by_severity[issue.severity] = by_severity.get(issue.severity, 0) + 1
        by_category[issue.category] = by_category.get(issue.category, 0) + 1
        if issue.fixable:
            fixable += 1
    return {
        "total": len(issues),
        "error": by_severity.get("error", 0),
        "warning": by_severity.get("warning", 0),
        "hint": by_severity.get("hint", 0),
        "fixable": fixable,
        "by_category": by_category,
    }


def _short(text: str, limit: int = 80) -> str:
    text = text.replace("\n", "⏎").replace("\t", " ")
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def format_text_report(
    document: Document,
    issues: Sequence[Issue],
    store_info: dict[str, Any],
    fix_info: dict[str, Any] | None = None,
) -> str:
    stats = build_stats(issues)
    lines: list[str] = [
        "中文校对报告",
        "=" * 62,
        (
            f"文件：{document.path}（{document.kind}，{len(document.text)} 字符，"
            f"{document.text.count(chr(10)) + 1} 行）"
        ),
        (
            f"词库：错别字 {store_info.get('confusion_pairs', 0)} 条 / "
            f"上下文规则 {store_info.get('pattern_rules', 0)} 条 / "
            f"保护词 {store_info.get('protection_entries', 0)} 个"
            f"（用户 {store_info.get('user_entries', 0)} 个）"
        ),
        (
            f"统计：错误 {stats['error']} / 警告 {stats['warning']} / "
            f"提示 {stats['hint']}（合计 {stats['total']}，"
            f"可自动修正 {stats['fixable']} 处）"
        ),
    ]

    if not issues:
        lines.append("")
        lines.append("未发现需要提示的问题。")
    for index, issue in enumerate(issues, start=1):
        line, column = line_col(document.text, issue.start)
        lines.append("")
        lines.append(
            f"[{index}] 第 {line} 行第 {column} 列  "
            f"[{severity_label(issue.severity)}] {category_label(issue.category)} · {issue.rule_id}"
        )
        lines.append(f"    原文：{_short(issue.excerpt)}")
        if issue.replacement is not None:
            if issue.replacement == "":
                lines.append("    建议：删除此处")
            else:
                lines.append(f"    建议：改为「{_short(issue.replacement)}」")
        elif issue.suggestion:
            lines.append(f"    建议：{issue.suggestion}")
        lines.append(f"    说明：{issue.message}")
        if issue.note:
            lines.append(f"    备注：{issue.note}")
        lines.append(f"    上下文：{context_snippet(document.text, issue)}")

    if issues:
        lines.append("")
        lines.append("-" * 62)
        category_parts = [
            f"{CATEGORY_LABELS.get(category, category)} {count}"
            for category, count in sorted(
                stats["by_category"].items(), key=lambda item: (-item[1], item[0])
            )
        ]
        lines.append("按类别：" + " / ".join(category_parts))

    if fix_info:
        lines.append("")
        lines.append("-" * 62)
        lines.append(
            f"自动修正：已应用 {fix_info.get('applied', 0)} 处，"
            f"结果写入 {fix_info.get('output', '')}"
        )
        if fix_info.get("warning"):
            lines.append(f"注意：{fix_info['warning']}")

    lines.append("")
    lines.append("提示：默认只读；使用 --fix 输出修正副本，不会覆盖原文件。")
    return "\n".join(lines)


def build_json_report(
    document: Document,
    issues: Sequence[Issue],
    store_info: dict[str, Any],
    warnings: Iterable[str],
    fix_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stats = build_stats(issues)
    issue_items = []
    for index, issue in enumerate(issues, start=1):
        line, column = line_col(document.text, issue.start)
        item = issue.to_dict()
        item.update(
            {
                "index": index,
                "line": line,
                "column": column,
                "context": context_snippet(document.text, issue),
            }
        )
        issue_items.append(item)

    return {
        "tool": {"name": "zhproof", "version": __version__},
        "file": {
            "path": document.path,
            "kind": document.kind,
            "chars": len(document.text),
            "lines": document.text.count("\n") + 1,
        },
        "dictionaries": store_info,
        "stats": stats,
        "issues": issue_items,
        "fix": fix_info,
        "warnings": list(dict.fromkeys(warnings)),
    }
