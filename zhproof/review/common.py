"""通用科学性审校的共享工具：文档构造、模型输出解析、Provider 调用、全文检索、
确定性一致性预检与批注锚定。

本模块只包含领域无关的只读辅助函数，不读写任何私有配置。
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from typing import Any, Callable

__all__ = [
    # 共享辅助函数
    "_build_doc_data_from_blocks",
    "_normalize_docx_doc_data",
    "_render_doc_markdown",
    "_render_table_lines",
    "_plain_text_from_doc",
    "_parse_table_param",
    "_block_get",
    "_empty_revisions",
    "_extract_json_block",
    "_iter_json_values",
    "_strip_think",
    "_strip_code_fences",
    "_call_provider",
    "_search_gate",
    "_fallback_search_accepted",
    "_normalize_queries",
    # 通用审校新增
    "compute_source_sha256",
    "build_document_coverage",
    "run_document_consistency_checks",
    "assess_comment_anchors",
]


# ---------------------------------------------------------------------------
# 模型输出解析（JSON 抽取 / Provider 调用）
# ---------------------------------------------------------------------------

_REVISION_KEYS = ("ins_count", "del_count", "move_to_count", "move_from_count")

_THINK_RE = re.compile(r"<(think|thinking|analysis)>.*?</\1>", re.S | re.I)
_UNCLOSED_THINK_RE = re.compile(r"<think(?:ing)?>.*$", re.S | re.I)
_FENCE_LINE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*$", re.M)


def _strip_think(text: str) -> str:
    out = _THINK_RE.sub("", str(text or ""))
    out = _UNCLOSED_THINK_RE.sub("", out)
    return out


def _strip_code_fences(text: str) -> str:
    out = _FENCE_LINE_RE.sub("", str(text or ""))
    stripped = out.strip()
    if stripped.startswith("```"):
        # 例如 ```json {...}``` 单行围栏
        stripped = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _iter_json_values(text: str):
    """在文本中扫描平衡的 JSON 对象/数组候选，产出 (value, start, end)。"""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch not in "{[":
            i += 1
            continue
        stack: list[str] = []
        in_string = False
        escaped = False
        j = i
        end = -1
        while j < n:
            c = text[j]
            if in_string:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    in_string = False
            else:
                if c == '"':
                    in_string = True
                elif c in "{[":
                    stack.append(c)
                elif c in "}]":
                    if not stack:
                        break
                    opening = stack.pop()
                    if (opening == "{" and c != "}") or (opening == "[" and c != "]"):
                        break
                    if not stack:
                        end = j
                        break
            j += 1
        if end < 0:
            i += 1
            continue
        raw = text[i : end + 1]
        value: Any = None
        parsed = False
        for candidate in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
            try:
                value = json.loads(candidate)
                parsed = True
                break
            except (json.JSONDecodeError, ValueError):
                continue
        if parsed:
            yield value, i, end + 1
            i = end + 1
        else:
            i += 1


def _extract_json_block(
    text: str, *, prefer_keys: tuple[str, ...] | list[str] = ()
) -> dict[str, Any] | list[Any] | None:
    """从模型输出中稳健地抽取 JSON 对象/数组。

    容忍 ``<think>...</think>`` 思考块、Markdown 代码围栏、JSON 前后的说明文字、
    以及 JSON 内部的尾随逗号。``prefer_keys`` 指定优先选择的顶层键（用于区分
    规划 JSON 与其它示例片段）。
    """
    cleaned = _strip_think(str(text or ""))
    candidates = list(_iter_json_values(cleaned))
    if not candidates:
        whole = _strip_code_fences(cleaned)
        if whole:
            try:
                value = json.loads(whole)
            except (json.JSONDecodeError, ValueError):
                value = None
            if isinstance(value, (dict, list)):
                return value
        return None
    if prefer_keys:
        for value, _start, _end in candidates:
            if isinstance(value, dict) and any(key in value for key in prefer_keys):
                return value
    for value, _start, _end in candidates:
        if isinstance(value, dict):
            return value
    first = candidates[0][0]
    return first if isinstance(first, (dict, list)) else None


def _call_provider(
    provider: Any,
    messages: list[dict[str, str]],
    *,
    on_reasoning: Callable[[Any], None] | None = None,
    overrides: dict[str, Any] | None = None,
    meta_out: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """调用 Provider，返回 ``(content, reasoning)``。

    优先使用流式接口 ``provider.stream_complete(messages, on_reasoning=...,
    overrides=...)``（返回带 ``.content`` / ``.reasoning`` 的结果对象）；否则退回
    简单的 ``provider.complete(messages) -> str``（兼容测试用 FakeProvider）。
    """
    from ..ai.providers import (
        ProviderError,
        format_content_filter_hint,
        is_content_filter_error,
    )

    if provider is None:
        raise ValueError("provider 不能为空")
    stream_complete = getattr(provider, "stream_complete", None)
    if callable(stream_complete):
        try:
            res = stream_complete(messages, on_reasoning=on_reasoning, overrides=overrides)
        except ProviderError as exc:
            if is_content_filter_error(exc):
                raise ProviderError(
                    f"{format_content_filter_hint()}（原始信息：{exc}）",
                    code="content_filter",
                ) from exc
            raise
        if meta_out is not None and res is not None:
            if isinstance(res, dict):
                finish_reason = res.get("finish_reason")
                usage = res.get("usage")
            else:
                finish_reason = getattr(res, "finish_reason", None)
                usage = getattr(res, "usage", None)
            if finish_reason:
                meta_out["finish_reason"] = str(finish_reason).strip()
            if isinstance(usage, dict):
                meta_out["usage"] = dict(usage)
        content = getattr(res, "content", None)
        reasoning = getattr(res, "reasoning", "") or ""
        if content is None and isinstance(res, dict):
            content = res.get("content")
            reasoning = res.get("reasoning", reasoning) or ""
        if content is None and isinstance(res, (tuple, list)) and len(res) >= 2:
            content, reasoning = res[0], res[1]
        if content is None and isinstance(res, str):
            content = res
        return str(content or ""), str(reasoning or "")
    complete = getattr(provider, "complete", None)
    if not callable(complete):
        raise TypeError("provider 需要提供 stream_complete 或 complete 方法")
    try:
        return str(complete(messages) or ""), ""
    except ProviderError as exc:
        if is_content_filter_error(exc):
            raise ProviderError(
                f"{format_content_filter_hint()}（原始信息：{exc}）",
                code="content_filter",
            ) from exc
        raise


# ---------------------------------------------------------------------------
# 未保存 WPS 文档：blocks / tables -> doc_data
# ---------------------------------------------------------------------------


def _block_get(block: Any, key: str, default: Any = None) -> Any:
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


def _empty_revisions() -> dict[str, int]:
    return {key: 0 for key in _REVISION_KEYS}


def _parse_table_param(table: Any, idx: int) -> tuple[int, dict[tuple[int, int], dict[str, Any]], str]:
    """把 tables 参数归一化成 (table_no, {(row, col): cell}, title)。"""
    table_no = idx
    title = ""
    rows_src: Any = None
    if isinstance(table, dict):
        cand = table.get("table_index", table.get("index"))
        if cand is None and table.get("id"):
            m = re.search(r"(\d+)", str(table.get("id")))
            if m:
                cand = int(m.group(1))
        try:
            if cand is not None and int(cand) >= 1:
                table_no = int(cand)
        except (TypeError, ValueError):
            pass
        title = str(table.get("title") or table.get("caption") or "")
        for key in ("data", "rows", "cells", "matrix"):
            if table.get(key) is not None:
                rows_src = table.get(key)
                break
    else:
        rows_src = table
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    if isinstance(rows_src, (list, tuple)):
        for r_idx, row in enumerate(rows_src, start=1):
            if isinstance(row, dict) and "cells" in row:
                try:
                    row_no = int(row.get("row") or r_idx)
                except (TypeError, ValueError):
                    row_no = r_idx
                for c_idx, cell in enumerate(row.get("cells") or [], start=1):
                    if isinstance(cell, dict):
                        cell_id = str(cell.get("cell_id") or cell.get("id") or "")
                        m = re.match(r"^T(\d+):R(\d+):C(\d+)$", cell_id)
                        try:
                            r = int(cell.get("row") or (m.group(2) if m else row_no))
                        except (TypeError, ValueError):
                            r = row_no
                        try:
                            c = int(
                                cell.get("cell_index")
                                or cell.get("col")
                                or cell.get("col_start")
                                or (m.group(3) if m else c_idx)
                            )
                        except (TypeError, ValueError):
                            c = c_idx
                        text_val = cell.get("text")
                        if text_val is None:
                            text_val = cell.get("content") or ""
                        cells[(r, c)] = {
                            "text": str(text_val),
                            "col_span": int(cell.get("col_span") or 1),
                            "v_merge": str(cell.get("v_merge") or ""),
                        }
                    else:
                        cells[(row_no, c_idx)] = {
                            "text": str(cell if cell is not None else ""),
                            "col_span": 1,
                            "v_merge": "",
                        }
            elif isinstance(row, (list, tuple)):
                for c_idx, cell in enumerate(row, start=1):
                    cells[(r_idx, c_idx)] = {
                        "text": str(cell if cell is not None else ""),
                        "col_span": 1,
                        "v_merge": "",
                    }
            else:
                cells[(r_idx, 1)] = {"text": str(row if row is not None else ""), "col_span": 1, "v_merge": ""}
    return table_no, cells, title


def _build_doc_data_from_blocks(
    blocks: list[dict[str, Any]] | None,
    tables: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把 WPS 实时文档块（未保存的文档）构造成与 .docx 提取结果兼容的 doc_data。

    - 普通段落按出现顺序编号 ``P001``、``P002``…；
    - 带 ``table_index`` / ``row`` / ``col``（1 基）的块或 ``T001:R1:C1`` 形式的块
      归入表格单元格，坐标 ID 为 ``T001:R1:C1``…；
    - ``tables`` 参数（WPS 表格数据）用于补齐未在 blocks 中出现的表格单元格；
    - ``footnotes`` 恒为空（实时块没有 Word 脚注区，审校时按纯文本豁免处理）；
    - 返回的 dict 含 ``blocks``、``paragraphs``、``tables``、``footnotes``、
      ``existing_comments``、``revisions``、``plain_text``、``markdown_view``、
      ``source_mode="live_blocks"``。
    """
    block_list = list(blocks or [])
    table_map: dict[int, dict[str, Any]] = {}

    for idx, table in enumerate(tables or []):
        ti, cells, title = _parse_table_param(table, idx + 1)
        info = table_map.setdefault(ti, {"cells": {}, "title": ""})
        if title and not info["title"]:
            info["title"] = title
        for key, cell in cells.items():
            info["cells"].setdefault(key, cell)

    paragraphs: list[dict[str, str]] = []
    paragraph_by_id: dict[str, dict[str, str]] = {}
    ordered: list[tuple[str, Any]] = []
    emitted_tables: set[int] = set()
    p_seq = 0

    for block in block_list:
        text = str(_block_get(block, "text", "") or "")
        kind = str(_block_get(block, "kind", "") or _block_get(block, "type", "") or "").strip().lower()
        bid = str(_block_get(block, "id", "") or _block_get(block, "block_id", "") or "")
        m = re.match(r"^T(\d+):R(\d+):C(\d+)$", bid)
        is_cell = m is not None
        ti = r = c = None
        if is_cell and m:
            ti, r, c = int(m.group(1)), int(m.group(2)), int(m.group(3))
        elif kind not in ("paragraph", "p", "text"):
            try:
                ti_raw = _block_get(block, "table_index", _block_get(block, "tableIndex", None))
                row_raw = _block_get(block, "row", None)
                col_raw = _block_get(block, "col", None)
                if col_raw is None:
                    col_raw = _block_get(block, "column", None)
                if ti_raw is not None and row_raw is not None and col_raw is not None:
                    ti, r, c = int(ti_raw), int(row_raw), int(col_raw)
                    is_cell = ti >= 1 and r >= 1 and c >= 1
            except (TypeError, ValueError):
                is_cell = False

        if is_cell and ti is not None and r is not None and c is not None:
            info = table_map.setdefault(int(ti), {"cells": {}, "title": ""})
            old = info["cells"].get((int(r), int(c)))
            if old is None:
                info["cells"][(int(r), int(c))] = {"text": text, "col_span": 1, "v_merge": ""}
            elif text or not old.get("text"):
                old["text"] = text
            if int(ti) not in emitted_tables:
                emitted_tables.add(int(ti))
                ordered.append(("t", int(ti)))
            continue

        p_seq += 1
        pid = f"P{p_seq:03d}"
        p_obj = {"id": pid, "text": text}
        paragraphs.append(p_obj)
        paragraph_by_id[pid] = p_obj
        ordered.append(("p", pid))

    for ti in sorted(table_map):
        if ti not in emitted_tables:
            emitted_tables.add(ti)
            ordered.append(("t", ti))

    tables_out: list[dict[str, Any]] = []
    table_by_no: dict[int, dict[str, Any]] = {}
    for ti in sorted(table_map):
        info = table_map[ti]
        cells = info["cells"]
        if not cells:
            cells = {(1, 1): {"text": "", "col_span": 1, "v_merge": ""}}
        max_row = max(r for r, _ in cells)
        max_col = max(
            c + max(1, int(cell.get("col_span") or 1)) - 1 for (_r, c), cell in cells.items()
        )
        rows_out: list[dict[str, Any]] = []
        for r in range(1, max_row + 1):
            row_cells: list[dict[str, Any]] = []
            for c in range(1, max_col + 1):
                cell = cells.get((r, c), {"text": "", "col_span": 1, "v_merge": ""})
                cid = f"T{ti:03d}:R{r}:C{c}"
                row_cells.append(
                    {
                        "cell_id": cid,
                        "id": cid,
                        "row": r,
                        "cell_index": c,
                        "col": c,
                        "col_start": c,
                        "col_span": int(cell.get("col_span") or 1),
                        "v_merge": str(cell.get("v_merge") or ""),
                        "text": str(cell.get("text") or ""),
                    }
                )
            rows_out.append({"row": r, "cells": row_cells})
        flat_cells = [
            {"id": cell["cell_id"], "row": cell["row"], "col": cell["col"], "text": cell["text"]}
            for row in rows_out
            for cell in row["cells"]
        ]
        table_obj: dict[str, Any] = {
            "id": f"T{ti:03d}",
            "table_index": ti,
            "title": info.get("title") or "",
            "row_count": max_row,
            "column_count": max_col,
            "grid_cols": max_col,
            "rows": rows_out,
            "cells": flat_cells,
            "data": [[cell["text"] for cell in row["cells"]] for row in rows_out],
            "revisions": _empty_revisions(),
        }
        tables_out.append(table_obj)
        table_by_no[ti] = table_obj

    blocks_out: list[dict[str, Any]] = []
    plain_lines: list[str] = []
    md_lines: list[str] = [
        "# 稿件全文（WPS 实时文档块，当前可见文本；未附 Word 脚注）",
        "",
    ]
    for kind, ref in ordered:
        if kind == "p":
            p = paragraph_by_id[str(ref)]
            blocks_out.append({"type": "paragraph", "id": p["id"], "text": p["text"]})
            plain_lines.append(p["text"])
            md_lines.append(f"[{p['id']}] {p['text']}")
        else:
            table_obj = table_by_no[int(ref)]
            blocks_out.append({"type": "table", **table_obj})
            for row in table_obj["rows"]:
                cell_texts = [cell["text"] for cell in row["cells"]]
                if any(cell_texts):
                    plain_lines.append("\t".join(cell_texts))
            md_lines.append(
                f"--- [{table_obj['id']}]（rows={table_obj['row_count']}, cols={table_obj['grid_cols']}）---"
            )
            for row in table_obj["rows"]:
                parts: list[str] = []
                for cell in row["cells"]:
                    tags: list[str] = []
                    if cell["col_span"] > 1:
                        tags.append(f"colspan={cell['col_span']}")
                    if cell["v_merge"] == "continue":
                        tags.append("^vMerge")
                    prefix = f"[{','.join(tags)}] " if tags else ""
                    value = cell["text"] if cell["text"] else "<空>"
                    parts.append(f"[{cell['cell_id']}] {prefix}{value}")
                md_lines.append(" | ".join(parts))
            md_lines.append(f"--- [/{table_obj['id']}] ---")

    markdown_view = "\n".join(md_lines).strip() + "\n"
    return {
        "source_file": "",
        "source_mode": "live_blocks",
        "view_mode": "live_blocks",
        "revisions": _empty_revisions(),
        "revision_summary": _empty_revisions(),
        "paragraph_count": len(paragraphs),
        "table_count": len(tables_out),
        "footnote_count": 0,
        "existing_comment_count": 0,
        "blocks": blocks_out,
        "paragraphs": paragraphs,
        "tables": tables_out,
        "footnotes": [],
        "existing_comments": [],
        "plain_text": "\n".join(line for line in plain_lines if line != ""),
        "markdown_view": markdown_view,
    }


