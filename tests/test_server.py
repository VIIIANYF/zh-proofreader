from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from zhproof.server import create_server


def _request(url: str, *, method: str = "GET", payload: dict | None = None, token: str = ""):
    data = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-ZhProof-Token"] = token
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config_path = Path(self.temp.name) / "providers.json"
        self.config_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "active_provider": "mock",
                    "providers": [
                        {"id": "mock", "type": "mock", "display_name": "Mock"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.server = create_server(
            "127.0.0.1", 0, config_path=self.config_path, token=""
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def test_health_and_providers(self):
        status, payload = _request(self.base + "/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        status, payload = _request(self.base + "/providers")
        self.assertEqual(status, 200)
        self.assertEqual(payload["active_provider"], "mock")

    def test_rules_endpoint(self):
        status, payload = _request(self.base + "/rules")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertGreater(payload["count"], 0)
        rule_ids = {rule["rule_id"] for rule in payload["rules"]}
        self.assertIn("TYPO_WORD", rule_ids)
        self.assertIn("TYPO_DE_COMPLEMENT", rule_ids)

    def test_check_with_mock_provider(self):
        status, payload = _request(
            self.base + "/check",
            method="POST",
            payload={
                "provider_id": "mock",
                "blocks": [{"index": 0, "text": "既使这样，我们也要完成。"}],
                "options": {"max_chars": 6000},
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["items"])
        self.assertIn("provider", payload)

    def test_save_and_test_provider(self):
        provider = {
            "id": "mock-2",
            "type": "mock",
            "display_name": "Mock 2",
        }
        status, payload = _request(
            self.base + "/providers/save",
            method="POST",
            payload={"provider": provider, "set_active": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["active_provider"], "mock-2")
        status, payload = _request(
            self.base + "/providers/test",
            method="POST",
            payload={"provider_id": "mock-2"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_check_with_table_and_object_metadata(self):
        status, payload = _request(
            self.base + "/check",
            method="POST",
            payload={
                "provider_id": "mock",
                "blocks": [
                    {"index": 0, "text": "既使这里。", "kind": "paragraph", "has_objects": True,
                     "object_labels": ["图片"]},
                    {"index": 1, "text": "既使表头也校对", "kind": "table_cell",
                     "table_index": 1, "row": 1, "col": 2},
                ],
                "table_list": [
                    {
                        "table_index": 1,
                        "row_count": 1,
                        "column_count": 2,
                        "data": [["表头一", "既使表头也校对"]],
                    }
                ],
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        by_index = {item["paragraph_index"]: item for item in payload["items"]}
        self.assertTrue(by_index[0]["has_objects"])
        self.assertFalse(by_index[0]["fixable"])
        self.assertEqual(by_index[1]["table_index"], 1)
        self.assertEqual(by_index[1]["row"], 1)
        self.assertEqual(by_index[1]["col"], 2)
        self.assertEqual(by_index[1]["revised"], "即使")

    def test_rejects_empty_blocks(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            _request(
                self.base + "/check",
                method="POST",
                payload={"blocks": []},
            )
        self.assertEqual(context.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
