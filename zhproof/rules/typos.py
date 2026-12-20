"""错别字规则：词表匹配、连续重复单字、动词 + 的 + 补语。"""

from __future__ import annotations

import re
from typing import Sequence

from ..dictionaries import ConfusionPair
from ..model import Issue, RuleInfo, make_issue

# 这些虚词/代词连续重复出现时，几乎都是多打；成语中的合法重复由内置白名单豁免。
_DUP_CHAR_SET = "的了是在和与或及就也都又很但而被给从向于为之其则却才更不没我你他她它"
_DUP_CHAR_RE = re.compile(f"([{_DUP_CHAR_SET}])\\1+")

_VERBS = (
    "跑", "走", "做", "写", "说", "干", "学", "睡", "吃", "喝", "看", "听", "讲", "谈",
    "笑", "哭", "长", "活", "过", "用", "办", "弄", "搞", "买", "卖", "找", "等", "坐",
    "站", "躺", "爬", "追", "藏", "变", "涨", "跌", "降", "升", "改", "建", "造", "修",
    "擦", "洗", "扫", "摆", "放", "挂", "贴", "跳", "画", "读", "算", "打", "想", "玩",
    "飞", "游", "唱", "喊", "叫", "问", "答", "教", "练", "考", "记", "背", "抄", "带",
    "穿", "戴", "来", "去", "写", "讲",
)

_COMPLEMENTS = (
    "非常出色", "非常漂亮", "非常快", "非常慢", "非常好", "十分好", "十分快",
    "很快", "很慢", "很好", "很坏", "很漂亮", "干干净净", "整整齐齐", "清清楚楚",
    "明明白白", "漂漂亮亮", "高高兴兴", "认认真真", "仔仔细细", "快快乐乐",
    "舒舒服服", "稳稳当当", "妥妥当当", "结结实实", "实实在在", "不错",
    "清楚", "明白", "漂亮", "干净", "认真", "仔细", "工整", "正确", "精彩",
    "对", "错", "准", "快", "慢", "好", "坏", "早", "晚", "多", "少", "远", "近", "高", "低",
)

_COMPLEMENT_ALTERNATION = "|".join(
    re.escape(item) for item in sorted(_COMPLEMENTS, key=len, reverse=True)
)
_DE_COMPLEMENT_RE = re.compile(
    r"(?P<verb>" + "|".join(re.escape(verb) for verb in _VERBS) + r")"
    r"(?P<de>的)"
    r"(?P<comp>" + _COMPLEMENT_ALTERNATION + r")"
    r"(?=[，。！？；：、\s]|$)"
)


class TypoRules:
    """基于词表的错别字检测。"""

    infos = (
        RuleInfo(
            rule_id="TYPO_WORD",
            category="typo",
            severity="error",
            description="常见错别字/音近形近误写（confusion_pairs.csv 词表匹配）",
        ),
    )

    def __init__(self, pairs: Sequence[ConfusionPair]) -> None:
        self._pairs = tuple(pairs)

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for pair in self._pairs:
            start = text.find(pair.wrong)
            while start != -1:
                issues.append(
                    make_issue(
                        rule_id="TYPO_WORD",
                        category="typo",
                        severity=pair.severity,
                        start=start,
                        end=start + len(pair.wrong),
                        text=text,
                        message=f"疑似错别字：「{pair.wrong}」应为「{pair.right}」",
                        suggestion=pair.right,
                        replacement=pair.right,
                        rule_name="错别字词表",
                        note=pair.note,
                    )
                )
                start = text.find(pair.wrong, start + 1)
        return issues


class DuplicateCharRule:
    """连续重复单字检测。"""

    infos = (
        RuleInfo(
            rule_id="TYPO_DUPLICATE_CHAR",
            category="typo",
            severity="warning",
            description="连续重复的单字（疑似多打；成语等合法重复由白名单豁免）",
        ),
    )

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _DUP_CHAR_RE.finditer(text):
            char = match.group(1)
            issues.append(
                make_issue(
                    rule_id="TYPO_DUPLICATE_CHAR",
                    category="typo",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message=f"连续出现多个「{char}」，疑似多打。",
                    suggestion=f"删除多余的「{char}」",
                    replacement=char,
                    rule_name="连续重复字",
                    note="若为特殊用法（如成语中的合法重复），请加入白名单。",
                )
            )
        return issues


class DeComplementRule:
    """启发式检测「动词 + 的 + 补语」，提示改为「得」。"""

    infos = (
        RuleInfo(
            rule_id="TYPO_DE_COMPLEMENT",
            category="typo",
            severity="warning",
            description="动词后的补语一般用「得」，如「跑得快」；启发式规则，可能需人工确认",
        ),
    )

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _DE_COMPLEMENT_RE.finditer(text):
            start = match.start("de")
            end = match.end("de")
            issues.append(
                make_issue(
                    rule_id="TYPO_DE_COMPLEMENT",
                    category="typo",
                    severity="warning",
                    start=start,
                    end=end,
                    text=text,
                    message=(
                        f"「{match.group('verb')}的{match.group('comp')}」中的「的」"
                        "可能应为「得」（动词后接补语）。"
                    ),
                    suggestion="得",
                    replacement="得",
                    rule_name="的/得（补语）",
                    note="启发式判断；固定表述、引用或特殊用法请人工确认或加入白名单。",
                )
            )
        return issues
