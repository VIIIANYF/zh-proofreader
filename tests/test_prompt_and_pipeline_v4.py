from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from zhproof.ai.pipeline import (
    ProofreadPipeline,
    _apply_notes_to_items,
    parse_edit_notes,
    parse_tagged_output,
    parse_tagged_output_tolerant,
)
from zhproof.ai.prompt_store import (
    BUILTIN_PRESETS,
    CHECK_OPTION_KEYS,
    DEFAULT_PROMPTS_PATH,
    delete_prompt_preset,
    get_prompt_preset,
    load_prompts,
    save_prompt_preset,
)
from zhproof.ai.prompts import (
    OUTPUT_CONTRACT,
    SYSTEM_PROMPT,
    build_evaluator_messages,
    build_messages,
)
from zhproof.ai.providers import CompletionResult, ProviderError
from zhproof.ai.types import Block, EditItem
from zhproof.rag.store import RAGStore

TAG_RE = re.compile(r"<p(\d+)>(.*?)</p\1>", re.S)


class SimpleProvider:
    """只实现 complete(messages) 的旧式 Provider（与既有测试一致）。"""

    def __init__(self, transform=None, provider_id: str = "simple"):
        self.id = provider_id
        self._transform = transform or (lambda text: text)
        self.messages: list[list[dict[str, str]]] = []

    def complete(self, messages):
        self.messages.append(messages)
        content = messages[-1]["content"]

        def replace(match):
            index = match.group(1)
            return f"<p{index}>{self._transform(match.group(2))}</p{index}>"

        return TAG_RE.sub(replace, content)


class StreamingProvider:
    id = "streaming"

    def __init__(self):
        self.messages = []
        self.overrides = []

    def stream_complete(self, messages, *, on_reasoning=None, on_content=None, overrides=None):
        self.messages.append(messages)
        self.overrides.append(overrides)
        if on_reasoning:
            on_reasoning("先看")
            on_reasoning("原文")
        content = TAG_RE.sub(
            lambda m: f"<p{m.group(1)}>{m.group(2).replace('测试', '示例')}</p{m.group(1)}>",
            messages[-1]["content"],
        )
        if on_content:
            on_content(content)
        return CompletionResult(content=content, reasoning="先看原文")


class EvaluatorProvider:
    id = "evaluator"

    def __init__(self, output: str):
        self.output = output
        self.messages: list[list[dict[str, str]]] = []

    def complete(self, messages):
        self.messages.append(messages)
        return self.output


def _write_rag_fixture(tmp_path: Path) -> tuple[RAGStore, dict]:
    store = RAGStore(tmp_path / "rag.sqlite3")
    kb = store.create_kb("写作规范库")
    store.ingest_text(
        kb["id"],
        source_name="写作规范.docx",
        text=(
            "# 术语规范\n统计分析中应保留 χ²、±SD、P<0.05 等记号，并统一使用“一致性”。\n"
            "# 用词示例\n术语规范：本测试句子应使用示例一词。\n"
        ),
    )
    return store, kb


# ---------------------------------------------------------------------------
# prompt_store
# ---------------------------------------------------------------------------