# ---------------------------------------------------------------------------
# .docx 提取结果归一化 / 通用渲染 / 全文检索降级实现
# ---------------------------------------------------------------------------


def _render_doc_markdown(doc_data: dict[str, Any]) -> str:
    """在提取结果缺少 markdown_view 时，按段落/表格 ID 渲染可读全文。"""
    lines = ["# 稿件全文（接受修订后的最终文本）", ""]
    blocks = doc_data.get("blocks") or []
    paragraphs = doc_data.get("paragraphs") or []
    tables = doc_data.get("tables") or []
    if blocks:
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "paragraph" or (btype is None and "text" in blk and "rows" not in blk):
                lines.append(f"[{blk.get('id', '')}] {blk.get('text', '')}")
            elif btype == "table" or "rows" in blk:
                _render_table_lines(blk, lines)
    else:
        for p in paragraphs:
            lines.append(f"[{p.get('id', '')}] {p.get('text', '')}")
        for table in tables:
            _render_table_lines(table, lines)
    footnotes = doc_data.get("footnotes") or []
    if footnotes:
        lines.append("")
        lines.append("=== 脚注 ===")
        for fn in footnotes:
            lines.append(f"[{fn.get('id', '')}] {fn.get('text', '')}")
    return "\n".join(lines).strip() + "\n"


