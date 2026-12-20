"""v0.4.0 HTTP/SSE API 回归测试：提示词 / embedding / 知识库 / 修订解析 / 护理审稿。"""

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
        1.0 if "护理" in value else 0.0,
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


class _FakeNursingAgent:
    """脚本化的护理审稿 Agent：验证 reasoning→thinking 与事件透传。"""

    instances: list["_FakeNursingAgent"] = []
    fail = False
    last_overrides: dict | None = None
    last_provider: object = None

    def __init__(self, skill_dir: str = "") -> None:
        self.skill_dir = str(skill_dir or "")
        _FakeNursingAgent.instances.append(self)

    def review(
        self,
        provider,
        *,
        docx_path=None,
        blocks=None,
        tables=None,
        overrides=None,
        on_event=None,
    ):
        _FakeNursingAgent.last_overrides = overrides
        _FakeNursingAgent.last_provider = provider
        if on_event is not None:
            on_event("status", {"stage": "stage1", "message": "阶段 1/3：模型审读全文"})
            on_event("reasoning", {"stage": "stage1", "text": "正在核对统计量"})
            on_event(
                "extract",
                {"source_mode": "live_blocks", "revisions": {}, "block_count": 1},
            )
            on_event("verify_stats", {"results": [], "count": 0})
            on_event("verify_search", {"results": {}, "queries": []})
        if _FakeNursingAgent.fail:
            raise PipelineError("模拟审稿失败")
        return {
            "ok": True,
            "markdown": "## 修改意见\n\n### 一、数据与科学性\n- 无（已核：脚本复算）\n",
            "comments": [
                {
                    "id": "C01",
                    "category": "数据与科学性",
                    "target_id": "P001",
                    "anchor_text": "93.75%",
                    "comment": "请核对总有效率计算。",
                    "fixable": False,
                    "comment_only": True,
                }
            ],
            "stats_results": [],
            "search_results": {},
            "revisions": {},
            "source_mode": "live_blocks",
            "skill_source": "configured",
            "reasoning": "正在核对统计量",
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
                    "review": {"nursing_skill_dir": ""},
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
        _FakeNursingAgent.fail = False
        _FakeNursingAgent.instances.clear()
        self.temp.cleanup()

    # 1. health ------------------------------------------------------------
    def test_health_capabilities_and_version(self):
        status, payload = _request(self.base + "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], "0.4.1")
        self.assertEqual(
            payload["capabilities"],
            ["sse", "thinking", "rag", "accepted_docx", "nursing_review"],
        )
        # 既有字段保持不变
        for key in ("service", "active_provider", "providers", "token_required", "warnings"):
            self.assertIn(key, payload)
        self.assertEqual(payload["active_provider"], "mock")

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

    # 5. review config ------------------------------------------------------
    def test_review_config_get_and_post(self):
        status, payload = _request(self.base + "/review/config")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["review"]["nursing_skill_dir"], "")
        for key in ("source", "found", "path"):
            self.assertIn(key, payload["skill"])

        skill_dir = self.root / "nursing-manuscript-annotation"
        (skill_dir / "references").mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        (skill_dir / "references" / "review-rules.md").write_text(
            "# 审核规则\n", encoding="utf-8"
        )
        (skill_dir / "references" / "comment-style.md").write_text(
            "# 批注风格\n", encoding="utf-8"
        )
        status, updated = _request(
            self.base + "/review/config",
            method="POST",
            payload={"nursing_skill_dir": str(skill_dir)},
        )
        self.assertEqual(status, 200)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["review"]["nursing_skill_dir"], str(skill_dir))
        self.assertTrue(updated["skill"]["found"])
        self.assertEqual(updated["skill"]["source"], "configured")
        self.assertEqual(Path(updated["skill"]["path"]), skill_dir)

        status, reloaded = _request(self.base + "/review/config")
        self.assertEqual(reloaded["review"]["nursing_skill_dir"], str(skill_dir))
        self.assertTrue(reloaded["skill"]["found"])

    # 6. knowledge base -----------------------------------------------------
    def test_kb_create_import_query_list_delete(self):
        status, created = _request(
            self.base + "/kb/create",
            method="POST",
            payload={"name": "护理规范库", "description": "单测知识库"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        kb = created["kb"]
        self.assertEqual(kb["name"], "护理规范库")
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
                "text": "统计结果应保留 χ² 与 ±SD，P<0.05；护理研究需遵循伦理审批。",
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
            ["循证护理与统计复检要求。", "护理知识库文档：统计结果需复核。"],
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
                    "text": "统计结果应保留 χ² 与 ±SD，护理研究需规范报告。",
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
                payload={"kb_ids": [kb_id], "query": "统计 护理", "top_k": 2},
            )
            self.assertEqual(status, 200)
            self.assertTrue(queried["results"])
            self.assertEqual(queried["results"][0]["mode"], "hybrid")
            self.assertEqual(queried["results"][0]["source_name"], "向量规范.txt")
        finally:
            embed_server.shutdown()
            embed_server.server_close()
            embed_thread.join(timeout=5)

    # 7. docx extract -------------------------------------------------------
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

    # 8. nursing review -----------------------------------------------------
    def test_nursing_stream_maps_reasoning_to_thinking(self):
        skill_dir = self.root / "skill-override"
        skill_dir.mkdir()

        with mock.patch("zhproof.server.NursingReviewAgent", _FakeNursingAgent):
            status, content_type, events = _sse_post(
                self.base + "/review/nursing/stream",
                {
                    "provider_id": "mock",
                    "blocks": [{"index": 0, "text": "护理研究结果显示总有效率为 93.75%。"}],
                    "options": {
                        "thinking_mode": "enabled",
                        "reasoning_effort": "high",
                        "thinking_dialect": "dashscope",
                    },
                    "skill_dir": str(skill_dir),
                },
            )
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/event-stream"))
        names = [name for name, _data in events]
        self.assertEqual(names[0], "status")
        self.assertIn("thinking", names)
        self.assertNotIn("reasoning", names)
        self.assertIn("extract", names)
        self.assertIn("verify_stats", names)
        self.assertIn("verify_search", names)
        self.assertEqual(names[-1], "done")
        self.assertLess(names.index("result"), names.index("done"))
        thinking = [data for name, data in events if name == "thinking"]
        self.assertEqual(thinking[0], {"stage": "stage1", "text": "正在核对统计量"})
        data_by_name = dict(events)
        self.assertTrue(data_by_name["result"]["ok"])
        self.assertTrue(data_by_name["result"]["comments"])
        self.assertTrue(data_by_name["done"]["ok"])

        agent = _FakeNursingAgent.instances[-1]
        self.assertEqual(agent.skill_dir, str(skill_dir))
        self.assertEqual(
            _FakeNursingAgent.last_overrides,
            {
                "thinking_mode": "enabled",
                "reasoning_effort": "high",
                "thinking_dialect": "dashscope",
            },
        )

        # 未传 skill_dir 时回落到 review.nursing_skill_dir
        configured_dir = self.root / "configured-skill"
        configured_dir.mkdir()
        status, updated = _request(
            self.base + "/review/config",
            method="POST",
            payload={"nursing_skill_dir": str(configured_dir)},
        )
        self.assertEqual(status, 200)
        with mock.patch("zhproof.server.NursingReviewAgent", _FakeNursingAgent):
            status, _ct, events = _sse_post(
                self.base + "/review/nursing/stream",
                {"provider_id": "mock", "blocks": [{"index": 0, "text": "护理文本"}]},
            )
        self.assertEqual(status, 200)
        self.assertEqual(_FakeNursingAgent.instances[-1].skill_dir, str(configured_dir))
        self.assertEqual(dict(events)["done"], {"ok": True})

        # 失败路径：error + done(ok=False)
        _FakeNursingAgent.fail = True
        with mock.patch("zhproof.server.NursingReviewAgent", _FakeNursingAgent):
            status, _ct, events = _sse_post(
                self.base + "/review/nursing/stream",
                {"provider_id": "mock", "blocks": [{"index": 0, "text": "护理文本"}]},
            )
        self.assertEqual(status, 200)
        names = [name for name, _data in events]
        self.assertEqual(names[-2:], ["error", "done"])
        failed = dict(events)
        self.assertIn("模拟审稿失败", failed["error"]["error"])
        self.assertFalse(failed["done"]["ok"])
        self.assertNotIn("result", names)

    def test_nursing_export_comments_creates_copy_without_touching_original(self):
        docx_path = _make_docx(
            self.root / "护理稿件.docx",
            ["护理研究结果显示总有效率为 93.75%。", "对照组与观察组比较差异有统计学意义。"],
        )
        original_bytes = docx_path.read_bytes()
        original_hash = hashlib.sha256(original_bytes).hexdigest()
        comments = [
            {
                "id": "C01",
                "category": "数据与科学性",
                "target_id": "P001",
                "anchor_text": "93.75%",
                "comment": "请核对总有效率计算。",
                "author": "审稿专家",
                "initials": "审",
            }
        ]
        status, payload = _request(
            self.base + "/review/nursing/export-comments",
            method="POST",
            payload={"docx_path": str(docx_path), "comments": comments},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["anchored"], 1)
        self.assertIn("fallbacks", payload)
        output_path = Path(payload["output_path"])
        self.assertEqual(output_path.name, "护理稿件_批注版.docx")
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
                self.base + "/review/nursing/export-comments",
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
            self.base + "/review/nursing/export-comments",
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


if __name__ == "__main__":
    unittest.main()
