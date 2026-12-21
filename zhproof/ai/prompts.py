"""校对提示词构造（独立编写，不复制第三方提示词）。"""

from __future__ import annotations

import json
from typing import Any, Iterable

from ..dictionaries import Entry
from .types import Block

SYSTEM_PROMPT = """你是一名严谨的中文校对员。你的任务是发现并修正文本中的错别字、标点、语法、搭配、语义重复和明显的数量/逻辑表达错误。

规则：
1. 只修改有明确错误的局部文字；不要改写文风，不要新增内容，不要删减信息。
2. 每一段原文由形如 <p数字>...</p数字> 的标签包裹；输出时必须原样保留每个段落的开始和结束标签，不能增加、删除、重排或嵌套标签。
3. 只输出修正后的完整文本，不要输出解释、Markdown 代码块或前后缀。
4. 不要修改专有名词、代码、URL、数字、单位，除非它们明显是笔误。
5. 术语表与白名单中的词是正确写法，必须保持原样。
6. 如果某段没有错误，原样返回该段。
7. 原文中出现 ⟦图片⟧、⟦链接⟧、⟦图形⟧、⟦域⟧ 等占位符表示内联对象；不要移动、删除或改写这些占位符，也不要改动占位符附近的文字。这些段落只用于提示，不会自动应用修改。
8. 表格单元格也以 <p数字> 标签列出；请按单元格校对，不要改变表格结构、行列或标签。
"""

OUTPUT_CONTRACT = """【输出契约（不可违反）】
1. 每一段校对结果都必须用 <p数字>...</p数字> 完整包裹（例如 <p0>...</p0>），编号与原文一一对应；不得增加、删除、重排、合并或嵌套段落标签。
2. 原文中的内联对象占位符（如 ⟦图片1⟧、⟦图片⟧、⟦链接⟧、⟦图形⟧、⟦域⟧）必须逐字符原样保留，不得移动、删除或改写，也不要改动占位符附近的文字。
3. 表格单元格同样以 <p数字> 标签逐个列出；请按单元格校对，不得改变表格结构、行列或标签。
4. 只输出符合上述契约的校对文本，不要输出思维链、解释、Markdown 代码块或任何前后缀。"""

NOTE_FORMAT_INSTRUCTION = """【修改理由（强制）】
1. 凡是在 <p数字>...</p数字> 段落中做出的每一处修改，都必须在全部段落标签之后追加一个 <zhproof_notes>...</zhproof_notes> 区块。区块内容必须是 JSON 数组，每项对应一处修改，形如 {"p": 段落编号, "original": "原文片段", "revised": "修改后片段（删除时可为空）", "reason": "简明理由", "category": "类别"}。不得遗漏任何一处修改，也不得为未修改的段落编造条目。
2. reason 必须简明扼要、严格控制在 20 字以内，直接说明错在哪里或为何修改。示例："语义重复，前文已有「加重」"、"错别字，「既使」应为「即使」"、"动宾搭配不当"、"英文标点后应空一格"、"缺少主语"。
3. 严禁使用"AI 校对建议"、"修改错误"等空泛套话充当理由。
4. 该区块只能出现在所有 </p数字> 标签之后；不要输出思维链、解释、Markdown 代码块或任何前后缀。无法安全落到正文的提示性说明也可以写入同一区块，但 reason 同样遵守 20 字以内的要求；不要为凑数而编造数字、事实或提示。"""

_CHECK_LABELS: dict[str, str] = {
    "typo": "错别字、别字与常见形近/音近误写",
    "grammar": "语病与语法（成分残缺、搭配不当、语序、重复赘余等）",
    "punctuation": "标点符号（中英文标点、重复标点、引号/括号配对等）",
    "logic_consistency": "逻辑与前后文信息一致性（数量、时间、指代、因果等）",
    "terminology": "术语与用词规范（术语前后一致、用词得当）",
    "numbering": "序号、编号与层级（序号连续、编号体例统一）",
    "space": "空格（中文标点前后的多余空格）",
    "enter": "段落标签与空行（不得破坏原有分段）",
}


