from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO = PROJECT_ROOT / "examples" / "demo.txt"
USER_EXAMPLE = PROJECT_ROOT / "examples" / "user_dict.example.json"
TERMS_EXAMPLE = PROJECT_ROOT / "examples" / "terms.example.csv"


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = os.environ.copy()
        cls.env["PYTHONUTF8"] = "1"

    def run_cli(self, *args, **kwargs):
        return subprocess.run(
            [sys.executable, "-m", "zhproof", *map(str, args)],
            cwd=PROJECT_ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            **kwargs,
        )

    def test_check_json_report(self):
        result = self.run_cli("check", DEMO, "--no-user-dict", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["tool"]["name"], "zhproof")
        self.assertGreater(report["stats"]["total"], 20)
        self.assertTrue(any(issue["rule_id"] == "TYPO_WORD" for issue in report["issues"]))
        for issue in report["issues"]:
            self.assertGreaterEqual(issue["line"], 1)
            self.assertGreaterEqual(issue["column"], 1)
            self.assertIn("context", issue)

    def test_custom_dictionary_suppresses_false_positives(self):
        base_result = self.run_cli("check", DEMO, "--no-user-dict", "--format", "json")
        scoped_result = self.run_cli(
            "check", DEMO, "--no-user-dict", "--dict", USER_EXAMPLE, "--format", "json"
        )
        self.assertEqual(base_result.returncode, 0, base_result.stderr)
        self.assertEqual(scoped_result.returncode, 0, scoped_result.stderr)
        base = json.loads(base_result.stdout)
        scoped = json.loads(scoped_result.stdout)

        def count(report, rule_id, excerpt=None):
            items = [issue for issue in report["issues"] if issue["rule_id"] == rule_id]
            if excerpt is not None:
                items = [issue for issue in items if issue["excerpt"] == excerpt]
            return len(items)

        # 「既使率」被术语豁免，「既使工作」仍会报错
        self.assertEqual(count(base, "TYPO_WORD", "既使"), 2)
        self.assertEqual(count(scoped, "TYPO_WORD", "既使"), 1)
        # 书名《截止目前》被词库豁免，正文中的两处「截止目前」仍会报错
        self.assertEqual(count(base, "COLLOCATION_JIEZHI"), 3)
        self.assertEqual(count(scoped, "COLLOCATION_JIEZHI"), 2)

    def test_fix_writes_new_file_and_keeps_original(self):
        original = DEMO.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "fixed.txt"
            result = self.run_cli("check", DEMO, "--no-user-dict", "--fix", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            fixed = output.read_text(encoding="utf-8")
            self.assertIn("即使工作", fixed)
            self.assertIn("即使率", fixed)
            self.assertNotIn("既使工作", fixed)
            self.assertEqual(DEMO.read_text(encoding="utf-8"), original)

            same = self.run_cli("check", DEMO, "--no-user-dict", "--fix", DEMO)
            self.assertEqual(same.returncode, 2)

    def test_fail_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / "clean.txt"
            clean.write_text("今天天气很好，我们一起去公园散步。", encoding="utf-8")
            self.assertEqual(self.run_cli("check", clean, "--no-user-dict", "--fail-on", "error").returncode, 0)
            self.assertEqual(self.run_cli("check", DEMO, "--no-user-dict", "--fail-on", "error").returncode, 1)

    def test_dict_maintenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_dict = Path(tmp) / "user_dict.json"
            result = self.run_cli(
                "dict",
                "add",
                "--word",
                "REA",
                "--kind",
                "term",
                "--match",
                "word",
                "--note",
                "项目名",
                "--user-dict",
                user_dict,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(user_dict.is_file())

            listed = self.run_cli("dict", "list", "--user-dict", user_dict, "--format", "json")
            payload = json.loads(listed.stdout)
            self.assertEqual(len(payload["entries"]), 1)
            self.assertEqual(payload["entries"][0]["text"], "REA")

            imported = self.run_cli("dict", "import", TERMS_EXAMPLE, "--user-dict", user_dict)
            self.assertEqual(imported.returncode, 0, imported.stderr)
            listed = self.run_cli("dict", "list", "--user-dict", user_dict, "--format", "json")
            self.assertEqual(len(json.loads(listed.stdout)["entries"]), 5)

            exported = Path(tmp) / "export.csv"
            result = self.run_cli("dict", "export", exported, "--user-dict", user_dict)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(exported.is_file())
            self.assertIn("REA", exported.read_text(encoding="utf-8-sig"))

            removed = self.run_cli("dict", "remove", "--word", "REA", "--user-dict", user_dict)
            self.assertEqual(removed.returncode, 0, removed.stderr)
            listed = self.run_cli("dict", "list", "--user-dict", user_dict, "--format", "json")
            self.assertEqual(len(json.loads(listed.stdout)["entries"]), 4)


if __name__ == "__main__":
    unittest.main()