def test_default_path_and_builtin_presets(tmp_path):
    assert DEFAULT_PROMPTS_PATH == Path.home() / ".zhproof" / "prompts.json"
    assert CHECK_OPTION_KEYS == (
        "typo",
        "grammar",
        "punctuation",
        "logic_consistency",
        "terminology",
        "numbering",
        "space",
        "enter",
    )
    assert len(BUILTIN_PRESETS) == 3
    data = load_prompts(tmp_path / "missing.json")
    assert data["active_id"] == "journal_full_context"
    presets = {preset["id"]: preset for preset in data["presets"]}
    assert set(presets) == {"journal_full_context", "general_options", "typos_conservative"}

    journal = presets["journal_full_context"]
    assert journal["name"] == "默认 · 学术论文全文语境校对"
    assert journal["mode"] == "custom" and journal["builtin"] is True
    assert all(journal["check_options"].values())
    for needle in (
        "在全文语境下，修正所有类型的错误，包括但不限于：错别字、语病、逻辑、标点、序号混乱、用词不当、术语不一致等；结合上下文，把控逻辑与信息一致性，避免断章取义改错；核验专业术语、数据、引用。",
        "c²",
        "χ²",
        "±SD",
        "P<0.05",
        "△",
        "#",
        "1.2 研究对象与筛选标准",
        "<zhproof_notes>",
        "不得编造",
    ):
        assert needle in journal["custom_prompt"]

    general = presets["general_options"]
    assert general["name"] == "通用中文校对（勾选模式）"
    assert general["mode"] == "options" and general["custom_prompt"] == ""
    assert all(general["check_options"].values())

    typos = presets["typos_conservative"]
    assert typos["name"] == "仅纠错别字（保守模式）"
    assert typos["mode"] == "options" and typos["custom_prompt"] == ""
    assert typos["check_options"]["typo"] is True
    assert all(not typos["check_options"][key] for key in CHECK_OPTION_KEYS if key != "typo")


def test_prompt_crud_builtin_restrictions_and_override_restore(tmp_path):
    path = tmp_path / "prompts.json"
    saved = save_prompt_preset(
        {
            "name": "我的自定义",
            "mode": "custom",
            "custom_prompt": "只改明显错误",
            "check_options": {"typo": True},
        },
        path,
        set_active=True,
    )
    assert saved["id"] and saved["builtin"] is False
    data = load_prompts(path)
    assert data["active_id"] == saved["id"]
    active = get_prompt_preset(data)
    assert active["id"] == saved["id"] and active["name"] == "我的自定义"
    assert active["check_options"]["typo"] is True
    assert active["check_options"]["grammar"] is False
    assert get_prompt_preset(data, saved["id"])["mode"] == "custom"
    assert path.exists()
    assert not list(tmp_path.glob("*.tmp"))

    data = delete_prompt_preset(saved["id"], path)
    assert data["active_id"] == "journal_full_context"
    assert saved["id"] not in {preset["id"] for preset in data["presets"]}

    # 纯内置预设不可删除。
    with pytest.raises(ValueError):
        delete_prompt_preset("general_options", path)
    assert "general_options" in {p["id"] for p in load_prompts(path)["presets"]}

    # 覆盖内置：保存覆盖项，不修改常量 BUILTIN_PRESETS；删除覆盖后恢复内置版本。
    original = next(p for p in BUILTIN_PRESETS if p["id"] == "general_options")
    original_name = original["name"]
    override = get_prompt_preset(data, "general_options")
    override["name"] = "我的通用版"
    override["custom_prompt"] = "覆盖项"
    override["check_options"]["typo"] = False
    save_prompt_preset(override, path)
    assert original["name"] == original_name
    loaded = get_prompt_preset(load_prompts(path), "general_options")
    assert loaded["name"] == "我的通用版" and loaded["builtin"] is True
    assert loaded["check_options"]["typo"] is False

    restored = delete_prompt_preset("general_options", path)
    restored_general = get_prompt_preset(restored, "general_options")
    assert restored_general["name"] == original_name
    assert restored_general["check_options"] == original["check_options"]
    assert "overridden" not in restored_general

    # 损坏文件回退内置，不抛异常。
    path.write_text("not-json{", encoding="utf-8")
    fallback = load_prompts(path)
    assert len(fallback["presets"]) == 3


# ---------------------------------------------------------------------------
# prompts
# ---------------------------------------------------------------------------


