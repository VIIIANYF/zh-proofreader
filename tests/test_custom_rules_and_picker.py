"""Tests for native path picker helpers, custom general review rules, and server routes."""

from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zhproof.desktop.win_utils import _build_filter_string, _parse_ofn_multiselect_buffer
from zhproof.review.custom_rules import (
    CUSTOM_RULES_MAX_CHARS,
    TEMPLATE_FILENAME,
    load_custom_review_rules,
    load_review_rules_template,
)
from zhproof.review.general_agent import GeneralScientificReviewAgent
from zhproof.server import create_server


class _RecordingProvider:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages, **_kwargs) -> str:
        self.calls.append(messages)
        return self._responses.pop(0) if self._responses else "{}"


class PickerHelperTests(unittest.TestCase):
    def test_parse_single_file_buffer(self) -> None:
        buf = r"C:\docs\paper.docx" + "\0\0" + "junk"
        self.assertEqual(_parse_ofn_multiselect_buffer(buf), [r"C:\docs\paper.docx"])

    def test_parse_multiselect_buffer(self) -> None:
        buf = r"C:\docs" + "\0" + "a.docx" + "\0" + "b.pdf" + "\0\0"
        self.assertEqual(
            _parse_ofn_multiselect_buffer(buf),
            [str(Path(r"C:\docs") / "a.docx"), str(Path(r"C:\docs") / "b.pdf")],
        )

    def test_parse_empty_buffer(self) -> None:
        self.assertEqual(_parse_ofn_multiselect_buffer("\0\0"), [])
        self.assertEqual(_parse_ofn_multiselect_buffer(""), [])

    def test_build_filter_string(self) -> None:
        s = _build_filter_string([("Markdown (*.md)", "*.md"), ("Text (*.txt)", "*.txt")])
        self.assertEqual(s, "Markdown (*.md)\0*.md\0Text (*.txt)\0*.txt\0\0")


