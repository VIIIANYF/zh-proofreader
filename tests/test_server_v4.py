"""v0.4.0 HTTP/SSE API 回归测试：提示词 / embedding / 知识库 / 修订解析 / 通用审稿。"""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from zhproof.ai.pipeline import PipelineError
from zhproof.ai.prompt_store import CHECK_OPTION_KEYS
from zhproof.server import create_server


def _request(url: str, *, method: str = "GET", payload: dict | None = None, token: str = ""):
    data = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-ZhProof-Token"] = token
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _sse_post(url: str, payload: dict, *, timeout: int = 120):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = response.status
        content_type = response.headers.get("Content-Type", "")
        raw = response.read().decode("utf-8")
    events: list[tuple[str, dict]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if not event_name:
            continue
        events.append((event_name, json.loads("\n".join(data_lines) or "{}")))
    return status, content_type, events


def _make_docx(path: Path, paragraphs: list[str]) -> Path:
    from docx import Document

    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


def _make_tracked_docx(path: Path) -> Path:
    """生成带 w:ins / w:del 的 .docx；接受修订后应保留插入、丢弃删除。"""
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    document = Document()
    paragraph = document.add_paragraph()
    paragraph._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="1" w:author="测试" w:date="2025-01-01T00:00:00Z">'
            "<w:r><w:t>插入的内容</w:t></w:r></w:ins>"
        )
    )
    paragraph._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="2" w:author="测试" w:date="2025-01-01T00:00:00Z">'
            "<w:r><w:delText>删除的内容</w:delText></w:r></w:del>"
        )
    )
    paragraph._p.append(
        parse_xml(f'<w:r {nsdecls("w")}><w:t>，保留的正文。</w:t></w:r>')
    )
    document.add_paragraph("第二段正文：既使这样，我们也要完成。")
    document.save(str(path))
    return path


def _fake_vector(text: str, dims: int) -> list[float]:
    value = str(text)
    vector = [
        1.0 if "统计" in value else 0.0,
        1.0 if "质检" in value else 0.0,
        0.25,
        float(len(value) % 7) / 10.0,
    ]
    if dims <= len(vector):
        return vector[:dims]
    return vector + [0.0] * (dims - len(vector))