def test_build_messages_dual_mode_contract_rag_context_and_notes():
    blocks = [
        Block(index=0, text="既使这样。"),
        Block(index=1, text="按耐不住", kind="table_cell", table_index=1, row=2, col=3),
    ]
    tables = [
        {
            "table_index": 1,
            "row_count": 2,
            "column_count": 3,
            "data": [["表头一", "表头二", "表头三"], ["a", "b", "按耐不住"]],
        }
    ]
    rag_chunks = [
        {"source_name": "写作规范.docx", "heading": "术语规范", "content": "摘录内容ABC：统一使用“一致性”。"}
    ]
    prefix = [Block(index=7, text="上一段语境XYZ")]

    options_messages = build_messages(
        blocks,
        tables=tables,
        check_options={key: key == "typo" for key in CHECK_OPTION_KEYS},
        rag_chunks=rag_chunks,
        context_prefix=prefix,
        request_notes=False,
    )
    system, user = options_messages[0]["content"], options_messages[1]["content"]
    assert system.startswith(SYSTEM_PROMPT)
    assert OUTPUT_CONTRACT in system
    assert "zhproof_notes" not in system and "zhproof_notes" not in user
    assert "错别字" in user and "标点符号" not in user
    assert "【待校对文本】" in user
    assert "<p0>既使这样。</p0>" in user
    assert "【表格结构】" in user and "【单元格标签】" in user
    assert "p1 = 表格 1 第2行第3列" in user
    assert "【本地知识库参考规范】" in user
    for needle in ("写作规范.docx", "术语规范", "摘录内容ABC"):
        assert needle in user
    assert "【前文语境（只读参考，勿输出标签）】" in user
    assert "〔段 7〕上一段语境XYZ" in user
    assert "<p7>" not in user
    assert "⟦图片1⟧" in OUTPUT_CONTRACT

    custom_messages = build_messages(
        blocks,
        prompt_mode="custom",
        custom_prompt="自定义校对XYZ",
        request_notes=True,
    )
    system, user = custom_messages[0]["content"], custom_messages[1]["content"]
    assert OUTPUT_CONTRACT in system
    assert "自定义校对XYZ" in user
    assert "zhproof_notes" in system
    assert "zhproof_notes" not in user
    assert "<zhproof_notes>" not in user
    assert "【表格结构】" not in user
    # 块 1 本身是表格单元格，因此自定义模式仍保留【单元格标签】映射。
    assert "【单元格标签】" in user

    # 兼容旧的三个开关：check_options 缺省时仍按 check_* 生成范围。
    legacy = build_messages(blocks[:1], check_punctuation=False, check_space=False, check_enter=False)
    assert "错别字、标点、语法与常见搭配" in legacy[1]["content"]

    evaluator = build_evaluator_messages(blocks[:1], [{"original": "既使", "revised": "即使"}])
    eval_user = evaluator[1]["content"]
    assert '"index": 0' in eval_user and '"keep": true' in eval_user
    assert "严格 JSON 数组" in eval_user
    assert "【候选修改】" in eval_user


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------


def test_strict_and_tolerant_tagged_parsing_with_think_and_notes():
    blocks = [Block(index=0, text="原文"), Block(index=1, text="第二段")]
    assert parse_tagged_output("<p0>修改后</p0>\n<p1>第二段</p1>", blocks) == {
        0: "修改后",
        1: "第二段",
    }
    with pytest.raises(ProviderError):
        parse_tagged_output("<p0>只有一段</p0>", blocks)

    assert parse_tagged_output_tolerant("<p0>修改后</p0>", blocks) == {0: "修改后", 1: "第二段"}
    with pytest.raises(ProviderError):
        parse_tagged_output_tolerant("完全没有标签", blocks)

    noisy = (
        "<think>先想想 <p1>这段是思考，不应被匹配</p1></think>\n"
        "```text\n<p0>修改后</p0><p1>第二段</p1>\n```\n"
        '<zhproof_notes>[{"p": 0, "original": "原文", "revised": "修改后", '
        '"reason": "笔误", "category": "错别字"}]</zhproof_notes>'
    )
    assert parse_tagged_output(noisy, blocks) == {0: "修改后", 1: "第二段"}
    assert parse_tagged_output_tolerant(noisy, blocks) == {0: "修改后", 1: "第二段"}
    notes = parse_edit_notes(noisy)
    assert notes == [
        {
            "p": 0,
            "original": "原文",
            "revised": "修改后",
            "reason": "笔误",
            "category": "错别字",
        }
    ]

    # 单段纯文本兜底保持不变。
    assert parse_tagged_output("只有纯文本", [Block(index=0, text="原文")]) == {0: "只有纯文本"}