def _render_table_lines(table: dict[str, Any], lines: list[str]) -> None:
    tid = table.get("id") or f"T{int(table.get('table_index') or 0):03d}"
    rows_src = table.get("rows") or []
    lines.append(f"--- [{tid}]（rows={table.get('row_count', len(rows_src))}, cols={table.get('grid_cols', '')}）---")
    for r_idx, row in enumerate(rows_src, start=1):
        if isinstance(row, dict) and "cells" in row:
            r_no = row.get("row", r_idx)
            cells = row.get("cells") or []
        else:
            r_no = r_idx
            cells = row if isinstance(row, (list, tuple)) else [row]
        parts = []
        for c_idx, cell in enumerate(cells, start=1):
            if isinstance(cell, dict):
                cid = cell.get("cell_id") or cell.get("id") or f"{tid}:R{r_no}:C{c_idx}"
                value = str(cell.get("text") or "")
            else:
                cid = f"{tid}:R{r_no}:C{c_idx}"
                value = str(cell if cell is not None else "")
            parts.append(f"[{cid}] {value if value else '<空>'}")
        lines.append(" | ".join(parts))
    lines.append(f"--- [/{tid}] ---")


def _plain_text_from_doc(doc_data: dict[str, Any]) -> str:
    lines: list[str] = []
    for p in doc_data.get("paragraphs") or []:
        if isinstance(p, dict):
            text = str(p.get("text") or "")
            if text:
                lines.append(text)
    for table in doc_data.get("tables") or []:
        if not isinstance(table, dict):
            continue
        for row in table.get("rows") or []:
            cells = row.get("cells") if isinstance(row, dict) else row
            if not isinstance(cells, (list, tuple)):
                continue
            texts = [
                str(cell.get("text") or "") if isinstance(cell, dict) else str(cell or "")
                for cell in cells
            ]
            if any(texts):
                lines.append("\t".join(texts))
    for fn in doc_data.get("footnotes") or []:
        if isinstance(fn, dict) and fn.get("text"):
            lines.append(str(fn.get("text")))
    return "\n".join(lines)


