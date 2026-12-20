"""v0.4.4 回归：stream_progress 细粒度阶段/比例事件与旧版 stream_complete 兼容。"""

from __future__ import annotations

import json
import time

from zhproof.ai.pipeline import ProofreadPipeline
from zhproof.ai.providers import CompletionResult
from zhproof.ai.types import Block


class _StreamingWithContentProvider:
    id = "stream-content"

    def stream_complete(
        self,
        messages,
        *,
        on_reasoning=None,
        on_content=None,
        overrides=None,
    ):
        if on_reasoning:
            on_reasoning("正在分析")
            on_reasoning("上下文")
        if on_content:
            on_content("<p0>这是一段")
            time.sleep(0.01)
            on_content("测试文本。</p0>")
        return CompletionResult(
            content="<p0>这是一段示例文本。</p0>",
            reasoning="正在分析上下文",
        )


class _LegacyStreamNoContentProvider:
    id = "stream-legacy"

    def stream_complete(self, messages, *, on_reasoning=None, overrides=None):
        if on_reasoning:
            on_reasoning("旧版流思考")
        return CompletionResult(
            content="<p0>旧版示例。</p0>",
            reasoning="旧版流思考",
        )


class _EvaluatorProvider:
    id = "eval"

    def complete_with_reasoning(self, messages, *, overrides=None):
        return CompletionResult(
            content=json.dumps([{"index": 0, "keep": True, "reason": "ok", "category": "错别字"}])
        )


def test_stream_progress_events_and_backward_compatibility():
    events: list[tuple[str, dict]] = []
    result = ProofreadPipeline().check(
        [Block(index=0, text="这是一段测试文本。")],
        _StreamingWithContentProvider(),
        options={"thinking_mode": "enabled", "enable_evaluator": True},
        evaluator_provider=_EvaluatorProvider(),
        on_event=lambda event, payload: events.append((event, payload)),
    )
    assert result["ai_error"] == ""
    assert any(item["revised"] == "示例" for item in result["items"])

    # 原有 status / thinking / chunk_progress 契约保持不变
    assert [p.get("stage") for e, p in events if e == "status"] == ["start", "done"]
    assert [p for e, p in events if e == "thinking"] == [
        {"text": "正在分析", "chunk_index": 0},
        {"text": "上下文", "chunk_index": 0},
    ]
    assert [p for e, p in events if e == "chunk_progress"] == [
        {
            "chunk_index": 0,
            "chunk_total": 1,
            "done": 1,
            "total": 1,
            "blocks": 1,
        }
    ]

    # 新增 stream_progress 覆盖全部阶段且 ratio 单调合法
    sp = [p for e, p in events if e == "stream_progress"]
    phases = [p["phase"] for p in sp]
    assert "rules_done" in phases
    assert "chunk_start" in phases
    assert "thinking" in phases
    assert "generating" in phases
    assert "evaluating" in phases

    ratios = [p["ratio"] for p in sp if p["phase"] == "generating"]
    assert ratios
    assert all(0.0 <= r <= 1.0 for r in ratios)
    assert ratios == sorted(ratios)


def test_legacy_stream_provider_without_on_content_still_works():
    events: list[tuple[str, dict]] = []
    result = ProofreadPipeline().check(
        [Block(index=0, text="旧版测试。")],
        _LegacyStreamNoContentProvider(),
        options={"thinking_mode": "enabled"},
        on_event=lambda event, payload: events.append((event, payload)),
    )
    assert result["ai_error"] == ""
    assert any(item["revised"] == "示例" for item in result["items"])
    phases = [p["phase"] for e, p in events if e == "stream_progress"]
    assert "rules_done" in phases
    assert "chunk_start" in phases
    assert "thinking" in phases