def test_parse_edit_notes_tolerates_fences_malformed_entries_and_salvage():
    fenced = (
        "<zhproof_notes>\n```json\n"
        '[{"p": 0, "original": "甲", "revised": "乙", "reason": "原因一", "category": "术语", "confidence": 0.8},'
        ' {"p": "bad", "original": "x"}, "oops", {"p": 1, "original": "丙", "revised": "丁", '
        '"reason": "原因二", "category": "错别字"}]\n```\n</zhproof_notes>'
    )
    notes = parse_edit_notes(fenced)
    assert [note["p"] for note in notes] == [0, 1]
    assert notes[0]["confidence"] == 0.8
    assert "confidence" not in notes[1]

    # 尾随逗号导致整体 JSON 非法：用 raw_decode 逐个对象抢救。
    salvage = (
        '<zhproof_notes>模型说明：先看问题，[{"p": 1, "original": "原文", "revised": "修订", '
        '"reason": "r1", "category": "术语"}, {"p": 2, "bad": true},] 另外 '
        '{"p": 0, "original": "甲", "revised": "乙", "reason": "r2", "category": "c2"} 完</zhproof_notes>'
    )
    notes = parse_edit_notes(salvage)
    assert {note["p"] for note in notes} == {0, 1}
    assert next(note for note in notes if note["p"] == 1)["category"] == "术语"

    # 没有包裹标签时，围栏中的合法数组也能解析。
    bare = '说明：\n```json\n[{"p": 3, "original": "a", "revised": "b", "reason": "r", "category": "c"}]\n```'
    assert parse_edit_notes(bare)[0]["p"] == 3
    assert parse_edit_notes("无任何提示") == []


def test_apply_notes_to_items_exact_substring_and_no_overwrite_on_empty():
    items = [
        EditItem(paragraph_index=0, start=0, end=2, original="既使", revised="即使", reason="旧原因"),
        EditItem(paragraph_index=1, start=0, end=4, original="按耐不住", revised="按捺不住"),
        EditItem(paragraph_index=2, start=0, end=1, original="甲", revised="乙"),
    ]
    notes = [
        {
            "p": 0,
            "original": "既使",
            "revised": "即使",
            "reason": "错别字修正",
            "category": "错别字",
            "confidence": 0.9,
        },
        {"p": 1, "original": "按耐", "revised": "按捺", "reason": "规范写法", "category": "术语"},
        {"p": 2, "original": "不存在", "revised": "别的", "reason": "不应命中", "category": "x"},
    ]
    _apply_notes_to_items(items, notes)
    assert items[0].reason == "错别字修正" and items[0].category == "错别字"
    assert items[0].confidence == 0.9
    assert items[1].reason == "规范写法" and items[1].category == "术语"
    assert items[2].reason == "" and items[2].category == "" and items[2].confidence is None

    _apply_notes_to_items(
        items, [{"p": 0, "original": "既使", "revised": "即使", "reason": "", "category": ""}]
    )
    assert items[0].reason == "错别字修正" and items[0].category == "错别字"


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------