def _normalize_docx_doc_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError("extract_accepted_docx 必须返回 dict")
    out = dict(data)
    out.setdefault("blocks", [])
    out.setdefault("paragraphs", [])
    out.setdefault("tables", [])
    out.setdefault("footnotes", [])
    out.setdefault("existing_comments", [])
    revisions = out.get("revisions")
    if not isinstance(revisions, dict):
        summary = out.get("revision_summary")
        revisions = summary if isinstance(summary, dict) else {}
    out["revisions"] = dict(revisions)
    out.setdefault("revision_summary", dict(out["revisions"]))
    if not out.get("paragraphs"):
        derived = [
            {"id": str(b.get("id")), "text": str(b.get("text") or "")}
            for b in (out.get("blocks") or [])
            if isinstance(b, dict) and b.get("type") == "paragraph" and b.get("id")
        ]
        out["paragraphs"] = derived
    if not out.get("tables"):
        out["tables"] = [
            b for b in (out.get("blocks") or []) if isinstance(b, dict) and b.get("type") == "table"
        ]
    if not str(out.get("plain_text") or "").strip():
        out["plain_text"] = _plain_text_from_doc(out)
    if not str(out.get("markdown_view") or "").strip():
        out["markdown_view"] = _render_doc_markdown(out)
    out["source_mode"] = "docx_accepted"
    return out


