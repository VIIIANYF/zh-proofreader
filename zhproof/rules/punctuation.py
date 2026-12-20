"""标点符号检查规则。"""

from __future__ import annotations

import re

from ..model import Issue, RuleInfo, make_issue

CJK_PUNCTUATION = "，。；：！？、（）《》【】“”‘’…—～·"

HALFWIDTH_RULES = {
    ",": ("PUNCT_HALF_COMMA", "逗号"),
    ".": ("PUNCT_HALF_PERIOD", "句号"),
    ":": ("PUNCT_HALF_COLON", "冒号"),
    ";": ("PUNCT_HALF_SEMICOLON", "分号"),
    "?": ("PUNCT_HALF_QUESTION", "问号"),
    "!": ("PUNCT_HALF_EXCLAMATION", "感叹号"),
}
HALFWIDTH_FULL = {",": "，", ".": "。", ":": "：", ";": "；", "?": "？", "!": "！"}

_HALF_PAREN_RE = re.compile(r"\(([^()\n]{0,100})\)")
_DUP_PUNCT_RE = re.compile(r"([，；：、！？])\1+")
_DUP_PERIOD_RE = re.compile(r"。{2,}")
_ASCII_ELLIPSIS_RE = re.compile(r"\.{3,}")
_SINGLE_ELLIPSIS_RE = re.compile(r"(?<!…)…(?!…)")
_DASH_RE = re.compile(r"(?<!—)—(?!—)|--")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+(?=[，。；：、！？）】》”’])")
_SPACE_AFTER_OPEN_RE = re.compile(r"(?<=[（【《“‘])[ \t]+")
_ASCII_QUOTE_PAIR_RE = re.compile(r'"([^"\n]{1,120})"')
_FULLWIDTH_LATIN_RE = re.compile(r"[Ａ-Ｚａ-ｚ０-９]+")
_TILDE_RE = re.compile(r"(?<=\d)~(?=\d)")
_BRACKET_PAIRS = (("（", "）"), ("《", "》"), ("【", "】"))

# 参考文献标题与正文中常见的参考文献行（GB/T 7714 / 期刊体例）。
_REFERENCE_HEADING_RE = re.compile(r"^\s*(?:参考文献|References?)\s*[：:]?\s*$", re.I)
_REFERENCE_EXIT_RE = re.compile(r"^\s*(?:附录|致谢|基金项目|作者简介|收稿日期)")
_REFERENCE_TAG_RE = re.compile(
    r"\[(?:EB/OL|J/OL|M/OL|DB/OL|CP/OL|R/OL|J|M|D|C|R|S|P|N|A|G|Z)\]",
    re.I,
)
_REFERENCE_NUMBER_RE = re.compile(r"^\s*(?:\[\d+\]|\d+\.)\s*")
_REFERENCE_YEAR_VOLUME_RE = re.compile(r"(?:19|20)\d{2}\s*[,;:(（]\s*\d+")

# 这些规则在参考文献行中不适用：参考文献要求英文半角符号与半角括号。
_REFERENCE_SKIPPED_RULES = frozenset(
    [rule_id for rule_id, _name in HALFWIDTH_RULES.values()]
    + ["PUNCT_HALF_PAREN", "PUNCT_TILDE"]
)


def _is_cjk(char: str) -> bool:
    if not char:
        return False
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
    )


def _prev_char(text: str, index: int) -> str:
    return text[index - 1] if index > 0 else ""


def _next_char(text: str, index: int) -> str:
    return text[index + 1] if index + 1 < len(text) else ""


def _paragraph_spans(text: str):
    start = 0
    for index, char in enumerate(text):
        if char == "\n":
            yield start, index
            start = index + 1
    yield start, len(text)


def _line_bounds(text: str, index: int) -> tuple[int, int]:
    start = text.rfind("\n", 0, index) + 1
    end = text.find("\n", index)
    if end == -1:
        end = len(text)
    return start, end


def is_reference_heading(line: str) -> bool:
    """判断是否「参考文献 / References」标题行。"""
    return bool(_REFERENCE_HEADING_RE.match(line or ""))


