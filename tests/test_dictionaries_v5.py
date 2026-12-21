"""Tests for 5-category dictionary management, engine rules, prompt injection, and HTTP API."""

from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zhproof.ai.pipeline import ProofreadPipeline
from zhproof.ai.prompts import _entry_lines
from zhproof.ai.types import Block
from zhproof.dictionaries import (
    DICT_KINDS,
    DictionaryStore,
    Entry,
    load_entries_file,
    write_entries_file,
)
from zhproof.engine import ProofreadEngine
from zhproof.protection import ProtectionIndex
from zhproof.server import create_server


class _EchoProvider:
    id = "echo"

    def __init__(self, output_map: dict[int, str] | None = None) -> None:
        self.output_map = output_map or {}
        self.last_messages: list[dict[str, str]] = []

    def complete(self, messages, **_kwargs) -> str:
        self.last_messages = list(messages)
        if not self.output_map:
            return "<p0>原文保持</p0>"
        return "\n".join(f"<p{idx}>{text}</p{idx}>" for idx, text in self.output_map.items())


class DictionaryModelAndRulesTests(unittest.TestCase):
    def _sample_entries(self) -> list[Entry]:
        return [
            Entry(text="白皮书", kind="whitelist", note="正词保护"),
            Entry(text="既使", kind="wrong", replacement="即使", note="错别字"),
            Entry(text="绝对领先", kind="sensitive", replacement="处于领先地位", note="禁用绝对化词"),
            Entry(text="RAG", kind="term", match="word", note="检索增强生成"),
            Entry(text="张明", kind="person_title", title="总编辑", note="人名职务"),
        ]

    def test_five_category_json_csv_txt_roundtrip(self) -> None:
        entries = self._sample_entries()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # JSON
            jpath = root / "dict.json"
            write_entries_file(jpath, entries, fmt="json")
            j_loaded, j_warn = load_entries_file(jpath)
            self.assertEqual(j_warn, [])
            self.assertEqual({e.kind for e in j_loaded}, set(DICT_KINDS))
            self.assertEqual(next(e for e in j_loaded if e.kind == "wrong").replacement, "即使")
            self.assertEqual(next(e for e in j_loaded if e.kind == "person_title").title, "总编辑")

            # CSV
            cpath = root / "dict.csv"
            write_entries_file(cpath, entries, fmt="csv")
            c_loaded, c_warn = load_entries_file(cpath)
            self.assertEqual(c_warn, [])
            self.assertEqual(len(c_loaded), 5)
            self.assertEqual(next(e for e in c_loaded if e.kind == "sensitive").replacement, "处于领先地位")

            # TXT per kind
            t_wrong = root / "wrong.txt"
            write_entries_file(t_wrong, [e for e in entries if e.kind == "wrong"], fmt="txt")
            loaded_wrong, _ = load_entries_file(t_wrong, default_kind="wrong")
            self.assertEqual(loaded_wrong[0].text, "既使")
            self.assertEqual(loaded_wrong[0].replacement, "即使")

            t_person = root / "person.txt"
            write_entries_file(t_person, [e for e in entries if e.kind == "person_title"], fmt="txt")
            loaded_person, _ = load_entries_file(t_person, default_kind="person_title")
            self.assertEqual(loaded_person[0].text, "张明")
            self.assertEqual(loaded_person[0].title, "总编辑")

    def test_protection_index_excludes_wrong_and_sensitive(self) -> None:
        idx = ProtectionIndex(self._sample_entries())
        hits = idx.scan("白皮书提到既使绝对领先也由张明审定RAG。")
        hit_kinds = {h.entry.kind for h in hits}
        self.assertEqual(hit_kinds, {"whitelist", "term", "person_title"})

    def test_engine_flags_user_wrong_and_sensitive_words(self) -> None:
        with TemporaryDirectory() as tmp:
            user_file = Path(tmp) / "user_dict.json"
            write_entries_file(
                user_file,
                [
                    Entry(text="测试错词X", kind="wrong", replacement="测试正词Y"),
                    Entry(text="敏感表述Z", kind="sensitive", replacement="规范表述W"),
                ],
                fmt="json",
            )
            store = DictionaryStore(user_file=user_file, load_user=True)
            engine = ProofreadEngine(store)
            issues = engine.check("这里有测试错词X和敏感表述Z。")
            by_rule = {issue.rule_id: issue for issue in issues}
            self.assertIn("USER_WRONG_WORD", by_rule)
            self.assertEqual(by_rule["USER_WRONG_WORD"].replacement, "测试正词Y")
            self.assertIn("USER_SENSITIVE_WORD", by_rule)
            self.assertEqual(by_rule["USER_SENSITIVE_WORD"].replacement, "规范表述W")

    def test_prompts_format_all_five_categories(self) -> None:
        text = _entry_lines(self._sample_entries())
        self.assertIn("正词（保持原样）：白皮书", text)
        self.assertIn("错词（必须修正）：「既使」→「即使」", text)
        self.assertIn("敏感词（须提示或替换）：「绝对领先」→ 建议替换为「处于领先地位」", text)
        self.assertIn("术语（保持统一）：RAG", text)
        self.assertIn("姓名职务（姓名勿误改，核对职务一致）：张明 — 总编辑", text)

    def test_pipeline_uses_isolated_user_dict_and_protects_whitelist(self) -> None:
        with TemporaryDirectory() as tmp:
            user_file = Path(tmp) / "user_dict.json"
            write_entries_file(
                user_file,
                [
                    Entry(text="专有词甲", kind="whitelist"),
                    Entry(text="错写乙", kind="wrong", replacement="正写丙"),
                ],
                fmt="json",
            )
            pipeline = ProofreadPipeline(user_dict_path=user_file)
            provider = _EchoProvider({0: "这是专有词新和错写乙。"})
            res = pipeline.check([Block(index=0, text="这是专有词甲和错写乙。")], provider)
            # AI change overlapping whitelist entry 专有词甲 must be suppressed.
            ai_items = [item for item in res["items"] if item["source"] == "ai"]
            self.assertEqual(ai_items, [])
            # Custom wrong word rule must fire.
            rule_items = [item for item in res["items"] if item["rule_id"] == "USER_WRONG_WORD"]
            self.assertEqual(len(rule_items), 1)
            self.assertEqual(rule_items[0]["revised"], "正写丙")
            prompt_text = provider.last_messages[1]["content"]
            self.assertIn("专有词甲", prompt_text)
            self.assertIn("错写乙", prompt_text)


class DictionaryServerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        root = Path(self._tmp.name)
        self.server = create_server(
            "127.0.0.1",
            0,
            config_path=root / "providers.json",
            token="dict-tok",
            prompts_path=root / "prompts.json",
            rag_db_path=root / "rag.sqlite3",
            user_dict_path=root / "user_dict.json",
        )
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-ZhProof-Token": "dict-tok"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health_exposes_dictionaries_capability(self) -> None:
        code, data = self._req("GET", "/health")
        self.assertEqual(code, 200)
        self.assertIn("dictionaries", data["capabilities"])

    def test_crud_toggle_import_export_flow(self) -> None:
        # Save wrong word & validate missing replacement
        code, bad = self._req("POST", "/dictionaries/save", {"text": "错词A", "type": "wrong"})
        self.assertEqual(code, 400)
        self.assertIn("正词", bad["error"])

        code, saved = self._req(
            "POST",
            "/dictionaries/save",
            {"text": "错词A", "type": "wrong", "replacement": "正词A", "note": "测试"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(saved["counts"]["wrong"], 1)

        # Edit/rename entry
        code, edited = self._req(
            "POST",
            "/dictionaries/save",
            {
                "old_text": "错词A",
                "old_kind": "wrong",
                "old_match": "substring",
                "text": "错词B",
                "type": "wrong",
                "replacement": "正词B",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(edited["counts"]["wrong"], 1)
        self.assertEqual(edited["entries"][0]["text"], "错词B")

        # Toggle disabled -> enabled
        code, toggled = self._req(
            "POST",
            "/dictionaries/toggle",
            {"text": "错词B", "type": "wrong", "match": "substring", "enabled": False},
        )
        self.assertEqual(code, 200)
        self.assertFalse(toggled["entries"][0]["enabled"])

        # Bulk paste import (person_title)
        code, imported = self._req(
            "POST",
            "/dictionaries/import",
            {"kind": "person_title", "text": "# 注释\n王明\t主任\n李华：研究员\n"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(imported["added"], 2)
        self.assertEqual(imported["counts"]["person_title"], 2)

        # Filter GET /dictionaries?kind=person_title&q=李
        code, filtered = self._req("GET", "/dictionaries?kind=person_title&q=%E6%9D%8E")
        self.assertEqual(code, 200)
        self.assertEqual(len(filtered["entries"]), 1)
        self.assertEqual(filtered["entries"][0]["text"], "李华")

        # Export CSV
        out_csv = Path(self._tmp.name) / "export.csv"
        code, exported = self._req(
            "POST",
            "/dictionaries/export",
            {"kind": "all", "format": "csv", "output_path": str(out_csv)},
        )
        self.assertEqual(code, 200)
        self.assertEqual(exported["count"], 3)
        self.assertTrue(out_csv.is_file())

        # Export picker cancel
        with mock.patch("zhproof.server.pick_path", return_value={"ok": True, "canceled": True, "path": "", "paths": []}):
            code, canceled = self._req("POST", "/dictionaries/export", {"kind": "wrong", "format": "csv"})
            self.assertEqual(code, 200)
            self.assertTrue(canceled["canceled"])

        # Delete entry
        code, deleted = self._req(
            "POST",
            "/dictionaries/delete",
            {"items": [{"text": "错词B", "type": "wrong"}]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(deleted["deleted"], 1)
        self.assertEqual(deleted["counts"]["wrong"], 0)


if __name__ == "__main__":
    unittest.main()