def _fallback_search_accepted(doc_data: dict[str, Any], queries: list[str]) -> dict[str, Any]:
    """与 ``zhproof.docx_accepted.search_accepted_text`` 返回结构一致的本地全文检索。

    返回 ``{查询词: {"count": 命中总次数, "matches": [{"location", "snippet"}]}}``；
    忽略大小写与全部空白，覆盖正文段落、表格单元格与脚注。
    """
    corpus: list[tuple[str, str]] = []
    for p in doc_data.get("paragraphs") or []:
        if isinstance(p, dict) and p.get("text"):
            corpus.append((str(p.get("id") or p.get("block_id") or ""), str(p.get("text") or "")))
    for table in doc_data.get("tables") or []:
        if not isinstance(table, dict):
            continue
        tid = str(table.get("id") or "")
        flat = table.get("cells")
        if isinstance(flat, (list, tuple)):
            for cell in flat:
                if isinstance(cell, dict) and cell.get("text"):
                    cid = str(cell.get("id") or cell.get("cell_id") or "")
                    corpus.append((cid, str(cell.get("text") or "")))
            continue
        for r_idx, row in enumerate(table.get("rows") or [], start=1):
            cells = row.get("cells") if isinstance(row, dict) else row
            if not isinstance(cells, (list, tuple)):
                continue
            r_no = row.get("row", r_idx) if isinstance(row, dict) else r_idx
            for c_idx, cell in enumerate(cells, start=1):
                if isinstance(cell, dict):
                    cid = str(cell.get("cell_id") or cell.get("id") or f"{tid}:R{r_no}:C{c_idx}")
                    text = str(cell.get("text") or "")
                else:
                    cid = f"{tid}:R{r_no}:C{c_idx}"
                    text = str(cell or "")
                if text:
                    corpus.append((cid, text))
    for fn in doc_data.get("footnotes") or []:
        if isinstance(fn, dict) and fn.get("text"):
            corpus.append((str(fn.get("id") or ""), str(fn.get("text") or "")))

    def _fold(text: str) -> str:
        return "".join(ch.casefold() for ch in text if not ch.isspace())

    normalized = [(location, text, _fold(text)) for location, text in corpus]
    results: dict[str, Any] = {}
    for term in queries:
        q = str(term).strip()
        if not q:
            continue
        norm_q = _fold(q)
        if not norm_q:
            continue
        total = 0
        matches: list[dict[str, str]] = []
        for location, text, norm_text in normalized:
            cnt = 0
            cursor = 0
            while True:
                pos = norm_text.find(norm_q, cursor)
                if pos == -1:
                    break
                cnt += 1
                cursor = pos + len(norm_q)
            if cnt:
                total += cnt
                matches.append({"location": location, "snippet": text[:160]})
        results[q] = {"count": total, "matches": matches}
    return results


def _search_gate(
    doc_data: dict[str, Any], queries: list[str], warnings: list[str]
) -> dict[str, Any]:
    """优先使用 zhproof.docx_accepted.search_accepted_text，失败时降级为内置检索。"""
    search_fn = None
    try:
        module = importlib.import_module("..docx_accepted", package=__package__ or "zhproof.review")
        search_fn = getattr(module, "search_accepted_text", None)
    except Exception:
        search_fn = None
    if callable(search_fn):
        try:
            result = search_fn(doc_data, list(queries))
            if isinstance(result, dict):
                return result
            warnings.append("search_accepted_text 返回格式异常，已使用内置全文检索降级。")
        except Exception as exc:  # noqa: BLE001 - 检索门禁必须有降级实现
            warnings.append(f"search_accepted_text 执行失败，已使用内置全文检索降级：{exc}")
    return _fallback_search_accepted(doc_data, queries)


# ---------------------------------------------------------------------------
# 查询词归一化
# ---------------------------------------------------------------------------


def _normalize_queries(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts: list[Any] = re.split(r"[,，;；\n]+", value)
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if isinstance(part, dict):
            part = part.get("query") or part.get("term") or part.get("keyword") or ""
        q = str(part or "").strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out

# ---------------------------------------------------------------------------
# 文档覆盖范围
# ---------------------------------------------------------------------------


def compute_source_sha256(plain_text: str) -> str:
    """计算纯文本的 SHA-256（小写十六进制），用于标识本次审校的源文本。"""
    return hashlib.sha256(str(plain_text or "").encode("utf-8")).hexdigest()


def build_document_coverage(doc_data: dict[str, Any], *, source_mode: str) -> dict[str, Any]:
    """汇总本次审校实际覆盖的文本范围与未覆盖边界。"""
    plain_text = str(doc_data.get("plain_text") or _plain_text_from_doc(doc_data))
    source_sha256 = compute_source_sha256(plain_text)
    paragraphs = doc_data.get("paragraphs") or []
    tables = doc_data.get("tables") or []
    footnotes = doc_data.get("footnotes") or []
    paragraph_count = len(paragraphs)
    table_count = len(tables)
    footnote_count = len(footnotes)
    char_count = len(plain_text)

    revisions = doc_data.get("revisions")
    if not isinstance(revisions, dict):
        revisions = {}
    if "has_revisions" in revisions:
        has_revisions = bool(revisions.get("has_revisions"))
    else:
        has_revisions = (
            sum(
                int(revisions.get(key) or 0)
                for key in ("ins_count", "del_count", "move_to_count", "move_from_count")
            )
            > 0
        )

    assessed_scope = (
        f"已审读 {paragraph_count} 个正文段落、{table_count} 张表格、{footnote_count} 条脚注"
        f"（共 {char_count} 字符）"
    )
    unassessed_boundaries = [
        "未联网核验外部参考文献真实性、DOI 与引文原文内容",
        "未附原始数据集，无法独立重跑全部实验或回归模型",
        "未 OCR 识别嵌入图片、流程图或截图公式内部文字",
    ]
    if source_mode == "live_blocks":
        unassessed_boundaries.append("WPS 实时文档块模式未提取 Word 脚注区")

    return {
        "source_sha256": source_sha256,
        "source_mode": source_mode,
        "paragraph_count": paragraph_count,
        "table_count": table_count,
        "footnote_count": footnote_count,
        "char_count": char_count,
        "has_revisions": has_revisions,
        "assessed_scope": assessed_scope,
        "unassessed_boundaries": unassessed_boundaries,
    }


# ---------------------------------------------------------------------------
# 确定性一致性预检（领域无关、低误报）
# ---------------------------------------------------------------------------

_TABLE_REF_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![0-9A-Za-z])表\s*([1-9]\d*)(?![.\-－—]\d)(?!\d)"),
    re.compile(r"(?<![0-9A-Za-z])Table\s+([1-9]\d*)(?![.\-]\d)(?!\d)", re.IGNORECASE),
)

