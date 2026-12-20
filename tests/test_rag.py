"""本地 RAG 知识库（提取 / 分块 / 存储 / 混合检索）测试。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from zhproof.rag import RAGStore, chunk_text, extract_text_for_rag
from zhproof.rag.store import DEFAULT_DB_PATH

# 关键词词袋向量：每个关键词一维，命中次数即分量值（确定性 mock embedding）。
KEYWORDS = ("护理满意度", "持续性质量改进", "χ²检验", "nursing")


def keyword_embed(texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for text in texts:
        lowered = text.lower()
        vectors.append([float(lowered.count(k.lower())) for k in KEYWORDS])
    return vectors


def concept_embed(texts: list[str]) -> list[list[float]]:
    """语义 mock：同义改写（满意 / 患者体验、χ²检验 / 卡方检验）落到同一维。"""
    vectors: list[list[float]] = []
    for text in texts:
        lowered = text.lower()
        vec = [0.0, 0.0, 0.0, 0.0]
        if "满意" in text or "患者体验" in text:
            vec[0] = 1.0
        if "持续性质量改进" in text or "质量改进" in text:
            vec[1] = 1.0
        if "χ²检验" in lowered or "卡方检验" in text:
            vec[2] = 1.0
        if "nursing" in lowered:
            vec[3] = 1.0
        vectors.append(vec)
    return vectors


def failing_embed(texts: list[str]) -> list[list[float]]:
    raise RuntimeError("mock embedding service down")


SAMPLE_REPORT = """# 护理质量持续改进研究

## 一、资料与方法

2024 年 1 月至 6 月，选取某院住院患者 200 例作为研究对象。采用问卷调查法收集资料，问卷内容包括护理满意度、健康宣教知晓率与护理操作规范程度。共发放问卷 200 份，回收有效问卷 196 份，有效回收率为 98.0%。

### 1.1 统计学方法

采用 SPSS 26.0 软件进行统计分析。计量资料以均数±标准差表示，组间比较采用 t 检验；计数资料以率表示，采用 χ²检验。以 P<0.05 为差异有统计学意义。

## 二、结果

