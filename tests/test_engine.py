from __future__ import annotations

import unittest

from zhproof.dictionaries import DictionaryStore, Entry
from zhproof.engine import ProofreadEngine
from zhproof.fixer import apply_fixes
from zhproof.report import build_stats, context_snippet, line_col


def make_engine(entries=(), disabled=(), min_severity="hint"):
    store = DictionaryStore(load_user=False)
    if entries:
        store.user_entries.extend(entries)
    return ProofreadEngine(store, disabled=disabled, min_severity=min_severity)


def rule_ids(issues):
    return [issue.rule_id for issue in issues]


class PunctuationTests(unittest.TestCase):
    def test_halfwidth_punctuation_in_chinese_context(self):
        issues = make_engine().check("你好,世界.再见?")
        ids = rule_ids(issues)
        self.assertIn("PUNCT_HALF_COMMA", ids)
        self.assertIn("PUNCT_HALF_PERIOD", ids)
        self.assertIn("PUNCT_HALF_QUESTION", ids)
        issue = next(item for item in issues if item.rule_id == "PUNCT_HALF_PERIOD")
        self.assertEqual(issue.replacement, "。")

    def test_numeric_time_and_url_contexts_not_flagged(self):
        text = "共1,000元，时间10:30，网址http://a.com。"
        issues = make_engine().check(text)
        self.assertFalse(any(item.rule_id.startswith("PUNCT_HALF") for item in issues))

    def test_parens_ellipsis_dash_quotes(self):
        engine = make_engine()
        self.assertIn("PUNCT_HALF_PAREN", rule_ids(engine.check("我们(包括我)都同意。")))
        self.assertIn("PUNCT_ELLIPSIS_ASCII", rule_ids(engine.check("请稍等...马上回来。")))
        self.assertIn("PUNCT_DASH", rule_ids(engine.check("注意--这里。")))
        self.assertIn("PUNCT_ASCII_QUOTE", rule_ids(engine.check('他说"你好"，然后离开了。')))
        self.assertIn("PUNCT_TILDE", rule_ids(engine.check("范围3~5个工作日。")))

    def test_duplicate_and_unbalanced(self):
        engine = make_engine()
        self.assertIn("PUNCT_DUP_PERIOD", rule_ids(engine.check("他走了。。然后回来。")))
        self.assertIn("PUNCT_DUP", rule_ids(engine.check("他走了，，然后回来。")))
        self.assertIn("PUNCT_UNBALANCED_BRACKET", rule_ids(engine.check("这里有一个（没有闭合的括号。")))


class TypoTests(unittest.TestCase):
    def test_confusion_pair(self):
        issues = make_engine().check("既使这样，我们也不能按耐不住。")
        typo = [item for item in issues if item.rule_id == "TYPO_WORD"]
        self.assertEqual({item.excerpt for item in typo}, {"既使", "按耐不住"})
        first = next(item for item in typo if item.excerpt == "既使")
        self.assertEqual(first.replacement, "即使")

    def test_duplicate_char_and_builtin_whitelist(self):
        engine = make_engine()
        self.assertTrue(any(item.rule_id == "TYPO_DUPLICATE_CHAR" for item in engine.check("我我们在修改文档。")))
        self.assertFalse(any(item.rule_id == "TYPO_DUPLICATE_CHAR" for item in engine.check("的的确确需要处理。")))
        self.assertFalse(any(item.rule_id == "TYPO_DUPLICATE_CHAR" for item in engine.check("实实在在的成果最重要。")))

    def test_de_complement(self):
        engine = make_engine()
        self.assertTrue(any(item.rule_id == "TYPO_DE_COMPLEMENT" for item in engine.check("他跑的快。")))
        self.assertFalse(any(item.rule_id == "TYPO_DE_COMPLEMENT" for item in engine.check("他说的好办法。")))


