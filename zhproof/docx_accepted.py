"""按「接受修订后的最终文本」视图解析 .docx 文档。

本模块是校对工具读取 .docx 的统一入口，核心语义：

* 保留 ``<w:ins>`` / ``<w:moveTo>`` 中的插入/移入文本，丢弃 ``<w:del>`` /
  ``<w:moveFrom>`` 中的删除/移出文本（即 Word「接受所有修订」后的视图）。
* 按文档顺序输出正文段落（``P###``）与表格（``T###``），并渲染十进制自动编号。
* 展开 ``w:gridSpan`` / ``w:vMerge`` 合并单元格为规则网格，但合并值只保留一次，
  不向被合并的列/行重复复制，避免「两列数据重复」的假象。
* 展开 OMML 公式文本，解码 Symbol 字体 ``<w:sym>`` 符号。
* 提取脚注、原稿既有批注与修订摘要，并提供确定性的全文检索。
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote

from docx import Document
from docx.oxml.ns import qn
from lxml import etree

__all__ = [
    "extract_accepted_docx",
    "iter_body_blocks",
    "iter_visible_runs",
    "open_docx_document",
    "search_accepted_text",
]

ZIP_MAGIC = b"PK\x03\x04"
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# 常见 Symbol 字体十六进制码位映射（w:sym/@w:char）。
_SYMBOL_CHAR_MAP = {
    "F063": "c",   # Symbol χ 常以 c 表示（与上标 2 合为 c2）
    "0063": "c",
    "63": "c",
    "F0B1": "±",
    "00B1": "±",
    "B1": "±",
    "F0B4": "×",
    "D7": "×",
    "F0B3": "≥",
    "F0A3": "≤",
    "F02B": "+",
    "2B": "+",
    "F03D": "=",
    "3D": "=",
    "F02D": "-",
    "2D": "-",
    "F03C": "<",
    "3C": "<",
    "F03E": ">",
    "3E": ">",
    "F0B0": "°",
    "F0B7": "•",
    "F0B9": "≠",
    "F0B2": "′",
    "F0A5": "∞",
    "F0B5": "∝",
    "F0D6": "√",
    "F0E5": "∑",
    "F0B6": "∂",
    "F0CE": "∈",
    "F0CF": "∉",
    # Greek letters (Symbol font F041-F07A)
    "F041": "Α",
    "F042": "Β",
    "F043": "Χ",
    "F044": "Δ",
    "F045": "Ε",
    "F046": "Φ",
    "F047": "Γ",
    "F048": "Η",
    "F049": "Ι",
    "F04A": "ϑ",
    "F04B": "Κ",
    "F04C": "Λ",
    "F04D": "Μ",
    "F04E": "Ν",
    "F04F": "Ο",
    "F050": "Π",
    "F051": "Θ",
    "F052": "Ρ",
    "F053": "Σ",
    "F054": "Τ",
    "F055": "Υ",
    "F056": "ς",
    "F057": "Ω",
    "F058": "Ξ",
    "F059": "Ψ",
    "F05A": "Ζ",
    "F061": "α",
    "F062": "β",
    "F064": "δ",
    "F065": "ε",
    "F066": "φ",
    "F067": "γ",
    "F068": "η",
    "F069": "ι",
    "F06A": "ϕ",
    "F06B": "κ",
    "F06C": "λ",
    "F06D": "μ",
    "F06E": "η",
    "F06F": "ο",
    "F070": "π",
    "F071": "θ",
    "F072": "ρ",
    "F073": "σ",
    "F074": "τ",
    "F075": "υ",
    "F076": "ϖ",
    "F077": "ω",
    "F078": "ξ",
    "F079": "ψ",
    "F07A": "ζ",
}

# 接受修订视图下需要跳过的元素（被删除/移出的内容、批注标记、属性等）。
_SKIP_TAGS = {
    qn("w:del"),
    qn("w:moveFrom"),
    qn("w:delText"),
    qn("w:commentRangeStart"),
    qn("w:commentRangeEnd"),
    qn("w:proofErr"),
    qn("w:bookmarkStart"),
    qn("w:bookmarkEnd"),
    qn("w:pPr"),
    qn("w:rPr"),
    qn("w:commentReference"),
}

# 需要展开（保留其中可见内容）的容器元素。
_WRAPPER_TAGS = {
    qn("w:ins"),
    qn("w:moveTo"),
    qn("w:hyperlink"),
    qn("w:smartTag"),
    qn("w:sdt"),
    qn("w:sdtContent"),
    qn("w:fldSimple"),
    qn("w:customXml"),
}

# 块级容器：正文 / 表格行 / 单元格中可能包裹段落、表格或行的内容控件与修订容器。
_BLOCK_WRAPPER_TAGS = {
    qn("w:ins"),
    qn("w:moveTo"),
    qn("w:hyperlink"),
    qn("w:smartTag"),
    qn("w:sdt"),
    qn("w:sdtContent"),
    qn("w:fldSimple"),
    qn("w:customXml"),
}

_OMATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_OMATH_TAGS = {f"{{{_OMATH_NS}}}oMath", f"{{{_OMATH_NS}}}oMathPara"}
_OMATH_TEXT_TAG = f"{{{_OMATH_NS}}}t"


# ---------------------------------------------------------------------------
# 格式嗅探
# ---------------------------------------------------------------------------

def _check_docx_format(path: Path) -> None:
    """按文件头校验真实格式，避免把老式 .doc 误当作 .docx 解析。"""
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(OLE2_MAGIC):
        raise ValueError(
            f"文件「{path.name}」实际是旧版 Word 二进制文档（.doc / OLE2），不是真正的 .docx。\n"
            "请用 Word 或 WPS 打开该文件，另存为 .docx 格式后重试。"
        )
    if not head.startswith(ZIP_MAGIC) or not zipfile.is_zipfile(path):
        raise ValueError(
            f"文件「{path.name}」不是有效的 .docx（缺少 ZIP 文件签名 PK\\x03\\x04 或 ZIP 包已损坏）。\n"
            "请用 Word 或 WPS 打开该文件，另存为 .docx 格式后重试。"
        )


# ---------------------------------------------------------------------------
# 内容类型缺失兼容（如 WPS 保存后残留的 docProps/thumbnail.）
# ---------------------------------------------------------------------------

_CONTENT_TYPES_PART = "[Content_Types].xml"
_OPC_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

# 仅在 [Content_Types].xml 缺少声明时使用的扩展名兜底；其余部件用
# application/octet-stream，避免 python-docx 在打开包时直接 KeyError。
_EXTENSION_FALLBACK_CONTENT_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "webp": "image/webp",
    "emf": "image/x-emf",
    "wmf": "image/x-wmf",
    "svg": "image/svg+xml",
}


def _content_type_part_key(partname: str) -> str:
    return unquote(str(partname or "")).replace("\\", "/").lstrip("/").lower()


def _find_content_type_gaps(source: Path) -> list[str]:
    """列出包中缺少 [Content_Types].xml 声明的部件名（以 ``/`` 开头）。

    典型场景：WPS 保存文档后留下 0 字节的 ``docProps/thumbnail.`` 部件（结尾带点、
    无扩展名），关系仍指向它却没有对应 Override，python-docx 打开时会抛出
    ``KeyError: no content type for partname ...``。
    """
    gaps: list[str] = []
    try:
        with zipfile.ZipFile(source) as zf:
            types_root = etree.fromstring(zf.read(_CONTENT_TYPES_PART))
            defaults: set[str] = set()
            overrides: set[str] = set()
            for el in types_root:
                local = etree.QName(el).localname
                if local == "Default":
                    ext = (el.get("Extension") or "").strip().lower()
                    if ext:
                        defaults.add(ext)
                elif local == "Override":
                    key = _content_type_part_key(el.get("PartName") or "")
                    if key:
                        overrides.add(key)
            for info in zf.infolist():
                name = info.filename
                if name.endswith("/") or name == _CONTENT_TYPES_PART:
                    continue
                # .rels 部件由关系解析路径读取，不参与 content-type 查表。
                if name.lower().endswith(".rels"):
                    continue
                # 与 python-docx 的 PackURI.ext 一致：posixpath.splitext 后去点。
                ext = posixpath.splitext("/" + name.lstrip("/"))[1][1:].lower()
                if (ext and ext in defaults) or _content_type_part_key(name) in overrides:
                    continue
                gaps.append("/" + name.lstrip("/"))
    except (KeyError, zipfile.BadZipFile, etree.XMLSyntaxError):
        return []
    return gaps


def _build_content_types_repaired_stream(source: Path, gaps: list[str]) -> io.BytesIO:
    """在内存中为缺失内容类型的部件补建 Override 并返回修好的 docx 字节流。"""
    with zipfile.ZipFile(source) as zin:
        types_root = etree.fromstring(zin.read(_CONTENT_TYPES_PART))
        for partname in gaps:
            override = etree.SubElement(types_root, f"{{{_OPC_CONTENT_TYPES_NS}}}Override")
            override.set("PartName", partname)
            ext = posixpath.splitext(partname)[1][1:].lower()
            override.set(
                "ContentType",
                _EXTENSION_FALLBACK_CONTENT_TYPES.get(ext, "application/octet-stream"),
            )
        new_types = etree.tostring(
            types_root, xml_declaration=True, encoding="UTF-8", standalone=True
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                payload = (
                    new_types
                    if info.filename == _CONTENT_TYPES_PART
                    else zin.read(info.filename)
                )
                zout.writestr(info, payload)
    buf.seek(0)
    return buf


def open_docx_document(source: str | Path):
    """用 python-docx 打开 .docx；对 [Content_Types].xml 缺项做内存级兼容修复。

    正常文档不复制、不改写，直接由 ``Document(path)`` 打开；只有 python-docx
    因缺少部件内容类型而抛 ``KeyError`` 时，才在内存中补齐 Override 后重试。
    原稿文件始终只读，正文与关系内容不会被修改。
    """
    src = Path(source)
    try:
        return Document(str(src))
    except KeyError:
        gaps = _find_content_type_gaps(src)
        if not gaps:
            raise
        stream = _build_content_types_repaired_stream(src, gaps)
        try:
            return Document(stream)
        finally:
            stream.close()


# ---------------------------------------------------------------------------
# run / 段落 / 公式 / 符号
# ---------------------------------------------------------------------------

def _decode_symbol_el(sym_el) -> str:
    """解析 ``<w:sym w:font="..." w:char="..."/>`` 为可读字符。"""
    char_hex = (sym_el.get(qn("w:char")) or "").strip().upper()
    if char_hex in _SYMBOL_CHAR_MAP:
        return _SYMBOL_CHAR_MAP[char_hex]
    if char_hex:
        try:
            code = int(char_hex, 16)
            if 0x20 <= code <= 0x7E:
                return chr(code)
            if 0xF020 <= code <= 0xF07E:
                return chr(code - 0xF000)
        except ValueError:
            pass
    return ""


def _extract_run_text(r_el) -> str:
    """提取单个 ``<w:r>`` 在接受修订视图下的可见文本（跳过 w:delText）。"""
    parts: list[str] = []
    for child in r_el:
        tag = child.tag
        if tag == qn("w:t"):
            if child.text:
                parts.append(child.text)
        elif tag == qn("w:tab"):
            parts.append("\t")
        elif tag in (qn("w:br"), qn("w:cr")):
            parts.append("\n")
        elif tag == qn("w:noBreakHyphen"):
            parts.append("-")
        elif tag == qn("w:sym"):
            parts.append(_decode_symbol_el(child))
        # w:delText, w:rPr, w:commentReference, w:instrText 等跳过
    return "".join(parts)


def _extract_omath_text(math_el) -> str:
    """递归提取 OMML 公式元素内所有 ``<m:t>`` 文本。"""
    return "".join(node.text for node in math_el.iter() if node.tag == _OMATH_TEXT_TAG and node.text)


def iter_visible_runs(p_el) -> list[tuple[Any, str]]:
    """按接受修订视图收集段落内所有可见 ``<w:r>`` 及其文本。

    跳过 ``<w:del>`` / ``<w:moveFrom>``，进入 ``<w:ins>`` / ``<w:moveTo>`` /
    ``<w:hyperlink>`` 等容器。供文本提取与批注锚定共用，确保 run 边界完全一致。
    """
    runs: list[tuple[Any, str]] = []

    def _walk(container) -> None:
        for child in container:
            tag = child.tag
            if tag in _SKIP_TAGS or tag in _OMATH_TAGS:
                continue
            if tag == qn("w:r"):
                runs.append((child, _extract_run_text(child)))
            elif tag in _WRAPPER_TAGS:
                _walk(child)

    _walk(p_el)
    return runs


def extract_paragraph_accepted(p_el) -> dict[str, Any]:
    """提取单个 ``<w:p>`` 接受修订后的全文及段落内修订计数。"""
    text_parts: list[str] = []
    rev_stats = {
        "ins_count": 0,
        "del_count": 0,
        "move_to_count": 0,
        "move_from_count": 0,
    }

    def _walk(container) -> None:
        for child in container:
            tag = child.tag
            if tag == qn("w:del"):
                rev_stats["del_count"] += 1
                continue
            if tag == qn("w:moveFrom"):
                rev_stats["move_from_count"] += 1
                continue
            if tag in _SKIP_TAGS:
                continue
            if tag == qn("w:r"):
                text_parts.append(_extract_run_text(child))
            elif tag in _OMATH_TAGS:
                math_text = _extract_omath_text(child)
                if math_text:
                    text_parts.append(math_text)
            elif tag in _WRAPPER_TAGS:
                if tag == qn("w:ins"):
                    rev_stats["ins_count"] += 1
                elif tag == qn("w:moveTo"):
                    rev_stats["move_to_count"] += 1
                _walk(child)

    _walk(p_el)
    return {"text": "".join(text_parts), "revisions": rev_stats}


# ---------------------------------------------------------------------------
# 编号
# ---------------------------------------------------------------------------

def _get_part_xml_element(part):
    """安全获取 OPC Part 的 XML 根元素（兼容 XmlPart._element 与普通 Part.blob）。"""
    element = getattr(part, "_element", None)
    if element is not None:
        return element
    try:
        element = part.element
    except Exception:
        element = None
    if element is not None and hasattr(element, "tag"):
        return element
    blob = getattr(part, "blob", None)
    if blob:
        return etree.fromstring(blob)
    return None


def _get_related_part_root(doc, keyword: str, source_path: Path | None = None):
    """按关系类型关键字（numbering / footnotes / comments）找到对应 XML 根元素。

    关系缺失时回退到约定部件名 ``word/<keyword>.xml``（容错手工拼装/非规范包）。
    """
    try:
        for rel in doc.part.rels.values():
            reltype = str(getattr(rel, "reltype", "") or "").lower()
            if keyword in reltype and not getattr(rel, "is_external", False):
                element = _get_part_xml_element(rel.target_part)
                if element is not None:
                    return element
    except Exception:
        pass
    if source_path is not None:
        try:
            with zipfile.ZipFile(source_path) as zf:
                return etree.fromstring(zf.read(f"word/{keyword}.xml"))
        except Exception:
            return None
    return None


def _load_numbering_defs(
    doc, source_path: Path | None = None
) -> dict[str, dict[int, tuple[str, str, int]]]:
    """解析 numbering.xml，返回 ``{numId: {ilvl: (numFmt, lvlText, start)}}``。"""
    defs: dict[str, dict[int, tuple[str, str, int]]] = {}
    try:
        numbering_el = _get_related_part_root(doc, "numbering", source_path)
        if numbering_el is None:
            return defs
        abstract: dict[str, dict[int, tuple[str, str, int]]] = {}
        for an in numbering_el.findall(qn("w:abstractNum")):
            aid = an.get(qn("w:abstractNumId"))
            lvls: dict[int, tuple[str, str, int]] = {}
            for lvl in an.findall(qn("w:lvl")):
                ilvl = lvl.get(qn("w:ilvl"))
                if ilvl is None:
                    continue
                fmt_el = lvl.find(qn("w:numFmt"))
                txt_el = lvl.find(qn("w:lvlText"))
                start_el = lvl.find(qn("w:start"))
                try:
                    start_val = int(start_el.get(qn("w:val"))) if start_el is not None else 1
                except (TypeError, ValueError):
                    start_val = 1
                lvls[int(ilvl)] = (
                    fmt_el.get(qn("w:val")) if fmt_el is not None else "decimal",
                    txt_el.get(qn("w:val")) if txt_el is not None else "%1.",
                    start_val,
                )
            if aid is not None:
                abstract[aid] = lvls
        for num in numbering_el.findall(qn("w:num")):
            nid = num.get(qn("w:numId"))
            ref_el = num.find(qn("w:abstractNumId"))
            if nid is None or ref_el is None or ref_el.get(qn("w:val")) not in abstract:
                continue
            lvls = dict(abstract[ref_el.get(qn("w:val"))])
            for ov in num.findall(qn("w:lvlOverride")):
                ilvl_attr = ov.get(qn("w:ilvl"))
                if ilvl_attr is None:
                    continue
                ilvl = int(ilvl_attr)
                if ilvl not in lvls:
                    continue
                override_lvl = ov.find(qn("w:lvl"))
                if override_lvl is not None:
                    fmt_el = override_lvl.find(qn("w:numFmt"))
                    txt_el = override_lvl.find(qn("w:lvlText"))
                    start_el = override_lvl.find(qn("w:start"))
                    fmt, txt, start_val = lvls[ilvl]
                    if fmt_el is not None and fmt_el.get(qn("w:val")):
                        fmt = fmt_el.get(qn("w:val"))
                    if txt_el is not None and txt_el.get(qn("w:val")) is not None:
                        txt = txt_el.get(qn("w:val"))
                    if start_el is not None:
                        try:
                            start_val = int(start_el.get(qn("w:val")))
                        except (TypeError, ValueError):
                            pass
                    lvls[ilvl] = (fmt, txt, start_val)
                so = ov.find(qn("w:startOverride"))
                if so is not None:
                    fmt, txt, _start = lvls[ilvl]
                    try:
                        lvls[ilvl] = (fmt, txt, int(so.get(qn("w:val"))))
                    except (TypeError, ValueError):
                        pass
            defs[nid] = lvls
    except Exception:
        return {}
    return defs


def _get_numpr(p_el) -> tuple[str, int] | None:
    """读取段落的 ``w:pPr/w:numPr``，返回 ``(numId, ilvl)``。"""
    try:
        pPr = p_el.find(qn("w:pPr"))
        if pPr is None:
            return None
        numPr = pPr.find(qn("w:numPr"))
        if numPr is None:
            return None
        numId_el = numPr.find(qn("w:numId"))
        if numId_el is None:
            return None
        numId = numId_el.get(qn("w:val"))
        if not numId or numId == "0":
            return None
        ilvl_el = numPr.find(qn("w:ilvl"))
        ilvl = int(ilvl_el.get(qn("w:val"))) if ilvl_el is not None else 0
        return (numId, ilvl)
    except Exception:
        return None


def _int_to_roman(number: int) -> str:
    if number <= 0:
        return str(number)
    table = [
        (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
        (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
        (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
    ]
    out: list[str] = []
    remaining = number
    for value, symbol in table:
        while remaining >= value:
            out.append(symbol)
            remaining -= value
    return "".join(out)


def _format_number(number: int, fmt: str) -> str | None:
    """按 Word ``w:numFmt`` 渲染单个编号数字；不支持的格式返回 None。"""
    if fmt == "decimal":
        return str(number)
    if fmt == "decimalZero":
        return f"{number:02d}" if number >= 0 else str(number)
    if fmt in ("lowerLetter", "upperLetter"):
        if number <= 0:
            return str(number)
        letter = chr(ord("a") + (number - 1) % 26)
        rendered = letter * ((number - 1) // 26 + 1)
        return rendered.upper() if fmt == "upperLetter" else rendered
    if fmt in ("lowerRoman", "upperRoman"):
        rendered = _int_to_roman(number)
        return rendered.lower() if fmt == "lowerRoman" else rendered
    return None


def _render_num_prefix(
    numId: str,
    ilvl: int,
    defs: dict[str, dict[int, tuple[str, str, int]]],
    counters: dict[tuple[str, int], int],
) -> str | None:
    """渲染自动编号前缀（如 ``1.1``、``[1]``、``(1)``），不渲染 bullet 等非数字样式。"""
    lvls = defs.get(numId)
    if not lvls or ilvl not in lvls:
        return None
    fmt, lvltext, start = lvls[ilvl]
    if _format_number(1, fmt) is None:
        return None
    key = (numId, ilvl)
    counters[key] = counters.get(key, start - 1) + 1
    for k in [k for k in counters if k[0] == numId and k[1] > ilvl]:
        del counters[k]
    if not lvltext or "%" not in lvltext:
        rendered = _format_number(counters[key], fmt)
        return f"{rendered}." if rendered is not None else None

    def _sub(match: re.Match[str]) -> str:
        lvl_idx = int(match.group(1)) - 1
        lvl_def = lvls.get(lvl_idx)
        if lvl_def is None:
            return match.group(0)
        lfmt, _ltxt, lstart = lvl_def
        ck = (numId, lvl_idx)
        if ck not in counters:
            counters[ck] = lstart
        rendered = _format_number(counters[ck], lfmt)
        if rendered is None:
            return match.group(0)
        return rendered

    return re.sub(r"%([1-9])", _sub, lvltext)


def _merge_num_prefix(prefix: str | None, text: str) -> str:
    """若原文已包含同形编号前缀则不重复拼接。"""
    if not prefix:
        return text
    stripped_p = prefix.strip()
    if text.startswith(stripped_p):
        return text
    if stripped_p.startswith("[") and re.match(r"^\[\d+\]", text):
        return text
    return f"{stripped_p} {text}"


# ---------------------------------------------------------------------------
# 块级遍历 / 表格
# ---------------------------------------------------------------------------

def _iter_block_elements(container, *, include_tables: bool = True) -> Iterator[tuple[str, Any]]:
    """按文档顺序产出容器内的 ``("p", p_el)`` / ``("tbl", tbl_el)``。

    会展开 ``w:sdt`` / ``w:ins`` 等块级容器，跳过 ``w:del`` / ``w:moveFrom``。
    """
    for child in container:
        tag = child.tag
        if tag == qn("w:p"):
            yield ("p", child)
        elif tag == qn("w:tbl"):
            if include_tables:
                yield ("tbl", child)
        elif tag in _BLOCK_WRAPPER_TAGS:
            yield from _iter_block_elements(child, include_tables=include_tables)


def _iter_table_rows(tbl_el) -> Iterator[Any]:
    """产出自表格中可见的行（跳过行级修订标记为删除/移出的行）。"""
    for child in tbl_el:
        if child.tag == qn("w:tr"):
            trPr = child.find(qn("w:trPr"))
            if trPr is not None and (
                trPr.find(qn("w:del")) is not None or trPr.find(qn("w:moveFrom")) is not None
            ):
                continue
            yield child
        elif child.tag in _BLOCK_WRAPPER_TAGS:
            yield from _iter_table_rows(child)


def _iter_row_cells(tr_el) -> Iterator[Any]:
    """产出一行中的 ``<w:tc>``（展开行内内容控件等块级容器）。"""
    for child in tr_el:
        if child.tag == qn("w:tc"):
            yield child
        elif child.tag in _BLOCK_WRAPPER_TAGS:
            yield from _iter_row_cells(child)


def _iter_cell_paragraphs(tc_el) -> list[Any]:
    """取单元格内的段落（不进入嵌套表格）。"""
    return [
        el
        for kind, el in _iter_block_elements(tc_el, include_tables=False)
        if kind == "p"
    ]


def _tc_grid_span(tc_el) -> int:
    tcPr = tc_el.find(qn("w:tcPr"))
    if tcPr is None:
        return 1
    gs_el = tcPr.find(qn("w:gridSpan"))
    if gs_el is None:
        return 1
    try:
        return max(1, int(gs_el.get(qn("w:val")) or "1"))
    except (TypeError, ValueError):
        return 1


def _tc_v_merge(tc_el) -> str:
    tcPr = tc_el.find(qn("w:tcPr"))
    if tcPr is None:
        return "none"
    vm_el = tcPr.find(qn("w:vMerge"))
    if vm_el is None:
        return "none"
    return "restart" if vm_el.get(qn("w:val")) == "restart" else "continue"


def _iter_table_grid_cells(tbl_el) -> Iterator[tuple[int, int, Any, int]]:
    """按网格顺序产出 ``(row, col_start, tc_el, col_span)``（均为 1 起始）。"""
    for r_idx, tr_el in enumerate(_iter_table_rows(tbl_el), start=1):
        col_cursor = 1
        for tc_el in _iter_row_cells(tr_el):
            span = _tc_grid_span(tc_el)
            yield (r_idx, col_cursor, tc_el, span)
            col_cursor += span


def _extract_table_accepted(
    tbl_el,
    table_id: str,
    table_index: int,
    num_defs: dict[str, dict[int, tuple[str, str, int]]],
    num_counters: dict[tuple[str, int], int],
) -> dict[str, Any]:
    """解析单个表格为接受修订后的矩形网格与物理单元格列表。

    * ``rows``：展开 ``gridSpan`` / ``vMerge`` 后的规则网格；合并值只放在起始格，
      被合并占位的格子为空字符串，避免重复值。
    * ``cells``：真实 ``<w:tc>`` 的列表，``col`` 为其网格起始列（1 起始）。
    """
    raw_rows: list[list[tuple[int, str]]] = []
    cells_out: list[dict[str, Any]] = []
    max_cols = 0

    for r_idx, tr_el in enumerate(_iter_table_rows(tbl_el), start=1):
        row_cells: list[tuple[int, str]] = []
        col_cursor = 1
        for tc_el in _iter_row_cells(tr_el):
            span = _tc_grid_span(tc_el)
            v_merge = _tc_v_merge(tc_el)

            cell_para_texts: list[str] = []
            for p_el in _iter_cell_paragraphs(tc_el):
                res = extract_paragraph_accepted(p_el)
                p_txt = res["text"].strip()
                numpr = _get_numpr(p_el)
                if numpr:
                    pref = _render_num_prefix(numpr[0], numpr[1], num_defs, num_counters)
                    if p_txt:
                        p_txt = _merge_num_prefix(pref, p_txt)
                if p_txt:
                    cell_para_texts.append(p_txt)

            cell_text = " / ".join(cell_para_texts)
            if v_merge == "continue":
                # 纵向合并的延续格不重复输出合并值。
                cell_text = ""

            cells_out.append(
                {
                    "id": f"{table_id}:R{r_idx}:C{col_cursor}",
                    "row": r_idx,
                    "col": col_cursor,
                    "text": cell_text,
                }
            )
            row_cells.append((col_cursor, cell_text))
            col_cursor += span

        max_cols = max(max_cols, col_cursor - 1)
        raw_rows.append(row_cells)

    rows: list[list[str]] = []
    for row_cells in raw_rows:
        grid_row = [""] * max_cols
        for col_start, text in row_cells:
            idx = col_start - 1
            if 0 <= idx < max_cols:
                grid_row[idx] = text
        rows.append(grid_row)

    return {
        "id": table_id,
        "table_index": table_index,
        "row_count": len(rows),
        "column_count": max_cols,
        "rows": rows,
        "cells": cells_out,
    }


def iter_body_blocks(doc) -> Iterator[tuple[str, str, Any, dict[str, Any] | None]]:
    """按文档顺序产出主体内可见块。

    产出 ``("p", "P001", p_el, {"text": ..., "revisions": ...})`` 或
    ``("tbl", "T001", tbl_el, None)``；空白段落不占 ``P###`` 编号。
    供文本提取与批注锚定共用。
    """
    body = doc.element.body
    p_seq = 0
    t_seq = 0
    for kind, el in _iter_block_elements(body):
        if kind == "p":
            res = extract_paragraph_accepted(el)
            if res["text"].strip():
                p_seq += 1
                yield ("p", f"P{p_seq:03d}", el, res)
        else:
            t_seq += 1
            yield ("tbl", f"T{t_seq:03d}", el, None)


# ---------------------------------------------------------------------------
# 脚注 / 既有批注 / 修订摘要
# ---------------------------------------------------------------------------

def _extract_footnotes_accepted(
    doc, source_path: Path | None = None
) -> list[dict[str, str]]:
    """提取真实脚注文本（过滤 separator / continuationSeparator）。"""
    footnotes: list[dict[str, str]] = []
    try:
        fn_root = _get_related_part_root(doc, "footnotes", source_path)
        if fn_root is None:
            return footnotes
        for fn in fn_root.findall(qn("w:footnote")):
            fn_type = fn.get(qn("w:type")) or ""
            if fn_type in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            fn_id = fn.get(qn("w:id")) or ""
            texts: list[str] = []
            for kind, p_el in _iter_block_elements(fn, include_tables=False):
                if kind != "p":
                    continue
                t = extract_paragraph_accepted(p_el)["text"].strip()
                if t:
                    texts.append(t)
            joined = " ".join(texts).strip()
            if joined:
                footnotes.append({"id": f"FN{fn_id}", "text": joined})
    except Exception:
        pass
    return footnotes


def _extract_existing_comments(
    doc, source_path: Path | None = None
) -> list[dict[str, str]]:
    """提取原稿既有批注（接受修订视图）。"""
    comments_out: list[dict[str, str]] = []
    try:
        comments_root = _get_related_part_root(doc, "comments", source_path)
        if comments_root is None:
            return comments_out
        for idx, comment_el in enumerate(comments_root.findall(qn("w:comment")), start=1):
            cid = comment_el.get(qn("w:id"))
            author = comment_el.get(qn("w:author")) or ""
            texts: list[str] = []
            for kind, p_el in _iter_block_elements(comment_el, include_tables=False):
                if kind != "p":
                    continue
                t = extract_paragraph_accepted(p_el)["text"].strip()
                if t:
                    texts.append(t)
            comments_out.append(
                {
                    "id": str(cid) if cid is not None else str(idx),
                    "author": author,
                    "text": "\n".join(texts),
                }
            )
    except Exception:
        pass
    return comments_out


def _scan_revisions(body_el) -> dict[str, Any]:
    """扫描正文中的修订标记，统计插入/删除数量与作者。"""
    ins_tag = qn("w:ins")
    del_tag = qn("w:del")
    move_to_tag = qn("w:moveTo")
    move_from_tag = qn("w:moveFrom")
    ins_count = 0
    del_count = 0
    move_to_count = 0
    move_from_count = 0
    authors: list[str] = []
    for el in body_el.iter():
        tag = el.tag
        if tag == ins_tag:
            ins_count += 1
        elif tag == del_tag:
            del_count += 1
        elif tag == move_to_tag:
            move_to_count += 1
        elif tag == move_from_tag:
            move_from_count += 1
        else:
            continue
        author = el.get(qn("w:author"))
        if author and author not in authors:
            authors.append(author)
    return {
        "has_revisions": bool(ins_count or del_count or move_to_count or move_from_count),
        "ins_count": ins_count,
        "del_count": del_count,
        "authors": authors,
    }


# ---------------------------------------------------------------------------
# 主提取入口
# ---------------------------------------------------------------------------

def extract_accepted_docx(path: str | Path) -> dict[str, Any]:
    """解析 .docx 为接受修订后的结构化数据（见模块 docstring）。"""
    src = Path(path)
    _check_docx_format(src)
    doc = open_docx_document(src)

    num_defs = _load_numbering_defs(doc, src)
    num_counters: dict[tuple[str, int], int] = {}

    blocks: list[dict[str, Any]] = []
    paragraphs: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    plain_lines: list[str] = []

    for kind, block_id, el, pre_res in iter_body_blocks(doc):
        if kind == "p":
            txt = pre_res["text"].strip() if pre_res else ""
            numpr = _get_numpr(el)
            if numpr:
                pref = _render_num_prefix(numpr[0], numpr[1], num_defs, num_counters)
                txt = _merge_num_prefix(pref, txt)
            paragraphs.append({"id": block_id, "index": len(paragraphs), "text": txt})
            blocks.append({"id": block_id, "kind": "paragraph", "text": txt})
            plain_lines.append(txt)
        else:
            table_index = len(tables) + 1
            t_obj = _extract_table_accepted(
                el, block_id, table_index, num_defs, num_counters
            )
            tables.append(t_obj)
            table_text = "\n".join("\t".join(row) for row in t_obj["rows"])
            table_block = {
                "id": block_id,
                "kind": "table",
                "text": table_text,
                **{k: v for k, v in t_obj.items() if k != "id"},
            }
            blocks.append(table_block)
            plain_lines.append(table_text)

    footnotes = _extract_footnotes_accepted(doc, src)
    existing_comments = _extract_existing_comments(doc, src)
    revisions = _scan_revisions(doc.element.body)

    data: dict[str, Any] = {
        "path": str(src),
        "blocks": blocks,
        "paragraphs": paragraphs,
        "tables": tables,
        "footnotes": footnotes,
        "existing_comments": existing_comments,
        "revisions": revisions,
        "plain_text": "\n".join(plain_lines),
        "markdown_view": "",
    }
    data["markdown_view"] = _render_markdown_view(data)
    return data


# ---------------------------------------------------------------------------
# Markdown 视图
# ---------------------------------------------------------------------------

def _md_cell(text: str) -> str:
    if not text:
        return ""
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "<br>")
    )


def _render_markdown_view(data: dict[str, Any]) -> str:
    """渲染含 ``P###`` / ``T###`` 编号的结构化 Markdown 视图。"""
    lines: list[str] = []
    for blk in data["blocks"]:
        if blk["kind"] == "paragraph":
            lines.append(f"[{blk['id']}] {blk['text']}")
            lines.append("")
        else:
            cols = blk["column_count"]
            lines.append(f"[{blk['id']}] 表格（{blk['row_count']} 行 × {cols} 列）")
            lines.append("")
            if cols > 0:
                lines.append("| 行\\列 | " + " | ".join(f"C{i}" for i in range(1, cols + 1)) + " |")
                lines.append("| --- | " + " | ".join("---" for _ in range(cols)) + " |")
                for r_idx, row in enumerate(blk["rows"], start=1):
                    lines.append(f"| R{r_idx} | " + " | ".join(_md_cell(c) for c in row) + " |")
            if blk.get("cells"):
                lines.append("")
                lines.append("单元格编号：" + "、".join(c["id"] for c in blk["cells"]))
            lines.append("")

    if data["footnotes"]:
        lines.append("## 脚注")
        for fn in data["footnotes"]:
            lines.append(f"[{fn['id']}] {fn['text']}")
        lines.append("")

    if data["existing_comments"]:
        lines.append("## 原稿既有批注")
        for c in data["existing_comments"]:
            lines.append(f"[Comment#{c['id']} {c['author']}] {c['text']}")
        lines.append("")

    if not lines:
        return ""
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# 确定性全文检索
# ---------------------------------------------------------------------------