def test_pipeline_honors_prompt_mode_and_check_options():
    blocks = [Block(index=0, text="这是一个测试句子。")]
    provider = SimpleProvider(lambda text: text.replace("测试", "示例"))
    pipeline = ProofreadPipeline()
    result = pipeline.check(
        blocks,
        provider,
        options={
            "prompt_mode": "custom",
            "custom_prompt": "只按自定义要求XYZ",
            "check_options": {key: False for key in CHECK_OPTION_KEYS},
            "thinking_mode": "enabled",
            "reasoning_effort": "high",
            "thinking_dialect": "deepseek",
        },
    )
    assert result["items"] and result["ai_error"] == ""
    system, user = provider.messages[0][0]["content"], provider.messages[0][1]["content"]
    assert "只按自定义要求XYZ" in user
    assert OUTPUT_CONTRACT in system
    # 非 mock Provider 默认在 system 中要求 notes，但 user prompt 不能出现该标签字面量。
    assert "zhproof_notes" in system and "zhproof_notes" not in user
    assert result["reasoning"] == ""
    assert result["rag_refs"] == []

    mock_like = SimpleProvider(provider_id="mock")
    pipeline.check(blocks, mock_like)
    assert "zhproof_notes" not in mock_like.messages[0][0]["content"]

    options_provider = SimpleProvider(lambda text: text)
    pipeline.check(
        blocks,
        options_provider,
        options={"prompt_mode": "options", "check_options": {"typo": True}},
    )
    user = options_provider.messages[0][1]["content"]
    assert "错别字" in user and "标点符号" not in user


def test_chunking_context_prefix_and_new_defaults():
    blocks = [Block(index=0, text="第一段" + "甲" * 20), Block(index=1, text="第二段乙乙"), Block(index=2, text="第三段丙丙")]
    provider = SimpleProvider(lambda text: text)
    ProofreadPipeline().check(blocks, provider, options={"max_chars": 100, "max_blocks": 1})
    assert len(provider.messages) == 3
    first, second, third = (messages[1]["content"] for messages in provider.messages)
    assert "【前文语境" not in first
    assert "【前文语境（只读参考，勿输出标签）】" in second
    assert "〔段 0〕第一段" in second and "<p0>" not in second
    assert "【前文语境（只读参考，勿输出标签）】" in third
    assert "〔段 1〕第二段乙乙" in third and "<p1>" not in third
    assert "<p2>第三段丙丙</p2>" in third

    # 默认 max_blocks 已从 30 提升到 400：35 段只调用一次。
    many = [Block(index=index, text=f"第{index}段内容") for index in range(35)]
    bulk = SimpleProvider(lambda text: text)
    ProofreadPipeline().check(many, bulk)
    assert len(bulk.messages) == 1


def test_real_rag_store_lexical_and_fake_embedding_integration(tmp_path):
    store, kb = _write_rag_fixture(tmp_path)

    class FakeEmbedClient:
        model = "fake-embed"

        def embed_texts(self, texts):
            return [[1.0 if "统计" in text else 0.0, 1.0 if "统计" in text else 0.1, 0.2] for text in texts]

    # 纯词法检索：不提供 embed_client。
    blocks = [Block(index=0, text="统计结果中这个测试句子需要保留 χ² 与 ±SD，P<0.05。")]
    lexical_provider = SimpleProvider(lambda text: text.replace("测试", "示例"))
    lexical = ProofreadPipeline().check(
        blocks,
        lexical_provider,
        options={"kb_ids": [kb["id"]], "rag_top_k": 3},
        rag_store=store,
    )
    assert lexical["rag_refs"] and "写作规范.docx/术语规范" in lexical["rag_refs"]
    assert "【本地知识库参考规范】" in lexical_provider.messages[0][1]["content"]
    assert any(item["source"] == "ai" for item in lexical["items"])

    # 混合检索：写入向量并用 fake embed client 查询。
    kb_hybrid = store.create_kb("统计规范")
    ingest = store.ingest_text(
        kb_hybrid["id"],
        source_name="统计规范.docx",
        text="# 统计记号\n统计结果中应保留 χ² 与 ±SD，P<0.05 一律使用斜体 P 并保留原始数值。",
        embed_fn=FakeEmbedClient().embed_texts,
        embedding_model="fake-embed",
    )
    assert ingest["embedded"] is True
    client = FakeEmbedClient()
    hybrid_provider = SimpleProvider(lambda text: text.replace("测试", "示例"))
    hybrid = ProofreadPipeline().check(
        blocks,
        hybrid_provider,
        options={
            "kb_ids": [kb_hybrid["id"]],
            "rag_top_k": 3,
            "embedding_model": "fake-embed",
        },
        rag_store=store,
        embed_client=client,
    )
    assert hybrid["rag_refs"] and "统计规范.docx/统计记号" in hybrid["rag_refs"]
    ai_items = [item for item in hybrid["items"] if item["source"] == "ai"]
    assert ai_items and all(item["rag_refs"] for item in ai_items)
    assert {"category", "confidence", "rag_refs"} <= set(ai_items[0])
    store.close()


