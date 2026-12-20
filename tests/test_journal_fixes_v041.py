"""v0.4.1 回归：GB/T 7714 参考文献标点豁免、简明修改理由与通用学术校对规范。"""

from __future__ import annotations

from pathlib import Path

import pytest

from zhproof.ai.pipeline import (
    ProofreadPipeline,
    _apply_notes_to_items,
    _is_ref_punct_to_fullwidth,
    normalize_concise_reason,
)
from zhproof.ai.prompt_store import BUILTIN_PRESETS
from zhproof.ai.prompts import build_messages
from zhproof.ai.types import Block, EditItem
from zhproof.dictionaries import DictionaryStore
from zhproof.docx_accepted import extract_accepted_docx
from zhproof.engine import ProofreadEngine
from zhproof.rules.punctuation import (
    _reference_line_spans,
    is_reference_heading,
    is_reference_line,
)

# 虚构的 GB/T 7714 参考文献示例（含刊名「示例工程(中英文)」）。
REFERENCE_LINES = [
    "张一, 李二, 王三, 等. 多源数据融合在城市交通流量预测中的应用评价[J]. 示例工程杂志, 2025, 47(9): 823-825.",
    "赵四, 钱五, 孙六. 改进注意力机制对短时客流预测精度的影响[J]. 现代信息技术杂志, 2025, 34(14): 2029-2032.",
    "周七, 吴八, 郑九. 分布式计算对大规模图数据查询性能的影响[J]. 示例工程(中英文), 2025, 11(6): 17-20.",
    "陈十, 卫某. 特征选择方法对模型泛化能力的影响及其可解释性分析[J]. 数据科学与应用研究, 2024, 33(1): 72-75.",
    "林某, 黄某, 杨某, 等. 集成学习在早期故障检测中的应用[J]. 智能系统学报, 2024, 39(21): 2268-2273.",
    "何某, 郭某, 马某, 等. 常规调度策略对系统能耗的影响[J]. 控制与优化杂志, 2024, 30(19): 22-25.",
    "罗某, 梁某, 宋某, 等. 多目标优化技术对网络资源分配效率的影响[J]. 南方信息科学, 2024, 35(13): 1948-1952.",
    "唐某, 许某. 深度强化学习结合仿真环境的应用价值[J]. 示例工程(中英文), 2024, 10(5): 86-88.",
    "韩某, 冯某, 于某, 等. 常用编码技术在信号恢复中的应用进展[J]. 信息工程研究, 2022, 36(16): 2965-2967.",
    "董某, 萧某, 程某, 等. 压缩感知技术在图像重构中的应用[J]. 现代信息技术教育, 2022, 20(12): 151-153.",
]


def make_engine() -> ProofreadEngine:
    return ProofreadEngine(DictionaryStore(load_user=False))


def _half_or_tilde(issues):
    return [
        issue
        for issue in issues
        if issue.rule_id.startswith("PUNCT_HALF_") or issue.rule_id == "PUNCT_TILDE"
    ]


class RawProvider:
    """返回固定输出，用于精确控制 AI 修改与理由。"""

    def __init__(self, output: str, provider_id: str = "fake-raw"):
        self.id = provider_id
        self.output = output
        self.messages: list = []

    def complete(self, messages):
        self.messages.append(messages)
        return self.output


# ---------------------------------------------------------------------------
# 参考文献识别
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    ["参考文献", " 参考文献 ", "参考文献：", "参考文献:", "References", "REFERENCES:", " references "],
)
def test_reference_heading_matches(line):
    assert is_reference_heading(line)


@pytest.mark.parametrize(
    "line",
    ["参考文献与正文", "正文引用参考文献的格式", "1 资料与方法", "References are listed below"],
)
def test_reference_heading_rejects_non_headings(line):
    assert not is_reference_heading(line)


@pytest.mark.parametrize("line", REFERENCE_LINES)
def test_reference_lines_with_type_tags_are_recognized(line):
    assert "[J]" in line
    assert is_reference_line(line)


@pytest.mark.parametrize("number", range(1, 11))
def test_numbered_reference_lines_1_to_10_are_recognized(number):
    line = (
        f"[{number}] 作者{number}, 某某. 算法改进研究[J]. "
        "示例工程(中英文), 2025, 11(6): 17-20."
    )
    assert is_reference_line(line)