class PatternTests(unittest.TestCase):
    def test_collocation_redundancy_logic(self):
        issues = make_engine().check("截止目前，大约30人左右，成本减少了3倍。")
        ids = rule_ids(issues)
        self.assertIn("COLLOCATION_JIEZHI", ids)
        self.assertIn("REDUNDANT_YUE", ids)
        self.assertIn("LOGIC_JIANSHAN", ids)

    def test_legitimate_phrases_not_flagged(self):
        issues = make_engine().check("以经验为基础，以经济为中心，以经典为准。")
        self.assertFalse(any(item.rule_id in {"TYPO_WORD", "TYPO_YIJING"} for item in issues))

    def test_collocation_guards(self):
        text = (
            "截止日期为下周五，登陆火星仍是科幻话题，请及时反映问题，"
            "并注意过渡时期与过度消费。"
        )
        ids = rule_ids(make_engine().check(text))
        guarded = {
            "COLLOCATION_JIEZHI",
            "COLLOCATION_DENGLU",
            "COLLOCATION_FANYING",
            "COLLOCATION_GUODU",
            "COLLOCATION_GUODU2",
        }
        self.assertFalse(any(rule_id in guarded for rule_id in ids))
        # 正确写法「渡过难关」不报，「度过难关」才提示
        self.assertFalse(
            any(item.rule_id == "COLLOCATION_DUGUO" for item in make_engine().check("我们渡过了难关。"))
        )
        self.assertTrue(
            any(item.rule_id == "COLLOCATION_DUGUO" for item in make_engine().check("我们度过了难关。"))
        )

    def test_grammar_pattern(self):
        self.assertIn("GRAMMAR_WUSHI", rule_ids(make_engine().check("他无时无刻都在关注进展。")))


class WhitelistTests(unittest.TestCase):
    def test_whitelist_suppresses_only_matching_span(self):
        entry = Entry(text="《截止目前》", kind="whitelist", match="substring", rules=("collocation",))
        text = "《截止目前》和截止目前。"
        issues = make_engine([entry]).check(text)
        matches = [item for item in issues if item.rule_id == "COLLOCATION_JIEZHI"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].start, text.rindex("截止"))

    def test_whitelist_scope_limits_rule_categories(self):
        unscoped = Entry(text="既使", kind="whitelist", match="substring", rules=("punctuation",))
        self.assertTrue(any(item.rule_id == "TYPO_WORD" for item in make_engine([unscoped]).check("既使")))

        scoped = Entry(text="既使", kind="whitelist", match="substring", rules=("TYPO_WORD",))
        self.assertFalse(any(item.rule_id == "TYPO_WORD" for item in make_engine([scoped]).check("既使")))

    def test_word_match_respects_ascii_boundaries(self):
        from zhproof.protection import ProtectionIndex

        index = ProtectionIndex([Entry(text="AI", kind="term", match="word")])
        hits = index.scan("OpenAI 与 AI 工具")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].start, 9)


class FilterTests(unittest.TestCase):
    def test_disable_rule_or_category(self):
        self.assertFalse(
            any(item.rule_id == "TYPO_WORD" for item in make_engine(disabled=["TYPO_WORD"]).check("既使"))
        )
        self.assertEqual(make_engine(disabled=["typo"]).check("既使"), [])

    def test_min_severity(self):
        engine = make_engine(min_severity="error")
        self.assertEqual(engine.check("范围3~5个工作日。"), [])
        self.assertTrue(make_engine().check("范围3~5个工作日。"))


class FixerAndReportTests(unittest.TestCase):
    def test_fixer_applies_only_non_overlapping_fixes(self):
        text = "既使你好,世界。"
        issues = make_engine().check(text)
        fixed, applied = apply_fixes(text, issues)
        self.assertEqual(fixed, "即使你好，世界。")
        self.assertEqual(len(applied), 2)

    def test_clean_text_has_no_issues(self):
        text = "今天天气很好，我们一起去公园散步。春天来了，公园里的花开了。"
        self.assertEqual(make_engine().check(text), [])

    def test_line_col_and_stats(self):
        text = "第一行\n第二行：既使"
        self.assertEqual(line_col(text, text.index("既使")), (2, 5))
        issues = make_engine().check(text)
        stats = build_stats(issues)
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["error"], 1)
        snippet = context_snippet(text, issues[0])
        self.assertIn("【既使】", snippet)


if __name__ == "__main__":
    unittest.main()
