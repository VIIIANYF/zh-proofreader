"""文本抽取：纯文本文件与 .docx（可选依赖 python-docx）。"""

from __future__ import annotations

import codecs
from dataclasses import dataclass, field
from pathlib import Path

TEXT_SUFFIXES = {".txt", ".text", ".md", ".markdown", ".log", ".csv", ".tsv"}
DOCX_SUFFIXES = {".docx"}
UNSUPPORTED_SUFFIXES = {
    ".doc": "旧版 Word 二进制格式",
    ".wps": "WPS 文字二进制格式",
    ".pdf": "PDF 格式",
    ".et": "WPS 表格",
    ".xls": "Excel 97-2003 格式",
    ".xlsx": "Excel 工作簿",
    ".ppt": "PowerPoint 97-2003 格式",
    ".pptx": "PowerPoint 演示文稿",
}


class TextExtractionError(Exception):
    """文本抽取失败的基类。"""


class UnsupportedFormatError(TextExtractionError):
    """不支持的文件格式。"""


class MissingDependencyError(TextExtractionError):
    """缺少可选依赖。"""


@dataclass
class Document:
    path: str
    text: str
    kind: str
    warnings: list[str] = field(default_factory=list)


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def decode_bytes(data: bytes, source: str = "文本") -> tuple[str, list[str]]:
    """按 BOM / UTF-8 / GB18030 顺序解码，返回文本与警告列表。"""
    warnings: list[str] = []
    if data.startswith(codecs.BOM_UTF8):
        candidates = ["utf-8-sig"]
    elif data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        candidates = ["utf-16"]
    else:
        candidates = ["utf-8", "gb18030"]

    text: str | None = None
    for encoding in candidates:
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = data.decode("utf-8", errors="replace")
        warnings.append(
            f"{source}无法按 UTF-8/GB18030 解码，已用替换字符（�）处理；"
            "请确认源文件编码，校对结果可能不完整。"
        )
    if "\x00" in text:
        warnings.append(f"{source}包含 NUL 字符，可能不是纯文本文件。")
    return normalize_newlines(text), warnings


def _read_text(path: Path) -> Document:
    data = path.read_bytes()
    text, warnings = decode_bytes(data, source=path.name)
    return Document(path=str(path), text=text, kind="text", warnings=warnings)


def read_stdin() -> Document:
    import sys

    data = sys.stdin.buffer.read()
    text, warnings = decode_bytes(data, source="标准输入")
    doc = Document(path="-", text=text, kind="stdin", warnings=warnings)
    if not text.strip():
        doc.warnings.append("标准输入为空。")
    return doc


def _table_text(table) -> str:
    rows: list[str] = []
    for row in table.rows:
        cells: list[str] = []
        seen: set[int] = set()
        for cell in row.cells:
            # 合并单元格在 row.cells 中会重复出现，按底层 XML 元素去重。
            key = id(cell._tc)
            if key in seen:
                continue
            seen.add(key)
            lines = [p.text for p in cell.paragraphs]
            cells.append("\n".join(line for line in lines if line.strip()))
        rows.append("\t".join(cells))
    return "\n".join(rows)


def _iter_docx_blocks(document):
    try:
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ModuleNotFoundError as exc:  # pragma: no cover - 已在外层判断
        raise MissingDependencyError("读取 .docx 需要 python-docx。") from exc

    # python-docx >= 1.1 提供 iter_inner_content；旧版走 XML 遍历。
    if hasattr(document, "iter_inner_content"):
        yield from document.iter_inner_content()
        return

    from docx.oxml.ns import qn

    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            yield Table(child, document)


def _extract_docx(path: Path) -> Document:
    try:
        import docx  # noqa: F401
        import lxml  # noqa: F401
        from .docx_accepted import extract_accepted_docx
    except ModuleNotFoundError as exc:
        raise MissingDependencyError(
            "读取 .docx 需要可选依赖 python-docx（含 lxml）。\n"
            "安装：python -m pip install python-docx\n"
            "或者把文档另存为 .txt 后再校对。"
        ) from exc

    warnings: list[str] = []
    try:
        data = extract_accepted_docx(path)
    except ValueError as exc:  # 老式 .doc 假冒 .docx、魔数不符等
        raise TextExtractionError(str(exc)) from exc
    except Exception as exc:  # 损坏、加密、非法 OOXML 包等
        raise TextExtractionError(f"无法解析 Word 文档 {path.name}：{exc}") from exc

    text = str(data.get("plain_text") or "")
    if data.get("tables"):
        warnings.append("表格内容已按读取顺序拼接为制表符分隔的文本，行列定位可能偏移。")
    revisions = data.get("revisions") or {}
    if revisions.get("has_revisions"):
        warnings.append(
            f"文档包含修订留痕（插入 {revisions.get('ins_count', 0)} 处、"
            f"删除 {revisions.get('del_count', 0)} 处），已按「接受所有修订」视图提取正文。"
        )
    if not text.strip():
        warnings.append(
            ".docx 未提取到正文文本：内容可能在文本框、页眉页脚、脚注或图片中，"
            "请复制到正文后再试。"
        )
    return Document(path=str(path), text=text, kind="docx", warnings=warnings)


def extract(path: str | Path) -> Document:
    """抽取 .txt/.md/.docx 文本；path 为 '-' 时读取标准输入。"""
    if str(path) == "-":
        return read_stdin()

    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return _read_text(p)
    if suffix in DOCX_SUFFIXES:
        return _extract_docx(p)
    if suffix in UNSUPPORTED_SUFFIXES:
        raise UnsupportedFormatError(
            f"暂不支持 {suffix}（{UNSUPPORTED_SUFFIXES[suffix]}）。\n"
            "请在 WPS/Word 中另存为 .docx 或 .txt 后再校对；"
            "也可以复制正文，通过标准输入（-）传入。"
        )
    raise UnsupportedFormatError(
        f"无法识别文件类型「{suffix or '无扩展名'}」。\n"
        "支持的格式：.txt、.md、.docx，或使用 - 从标准输入读取。"
    )
