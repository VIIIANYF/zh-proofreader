from __future__ import annotations

import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from zhproof.textio import TextExtractionError, extract

try:
    from docx import Document
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from lxml import etree

    from zhproof.docx_accepted import (
        extract_accepted_docx,
        iter_body_blocks,
        iter_visible_runs,
        search_accepted_text,
    )
    from zhproof.docx_comments import add_comments_to_docx

    HAVE_DOCX = True
except ModuleNotFoundError:  # pragma: no cover - 可选依赖缺失时跳过
    HAVE_DOCX = False

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def _inject_footnotes(path: Path, footnote_texts: list[str]) -> None:
    """向已保存的 .docx 追加 word/footnotes.xml 及其关系与内容类型。"""
    with zipfile.ZipFile(path) as zf:
        blobs = {name: zf.read(name) for name in zf.namelist()}

    items = [
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:t>separator</w:t>'
        "</w:r></w:p></w:footnote>"
    ]
    for idx, text in enumerate(footnote_texts, start=1):
        items.append(
            f'<w:footnote w:id="{idx}"><w:p><w:r><w:t>{xml_escape(text)}</w:t>'
            "</w:r></w:p></w:footnote>"
        )
    blobs["word/footnotes.xml"] = (
        f'<w:footnotes xmlns:w="{W_NS}">' + "".join(items) + "</w:footnotes>"
    ).encode("utf-8")

    rels = etree.fromstring(blobs["word/_rels/document.xml.rels"])
    used_ids = {el.get("Id") for el in rels}
    rid = "rIdZhproofFootnote1"
    while rid in used_ids:
        rid += "x"
    etree.SubElement(
        rels,
        f"{{{PKG_REL_NS}}}Relationship",
        Id=rid,
        Type=f"{R_NS}/footnotes",
        Target="footnotes.xml",
    )
    blobs["word/_rels/document.xml.rels"] = etree.tostring(
        rels, xml_declaration=True, encoding="UTF-8", standalone=True
    )

    content_types = etree.fromstring(blobs["[Content_Types].xml"])
    etree.SubElement(
        content_types,
        f"{{{CT_NS}}}Override",
        PartName="/word/footnotes.xml",
        ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
    )
    blobs["[Content_Types].xml"] = etree.tostring(
        content_types, xml_declaration=True, encoding="UTF-8", standalone=True
    )

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, blob in blobs.items():
            zf.writestr(name, blob)