class CustomRulesTests(unittest.TestCase):
    def test_builtin_template_is_general_purpose(self) -> None:
        tpl = load_review_rules_template()
        self.assertIn("通用审校规则模板", tpl)
        self.assertIn("默认合规豁免项", tpl)
        self.assertNotIn("护理", tpl)
        self.assertNotIn("nursing", tpl.lower())

    def test_load_empty_returns_builtin(self) -> None:
        res = load_custom_review_rules("")
        self.assertEqual(res["source"], "builtin")
        self.assertFalse(res["found"])
        self.assertEqual(res["warnings"], [])

    def test_load_single_file_and_truncation(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "rules.md"
            p.write_text("# 自定义规则\nA" * 100, encoding="utf-8")
            res = load_custom_review_rules(p)
            self.assertEqual(res["source"], "custom_file")
            self.assertTrue(res["found"])
            self.assertEqual(res["files"], ["rules.md"])
            self.assertEqual(res["warnings"], [])

            big = Path(tmp) / "big.md"
            big.write_text("X" * (CUSTOM_RULES_MAX_CHARS + 500), encoding="utf-8")
            res_big = load_custom_review_rules(big)
            self.assertEqual(len(res_big["rules_text"]), CUSTOM_RULES_MAX_CHARS)
            self.assertTrue(any("截断" in w for w in res_big["warnings"]))

    def test_load_directory_with_style_file(self) -> None:
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / "my_rules"
            (d / "references").mkdir(parents=True)
            (d / "references" / "review-rules.md").write_text("核查实验对照组口径", encoding="utf-8")
            (d / "references" / "comment-style.md").write_text("批注末尾加请核实", encoding="utf-8")
            res = load_custom_review_rules(d)
            self.assertEqual(res["source"], "custom_dir")
            self.assertTrue(res["found"])
            self.assertIn("核查实验对照组口径", res["rules_text"])
            self.assertIn("批注末尾加请核实", res["comment_style_text"])
            self.assertEqual(len(res["files"]), 2)

    def test_load_missing_path_warns_and_falls_back(self) -> None:
        res = load_custom_review_rules(Path("Z:/nonexistent_zhproof_rules_12345.md"))
        self.assertEqual(res["source"], "missing")
        self.assertFalse(res["found"])
        self.assertTrue(res["warnings"])

    def test_agent_injects_custom_rules_into_stage1_and_stage3(self) -> None:
        with TemporaryDirectory() as tmp:
            rules = Path(tmp) / "custom.md"
            rules.write_text("CUSTOM_RULE_SENTINEL_42", encoding="utf-8")
            provider = _RecordingProvider(
                [
                    json.dumps({"stats_checks": [], "search_queries": [], "draft_findings": []}),
                    json.dumps({"markdown": "## 通用科学性审校意见", "comments": [], "limitations": []}),
                ]
            )
            agent = GeneralScientificReviewAgent(doc_type="academic_paper", custom_rules_path=rules)
            result = agent.review(provider, blocks=[{"id": "P001", "text": "本文讨论一个测试示例。"}])
            self.assertEqual(result["meta"]["rules_source"], "custom_file")
            self.assertIn("CUSTOM_RULE_SENTINEL_42", provider.calls[0][0]["content"])
            self.assertIn("CUSTOM_RULE_SENTINEL_42", provider.calls[1][0]["content"])


class ServerRoutesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        root = Path(self._tmp.name)
        self.server = create_server(
            "127.0.0.1",
            0,
            config_path=root / "providers.json",
            token="secret-tok",
            prompts_path=root / "prompts.json",
            rag_db_path=root / "rag.sqlite3",
        )
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, token: str = "secret-tok") -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-ZhProof-Token": token}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health_exposes_new_capabilities(self) -> None:
        code, data = self._req("GET", "/health")
        self.assertEqual(code, 200)
        self.assertIn("custom_review_rules", data["capabilities"])
        self.assertIn("native_path_picker", data["capabilities"])

    def test_review_config_and_template_endpoints(self) -> None:
        code, tpl = self._req("GET", "/review/rules/template")
        self.assertEqual(code, 200)
        self.assertEqual(tpl["filename"], TEMPLATE_FILENAME)
        self.assertIn("通用审校规则模板", tpl["content"])

        rule_file = Path(self._tmp.name) / "custom.md"
        rule_file.write_text("重点核查样本量说明。", encoding="utf-8")
        code, saved = self._req("POST", "/review/config", {"custom_rules_path": str(rule_file)})
        self.assertEqual(code, 200)
        self.assertEqual(saved["custom_rules"]["source"], "custom_file")
        self.assertTrue(saved["custom_rules"]["found"])

        code, loaded = self._req("GET", "/review/config")
        self.assertEqual(code, 200)
        self.assertEqual(loaded["review"]["custom_rules_path"], str(rule_file))

        code, reset = self._req("POST", "/review/config", {"custom_rules_path": ""})
        self.assertEqual(code, 200)
        self.assertEqual(reset["custom_rules"]["source"], "builtin")

    def test_export_template_explicit_and_picker(self) -> None:
        out_file = Path(self._tmp.name) / "exported"
        code, res = self._req("POST", "/review/rules/export-template", {"output_path": str(out_file)})
        self.assertEqual(code, 200)
        self.assertFalse(res["canceled"])
        saved_path = Path(res["path"])
        self.assertEqual(saved_path.suffix, ".md")
        self.assertTrue(saved_path.is_file())
        self.assertIn("通用审校规则模板", saved_path.read_text(encoding="utf-8"))

        with mock.patch("zhproof.server.pick_path", return_value={"ok": True, "canceled": True, "path": "", "paths": []}):
            code, canceled = self._req("POST", "/review/rules/export-template", {})
            self.assertEqual(code, 200)
            self.assertTrue(canceled["canceled"])

    def test_pick_path_endpoint_mocked_and_validation(self) -> None:
        with mock.patch(
            "zhproof.server.pick_path",
            return_value={"ok": True, "canceled": False, "path": r"C:\a.docx", "paths": [r"C:\a.docx", r"C:\b.pdf"]},
        ) as mocked:
            code, res = self._req("POST", "/system/pick-path", {"mode": "files", "filters": [["Docs", "*.docx"]]})
            self.assertEqual(code, 200)
            self.assertEqual(len(res["paths"]), 2)
            mocked.assert_called_once()

        code, bad = self._req("POST", "/system/pick-path", {"mode": "bogus"})
        self.assertEqual(code, 400)
        self.assertIn("error", bad)


if __name__ == "__main__":
    unittest.main()