_FIGURE_REF_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![0-9A-Za-z])图\s*([1-9]\d*)(?![.\-－—]\d)(?!\d)"),
    re.compile(
        r"(?<![0-9A-Za-z])(?:Figure|Fig\.)\s+([1-9]\d*)(?![.\-]\d)(?!\d)",
        re.IGNORECASE,
    ),
)

_ACRONYM_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{3,7}(?![A-Za-z0-9])")

_ACRONYM_EXCLUDES: frozenset[str] = frozenset(
    {
        "PDF",
        "DOC",
        "DOCX",
        "TXT",
        "CSV",
        "JSON",
        "XML",
        "HTML",
        "CSS",
        "HTTP",
        "HTTPS",
        "URL",
        "URI",
        "API",
        "SQL",
        "CPU",
        "GPU",
        "RAM",
        "ROM",
        "USB",
        "ISO",
        "DOI",
        "ISSN",
        "ISBN",
        "SPSS",
        "SAS",
        "WPS",
        "PNG",
        "JPG",
        "JPEG",
        "SVG",
        "RGB",
        "CMYK",
        "USA",
        "WHO",
        "GDP",
        "BMI",
        "ANOVA",
        "UTF",
        "ASCII",
    }
)


def _iter_plain_texts(items: Any) -> list[str]:
    """兼容 dict 与纯字符串的文本条目列表。"""
    texts: list[str] = []
    if not isinstance(items, (list, tuple)):
        return texts
    for item in items:
        if isinstance(item, dict):
            text = str(item.get("text") or "")
        else:
            text = str(item or "")
        if text:
            texts.append(text)
    return texts


def _reference_texts(doc_data: dict[str, Any]) -> list[str]:
    """供表号/图号引用核验使用的正文、脚注与表题文本（不含表格单元格内容）。"""
    texts = _iter_plain_texts(doc_data.get("paragraphs")) + _iter_plain_texts(
        doc_data.get("footnotes")
    )
    for table in doc_data.get("tables") or []:
        if not isinstance(table, dict):
            continue
        title = str(table.get("title") or table.get("caption") or "")
        if title:
            texts.append(title)
    return texts


def _iter_table_cells(table: dict[str, Any], tid_hint: str = "") -> list[tuple[str, str]]:
    """产出表格的 ``(cell_id, text)``，优先使用扁平 ``cells``，否则展开 ``rows``。"""
    tid = str(table.get("id") or tid_hint or "").strip().upper()
    if not tid:
        tid = "T000"
    out: list[tuple[str, str]] = []
    flat = table.get("cells")
    if isinstance(flat, (list, tuple)) and flat:
        for cell in flat:
            if isinstance(cell, dict):
                cid = str(cell.get("id") or cell.get("cell_id") or "").strip().upper()
                if not cid:
                    r_no = cell.get("row")
                    c_no = (
                        cell.get("col")
                        if cell.get("col") is not None
                        else cell.get("col_start", cell.get("cell_index"))
                    )
                    if r_no is not None and c_no is not None:
                        cid = f"{tid}:R{r_no}:C{c_no}".upper()
                out.append((cid, str(cell.get("text") or "")))
            elif cell is not None:
                out.append(("", str(cell)))
        return out
    for r_idx, row in enumerate(table.get("rows") or [], start=1):
        if isinstance(row, dict):
            cells = row.get("cells") or []
            r_no = row.get("row") if row.get("row") is not None else r_idx
        elif isinstance(row, (list, tuple)):
            cells = row
            r_no = r_idx
        else:
            cells = [row]
            r_no = r_idx
        if not isinstance(cells, (list, tuple)):
            continue
        for c_idx, cell in enumerate(cells, start=1):
            if isinstance(cell, dict):
                cid = str(cell.get("id") or cell.get("cell_id") or "").strip().upper()
                text = str(cell.get("text") or "")
                if not cid:
                    c_no = (
                        cell.get("col")
                        if cell.get("col") is not None
                        else cell.get("col_start", cell.get("cell_index", c_idx))
                    )
                    cid = f"{tid}:R{r_no}:C{c_no}".upper()
                out.append((cid, text))
            else:
                out.append((f"{tid}:R{r_no}:C{c_idx}".upper(), str(cell or "")))
    return out


def _collect_text_units(doc_data: dict[str, Any]) -> list[tuple[str, str]]:
    """按文档顺序收集 ``(location, text)``（段落与表格单元格），并去重同一 location。"""
    units: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(loc: Any, text: Any) -> None:
        location = str(loc or "").strip()
        value = str(text or "")
        if not value:
            return
        if location:
            key = location.upper()
            if key in seen:
                return
            seen.add(key)
        units.append((location, value))

    blocks = doc_data.get("blocks") or []
    if isinstance(blocks, (list, tuple)):
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            btype = str(blk.get("type") or blk.get("kind") or "").strip().lower()
            is_table = btype == "table" or (
                btype not in ("paragraph", "p", "text")
                and ("rows" in blk or "cells" in blk)
            )
            if is_table:
                tid = str(blk.get("id") or "")
                if not tid:
                    ti = blk.get("table_index")
                    tid = f"T{int(ti):03d}" if isinstance(ti, int) else ""
                for cid, text in _iter_table_cells(blk, tid):
                    add(cid, text)
            else:
                add(blk.get("id"), blk.get("text"))

    p_seq = 0
    for p in doc_data.get("paragraphs") or []:
        p_seq += 1
        if isinstance(p, dict):
            add(p.get("id") or p.get("block_id") or f"P{p_seq:03d}", p.get("text"))
        elif isinstance(p, str):
            add(f"P{p_seq:03d}", p)

    for t_idx, table in enumerate(doc_data.get("tables") or [], start=1):
        if not isinstance(table, dict):
            continue
        tid = str(table.get("id") or f"T{t_idx:03d}")
        for cid, text in _iter_table_cells(table, tid):
            add(cid, text)

    return units


