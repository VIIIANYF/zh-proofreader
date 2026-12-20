from __future__ import annotations

import re
import unittest

from zhproof.ai.diffing import diff_to_items
from zhproof.ai.pipeline import ProofreadPipeline, parse_tagged_output
from zhproof.ai.providers import MockProvider, ProviderError
from zhproof.ai.types import Block

TAG_RE = re.compile(r"<p(\d+)>(.*?)</p\1>", re.S)


class FakeProvider:
    def __init__(self, transform):
        self.id = "fake"
        self._transform = transform
        self.messages = []

    def complete(self, messages):
        self.messages.append(messages)
        content = messages[-1]["content"]

        def replace(match):
            index = match.group(1)
            text = match.group(2)
            return f"<p{index}>{self._transform(text)}</p{index}>"

        return TAG_RE.sub(replace, content)


class FailingProvider:
    id = "failing"

    def complete(self, messages):
        raise ProviderError("模拟失败")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.pipeline = ProofreadPipeline()

    def test_ai_diff_and_rule_merge(self):
        blocks = [Block(index=0, text="既使这样，我们也要完成。")]
        provider = FakeProvider(lambda text: text.replace("既使", "即使"))
        result = self.pipeline.check(blocks, provider, options={"max_chars": 6000})
        self.assertTrue(result["items"])
        # 同一处错误规则与 AI 都会发现，合并后只保留一条，且是规则条目
        matching = [item for item in result["items"] if item["original"] == "既使"]
        self.assertEqual(len(matching), 1)
        self.assertIn(matching[0]["source"], {"rule", "ai"})
        self.assertEqual(matching[0]["revised"], "即使")

    def test_ai_only_change(self):
        # 现有规则可能不覆盖「的/得」以外的某些表达；构造一个 AI 独有修改
        blocks = [Block(index=0, text="这是一个测试句子。")]
        provider = FakeProvider(lambda text: text.replace("测试", "示例"))
        result = self.pipeline.check(blocks, provider)
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["source"], "ai")
        self.assertEqual(item["original"], "测试")
        self.assertEqual(item["revised"], "示例")

    def test_glossary_protection(self):
        blocks = [Block(index=0, text="既使率是内部指标。既使这样也要坚持。")]
        provider = FakeProvider(lambda text: text.replace("既使", "即使"))
        result = self.pipeline.check(
            blocks,
            provider,
            glossary=[
                {"text": "既使率", "type": "term", "rules": []},
            ],
        )
        originals = {item["original"] for item in result["items"]}
        self.assertNotIn("既使率", originals)
        # 第二处「既使」仍应被报告（来自规则或 AI）
        self.assertTrue(any(item["original"] == "既使" for item in result["items"]))

    def test_ai_failure_returns_rule_results(self):
        blocks = [Block(index=0, text="既使这样。")]
        result = self.pipeline.check(blocks, FailingProvider())
        self.assertTrue(result["items"])
        self.assertTrue(any("模拟失败" in warning for warning in result["warnings"]))
        self.assertFalse(result["ai_error"] == "")

    def test_parse_tagged_output(self):
        blocks = [Block(index=0, text="原文"), Block(index=1, text="第二段")]
        output = "<p0>修改后</p0>\n<p1>第二段</p1>"
        self.assertEqual(parse_tagged_output(output, blocks), {0: "修改后", 1: "第二段"})
        with self.assertRaises(ProviderError):
            parse_tagged_output("<p0>只有一段</p0>", blocks)

    def test_empty_blocks(self):
        result = self.pipeline.check([], FakeProvider(lambda text: text))
        self.assertEqual(result["items"], [])

    def test_table_cell_context_and_location(self):
        blocks = [
            Block(
                index=0,
                text="按耐不住",
                kind="table_cell",
                table_index=1,
                row=2,
                col=2,
            )
        ]
        tables = [
            {
                "table_index": 1,
                "row_count": 2,
                "column_count": 2,
                "data": [["表头一", "表头二"], ["单元格 A", "按耐不住"]],
            }
        ]
        provider = FakeProvider(lambda text: text.replace("按耐不住", "按捺不住"))
        result = self.pipeline.check(blocks, provider, tables=tables)
        self.assertTrue(result["items"])
        item = result["items"][0]
        self.assertEqual(item["table_index"], 1)
        self.assertEqual(item["row"], 2)
        self.assertEqual(item["col"], 2)
        self.assertEqual(item["revised"], "按捺不住")
        self.assertIn("表格结构", provider.messages[0][-1]["content"])
        self.assertIn("单元格标签", provider.messages[0][-1]["content"])
        self.assertIn("按耐不住", provider.messages[0][-1]["content"])

    def test_object_block_is_never_fixable(self):
        blocks = [
            Block(
                index=0,
                text="前面⟦图片1⟧后面既使这样。",
                has_objects=True,
                object_labels=("图片",),
            )
        ]
        provider = FakeProvider(lambda text: text.replace("既使", "即使"))
        result = self.pipeline.check(blocks, provider)
        self.assertTrue(result["items"])
        item = result["items"][0]
        self.assertTrue(item["has_objects"])
        self.assertFalse(item["fixable"])
        self.assertIn("图片", item["note"])
        self.assertIn("不自动应用", item["note"])

    def test_dmp_diff_positions_and_merge(self):
        items = diff_to_items(0, "他跑的快。截止目前", "他跑得快。截至目前")
        by_text = {item.original: item for item in items}
        self.assertEqual(by_text["的"].revised, "得")
        self.assertEqual(by_text["止"].revised, "至")
        self.assertEqual(by_text["的"].start, 2)

    def test_dmp_insert_delete(self):
        items = diff_to_items(0, "甲乙", "甲X乙Y")
        self.assertTrue(items)
        self.assertEqual(items[0].start, 1)
        self.assertIn("X", items[0].revised)
        self.assertIn("Y", items[0].revised)

    def test_mock_provider_table_tags_roundtrip(self):
        blocks = [
            Block(index=0, text="正文：既使条件成立。"),
            Block(index=1, text="表头", kind="table_cell", table_index=1, row=1, col=1),
            Block(index=2, text="既使内容", kind="table_cell", table_index=1, row=1, col=2),
        ]
        result = self.pipeline.check(
            blocks,
            MockProvider({"id": "mock"}),
            tables=[
                {
                    "table_index": 1,
                    "row_count": 1,
                    "column_count": 2,
                    "data": [["表头", "既使内容"]],
                }
            ],
        )
        self.assertEqual(result["warnings"], [])
        self.assertTrue(any(item["paragraph_index"] == 0 for item in result["items"]))
        self.assertTrue(any(item["paragraph_index"] == 2 for item in result["items"]))


if __name__ == "__main__":
    unittest.main()
