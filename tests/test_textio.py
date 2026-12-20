from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from zhproof.textio import UnsupportedFormatError, extract


class TextIoTests(unittest.TestCase):
    def test_utf8_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.txt"
            path.write_text("中文校对,测试。", encoding="utf-8")
            document = extract(path)
            self.assertEqual(document.kind, "text")
            self.assertIn("中文校对", document.text)
            self.assertEqual(document.warnings, [])

    def test_gb18030_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.txt"
            path.write_bytes("中文校对测试。".encode("gb18030"))
            document = extract(path)
            self.assertIn("中文校对测试", document.text)

    def test_unsupported_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.doc"
            path.write_bytes(b"\x00\x01")
            with self.assertRaises(UnsupportedFormatError):
                extract(path)

    def test_docx_extraction(self):
        try:
            import docx
        except ModuleNotFoundError:
            self.skipTest("未安装 python-docx")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.docx"
            document = docx.Document()
            document.add_paragraph("第一段：既使")
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "表格内容"
            table.cell(0, 1).text = "另一个单元格"
            document.save(str(path))

            extracted = extract(path)
            self.assertEqual(extracted.kind, "docx")
            self.assertIn("第一段", extracted.text)
            self.assertIn("表格内容", extracted.text)


if __name__ == "__main__":
    unittest.main()