def _missing_sequence(numbers: list[int]) -> list[int]:
    if not numbers:
        return []
    present = set(numbers)
    return [n for n in range(1, max(numbers) + 1) if n not in present]


def _numbers_detail(numbers: list[int], prefix: str) -> str:
    return "、".join(f"{prefix}{n}" for n in numbers)


def _check_table_refs(doc_data: dict[str, Any]) -> dict[str, Any]:
    numbers: set[int] = set()
    for text in _reference_texts(doc_data):
        for pattern in _TABLE_REF_PATTERNS:
            for match in pattern.finditer(text):
                try:
                    numbers.add(int(match.group(1)))
                except (TypeError, ValueError):
                    continue
    referenced_numbers = sorted(numbers)
    extracted_table_count = len(doc_data.get("tables") or [])
    missing_sequence_numbers = _missing_sequence(referenced_numbers)
    out_of_range_numbers = [n for n in referenced_numbers if n > extracted_table_count]
    has_issue = bool(missing_sequence_numbers or out_of_range_numbers)

    if not referenced_numbers:
        detail = f"正文未检测到简单表号引用（提取到 {extracted_table_count} 张表）"
    elif has_issue:
        parts: list[str] = []
        if missing_sequence_numbers:
            parts.append(
                "表号引用缺号：" + _numbers_detail(missing_sequence_numbers, "表")
            )
        if out_of_range_numbers:
            parts.append(
                f"引用表号超出提取表格数量（{extracted_table_count} 张）："
                + _numbers_detail(out_of_range_numbers, "表")
            )
        detail = "；".join(parts)
    else:
        detail = "引用的表号连续且均在提取表格数量范围内"

    return {
        "kind": "table_refs",
        "status": "WARNING" if has_issue else "OK",
        "label": "表格编号引用核验",
        "detail": detail,
        "referenced_numbers": referenced_numbers,
        "extracted_table_count": extracted_table_count,
        "missing_sequence_numbers": missing_sequence_numbers,
        "out_of_range_numbers": out_of_range_numbers,
    }


def _check_figure_refs(doc_data: dict[str, Any]) -> dict[str, Any]:
    numbers: set[int] = set()
    for text in _reference_texts(doc_data):
        for pattern in _FIGURE_REF_PATTERNS:
            for match in pattern.finditer(text):
                try:
                    numbers.add(int(match.group(1)))
                except (TypeError, ValueError):
                    continue
    referenced_numbers = sorted(numbers)
    missing_sequence_numbers = _missing_sequence(referenced_numbers)

    if not referenced_numbers:
        detail = "正文未检测到简单图号引用"
    elif missing_sequence_numbers:
        detail = (
            f"已引用图 {_numbers_detail(referenced_numbers, '图')}，"
            f"缺少图 {_numbers_detail(missing_sequence_numbers, '图')}"
        )
    else:
        detail = f"已检测到图号引用 {_numbers_detail(referenced_numbers, '图')}，编号连续"

    return {
        "kind": "figure_refs",
        "status": "WARNING" if missing_sequence_numbers else "OK",
        "label": "图编号连续性核验",
        "detail": detail,
        "referenced_numbers": referenced_numbers,
        "missing_sequence_numbers": missing_sequence_numbers,
    }


def _has_parenthetical_definition(acronym: str, haystack: str) -> bool:
    acr = re.escape(acronym)
    patterns = (
        rf"\(\s*{acr}\s*\)",
        rf"（\s*{acr}\s*）",
        rf"(?<![A-Za-z0-9]){acr}\s*[（(]",
    )
    return any(re.search(pattern, haystack) for pattern in patterns)


def _check_acronym_defs(doc_data: dict[str, Any]) -> dict[str, Any]:
    units = _collect_text_units(doc_data)
    counts: dict[str, int] = {}
    first_location: dict[str, str] = {}
    order: list[str] = []
    for location, text in units:
        for match in _ACRONYM_RE.finditer(text):
            acronym = match.group(0)
            if acronym in _ACRONYM_EXCLUDES:
                continue
            if acronym not in counts:
                counts[acronym] = 0
                first_location[acronym] = location
                order.append(acronym)
            counts[acronym] += 1

    index = {acr: i for i, acr in enumerate(order)}
    candidates = [acr for acr in order if counts[acr] >= 2]
    candidates.sort(key=lambda acr: (-counts[acr], index[acr]))
    candidates = candidates[:15]

    plain_text = str(doc_data.get("plain_text") or "")
    haystack = "\n".join([plain_text] + [text for _loc, text in units])

    items: list[dict[str, Any]] = []
    for acronym in candidates:
        items.append(
            {
                "acronym": acronym,
                "count": counts[acronym],
                "first_location": first_location.get(acronym, ""),
                "has_parenthetical_definition": _has_parenthetical_definition(
                    acronym, haystack
                ),
            }
        )

    undefined = [it["acronym"] for it in items if not it["has_parenthetical_definition"]]
    if not items:
        detail = "未检测到重复出现（≥2 次）的待核缩略语"
    elif undefined:
        detail = "以下缩略语未见括号定义：" + "、".join(undefined)
    else:
        detail = "重复出现的缩略语均检见括号定义"

    return {
        "kind": "acronym_defs",
        "status": "INFO" if undefined else "OK",
        "label": "缩略语首次定义核验",
        "detail": detail,
        "items": items,
    }


