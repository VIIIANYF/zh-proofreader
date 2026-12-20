"""通用审校共享辅助函数（zhproof.review.common）测试。

覆盖：
  - 模型输出的 JSON 抽取、思考块/代码围栏清理与 Provider 调用；
  - 实时块 doc_data 构造（段落、表格单元格、grid 补齐）；
  - 文档 Markdown/纯文本渲染、docx 提取结果归一化、内置全文检索降级与检索门禁；
  - 查询词归一化、修订计数与表格参数解析等纯函数。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from zhproof.review import common


class TestParsingHelpers:
    def test_extract_json_block_tolerates_think_fences_and_prose(self):
        text = (
            '<think>先想想，不要输出 {"fake": true}</think>\n'
            "计划如下：\n```json\n"
            '{"stats_checks": [{"method": "row_sum"}], "search_queries": ["方法"], '
            '"note": "括号 } 在字符串里"}\n```\n以上。'
        )
        data = common._extract_json_block(text, prefer_keys=("stats_checks",))
        assert isinstance(data, dict)
        assert data["stats_checks"][0]["method"] == "row_sum"
        assert data["search_queries"] == ["方法"]
        assert data["note"] == "括号 } 在字符串里"

        assert common._extract_json_block("说明\n[1, 2, 3]\n尾随") == [1, 2, 3]
        assert common._extract_json_block('{"a": 1, "b": [1, 2,],}') == {"a": 1, "b": [1, 2]}
        assert common._extract_json_block("没有 JSON") is None
        assert common._extract_json_block("") is None

    def test_call_provider_stream_and_complete(self):
        seen = {}

        class StreamProvider:
            def stream_complete(self, messages, *, on_reasoning=None, overrides=None):
                seen["messages"] = messages
                seen["overrides"] = overrides
                if on_reasoning:
                    on_reasoning("思考增量")
                return SimpleNamespace(content='{"a": 1}', reasoning="完整推理")

        chunks: list[str] = []
        content, reasoning = common._call_provider(
            StreamProvider(),
            [{"role": "user", "content": "hi"}],
            on_reasoning=chunks.append,
            overrides={"reasoning_effort": "high"},
        )
        assert content == '{"a": 1}'
        assert reasoning == "完整推理"
        assert chunks == ["思考增量"]
        assert seen["overrides"] == {"reasoning_effort": "high"}

        class CompleteProvider:
            def complete(self, messages):
                seen["complete_messages"] = messages
                return "纯文本回复"

        content2, reasoning2 = common._call_provider(CompleteProvider(), [{"role": "user", "content": "hi"}])
        assert content2 == "纯文本回复"
        assert reasoning2 == ""
        assert seen["complete_messages"][0]["content"] == "hi"

        with pytest.raises(TypeError):
            common._call_provider(object(), [])

    def test_strip_think_removes_closed_and_unclosed_blocks(self):
        assert common._strip_think("甲<think>内部</think>乙") == "甲乙"
        assert common._strip_think("甲<thinking>内部</thinking>乙") == "甲乙"
        assert common._strip_think("甲<THINK>内部</THINK>乙") == "甲乙"
        assert common._strip_think("甲<analysis>内部</analysis>乙") == "甲乙"
        assert common._strip_think("甲<think>未闭合") == "甲"
        assert common._strip_think("甲<thinking>未闭合") == "甲"
        assert common._strip_think("") == ""
        assert common._strip_think(None) == ""
        # 普通尖括号比较表达式保持不变
        assert common._strip_think("a < b > c") == "a < b > c"

    def test_strip_code_fences_handles_block_and_inline_fences(self):
        assert common._strip_code_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
        assert common._strip_code_fences("说明\n```\n[]\n```\n") == "说明\n\n[]"
        assert common._strip_code_fences('```json {"a": 1}```') == '{"a": 1}'
        assert common._strip_code_fences("无围栏正文") == "无围栏正文"
        assert common._strip_code_fences("") == ""

    def test_iter_json_values_scans_balanced_objects_arrays_and_tolerates_trailing_commas(self):
        text = '前缀 {"a": [1, 2], "s": "}"} 中间 [3, 4, ] 后缀 {"bad": 1 未闭合'
        values = list(common._iter_json_values(text))
        assert [value for value, _start, _end in values] == [
            {"a": [1, 2], "s": "}"},
            [3, 4],
        ]
        for value, start, end in values:
            assert json.loads(text[start:end].replace(", ]", "]")) == value
        # 无法解析的残留不会产出值
        assert list(common._iter_json_values('{"bad": 1 未闭合')) == []
        assert list(common._iter_json_values("没有 JSON")) == []


def _live_blocks() -> list[dict]:
    return [
        {"index": 0, "kind": "paragraph", "text": "某模型性能评估方法"},
        {"index": 1, "kind": "paragraph", "text": "采用随机数字表法分组，每组32例。"},
        {"index": 2, "kind": "table_cell", "table_index": 1, "row": 1, "col": 1, "text": "组别"},
        {"index": 3, "kind": "table_cell", "table_index": 1, "row": 1, "col": 2, "text": "指标一"},
        {"index": 4, "kind": "table_cell", "table_index": 1, "row": 2, "col": 1, "text": "A组"},
        {"index": 5, "kind": "table_cell", "table_index": 1, "row": 2, "col": 2,
         "text": "优秀18例，良好15例，待改进0例（n=32）。"},
        {"index": 6, "kind": "table_cell", "table_index": 1, "row": 2, "col": 3, "text": "总达标率93.75%。"},
        {"index": 7, "kind": "paragraph", "text": "表后说明。"},
    ]


class TestBuildDocDataFromBlocks:
    def test_ids_tables_and_live_source_mode(self):
        data = common._build_doc_data_from_blocks(_live_blocks(), [])
        assert data["source_mode"] == "live_blocks"
        assert [p["id"] for p in data["paragraphs"]] == ["P001", "P002", "P003"]
        assert data["paragraphs"][2]["text"] == "表后说明。"
        assert len(data["tables"]) == 1
        table = data["tables"][0]
        assert table["id"] == "T001"
        assert table["row_count"] == 2 and table["column_count"] == 3
        assert table["rows"][1]["cells"][2]["cell_id"] == "T001:R2:C3"
        assert table["cells"][0]["id"] == "T001:R1:C1"
        assert table["cells"][-1]["text"] == "总达标率93.75%。"
        assert data["footnotes"] == []
        assert data["existing_comments"] == []
        assert data["revisions"] == {
            "ins_count": 0, "del_count": 0, "move_to_count": 0, "move_from_count": 0,
        }
        assert "[P001] 某模型性能评估" in data["markdown_view"]
        assert "T001:R2:C3" in data["markdown_view"]
        assert "93.75%" in data["plain_text"]
        # 与 docx_accepted.search_accepted_text 的 flat cells 结构对齐
        assert all({"id", "row", "col", "text"} <= set(c) for c in table["cells"])

    def test_tables_param_fills_grid(self):
        tables = [{"table_index": 1, "data": [["A", "B"], ["1", "2"]]}]
        data = common._build_doc_data_from_blocks(
            [{"index": 0, "kind": "paragraph", "text": "标题"}], tables
        )
        table = data["tables"][0]
        assert table["row_count"] == 2 and table["column_count"] == 2
        assert table["rows"][1]["cells"][1]["text"] == "2"
        assert table["cells"][3]["id"] == "T001:R2:C2"
        # 流式顺序：段落在前，仅由 tables 提供的表追加在后
        assert [b["type"] for b in data["blocks"]] == ["paragraph", "table"]


class TestSmallHelpers:
    def test_normalize_queries_dedups_and_accepts_strings_and_mappings(self):
        assert common._normalize_queries(None) == []
        assert common._normalize_queries(123) == []
        assert common._normalize_queries(" 方法，数据来源; 方法\n局限；  ") == ["方法", "数据来源", "局限"]
        assert common._normalize_queries(
            [" 方法 ", {"query": "数据来源"}, {"term": "方法"}, {"keyword": "局限"}, "", None]
        ) == ["方法", "数据来源", "局限"]
        assert common._normalize_queries(("甲", "乙")) == ["甲", "乙"]

    def test_empty_revisions_returns_fresh_zero_counters(self):
        first = common._empty_revisions()
        assert first == {
            "ins_count": 0, "del_count": 0, "move_to_count": 0, "move_from_count": 0,
        }
        second = common._empty_revisions()
        assert second == first and second is not first
        first["ins_count"] = 3
        assert second["ins_count"] == 0

    def test_parse_table_param_accepts_grids_dicts_and_ids(self):
        no, cells, title = common._parse_table_param(
            {"table_index": 3, "title": "指标表", "data": [["A", "B"], ["1", "2"]]}, 1
        )
        assert no == 3
        assert title == "指标表"
        assert cells[(1, 1)] == {"text": "A", "col_span": 1, "v_merge": ""}
        assert cells[(2, 2)]["text"] == "2"

        no2, cells2, title2 = common._parse_table_param(
            {
                "id": "T004",
                "caption": "题注",
                "rows": [{"row": 1, "cells": [{"text": "表头", "col_span": 2}, "B"]}],
            },
            1,
        )
        assert no2 == 4 and title2 == "题注"
        assert cells2[(1, 1)] == {"text": "表头", "col_span": 2, "v_merge": ""}
        assert cells2[(1, 2)]["text"] == "B"

        no3, cells3, title3 = common._parse_table_param([["x"], "y"], 2)
        assert no3 == 2 and title3 == ""
        assert cells3[(1, 1)]["text"] == "x"
        assert cells3[(2, 1)]["text"] == "y"


class TestDocRenderingAndSearch:
    def test_render_doc_markdown_uses_blocks_or_paragraph_and_table_lists(self):
        doc = {
            "paragraphs": [{"id": "P001", "text": "第一段。"}],
            "tables": [{
                "id": "T001", "row_count": 2, "grid_cols": 2,
                "rows": [
                    {"row": 1, "cells": [
                        {"id": "T001:R1:C1", "text": "指标"},
                        {"id": "T001:R1:C2", "text": "值"},
                    ]},
                    {"row": 2, "cells": [
                        {"id": "T001:R2:C1", "text": "A"},
                        {"id": "T001:R2:C2", "text": ""},
                    ]},
                ],
            }],
            "footnotes": [{"id": "F001", "text": "脚注内容"}],
        }
        md = common._render_doc_markdown(doc)
        assert md.startswith("# 稿件全文（接受修订后的最终文本）")
        assert "[P001] 第一段。" in md
        assert "--- [T001]（rows=2, cols=2）---" in md
        assert "[T001:R1:C2] 值" in md
        assert "[T001:R2:C2] <空>" in md
        assert "=== 脚注 ===" in md and "[F001] 脚注内容" in md

        with_blocks = {
            "blocks": [
                {"type": "paragraph", "id": "P009", "text": "块段落。"},
                {
                    "type": "table", "id": "T002", "row_count": 1, "grid_cols": 1,
                    "rows": [[{"id": "T002:R1:C1", "text": "单元格"}]],
                },
            ],
        }
        md2 = common._render_doc_markdown(with_blocks)
        assert "[P009] 块段落。" in md2
        assert "[T002:R1:C1] 单元格" in md2

    def test_plain_text_from_doc_collects_paragraphs_tables_and_footnotes(self):
        doc = {
            "paragraphs": [{"id": "P001", "text": "第一段。"}, {"id": "P002", "text": ""}, "not-a-dict"],
            "tables": [
                {"rows": [
                    {"cells": [{"text": "指标"}, {"text": "值"}]},
                    [{"text": "A"}, "B"],
                    "ignored-row",
                ]},
                "ignored-table",
            ],
            "footnotes": [{"text": "脚注一"}, {"text": ""}, "ignored-footnote"],
        }
        assert common._plain_text_from_doc(doc) == "第一段。\n指标\t值\nA\tB\n脚注一"
        assert common._plain_text_from_doc({}) == ""

    def test_normalize_docx_doc_data_fills_defaults_and_derives_fields(self):
        blocks = [
            {"type": "paragraph", "id": "P001", "text": "块内段落。"},
            {"type": "table", "id": "T001", "rows": [[{"id": "T001:R1:C1", "text": "单元格"}]]},
        ]
        raw = {"blocks": blocks, "revision_summary": {"ins_count": 2, "del_count": 1}}
        data = common._normalize_docx_doc_data(raw)
        assert data["source_mode"] == "docx_accepted"
        assert data["paragraphs"] == [{"id": "P001", "text": "块内段落。"}]
        assert data["tables"] == [blocks[1]]
        assert data["revisions"] == {"ins_count": 2, "del_count": 1}
        assert data["revision_summary"] == {"ins_count": 2, "del_count": 1}
        assert data["footnotes"] == [] and data["existing_comments"] == []
        assert "块内段落。" in data["plain_text"]
        assert "[P001] 块内段落。" in data["markdown_view"]
        assert "revisions" not in raw  # 不修改入参

        explicit = common._normalize_docx_doc_data({
            "plain_text": "已给纯文本", "markdown_view": "已给 Markdown",
            "paragraphs": [{"id": "P001", "text": "已有段落"}],
            "tables": [], "revisions": {"del_count": 1},
        })
        assert explicit["plain_text"] == "已给纯文本"
        assert explicit["markdown_view"] == "已给 Markdown"
        assert explicit["tables"] == []

        with pytest.raises(TypeError):
            common._normalize_docx_doc_data(["not", "a", "dict"])

    def test_fallback_search_accepted_counts_paragraph_cells_footnotes_and_folds_case_space(self):
        doc = {
            "paragraphs": [
                {"id": "P001", "text": "模型 性能评估结果稳定。"},
                {"id": "P002", "text": "再次提到模型性能。"},
            ],
            "tables": [
                {"id": "T001", "cells": [
                    {"id": "T001:R1:C1", "text": "Model 指标"},
                    {"id": "T001:R2:C1", "text": "模型性能"},
                ]},
            ],
            "footnotes": [{"id": "F001", "text": "脚注中的 model。"}],
        }
        results = common._fallback_search_accepted(doc, ["模型性能", "model", "不存在", "  "])
        assert results["模型性能"]["count"] == 3
        assert [m["location"] for m in results["模型性能"]["matches"]] == [
            "P001", "P002", "T001:R2:C1",
        ]
        assert results["model"]["count"] == 2
        assert [m["location"] for m in results["model"]["matches"]] == ["T001:R1:C1", "F001"]
        assert results["不存在"] == {"count": 0, "matches": []}
        assert "  " not in results
        assert results["模型性能"]["matches"][0]["snippet"] == "模型 性能评估结果稳定。"

    def test_fallback_search_accepted_walks_table_rows_when_cells_missing(self):
        doc = {
            "paragraphs": [],
            "tables": [{
                "id": "T002",
                "rows": [
                    {"row": 1, "cells": [{"id": "T002:R1:C1", "text": "指标"}, "目标词"]},
                    ["目标词", "other"],
                ],
            }],
            "footnotes": [],
        }
        results = common._fallback_search_accepted(doc, ["目标词"])
        assert results["目标词"]["count"] == 2
        assert [m["location"] for m in results["目标词"]["matches"]] == [
            "T002:R1:C2", "T002:R2:C1",
        ]

    def test_search_gate_uses_accepted_search_without_warning(self, monkeypatch):
        calls: dict = {}

        def fake_search(doc_data, queries):
            calls["doc"] = doc_data
            calls["queries"] = queries
            return {"方法": {"count": 0, "matches": []}}

        fake_module = SimpleNamespace(search_accepted_text=fake_search)
        monkeypatch.setattr(
            common.importlib, "import_module", lambda name, package=None: fake_module
        )
        doc = {"paragraphs": [{"id": "P001", "text": "本文方法。"}], "tables": [], "footnotes": []}
        warnings: list[str] = []
        result = common._search_gate(doc, ["方法"], warnings)
        assert result == {"方法": {"count": 0, "matches": []}}
        assert warnings == []
        assert calls == {"doc": doc, "queries": ["方法"]}

    def test_search_gate_falls_back_to_builtin_search_on_error(self, monkeypatch):
        def broken_search(doc_data, queries):
            raise RuntimeError("检索模块故障")

        monkeypatch.setattr(
            common.importlib,
            "import_module",
            lambda name, package=None: SimpleNamespace(search_accepted_text=broken_search),
        )
        doc = {"paragraphs": [{"id": "P001", "text": "方法说明。"}], "tables": [], "footnotes": []}
        warnings: list[str] = []
        result = common._search_gate(doc, ["方法", "缺失"], warnings)
        assert result["方法"]["count"] == 1
        assert result["方法"]["matches"][0]["location"] == "P001"
        assert result["缺失"] == {"count": 0, "matches": []}
        assert warnings and "内置全文检索降级" in warnings[0]
        assert "检索模块故障" in warnings[0]

    def test_search_gate_falls_back_when_module_unavailable_or_returns_malformed(self, monkeypatch):
        real_import = common.importlib.import_module

        def fake_import(name, package=None):
            if "docx_accepted" in str(name):
                raise ImportError("simulated missing module")
            return real_import(name, package=package)

        monkeypatch.setattr(common.importlib, "import_module", fake_import)
        doc = {"paragraphs": [{"id": "P001", "text": "方法说明。"}], "tables": [], "footnotes": []}
        warnings: list[str] = []
        result = common._search_gate(doc, ["方法"], warnings)
        assert result["方法"]["count"] == 1
        assert warnings == []  # 模块缺失时直接走内置检索，不产生告警

        # 返回格式异常（非 dict）时告警并降级
        monkeypatch.setattr(
            common.importlib,
            "import_module",
            lambda name, package=None: SimpleNamespace(search_accepted_text=lambda d, q: ["bad"]),
        )
        warnings2: list[str] = []
        result2 = common._search_gate(doc, ["方法"], warnings2)
        assert result2["方法"]["count"] == 1
        assert warnings2 and "返回格式异常" in warnings2[0]
