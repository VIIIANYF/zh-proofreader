from __future__ import annotations

import copy
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from zhproof.ai.config import (
    BUILTIN_CONFIG,
    get_embedding_config,
    load_config,
    update_embedding_config,
    validate_config,
)
from zhproof.ai.providers import (
    CompletionResult,
    MockProvider,
    OpenAICompatibleProvider,
    OpenAIEmbeddingClient,
    ProviderError,
    ThinkTagSplitter,
    build_thinking_payload,
    compute_dynamic_timeout,
    detect_thinking_dialect,
    strip_think_tags,
)


class _ChatHandler(BaseHTTPRequestHandler):
    records: list[dict] = []
    scenario = "json"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def _write_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _write_sse(self, events: list) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            for event in events:
                data = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
                self.wfile.write(("data: " + data + "\n\n").encode("utf-8"))
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        type(self).records.append(
            {"path": self.path, "payload": payload, "headers": dict(self.headers)}
        )
        scenario = type(self).scenario

        if scenario == "sse_reasoning":
            self._write_sse(
                [
                    {"choices": [{"delta": {"role": "assistant", "reasoning_content": "先分析"}}]},
                    {"choices": [{"delta": {"reasoning": "再确认"}}]},
                    {"choices": [{"delta": {"content": "最终"}}]},
                    {"choices": [{"delta": {"content": "答案"}}], "usage": {"total_tokens": 21}},
                ]
            )
            return
        if scenario == "sse_inline":
            full = "开头<think>这是思考</think>这是答案"
            events = [
                {"choices": [{"delta": {"content": full[i:i + 2]}}]}
                for i in range(0, len(full), 2)
            ]
            events.append({"choices": [], "usage": {"total_tokens": 12}})
            self._write_sse(events)
            return
        if scenario == "sse_contents_only":
            self._write_sse([{"choices": [{"delta": {"content": "流式纯正文"}}]}])
            return
        if scenario == "sse_empty":
            self._write_sse(
                [
                    {"choices": [{"delta": {"reasoning_content": "只有思考"}}]},
                    {"choices": [{"delta": {"content": "--"}}]},
                ]
            )
            return
        if scenario == "retry_reasoning_effort":
            if "reasoning_effort" in payload:
                self._write_json(
                    400, {"error": {"message": "Unsupported parameter: reasoning_effort"}}
                )
                return
            self._write_json(200, {"choices": [{"message": {"content": "重试成功"}}]})
            return
        if scenario == "retry_temperature":
            if "temperature" in payload:
                self._write_json(
                    400, {"error": {"message": "temperature is not supported by this model"}}
                )
                return
            self._write_json(200, {"choices": [{"message": {"content": "温度兼容成功"}}]})
            return
        if scenario == "retry_thinking":
            if "thinking" in payload:
                self._write_json(
                    400, {"error": {"message": "thinking is not supported for this model"}}
                )
                return
            self._write_json(200, {"choices": [{"message": {"content": "思考兼容成功"}}]})
            return
        if scenario == "empty":
            self._write_json(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": "<think>只有思考</think>",
                                "reasoning_content": "只有思考",
                            }
                        }
                    ]
                },
            )
            return
        if scenario == "empty_stream":
            self._write_json(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": "<think>只有思考</think>",
                                "reasoning_content": "只有思考",
                            }
                        }
                    ]
                },
            )
            return
        if scenario == "length_retry_json":
            if "max_tokens" in payload:
                self._write_json(
                    200,
                    {
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {
                                    "content": "",
                                    "reasoning_content": "思考被截断",
                                },
                            }
                        ],
                        "usage": {
                            "completion_tokens": 128,
                            "completion_tokens_details": {"reasoning_tokens": 128},
                        },
                    },
                )
                return
            self._write_json(
                200,
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": "重试成功正文",
                                "reasoning_content": "完整思考",
                            },
                        }
                    ],
                    "usage": {"completion_tokens": 200},
                },
            )
            return
        if scenario == "length_retry_sse":
            if "max_tokens" in payload:
                self._write_sse(
                    [
                        {"choices": [{"delta": {"reasoning_content": "思考中"}}]},
                        {
                            "choices": [{"delta": {}, "finish_reason": "length"}],
                            "usage": {
                                "completion_tokens": 64,
                                "completion_tokens_details": {"reasoning_tokens": 64},
                            },
                        },
                    ]
                )
                return
            self._write_sse(
                [
                    {"choices": [{"delta": {"reasoning_content": "重新思考"}}]},
                    {"choices": [{"delta": {"content": "流式重试成功"}}]},
                    {
                        "choices": [{"delta": {}, "finish_reason": "stop"}],
                        "usage": {"completion_tokens": 90},
                    },
                ]
            )
            return
        if scenario == "length_always_sse":
            self._write_sse(
                [
                    {"choices": [{"delta": {"reasoning_content": "一直思考"}}]},
                    {
                        "choices": [{"delta": {}, "finish_reason": "length"}],
                        "usage": {
                            "completion_tokens": 512,
                            "completion_tokens_details": {"reasoning_tokens": 512},
                        },
                    },
                ]
            )
            return
        if scenario == "length_always_json":
            self._write_json(
                200,
                {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": "", "reasoning_content": "思考过长"},
                        }
                    ],
                    "usage": {
                        "completion_tokens": 512,
                        "completion_tokens_details": {"reasoning_tokens": 512},
                    },
                },
            )
            return
        if scenario == "retry_max_tokens":
            if "max_tokens" in payload:
                self._write_json(
                    400,
                    {"error": {"message": "Unsupported parameter: max_tokens"}},
                )
                return
            self._write_json(200, {"choices": [{"message": {"content": "max_tokens兼容成功"}}]})
            return
        if scenario == "sse_inline_error":
            self._write_sse(
                [
                    {"error": {"message": "upstream overloaded"}},
                ]
            )
            return
        if scenario == "dedup_reasoning_json":
            self._write_json(
                200,
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": "答案",
                                "reasoning_content": "相同思考",
                                "reasoning": "相同思考",
                            },
                        }
                    ]
                },
            )
            return
        if scenario == "dedup_reasoning_sse":
            self._write_sse(
                [
                    {
                        "choices": [
                            {
                                "delta": {
                                    "reasoning_content": "相同片段",
                                    "reasoning": "相同片段",
                                }
                            }
                        ]
                    },
                    {"choices": [{"delta": {"content": "答案"}}]},
                ]
            )
            return
        # 默认：普通（非流式）JSON 响应，沿用旧版字段结构。
        self._write_json(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": "<p0>即使这样，你好世界。</p0>",
                            "reasoning_content": "先判断错别字",
                            "reasoning": "再组织句子",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )


class _EmbeddingHandler(BaseHTTPRequestHandler):
    records: list[dict] = []
    scenario = "ok"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).records.append(
            {"path": self.path, "payload": payload, "headers": dict(self.headers)}
        )
        if type(self).scenario == "schema_error":
            body = json.dumps({"object": "list", "data": "oops"}).encode("utf-8")
        else:
            inputs = payload.get("input") or []
            dims = int(payload.get("dimensions") or 3)
            data = []
            # 故意倒序返回，由客户端按 index 重排。
            for order in range(len(inputs)):
                index = len(inputs) - 1 - order
                vector = [float(index), float(len(inputs)), float(len(str(inputs[index])))]
                if dims <= len(vector):
                    vector = vector[:dims]
                else:
                    vector = vector + [0.0] * (dims - len(vector))
                data.append({"object": "embedding", "index": index, "embedding": vector})
            body = json.dumps(
                {
                    "object": "list",
                    "data": data,
                    "model": payload.get("model"),
                    "usage": {"prompt_tokens": len(inputs), "total_tokens": len(inputs)},
                },
                ensure_ascii=False,
            ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ThinkTagSplitterTests(unittest.TestCase):
    def test_char_by_char_multiple_blocks(self):
        text = "甲<think>乙丙</think>丁<think>戊</think>己"
        splitter = ThinkTagSplitter()
        pieces: list[tuple[str, str]] = []
        for char in text:
            pieces.extend(splitter.feed(char))
        pieces.extend(splitter.flush())
        content = "".join(value for kind, value in pieces if kind == "content")
        reasoning = "".join(value for kind, value in pieces if kind == "reasoning")
        self.assertEqual(content, "甲丁己")
        self.assertEqual(reasoning, "乙丙戊")

    def test_partial_tags_and_unclosed_flush(self):
        splitter = ThinkTagSplitter()
        self.assertEqual(splitter.feed("<th"), [])
        self.assertEqual(splitter.feed("ink>内"), [("reasoning", "内")])
        self.assertEqual(splitter.feed("心</th"), [("reasoning", "心")])
        self.assertEqual(splitter.feed("ink>正文"), [("content", "正文")])
        self.assertEqual(splitter.flush(), [])
        # 未闭合的 <think> 在 flush 时按 reasoning 输出，包括末尾的半个闭合标签。
        splitter = ThinkTagSplitter()
        emitted = splitter.feed("前言<think>尾")
        self.assertEqual(emitted, [("content", "前言"), ("reasoning", "尾")])
        self.assertEqual(splitter.feed("</thi"), [])
        self.assertEqual(splitter.flush(), [("reasoning", "</thi")])
        self.assertEqual(splitter.flush(), [])

    def test_strip_think_tags_variants(self):
        self.assertEqual(
            strip_think_tags(" <think>思考A</think> 答案A<think>思考B</think>答案B "),
            ("答案A答案B", "思考A思考B"),
        )
        self.assertEqual(
            strip_think_tags("普通文本"), ("普通文本", "")
        )
        self.assertEqual(
            strip_think_tags("<think>没有闭合的思考"), ("", "没有闭合的思考")
        )
        self.assertEqual(strip_think_tags(""), ("", ""))


class ThinkingPayloadTests(unittest.TestCase):
    def test_detect_thinking_dialect(self):
        self.assertEqual(
            detect_thinking_dialect("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
            "dashscope",
        )
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "qwen3-max"), "dashscope")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "qwq-plus"), "dashscope")
        self.assertEqual(
            detect_thinking_dialect("https://api.deepseek.com/v1", "deepseek-chat"), "deepseek"
        )
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "deepseek-r1-0528"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "deepseek-v3.2"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "glm-4.5-air"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "doubao-pro"), "deepseek")
        self.assertEqual(
            detect_thinking_dialect("https://openrouter.ai/api/v1", "anthropic/claude-3.5"), "openrouter"
        )
        # 网关域名优先于模型名。
        self.assertEqual(
            detect_thinking_dialect("https://openrouter.ai/api/v1", "deepseek/deepseek-r1"),
            "openrouter",
        )
        self.assertEqual(
            detect_thinking_dialect("https://api.openai.com/v1", "gpt-4o"), "openai"
        )
        self.assertEqual(
            detect_thinking_dialect(
                "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-pro"
            ),
            "openai",
        )
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "o3-mini"), "openai")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "gpt-5.1"), "openai")
        # 不能把含 o1 的普通词误判为 openai。
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "video1-model"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "audio3"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "my-gpt-50"), "deepseek")
        self.assertEqual(detect_thinking_dialect("http://localhost/v1", "custom"), "deepseek")
        self.assertEqual(
            detect_thinking_dialect("https://api.openai.com/v1", "gpt-4o", "openrouter"), "openrouter"
        )
        self.assertEqual(
            detect_thinking_dialect("https://api.openai.com/v1", "gpt-4o", "none"), "none"
        )

    def test_build_thinking_payload_per_dialect_and_no_mutation(self):
        base = {
            "base_url": "http://localhost/v1",
            "model": "custom-model",
            "thinking_mode": "enabled",
            "reasoning_effort": "high",
            "thinking_dialect": "dashscope",
        }
        snapshot = copy.deepcopy(base)
        self.assertEqual(build_thinking_payload(base), ({"enable_thinking": True}, True))

        base["thinking_dialect"] = "deepseek"
        self.assertEqual(
            build_thinking_payload(base), ({"thinking": {"type": "enabled"}}, True)
        )
        base["thinking_dialect"] = "openai"
        self.assertEqual(build_thinking_payload(base), ({"reasoning_effort": "high"}, True))
        base["thinking_dialect"] = "openrouter"
        self.assertEqual(
            build_thinking_payload(base),
            ({"reasoning": {"enabled": True, "effort": "high"}}, True),
        )
        base["thinking_dialect"] = "none"
        self.assertEqual(build_thinking_payload(base), ({}, False))

        base["thinking_dialect"] = "deepseek"
        base["thinking_mode"] = "disabled"
        self.assertEqual(
            build_thinking_payload(base), ({"thinking": {"type": "disabled"}}, False)
        )
        base["thinking_dialect"] = "dashscope"
        self.assertEqual(
            build_thinking_payload(base), ({"enable_thinking": False}, False)
        )
        base["thinking_dialect"] = "openai"
        self.assertEqual(build_thinking_payload(base), ({}, False))
        base["thinking_dialect"] = "openrouter"
        self.assertEqual(
            build_thinking_payload(base), ({"reasoning": {"enabled": False}}, False)
        )

        # default：即使配置了方言和 effort，也不发任何思考参数。
        base["thinking_mode"] = "default"
        base["thinking_dialect"] = "deepseek"
        self.assertEqual(build_thinking_payload(base), ({}, False))

        # overrides 优先，且不影响原 config。
        original = {
            "base_url": "http://localhost/v1",
            "model": "custom-model",
            "thinking_mode": "default",
            "reasoning_effort": "low",
            "thinking_dialect": "deepseek",
        }
        untouched = copy.deepcopy(original)
        extra, enabled = build_thinking_payload(
            original,
            {"thinking_mode": "enabled", "reasoning_effort": "high", "thinking_dialect": "openai"},
        )
        self.assertEqual(extra, {"reasoning_effort": "high"})
        self.assertTrue(enabled)
        self.assertEqual(original, untouched)
        self.assertEqual(build_thinking_payload(base), ({}, False))

    def test_compute_dynamic_timeout(self):
        messages = [{"role": "user", "content": "字" * 1000}]
        self.assertEqual(compute_dynamic_timeout({}, messages, False), 180.0)
        self.assertEqual(compute_dynamic_timeout({"timeout_seconds": 300}, messages, False), 300.0)
        self.assertEqual(compute_dynamic_timeout({"timeout_seconds": 60}, messages, False), 110.0)
        # 90 + 2 * 60 = 210
        large = [{"role": "user", "content": "字" * 2000}]
        self.assertEqual(compute_dynamic_timeout({}, large, True), 210.0)
        self.assertEqual(compute_dynamic_timeout({}, large, False), 180.0)
        self.assertEqual(
            compute_dynamic_timeout({"timeout_seconds": 60}, large, False), 130.0
        )
        huge = [{"role": "user", "content": "字" * 100000}]
        self.assertEqual(compute_dynamic_timeout({}, huge, True), 900.0)
        self.assertEqual(
            compute_dynamic_timeout({"timeout_seconds": 1000}, messages, True), 900.0
        )
        self.assertEqual(
            compute_dynamic_timeout({"timeout_seconds": 10}, [{"role": "user", "content": ""}], False),
            90.0,
        )