def is_reference_line(line: str) -> bool:
    """判断一行是否为 GB/T 7714 / 期刊体例的参考文献条目。"""
    text = line or ""
    if _REFERENCE_TAG_RE.search(text):
        return True
    return bool(
        _REFERENCE_NUMBER_RE.match(text) and _REFERENCE_YEAR_VOLUME_RE.search(text)
    )


def _reference_line_spans(text: str) -> set[tuple[int, int]]:
    """返回参考文献（标题行、条目行及整段参考文献区）的行区间集合。"""
    spans: set[tuple[int, int]] = set()
    in_ref_section = False
    for start, end in _paragraph_spans(text):
        line = text[start:end]
        if is_reference_heading(line):
            in_ref_section = True
            spans.add((start, end))
            continue
        if _REFERENCE_EXIT_RE.match(line):
            in_ref_section = False
            continue
        if in_ref_section or is_reference_line(line):
            spans.add((start, end))
    return spans


class PunctuationRules:
    infos = (
        RuleInfo("PUNCT_HALF_COMMA", "punctuation", "warning", "中文语境误用半角逗号 ,"),
        RuleInfo("PUNCT_HALF_PERIOD", "punctuation", "warning", "中文语境误用半角句号 ."),
        RuleInfo("PUNCT_HALF_COLON", "punctuation", "warning", "中文语境误用半角冒号 :"),
        RuleInfo("PUNCT_HALF_SEMICOLON", "punctuation", "warning", "中文语境误用半角分号 ;"),
        RuleInfo("PUNCT_HALF_QUESTION", "punctuation", "warning", "中文语境误用半角问号 ?"),
        RuleInfo("PUNCT_HALF_EXCLAMATION", "punctuation", "warning", "中文语境误用半角感叹号 !"),
        RuleInfo("PUNCT_HALF_PAREN", "punctuation", "warning", "中文语境误用半角括号 ()"),
        RuleInfo("PUNCT_DUP", "punctuation", "warning", "连续重复的标点符号"),
        RuleInfo("PUNCT_DUP_PERIOD", "punctuation", "warning", "连续出现两个及以上句号"),
        RuleInfo("PUNCT_ELLIPSIS_ASCII", "punctuation", "warning", "用三个英文句点代替中文省略号"),
        RuleInfo("PUNCT_ELLIPSIS_SINGLE", "punctuation", "hint", "单个「…」建议写作规范的「……」"),
        RuleInfo("PUNCT_DASH", "punctuation", "warning", "破折号长度不规范"),
        RuleInfo("PUNCT_SPACE_BEFORE", "punctuation", "hint", "中文标点前存在多余空格"),
        RuleInfo("PUNCT_SPACE_AFTER", "punctuation", "hint", "中文左括号/左引号后存在多余空格"),
        RuleInfo("PUNCT_ASCII_QUOTE", "punctuation", "warning", "中文语境误用英文直引号"),
        RuleInfo("PUNCT_UNBALANCED_BRACKET", "punctuation", "warning", "括号/书名号不配对"),
        RuleInfo("PUNCT_FULLWIDTH_LATIN", "punctuation", "hint", "全角英文字母/数字"),
        RuleInfo("PUNCT_TILDE", "punctuation", "hint", "范围号建议使用全角「～」"),
    )

    def check(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        issues.extend(self._halfwidth(text))
        issues.extend(self._halfwidth_parens(text))
        issues.extend(self._duplicate_punct(text))
        issues.extend(self._duplicate_period(text))
        issues.extend(self._ascii_ellipsis(text))
        issues.extend(self._single_ellipsis(text))
        issues.extend(self._dash(text))
        issues.extend(self._spaces(text))
        issues.extend(self._ascii_quotes(text))
        issues.extend(self._unbalanced_brackets(text))
        issues.extend(self._fullwidth_latin(text))
        issues.extend(self._tilde(text))
        reference_spans = _reference_line_spans(text)
        if reference_spans:
            issues = [
                issue
                for issue in issues
                if not (
                    issue.rule_id in _REFERENCE_SKIPPED_RULES
                    and _line_bounds(text, issue.start) in reference_spans
                )
            ]
        return issues

    def _halfwidth(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for index, char in enumerate(text):
            rule = HALFWIDTH_RULES.get(char)
            if rule is None:
                continue
            if not _is_cjk(_prev_char(text, index)):
                continue
            if char == ".":
                nxt = _next_char(text, index)
                if nxt and not (
                    _is_cjk(nxt) or nxt.isspace() or nxt in CJK_PUNCTUATION
                ):
                    continue
            rule_id, name = rule
            full = HALFWIDTH_FULL[char]
            issues.append(
                make_issue(
                    rule_id=rule_id,
                    category="punctuation",
                    severity="warning",
                    start=index,
                    end=index + 1,
                    text=text,
                    message=f"中文语境应用全角{name}「{full}」",
                    suggestion=full,
                    replacement=full,
                    rule_name=f"全角{name}",
                )
            )
        return issues

    def _halfwidth_parens(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _HALF_PAREN_RE.finditer(text):
            inner = match.group(1)
            if not inner or not any(_is_cjk(char) for char in inner):
                continue
            prev = _prev_char(text, match.start())
            nxt = _next_char(text, match.end() - 1)
            if not (_is_cjk(prev) or _is_cjk(nxt)):
                continue
            replacement = "（" + inner + "）"
            issues.append(
                make_issue(
                    rule_id="PUNCT_HALF_PAREN",
                    category="punctuation",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文语境应用全角括号「（）」",
                    suggestion=replacement,
                    replacement=replacement,
                    rule_name="全角括号",
                )
            )
        return issues

    def _duplicate_punct(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _DUP_PUNCT_RE.finditer(text):
            char = match.group(1)
            is_emphasis = char in "！？"
            issues.append(
                make_issue(
                    rule_id="PUNCT_DUP",
                    category="punctuation",
                    severity="hint" if is_emphasis else "warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message=f"标点「{char}」连续重复。",
                    suggestion="确认是否需要重复标点" if is_emphasis else f"保留一个「{char}」",
                    replacement=None if is_emphasis else char,
                    rule_name="重复标点",
                )
            )
        return issues

    def _duplicate_period(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _DUP_PERIOD_RE.finditer(text):
            issues.append(
                make_issue(
                    rule_id="PUNCT_DUP_PERIOD",
                    category="punctuation",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message=(
                        "连续出现多个句号：若表示省略，规范省略号应为「……」；"
                        "若为误重复，请删除多余句号。"
                    ),
                    suggestion="……（省略号）或删除多余句号",
                    replacement=None,
                    rule_name="连续句号",
                )
            )
        return issues

    def _ascii_ellipsis(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _ASCII_ELLIPSIS_RE.finditer(text):
            prev = _prev_char(text, match.start())
            nxt = _next_char(text, match.end() - 1)
            if not (_is_cjk(prev) or _is_cjk(nxt)):
                continue
            issues.append(
                make_issue(
                    rule_id="PUNCT_ELLIPSIS_ASCII",
                    category="punctuation",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文省略号应为「……」",
                    suggestion="……",
                    replacement="……",
                    rule_name="省略号",
                    note="英文缩写、代码中的点号请通过白名单或 --disable 豁免。",
                )
            )
        return issues

    def _single_ellipsis(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _SINGLE_ELLIPSIS_RE.finditer(text):
            around = text[max(0, match.start() - 8) : match.end() + 8]
            if not any(_is_cjk(char) for char in around):
                continue
            issues.append(
                make_issue(
                    rule_id="PUNCT_ELLIPSIS_SINGLE",
                    category="punctuation",
                    severity="hint",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文省略号规范写法为「……」（两个三连点）。",
                    suggestion="……",
                    replacement="……",
                    rule_name="省略号",
                )
            )
        return issues

    def _dash(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _DASH_RE.finditer(text):
            token = match.group(0)
            prev = _prev_char(text, match.start())
            nxt = _next_char(text, match.end() - 1)
            if token == "--":
                if not (_is_cjk(prev) and _is_cjk(nxt)):
                    continue
            elif not (_is_cjk(prev) or _is_cjk(nxt)):
                continue
            issues.append(
                make_issue(
                    rule_id="PUNCT_DASH",
                    category="punctuation",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文破折号应为「——」",
                    suggestion="——",
                    replacement="——",
                    rule_name="破折号",
                )
            )
        return issues

    def _spaces(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _SPACE_BEFORE_PUNCT_RE.finditer(text):
            issues.append(
                make_issue(
                    rule_id="PUNCT_SPACE_BEFORE",
                    category="punctuation",
                    severity="hint",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文标点前不应有空格",
                    suggestion="删除空格",
                    replacement="",
                    rule_name="标点前空格",
                )
            )
        for match in _SPACE_AFTER_OPEN_RE.finditer(text):
            issues.append(
                make_issue(
                    rule_id="PUNCT_SPACE_AFTER",
                    category="punctuation",
                    severity="hint",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文左括号/引号后不应有空格",
                    suggestion="删除空格",
                    replacement="",
                    rule_name="括号后空格",
                )
            )
        return issues

    def _ascii_quotes(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _ASCII_QUOTE_PAIR_RE.finditer(text):
            inner = match.group(1)
            if not any(_is_cjk(char) for char in inner):
                continue
            prev = _prev_char(text, match.start())
            if prev and not (
                _is_cjk(prev) or prev in CJK_PUNCTUATION or prev.isspace()
            ):
                continue
            replacement = "“" + inner + "”"
            issues.append(
                make_issue(
                    rule_id="PUNCT_ASCII_QUOTE",
                    category="punctuation",
                    severity="warning",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文语境应用弯引号「“”」",
                    suggestion=replacement,
                    replacement=replacement,
                    rule_name="中文引号",
                    note="技术文档中的代码片段可加入白名单或禁用本规则。",
                )
            )
        return issues

    def _unbalanced_brackets(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for paragraph_start, paragraph_end in _paragraph_spans(text):
            for open_char, close_char in _BRACKET_PAIRS:
                stack: list[int] = []
                for index in range(paragraph_start, paragraph_end):
                    char = text[index]
                    if char == open_char:
                        stack.append(index)
                    elif char == close_char:
                        if stack:
                            stack.pop()
                        else:
                            issues.append(
                                make_issue(
                                    rule_id="PUNCT_UNBALANCED_BRACKET",
                                    category="punctuation",
                                    severity="warning",
                                    start=index,
                                    end=index + 1,
                                    text=text,
                                    message=(
                                        f"出现右括号「{close_char}」，"
                                        f"但前面没有匹配的左括号「{open_char}」。"
                                    ),
                                    suggestion="补充左括号或删除右括号",
                                    replacement=None,
                                    rule_name="括号配对",
                                )
                            )
                for index in stack:
                    issues.append(
                        make_issue(
                            rule_id="PUNCT_UNBALANCED_BRACKET",
                            category="punctuation",
                            severity="warning",
                            start=index,
                            end=index + 1,
                            text=text,
                            message=f"左括号「{open_char}」未闭合。",
                            suggestion="补充右括号或删除左括号",
                            replacement=None,
                            rule_name="括号配对",
                        )
                    )
        return issues

    def _fullwidth_latin(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _FULLWIDTH_LATIN_RE.finditer(text):
            issues.append(
                make_issue(
                    rule_id="PUNCT_FULLWIDTH_LATIN",
                    category="punctuation",
                    severity="hint",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="检测到全角英文字母或数字，确认是否需要改为半角。",
                    suggestion="改为半角字母/数字",
                    replacement=None,
                    rule_name="全角英数",
                )
            )
        return issues

    def _tilde(self, text: str) -> list[Issue]:
        issues: list[Issue] = []
        for match in _TILDE_RE.finditer(text):
            line_start, line_end = _line_bounds(text, match.start())
            line = text[line_start:line_end]
            if not any(_is_cjk(char) for char in line):
                continue
            issues.append(
                make_issue(
                    rule_id="PUNCT_TILDE",
                    category="punctuation",
                    severity="hint",
                    start=match.start(),
                    end=match.end(),
                    text=text,
                    message="中文数值范围应用全角「～」",
                    suggestion="～",
                    replacement="～",
                    rule_name="范围号",
                )
            )
        return issues