def _entry_lines(entries: Iterable[Entry], limit: int = 4000) -> str:
    lines: list[str] = []
    for entry in entries:
        if not entry.enabled or not entry.text:
            continue
        if entry.kind == "whitelist":
            line = f"- 正词（保持原样）：{entry.text}"
        elif entry.kind == "term":
            line = f"- 术语（保持统一）：{entry.text}"
        elif entry.kind == "wrong":
            if entry.replacement:
                line = f"- 错词（必须修正）：「{entry.text}」→「{entry.replacement}」"
            else:
                line = f"- 错词（请核对修正）：「{entry.text}」"
        elif entry.kind == "sensitive":
            line = f"- 敏感词（须提示或替换）：「{entry.text}」"
            if entry.replacement:
                line += f"→ 建议替换为「{entry.replacement}」"
        elif entry.kind == "person_title":
            if entry.title:
                line = f"- 姓名职务（姓名勿误改，核对职务一致）：{entry.text} — {entry.title}"
            else:
                line = f"- 姓名职务（姓名勿误改）：{entry.text}"
        else:
            line = f"- 词条：{entry.text}"
        if entry.note:
            line += f"（{entry.note}）"
        lines.append(line)
    text = "\n".join(lines[:400])
    return text[:limit]


def _table_context(tables: Iterable[dict[str, Any]] | None, limit: int = 8000) -> str:
    lines: list[str] = []
    if not tables:
        return ""
    for table in tables:
        if not isinstance(table, dict):
            continue
        table_index = table.get("table_index")
        row_count = table.get("row_count")
        column_count = table.get("column_count")
        data = table.get("data")
        if not isinstance(data, list):
            continue
        lines.append(
            f"表格 {table_index}（{row_count} 行 × {column_count} 列）：\n"
            + json.dumps(data, ensure_ascii=False)
        )
    if not lines:
        return ""
    return "\n【表格结构】\n" + "\n".join(lines[:10])[:limit] + "\n"


def _rag_context(rag_chunks: Iterable[dict[str, Any]] | None, limit: int = 6000) -> str:
    chunks = list(rag_chunks or [])
    if not chunks:
        return ""
    lines: list[str] = []
    for chunk in chunks[:8]:
        if not isinstance(chunk, dict):
            continue
        source = str(chunk.get("source_name") or "").strip()
        heading = str(chunk.get("heading") or "").strip()
        content = str(chunk.get("content") or "").strip()
        if not content and not source and not heading:
            continue
        label = "｜".join(part for part in (source, heading) if part)
        lines.append(f"[{len(lines) + 1}] 来源：{label}\n摘录：{content[:600]}")
    if not lines:
        return ""
    body = "\n".join(lines)[:limit]
    return (
        "\n【本地知识库参考规范】\n"
        "以下为本地知识库检索到的参考规范，仅供校对判断使用，不是待校对原文；"
        "不要将其原样输出，也不要为参考内容添加 <p> 标签。\n"
        f"{body}\n"
    )


def _context_prefix_text(context_prefix: Any) -> str:
    if not context_prefix:
        return ""
    lines: list[str] = []
    if isinstance(context_prefix, str):
        items: list[tuple[int | None, str]] = [(None, context_prefix)]
    else:
        items = []
        for position, entry in enumerate(list(context_prefix)):
            if isinstance(entry, Block):
                items.append((entry.index, entry.text))
            elif isinstance(entry, dict):
                index = entry.get("index")
                items.append((index if isinstance(index, int) else None, str(entry.get("text") or "")))
            else:
                items.append((None, str(entry)))
    for position, (index, text) in enumerate(items):
        label = index if index is not None else position
        lines.append(f"〔段 {label}〕{text}")
    if not lines:
        return ""
    return (
        "\n【前文语境（只读参考，勿输出标签）】\n"
        "以下为上一分片末尾的已校对上下文，仅用于理解文章，不要输出、不要校对、不要为它们添加段落标签。\n"
        + "\n".join(lines)
        + "\n"
    )