def test_optional_evaluator_pass_and_error_fallback():
    blocks = [Block(index=0, text="这是一个测试句子，另一个测试句子。")]
    pipeline = ProofreadPipeline()
    evaluator = EvaluatorProvider(
        '复核结果如下：\n```json\n['
        '{"index": 0, "keep": true, "reason": "确认是错别字", "category": "错别字", "confidence": 0.9},'
        '{"index": 1, "keep": false, "reason": "属于文风偏好", "category": "文风", "confidence": 0.2}'
        "]\n```\n以上。"
    )
    events: list[tuple[str, dict]] = []
    result = pipeline.check(
        blocks,
        SimpleProvider(lambda text: text.replace("测试", "示例")),
        options={"enable_evaluator": True},
        evaluator_provider=evaluator,
        on_event=lambda event, payload: events.append((event, payload)),
    )
    ai_items = [item for item in result["items"] if item["source"] == "ai"]
    assert len(ai_items) == 1
    assert ai_items[0]["category"] == "错别字"
    assert ai_items[0]["reason"] == "确认是错别字"
    assert ai_items[0]["confidence"] == 0.9
    assert result["evaluator_stats"] == {"checked": 2, "kept": 1, "dropped": 1}
    evaluator_events = [payload for event, payload in events if event == "evaluator"]
    assert evaluator_events == [{"checked": 2, "kept": 1, "dropped": 1}]
    eval_messages = evaluator.messages[0]
    assert "候选修改" in eval_messages[1]["content"]
    assert '"index": 0' in eval_messages[1]["content"]

    # 没有启用 Evaluator 时不调用评估模型、不产生 evaluator 事件。
    plain_evaluator = EvaluatorProvider("[]")
    plain = pipeline.check(
        blocks,
        SimpleProvider(lambda text: text.replace("测试", "示例")),
        evaluator_provider=plain_evaluator,
    )
    assert plain_evaluator.messages == []
    assert plain["evaluator_stats"] == {}

    # Evaluator 输出损坏：给出警告并保留全部 AI 修改。
    broken = pipeline.check(
        blocks,
        SimpleProvider(lambda text: text.replace("测试", "示例")),
        options={"enable_evaluator": True},
        evaluator_provider=EvaluatorProvider("抱歉，我无法按要求输出。"),
    )
    assert len([item for item in broken["items"] if item["source"] == "ai"]) == 2
    assert any("Evaluator" in warning for warning in broken["warnings"])
    assert broken["evaluator_stats"]["kept"] == 2
    assert broken["evaluator_stats"]["checked"] == 0
    assert "error" in broken["evaluator_stats"]