class _ServerMixin:
    @classmethod
    def setUpClass(cls):
        cls.chat_server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
        cls.chat_thread = threading.Thread(target=cls.chat_server.serve_forever, daemon=True)
        cls.chat_thread.start()
        cls.embed_server = ThreadingHTTPServer(("127.0.0.1", 0), _EmbeddingHandler)
        cls.embed_thread = threading.Thread(target=cls.embed_server.serve_forever, daemon=True)
        cls.embed_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.chat_server.server_address[1]}/v1"
        cls.embed_base_url = f"http://127.0.0.1:{cls.embed_server.server_address[1]}/v1"

    @classmethod
    def tearDownClass(cls):
        for server, thread in (
            (cls.chat_server, cls.chat_thread),
            (cls.embed_server, cls.embed_thread),
        ):
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def setUp(self):
        _ChatHandler.records = []
        _ChatHandler.scenario = "json"
        _EmbeddingHandler.records = []
        _EmbeddingHandler.scenario = "ok"

    def make_provider(self, scenario: str, **overrides) -> OpenAICompatibleProvider:
        _ChatHandler.scenario = scenario
        config = {
            "id": "test-openai",
            "type": "openai_compatible",
            "base_url": self.base_url,
            "chat_path": "/chat/completions",
            "model": "test-model",
            "temperature": 0,
        }
        config.update(overrides)
        return OpenAICompatibleProvider(config)