观察组患者护理满意度为 96.0%，显著高于对照组的 82.0%，差异有统计学意义（χ²=9.42，P<0.01）。实施持续性质量改进措施后，护理质量各项指标均有所提升。
"""

LEX_DOCS = {
    "满意度研究.txt": "一、资料与方法\n\n采用问卷调查法收集资料。住院病人的护理满意度得分为 95.2 分。\n",
    "质量改进.md": "## 二、质量改进\n\n科室实施持续性质量改进项目，优化护理流程，各项护理质量指标稳步提升。\n",
    "统计方法.txt": "三、统计学方法\n\n计数资料采用χ²检验，以 P<0.05 为差异有统计学意义。\n",
    "english.md": "## 四、讨论\n\nNursing satisfaction improved after the quality improvement project was implemented.\n",
    "unrelated.txt": "## 五、其他\n\n本次会议讨论了食堂菜单与停车安排等后勤事务。\n",
}

# 与查询“患者体验”没有任何字面重合，但 mock 向量同向的文档。
HYBRID_DOC = "住院病人对护理服务评价很高，满意率达 96.0%。"


class RAGStoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)
        self.db_path = self.tmp_path / "rag.sqlite3"
        self.store = RAGStore(self.db_path)
        self.addCleanup(self.store.close)

    def _raw_counts(self) -> dict[str, int]:
        conn = sqlite3.connect(str(self.db_path))
        try:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("knowledge_bases", "documents", "chunks", "chunks_fts")
            }
        finally:
            conn.close()

    def _ingest_lex_docs(self, kb_id: str) -> None:
        for name, text in LEX_DOCS.items():
            self.store.ingest_text(kb_id, source_name=name, text=text)


class KBAndDocumentTests(RAGStoreTestCase):
    def test_default_db_path(self):
        self.assertEqual(DEFAULT_DB_PATH, Path.home() / ".zhproof" / "rag.sqlite3")

    def test_kb_crud_and_wal(self):
        kb = self.store.create_kb("护理知识库", "护理管理与质量改进资料")
        self.assertTrue(kb["id"])
        self.assertEqual(kb["name"], "护理知识库")
        self.assertEqual(kb["description"], "护理管理与质量改进资料")
        self.assertEqual(kb["embedding_model"], "")
        self.assertIsNone(kb["embedding_dim"])
        self.assertEqual(kb["doc_count"], 0)
        self.assertEqual(kb["chunk_count"], 0)
        self.assertFalse(kb["has_vectors"])

        second = self.store.create_kb("统计知识库", kb_id="kb-stat")
        self.assertEqual(second["id"], "kb-stat")
        self.assertEqual([k["name"] for k in self.store.list_kbs()], ["护理知识库", "统计知识库"])

        with self.assertRaises(ValueError):
            self.store.create_kb("护理知识库")
        with self.assertRaises(ValueError):
            self.store.create_kb("   ")
        with self.assertRaises(ValueError):
            self.store.create_kb("重复 ID", kb_id="kb-stat")

        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        finally:
            conn.close()

        self.assertTrue(self.store.delete_kb("kb-stat"))
        self.assertFalse(self.store.delete_kb("kb-stat"))
        self.assertEqual([k["name"] for k in self.store.list_kbs()], ["护理知识库"])
        self.assertEqual(self.store.list_documents("kb-stat"), [])

    def test_ingest_text_and_document_listing(self):
        kb = self.store.create_kb("护理知识库")
        result = self.store.ingest_text(
            kb["id"],
            source_name="护理质量持续改进研究.txt",
            text=SAMPLE_REPORT,
            source_path=r"D:\docs\护理质量持续改进研究.txt",
            embed_fn=keyword_embed,
            embedding_model="kw-v1",
        )
        self.assertEqual(result["kb_id"], kb["id"])
        self.assertEqual(result["source_name"], "护理质量持续改进研究.txt")
        self.assertEqual(result["char_count"], len(SAMPLE_REPORT))
        self.assertEqual(result["chunk_count"], 3)
        self.assertTrue(result["embedded"])
        self.assertEqual(result["embedding_model"], "kw-v1")
        self.assertEqual(result["embedding_dim"], len(KEYWORDS))
        self.assertEqual(result["warnings"], [])

        kbs = self.store.list_kbs()
        self.assertEqual(len(kbs), 1)
        self.assertEqual(kbs[0]["doc_count"], 1)
        self.assertEqual(kbs[0]["chunk_count"], 3)
        self.assertTrue(kbs[0]["has_vectors"])
        self.assertEqual(kbs[0]["embedding_model"], "kw-v1")
        self.assertEqual(kbs[0]["embedding_dim"], len(KEYWORDS))

        docs = self.store.list_documents(kb["id"])
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        self.assertEqual(doc["id"], result["doc_id"])
        self.assertEqual(doc["doc_id"], result["doc_id"])
        self.assertEqual(doc["source_name"], "护理质量持续改进研究.txt")
        self.assertEqual(doc["source_path"], r"D:\docs\护理质量持续改进研究.txt")
        self.assertEqual(doc["char_count"], len(SAMPLE_REPORT))
        self.assertEqual(doc["chunk_count"], 3)
        self.assertTrue(doc["has_vectors"])
        self.assertIsInstance(doc["created_at"], float)

    def test_ingest_unknown_kb_raises(self):
        with self.assertRaises(ValueError):
            self.store.ingest_text("no-such-kb", source_name="a.txt", text="护理满意度")

    def test_ingest_file_txt_md_and_gb18030(self):
        kb = self.store.create_kb("文件库")
        txt_path = self.tmp_path / "护理满意度.txt"
        txt_path.write_bytes("一、资料与方法\n\n患者对护理满意度评价较高。\n".encode("gb18030"))
        result = self.store.ingest_file(kb["id"], txt_path)
        self.assertEqual(result["source_name"], txt_path.name)
        self.assertFalse(result["embedded"])
        self.assertEqual(result["chunk_count"], 1)
        docs = self.store.list_documents(kb["id"])
        self.assertEqual(docs[-1]["source_path"], str(txt_path))

        md_path = self.tmp_path / "质量改进.md"
        md_path.write_text("## 二、质量改进\n\n持续性质量改进项目取得明显成效。\n", encoding="utf-8")
        self.store.ingest_file(kb["id"], md_path, embed_fn=keyword_embed, embedding_model="kw-v1")

        hits = self.store.query([kb["id"]], "持续性质量改进")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source_name"], "质量改进.md")
        self.assertEqual(hits[0]["heading"], "二、质量改进")
        self.assertIn("持续性质量改进", hits[0]["content"])

        hits = self.store.query([kb["id"]], "护理满意度")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source_name"], "护理满意度.txt")

    def test_ingest_file_docx(self):
        try:
            import docx
        except ModuleNotFoundError:  # pragma: no cover
            self.skipTest("未安装 python-docx")
        kb = self.store.create_kb("Word 库")
        path = self.tmp_path / "护理研究.docx"
        document = docx.Document()
        document.add_paragraph("护理质量持续改进研究")
        document.add_paragraph("一、资料与方法")
        document.add_paragraph("采用问卷调查法收集资料，住院病人的护理满意度较高。")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "指标"
        table.cell(0, 1).text = "结果"
        table.cell(1, 0).text = "健康宣教知晓率"
        table.cell(1, 1).text = "95.0%"
        document.save(str(path))

        text, warnings = extract_text_for_rag(path)
        self.assertIsInstance(warnings, list)
        self.assertIn("护理满意度", text)
        self.assertIn("健康宣教知晓率", text)
        self.assertIn("95.0%", text)

        result = self.store.ingest_file(kb["id"], path, embed_fn=keyword_embed, embedding_model="kw-v1")
        self.assertEqual(result["source_name"], "护理研究.docx")
        self.assertTrue(result["embedded"])
        # 首个编号标题之前的前言（文档标题行）单独成块，正文与表格在“一、资料与方法”块中。
        self.assertEqual(result["chunk_count"], 2)
        hits = self.store.query(
            [kb["id"]], "护理满意度", top_k=3, embed_fn=keyword_embed, embedding_model="kw-v1"
        )
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source_name"], "护理研究.docx")
        self.assertEqual(hits[0]["heading"], "一、资料与方法")
        self.assertEqual(hits[0]["mode"], "hybrid")

    def test_ingest_file_empty_and_unsupported(self):
        kb = self.store.create_kb("空文档")
        empty_path = self.tmp_path / "empty.txt"
        empty_path.write_text("   \n", encoding="utf-8")
        result = self.store.ingest_file(kb["id"], empty_path)
        self.assertEqual(result["chunk_count"], 0)
        self.assertFalse(result["embedded"])
        self.assertTrue(result["warnings"])
        self.assertEqual(len(self.store.list_documents(kb["id"])), 1)

        bad_path = self.tmp_path / "legacy.doc"
        bad_path.write_bytes(b"\xd0\xcf\x11\xe0")
        with self.assertRaises(ValueError):
            self.store.ingest_file(kb["id"], bad_path)
        self.assertEqual(len(self.store.list_documents(kb["id"])), 1)

    def test_embed_failure_keeps_lexical_document(self):
        kb = self.store.create_kb("降级库")
        result = self.store.ingest_text(
            kb["id"],
            source_name="a.txt",
            text="一、资料与方法\n\n患者护理满意度较高。\n",
            embed_fn=failing_embed,
            embedding_model="kw-v1",
        )
        self.assertEqual(result["chunk_count"], 1)
        self.assertFalse(result["embedded"])
        self.assertIsNone(result["embedding_dim"])
        self.assertTrue(any("向量嵌入失败" in w for w in result["warnings"]))
        self.assertEqual(self.store.list_documents(kb["id"])[0]["chunk_count"], 1)
        info = self.store.list_kbs()[0]
        self.assertEqual(info["chunk_count"], 1)
        self.assertFalse(info["has_vectors"])
        self.assertEqual(info["embedding_dim"], None)

        hits = self.store.query([kb["id"]], "护理满意度")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["mode"], "lexical")
        self.assertFalse(hits[0]["model_mismatch"])

    def test_embed_wrong_shape_is_graceful(self):
        kb = self.store.create_kb("坏向量库")
        # 返回向量数量与知识块数量不一致
        result = self.store.ingest_text(
            kb["id"], source_name="a.txt", text="护理满意度", embed_fn=lambda texts: []
        )
        self.assertFalse(result["embedded"])
        self.assertTrue(any("向量嵌入失败" in w for w in result["warnings"]))
        # 同一批向量维度不一致
        two_sections = "一、方法\n内容一\n\n二、结果\n内容二"
        result = self.store.ingest_text(
            kb["id"],
            source_name="b.txt",
            text=two_sections,
            embed_fn=lambda texts: [[1.0], [1.0, 2.0]],
        )
        self.assertFalse(result["embedded"])
        self.assertTrue(any("维度" in w for w in result["warnings"]))
        # 空向量同样只降级、不丢文本。
        result = self.store.ingest_text(
            kb["id"],
            source_name="c.txt",
            text="持续性质量改进",
            embed_fn=lambda texts: [[] for _ in texts],
        )
        self.assertFalse(result["embedded"])
        self.assertTrue(any("向量嵌入失败" in w for w in result["warnings"]))
        self.assertEqual(self.store.list_kbs()[0]["chunk_count"], 4)
        self.assertFalse(self.store.list_kbs()[0]["has_vectors"])
        self.assertEqual(len(self.store.list_documents(kb["id"])), 3)
        self.assertTrue(self.store.query([kb["id"]], "持续性质量改进"))
        self.assertTrue(self.store.query([kb["id"]], "护理满意度"))

    def test_ingest_with_new_model_clears_stale_vectors(self):
        kb = self.store.create_kb("换模型库")
        self.store.ingest_text(
            kb["id"], source_name="a.txt", text=HYBRID_DOC,
            embed_fn=concept_embed, embedding_model="concept-v1",
        )
        result = self.store.ingest_text(
            kb["id"], source_name="b.txt", text="科室实施质量改进项目。",
            embed_fn=concept_embed, embedding_model="concept-v2",
        )
        self.assertTrue(result["embedded"])
        self.assertTrue(any("切换" in w for w in result["warnings"]))
        info = self.store.list_kbs()[0]
        self.assertEqual(info["embedding_model"], "concept-v2")
        self.assertEqual(info["chunk_count"], 2)
        docs = {d["source_name"]: d for d in self.store.list_documents(kb["id"])}
        self.assertFalse(docs["a.txt"]["has_vectors"])
        self.assertTrue(docs["b.txt"]["has_vectors"])


class ChunkingTests(unittest.TestCase):
    def test_heading_metadata_and_indices(self):
        chunks = chunk_text(SAMPLE_REPORT)
        self.assertEqual([c["heading"] for c in chunks], ["一、资料与方法", "1.1 统计学方法", "二、结果"])
        self.assertEqual([c["chunk_index"] for c in chunks], [0, 1, 2])
        for chunk in chunks:
            self.assertNotIn("#", chunk["heading"])
            self.assertEqual(set(chunk), {"chunk_index", "heading", "text"})
            self.assertNotIn("##", chunk["text"])
        self.assertIn("问卷调查法", chunks[0]["text"])
        self.assertIn("χ²检验", chunks[1]["text"])
        self.assertIn("持续性质量改进", chunks[2]["text"])

    def test_detects_chinese_numbered_chapter_and_multilevel_headings(self):
        text = (
            "第一章 绪论\n本文研究护理质量。\n\n"
            "第二部分 研究方法\n采用问卷法。\n\n"
            "2.1 研究对象\n选取住院患者。\n\n"
            "2.1.1 纳入标准\n年龄大于 18 岁。\n\n"
            "3 结果\n护理满意度提高。\n"
        )
        chunks = chunk_text(text)
        self.assertEqual(
            [c["heading"] for c in chunks],
            ["第一章 绪论", "第二部分 研究方法", "2.1 研究对象", "2.1.1 纳入标准", "3 结果"],
        )
        # 普通正文行（以数字/年份开头但以句号结尾）不应被误判为标题。
        chunks = chunk_text("## 结果\n\n2024 年 1 月进行了首次调查。满意率为 96.0%。\n")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["heading"], "结果")
        self.assertIn("2024 年 1 月", chunks[0]["text"])

    def test_long_section_sliding_window_and_sentence_boundaries(self):
        sentences = "".join(f"这是第{i}个用于验证分块逻辑的句子，包含护理质控内容。" for i in range(40))
        short_section = "".join(
            f"这是第{i}个用于验证分块逻辑的句子，包含护理质控内容。" for i in range(5)
        )
        text = f"一、资料与方法\n{sentences}\n\n二、结果\n{short_section}"
        chunks = chunk_text(text, chunk_size=90, overlap=20)
        self.assertGreater(len(chunks), 3)
        self.assertEqual([c["chunk_index"] for c in chunks], list(range(len(chunks))))
        for i, chunk in enumerate(chunks):
            self.assertLessEqual(len(chunk["text"]), 90)
            self.assertTrue(chunk["text"].endswith("。"), chunk["text"][-5:])
            self.assertIn(chunk["heading"], {"一、资料与方法", "二、结果"})
            if i + 1 < len(chunks) and chunks[i + 1]["heading"] == chunk["heading"]:
                # 同一小节内相邻块有 20 字重叠
                self.assertIn(chunk["text"][-20:], chunks[i + 1]["text"])
        # 不同小节之间不重叠
        section_one = [c for c in chunks if c["heading"] == "一、资料与方法"]
        section_two = [c for c in chunks if c["heading"] == "二、结果"]
        self.assertTrue(section_one and section_two)
        self.assertTrue(section_two[0]["text"].startswith("这是第0个"))
        self.assertNotIn("这是第0个", section_one[-1]["text"])

    def test_short_and_empty_text(self):
        self.assertEqual(chunk_text(""), [])
        self.assertEqual(chunk_text("## 只有标题\n\n"), [])
        chunks = chunk_text("没有编号标题的一段正文，直接返回。")
        self.assertEqual(chunks, [{"chunk_index": 0, "heading": "", "text": "没有编号标题的一段正文，直接返回。"}])

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            chunk_text("abc", chunk_size=0)
        with self.assertRaises(ValueError):
            chunk_text("abc", overlap=-1)
        with self.assertRaises(ValueError):
            chunk_text("abc", chunk_size=50, overlap=50)
        with self.assertRaises(ValueError):
            chunk_text("abc", chunk_size=50, overlap=60)


class ExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_path = Path(self._tmp.name)

    def test_plain_text_suffixes_and_decoding(self):
        utf8 = self.tmp_path / "中文.txt"
        utf8.write_text("护理满意度调查。", encoding="utf-8")
        text, warnings = extract_text_for_rag(str(utf8))
        self.assertEqual(text, "护理满意度调查。")
        self.assertEqual(warnings, [])

        gb = self.tmp_path / "gb.md"
        gb.write_bytes("第一段 GB18030 内容。".encode("gb18030"))
        text, warnings = extract_text_for_rag(gb)
        self.assertIn("第一段 GB18030 内容。", text)
        self.assertEqual(warnings, [])

        for suffix in (".markdown", ".csv", ".tsv", ".json"):
            path = self.tmp_path / f"data{suffix}"
            path.write_text('{"指标": "护理满意度"}', encoding="utf-8")
            text, warnings = extract_text_for_rag(path)
            self.assertIn("护理满意度", text)
            self.assertEqual(warnings, [])

    def test_unsupported_extension_raises_value_error(self):
        for name in ("old.doc", "slides.pptx", "archive.zip", "noext"):
            path = self.tmp_path / name
            path.write_bytes(b"data")
            with self.assertRaises(ValueError):
                extract_text_for_rag(path)
        with self.assertRaises(FileNotFoundError):
            extract_text_for_rag(self.tmp_path / "missing.txt")

    def test_docx_revision_warning(self):
        try:
            import docx
            from docx.oxml import OxmlElement
            from docx.oxml.ns import qn
        except ModuleNotFoundError:  # pragma: no cover
            self.skipTest("未安装 python-docx")
        path = self.tmp_path / "修订稿.docx"
        document = docx.Document()
        document.add_paragraph("一、资料与方法")
        paragraph = document.add_paragraph()
        run = paragraph.add_run("修订后新增的护理满意度内容。")
        ins = OxmlElement("w:ins")
        ins.set(qn("w:id"), "101")
        ins.set(qn("w:author"), "测试作者")
        ins.set(qn("w:date"), "2024-01-01T00:00:00Z")
        run._r.addprevious(ins)
        ins.append(run._r)
        document.save(str(path))

        text, warnings = extract_text_for_rag(path)
        self.assertIn("修订后新增的护理满意度内容", text)
        self.assertTrue(any("修订" in w for w in warnings), warnings)

    def test_pdf_scanned_or_blank_warns(self):
        try:
            from pypdf import PdfWriter
        except ModuleNotFoundError:  # pragma: no cover
            self.skipTest("未安装 pypdf")
        path = self.tmp_path / "扫描件.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with path.open("wb") as handle:
            writer.write(handle)

        text, warnings = extract_text_for_rag(path)
        self.assertEqual(text, "")
        self.assertTrue(any("未提取到文本" in w for w in warnings), warnings)


class LexicalSearchTests(RAGStoreTestCase):
    def test_chinese_terms_and_ascii_fts(self):
        kb = self.store.create_kb("词法库")
        self._ingest_lex_docs(kb["id"])

        expected = {
            "护理满意度": "满意度研究.txt",
            "持续性质量改进": "质量改进.md",
            "χ²检验": "统计方法.txt",
            "nursing": "english.md",
            "食堂菜单": "unrelated.txt",
        }
        for query_text, source_name in expected.items():
            hits = self.store.query([kb["id"]], query_text, top_k=3)
            self.assertTrue(hits, f"查询「{query_text}」应有结果")
            self.assertEqual(hits[0]["source_name"], source_name, f"查询「{query_text}」排序错误")
            self.assertEqual(hits[0]["mode"], "lexical")
            self.assertFalse(hits[0]["model_mismatch"])
            self.assertGreater(hits[0]["score"], 0.0)
            self.assertLessEqual(hits[0]["score"], 1.0)
            self.assertEqual(
                set(hits[0]),
                {
                    "chunk_id", "kb_id", "kb_name", "doc_id", "source_name",
                    "heading", "content", "score", "mode", "model_mismatch",
                },
            )
            self.assertEqual(hits[0]["kb_name"], "词法库")

        # 不相关的中文术语不应返回任何结果；纯 ASCII 词匹配不到中文语料。
        self.assertEqual(self.store.query([kb["id"]], "量子纠缠实验"), [])
        self.assertEqual(self.store.query([kb["id"]], "nursing", top_k=5)[0]["source_name"], "english.md")
        self.assertEqual(len(self.store.query([kb["id"]], "nursing", top_k=5)), 1)

    def test_query_edge_cases_and_top_k(self):
        kb = self.store.create_kb("词法库")
        self._ingest_lex_docs(kb["id"])
        self.assertEqual(self.store.query([], "护理满意度"), [])
        self.assertEqual(self.store.query([kb["id"]], ""), [])
        self.assertEqual(self.store.query([kb["id"]], "   \n\t"), [])
        self.assertEqual(self.store.query(["missing-kb"], "护理满意度"), [])
        self.assertEqual(self.store.query([kb["id"]], "护理满意度", top_k=0), [])
        self.assertEqual(len(self.store.query([kb["id"]], "护理 质量 满意度 检验 nursing", top_k=2)), 2)

    def test_fts_index_stays_in_sync(self):
        kb = self.store.create_kb("词法库")
        self._ingest_lex_docs(kb["id"])
        self.assertEqual(self._raw_counts()["chunks"], self._raw_counts()["chunks_fts"])
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute(
                "SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ? AND kb_id = ?",
                ('"nursing"', kb["id"]),
            ).fetchall()
            self.assertEqual(len(rows), 1)
        finally:
            conn.close()


class HybridSearchTests(RAGStoreTestCase):
    def _make_hybrid_kb(self) -> str:
        kb = self.store.create_kb("语义库")
        self.store.ingest_text(
            kb["id"],
            source_name="满意度.txt",
            text=HYBRID_DOC,
            embed_fn=concept_embed,
            embedding_model="concept-v1",
        )
        self.store.ingest_text(
            kb["id"],
            source_name="质量.txt",
            text="科室实施持续性质量改进项目，优化护理流程。",
            embed_fn=concept_embed,
            embedding_model="concept-v1",
        )
        return kb["id"]

    def test_vector_only_hit_and_hybrid_formula(self):
        kb_id = self._make_hybrid_kb()
        # 查询与文档零字面重合：只有向量能召回，得分 = 0.7 * 1.0 + 0.3 * 0。
        hits = self.store.query(
            [kb_id], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["source_name"], "满意度.txt")
        self.assertEqual(hits[0]["mode"], "hybrid")
        self.assertFalse(hits[0]["model_mismatch"])
        self.assertAlmostEqual(hits[0]["score"], 0.7, places=5)
        # 不提供 embed_fn 时只有词法，语义同义改写无法召回。
        self.assertEqual(self.store.query([kb_id], "患者体验", top_k=5), [])

        # 有字面重合时：hybrid = 0.7 * cosine(1.0) + 0.3 * lexical。
        pure = {item["chunk_id"]: item for item in self.store.query([kb_id], "满意度", top_k=5)}
        hybrid = {
            item["chunk_id"]: item
            for item in self.store.query(
                [kb_id], "满意度", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
            )
        }
        best = max(hybrid.values(), key=lambda item: item["score"])
        self.assertEqual(best["mode"], "hybrid")
        self.assertIn(best["chunk_id"], pure)
        self.assertAlmostEqual(best["score"], 0.7 * 1.0 + 0.3 * pure[best["chunk_id"]]["score"], places=5)
        for item in hybrid.values():
            if item["score"] > 0.0:
                self.assertEqual(item["mode"], "hybrid")

    def test_model_mismatch_falls_back_to_lexical(self):
        kb_id = self._make_hybrid_kb()
        mismatched = self.store.query(
            [kb_id], "满意度", top_k=5, embed_fn=concept_embed, embedding_model="concept-v2"
        )
        pure = {item["chunk_id"]: item for item in self.store.query([kb_id], "满意度", top_k=5)}
        self.assertTrue(mismatched)
        for item in mismatched:
            self.assertTrue(item["model_mismatch"])
            self.assertEqual(item["mode"], "lexical")
            self.assertAlmostEqual(item["score"], pure[item["chunk_id"]]["score"], places=6)
        # 模型不匹配时不使用向量，语义同义改写召回为空。
        self.assertEqual(
            self.store.query(
                [kb_id], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v2"
            ),
            [],
        )
        # 匹配模型时恢复正常 hybrid。
        matched = self.store.query(
            [kb_id], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertEqual(len(matched), 1)
        self.assertFalse(matched[0]["model_mismatch"])
        # 不传 embed_fn 时仅做词法检索，不标 model_mismatch。
        for item in pure.values():
            self.assertFalse(item["model_mismatch"])

    def test_heading_is_included_in_embedding_text(self):
        kb = self.store.create_kb("标题语义库")
        self.store.ingest_text(
            kb["id"],
            source_name="heading.txt",
            text="## 护理满意度\n\n本次调查共回收有效问卷 196 份。\n",
            embed_fn=concept_embed,
            embedding_model="concept-v1",
        )
        # 正文不含“满意”，但标题含“满意度”，嵌入文本带标题才能被语义召回。
        hits = self.store.query(
            [kb["id"]], "患者体验", top_k=3, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["heading"], "护理满意度")
        self.assertNotIn("护理满意度", hits[0]["content"])
        self.assertEqual(hits[0]["mode"], "hybrid")

    def test_query_embed_failure_falls_back_to_lexical(self):
        kb_id = self._make_hybrid_kb()
        hits = self.store.query(
            [kb_id], "满意度", top_k=5, embed_fn=failing_embed, embedding_model="concept-v1"
        )
        self.assertTrue(hits)
        self.assertTrue(all(item["mode"] == "lexical" for item in hits))
        self.assertFalse(any(item["model_mismatch"] for item in hits))

    def test_mixed_kbs_lexical_and_hybrid(self):
        kb_hybrid = self._make_hybrid_kb()
        kb_lexical = self.store.create_kb("纯词法库")["id"]
        self.store.ingest_text(kb_lexical, source_name="lex.txt", text="满意度的另一种文字记录。")
        hits = self.store.query(
            [kb_hybrid, kb_lexical],
            "满意度",
            top_k=10,
            embed_fn=concept_embed,
            embedding_model="concept-v1",
        )
        modes = {item["kb_id"]: item["mode"] for item in hits}
        self.assertEqual(modes[kb_hybrid], "hybrid")
        self.assertEqual(modes[kb_lexical], "lexical")
        self.assertTrue(all(not item["model_mismatch"] for item in hits))
        self.assertTrue(any(item["kb_id"] == kb_lexical for item in hits))


class ReindexTests(RAGStoreTestCase):
    def test_reindex_adds_vectors_and_updates_model(self):
        kb = self.store.create_kb("待建索引库")
        self.store.ingest_text(kb["id"], source_name="满意度.txt", text=HYBRID_DOC)
        self.store.ingest_text(kb["id"], source_name="质量.txt", text="科室实施持续性质量改进项目。")
        self.assertFalse(self.store.list_kbs()[0]["has_vectors"])
        self.assertEqual(self.store.query([kb["id"]], "患者体验"), [])

        stats = self.store.reindex_kb(kb["id"], embed_fn=concept_embed, embedding_model="concept-v1")
        self.assertEqual(stats["kb_id"], kb["id"])
        self.assertEqual(stats["doc_count"], 2)
        self.assertEqual(stats["chunk_count"], 2)
        self.assertEqual(stats["embedded_chunk_count"], 2)
        self.assertTrue(stats["embedded"])
        self.assertEqual(stats["embedding_model"], "concept-v1")
        self.assertEqual(stats["embedding_dim"], 4)
        self.assertEqual(stats["warnings"], [])

        info = self.store.list_kbs()[0]
        self.assertTrue(info["has_vectors"])
        self.assertEqual(info["embedding_model"], "concept-v1")
        self.assertEqual(info["embedding_dim"], 4)
        self.assertTrue(all(doc["has_vectors"] for doc in self.store.list_documents(kb["id"])))

        hits = self.store.query(
            [kb["id"]], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertEqual([h["source_name"] for h in hits], ["满意度.txt"])
        self.assertEqual(hits[0]["mode"], "hybrid")

        # 换模型重建后：旧模型查询降到词法，新模型 hybrid 正常。
        stats = self.store.reindex_kb(kb["id"], embed_fn=concept_embed, embedding_model="concept-v2")
        self.assertEqual(stats["embedding_model"], "concept-v2")
        self.assertTrue(stats["embedded"])
        old = self.store.query(
            [kb["id"]], "满意度", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertTrue(old and all(item["model_mismatch"] and item["mode"] == "lexical" for item in old))
        new = self.store.query(
            [kb["id"]], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v2"
        )
        self.assertEqual(len(new), 1)

    def test_reindex_failure_clears_vectors_and_warns(self):
        kb = self.store.create_kb("重建失败库")
        self.store.ingest_text(
            kb["id"], source_name="满意度.txt", text=HYBRID_DOC,
            embed_fn=concept_embed, embedding_model="concept-v1",
        )
        stats = self.store.reindex_kb(kb["id"], embed_fn=failing_embed, embedding_model="concept-v2")
        self.assertEqual(stats["chunk_count"], 1)
        self.assertEqual(stats["embedded_chunk_count"], 0)
        self.assertFalse(stats["embedded"])
        self.assertIsNone(stats["embedding_dim"])
        self.assertTrue(stats["warnings"])
        info = self.store.list_kbs()[0]
        self.assertFalse(info["has_vectors"])
        self.assertIsNone(info["embedding_dim"])
        # 旧向量已清空，不再有语义召回；词法仍可用。
        self.assertEqual(
            self.store.query(
                [kb["id"]], "患者体验", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
            ),
            [],
        )
        hits = self.store.query(
            [kb["id"]], "满意度", top_k=5, embed_fn=concept_embed, embedding_model="concept-v1"
        )
        self.assertTrue(hits)
        self.assertTrue(all(h["mode"] == "lexical" for h in hits))

    def test_reindex_edge_cases(self):
        with self.assertRaises(ValueError):
            self.store.reindex_kb("missing", embed_fn=concept_embed)
        kb = self.store.create_kb("空库")
        stats = self.store.reindex_kb(kb["id"], embed_fn=concept_embed, embedding_model="concept-v1")
        self.assertEqual(stats["chunk_count"], 0)
        self.assertEqual(stats["embedded_chunk_count"], 0)
        self.assertFalse(stats["embedded"])
        self.assertIsNone(stats["embedding_dim"])
        self.assertTrue(stats["warnings"])


class DeletionTests(RAGStoreTestCase):
    def test_delete_document_cascades_chunks_and_fts(self):
        kb = self.store.create_kb("删除测试")
        first = self.store.ingest_text(
            kb["id"], source_name="a.txt", text="一、资料与方法\n\n患者护理满意度较高。\n",
            embed_fn=keyword_embed, embedding_model="kw-v1",
        )
        second = self.store.ingest_text(
            kb["id"], source_name="b.txt", text="二、结果\n\n护理满意度持续提升。\n",
            embed_fn=keyword_embed, embedding_model="kw-v1",
        )
        self.assertEqual(self._raw_counts()["chunks"], 2)
        self.assertEqual(self._raw_counts()["chunks_fts"], 2)

        self.assertFalse(self.store.delete_document(kb["id"], "missing-doc"))
        self.assertTrue(self.store.delete_document(kb["id"], first["doc_id"]))
        self.assertFalse(self.store.delete_document(kb["id"], first["doc_id"]))

        counts = self._raw_counts()
        self.assertEqual(counts["documents"], 1)
        self.assertEqual(counts["chunks"], 1)
        self.assertEqual(counts["chunks_fts"], 1)
        docs = self.store.list_documents(kb["id"])
        self.assertEqual([d["doc_id"] for d in docs], [second["doc_id"]])
        info = self.store.list_kbs()[0]
        self.assertEqual(info["doc_count"], 1)
        self.assertEqual(info["chunk_count"], 1)
        self.assertTrue(info["has_vectors"])
        # 被删文档的文本不再可检索；另一篇保留。
        hits = self.store.query([kb["id"]], "护理满意度", top_k=5)
        self.assertEqual([h["source_name"] for h in hits], ["b.txt"])
        conn = sqlite3.connect(str(self.db_path))
        try:
            orphan_fts = conn.execute(
                "SELECT COUNT(*) FROM chunks_fts f WHERE NOT EXISTS "
                "(SELECT 1 FROM chunks c WHERE c.id = f.chunk_id)"
            ).fetchone()[0]
            self.assertEqual(orphan_fts, 0)
        finally:
            conn.close()

    def test_delete_kb_cascades_everything(self):
        kb1 = self.store.create_kb("库一")
        kb2 = self.store.create_kb("库二")
        for kb in (kb1, kb2):
            self.store.ingest_text(
                kb["id"], source_name="a.txt", text="一、资料与方法\n\n患者护理满意度较高。\n",
                embed_fn=keyword_embed, embedding_model="kw-v1",
            )
        before = self._raw_counts()
        self.assertEqual(before["knowledge_bases"], 2)
        self.assertEqual(before["documents"], 2)
        self.assertEqual(before["chunks"], 2)
        self.assertEqual(before["chunks_fts"], 2)

        self.assertTrue(self.store.delete_kb(kb1["id"]))
        self.assertFalse(self.store.delete_kb(kb1["id"]))
        after = self._raw_counts()
        self.assertEqual(after["knowledge_bases"], 1)
        self.assertEqual(after["documents"], 1)
        self.assertEqual(after["chunks"], 1)
        self.assertEqual(after["chunks_fts"], 1)
        self.assertEqual(self.store.list_documents(kb1["id"]), [])
        self.assertEqual(self.store.query([kb1["id"]], "护理满意度"), [])
        self.assertEqual([k["id"] for k in self.store.list_kbs()], [kb2["id"]])
        self.assertEqual(self.store.query([kb2["id"]], "护理满意度")[0]["source_name"], "a.txt")

        conn = sqlite3.connect(str(self.db_path))
        try:
            for table in ("documents", "chunks", "chunks_fts"):
                remaining = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE kb_id = ?", (kb1["id"],)
                ).fetchone()[0]
                self.assertEqual(remaining, 0, table)
            orphan_fts = conn.execute(
                "SELECT COUNT(*) FROM chunks_fts f WHERE NOT EXISTS "
                "(SELECT 1 FROM chunks c WHERE c.id = f.chunk_id)"
            ).fetchone()[0]
            self.assertEqual(orphan_fts, 0)
        finally:
            conn.close()


class ConcurrencyTests(RAGStoreTestCase):
    def test_concurrent_ingest_and_query(self):
        kb = self.store.create_kb("并发库")

        def worker(index: int) -> tuple[int, int]:
            text = f"第 {index} 篇：患者护理满意度较高，科室实施持续性质量改进。"
            result = self.store.ingest_text(
                kb["id"],
                source_name=f"doc-{index}.txt",
                text=text,
                embed_fn=keyword_embed,
                embedding_model="kw-v1",
            )
            hits = self.store.query(
                [kb["id"]], "护理满意度", top_k=5, embed_fn=keyword_embed, embedding_model="kw-v1"
            )
            return result["chunk_count"], len(hits)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(worker, range(8)))

        self.assertEqual(sum(count for count, _ in results), 8)
        self.assertTrue(all(hit_count > 0 for _, hit_count in results))
        info = self.store.list_kbs()[0]
        self.assertEqual(info["doc_count"], 8)
        self.assertEqual(info["chunk_count"], 8)
        self.assertTrue(info["has_vectors"])
        self.assertEqual(self._raw_counts()["chunks_fts"], 8)


if __name__ == "__main__":
    unittest.main()
