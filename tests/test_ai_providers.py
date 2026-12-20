from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from zhproof.ai.config import load_config, validate_config
from zhproof.ai.providers import (
    ACPStdioProvider,
    MockProvider,
    OpenAICompatibleProvider,
    ProviderError,
    build_provider,
)


class _OpenAIHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        output = {
            "choices": [
                {
                    "message": {
                        "content": "<p0>即使这样，你好世界。</p0>"
                    }
                }
            ]
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))

    def log_message(self, fmt, *args):
        pass


class ProviderTests(unittest.TestCase):
    def test_openai_compatible_against_local_http_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAIHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            provider = OpenAICompatibleProvider(
                {
                    "id": "test-openai",
                    "type": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "chat_path": "/chat/completions",
                    "model": "test-model",
                    "temperature": 0,
                }
            )
            text = provider.complete([{"role": "user", "content": "hi"}])
            self.assertIn("即使这样", text)
        finally:
            server.shutdown()
            server.server_close()

    def test_acp_stdio_provider(self):
        mock_agent = Path(__file__).with_name("mock_acp_agent.py")
        provider = ACPStdioProvider(
            {
                "id": "test-acp",
                "type": "acp_stdio",
                "command": sys.executable,
                "args": [str(mock_agent)],
                "timeout_seconds": 20,
                "permission_mode": "deny",
            }
        )
        self.assertEqual(provider.complete([{"role": "user", "content": "请回复"}]), "OK")

    def test_mock_provider(self):
        provider = MockProvider({"id": "mock", "type": "mock"})
        output = provider.complete(
            [{"role": "user", "content": "<p0>既使这样。</p0>"}]
        )
        self.assertIn("即使", output)

    def test_build_provider_rejects_unknown_type(self):
        with self.assertRaises(ProviderError):
            build_provider({"id": "x", "type": "unknown"})

    def test_config_env_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            path.write_text(
                json.dumps(
                    {
                        "active_provider": "p1",
                        "providers": [
                            {
                                "id": "p1",
                                "type": "openai_compatible",
                                "base_url": "http://localhost",
                                "api_key": "${ZH_TEST_KEY}",
                                "model": "m",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            os.environ["ZH_TEST_KEY"] = "secret-value"
            data, warnings = load_config(path)
            self.assertEqual(data["providers"][0]["api_key"], "secret-value")
            self.assertEqual(warnings, [])
            os.environ.pop("ZH_TEST_KEY", None)
            data, warnings = load_config(path)
            self.assertTrue(any("ZH_TEST_KEY" in item for item in warnings))
            self.assertEqual(data["active_provider"], "p1")

    def test_validate_config_requires_providers(self):
        with self.assertRaises(Exception):
            validate_config({"providers": []})


if __name__ == "__main__":
    unittest.main()
