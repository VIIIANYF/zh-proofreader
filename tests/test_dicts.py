from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from zhproof.dictionaries import (
    DEFAULT_DATA_DIR,
    DictionaryStore,
    Entry,
    load_entries_file,
    merge_entries,
    write_entries_file,
)


class EntryIoTests(unittest.TestCase):
    def _entries(self):
        return [
            Entry(text="REA", kind="term", match="word", note="项目名"),
            Entry(
                text="《截止目前》",
                kind="whitelist",
                match="substring",
                rules=("collocation",),
                note="书名",
            ),
        ]

    def test_csv_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "user.csv"
            write_entries_file(path, self._entries())
            entries, warnings = load_entries_file(path)
            self.assertEqual(warnings, [])
            self.assertEqual([(item.text, item.kind, item.match, item.rules) for item in entries], [
                ("REA", "term", "word", ()),
                ("《截止目前》", "whitelist", "substring", ("collocation",)),
            ])

    def test_json_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "user.json"
            write_entries_file(path, self._entries())
            entries, warnings = load_entries_file(path)
            self.assertEqual(warnings, [])
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].text, "REA")

    def test_invalid_regex_entry_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            path.write_text("text,type,match,rules,note\n(,whitelist,regex,,坏正则\n", encoding="utf-8")
            entries, warnings = load_entries_file(path)
            self.assertEqual(entries, [])
            self.assertTrue(any("正则无效" in warning for warning in warnings))

    def test_merge_entries(self):
        base = [Entry(text="REA", kind="term")]
        incoming = [
            Entry(text="REA", kind="term", note="覆盖"),
            Entry(text="WPS", kind="term"),
        ]
        merged, added, updated = merge_entries(base, incoming)
        self.assertEqual((added, updated), (1, 1))
        self.assertEqual(len(merged), 2)
        self.assertEqual(next(item for item in merged if item.text == "REA").note, "覆盖")


class BuiltinDictionaryTests(unittest.TestCase):
    def test_builtin_dictionaries_load(self):
        store = DictionaryStore(load_user=False)
        self.assertGreater(len(store.confusion_pairs), 80)
        self.assertGreater(len(store.pattern_specs), 25)
        self.assertGreaterEqual(len(store.builtin_entries), 10)
        self.assertTrue((DEFAULT_DATA_DIR / "confusion_pairs.csv").is_file())

    def test_builtin_whitelist_is_scoped(self):
        store = DictionaryStore(load_user=False)
        entry = next(item for item in store.builtin_entries if item.text == "的的确确")
        self.assertEqual(entry.rules, ("TYPO_DUPLICATE_CHAR",))


if __name__ == "__main__":
    unittest.main()