class ProviderStreamingTests(_ServerMixin, unittest.TestCase):
    def test_plain_complete_extracts_reasoning_and_content(self):
        provider = self.make_provider("json")
        text = provider.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(text, "<p0>即使这样，你好世界。</p0>")
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertIsInstance(result, CompletionResult)
        self.assertEqual(result.content, "<p0>即使这样，你好世界。</p0>")
        self.assertEqual(result.reasoning, "先判断错别字\n再组织句子")
        self.assertEqual(result.usage["total_tokens"], 15)
        payload = _ChatHandler.records[-1]["payload"]
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["temperature"], 0.0)
        self.assertEqual(payload["model"], "test-model")

    def test_sse_reasoning_and_content_streaming(self):
        provider = self.make_provider("sse_reasoning")
        reasoning_chunks: list[str] = []
        content_chunks: list[str] = []
        result = provider.stream_complete(
            [{"role": "user", "content": "hi"}],
            on_reasoning=reasoning_chunks.append,
            on_content=content_chunks.append,
        )
        self.assertEqual(result.content, "最终答案")
        self.assertEqual(result.reasoning, "先分析再确认")
        self.assertEqual(result.usage, {"total_tokens": 21})
        self.assertEqual("".join(content_chunks), "最终答案")
        self.assertEqual("".join(reasoning_chunks), "先分析再确认")
        self.assertTrue(len(content_chunks) >= 2)
        self.assertTrue(len(reasoning_chunks) >= 2)
        payload = _ChatHandler.records[-1]["payload"]
        self.assertIs(payload["stream"], True)
        self.assertEqual(payload["messages"], [{"role": "user", "content": "hi"}])

    def test_sse_inline_think_tags_split_in_two_char_chunks(self):
        provider = self.make_provider("sse_inline")
        reasoning_chunks: list[str] = []
        content_chunks: list[str] = []
        result = provider.stream_complete(
            [{"role": "user", "content": "hi"}],
            on_reasoning=reasoning_chunks.append,
            on_content=content_chunks.append,
        )
        self.assertEqual(result.content, "开头这是答案")
        self.assertEqual(result.reasoning, "这是思考")
        self.assertEqual("".join(content_chunks), "开头这是答案")
        self.assertEqual("".join(reasoning_chunks), "这是思考")
        self.assertTrue(len(content_chunks) >= 2)
        self.assertNotIn("<think>", result.content + result.reasoning)
        self.assertEqual(result.usage, {"total_tokens": 12})

    def test_urllib_fallback_streaming_when_httpx_missing(self):
        provider = self.make_provider("sse_reasoning")
        with mock.patch("zhproof.ai.providers.httpx", None):
            result = provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "最终答案")
        self.assertEqual(result.reasoning, "先分析再确认")
        self.assertEqual(result.usage, {"total_tokens": 21})

    def test_stream_falls_back_to_plain_json_response(self):
        # 服务器无视 stream:true，直接返回完整 application/json 响应。
        provider = self.make_provider("json")
        result = provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "<p0>即使这样，你好世界。</p0>")
        self.assertEqual(result.reasoning, "先判断错别字\n再组织句子")
        self.assertEqual(result.usage["total_tokens"], 15)
        self.assertIs(_ChatHandler.records[-1]["payload"]["stream"], True)

        # 纯 delta.content 的 SSE（无 reasoning 字段）也能正常出正文。
        content_only = self.make_provider("sse_contents_only")
        only_result = content_only.stream_complete([{"role": "user", "content": "hi"}])
        self.assertEqual(only_result.content, "流式纯正文")
        self.assertEqual(only_result.reasoning, "")

    def test_thinking_payload_injection_by_dialect(self):
        expected = {
            "dashscope": {"enable_thinking": True},
            "deepseek": {"thinking": {"type": "enabled"}},
            "openai": {"reasoning_effort": "high"},
            "openrouter": {"reasoning": {"enabled": True, "effort": "high"}},
        }
        forbidden = {
            "dashscope": {"thinking", "reasoning_effort", "reasoning"},
            "deepseek": {"enable_thinking", "reasoning_effort", "reasoning"},
            "openai": {"enable_thinking", "thinking", "reasoning"},
            "openrouter": {"enable_thinking", "thinking", "reasoning_effort"},
        }
        for dialect, params in expected.items():
            with self.subTest(dialect=dialect):
                _ChatHandler.records = []
                provider = self.make_provider(
                    "json",
                    thinking_mode="enabled",
                    reasoning_effort="high",
                    thinking_dialect=dialect,
                    temperature=0.2,
                )
                result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
                self.assertIn("即使这样", result.content)
                _ChatHandler.records = _ChatHandler.records  # keep reference stable
                payload = _ChatHandler.records[-1]["payload"]
                for key, value in params.items():
                    self.assertEqual(payload.get(key), value)
                for key in forbidden[dialect]:
                    self.assertNotIn(key, payload)
                self.assertEqual(payload["temperature"], 0.2)

    def test_default_sends_no_thinking_params(self):
        provider = self.make_provider(
            "json",
            model="deepseek-chat",
            thinking_mode="default",
            reasoning_effort="high",
            thinking_dialect="deepseek",
            temperature=0.1,
        )
        provider.complete([{"role": "user", "content": "hi"}])
        payload = _ChatHandler.records[-1]["payload"]
        for key in ("thinking", "enable_thinking", "reasoning_effort", "reasoning"):
            self.assertNotIn(key, payload)
        self.assertEqual(payload["temperature"], 0.1)

    def test_extra_body_merged_without_clobbering_core_fields(self):
        provider = self.make_provider(
            "json",
            thinking_mode="enabled",
            thinking_dialect="deepseek",
            temperature=0.3,
            extra_body={
                "top_p": 0.9,
                "seed": 7,
                "model": "clobbered",
                "messages": [],
                "stream": False,
            },
        )
        provider.complete([{"role": "user", "content": "hi"}])
        payload = _ChatHandler.records[-1]["payload"]
        self.assertEqual(payload["top_p"], 0.9)
        self.assertEqual(payload["seed"], 7)
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"], [{"role": "user", "content": "hi"}])
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["temperature"], 0.3)
        self.assertEqual(payload["thinking"], {"type": "enabled"})

    def test_strict_reasoning_model_omits_temperature(self):
        provider = self.make_provider(
            "json",
            model="o3-mini",
            thinking_mode="enabled",
            temperature=0.7,
        )
        provider.complete([{"role": "user", "content": "hi"}])
        payload = _ChatHandler.records[-1]["payload"]
        self.assertNotIn("temperature", payload)
        self.assertEqual(payload["reasoning_effort"], "medium")

        _ChatHandler.records = []
        normal = self.make_provider(
            "json",
            model="gpt-4o-mini",
            thinking_mode="enabled",
            thinking_dialect="openai",
            temperature=0.7,
        )
        normal.complete([{"role": "user", "content": "hi"}])
        payload = _ChatHandler.records[-1]["payload"]
        self.assertEqual(payload["temperature"], 0.7)

        _ChatHandler.records = []
        disabled = self.make_provider(
            "json",
            model="o3-mini",
            thinking_mode="disabled",
            thinking_dialect="openai",
            temperature=0.7,
        )
        # disabled + openai 不发思考参数，也不强制去掉 temperature。
        disabled.complete([{"role": "user", "content": "hi"}])
        payload = _ChatHandler.records[-1]["payload"]
        self.assertEqual(payload["temperature"], 0.7)

    def test_http_400_retry_strips_reasoning_effort(self):
        provider = self.make_provider(
            "retry_reasoning_effort",
            thinking_mode="enabled",
            thinking_dialect="openai",
            reasoning_effort="high",
        )
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "重试成功")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertEqual(_ChatHandler.records[0]["payload"]["reasoning_effort"], "high")
        self.assertNotIn("reasoning_effort", _ChatHandler.records[1]["payload"])

    def test_http_400_retry_strips_temperature(self):
        provider = self.make_provider(
            "retry_temperature",
            model="o3-mini",
            thinking_mode="default",
            temperature=0.0,
        )
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "温度兼容成功")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertIn("temperature", _ChatHandler.records[0]["payload"])
        self.assertNotIn("temperature", _ChatHandler.records[1]["payload"])

    def test_http_400_retry_strips_thinking(self):
        provider = self.make_provider(
            "retry_thinking",
            model="deepseek-chat",
            thinking_mode="enabled",
            thinking_dialect="deepseek",
        )
        result = provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "思考兼容成功")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertEqual(
            _ChatHandler.records[0]["payload"]["thinking"], {"type": "enabled"}
        )
        self.assertNotIn("thinking", _ChatHandler.records[1]["payload"])
        self.assertIs(_ChatHandler.records[1]["payload"]["stream"], True)

    def test_empty_content_after_think_raises(self):
        provider = self.make_provider("empty")
        with self.assertRaises(ProviderError) as caught:
            provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertIn("模型返回了空内容", str(caught.exception))

        stream_provider = self.make_provider("empty_stream")
        with self.assertRaises(ProviderError) as caught:
            stream_provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertIn("模型返回了空内容", str(caught.exception))

    def test_max_tokens_omission_and_override(self):
        for value in (None, 0, "", -10):
            with self.subTest(max_tokens=value):
                _ChatHandler.records = []
                provider = self.make_provider("json", max_tokens=value)
                provider.complete([{"role": "user", "content": "hi"}])
                self.assertNotIn("max_tokens", _ChatHandler.records[-1]["payload"])

        _ChatHandler.records = []
        provider = self.make_provider("json", max_tokens=4096)
        provider.complete([{"role": "user", "content": "hi"}])
        self.assertEqual(_ChatHandler.records[-1]["payload"]["max_tokens"], 4096)

        _ChatHandler.records = []
        provider.complete([{"role": "user", "content": "hi"}], overrides={"max_tokens": None})
        self.assertNotIn("max_tokens", _ChatHandler.records[-1]["payload"])

        _ChatHandler.records = []
        provider.complete([{"role": "user", "content": "hi"}], overrides={"max_tokens": 16384})
        self.assertEqual(_ChatHandler.records[-1]["payload"]["max_tokens"], 16384)

    def test_length_empty_retries_without_max_tokens(self):
        provider = self.make_provider("length_retry_json", max_tokens=8192)
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "重试成功正文")
        self.assertEqual(result.finish_reason, "stop")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertEqual(_ChatHandler.records[0]["payload"]["max_tokens"], 8192)
        self.assertNotIn("max_tokens", _ChatHandler.records[1]["payload"])

        _ChatHandler.records = []
        reasoning_chunks: list[str] = []
        stream_provider = self.make_provider("length_retry_sse", max_tokens=8192)
        stream_result = stream_provider.stream_complete(
            [{"role": "user", "content": "hi"}],
            on_reasoning=reasoning_chunks.append,
        )
        self.assertEqual(stream_result.content, "流式重试成功")
        self.assertEqual(stream_result.finish_reason, "stop")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertEqual(_ChatHandler.records[0]["payload"]["max_tokens"], 8192)
        self.assertNotIn("max_tokens", _ChatHandler.records[1]["payload"])
        self.assertTrue(any("max_tokens=8192" in chunk for chunk in reasoning_chunks))
        self.assertIn("max_tokens=8192", stream_result.reasoning)

    def test_length_empty_diagnostic_error(self):
        provider = self.make_provider("length_always_json", max_tokens=None)
        with self.assertRaises(ProviderError) as caught:
            provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        msg = str(caught.exception)
        self.assertIn("模型返回了空内容", msg)
        self.assertIn("finish_reason=length", msg)
        self.assertIn("Max Tokens", msg)

        _ChatHandler.records = []
        stream_provider = self.make_provider("length_always_sse", max_tokens=2048)
        with self.assertRaises(ProviderError) as caught_stream:
            stream_provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertEqual(len(_ChatHandler.records), 2)
        msg_stream = str(caught_stream.exception)
        self.assertIn("模型返回了空内容", msg_stream)
        self.assertIn("finish_reason=length", msg_stream)
        self.assertIn("Max Tokens", msg_stream)

    def test_http_400_retry_strips_max_tokens(self):
        provider = self.make_provider("retry_max_tokens", max_tokens=4096)
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "max_tokens兼容成功")
        self.assertEqual(len(_ChatHandler.records), 2)
        self.assertEqual(_ChatHandler.records[0]["payload"]["max_tokens"], 4096)
        self.assertNotIn("max_tokens", _ChatHandler.records[1]["payload"])

    def test_sse_inline_error_raises(self):
        provider = self.make_provider("sse_inline_error")
        with self.assertRaises(ProviderError) as caught:
            provider.stream_complete([{"role": "user", "content": "hi"}])
        self.assertIn("upstream overloaded", str(caught.exception))

    def test_reasoning_deduplication_preserves_distinct(self):
        provider = self.make_provider("dedup_reasoning_json")
        result = provider.complete_with_reasoning([{"role": "user", "content": "hi"}])
        self.assertEqual(result.reasoning, "相同思考")

        stream_provider = self.make_provider("dedup_reasoning_sse")
        chunks: list[str] = []
        stream_result = stream_provider.stream_complete(
            [{"role": "user", "content": "hi"}],
            on_reasoning=chunks.append,
        )
        self.assertEqual(stream_result.reasoning, "相同片段")
        self.assertEqual("".join(chunks), "相同片段")

    def test_finish_reason_length_propagates_warnings(self):
        from zhproof.ai.pipeline import ProofreadPipeline
        from zhproof.ai.types import Block

        class _TruncatedProofProvider:
            id = "truncated"

            def complete_with_reasoning(self, messages, *, overrides=None):
                return CompletionResult(
                    content="<p0>测试句子。</p0>",
                    reasoning="思考",
                    finish_reason="length",
                )

        res = ProofreadPipeline().check(
            [Block(index=0, text="测试句子。")],
            _TruncatedProofProvider(),
            options={"request_notes": False},
        )
        self.assertTrue(
            any("finish_reason=length" in w for w in res["warnings"]),
            res["warnings"],
        )

    def test_mock_provider_inherits_reasoning_and_stream(self):
        provider = MockProvider({"id": "mock", "type": "mock"})
        messages = [{"role": "user", "content": "<p0>既使这样。</p0>"}]
        result = provider.complete_with_reasoning(messages)
        self.assertIn("即使", result.content)
        self.assertEqual(result.reasoning, "")
        self.assertEqual(result.usage, {})
        reasoning_chunks: list[str] = []
        content_chunks: list[str] = []
        streamed = provider.stream_complete(
            messages,
            on_reasoning=reasoning_chunks.append,
            on_content=content_chunks.append,
        )
        self.assertEqual(streamed.content, result.content)
        self.assertEqual(reasoning_chunks, [])
        self.assertEqual(content_chunks, [result.content])
        self.assertIn("即使", provider.complete(messages, overrides={"thinking_mode": "enabled"}))