def _normalize_search_text(text: str) -> tuple[str, list[int]]:
    """大小写折叠并移除所有空白，返回规范化文本与每个字符的原文本下标。"""
    chars: list[str] = []
    indices: list[int] = []
    for idx, ch in enumerate(text):
        if ch.isspace():
            continue
        for folded in ch.casefold():
            chars.append(folded)
            indices.append(idx)
    return "".join(chars), indices


def _normalize_search_query(query: str) -> str:
    return "".join(ch.casefold() for ch in query if not ch.isspace())


def _make_snippet(text: str, start: int, end: int, width: int = 160) -> str:
    if len(text) <= width:
        return text
    if end - start >= width:
        return text[start:start + width]
    context = (width - (end - start)) // 2
    begin = max(0, start - context)
    finish = min(len(text), begin + width)
    begin = max(0, finish - width)
    return text[begin:finish]


def search_accepted_text(doc_data: dict[str, Any], queries: list[str]) -> dict[str, Any]:
    """在接受修订后的正文段落、表格单元格与脚注中检索关键词。

    * 匹配忽略大小写与全部空白（即 ``BMI 24`` 可命中 ``bmi  24``）。
    * ``count`` 为命中总出现次数（同一位置多次出现分别计数）。
    * ``matches`` 每个命中位置只列一条，``snippet`` 为命中处附近最多 160 字符。
    * 结果与查询顺序一一对应；空白查询跳过。
    """
    corpus: list[tuple[str, str]] = []
    for p in doc_data.get("paragraphs", []) or []:
        text = p.get("text") or ""
        if text:
            corpus.append((str(p.get("id", "")), text))
    for table in doc_data.get("tables", []) or []:
        for cell in table.get("cells", []) or []:
            text = cell.get("text") or ""
            if text:
                corpus.append((str(cell.get("id", "")), text))
    for fn in doc_data.get("footnotes", []) or []:
        text = fn.get("text") or ""
        if text:
            corpus.append((str(fn.get("id", "")), text))

    normalized_corpus: list[tuple[str, str, str, list[int]]] = []
    for location, text in corpus:
        norm_text, index_map = _normalize_search_text(text)
        normalized_corpus.append((location, text, norm_text, index_map))

    results: dict[str, Any] = {}
    for raw_query in queries or []:
        if not isinstance(raw_query, str):
            continue
        query = raw_query.strip()
        if not query:
            continue
        norm_query = _normalize_search_query(query)
        if not norm_query:
            continue

        total = 0
        matches: list[dict[str, str]] = []
        for location, text, norm_text, index_map in normalized_corpus:
            positions: list[int] = []
            cursor = 0
            while True:
                pos = norm_text.find(norm_query, cursor)
                if pos == -1:
                    break
                positions.append(pos)
                cursor = pos + len(norm_query)
            if not positions:
                continue
            total += len(positions)
            first = positions[0]
            orig_start = index_map[first]
            orig_end = index_map[first + len(norm_query) - 1] + 1
            matches.append(
                {
                    "location": location,
                    "snippet": _make_snippet(text, orig_start, orig_end),
                }
            )
        results[query] = {"count": total, "matches": matches}
    return results
