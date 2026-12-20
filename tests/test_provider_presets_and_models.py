"""v0.4.3 回归：预设供应商目录、模型列表拉取、删除供应商与服务端接口。"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from zhproof.ai.config import (
    ConfigError,
    _validate_provider,
    delete_provider,
)
from zhproof.ai.presets import (
    PROVIDER_PRESETS,
    build_provider_from_preset,
    collect_env_status,
    get_provider_preset,
    infer_preset_id,
    list_provider_presets,
)
from zhproof.ai.providers import (
    ACPStdioProvider,
    MockProvider,
    OpenAICompatibleProvider,
    ProviderError,
)
from zhproof.server import create_server


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
) -> tuple[int, dict]:
    data = None
    headers = {"Content-Type": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class _ModelsMockHandler(BaseHTTPRequestHandler):
    last_auth = ""
    last_path = ""

    def do_GET(self):  # noqa: N802
        type(self).last_auth = self.headers.get("Authorization", "")
        type(self).last_path = self.path
        if self.path == "/v1/models":
            if self.headers.get("Authorization") == "Bearer bad-key":
                self._send(401, {"error": {"message": "invalid api key"}})
                return
            if self.headers.get("Authorization") == "Bearer forbidden-key":
                self._send(403, {"error": {"message": "access denied"}})
                return
            self._send(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": "gpt-4o-mini", "owned_by": "openai"},
                        {"id": "DeepSeek-R1", "owned_by": "deepseek"},
                        {"id": "gpt-4o-mini", "owned_by": "dup"},
                        {"id": "claude-3.7-sonnet", "owned_by": "anthropic"},
                    ],
                },
            )
            return
        if self.path == "/ollama/models":
            self._send(
                200,
                {
                    "models": [
                        {"name": "qwen2.5:14b", "provider": "ollama"},
                        {"id": "llama3.1:8b", "owned_by": "meta"},
                    ]
                },
            )
            return
        if self.path == "/raw-list/models":
            self._send(200, ["zeta-model", "alpha-model", "zeta-model"])
            return
        if self.path == "/rate-limit/models":
            self._send(429, {"error": {"message": "quota exceeded"}})
            return
        if self.path == "/server-err/models":
            self._send(502, {"error": {"message": "bad gateway"}})
            return
        if self.path == "/bad-json/models":
            raw = b"<html>not json</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == "/wrong-shape/models":
            self._send(200, {"ok": True, "items": []})
            return
        self._send(404, {"error": {"message": "not found"}})

    def _send(self, code: int, body: object) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        pass


class PresetCatalogTests(unittest.TestCase):
    def test_expected_presets_and_no_secret_leak(self):
        ids = {p["id"] for p in PROVIDER_PRESETS}
        expected = {
            "deepseek",
            "dashscope",
            "moonshot",
            "zhipu",
            "volcengine",
            "siliconflow",
            "openai",
            "openrouter",
            "gemini",
            "dsh",
            "ollama",
        }
        self.assertEqual(ids, expected)
        old = os.environ.get("DEEPSEEK_API_KEY")
        os.environ["DEEPSEEK_API_KEY"] = "sk-should-never-leak"
        try:
            presets = list_provider_presets()
            deepseek = next(p for p in presets if p["id"] == "deepseek")
            self.assertIs(deepseek["env_detected"], True)
            serialized = json.dumps(presets, ensure_ascii=False)
            self.assertNotIn("sk-should-never-leak", serialized)
            env_status = collect_env_status([{"api_key_env": "CUSTOM_DEMO_ENV"}])
            self.assertIs(env_status["DEEPSEEK_API_KEY"], True)
            self.assertIn("CUSTOM_DEMO_ENV", env_status)
            self.assertIsInstance(env_status["CUSTOM_DEMO_ENV"], bool)
        finally:
            if old is None:
                os.environ.pop("DEEPSEEK_API_KEY", None)
            else:
                os.environ["DEEPSEEK_API_KEY"] = old

    def test_infer_and_build_preset(self):
        self.assertEqual(infer_preset_id({"preset_id": "dsh"}), "dsh")
        self.assertEqual(
            infer_preset_id({"base_url": "https://api.deepseek.com/v1"}), "deepseek"
        )
        self.assertEqual(
            infer_preset_id({"base_url": "http://127.0.0.1:11434/v1"}), "ollama"
        )
        self.assertEqual(infer_preset_id({"base_url": "http://127.0.0.1:9999/v1"}), "")
        self.assertIsNotNone(get_provider_preset("dsh"))
        self.assertIsNone(get_provider_preset("non-existent"))
        built = build_provider_from_preset("deepseek", {"api_key": "sk-x"})
        self.assertEqual(built["id"], "deepseek")
        self.assertEqual(built["preset_id"], "deepseek")
        self.assertEqual(built["api_key"], "sk-x")
        self.assertEqual(built["models"], [])
        self.assertIsNone(built["max_tokens"])


class ConfigValidationAndDeleteTests(unittest.TestCase):
    def test_validate_models_and_preset_id(self):
        validated = _validate_provider(
            {
                "id": "demo",
                "type": "openai_compatible",
                "base_url": "https://example.com/v1",
                "model": "m1",
                "preset_id": " dsh ",
                "models": [" m1 ", "m2", "", "m1"],
            },
            [],
        )
        self.assertEqual(validated["preset_id"], "dsh")
        self.assertEqual(validated["models"], ["m1", "m2"])
        with self.assertRaises(ConfigError):
            _validate_provider(
                {
                    "id": "bad",
                    "type": "openai_compatible",
                    "models": "not-a-list",
                },
                [],
            )

    def test_delete_provider_rules(self):
        data = {
            "active_provider": "custom-1",
            "providers": [
                {"id": "mock", "type": "mock"},
                {"id": "custom-1", "type": "openai_compatible", "base_url": "http://x", "model": "m"},
            ],
        }
        updated = delete_provider(data, "custom-1")
        self.assertEqual([p["id"] for p in updated["providers"]], ["mock"])
        self.assertEqual(updated["active_provider"], "mock")
        with self.assertRaises(ConfigError):
            delete_provider(data, "mock")
        with self.assertRaises(ConfigError):
            delete_provider(data, "missing")
        with self.assertRaises(ConfigError):
            delete_provider({"active_provider": "a", "providers": [{"id": "a", "type": "mock"}]}, "a")


class ListModelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ModelsMockHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def test_openai_models_env_ref_dedup_and_sort(self):
        os.environ["ZH_MODELS_TEST_KEY"] = "env-secret-123"
        try:
            prov = OpenAICompatibleProvider(
                {
                    "id": "p",
                    "type": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{self.port}/v1",
                    "api_key": "${ZH_MODELS_TEST_KEY}",
                }
            )
            res = prov.list_models()
            self.assertEqual(_ModelsMockHandler.last_auth, "Bearer env-secret-123")
            self.assertEqual(
                [m["id"] for m in res["models"]],
                ["claude-3.7-sonnet", "DeepSeek-R1", "gpt-4o-mini"],
            )
        finally:
            os.environ.pop("ZH_MODELS_TEST_KEY", None)

    def test_fallback_to_v1_models_on_bare_host_404(self):
        prov = OpenAICompatibleProvider(
            {
                "id": "p",
                "type": "openai_compatible",
                "base_url": f"http://127.0.0.1:{self.port}",
            }
        )
        res = prov.list_models()
        self.assertTrue(res["endpoint"].endswith("/v1/models"))
        self.assertEqual(len(res["models"]), 3)

    def test_ollama_and_raw_array_formats(self):
        ollama = OpenAICompatibleProvider(
            {
                "id": "ol",
                "type": "openai_compatible",
                "base_url": f"http://127.0.0.1:{self.port}/ollama",
            }
        )
        self.assertEqual(
            [m["id"] for m in ollama.list_models()["models"]],
            ["llama3.1:8b", "qwen2.5:14b"],
        )
        raw = OpenAICompatibleProvider(
            {
                "id": "raw",
                "type": "openai_compatible",
                "base_url": f"http://127.0.0.1:{self.port}/raw-list",
            }
        )
        self.assertEqual(
            [m["id"] for m in raw.list_models()["models"]],
            ["alpha-model", "zeta-model"],
        )

    def test_categorized_errors(self):
        cases = [
            ("not-a-url", "k", "invalid_config"),
            (f"http://127.0.0.1:{self.port}/v1", "bad-key", "auth_error"),
            (f"http://127.0.0.1:{self.port}/v1", "forbidden-key", "auth_error"),
            (f"http://127.0.0.1:{self.port}/missing/v1", "k", "not_found"),
            (f"http://127.0.0.1:{self.port}/rate-limit", "k", "rate_limit"),
            (f"http://127.0.0.1:{self.port}/server-err", "k", "server_error"),
            (f"http://127.0.0.1:{self.port}/bad-json", "k", "parse_error"),
            (f"http://127.0.0.1:{self.port}/wrong-shape", "k", "parse_error"),
            (f"http://127.0.0.1:{_unused_port()}/v1", "k", "network_error"),
        ]
        for base_url, api_key, expected_code in cases:
            prov = OpenAICompatibleProvider(
                {
                    "id": "err",
                    "type": "openai_compatible",
                    "base_url": base_url,
                    "api_key": api_key,
                    "timeout_seconds": 5,
                }
            )
            with self.assertRaises(ProviderError) as ctx:
                prov.list_models()
            self.assertEqual(ctx.exception.code, expected_code, f"{base_url} -> {ctx.exception}")

    def test_mock_and_acp_list_models(self):
        mock_res = MockProvider({"id": "mock", "type": "mock"}).list_models()
        self.assertEqual(mock_res["models"][0]["id"], "zhproof-mock")
        with self.assertRaises(ProviderError) as ctx:
            ACPStdioProvider({"id": "acp", "type": "acp_stdio", "command": "opencode"}).list_models()
        self.assertEqual(ctx.exception.code, "unsupported_provider")


class ServerPresetsAndModelsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config_path = Path(self.temp.name) / "providers.json"
        self.config_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "active_provider": "mock",
                    "providers": [{"id": "mock", "type": "mock", "display_name": "Mock"}],
                }
            ),
            encoding="utf-8",
        )
        self.mock_httpd = ThreadingHTTPServer(("127.0.0.1", 0), _ModelsMockHandler)
        self.mock_port = self.mock_httpd.server_address[1]
        self.mock_thread = threading.Thread(target=self.mock_httpd.serve_forever, daemon=True)
        self.mock_thread.start()

        self.server = create_server(
            "127.0.0.1",
            0,
            config_path=self.config_path,
            prompts_path=Path(self.temp.name) / "prompts.json",
            rag_db_path=Path(self.temp.name) / "rag.sqlite3",
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.mock_httpd.shutdown()
        self.mock_httpd.server_close()
        self.mock_thread.join(timeout=5)
        self.temp.cleanup()

    def test_presets_models_save_and_delete_endpoints(self):
        status, providers_resp = _http_json(self.base + "/providers")
        self.assertEqual(status, 200)
        self.assertEqual(len(providers_resp["presets"]), 11)
        self.assertIsInstance(providers_resp["env_status"], dict)

        status, presets_resp = _http_json(self.base + "/providers/presets")
        self.assertEqual(status, 200)
        self.assertTrue(presets_resp["ok"])
        self.assertEqual(len(presets_resp["presets"]), 11)

        status, models_ok = _http_json(
            self.base + "/providers/models",
            method="POST",
            payload={
                "provider": {
                    "id": "dsh",
                    "preset_id": "dsh",
                    "type": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{self.mock_port}/v1",
                    "api_key": "ok-key",
                }
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(models_ok["ok"])
        self.assertEqual(models_ok["count"], 3)
        self.assertIn("latency_ms", models_ok)

        status, models_err = _http_json(
            self.base + "/providers/models",
            method="POST",
            payload={
                "provider": {
                    "id": "dsh",
                    "type": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{self.mock_port}/v1",
                    "api_key": "bad-key",
                }
            },
        )
        self.assertEqual(status, 200)
        self.assertFalse(models_err["ok"])
        self.assertEqual(models_err["error_code"], "auth_error")
        self.assertEqual(models_err["status_code"], 401)

        status, saved = _http_json(
            self.base + "/providers/save",
            method="POST",
            payload={
                "set_active": True,
                "provider": {
                    "id": "dsh",
                    "preset_id": "dsh",
                    "type": "openai_compatible",
                    "display_name": "DSH 测试",
                    "base_url": f"http://127.0.0.1:{self.mock_port}/v1",
                    "model": "DeepSeek-R1",
                    "models": ["DeepSeek-R1", "gpt-4o-mini"],
                },
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved["active_provider"], "dsh")
        self.assertEqual(len(saved["presets"]), 11)

        status, deleted = _http_json(
            self.base + "/providers/delete",
            method="POST",
            payload={"provider_id": "dsh"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["active_provider"], "mock")
        self.assertEqual([p["id"] for p in deleted["providers"]], ["mock"])

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(
                self.base + "/providers/delete",
                method="POST",
                payload={"provider_id": "mock"},
            )
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
