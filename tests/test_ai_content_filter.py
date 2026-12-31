"""AI 内容安全审核拦截（content_filter）识别与二分隔离测试。"""

from __future__ import annotations

import re
import unittest

from zhproof.ai.pipeline import ProofreadPipeline
from zhproof.ai.providers import (
    BaseProvider,
    ProviderError,
    format_content_filter_hint,
    is_content_filter_error,
)
from zhproof.ai.types import Block

_TAG_RE = re.compile(r"<p(\d+)>(.*?)</p\1>", re.S)


class _SelectiveFilterProvider(BaseProvider):
    def __init__(self, *, trigger_word: str = "", fail_mode: str = "filter") -> None:
        super().__init__({"id": "selective-filter", "type": "mock"})
        self.trigger_word = trigger_word
        self.fail_mode = fail_mode
        self.calls: list[str] = []

    def complete(self, messages, *, overrides=None) -> str:
        user = messages[-1]["content"]
        self.calls.append(user)
        if self.fail_mode == "timeout":
            raise ProviderError("模型请求超时（30s）", code="timeout")
        if self.trigger_word and self.trigger_word in user:
            raise ProviderError(
                "模型服务返回错误：Output data may contain inappropriate content.",
                code="content_filter",
            )
        # 只对正文区（排除“前文参考”块）里的 <pN> 做简单纠错
        body = user.split("【前文参考", 1)[-1] if "【前文参考" in user else user
        matches = list(_TAG_RE.finditer(user))
        # 去重保留最后的段落正文（避免 context_prefix 的相同标签）
        by_idx: dict[str, str] = {}
        for m in matches:
            by_idx[m.group(1)] = m.group(2).replace("错字", "正字")
        lines = [f"<p{k}>{v}</p{k}>" for k, v in by_idx.items()]
        del body
        return "\n".join(lines)


class ContentFilterTests(unittest.TestCase):
    def test_detection_helpers(self) -> None:
        self.assertTrue(is_content_filter_error("Output data may contain inappropriate content."))
        self.assertTrue(is_content_filter_error("DataInspectionFailed: unsafe"))
        self.assertTrue(is_content_filter_error("finish_reason=content_filter"))
        self.assertTrue(is_content_filter_error(ProviderError("arbitrary", code="content_filter")))
        self.assertFalse(is_content_filter_error(ProviderError("模型请求超时（30s）", code="timeout")))
        self.assertFalse(is_content_filter_error("HTTP 401 Invalid API key"))
        self.assertIn("内容安全审核拦截", format_content_filter_hint())

    def test_bisect_isolates_single_filtered_block(self) -> None:
        blocks = [
            Block(index=0, text="第一段有错字。"),
            Block(index=1, text="第二段包含敏感触发词。"),
            Block(index=2, text="第三段有错字。"),
            Block(index=3, text="第四段有错字。"),
        ]
        provider = _SelectiveFilterProvider(trigger_word="敏感触发词")
        events: list[tuple[str, dict]] = []
        result = ProofreadPipeline().check(
            blocks,
            provider,
            on_event=lambda et, payload: events.append((et, payload)),
        )
        self.assertEqual(result["ai_error"], "")
        fixed_paras = {
            item["paragraph_index"]
            for item in result["items"]
            if item.get("source") == "ai"
        }
        self.assertEqual(fixed_paras, {0, 2, 3})
        self.assertTrue(any("第 2 段" in w and "内容安全审核" in w for w in result["warnings"]))
        self.assertTrue(any(et == "status" and p.get("stage") == "content_filter_split" for et, p in events))

    def test_next_chunk_not_contaminated_by_filtered_prev_chunk(self) -> None:
        blocks = [
            Block(index=0, text="第一段正常错字。"),
            Block(index=1, text="第二段敏感触发词内容。" + "甲" * 120),
            Block(index=2, text="第三段正常错字。" + "乙" * 120),
            Block(index=3, text="第四段正常错字。" + "丙" * 120),
        ]
        provider = _SelectiveFilterProvider(trigger_word="敏感触发词")
        result = ProofreadPipeline().check(
            blocks,
            provider,
            options={"max_chars": 200, "max_blocks": 2},
        )
        self.assertEqual(result["ai_error"], "")
        fixed_paras = {
            item["paragraph_index"]
            for item in result["items"]
            if item.get("source") == "ai"
        }
        self.assertIn(0, fixed_paras)
        self.assertIn(2, fixed_paras)
        self.assertIn(3, fixed_paras)
        self.assertNotIn(1, fixed_paras)

    def test_all_blocks_filtered_returns_clear_error(self) -> None:
        blocks = [
            Block(index=0, text="敏感触发词一"),
            Block(index=1, text="敏感触发词二"),
        ]
        provider = _SelectiveFilterProvider(trigger_word="敏感触发词")
        result = ProofreadPipeline().check(blocks, provider)
        self.assertIn("内容安全审核拦截", result["ai_error"])
        self.assertTrue(any("内容安全审核拦截" in w for w in result["warnings"]))

    def test_non_filter_error_fails_fast_without_bisect(self) -> None:
        blocks = [
            Block(index=0, text="第一段"),
            Block(index=1, text="第二段"),
            Block(index=2, text="第三段"),
        ]
        provider = _SelectiveFilterProvider(fail_mode="timeout")
        result = ProofreadPipeline().check(blocks, provider)
        self.assertEqual(len(provider.calls), 1)
        self.assertIn("超时", result["ai_error"])


if __name__ == "__main__":
    unittest.main()
