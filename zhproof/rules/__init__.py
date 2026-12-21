"""规则装配：把词库与规则实现组装成可执行的规则列表。"""

from __future__ import annotations

from ..dictionaries import DictionaryStore
from .base import Rule
from .patterns import RegexPatternRules
from .punctuation import PunctuationRules
from .typos import DeComplementRule, DuplicateCharRule, TypoRules
from .user_dict import SensitiveWordRule, UserWrongWordRule


def build_rules(store: DictionaryStore) -> list[Rule]:
    return [
        TypoRules(store.confusion_pairs),
        UserWrongWordRule(store.wrong_entries),
        SensitiveWordRule(store.sensitive_entries),
        DuplicateCharRule(),
        DeComplementRule(),
        RegexPatternRules(store.pattern_specs),
        PunctuationRules(),
    ]