def test_reference_line_without_type_tag_uses_number_and_year_volume():
    assert is_reference_line("[1] 王某某, 李某某. 数据结构导论. 北京: 示例出版社, 2020: 12-15.")
    assert is_reference_line("1. 王某某. 算法研究进展. 计算机工程杂志, 2021, 56(3): 1-5.")
    # 正文列表、正文中的年份+例数不算参考文献。
    assert not is_reference_line("1. 研究对象")
    assert not is_reference_line("2021年，32例样本完成测试。")
    assert not is_reference_line("周七, 吴八, 郑九. 模型压缩的影响. 示例工程(中英文), 2025, 11(6): 17-20.")


def test_reference_line_spans_covers_section_until_exit_heading():
    lines = ["正文：你好,世界.", "参考文献", *REFERENCE_LINES[:2], "附录", "正文续：我们(包括我)同意。"]
    text = "\n".join(lines)
    spans = _reference_line_spans(text)
    offset = 0
    flags = []
    for line in lines:
        flags.append((offset, offset + len(line)) in spans)
        offset += len(line) + 1
    assert flags == [False, True, True, True, False, False]


# ---------------------------------------------------------------------------
# ProofreadEngine：参考文献 0 命中，正文规则保持不变
# ---------------------------------------------------------------------------


def test_engine_has_no_halfwidth_or_tilde_hits_on_all_reference_lines():
    engine = make_engine()
    for line in REFERENCE_LINES:
        issues = engine.check(line)
        assert _half_or_tilde(issues) == [], (line, _half_or_tilde(issues))


def test_engine_has_no_halfwidth_or_tilde_hits_on_reference_section():
    engine = make_engine()
    text = "\n".join(["参考文献", *REFERENCE_LINES])
    assert _half_or_tilde(engine.check(text)) == []


def test_paren_in_journal_name_not_flagged():
    engine = make_engine()
    line = REFERENCE_LINES[2]
    assert "示例工程(中英文)" in line
    assert not any(issue.rule_id == "PUNCT_HALF_PAREN" for issue in engine.check(line))


def test_body_check_remains_intact_with_concise_messages():
    engine = make_engine()
    text = "你好,世界.我们(包括我)同意。"
    issues = engine.check(text)
    by_id = {issue.rule_id: issue for issue in issues}
    assert {"PUNCT_HALF_COMMA", "PUNCT_HALF_PERIOD", "PUNCT_HALF_PAREN"} <= set(by_id)
    assert by_id["PUNCT_HALF_COMMA"].message == "中文语境应用全角逗号「，」"
    assert by_id["PUNCT_HALF_PERIOD"].message == "中文语境应用全角句号「。」"
    assert by_id["PUNCT_HALF_PAREN"].message == "中文语境应用全角括号「（）」"
    assert all(len(issue.message) <= 20 for issue in issues), [i.message for i in issues]


def test_other_rule_messages_are_concise():
    engine = make_engine()
    checks = {
        "PUNCT_SPACE_BEFORE": "中文标点前有空格 ，",
        "PUNCT_ASCII_QUOTE": '他说"你好"，然后离开。',
        "PUNCT_DASH": "注意--这里。",
        "PUNCT_ELLIPSIS_ASCII": "请稍等...马上回来。",
        "PUNCT_TILDE": "范围3~5个工作日。",
        "PUNCT_SPACE_AFTER": "他说（ 你好）。",
    }
    expected = {
        "PUNCT_SPACE_BEFORE": "中文标点前不应有空格",
        "PUNCT_ASCII_QUOTE": "中文语境应用弯引号「“”」",
        "PUNCT_DASH": "中文破折号应为「——」",
        "PUNCT_ELLIPSIS_ASCII": "中文省略号应为「……」",
        "PUNCT_TILDE": "中文数值范围应用全角「～」",
        "PUNCT_SPACE_AFTER": "中文左括号/引号后不应有空格",
    }
    for rule_id, text in checks.items():
        issue = next(i for i in engine.check(text) if i.rule_id == rule_id)
        assert issue.message == expected[rule_id], (rule_id, issue.message)
        assert len(issue.message) <= 20