class _EmbeddingHandler(BaseHTTPRequestHandler):
    records: list[dict] = []

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).records.append({"path": self.path, "payload": payload})
        inputs = payload.get("input") or []
        if isinstance(inputs, str):
            inputs = [inputs]
        dims = int(payload.get("dimensions") or 4)
        data = [
            {"object": "embedding", "index": index, "embedding": _fake_vector(text, dims)}
            for index, text in enumerate(inputs)
        ]
        body = json.dumps(
            {"object": "list", "data": data, "model": payload.get("model")}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _FakeGeneralAgent:
    """脚本化的通用审稿 Agent：验证 reasoning→thinking 与参数透传。"""

    instances: list["_FakeGeneralAgent"] = []
    fail = False
    last_call: dict = {}

    def __init__(self, doc_type: str = "academic_paper") -> None:
        self.doc_type = doc_type
        _FakeGeneralAgent.instances.append(self)

    def review(
        self,
        provider,
        *,
        docx_path=None,
        blocks=None,
        tables=None,
        doc_type=None,
        overrides=None,
        on_event=None,
    ):
        _FakeGeneralAgent.last_call = {
            "provider": provider,
            "docx_path": docx_path,
            "blocks": blocks,
            "tables": tables,
            "doc_type": doc_type,
            "overrides": overrides,
        }
        if on_event is not None:
            on_event("status", {"stage": "stage1", "message": "阶段 1/3：模型审读全文"})
            on_event("reasoning", {"stage": "stage1", "text": "正在梳理论证链条"})
            on_event(
                "extract",
                {
                    "review_mode": "general",
                    "source_mode": "live_blocks",
                    "revisions": {},
                    "block_count": 1,
                },
            )
            on_event("verify_stats", {"results": [], "count": 0})
            on_event("verify_search", {"results": {}, "queries": []})
            on_event("verify_consistency", {"results": [], "count": 3, "coverage": {}})
            on_event("reasoning", {"stage": "stage3", "text": "正在汇总通用科学性审校意见"})
        if _FakeGeneralAgent.fail:
            raise PipelineError("模拟通用审稿失败")
        return {
            "ok": True,
            "review_mode": "general",
            "doc_type": doc_type or self.doc_type,
            "markdown": "## 通用科学性审校意见\n\n### 一、逻辑严密性\n- 无（已核：脚本返回）\n",
            "comments": [
                {
                    "id": "G01",
                    "category": "逻辑严密性",
                    "severity": "medium",
                    "target_id": "P001",
                    "anchor_text": "因果推断",
                    "comment": "请补充因果推断的对照证据。",
                    "fixable": False,
                    "comment_only": True,
                }
            ],
            "stats_results": [],
            "search_results": {},
            "consistency_results": [],
            "coverage": {"source_mode": "live_blocks"},
            "limitations": [],
            "technical_gate": {"ok": True, "total": 1},
            "summary": {
                "total": 1,
                "by_severity": {"high": 0, "medium": 1, "low": 0},
                "by_category": {"逻辑严密性": 1},
            },
            "revisions": {},
            "source_mode": "live_blocks",
            "reasoning": "正在梳理论证链条\n\n正在汇总通用科学性审校意见",
            "warnings": [],
        }


class ServerV4Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config_path = self.root / "providers.json"
        self.prompts_path = self.root / "prompts.json"
        self.rag_db_path = self.root / "rag.sqlite3"
        self.config_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "active_provider": "mock",
                    "providers": [{"id": "mock", "type": "mock", "display_name": "Mock"}],
                    "embedding": {"timeout_seconds": 3},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.server = create_server(
            "127.0.0.1",
            0,
            config_path=self.config_path,
            prompts_path=self.prompts_path,
            rag_db_path=self.rag_db_path,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        _FakeGeneralAgent.fail = False
        _FakeGeneralAgent.instances.clear()
        _FakeGeneralAgent.last_call = {}
        self.temp.cleanup()

    # 1. health ------------------------------------------------------------
    def test_health_capabilities_and_version(self):
        status, payload = _request(self.base + "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], "0.5.5-beta2")
        self.assertEqual(
            payload["capabilities"],
            [
                "sse",
                "thinking",
                "rag",
                "accepted_docx",
                "provider_presets",
                "list_models",
                "general_review",
                "custom_review_rules",
                "native_path_picker",
                "dictionaries",
            ],
        )
        # 既有字段保持不变
        for key in ("service", "active_provider", "providers", "token_required", "warnings"):
            self.assertIn(key, payload)
        self.assertEqual(payload["active_provider"], "mock")

    def test_review_modes_endpoint(self):
        status, payload = _request(self.base + "/review/modes")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["default_mode"], "general")
        modes = payload["modes"]
        self.assertEqual([mode["id"] for mode in modes], ["general"])
        by_id = {mode["id"]: mode for mode in modes}
        expected_keys = {
            "id",
            "version",
            "label",
            "short_label",
            "categories",
            "severities",
            "doc_types",
            "description",
        }
        for mode in modes:
            self.assertEqual(set(mode), expected_keys, mode.get("id"))
        self.assertEqual(
            by_id["general"]["categories"],
            [
                "逻辑严密性",
                "论点与论据一致性",
                "数据与事实表述准确性",
                "前后矛盾",
                "通用学术规范",
            ],
        )
        self.assertEqual(
            [item["code"] for item in by_id["general"]["severities"]],
            ["high", "medium", "low"],
        )
        self.assertIn(
            "academic_paper", {item["id"] for item in by_id["general"]["doc_types"]}
        )

        # 接口需要授权：开启 token 后缺 token 返回 401，带正确 token 正常返回
        self.server.token = "test-token"
        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(self.base + "/review/modes")
        self.assertEqual(context.exception.code, 401)
        status, authorized = _request(self.base + "/review/modes", token="test-token")
        self.assertEqual(status, 200)
        self.assertEqual([mode["id"] for mode in authorized["modes"]], ["general"])

    # 2. /check/stream ------------------------------------------------------
    def test_check_stream_with_mock_and_custom_prompt_preset(self):
        preset = {
            "id": "custom_stream",
            "name": "流式自定义预设",
            "mode": "custom",
            "custom_prompt": "只按自定义要求XYZ校改。",
            "check_options": {
                key: key == "typo" for key in CHECK_OPTION_KEYS
            },
        }
        status, saved = _request(
            self.base + "/prompts/save",
            method="POST",
            payload={"preset": preset, "set_active": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved["active_id"], "custom_stream")

        captured: dict = {}
        original = self.server.pipeline.check

        def spy(blocks, provider, **kwargs):
            captured.update(kwargs)
            return original(blocks, provider, **kwargs)

        with mock.patch.object(self.server.pipeline, "check", side_effect=spy):
            status, content_type, events = _sse_post(
                self.base + "/check/stream",
                {
                    "provider_id": "mock",
                    "blocks": [{"index": 0, "text": "既使这样，我们也要完成。"}],
                    "options": {
                        "max_chars": 6000,
                        "thinking_mode": "enabled",
                        "reasoning_effort": "high",
                        "thinking_dialect": "deepseek",
                    },
                },
            )
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/event-stream"), content_type)
        names = [name for name, _data in events]
        self.assertEqual(names[0], "status")
        self.assertIn("chunk_progress", names)
        self.assertIn("result", names)
        self.assertEqual(names[-1], "done")
        self.assertLess(names.index("result"), names.index("done"))
        data_by_name = dict(events)
        self.assertTrue(data_by_name["done"]["ok"])
        result = data_by_name["result"]
        self.assertTrue(result["ok"])
        self.assertTrue(result["items"])
        self.assertIn("reasoning", result)
        self.assertIn("rag_refs", result)
        self.assertIn("evaluator_stats", result)

        # 自定义提示词预设确实进入 pipeline options
        options = captured["options"]
        self.assertEqual(options["prompt_mode"], "custom")
        self.assertEqual(options["custom_prompt"], "只按自定义要求XYZ校改。")
        self.assertEqual(options["check_options"], preset["check_options"])
        self.assertEqual(options["thinking_mode"], "enabled")
        self.assertEqual(options["reasoning_effort"], "high")
        self.assertEqual(options["thinking_dialect"], "deepseek")
        self.assertEqual(options["max_chars"], 6000)

        # 显式 options 覆盖预设默认值
        captured.clear()
        with mock.patch.object(self.server.pipeline, "check", side_effect=spy):
            status, payload = _request(
                self.base + "/check",
                method="POST",
                payload={
                    "provider_id": "mock",
                    "blocks": [{"index": 0, "text": "既使这样，我们也要完成。"}],
                    "options": {
                        "prompt_mode": "options",
                        "custom_prompt": "",
                        "check_options": {"grammar": True},
                    },
                },
            )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        for key in ("reasoning", "rag_refs", "evaluator_stats"):
            self.assertIn(key, payload)
        options = captured["options"]
        self.assertEqual(options["prompt_mode"], "options")
        self.assertEqual(options["custom_prompt"], "")
        self.assertTrue(options["check_options"]["typo"])
        self.assertTrue(options["check_options"]["grammar"])
        self.assertFalse(options["check_options"]["punctuation"])

    def test_check_stream_unknown_provider_returns_json_error(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            _sse_post(
                self.base + "/check/stream",
                {
                    "provider_id": "no-such-provider",
                    "blocks": [{"index": 0, "text": "既使这样。"}],
                },
            )
        self.assertEqual(context.exception.code, 400)
        body = json.loads(context.exception.read().decode("utf-8"))
        self.assertFalse(body["ok"])
        self.assertIn("no-such-provider", body["error"])

    def test_check_with_docx_path_extracts_accepted_blocks(self):
        docx_path = _make_tracked_docx(self.root / "check_source.docx")
        status, payload = _request(
            self.base + "/check",
            method="POST",
            payload={"provider_id": "mock", "docx_path": str(docx_path)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["items"])
        originals = [item["original"] for item in payload["items"]]
        revised = [item["revised"] for item in payload["items"]]
        self.assertIn("既使", originals)
        self.assertIn("即使", revised)

    # 3. prompts ------------------------------------------------------------
    def test_prompts_get_save_delete(self):
        status, payload = _request(self.base + "/prompts")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("active_preset", payload)
        self.assertEqual(payload["active_preset"], payload["active_id"])
        builtin_ids = {p["id"] for p in payload["presets"]}
        self.assertIn("journal_full_context", builtin_ids)

        preset = {
            "id": "user_preset_1",
            "name": "用户预设一",
            "mode": "custom",
            "custom_prompt": "只改错别字。",
            "check_options": {key: key == "typo" for key in CHECK_OPTION_KEYS},
        }
        status, saved = _request(
            self.base + "/prompts/save",
            method="POST",
            payload={"preset": preset, "set_active": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["active_id"], "user_preset_1")
        self.assertEqual(saved["active_preset"], "user_preset_1")
        self.assertIn("user_preset_1", {p["id"] for p in saved["presets"]})

        status, after_get = _request(self.base + "/prompts")
        self.assertEqual(after_get["active_id"], "user_preset_1")
        self.assertIn("user_preset_1", {p["id"] for p in after_get["presets"]})

        # POST /prompts/delete
        status, deleted = _request(
            self.base + "/prompts/delete",
            method="POST",
            payload={"preset_id": "user_preset_1"},
        )
        self.assertEqual(status, 200)
        self.assertNotIn("user_preset_1", {p["id"] for p in deleted["presets"]})
        self.assertEqual(deleted["active_id"], "journal_full_context")

        # DELETE /prompts/<id>
        status, saved = _request(
            self.base + "/prompts/save",
            method="POST",
            payload={"preset": preset, "set_active": True},
        )
        self.assertEqual(saved["active_id"], "user_preset_1")
        status, deleted = _request(
            self.base + "/prompts/user_preset_1", method="DELETE"
        )
        self.assertEqual(status, 200)
        self.assertTrue(deleted["ok"])
        self.assertNotIn("user_preset_1", {p["id"] for p in deleted["presets"]})
        self.assertNotEqual(deleted["active_id"], "user_preset_1")

        # 纯内置预设不可删除 → 400
        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(self.base + "/prompts/general_options", method="DELETE")
        self.assertEqual(context.exception.code, 400)

    # 4. embedding ----------------------------------------------------------
    def test_embedding_config_save_and_test(self):
        status, payload = _request(self.base + "/embedding/config")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertIn("embedding", payload)
        self.assertIn("resolved", payload)
        self.assertEqual(payload["embedding"].get("model"), "text-embedding-v3")

        embed_server = ThreadingHTTPServer(("127.0.0.1", 0), _EmbeddingHandler)
        embed_thread = threading.Thread(target=embed_server.serve_forever, daemon=True)
        embed_thread.start()
        embed_url = f"http://127.0.0.1:{embed_server.server_address[1]}/v1"
        _EmbeddingHandler.records.clear()
        try:
            embedding = {
                "base_url": embed_url,
                "embeddings_path": "/embeddings",
                "api_key": "sk-test-not-real",
                "model": "text-embedding-v3",
                "dimensions": None,
                "batch_size": 4,
                "timeout_seconds": 10,
            }
            status, saved = _request(
                self.base + "/embedding/save",
                method="POST",
                payload={"embedding": embedding},
            )
            self.assertEqual(status, 200)
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["embedding"]["base_url"], embed_url)
            self.assertEqual(saved["embedding"]["api_key"], "sk-test-not-real")
            self.assertEqual(saved["resolved"]["model"], "text-embedding-v3")

            status, loaded = _request(self.base + "/embedding/config")
            self.assertEqual(loaded["embedding"]["base_url"], embed_url)
            self.assertEqual(loaded["embedding"]["batch_size"], 4)

            # 保存后仍可正常读取 providers
            status, providers = _request(self.base + "/providers")
            self.assertEqual(providers["active_provider"], "mock")

            # 使用已保存配置测试
            status, tested = _request(
                self.base + "/embedding/test", method="POST", payload={}
            )
            self.assertEqual(status, 200)
            self.assertTrue(tested["ok"])
            self.assertEqual(tested["model"], "text-embedding-v3")
            self.assertEqual(tested["dimensions"], 4)
            self.assertIn("latency_ms", tested)
            self.assertTrue(_EmbeddingHandler.records)
            self.assertEqual(_EmbeddingHandler.records[-1]["path"], "/v1/embeddings")

            # 临时覆盖（不保存）：base_url 不可达 → HTTP 200 + ok False
            status, failed = _request(
                self.base + "/embedding/test",
                method="POST",
                payload={
                    "embedding": {
                        "base_url": "http://127.0.0.1:1/v1",
                        "model": "text-embedding-v3",
                        "timeout_seconds": 2,
                    }
                },
            )
            self.assertEqual(status, 200)
            self.assertFalse(failed["ok"])
            self.assertIn("error", failed)
            # 临时覆盖不落盘
            status, still = _request(self.base + "/embedding/config")
            self.assertEqual(still["embedding"]["base_url"], embed_url)
        finally:
            embed_server.shutdown()
            embed_server.server_close()
            embed_thread.join(timeout=5)

    # 5. knowledge base -----------------------------------------------------
    def test_kb_create_import_query_list_delete(self):
        status, created = _request(
            self.base + "/kb/create",
            method="POST",
            payload={"name": "质检规范库", "description": "单测知识库"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        kb = created["kb"]
        self.assertEqual(kb["name"], "质检规范库")
        kb_id = kb["id"]

        status, listed = _request(self.base + "/kb")
        self.assertEqual(status, 200)
        self.assertIn(kb_id, {item["id"] for item in listed["kbs"]})

        # 纯词法（未配置嵌入）导入文本
        status, imported_text = _request(
            self.base + "/kb/import",
            method="POST",
            payload={
                "kb_id": kb_id,
                "source_name": "粘贴规范.txt",
                "text": "统计结果应保留 χ² 与 ±SD，P<0.05；质检研究需遵循流程审批。",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(imported_text["ok"])
        self.assertEqual(len(imported_text["imported"]), 1)
        self.assertFalse(imported_text["imported"][0]["embedded"])
        self.assertTrue(any("Embedding" in item for item in imported_text["warnings"]))

        # 导入 .docx
        kb_docx = _make_docx(
            self.root / "kb_doc.docx",
            ["标准质检与统计复检要求。", "质检知识库文档：统计结果需复核。"],
        )
        status, imported_docx = _request(
            self.base + "/kb/import",
            method="POST",
            payload={"kb_id": kb_id, "paths": [str(kb_docx)]},
        )
        self.assertEqual(status, 200)
        self.assertTrue(imported_docx["ok"])
        self.assertEqual(len(imported_docx["imported"]), 1)
        self.assertEqual(imported_docx["imported"][0]["source_name"], "kb_doc.docx")
        self.assertGreater(imported_docx["imported"][0]["chunk_count"], 0)

        # 词法检索
        status, queried = _request(
            self.base + "/kb/query",
            method="POST",
            payload={"kb_ids": [kb_id], "query": "统计结果保留 χ²", "top_k": 3},
        )
        self.assertEqual(status, 200)
        self.assertTrue(queried["ok"])
        self.assertTrue(queried["results"])
        self.assertEqual(queried["results"][0]["source_name"], "粘贴规范.txt")
        self.assertIn("χ²", queried["results"][0]["content"])

        # 文档列表
        status, docs = _request(self.base + f"/kb/{kb_id}/documents")
        self.assertEqual(status, 200)
        names = {doc["source_name"] for doc in docs["documents"]}
        self.assertEqual(names, {"粘贴规范.txt", "kb_doc.docx"})

        # 未配置 embedding 时 reindex → 400
        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(
                self.base + "/kb/reindex", method="POST", payload={"kb_id": kb_id}
            )
        self.assertEqual(context.exception.code, 400)
        error_body = json.loads(context.exception.read().decode("utf-8"))
        self.assertFalse(error_body["ok"])
        self.assertIn("Embedding", error_body["error"])

        # 删除知识库
        status, deleted = _request(
            self.base + "/kb/delete", method="POST", payload={"kb_id": kb_id}
        )
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])
        status, listed = _request(self.base + "/kb")
        self.assertEqual(listed["kbs"], [])
        status, deleted_again = _request(
            self.base + "/kb/delete", method="POST", payload={"kb_id": kb_id}
        )
        self.assertFalse(deleted_again["deleted"])

    def test_kb_embedding_import_reindex_and_query(self):
        embed_server = ThreadingHTTPServer(("127.0.0.1", 0), _EmbeddingHandler)
        embed_thread = threading.Thread(target=embed_server.serve_forever, daemon=True)
        embed_thread.start()
        embed_url = f"http://127.0.0.1:{embed_server.server_address[1]}/v1"
        try:
            status, _saved = _request(
                self.base + "/embedding/save",
                method="POST",
                payload={
                    "embedding": {
                        "base_url": embed_url,
                        "api_key": "sk-test-not-real",
                        "model": "text-embedding-v3",
                        "batch_size": 8,
                        "timeout_seconds": 10,
                    }
                },
            )
            self.assertEqual(status, 200)
            status, created = _request(
                self.base + "/kb/create", method="POST", payload={"name": "向量库"}
            )
            kb_id = created["kb"]["id"]
            status, imported = _request(
                self.base + "/kb/import",
                method="POST",
                payload={
                    "kb_id": kb_id,
                    "source_name": "向量规范.txt",
                    "text": "统计结果应保留 χ² 与 ±SD，质检研究需规范报告。",
                },
            )
            self.assertEqual(status, 200)
            result = imported["imported"][0]
            self.assertTrue(result["embedded"])
            self.assertEqual(result["embedding_model"], "text-embedding-v3")
            self.assertEqual(result["embedding_dim"], 4)

            status, reindexed = _request(
                self.base + "/kb/reindex", method="POST", payload={"kb_id": kb_id}
            )
            self.assertEqual(status, 200)
            self.assertTrue(reindexed["ok"])
            self.assertTrue(reindexed["result"]["embedded"])
            self.assertEqual(reindexed["result"]["chunk_count"], result["chunk_count"])
            self.assertEqual(reindexed["result"]["embedding_model"], "text-embedding-v3")

            status, queried = _request(
                self.base + "/kb/query",
                method="POST",
                payload={"kb_ids": [kb_id], "query": "统计 质检", "top_k": 2},
            )
            self.assertEqual(status, 200)
            self.assertTrue(queried["results"])
            self.assertEqual(queried["results"][0]["mode"], "hybrid")
            self.assertEqual(queried["results"][0]["source_name"], "向量规范.txt")
        finally:
            embed_server.shutdown()
            embed_server.server_close()
            embed_thread.join(timeout=5)

    # 6. docx extract -------------------------------------------------------
    def test_docx_extract_accepts_insertions_and_drops_deletions(self):
        docx_path = _make_tracked_docx(self.root / "tracked.docx")
        status, payload = _request(
            self.base + "/docx/extract",
            method="POST",
            payload={"path": str(docx_path)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["path"], str(docx_path))
        self.assertEqual(payload["paragraph_count"], 2)
        self.assertEqual(payload["block_count"], 2)
        self.assertEqual(payload["table_count"], 0)
        self.assertEqual(payload["footnote_count"], 0)
        self.assertEqual(payload["existing_comment_count"], 0)
        self.assertEqual(payload["tables"], [])
        self.assertGreaterEqual(payload["revisions"]["ins_count"], 1)
        self.assertGreaterEqual(payload["revisions"]["del_count"], 1)
        joined = "\n".join(block["text"] for block in payload["blocks"])
        self.assertIn("插入的内容", joined)
        self.assertNotIn("删除的内容", joined)
        self.assertIn("保留的正文", joined)

        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(
                self.base + "/docx/extract",
                method="POST",
                payload={"path": str(self.root / "missing.docx")},
            )
        self.assertEqual(context.exception.code, 400)

    # 7. general review ----------------------------------------------------
    def test_general_review_stream_maps_reasoning_to_thinking(self):
        payload = {
            "provider_id": "mock",
            "blocks": [
                {"index": 0, "text": "本文使用 LSTM 模型预测轨道交通能耗，误差降低 35%。"}
            ],
            "doc_type": "research_report",
            "options": {
                "thinking_mode": "enabled",
                "reasoning_effort": "high",
                "thinking_dialect": "deepseek",
                "doc_type": "technical_doc",
            },
        }
        with mock.patch("zhproof.server.GeneralScientificReviewAgent", _FakeGeneralAgent):
            status, content_type, events = _sse_post(
                self.base + "/review/general/stream", payload
            )
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/event-stream"), content_type)
        names = [name for name, _data in events]
        self.assertEqual(names[0], "status")
        self.assertIn("thinking", names)
        self.assertNotIn("reasoning", names)
        self.assertIn("extract", names)
        self.assertIn("verify_stats", names)
        self.assertIn("verify_search", names)
        self.assertIn("verify_consistency", names)
        self.assertEqual(names[-1], "done")
        self.assertLess(names.index("result"), names.index("done"))
        thinking = [data for name, data in events if name == "thinking"]
        self.assertEqual(
            thinking[0], {"stage": "stage1", "text": "正在梳理论证链条"}
        )
        self.assertEqual(thinking[1]["stage"], "stage3")
        data_by_name = dict(events)
        self.assertTrue(data_by_name["result"]["ok"])
        result = data_by_name["result"]
        self.assertEqual(result["review_mode"], "general")
        self.assertEqual(result["doc_type"], "research_report")
        self.assertTrue(result["comments"])
        self.assertTrue(data_by_name["done"]["ok"])

        # 顶层 doc_type 优先于 options.doc_type；thinking 选项作为 overrides 透传
        self.assertEqual(_FakeGeneralAgent.instances[-1].doc_type, "research_report")
        last_call = _FakeGeneralAgent.last_call
        self.assertEqual(last_call["doc_type"], "research_report")
        self.assertEqual(
            last_call["overrides"],
            {
                "thinking_mode": "enabled",
                "reasoning_effort": "high",
                "thinking_dialect": "deepseek",
            },
        )
        self.assertEqual(last_call["blocks"], payload["blocks"])

        # 失败路径：error + done(ok=False)，不发 result
        _FakeGeneralAgent.fail = True
        with mock.patch("zhproof.server.GeneralScientificReviewAgent", _FakeGeneralAgent):
            status, _ct, events = _sse_post(
                self.base + "/review/general/stream",
                {"provider_id": "mock", "blocks": [{"index": 0, "text": "通用文本"}]},
            )
        self.assertEqual(status, 200)
        names = [name for name, _data in events]
        self.assertEqual(names[-2:], ["error", "done"])
        self.assertNotIn("result", names)
        self.assertIn("模拟通用审稿失败", dict(events)["error"]["error"])
        self.assertFalse(dict(events)["done"]["ok"])
        _FakeGeneralAgent.fail = False

        # docx_path 仅空白且提供了 blocks 时按 None 处理（走实时块模式）
        with mock.patch("zhproof.server.GeneralScientificReviewAgent", _FakeGeneralAgent):
            status, _ct, events = _sse_post(
                self.base + "/review/general/stream",
                {
                    "provider_id": "mock",
                    "docx_path": "   ",
                    "blocks": [{"index": 0, "text": "实时块文本"}],
                },
            )
        self.assertEqual(status, 200)
        self.assertIsNone(_FakeGeneralAgent.last_call["docx_path"])
        self.assertEqual(
            _FakeGeneralAgent.last_call["blocks"], [{"index": 0, "text": "实时块文本"}]
        )
        self.assertTrue(dict(events)["done"]["ok"])

        # 缺少 docx_path 且 blocks 为空 → HTTP 400 JSON 错误（SSE 尚未开始）
        with mock.patch("zhproof.server.GeneralScientificReviewAgent", _FakeGeneralAgent):
            with self.assertRaises(urllib.error.HTTPError) as context:
                _sse_post(
                    self.base + "/review/general/stream",
                    {"provider_id": "mock", "docx_path": "", "blocks": []},
                )
        self.assertEqual(context.exception.code, 400)
        body = json.loads(context.exception.read().decode("utf-8"))
        self.assertFalse(body["ok"])
        self.assertIn("必须提供 docx_path 或非空的 blocks", body["error"])

    def test_general_review_stream_and_unified_dispatcher(self):
        block_payload = {
            "provider_id": "mock",
            "blocks": [{"index": 0, "text": "仅供测试的文档文本。"}],
        }
        with mock.patch("zhproof.server.GeneralScientificReviewAgent", _FakeGeneralAgent):
            # 省略 mode → 默认走通用审稿
            status, _ct, events = _sse_post(self.base + "/review/stream", block_payload)
            self.assertEqual(status, 200)
            self.assertEqual(len(_FakeGeneralAgent.instances), 1)
            data_by_name = dict(events)
            self.assertEqual(data_by_name["result"]["review_mode"], "general")
            self.assertEqual(data_by_name["result"]["doc_type"], "academic_paper")
            self.assertTrue(data_by_name["done"]["ok"])
            self.assertEqual(
                {name for name, _data in events} & {"thinking", "verify_consistency"},
                {"thinking", "verify_consistency"},
            )

            # mode="general" → 通用 Agent，doc_type 透传
            _FakeGeneralAgent.instances.clear()
            status, _ct, events = _sse_post(
                self.base + "/review/stream",
                {**block_payload, "mode": "general", "doc_type": "thesis_review"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(_FakeGeneralAgent.instances), 1)
            data_by_name = dict(events)
            self.assertEqual(data_by_name["result"]["review_mode"], "general")
            self.assertEqual(data_by_name["result"]["doc_type"], "thesis_review")
            self.assertTrue(data_by_name["done"]["ok"])
            self.assertEqual(_FakeGeneralAgent.last_call["doc_type"], "thesis_review")

            # 兼容 review_mode 字段名与大小写/空白
            _FakeGeneralAgent.instances.clear()
            status, _ct, events = _sse_post(
                self.base + "/review/stream",
                {**block_payload, "review_mode": "  GENERAL  "},
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(_FakeGeneralAgent.instances), 1)
            self.assertEqual(dict(events)["result"]["review_mode"], "general")
            self.assertEqual(_FakeGeneralAgent.last_call["doc_type"], "academic_paper")

            # 非法 mode → HTTP 400 JSON 错误，禁止静默回落
            for invalid_mode in ("unknown_mode", "general2"):
                _FakeGeneralAgent.instances.clear()
                with self.assertRaises(urllib.error.HTTPError) as context:
                    _sse_post(
                        self.base + "/review/stream",
                        {**block_payload, "mode": invalid_mode},
                    )
                self.assertEqual(context.exception.code, 400)
                body = json.loads(context.exception.read().decode("utf-8"))
                self.assertFalse(body["ok"])
                self.assertIn(invalid_mode, body["error"])
                self.assertIn("general", body["error"])
                self.assertIn("仅支持 general", body["error"])
                self.assertEqual(_FakeGeneralAgent.instances, [])

    def test_general_export_comments_endpoint(self):
        docx_path = _make_docx(
            self.root / "通用稿件.docx",
            ["本文构建 LSTM 模型预测轨道交通能耗。", "表1显示随机森林误差高于 LSTM。"],
        )
        original_bytes = docx_path.read_bytes()
        original_hash = hashlib.sha256(original_bytes).hexdigest()
        comments = [
            {
                "id": "G01",
                "category": "逻辑严密性",
                "severity": "high",
                "target_id": "P001",
                "anchor_text": "LSTM",
                "comment": "由模型误差较低直接推出因果结论，论证跳跃，请补充对照实验。",
                "author": "科学性审校",
                "initials": "审",
                "fixable": False,
                "comment_only": True,
            }
        ]
        status, payload = _request(
            self.base + "/review/export-comments",
            method="POST",
            payload={"docx_path": str(docx_path), "comments": comments},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["anchored"], 1)
        self.assertIn("fallbacks", payload)
        output_path = Path(payload["output_path"])
        self.assertEqual(output_path.name, "通用稿件_批注版.docx")
        self.assertTrue(output_path.is_file())
        self.assertNotEqual(output_path, docx_path)

        # 原稿字节完全不变
        self.assertEqual(hashlib.sha256(docx_path.read_bytes()).hexdigest(), original_hash)
        self.assertEqual(docx_path.read_bytes(), original_bytes)

        # 批注确实写入副本
        from docx import Document

        exported = Document(str(output_path))
        self.assertEqual(len(list(exported.comments)), 1)

        # 指定与原稿相同的输出路径 → 默认拒绝（400），原稿仍不变
        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(
                self.base + "/review/export-comments",
                method="POST",
                payload={
                    "docx_path": str(docx_path),
                    "comments": comments,
                    "output_path": str(docx_path),
                },
            )
        self.assertEqual(context.exception.code, 400)
        self.assertEqual(hashlib.sha256(docx_path.read_bytes()).hexdigest(), original_hash)

        # 自定义输出路径
        custom_output = self.root / "自定义批注输出.docx"
        status, payload = _request(
            self.base + "/review/export-comments",
            method="POST",
            payload={
                "docx_path": str(docx_path),
                "comments": comments,
                "output_path": str(custom_output),
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(Path(payload["output_path"]).resolve(), custom_output.resolve())
        self.assertTrue(custom_output.is_file())
        self.assertEqual(hashlib.sha256(docx_path.read_bytes()).hexdigest(), original_hash)
        custom_exported = Document(str(custom_output))
        self.assertEqual(len(list(custom_exported.comments)), 1)


if __name__ == "__main__":
    unittest.main()