def test_complete_with_reasoning_typeerror_fallbacks():
    class LegacyReasoningProvider:
        id = "legacy-reasoning"

        def __init__(self):
            self.calls: list[str] = []

        def complete_with_reasoning(self, messages):  # 不接受 overrides
            self.calls.append("cwr")
            content = TAG_RE.sub(
                lambda m: f"<p{m.group(1)}>{m.group(2).replace('测试', '示例')}</p{m.group(1)}>",
                messages[-1]["content"],
            )
            return CompletionResult(content=content, reasoning="先核对上下文")

        def complete(self, messages):
            self.calls.append("complete")
            return ""

    provider = LegacyReasoningProvider()
    events: list[tuple[str, dict]] = []
    result = ProofreadPipeline().check(
        [Block(index=0, text="这是一个测试句子。")],
        provider,
        options={"thinking_mode": "enabled", "reasoning_effort": "high"},
        on_event=lambda event, payload: events.append((event, payload)),
    )
    assert provider.calls[0] == "cwr"
    assert result["ai_error"] == ""
    assert any(item["source"] == "ai" and item["revised"] == "示例" for item in result["items"])
    assert result["reasoning"] == "先核对上下文"
    assert ("thinking", {"text": "先核对上下文", "chunk_index": 0}) in events

    class BrokenReasoningProvider:
        id = "broken-reasoning"

        def __init__(self):
            self.calls: list[str] = []

        def complete_with_reasoning(self, messages, *, overrides=None):
            self.calls.append("cwr")
            raise TypeError("reasoning unsupported")

        def complete(self, messages):
            self.calls.append("complete")
            return TAG_RE.sub(
                lambda m: f"<p{m.group(1)}>{m.group(2).replace('测试', '示例')}</p{m.group(1)}>",
                messages[-1]["content"],
            )

    broken = BrokenReasoningProvider()
    fallback = ProofreadPipeline().check(
        [Block(index=0, text="这是一个测试句子。")],
        broken,
        options={"thinking_mode": "enabled"},
    )
    assert "cwr" in broken.calls and "complete" in broken.calls
    assert fallback["ai_error"] == ""
    assert any(item["revised"] == "示例" for item in fallback["items"])


def test_all_event_types_and_callback_errors_are_swallowed(tmp_path):
    store, kb = _write_rag_fixture(tmp_path)
    events: list[tuple[str, dict]] = []
    evaluator = EvaluatorProvider(
        '[{"index": 0, "keep": true, "reason": "保留", "category": "错别字", "confidence": 0.95}]'
    )
    result = ProofreadPipeline().check(
        [Block(index=0, text="这是一个测试句子。")],
        StreamingProvider(),
        options={
            "kb_ids": [kb["id"]],
            "rag_top_k": 3,
            "enable_evaluator": True,
            "thinking_mode": "enabled",
        },
        rag_store=store,
        evaluator_provider=evaluator,
        on_event=lambda event, payload: events.append((event, payload)),
    )
    event_types = {event for event, _ in events}
    assert {"status", "rag", "thinking", "chunk_progress", "evaluator"} <= event_types
    thinking = [payload for event, payload in events if event == "thinking"]
    assert thinking == [
        {"text": "先看", "chunk_index": 0},
        {"text": "原文", "chunk_index": 0},
    ]
    progress = [payload for event, payload in events if event == "chunk_progress"]
    assert progress == [
        {
            "chunk_index": 0,
            "chunk_total": 1,
            "done": 1,
            "total": 1,
            "blocks": 1,
        }
    ]
    rag_event = next(payload for event, payload in events if event == "rag")
    assert rag_event["count"] >= 1 and rag_event["chunk_index"] == 0
    assert result["rag_refs"] == rag_event["refs"]
    assert result["reasoning"] == "先看原文"
    assert result["evaluator_stats"] == {"checked": 1, "kept": 1, "dropped": 0}
    assert [payload.get("stage") for event, payload in events if event == "status"] == [
        "start",
        "done",
    ]

    # 回调自身抛错不影响结果。
    def bad_callback(event, payload):
        raise RuntimeError("callback exploded")

    resilient = ProofreadPipeline().check(
        [Block(index=0, text="这是一个测试句子。")],
        SimpleProvider(lambda text: text.replace("测试", "示例")),
        on_event=bad_callback,
    )
    assert any(item["revised"] == "示例" for item in resilient["items"])
    assert resilient["ai_error"] == ""
    store.close()
