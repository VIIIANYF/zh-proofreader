"""向 .docx 副本写入原生 Word 批注（OOXML comments）。

核心约束：

1. 默认输出 ``<stem>_批注版.docx``；拒绝覆盖原稿，除非显式
   ``force_overwrite=True``。
2. 保留原稿全部 Track Changes（``<w:ins>`` / ``<w:del>``）与既有批注；
   新增批注 id 从现有最大 id 递增（由 python-docx comments API 保证）。
3. 锚点 run 位于 ``<w:ins>`` / ``<w:moveTo>`` / ``<w:hyperlink>`` 等容器内时，
   把 ``commentRangeStart`` / ``commentRangeEnd`` / ``commentReference``
   提升到直接所属 ``<w:p>`` 子级，避免 Word/WPS 报 XML 损坏。
4. 四级锚定回退：精确 target_id + anchor_text → 目标整段/单元格 → 全局检索 →
   首段兜底（批注正文补 ``[位置：…]``），保证不丢批注。
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from .docx_accepted import (
    _iter_cell_paragraphs,
    _iter_table_grid_cells,
    iter_body_blocks,
    iter_visible_runs,
    open_docx_document,
)

__all__ = ["add_comments_to_docx"]

_DEFAULT_AUTHOR = "审稿专家"
_DEFAULT_INITIALS = "审"
_STATUS_EXACT = "anchored_exact"
_STATUS_TARGET = "anchored_target_para"
_STATUS_GLOBAL = "anchored_global_search"
_STATUS_FALLBACK = "fallback_title"


# ---------------------------------------------------------------------------
# 索引与锚点匹配
# ---------------------------------------------------------------------------

def _build_index(doc) -> dict[str, Any]:
    """建立 P###、T###、T###:R#:C# 到 XML 段落列表的索引。

    单元格编号以网格起始列为主（与 ``extract_accepted_docx`` 的 ``cells`` 一致），
    同时保留旧的「物理单元格序号」编号作为别名，历史批注目标仍可定位。
    """
    para_map: dict[str, Any] = {}
    table_cells_map: dict[str, list[Any]] = {}
    table_all_paras: dict[str, list[Any]] = {}
    ordered_paras: list[tuple[str, Any]] = []

    for kind, block_id, el, _res in iter_body_blocks(doc):
        if kind == "p":
            para_map[block_id] = el
            ordered_paras.append((block_id, el))
            continue

        t_paras: list[Any] = []
        row_counters: dict[int, int] = {}
        pending_aliases: list[tuple[str, list[Any]]] = []
        for r_idx, col_start, tc_el, span in _iter_table_grid_cells(el):
            logical_id = f"{block_id}:R{r_idx}:C{col_start}"
            c_paras = _iter_cell_paragraphs(tc_el)
            table_cells_map.setdefault(logical_id, []).extend(c_paras)

            physical_idx = row_counters.get(r_idx, 0) + 1
            row_counters[r_idx] = physical_idx
            physical_id = f"{block_id}:R{r_idx}:C{physical_idx}"
            if physical_id != logical_id:
                # 旧版按 <w:tc> 物理序号编号的目标，兼容映射。
                table_cells_map[physical_id] = c_paras

            for offset in range(1, span):
                pending_aliases.append(
                    (f"{block_id}:R{r_idx}:C{col_start + offset}", c_paras)
                )

            t_paras.extend(c_paras)
            for cp in c_paras:
                ordered_paras.append((logical_id, cp))

        for alias_id, alias_paras in pending_aliases:
            table_cells_map.setdefault(alias_id, alias_paras)

        table_all_paras[block_id] = t_paras

    return {
        "para_map": para_map,
        "table_cells_map": table_cells_map,
        "table_all_paras": table_all_paras,
        "ordered_paras": ordered_paras,
    }


def _find_runs_for_anchor(p_el, anchor_text: str):
    """在单个段落的接受修订可见 runs 中匹配 anchor_text，返回 (first_r, last_r)。"""
    runs = iter_visible_runs(p_el)
    non_empty_runs = [(r, t) for r, t in runs if t]
    if not non_empty_runs:
        return None
    if not anchor_text:
        return (non_empty_runs[0][0], non_empty_runs[-1][0])

    full_text = "".join(t for _r, t in non_empty_runs)
    idx = full_text.find(anchor_text)
    if idx != -1:
        return _span_to_runs(non_empty_runs, idx, idx + len(anchor_text))

    # 空白归一化匹配（忽略空白差异）
    norm_anchor = re.sub(r"\s+", "", anchor_text)
    if not norm_anchor:
        return (non_empty_runs[0][0], non_empty_runs[-1][0])

    char_runs: list[tuple[Any, str]] = []
    for r, t in non_empty_runs:
        for ch in t:
            if not ch.isspace():
                char_runs.append((r, ch))
    norm_full = "".join(ch for _r, ch in char_runs)
    n_idx = norm_full.find(norm_anchor)
    if n_idx != -1:
        first_r = char_runs[n_idx][0]
        last_r = char_runs[n_idx + len(norm_anchor) - 1][0]
        return (first_r, last_r)

    return None


def _span_to_runs(runs: list[tuple[Any, str]], start: int, end: int):
    """根据字符起止位置返回覆盖该范围的 (first_r, last_r)。"""
    cursor = 0
    first_r = None
    last_r = None
    for r, t in runs:
        r_start = cursor
        r_end = cursor + len(t)
        if r_end > start and r_start < end:
            if first_r is None:
                first_r = r
            last_r = r
        cursor = r_end
    if first_r is None:
        return (runs[0][0], runs[-1][0])
    return (first_r, last_r)


def _lift_to_paragraph_child(p_el, r_el):
    """沿父链向上找到直接属于 p_el 的子节点（如 r_el 本身或包裹它的 w:ins）。"""
    cur = r_el
    while cur is not None and cur.getparent() is not p_el:
        cur = cur.getparent()
    return cur


def _attach_comment_to_runs(
    doc,
    p_el,
    first_r,
    last_r,
    text: str,
    author: str,
    initials: str,
) -> int:
    """安全插入 commentRangeStart / commentRangeEnd / commentReference。"""
    comment = doc.comments.add_comment(text=text, author=author, initials=initials)
    cid = str(comment.comment_id)

    start_anchor = _lift_to_paragraph_child(p_el, first_r)
    end_anchor = _lift_to_paragraph_child(p_el, last_r)
    if start_anchor is None or end_anchor is None:
        raise ValueError("无法将批注 run 提升至段落直接子节点")

    range_start = OxmlElement("w:commentRangeStart")
    range_start.set(qn("w:id"), cid)
    start_anchor.addprevious(range_start)

    range_end = OxmlElement("w:commentRangeEnd")
    range_end.set(qn("w:id"), cid)
    end_anchor.addnext(range_end)

    ref_run = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    rStyle = OxmlElement("w:rStyle")
    rStyle.set(qn("w:val"), "CommentReference")
    rPr.append(rStyle)
    ref_run.append(rPr)
    ref_el = OxmlElement("w:commentReference")
    ref_el.set(qn("w:id"), cid)
    ref_run.append(ref_el)
    range_end.addnext(ref_run)

    return int(comment.comment_id)


# ---------------------------------------------------------------------------
# 批注正文 / 落盘
# ---------------------------------------------------------------------------

def _format_comment_body(item: dict[str, Any], fallback_prefix: str = "") -> str:
    body = (item.get("comment") or item.get("text") or item.get("content") or "").strip()
    category = (item.get("category") or "").strip()
    if fallback_prefix:
        body = f"{fallback_prefix} {body}".strip()
    if category and not item.get("plain"):
        return f"【{category}】{body}"
    return body


def _same_path(a: Path, b: Path) -> bool:
    try:
        ra = a.resolve(strict=False)
        rb = b.resolve(strict=False)
    except OSError:
        ra = a.absolute()
        rb = b.absolute()
    return os.path.normcase(str(ra)) == os.path.normcase(str(rb))


def _save_document(doc, out_path: Path, *, same_as_input: bool) -> None:
    if not same_as_input:
        doc.save(str(out_path))
        return
    # 允许 force_overwrite 时先写临时文件再原子替换，避免读到半截文件。
    fd, tmp_name = tempfile.mkstemp(
        prefix=".zhproof-comments-", suffix=".docx", dir=str(out_path.parent)
    )
    os.close(fd)
    try:
        doc.save(tmp_name)
        os.replace(tmp_name, out_path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------

def add_comments_to_docx(
    input_path: str | Path,
    comments: list[dict[str, Any]],
    output_path: str | Path | None = None,
    *,
    force_overwrite: bool = False,
) -> dict[str, Any]:
    """向 .docx 副本写入全部批注并返回回执。

    参数
    ----
    input_path: 原稿路径（不会被修改，除非 ``force_overwrite=True`` 且输出等于输入）。
    comments: 批注字典列表；识别字段 ``id``、``target_id``、``anchor_text``、
        ``comment``（兼容 ``text``/``content``）、``category``、``author``、
        ``initials``、``plain``。
    output_path: 输出路径；默认同目录 ``<stem>_批注版.docx``。
    force_overwrite: 是否允许输出路径与输入原稿相同（默认拒绝）。

    返回 ``{"ok": True, "output_path": str, "total": int, "anchored": int,
    "fallbacks": list[dict]}``。``anchored`` 为成功写入的批注总数（= ``total``），
    ``fallbacks`` 仅列出未走第一级精确锚定的批注及其回退策略。
    """
    if not isinstance(comments, list):
        raise ValueError("comments 必须是批注字典的列表。")

    in_path = Path(input_path)
    if not in_path.is_file():
        raise FileNotFoundError(f"找不到输入文件：{in_path}")

    if output_path is None:
        out_path = in_path.with_name(f"{in_path.stem}_批注版.docx")
    else:
        out_path = Path(output_path)

    same_as_input = _same_path(out_path, in_path)
    if same_as_input and not force_overwrite:
        raise ValueError(
            "输出路径与原稿相同，拒绝覆盖原稿。\n"
            "请指定不同的输出路径，或显式传入 force_overwrite=True。"
        )

    doc = open_docx_document(in_path)
    if not hasattr(doc, "comments"):
        raise RuntimeError(
            "当前 python-docx 版本不支持评论 API，请升级到 python-docx>=1.2.0 后重试。"
        )
    idx = _build_index(doc)
    para_map = idx["para_map"]
    table_cells_map = idx["table_cells_map"]
    table_all_paras = idx["table_all_paras"]
    ordered_paras = idx["ordered_paras"]

    total = len(comments)
    results: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []

    first_fallback_pair = None
    for loc_id, p_el in ordered_paras:
        runs = [(r, t) for r, t in iter_visible_runs(p_el) if t]
        if runs:
            first_fallback_pair = (loc_id, p_el, (runs[0][0], runs[-1][0]))
            break

    for i, item in enumerate(comments, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 条批注必须是字典。")
        cid_label = str(item.get("id") or f"C{i:02d}")
        target_id = str(item.get("target_id") or "").strip()
        anchor_text = str(item.get("anchor_text") or "").strip()
        author = str(item.get("author") or _DEFAULT_AUTHOR).strip() or _DEFAULT_AUTHOR
        initials = str(item.get("initials") or _DEFAULT_INITIALS).strip() or _DEFAULT_INITIALS

        chosen_p = None
        chosen_runs = None
        chosen_loc = ""
        status = ""

        # 1a. 目标段落/单元格内精确匹配 anchor_text
        candidate_paras: list[tuple[str, Any]] = []
        if target_id:
            if target_id in para_map:
                candidate_paras = [(target_id, para_map[target_id])]
            elif target_id in table_cells_map:
                candidate_paras = [(target_id, p) for p in table_cells_map[target_id]]
            elif target_id in table_all_paras:
                candidate_paras = [(target_id, p) for p in table_all_paras[target_id]]

        if candidate_paras:
            if anchor_text:
                for loc, p_el in candidate_paras:
                    matched = _find_runs_for_anchor(p_el, anchor_text)
                    if matched is not None:
                        chosen_loc, chosen_p, chosen_runs = loc, p_el, matched
                        status = _STATUS_EXACT
                        break
            # 1b. 目标整段/单元格兜底（取首个有可见文本的段落）
            if chosen_p is None:
                for loc, p_el in candidate_paras:
                    matched = _find_runs_for_anchor(p_el, "")
                    if matched is not None:
                        chosen_loc, chosen_p, chosen_runs = loc, p_el, matched
                        status = _STATUS_TARGET
                        break

        # 2. 全局检索 anchor_text
        if chosen_p is None and anchor_text:
            for loc, p_el in ordered_paras:
                matched = _find_runs_for_anchor(p_el, anchor_text)
                if matched is not None:
                    chosen_loc, chosen_p, chosen_runs = loc, p_el, matched
                    status = _STATUS_GLOBAL
                    break

        # 3. 兜底锚定到首个有可见文本的段落（批注正文补位置前缀）
        fallback_prefix = ""
        if chosen_p is None:
            if first_fallback_pair is None:
                raise RuntimeError("稿件中未找到任何可见文本 run，无法写入 Word 批注。")
            chosen_loc, chosen_p, chosen_runs = first_fallback_pair
            status = _STATUS_FALLBACK
            loc_hint = target_id or anchor_text or "全文"
            fallback_prefix = f"[位置：{loc_hint}]"

        final_text = _format_comment_body(item, fallback_prefix=fallback_prefix)
        word_cid = _attach_comment_to_runs(
            doc, chosen_p, chosen_runs[0], chosen_runs[1], final_text, author, initials
        )
        record = {
            "id": cid_label,
            "word_comment_id": word_cid,
            "status": status,
            "anchored_location": chosen_loc,
            "target_id": target_id,
        }
        results.append(record)
        if status != _STATUS_EXACT:
            fallbacks.append(dict(record))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    _save_document(doc, out_path, same_as_input=same_as_input)

    return {
        "ok": True,
        "output_path": str(out_path.resolve(strict=False)),
        "total": total,
        "anchored": len(results),
        "fallbacks": fallbacks,
    }