def run_document_consistency_checks(doc_data: dict[str, Any]) -> list[dict[str, Any]]:
    """运行领域无关的确定性一致性预检，返回 ``[table_refs, figure_refs, acronym_defs]``。"""
    return [
        _check_table_refs(doc_data),
        _check_figure_refs(doc_data),
        _check_acronym_defs(doc_data),
    ]


# ---------------------------------------------------------------------------
# 批注锚定与去重
# ---------------------------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s+")


def _norm_no_space(value: Any) -> str:
    return _WHITESPACE_RE.sub("", str(value or ""))


def _text_contains(haystack: Any, needle: Any) -> bool:
    """先做精确子串匹配，再忽略全部空白做兜底匹配。"""
    hay = str(haystack or "")
    pin = str(needle or "")
    if not pin:
        return False
    if pin in hay:
        return True
    compact_pin = _norm_no_space(pin)
    if not compact_pin:
        return False
    return compact_pin in _norm_no_space(hay)


def assess_comment_anchors(
    comments: list[dict[str, Any]],
    doc_data: dict[str, Any],
    *,
    review_mode: str = "general",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """为批注计算指纹、去重并标注锚定状态，同时返回技术门禁统计。"""
    # 段落映射：P### -> 文本
    para_map: dict[str, str] = {}
    all_texts: list[str] = []
    for idx, p in enumerate(doc_data.get("paragraphs") or [], start=1):
        if isinstance(p, dict):
            pid = str(p.get("id") or p.get("block_id") or f"P{idx:03d}").strip().upper()
            text = str(p.get("text") or "")
        else:
            pid = f"P{idx:03d}"
            text = str(p or "")
        if pid:
            para_map[pid] = text
        if text:
            all_texts.append(text)

    # 表格/单元格映射：T### -> 文本；T###:R#:C# -> 文本
    cell_map: dict[str, str] = {}
    table_map: dict[str, str] = {}
    for t_idx, table in enumerate(doc_data.get("tables") or [], start=1):
        if not isinstance(table, dict):
            continue
        tid = str(table.get("id") or f"T{t_idx:03d}").strip().upper()
        table_texts: list[str] = []

        flat = table.get("cells")
        if isinstance(flat, (list, tuple)):
            for cell in flat:
                if isinstance(cell, dict):
                    cid = str(cell.get("id") or cell.get("cell_id") or "").strip().upper()
                    text = str(cell.get("text") or "")
                else:
                    cid = ""
                    text = str(cell or "")
                if cid:
                    cell_map[cid] = text
                if text:
                    table_texts.append(text)

        for r_idx, row in enumerate(table.get("rows") or [], start=1):
            if isinstance(row, dict):
                cells = row.get("cells") or []
                r_no = row.get("row") if row.get("row") is not None else r_idx
            elif isinstance(row, (list, tuple)):
                cells = row
                r_no = r_idx
            else:
                cells = [row]
                r_no = r_idx
            if not isinstance(cells, (list, tuple)):
                continue
            for c_idx, cell in enumerate(cells, start=1):
                if isinstance(cell, dict):
                    cid = str(cell.get("id") or cell.get("cell_id") or "").strip().upper()
                    text = str(cell.get("text") or "")
                    if not cid:
                        c_no = (
                            cell.get("col")
                            if cell.get("col") is not None
                            else cell.get("col_start", cell.get("cell_index", c_idx))
                        )
                        cid = f"{tid}:R{r_no}:C{c_no}".upper()
                else:
                    cid = f"{tid}:R{r_no}:C{c_idx}".upper()
                    text = str(cell or "")
                if cid and cid not in cell_map:
                    cell_map[cid] = text
                elif cid and not cell_map.get(cid) and text:
                    cell_map[cid] = text
                if text:
                    table_texts.append(text)

        table_map[tid] = "\n".join(table_texts)
        all_texts.extend(table_texts)

    deduped: list[dict[str, Any]] = []
    seen_fingerprints: set[str] = set()
    duplicates_removed = 0
    counts = {"exact": 0, "target": 0, "global": 0, "fallback": 0}

    for item in comments or []:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        category = str(item.get("category") or "").strip()
        target_id = str(item.get("target_id") or "").strip().upper()
        anchor_text = str(item.get("anchor_text") or "").strip()
        comment = str(item.get("comment") or "").strip()

        norm_anchor = _norm_no_space(anchor_text)
        norm_comment = _norm_no_space(comment)
        fingerprint = hashlib.sha256(
            f"{review_mode}|{category}|{target_id}|{norm_anchor}|{norm_comment}".encode("utf-8")
        ).hexdigest()[:12]
        if fingerprint in seen_fingerprints:
            duplicates_removed += 1
            continue
        seen_fingerprints.add(fingerprint)

        candidate: str | None = None
        if target_id:
            for mapping in (para_map, cell_map, table_map):
                if target_id in mapping:
                    candidate = mapping[target_id]
                    break
        if candidate is not None and anchor_text and _text_contains(candidate, anchor_text):
            anchor_status = "exact"
        elif candidate is not None:
            anchor_status = "target"
        elif anchor_text and any(_text_contains(text, anchor_text) for text in all_texts):
            anchor_status = "global"
        else:
            anchor_status = "fallback"

        counts[anchor_status] += 1
        entry["target_id"] = target_id
        entry["anchor_status"] = anchor_status
        entry["fingerprint"] = fingerprint
        deduped.append(entry)

    technical_gate = {
        "ok": True,
        "total": len(deduped),
        "anchored_exact": counts["exact"],
        "anchored_target": counts["target"],
        "anchored_global": counts["global"],
        "unanchored_fallback": counts["fallback"],
        "duplicates_removed": duplicates_removed,
    }
    return deduped, technical_gate