class EmbeddingTests(_ServerMixin, unittest.TestCase):
    def make_embedding_client(self, **overrides) -> OpenAIEmbeddingClient:
        config = {
            "base_url": self.embed_base_url,
            "embeddings_path": "/embeddings",
            "model": "text-embedding-v3",
            "batch_size": 2,
            "dimensions": 4,
            "timeout_seconds": 10,
        }
        config.update(overrides)
        return OpenAIEmbeddingClient(config)

    def test_embedding_batching_reordering_dimensions(self):
        client = self.make_embedding_client()
        vectors = client.embed_texts(["a", "bb", "ccc", "dddd", "eeeee"])
        self.assertEqual(len(vectors), 5)
        self.assertEqual([vector[0] for vector in vectors], [0.0, 1.0, 0.0, 1.0, 0.0])
        self.assertEqual([vector[2] for vector in vectors], [1.0, 2.0, 3.0, 4.0, 5.0])
        for vector in vectors:
            self.assertEqual(len(vector), 4)
        self.assertEqual(len(_EmbeddingHandler.records), 3)
        batches = [record["payload"]["input"] for record in _EmbeddingHandler.records]
        self.assertEqual(batches, [["a", "bb"], ["ccc", "dddd"], ["eeeee"]])
        for record in _EmbeddingHandler.records:
            payload = record["payload"]
            self.assertEqual(payload["model"], "text-embedding-v3")
            self.assertEqual(payload["dimensions"], 4)
            self.assertEqual(record["path"], "/v1/embeddings")
        self.assertEqual(
            _EmbeddingHandler.records[0]["headers"].get("Content-Type"), "application/json"
        )

    def test_embedding_test_method(self):
        client = self.make_embedding_client(dimensions=None)
        result = client.test()
        self.assertTrue(result["ok"])
        self.assertEqual(result["model"], "text-embedding-v3")
        self.assertEqual(result["dimensions"], 3)
        self.assertGreaterEqual(result["latency_ms"], 0)
        self.assertIsInstance(result["latency_ms"], int)
        payload = _EmbeddingHandler.records[-1]["payload"]
        self.assertEqual(payload["input"], ["测试文本"])
        self.assertNotIn("dimensions", payload)
        self.assertEqual(client.embed_texts([]), [])

    def test_embedding_missing_config_and_schema_errors(self):
        with self.assertRaises(ProviderError):
            OpenAIEmbeddingClient({"model": "m", "base_url": ""}).embed_texts(["x"])
        with self.assertRaises(ProviderError):
            OpenAIEmbeddingClient({"base_url": self.embed_base_url, "model": ""}).embed_texts(["x"])
        _EmbeddingHandler.scenario = "schema_error"
        client = self.make_embedding_client()
        with self.assertRaises(ProviderError):
            client.embed_texts(["a"])

    def test_embedding_headers_and_auth(self):
        client = self.make_embedding_client(
            api_key="sk-embed",
            headers={"X-Custom": "yes"},
        )
        client.embed_texts(["a"])
        headers = _EmbeddingHandler.records[-1]["headers"]
        self.assertEqual(headers.get("Authorization"), "Bearer sk-embed")
        self.assertEqual(headers.get("X-Custom"), "yes")