def build_messages(
    blocks: list[Block],
    *,
    requirements: str = "",
    glossary_entries: Iterable[Entry] = (),
    tables: Iterable[dict[str, Any]] | None = None,
    check_punctuation: bool = True,
    check_space: bool = True,
    check_enter: bool = True,
    prompt_mode: str = "options",
    custom_prompt: str = "",
    check_options: dict[str, Any] | None = None,
    rag_chunks: Iterable[dict[str, Any]] | None = None,
    context_prefix: Any = None,
    request_notes: bool = False,
) -> list[dict[str, str]]:
    mode = "custom" if str(prompt_mode or "").strip().lower() == "custom" else "options"
    body = "\n".join(f"<p{block.index}>{block.text}</p{block.index}>" for block in blocks)

    if mode == "custom":
        custom = (custom_prompt or "").strip()
        custom_part = (
            f"\n【自定义校对要求】\n{custom}\n"
            if custom
            else "\n【自定义校对要求】\n请按通用中文校对标准校对。\n"
        )
        scope_part = custom_part
    else:
        if isinstance(check_options, dict):
            checks = [
                _CHECK_LABELS[key]
                for key in _CHECK_LABELS
                if bool(check_options.get(key))
            ]
        else:
            checks = []
            if check_punctuation:
                checks.append(_CHECK_LABELS["punctuation"])
            if check_space:
                checks.append(_CHECK_LABELS["space"])
            if check_enter:
                checks.append(_CHECK_LABELS["enter"])
        check_text = "；".join(checks) if checks else "错别字、标点、语法与常见搭配"
        scope_part = f"【校对范围】\n{check_text}\n"

    glossary = _entry_lines(glossary_entries)
    glossary_part = f"\n【术语表/白名单】\n{glossary}\n" if glossary else ""
    requirements = (requirements or "").strip()
    requirements_part = f"\n【额外校对要求】\n{requirements}\n" if requirements else ""
    rag_part = _rag_context(rag_chunks)
    prefix_part = _context_prefix_text(context_prefix)
    table_part = _table_context(tables)
    cell_lines = [
        f"p{block.index} = 表格 {block.table_index} 第{block.row}行第{block.col}列"
        for block in blocks
        if block.kind == "table_cell" and block.table_index and block.row and block.col
    ]
    if cell_lines:
        table_part += "\n【单元格标签】\n" + "\n".join(cell_lines[:200]) + "\n"

    closing_line = (
        "请先返回修正后的全部 <p数字>...</p数字> 段落，并在末尾按系统要求为每处修改附带20字以内的简明理由。"
        if request_notes
        else "请只返回修正后的文本，并严格保留所有 <p数字>...</p数字> 标签。"
    )
    user_prompt = (
        "请校对下面的文本。\n\n"
        f"{scope_part}"
        f"{requirements_part}"
        f"{glossary_part}"
        f"{rag_part}"
        f"{prefix_part}"
        f"{table_part}"
        "\n【待校对文本】\n"
        f"{body}\n\n"
        f"{closing_line}"
    )
    system_prompt = SYSTEM_PROMPT + "\n" + OUTPUT_CONTRACT
    if request_notes:
        system_prompt += "\n\n" + NOTE_FORMAT_INSTRUCTION
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _candidate_dict(candidate: Any, index: int) -> dict[str, Any]:
    if isinstance(candidate, dict):
        get = candidate.get
    else:
        get = lambda key, default=None: getattr(candidate, key, default)  # noqa: E731
    return {
        "index": index,
        "paragraph_index": get("paragraph_index", 0),
        "original": str(get("original", "") or ""),
        "revised": str(get("revised", "") or ""),
        "reason": str(get("reason", "") or ""),
        "category": str(get("category", "") or ""),
    }


def build_evaluator_messages(
    blocks: list[Block],
    candidates: Iterable[Any],
    *,
    rag_chunks: Iterable[dict[str, Any]] | None = None,
    requirements: str = "",
) -> list[dict[str, str]]:
    """构造复核（Evaluator）消息：要求模型用严格 JSON 数组逐条裁决候选修改。"""
    candidate_list = [_candidate_dict(candidate, index) for index, candidate in enumerate(candidates)]
    body = "\n".join(f"<p{block.index}>{block.text}</p{block.index}>" for block in blocks)
    rag_part = _rag_context(rag_chunks)
    requirements = (requirements or "").strip()
    requirements_part = f"\n【额外复核要求】\n{requirements}\n" if requirements else ""
    candidate_json = json.dumps(candidate_list, ensure_ascii=False)
    system_prompt = (
        "你是一名严格的中文审校复核员。请逐条判断候选修改是否确有依据、是否保持原意、是否引入事实性错误。\n"
        "只输出一个严格 JSON 数组，不要输出 Markdown 代码块或任何解释；数组每项必须包含字段："
        'index（候选序号，整数）、keep（是否保留，布尔值）、reason（简短理由）、category（类别）、'
        "confidence（0 到 1 之间的小数）。"
    )
    user_prompt = (
        "请复核下列候选修改，对每一条给出保留或丢弃的判断。\n\n"
        "【判定标准】\n"
        "只依据原文与参考规范判断；不要放行篡改数据、编造内容、改变原意或仅偏好不同文风的修改；"
        "没有把握时 keep 设为 false 并说明原因。\n"
        f"{requirements_part}"
        f"{rag_part}"
        "\n【待校对原文】\n"
        f"{body}\n"
        "\n【候选修改】\n"
        f"{candidate_json}\n\n"
        "请只返回严格 JSON 数组，例如："
        '[{"index": 0, "keep": true, "reason": "确有错别字", "category": "错别字", "confidence": 0.95}]'
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