def _inject_dangling_thumbnail(path: Path) -> None:
    """模拟 WPS 保存后遗留的坏缩略图部件：关系仍指向它，但无内容类型声明。"""
    with zipfile.ZipFile(path) as zf:
        blobs = {name: zf.read(name) for name in zf.namelist()}

    rels = etree.fromstring(blobs["_rels/.rels"])
    etree.SubElement(
        rels,
        f"{{{PKG_REL_NS}}}Relationship",
        Id="rIdZhproofBadThumb",
        Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
        Target="docProps/thumbnail.",
    )
    blobs["_rels/.rels"] = etree.tostring(
        rels, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    blobs["docProps/thumbnail."] = b""

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, blob in blobs.items():
            zf.writestr(name, blob)


def _replace_first_table_with_xml(doc, tbl_xml: str):
    old = doc.add_table(rows=1, cols=1)._tbl
    new = parse_xml(tbl_xml)
    old.addprevious(new)
    old.getparent().remove(old)
    return new


@unittest.skipUnless(HAVE_DOCX, "未安装 python-docx 或 lxml")
class DocxAcceptedTests(unittest.TestCase):
    def test_accepted_revisions_kept_and_deleted_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            p = doc.add_paragraph()
            p._p.append(
                parse_xml(
                    f'<w:ins {nsdecls("w")} w:id="1" w:author="张三" '
                    'w:date="2026-01-01T00:00:00Z"><w:r><w:t>插入保留</w:t></w:r></w:ins>'
                )
            )
            p._p.append(
                parse_xml(f'<w:r {nsdecls("w")}><w:t>普通文字</w:t></w:r>')
            )
            p._p.append(
                parse_xml(
                    f'<w:del {nsdecls("w")} w:id="2" w:author="李四" '
                    'w:date="2026-01-01T00:00:00Z"><w:r><w:delText>删除丢弃</w:delText>'
                    "</w:r></w:del>"
                )
            )
            p._p.append(
                parse_xml(
                    f'<w:hyperlink {nsdecls("w")} w:anchor="a">'
                    '<w:ins w:id="3" w:author="王五"><w:r><w:t>超链接插入</w:t></w:r></w:ins>'
                    "</w:hyperlink>"
                )
            )
            p._p.append(
                parse_xml(
                    f'<w:moveFrom {nsdecls("w")} w:id="4" w:author="赵六">'
                    "<w:r><w:delText>移出丢弃</w:delText></w:r></w:moveFrom>"
                )
            )
            p._p.append(
                parse_xml(
                    f'<w:moveTo {nsdecls("w")} w:id="5" w:author="赵六">'
                    "<w:r><w:t>移入保留</w:t></w:r></w:moveTo>"
                )
            )
            doc.add_paragraph("第二段。")
            path = Path(tmp) / "revisions.docx"
            doc.save(str(path))

            data = extract_accepted_docx(path)
            expected = "插入保留普通文字超链接插入移入保留"
            self.assertEqual(data["paragraphs"][0]["text"], expected)
            self.assertEqual(data["paragraphs"][0]["index"], 0)
            self.assertEqual(data["paragraphs"][1]["id"], "P002")
            self.assertNotIn("删除丢弃", data["plain_text"])
            self.assertNotIn("移出丢弃", data["plain_text"])
            self.assertEqual(data["blocks"][0], {"id": "P001", "kind": "paragraph", "text": expected})
            self.assertTrue(data["revisions"]["has_revisions"])
            self.assertEqual(data["revisions"]["ins_count"], 2)
            self.assertEqual(data["revisions"]["del_count"], 1)
            self.assertEqual(data["revisions"]["authors"], ["张三", "李四", "王五", "赵六"])

            # textio.extract 走同一套「接受修订」视图，并给出修订提示。
            extracted = extract(path)
            self.assertEqual(extracted.kind, "docx")
            self.assertIn("插入保留", extracted.text)
            self.assertIn("超链接插入", extracted.text)
            self.assertIn("移入保留", extracted.text)
            self.assertNotIn("删除丢弃", extracted.text)
            self.assertNotIn("移出丢弃", extracted.text)
            self.assertIn(
                "文档包含修订留痕（插入 2 处、删除 1 处），已按「接受所有修订」视图提取正文。",
                extracted.warnings,
            )
            self.assertEqual(data["markdown_view"].count("[P001]"), 1)

            # 公共辅助函数：文档顺序遍历与可见 run 映射。
            reopened = Document(str(path))
            blocks = list(iter_body_blocks(reopened))
            self.assertEqual([(b[0], b[1]) for b in blocks], [("p", "P001"), ("p", "P002")])
            runs = [text for _r, text in iter_visible_runs(blocks[0][2]) if text]
            self.assertEqual(runs, ["插入保留", "普通文字", "超链接插入", "移入保留"])

    def test_merged_cells_are_expanded_and_deduplicated(self):
        rows = [
            '<w:tr><w:tc><w:tcPr><w:tcW w:w="4000" w:type="dxa"/><w:gridSpan w:val="2"/>'
            "</w:tcPr><w:p><w:r><w:t>合并表头</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>值</w:t></w:r></w:p></w:tc></w:tr>",
            '<w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>'
            "<w:p><w:r><w:t>纵向合并</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>B1</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>C1</w:t></w:r></w:p></w:tc></w:tr>",
            '<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr>'
            "<w:p><w:r><w:t>重复延续值</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>B2</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>C2</w:t></w:r></w:p></w:tc></w:tr>",
            '<w:tr><w:tc><w:p><w:r><w:t>A4</w:t></w:r></w:p></w:tc>'
            "<w:tc><w:p><w:r><w:t>B3</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>C3</w:t></w:r></w:p></w:tc></w:tr>",
        ]
        tbl_xml = (
            f'<w:tbl {nsdecls("w")}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/>'
            '<w:gridCol w:w="2000"/></w:tblGrid>' + "".join(rows) + "</w:tbl>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("表前段落")
            _replace_first_table_with_xml(doc, tbl_xml)
            doc.add_paragraph("表后段落")
            path = Path(tmp) / "merged.docx"
            doc.save(str(path))

            data = extract_accepted_docx(path)
            self.assertEqual([b["id"] for b in data["blocks"]], ["P001", "T001", "P002"])
            self.assertEqual([b["kind"] for b in data["blocks"]], ["paragraph", "table", "paragraph"])
            table = data["tables"][0]
            self.assertEqual(table["id"], "T001")
            self.assertEqual(table["table_index"], 1)
            self.assertEqual(table["row_count"], 4)
            self.assertEqual(table["column_count"], 3)
            self.assertEqual(
                table["rows"],
                [
                    ["合并表头", "", "值"],
                    ["纵向合并", "B1", "C1"],
                    ["", "B2", "C2"],
                    ["A4", "B3", "C3"],
                ],
            )
            all_text = "\n".join("\t".join(row) for row in table["rows"])
            self.assertEqual(all_text.count("合并表头"), 1)
            self.assertEqual(all_text.count("纵向合并"), 1)
            self.assertNotIn("重复延续值", all_text)

            cell_ids = [c["id"] for c in table["cells"]]
            self.assertIn("T001:R1:C1", cell_ids)
            self.assertIn("T001:R1:C3", cell_ids)
            self.assertNotIn("T001:R1:C2", cell_ids)
            self.assertEqual(len(table["cells"]), 11)
            cell_by_id = {c["id"]: c for c in table["cells"]}
            self.assertEqual(cell_by_id["T001:R1:C1"], {"id": "T001:R1:C1", "row": 1, "col": 1, "text": "合并表头"})
            self.assertEqual(cell_by_id["T001:R1:C3"]["col"], 3)
            self.assertEqual(cell_by_id["T001:R3:C1"]["text"], "")

            # plain_text 与 markdown_view 同样不重复合并值。
            self.assertIn("合并表头\t\t值", data["plain_text"])
            self.assertIn("纵向合并\tB1\tC1", data["plain_text"])
            self.assertNotIn("重复延续值", data["plain_text"])
            self.assertIn("[T001]", data["markdown_view"])
            self.assertIn("T001:R1:C1", data["markdown_view"])
            self.assertEqual(data["markdown_view"].count("合并表头"), 1)
            self.assertIn(
                "表格内容已按读取顺序拼接为制表符分隔的文本，行列定位可能偏移。",
                extract(path).warnings,
            )

    def test_sym_and_math_decoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            p = doc.add_paragraph("符号与公式：")
            run = p.add_run("")
            for code in ("F063", "F0B1", "F0B4", "F0B3", "F0A3", "F061", "F06D"):
                sym = OxmlElement("w:sym")
                sym.set(qn("w:font"), "Symbol")
                sym.set(qn("w:char"), code)
                run._r.append(sym)

            omath = etree.SubElement(p._p, f"{{{M_NS}}}oMath")
            m_run = etree.SubElement(omath, f"{{{M_NS}}}r")
            m_text = etree.SubElement(m_run, f"{{{M_NS}}}t")
            m_text.text = "x+1"

            path = Path(tmp) / "symbols.docx"
            doc.save(str(path))
            data = extract_accepted_docx(path)
            self.assertEqual(data["paragraphs"][0]["text"], "符号与公式：c±×≥≤αμx+1")

    def test_numbering_rendered(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            num_el = doc.part.numbering_part.element

            def lvl_xml(ilvl: int, fmt: str, text: str) -> str:
                return (
                    f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="1"/>'
                    f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/></w:lvl>'
                )

            def add_numbering(num_id: int, lvls: list[str]) -> None:
                abstract = parse_xml(
                    f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{num_id}">'
                    + "".join(lvls)
                    + "</w:abstractNum>"
                )
                first_num = num_el.find(qn("w:num"))
                self.assertIsNotNone(first_num)
                first_num.addprevious(abstract)
                num_el.append(
                    parse_xml(
                        f'<w:num {nsdecls("w")} w:numId="{num_id}">'
                        f'<w:abstractNumId w:val="{num_id}"/></w:num>'
                    )
                )

            add_numbering(99, [lvl_xml(0, "decimal", "%1."), lvl_xml(1, "decimal", "%1.%2")])
            add_numbering(100, [lvl_xml(0, "decimal", "[%1]")])
            add_numbering(101, [lvl_xml(0, "decimal", "(%1)")])

            def add_numbered(text: str, num_id: int, ilvl: int = 0):
                para = doc.add_paragraph(text)
                para._p.get_or_add_pPr().append(
                    parse_xml(
                        f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{ilvl}"/>'
                        f'<w:numId w:val="{num_id}"/></w:numPr>'
                    )
                )

            add_numbered("一级条目", 99, 0)
            add_numbered("二级条目", 99, 1)
            add_numbered("参考文献甲", 100, 0)
            add_numbered("参考文献乙", 100, 0)
            add_numbered("附注甲", 101, 0)

            path = Path(tmp) / "numbering.docx"
            doc.save(str(path))
            data = extract_accepted_docx(path)
            self.assertEqual(
                [p["text"] for p in data["paragraphs"]],
                [
                    "1. 一级条目",
                    "1.1 二级条目",
                    "[1] 参考文献甲",
                    "[2] 参考文献乙",
                    "(1) 附注甲",
                ],
            )

    def test_fake_ole2_docx_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "legacy.docx"
            fake.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
            with self.assertRaises(ValueError) as ctx:
                extract_accepted_docx(fake)
            message = str(ctx.exception)
            self.assertIn("另存为", message)
            self.assertIn(".docx", message)

            with self.assertRaises(TextExtractionError) as textio_ctx:
                extract(fake)
            self.assertIn("另存为", str(textio_ctx.exception))

            not_zip = Path(tmp) / "not_a_zip.docx"
            not_zip.write_bytes(b"plain text, not a docx")
            with self.assertRaises(ValueError):
                extract_accepted_docx(not_zip)

            broken_zip = Path(tmp) / "broken.docx"
            broken_zip.write_bytes(b"PK\x03\x04" + b"not a real zip central directory")
            with self.assertRaises(ValueError):
                extract_accepted_docx(broken_zip)

    def test_search_accepted_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("血糖 控制目标 BMI 24.5")
            table = doc.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "血糖复查"
            table.cell(0, 1).text = "BMI  24.5 正常"
            doc.add_paragraph("复查血糖，血糖达标")
            path = Path(tmp) / "search.docx"
            doc.save(str(path))
            _inject_footnotes(path, ["脚注中的血糖说明"])

            data = extract_accepted_docx(path)
            self.assertEqual(data["footnotes"], [{"id": "FN1", "text": "脚注中的血糖说明"}])
            self.assertEqual(data["tables"][0]["cells"][1]["id"], "T001:R1:C2")

            result = search_accepted_text(data, ["血糖", "bmi 24.5", "不存在", "   "])
            self.assertEqual(result["血糖"]["count"], 5)
            self.assertEqual(
                [m["location"] for m in result["血糖"]["matches"]],
                ["P001", "P002", "T001:R1:C1", "FN1"],
            )
            self.assertEqual(result["血糖"]["matches"][1]["snippet"], "复查血糖，血糖达标")

            # 大小写不敏感 + 空白归一化。
            self.assertEqual(result["bmi 24.5"]["count"], 2)
            self.assertEqual(
                [m["location"] for m in result["bmi 24.5"]["matches"]],
                ["P001", "T001:R1:C2"],
            )
            self.assertEqual(result["不存在"], {"count": 0, "matches": []})
            self.assertNotIn("   ", result)

    def test_missing_content_type_thumbnail_part_is_tolerated(self):
        """缺失 thumbnail 内容类型（WPS 常见坏包）时，提取与批注导出仍可用且不改原稿。"""
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("正文第一段，保留原样。")
            doc.add_paragraph("正文第二段，用于验证提取与导出。")
            table = doc.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "列一"
            table.cell(0, 1).text = "列二"
            path = Path(tmp) / "缩略图缺内容类型.docx"
            doc.save(str(path))
            _inject_dangling_thumbnail(path)
            before = path.read_bytes()

            # 修复前：python-docx 直接打开必抛 KeyError（与线上报错一致）。
            with self.assertRaises(KeyError) as ctx:
                Document(str(path))
            self.assertIn("no content type", str(ctx.exception))
            self.assertIn("thumbnail.", str(ctx.exception))

            data = extract_accepted_docx(path)
            self.assertEqual(
                [p["text"] for p in data["paragraphs"]],
                ["正文第一段，保留原样。", "正文第二段，用于验证提取与导出。"],
            )
            self.assertEqual(data["tables"][0]["rows"], [["列一", "列二"]])

            text_doc = extract(path)
            self.assertIn("正文第一段", text_doc.text)
            self.assertEqual(path.read_bytes(), before)

            receipt = add_comments_to_docx(
                path,
                [
                    {
                        "id": "C01",
                        "target_id": "P001",
                        "anchor_text": "正文第一段",
                        "comment": "请核对。",
                    }
                ],
            )
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["total"], 1)
            self.assertEqual(path.read_bytes(), before)
            exported = Document(receipt["output_path"])
            self.assertEqual(
                [p.text for p in exported.paragraphs],
                ["正文第一段，保留原样。", "正文第二段，用于验证提取与导出。"],
            )

    def test_add_comments_preserves_existing_and_lifts_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("首段普通文本，用于兜底。")
            p2 = doc.add_paragraph()
            p2._p.append(parse_xml(f'<w:r {nsdecls("w")}><w:t>普通文字，</w:t></w:r>'))
            p2._p.append(
                parse_xml(
                    f'<w:ins {nsdecls("w")} w:id="1" w:author="张三" '
                    'w:date="2026-01-01T00:00:00Z"><w:r><w:t>修订插入的句子</w:t></w:r></w:ins>'
                )
            )
            p2._p.append(
                parse_xml(
                    f'<w:del {nsdecls("w")} w:id="2" w:author="李四" '
                    'w:date="2026-01-01T00:00:00Z"><w:r><w:delText>被删除的内容</w:delText>'
                    "</w:r></w:del>"
                )
            )
            doc.add_paragraph("第二段用于全局检索的正文。")
            p4 = doc.add_paragraph("已有批注锚定的段落")

            existing = doc.comments.add_comment(text="原稿已有批注", author="原审稿人", initials="原")
            run = p4.runs[0]
            start_marker = OxmlElement("w:commentRangeStart")
            start_marker.set(qn("w:id"), str(existing.comment_id))
            run._r.addprevious(start_marker)
            end_marker = OxmlElement("w:commentRangeEnd")
            end_marker.set(qn("w:id"), str(existing.comment_id))
            run._r.addnext(end_marker)

            src = Path(tmp) / "稿件.docx"
            doc.save(str(src))
            before = src.read_bytes()

            comments = [
                {
                    "id": "C01",
                    "target_id": "P002",
                    "anchor_text": "修订插入",
                    "comment": "针对插入文字的意见",
                    "author": "审稿专家",
                    "initials": "审",
                },
                {
                    "id": "C02",
                    "target_id": "P999",
                    "anchor_text": "全局检索的正文",
                    "comment": "全局命中",
                },
                {
                    "id": "C03",
                    "target_id": "P404",
                    "anchor_text": "完全不存在的锚点",
                    "comment": "兜底意见",
                },
                {
                    "id": "C04",
                    "target_id": "P004",
                    "anchor_text": "",
                    "comment": "整段批注",
                    "category": "结构",
                },
            ]
            receipt = add_comments_to_docx(src, comments)
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["total"], 4)
            self.assertEqual(receipt["anchored"], 4)
            self.assertEqual(len(receipt["fallbacks"]), 3)
            fallback_by_id = {f["id"]: f for f in receipt["fallbacks"]}
            self.assertEqual(fallback_by_id["C02"]["status"], "anchored_global_search")
            self.assertEqual(fallback_by_id["C02"]["anchored_location"], "P003")
            self.assertEqual(fallback_by_id["C03"]["status"], "fallback_title")
            self.assertEqual(fallback_by_id["C03"]["anchored_location"], "P001")
            self.assertEqual(fallback_by_id["C04"]["status"], "anchored_target_para")
            self.assertEqual(fallback_by_id["C04"]["anchored_location"], "P004")

            out_path = Path(receipt["output_path"])
            expected_out = src.with_name(f"{src.stem}_批注版.docx")
            self.assertEqual(out_path.resolve(), expected_out.resolve())
            self.assertTrue(out_path.is_file())
            self.assertEqual(out_path.resolve() != src.resolve(), True)
            self.assertEqual(src.read_bytes(), before)

            # 输出文档仍为接受修订视图，原有修订与既有批注都被保留。
            out_data = extract_accepted_docx(out_path)
            self.assertIn("修订插入的句子", out_data["plain_text"])
            self.assertNotIn("被删除的内容", out_data["plain_text"])
            self.assertEqual(out_data["revisions"]["ins_count"], 1)
            self.assertEqual(out_data["revisions"]["del_count"], 1)
            self.assertTrue(out_data["revisions"]["has_revisions"])

            comments_by_id = {c["id"]: c for c in out_data["existing_comments"]}
            self.assertEqual(len(comments_by_id), 5)
            self.assertEqual(comments_by_id["0"]["author"], "原审稿人")
            self.assertEqual(comments_by_id["0"]["text"], "原稿已有批注")
            self.assertEqual(comments_by_id["1"]["text"], "针对插入文字的意见")
            self.assertEqual(comments_by_id["2"]["text"], "全局命中")
            self.assertEqual(comments_by_id["3"]["text"], "[位置：P404] 兜底意见")
            self.assertEqual(comments_by_id["4"]["text"], "【结构】整段批注")
            self.assertEqual(max(int(cid) for cid in comments_by_id), 4)

            with zipfile.ZipFile(out_path) as zf:
                root = etree.fromstring(zf.read("word/document.xml"))
            self.assertEqual(len(list(root.iter(qn("w:ins")))), 1)
            self.assertEqual(len(list(root.iter(qn("w:del")))), 1)

            starts = {el.get(qn("w:id")): el for el in root.iter(qn("w:commentRangeStart"))}
            ends = {el.get(qn("w:id")): el for el in root.iter(qn("w:commentRangeEnd"))}
            self.assertEqual(len(starts), 5)
            self.assertEqual(len(ends), 5)
            for element in list(starts.values()) + list(ends.values()):
                self.assertEqual(element.getparent().tag, qn("w:p"))
            refs = list(root.iter(qn("w:commentReference")))
            # 原稿既有批注在样例里只有范围标记；本次新增的 4 条批注各带一个引用 run。
            self.assertEqual(len(refs), 4)
            self.assertEqual({ref.get(qn("w:id")) for ref in refs}, {"1", "2", "3", "4"})
            for ref in refs:
                self.assertEqual(ref.getparent().tag, qn("w:r"))
                self.assertEqual(ref.getparent().getparent().tag, qn("w:p"))

            # 精确锚定在 <w:ins> 内的批注：范围标记被提升为 <w:p> 直接子级，
            # 且范围恰好包住 <w:ins>，不会把 commentReference 困在修订容器里。
            self.assertEqual(starts["1"].getnext().tag, qn("w:ins"))
            self.assertEqual(ends["1"].getprevious().tag, qn("w:ins"))
            self.assertEqual(starts["1"].getparent().tag, qn("w:p"))
            self.assertEqual(ends["1"].getparent().tag, qn("w:p"))

            # 拒绝覆盖原稿；允许 explicit force_overwrite。
            with self.assertRaises(ValueError):
                add_comments_to_docx(src, [], output_path=src)
            self.assertEqual(src.read_bytes(), before)

            force_copy = Path(tmp) / "force.docx"
            shutil.copyfile(src, force_copy)
            before_force = force_copy.read_bytes()
            force_receipt = add_comments_to_docx(
                force_copy,
                [
                    {
                        "id": "F1",
                        "target_id": "P001",
                        "anchor_text": "首段普通文本",
                        "comment": "覆盖写入",
                    }
                ],
                output_path=force_copy,
                force_overwrite=True,
            )
            self.assertTrue(force_receipt["ok"])
            self.assertEqual(force_receipt["total"], 1)
            self.assertNotEqual(force_copy.read_bytes(), before_force)
            force_data = extract_accepted_docx(force_copy)
            self.assertIn("覆盖写入", [c["text"] for c in force_data["existing_comments"]])
            self.assertEqual(src.read_bytes(), before)

    def test_add_comments_to_table_cell(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Document()
            doc.add_paragraph("引言")
            table = doc.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "表格单元格甲"
            table.cell(0, 1).text = "表格单元格乙"
            src = Path(tmp) / "table.docx"
            doc.save(str(src))

            data = extract_accepted_docx(src)
            self.assertEqual(
                [c["id"] for c in data["tables"][0]["cells"]],
                ["T001:R1:C1", "T001:R1:C2"],
            )
            receipt = add_comments_to_docx(
                src,
                [
                    {
                        "id": "T1",
                        "target_id": "T001:R1:C1",
                        "anchor_text": "单元格甲",
                        "comment": "核对甲",
                    },
                    {
                        "id": "T2",
                        "target_id": "T001:R1:C2",
                        "anchor_text": "单元格乙",
                        "comment": "核对乙",
                    },
                ],
            )
            self.assertEqual(receipt["total"], 2)
            self.assertEqual(receipt["anchored"], 2)
            self.assertEqual(receipt["fallbacks"], [])
            out_data = extract_accepted_docx(Path(receipt["output_path"]))
            texts = [c["text"] for c in out_data["existing_comments"]]
            self.assertEqual(texts, ["核对甲", "核对乙"])


if __name__ == "__main__":
    unittest.main()