class ConfigTests(unittest.TestCase):
    def test_builtin_defaults(self):
        providers = {item["id"]: item for item in BUILTIN_CONFIG["providers"]}
        provider = providers["openai-compatible"]
        self.assertEqual(provider["thinking_mode"], "default")
        self.assertEqual(provider["reasoning_effort"], "medium")
        self.assertEqual(provider["thinking_dialect"], "auto")
        self.assertEqual(provider["extra_body"], {})
        self.assertEqual(
            BUILTIN_CONFIG["embedding"],
            {
                "base_url": "",
                "embeddings_path": "/embeddings",
                "api_key": "",
                "api_key_env": "",
                "model": "text-embedding-v3",
                "dimensions": None,
                "batch_size": 16,
                "timeout_seconds": 60,
                "use_active_provider_auth": False,
                "headers": {},
            },
        )
        # 原有字段保持兼容。
        self.assertEqual(provider["chat_path"], "/chat/completions")
        self.assertEqual(provider["models_path"], "/models")
        self.assertEqual(provider["model"], "gpt-4o-mini")
        self.assertEqual(provider["temperature"], 0.0)
        self.assertIsNone(provider["max_tokens"])
        self.assertEqual(provider["timeout_seconds"], 180)

    def test_legacy_config_without_embedding_has_no_warnings(self):
        raw = {
            "active_provider": "p1",
            "providers": [
                {"id": "p1", "type": "openai_compatible", "base_url": "http://localhost", "model": "m"}
            ],
        }
        data, warnings = validate_config(raw)
        self.assertEqual(warnings, [])
        self.assertEqual(data["active_provider"], "p1")
        self.assertEqual(data["providers"][0]["model"], "m")
        # 静默补齐默认段，getter 可读且包含全部默认键。
        self.assertEqual(data["embedding"]["model"], "text-embedding-v3")

        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            loaded, load_warnings = load_config(path)
            self.assertEqual(load_warnings, [])
            self.assertEqual(loaded["embedding"]["batch_size"], 16)
            # 缺失段在 getter 中同样使用默认值。
            self.assertEqual(
                get_embedding_config({"providers": raw["providers"], "active_provider": "p1"})["model"],
                "text-embedding-v3",
            )

    def test_get_embedding_config_auth_inheritance(self):
        provider = {
            "id": "p1",
            "type": "openai_compatible",
            "base_url": "https://chat.example/v1",
            "api_key": "sk-chat",
            "api_key_env": "CHAT_KEY",
            "headers": {"X-Chat": "1"},
        }
        mock_provider = {"id": "mock", "type": "mock"}

        # 默认：embedding.base_url 为空且 active 是 openai_compatible → 继承四项。
        data = {"active_provider": "p1", "providers": [provider, mock_provider]}
        emb = get_embedding_config(data)
        self.assertEqual(emb["base_url"], "https://chat.example/v1")
        self.assertEqual(emb["api_key"], "sk-chat")
        self.assertEqual(emb["api_key_env"], "CHAT_KEY")
        self.assertEqual(emb["headers"], {"X-Chat": "1"})
        self.assertEqual(emb["model"], "text-embedding-v3")
        self.assertIsNone(emb["dimensions"])
        # 不修改原 data。
        self.assertNotIn("embedding", data)

        # embedding 自己指定了 base_url（未开 use_active_provider_auth）→ 什么都不继承。
        data = {
            "active_provider": "p1",
            "providers": [provider, mock_provider],
            "embedding": {"base_url": "https://emb.example/v1"},
        }
        emb = get_embedding_config(data)
        self.assertEqual(emb["base_url"], "https://emb.example/v1")
        self.assertEqual(emb["api_key"], "")
        self.assertEqual(emb["api_key_env"], "")
        self.assertEqual(emb["headers"], {})

        # 开启 use_active_provider_auth：自有 base_url 保留，空的鉴权/headers 继承。
        data = {
            "active_provider": "p1",
            "providers": [provider, mock_provider],
            "embedding": {
                "base_url": "https://emb.example/v1",
                "use_active_provider_auth": True,
            },
        }
        emb = get_embedding_config(data)
        self.assertEqual(emb["base_url"], "https://emb.example/v1")
        self.assertEqual(emb["api_key"], "sk-chat")
        self.assertEqual(emb["api_key_env"], "CHAT_KEY")
        self.assertEqual(emb["headers"], {"X-Chat": "1"})

        # 已显式给出 api_key 或 api_key_env 时不覆盖鉴权；自有 headers 不覆盖。
        data = {
            "active_provider": "p1",
            "providers": [provider, mock_provider],
            "embedding": {
                "use_active_provider_auth": True,
                "api_key": "sk-emb",
                "api_key_env": "EMB_KEY",
                "headers": {"X-Emb": "1"},
            },
        }
        emb = get_embedding_config(data)
        self.assertEqual(emb["api_key"], "sk-emb")
        self.assertEqual(emb["api_key_env"], "EMB_KEY")
        self.assertEqual(emb["headers"], {"X-Emb": "1"})
        self.assertEqual(emb["base_url"], "https://chat.example/v1")

        # active 是 mock 且 use_active_provider_auth=True：不从非 active 的 openai provider 继承。
        data = {
            "active_provider": "mock",
            "providers": [mock_provider, provider],
            "embedding": {"use_active_provider_auth": True, "model": "text-embedding-v3"},
        }
        emb = get_embedding_config(data)
        self.assertEqual(emb["base_url"], "")
        self.assertEqual(emb["api_key"], "")
        self.assertEqual(emb["headers"], {})

        # active 不是 openai_compatible 且未开 use_active_provider_auth：同样不继承。
        data = {
            "active_provider": "mock",
            "providers": [mock_provider, provider],
            "embedding": {},
        }
        emb = get_embedding_config(data)
        self.assertEqual(emb["base_url"], "")
        self.assertEqual(emb["api_key"], "")

    def test_update_embedding_config_helper(self):
        data = {"providers": [{"id": "mock", "type": "mock"}], "active_provider": "mock"}
        snapshot = copy.deepcopy(data)
        updated = update_embedding_config(
            data, {"base_url": "http://127.0.0.1:9999/v1", "batch_size": 4, "api_key": "k"}
        )
        self.assertEqual(data, snapshot)
        self.assertEqual(updated["embedding"]["base_url"], "http://127.0.0.1:9999/v1")
        self.assertEqual(updated["embedding"]["batch_size"], 4)
        self.assertEqual(updated["embedding"]["model"], "text-embedding-v3")
        self.assertIn("dimensions", updated["embedding"])
        # 第二次更新保留之前的值。
        again = update_embedding_config(updated, {"dimensions": 256})
        self.assertEqual(again["embedding"]["batch_size"], 4)
        self.assertEqual(again["embedding"]["dimensions"], 256)
        self.assertEqual(updated["embedding"]["dimensions"], None)


if __name__ == "__main__":
    unittest.main()