def test_reference_exemption_ends_at_appendix():
    engine = make_engine()
    text = (
        "参考文献\n"
        "[1] 王某某. 数据结构导论[M]. 北京: 示例出版社, 2020: 12-15.\n"
        "附录\n"
        "你好,世界."
    )
    half_ids = [issue.rule_id for issue in _half_or_tilde(engine.check(text))]
    # 附录后的正文仍然报半角标点；参考文献行不报。
    assert half_ids == ["PUNCT_HALF_COMMA", "PUNCT_HALF_PERIOD"]
    appendix_issues = [
        issue for issue in _half_or_tilde(engine.check(text)) if issue.excerpt in {",", "."}
    ]
    assert appendix_issues


# ---------------------------------------------------------------------------
# Pipeline：跨块参考文献过滤（规则 + AI）
# ---------------------------------------------------------------------------


def test_pipeline_filters_rule_and_ai_fullwidth_punctuation_in_reference_section():
    blocks = [
        Block(index=0, text="参考文献"),
        # 无 [J] 类型标识、无编号：engine 单独看会报半角，但位于参考文献区应被 pipeline 过滤。
        Block(index=1, text="王某某, 李某某. 数据结构导论. 北京: 示例出版社, 2020: 12-15."),
        Block(
            index=2,
            text="周七, 吴八, 郑九. 模型压缩的影响. 示例工程(中英文), 2025, 11(6): 17-20.",
        ),
        Block(index=3, text="附录"),
        Block(index=4, text="你好,世界."),
    ]
    # engine 单独检查块 1 会报半角：证明过滤来自 pipeline 的跨块参考文献跟踪。
    engine = make_engine()
    assert _half_or_tilde(engine.check(blocks[1].text))

    provider = RawProvider(
        "<p0>参考文献</p0>\n"
        "<p1>王某某，李某某。数据结构导论。北京：示例出版社，2020：12—15。</p1>\n"
        "<p2>周七，吴八，郑九。模型压缩的影响。示例工程（中英文），2025，11（6）：17-20。</p2>\n"
        "<p3>附录</p3>\n"
        "<p4>你好,世界.</p4>"
    )
    result = ProofreadPipeline().check(blocks, provider, options={"request_notes": False})

    for item in result["items"]:
        if item["paragraph_index"] in (0, 1, 2):
            assert not item["rule_id"].startswith("PUNCT_HALF_"), item
            assert item["rule_id"] != "PUNCT_TILDE", item
            assert item["source"] != "ai", item
    # 附录之后的正文规则仍正常生效。
    assert any(
        item["paragraph_index"] == 4
        and item["rule_id"] == "PUNCT_HALF_COMMA"
        and item["source"] == "rule"
        for item in result["items"]
    )


def test_ref_punct_to_fullwidth_helper():
    def item(original, revised):
        return EditItem(paragraph_index=0, start=0, end=len(original), original=original, revised=revised)

    assert _is_ref_punct_to_fullwidth(item("(中英文)", "（中英文）"))
    assert _is_ref_punct_to_fullwidth(item(",", "，"))
    assert _is_ref_punct_to_fullwidth(item(". ", "。"))
    assert _is_ref_punct_to_fullwidth(item("1-5", "1～5"))
    assert _is_ref_punct_to_fullwidth(item("1-5", "1—5"))
    assert not _is_ref_punct_to_fullwidth(item("测试", "示例"))
    assert not _is_ref_punct_to_fullwidth(item(",", ", "))  # 补空格不是全角化
    assert not _is_ref_punct_to_fullwidth(item("模型", "模型学"))


# ---------------------------------------------------------------------------
# 简明理由
# ---------------------------------------------------------------------------


def test_notes_enrich_ai_reason_and_keep_it_concise():
    blocks = [Block(index=0, text="这是一个测试句子。")]
    provider = RawProvider(
        "<p0>这是一个示例句子。</p0>\n"
        '<zhproof_notes>[{"p": 0, "original": "测试", "revised": "示例", '
        '"reason": "术语前后统一", "category": "用词"}]</zhproof_notes>'
    )
    result = ProofreadPipeline().check(blocks, provider)
    items = [item for item in result["items"] if item["source"] == "ai"]
    assert len(items) == 1
    assert items[0]["original"] == "测试" and items[0]["revised"] == "示例"
    assert items[0]["reason"] == "术语前后统一"
    assert len(items[0]["reason"]) <= 20


