"""RAG 文档文本抽取与中文分块。

本模块只负责“读取文件 -> 纯文本”和“纯文本 -> 带标题元数据的知识块”，
不涉及数据库、向量或网络调用。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from zhproof.textio import decode_bytes

PLAIN_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json"}
PDF_SUFFIXES = {".pdf"}
DOCX_SUFFIXES = {".docx"}
SUPPORTED_SUFFIXES = PLAIN_TEXT_SUFFIXES | PDF_SUFFIXES | DOCX_SUFFIXES

# ---------------------------------------------------------------------------
# 标题识别
# ---------------------------------------------------------------------------

_MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_CN_NUMBERED_HEADING_RE = re.compile(r"^[一二三四五六七八九十]+[、.]\s*\S")
_MULTI_LEVEL_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*\s+\S")
_CHAPTER_HEADING_RE = re.compile(r"^第[一二三四五六七八九十\d]+[章节部分]")

# 编号/章节标题的最大长度：超过此长度的行更可能是正文而不是标题。
_MAX_HEADING_LEN = 80
_SENTENCE_END_CHARS = "。！？；!?;"


def _match_heading(line: str) -> str | None:
    """若该行是标题行，返回去掉标记后的标题文本；否则返回 None。"""
    stripped = line.strip()
    if not stripped:
        return None
    markdown = _MD_HEADING_RE.match(stripped)
    if markdown:
        return markdown.group(1).strip()
    if len(stripped) > _MAX_HEADING_LEN:
        return None
    # 以句末标点结尾的行通常是正文，避免把编号列表误判为标题。
    if stripped[-1] in _SENTENCE_END_CHARS or stripped[-1] in "，,、：:":
        return None
    if (
        _CHAPTER_HEADING_RE.match(stripped)
        or _CN_NUMBERED_HEADING_RE.match(stripped)
        or _MULTI_LEVEL_HEADING_RE.match(stripped)
    ):
        return stripped
    return None


def _split_sections(text: str) -> list[tuple[str, str]]:
    """按标题行把文本切成 (标题, 正文) 段；标题行本身不进入正文。"""
    sections: list[tuple[str, list[str]]] = []
    heading = ""
    lines: list[str] = []
    for line in text.split("\n"):
        detected = _match_heading(line)
        if detected is not None:
            sections.append((heading, lines))
            heading = detected
            lines = []
        else:
            lines.append(line)
    sections.append((heading, lines))
    return [(h, "\n".join(body)) for h, body in sections]


# ---------------------------------------------------------------------------
# 分块
# ---------------------------------------------------------------------------

_BOUNDARY_CHARS = "。！？；\n!?;…"
_CLOSING_CHARS = "\"'”’）)】」』]"


def _is_sentence_end(text: str, pos: int) -> bool:
    """text[pos - 1] 是否是句/段边界（pos 为候选切分点）。"""
    if pos <= 0:
        return False
    ch = text[pos - 1]
    if ch in _BOUNDARY_CHARS:
        return True
    if ch == ".":
        # 英文句号：后面是空白/结束/右引号才算句末，避免切开 1.5、e.g. 之类。
        nxt = text[pos] if pos < len(text) else ""
        return nxt == "" or nxt.isspace() or nxt in _CLOSING_CHARS
    return False


def _split_section(body: str, chunk_size: int, overlap: int) -> list[str]:
    """对单个小节做滑动窗口切分，尽量在句末/段末断开，不在小节间重叠。"""
    body = body.strip("\n")
    n = len(body)
    if n == 0 or not body.strip():
        return []

    pieces: list[str] = []
    start = 0
    while start < n:
        # 跳过块首空白
        while start < n and body[start] in " \t\r\n":
            start += 1
        if start >= n:
            break

        ideal_end = min(start + chunk_size, n)
        if ideal_end >= n:
            end = n
        else:
            # 回看窗口：在保证下一块仍有前进（end - overlap > start）的前提下，
            # 优先选择窗口内最靠后的句末/段末，避免切在句子中间。
            floor = start + overlap + 1
            end = ideal_end
            pos = ideal_end
            while pos >= floor:
                if _is_sentence_end(body, pos):
                    end = pos
                    break
                pos -= 1

        piece = body[start:end].strip()
        if piece:
            pieces.append(piece)
        if end >= n:
            break
        # 下一块与当前块重叠 overlap 个字符；保证 start 单调前进。
        start = max(start + 1, end - overlap)

    return pieces


def chunk_text(text: str, *, chunk_size: int = 500, overlap: int = 80) -> list[dict[str, Any]]:
    """按标题/段落/句子把文本切成带标题元数据的中文知识块。

    返回 ``[{"chunk_index": i, "heading": str, "text": str}, ...]``，
    ``chunk_index`` 在整篇文档内从 0 连续编号；标题行只作为 ``heading``
    元数据保存，不重复出现在 ``text`` 中。重叠只发生在同一个小节内。
    """
    if not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("chunk_size 必须是正整数。")
    if not isinstance(overlap, int) or overlap < 0:
        raise ValueError("overlap 必须是非负整数。")
    if overlap >= chunk_size:
        raise ValueError("overlap 必须小于 chunk_size。")
    if not text:
        return []

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks: list[dict[str, Any]] = []
    for heading, body in _split_sections(normalized):
        for piece in _split_section(body, chunk_size, overlap):
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "heading": heading,
                    "text": piece,
                }
            )
    return chunks


# ---------------------------------------------------------------------------
# 文件抽取
# ---------------------------------------------------------------------------


def _clean_pdf_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    text = text.replace("\x00", "").replace("\u00ad", "")
    # 行尾空格
    text = re.sub(r"[ \t]+\n", "\n", text)
    # 中文排版造成的字间空格（保留中英、数字间空格）
    text = re.sub(r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])[ \t]+(?=[\u3400-\u4dbf\u4e00-\u9fff])", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf_for_rag(path: Path) -> tuple[str, list[str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 环境已安装 pypdf
        raise ImportError(
            "读取 .pdf 需要可选依赖 pypdf。安装：python -m pip install pypdf"
        ) from exc

    warnings: list[str] = []
    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise ValueError(f"无法解析 PDF 文件 {path.name}：{exc}") from exc

    if getattr(reader, "is_encrypted", False):
        try:
            unlocked = reader.decrypt("")
        except Exception:
            unlocked = 0
        if not unlocked:
            warnings.append("PDF 已加密，无法读取正文；请先解除密码保护后再入库。")
            return "", warnings

    pages: list[str] = []
    empty_pages: list[int] = []
    try:
        page_count = len(reader.pages)
    except Exception as exc:
        raise ValueError(f"无法解析 PDF 文件 {path.name}：{exc}") from exc

    for index in range(page_count):
        try:
            raw = reader.pages[index].extract_text() or ""
        except Exception as exc:
            warnings.append(f"PDF 第 {index + 1} 页文本抽取失败：{exc}")
            raw = ""
        cleaned = _clean_pdf_text(raw)
        if cleaned:
            pages.append(cleaned)
        else:
            empty_pages.append(index + 1)

    text = "\n\n".join(pages).strip()
    if not text:
        warnings.append("PDF 未提取到文本：可能是扫描件或图片型 PDF，请先 OCR 后再入库。")
    elif empty_pages:
        shown = "、".join(str(i) for i in empty_pages[:20])
        suffix = " 等" if len(empty_pages) > 20 else ""
        warnings.append(
            f"PDF 有 {len(empty_pages)} 页未提取到文本（可能是空白页或扫描页）：第 {shown}{suffix} 页。"
        )
    return text, warnings


def _extract_docx_for_rag(path: Path) -> tuple[str, list[str]]:
    # 优先使用“接受修订后”的抽取；该模块不可用时回退到通用 textio 抽取。
    try:
        from zhproof.docx_accepted import extract_accepted_docx

        data = extract_accepted_docx(path)
    except ImportError:
        from zhproof.textio import extract

        document = extract(path)
        return document.text, list(document.warnings)

    if not isinstance(data, dict):
        # 兼容可能直接返回 (text, warnings) 的旧实现。
        if isinstance(data, tuple) and len(data) == 2:
            text, warnings = data
            return str(text or ""), [str(w) for w in (warnings or [])]
        return str(data or ""), []

    text = str(data.get("plain_text") or "")
    warnings = [str(w) for w in (data.get("warnings") or [])]
    # docx_accepted 可能把修订信息放在顶层 has_revisions，也可能放在 revisions 字典里。
    revisions = data.get("revisions") if isinstance(data.get("revisions"), dict) else {}
    has_revisions = bool(data.get("has_revisions") or (revisions or {}).get("has_revisions"))
    if has_revisions and not any("修订" in w for w in warnings):
        warnings.append("文档包含修订标记，本次按接受修订后的文本提取并入库。")
    return text, warnings


def extract_text_for_rag(file_path: str | Path) -> tuple[str, list[str]]:
    """抽取进入 RAG 知识库的纯文本，返回 ``(text, warnings)``。

    支持 ``.txt/.md/.markdown/.csv/.tsv/.json``、``.docx``、``.pdf``；
    其他扩展名抛 ``ValueError``。
    """
    path = Path(file_path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(
            f"不支持的文件类型「{suffix or '无扩展名'}」，无法入库。"
            "支持：.txt、.md、.markdown、.csv、.tsv、.json、.docx、.pdf。"
        )
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在或不是普通文件：{path}")

    if suffix in PLAIN_TEXT_SUFFIXES:
        # 与校对功能共用同一套 BOM/UTF-8/GB18030 解码逻辑。
        text, warnings = decode_bytes(path.read_bytes(), source=path.name)
        return text, warnings
    if suffix == ".docx":
        return _extract_docx_for_rag(path)
    return _extract_pdf_for_rag(path)