def test_notes_over_20_chars_are_truncated():
    blocks = [Block(index=0, text="这是一个测试句子。")]
    long_reason = "这是一个明显超长且啰嗦的修改理由需要被严格截断到二十个字符以内才行"
    provider = RawProvider(
        "<p0>这是一个示例句子。</p0>\n"
        f'<zhproof_notes>[{{"p": 0, "original": "测试", "revised": "示例", '
        f'"reason": "{long_reason}", "category": "用词"}}]</zhproof_notes>'
    )
    result = ProofreadPipeline().check(blocks, provider)
    item = next(item for item in result["items"] if item["source"] == "ai")
    assert len(item["reason"]) == 20
    assert item["reason"].endswith("…")
    assert item["reason"].startswith(long_reason[:19])


def test_omitted_notes_fall_back_to_concise_duplicate_reason():
    blocks = [Block(index=0, text="他加重了加重。")]
    provider = RawProvider("<p0>他加重了。</p0>")
    result = ProofreadPipeline().check(blocks, provider)
    deletes = [
        item
        for item in result["items"]
        if item["source"] == "ai" and item["type"] == "delete" and item["original"] == "加重"
    ]
    assert len(deletes) == 1
    assert deletes[0]["revised"] == ""
    assert deletes[0]["reason"] == "语义重复，删去多余「加重」"
    assert len(deletes[0]["reason"]) <= 20


def test_vague_reasons_are_replaced_by_inferred_fallback():
    item = EditItem(
        paragraph_index=0, start=0, end=2, original="加重", revised="", type="delete"
    )
    for vague in ("", "AI 校对建议", "校对建议", "修改错误", "修正错误", "AI建议", "AI 校对建议。"):
        assert normalize_concise_reason(vague, item, "他加重了加重。") == "语义重复，删去多余「加重」"

    whitespace_delete = EditItem(paragraph_index=0, start=0, end=1, original=" ", revised="", type="delete")
    assert normalize_concise_reason("AI 校对建议", whitespace_delete) == "删去多余空格"
    other_delete = EditItem(paragraph_index=0, start=0, end=1, original="啊", revised="", type="delete")
    assert normalize_concise_reason("AI 校对建议", other_delete) == "删去多余字词"

    space_insert = EditItem(paragraph_index=0, start=0, end=0, original="", revised=" ", type="insert")
    assert normalize_concise_reason("AI 校对建议", space_insert) == "按规范补充空格"
    punct_insert = EditItem(paragraph_index=0, start=0, end=0, original="", revised="，", type="insert")
    assert normalize_concise_reason("AI 校对建议", punct_insert) == "补充缺失标点"
    char_insert = EditItem(paragraph_index=0, start=0, end=0, original="", revised="的", type="insert")
    assert normalize_concise_reason("AI 校对建议", char_insert) == "补充漏字或缺失成分"

    punct_replace = EditItem(paragraph_index=0, start=0, end=1, original=",", revised="，", type="replace")
    assert normalize_concise_reason("", punct_replace) == "标点规范修正"
    typo_replace = EditItem(paragraph_index=0, start=0, end=2, original="既使", revised="即使", type="replace")
    assert normalize_concise_reason("", typo_replace) == "疑似错别字或用词误写"
    phrase_replace = EditItem(
        paragraph_index=0, start=0, end=8, original="通过这次研究发现", revised="本研究结果表明", type="replace"
    )
    assert normalize_concise_reason("", phrase_replace) == "语病或表述规范修正"


def test_normalize_trims_trailing_punctuation_and_truncates():
    item = EditItem(paragraph_index=0, start=0, end=2, original="既使", revised="即使", type="replace")
    assert normalize_concise_reason("错别字，「既使」应为「即使」；", item) == "错别字，「既使」应为「即使」"
    long_text = "这是一个明显超长且啰嗦的修改理由需要被严格截断到二十个字符以内才行"
    normalized = normalize_concise_reason(long_text, item)
    assert len(normalized) == 20 and normalized.endswith("…")
    # 规则条目的简短理由原样保留（pipeline 只对 AI 条目调用该函数）。
    rule_reason = "中文语境应用全角逗号「，」"
    assert normalize_concise_reason(rule_reason, item) == rule_reason


def test_apply_notes_scores_exact_and_does_not_collide_in_same_paragraph():
    items = [
        EditItem(paragraph_index=0, start=2, end=4, original="加重", revised="", type="delete"),
        EditItem(paragraph_index=0, start=0, end=2, original="加重", revised="增加", type="replace"),
        EditItem(paragraph_index=0, start=5, end=6, original="的", revised="得", type="replace"),
    ]
    notes = [
        {"p": 0, "original": "加重", "revised": "", "reason": "语义重复，删去多余「加重」"},
        {"p": 0, "original": "的", "revised": "得", "reason": "结构助词误用"},
    ]
    _apply_notes_to_items(items, notes)
    assert items[0].reason == "语义重复，删去多余「加重」"
    assert items[1].reason == ""
    assert items[2].reason == "结构助词误用"


def test_apply_notes_handles_insert_with_empty_original():
    items = [
        EditItem(paragraph_index=0, start=1, end=1, original="", revised="，", type="insert"),
        EditItem(paragraph_index=0, start=3, end=3, original="", revised="。", type="insert"),
    ]
    notes = [
        {"p": 0, "original": "", "revised": "。", "reason": "句末缺句号"},
        {"p": 0, "original": "", "revised": "，", "reason": "并列成分间缺逗号"},
    ]
    _apply_notes_to_items(items, notes)
    assert items[0].reason == "并列成分间缺逗号"
    assert items[1].reason == "句末缺句号"


# ---------------------------------------------------------------------------
# 提示词：强制理由、系统提示独有标签、期刊规则
# ---------------------------------------------------------------------------


def test_prompt_requires_notes_and_keeps_tag_only_in_system_prompt():
    blocks = [Block(index=0, text="这是一个测试句子。")]
    messages = build_messages(blocks, request_notes=True)
    system, user = messages[0]["content"], messages[1]["content"]
    assert "<zhproof_notes>" in system
    assert "20 字以内" in system
    assert "每一处修改" in system
    assert '"AI 校对建议"' in system or "“AI 校对建议”" in system or "AI 校对建议" in system
    assert "语义重复，前文已有「加重」" in system
    assert "动宾搭配不当" in system
    assert "英文标点后应空一格" in system
    assert "缺少主语" in system
    assert "zhproof_notes" not in user
    assert user.rstrip().endswith(
        "请先返回修正后的全部 <p数字>...</p数字> 段落，并在末尾按系统要求为每处修改附带20字以内的简明理由。"
    )


def test_prompt_without_notes_keeps_original_closing_line():
    messages = build_messages([Block(index=0, text="这是一个测试句子。")], request_notes=False)
    system, user = messages[0]["content"], messages[1]["content"]
    assert "zhproof_notes" not in system and "zhproof_notes" not in user
    assert user.rstrip().endswith("请只返回修正后的文本，并严格保留所有 <p数字>...</p数字> 标签。")


def test_journal_prompt_contains_verbatim_opening_and_extracted_rules():
    journal = next(p for p in BUILTIN_PRESETS if p["id"] == "journal_full_context")
    prompt = journal["custom_prompt"]
    assert prompt.startswith(
        "在全文语境下，修正所有类型的错误，包括但不限于：错别字、语病、逻辑、标点、序号混乱、用词不当、术语不一致等；结合上下文，把控逻辑与信息一致性，避免断章取义改错；核验专业术语、数据、引用。"
    )
    for needle in (
        "参考文献中统一使用英文半角符号",
        "严禁将参考文献的英文标点或刊名中的 (中英文) 等括号改为中文全角标点",
        "[3-4]",
        "1.2 研究对象与筛选标准",
        "c²",
        "χ²",
        "（X±SD）",
        "（X±SD，单位）",
        "[n(%)]",
        "mmol·L-1",
        "信度系数 α",
        "20 d",
        "55 kg",
        "不编造研究或实验数据",
        "不得编造、补全或改动研究数据",
        "20 字以内",
        "AI 校对建议",
    ):
        assert needle in prompt, needle
