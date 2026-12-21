"""词库加载与维护：错别字词表、正则规则、用户白名单/术语表。"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .model import CATEGORY_ALIASES, normalize_category, normalize_severity
from .textio import decode_bytes

DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"
if getattr(sys, "frozen", False):
    _meipass = getattr(sys, "_MEIPASS", None)
    if _meipass:
        _frozen_data_dir = Path(_meipass) / "zhproof" / "data"
        if _frozen_data_dir.is_dir():
            DEFAULT_DATA_DIR = _frozen_data_dir
DEFAULT_USER_DICT = Path.home() / ".zhproof" / "user_dict.json"

DICT_KINDS = ("whitelist", "wrong", "sensitive", "term", "person_title")
PROTECTION_KINDS = frozenset({"whitelist", "term", "person_title"})

KIND_META: tuple[dict[str, str], ...] = (
    {
        "id": "whitelist",
        "label": "正词",
        "description": "保护正确写法，避免规则引擎和 AI 误改（白名单）。",
    },
    {
        "id": "wrong",
        "label": "错词",
        "description": "维护常见错写及对应正词，命中后自动提示并支持一键替换。",
    },
    {
        "id": "sensitive",
        "label": "敏感词",
        "description": "标记需谨慎核对或禁用的表述，可选填建议替换词。",
    },
    {
        "id": "term",
        "label": "术语",
        "description": "保护专业术语和固定译法，校对时保持全文一致。",
    },
    {
        "id": "person_title",
        "label": "姓名职务",
        "description": "保护人名不被误改，并提示 AI 核对姓名与规范职务一致。",
    },
)

KIND_ALIASES = {
    "whitelist": "whitelist",
    "white": "whitelist",
    "correct": "whitelist",
    "正词": "whitelist",
    "白名单": "whitelist",
    "忽略": "whitelist",
    "ignore": "whitelist",
    "wrong": "wrong",
    "typo": "wrong",
    "mistake": "wrong",
    "error_word": "wrong",
    "错词": "wrong",
    "错别字": "wrong",
    "sensitive": "sensitive",
    "forbidden": "sensitive",
    "ban": "sensitive",
    "banned": "sensitive",
    "敏感词": "sensitive",
    "禁用词": "sensitive",
    "违禁词": "sensitive",
    "term": "term",
    "terminology": "term",
    "术语": "term",
    "专业术语": "term",
    "专业词": "term",
    "词表": "term",
    "person_title": "person_title",
    "person": "person_title",
    "name_title": "person_title",
    "title": "person_title",
    "姓名职务": "person_title",
    "人名职务": "person_title",
    "姓名": "person_title",
}

MATCH_ALIASES = {
    "substring": "substring",
    "sub": "substring",
    "contains": "substring",
    "包含": "substring",
    "子串": "substring",
    "word": "word",
    "wordboundary": "word",
    "word_boundary": "word",
    "单词": "word",
    "词边界": "word",
    "regex": "regex",
    "regexp": "regex",
    "正则": "regex",
    "正则表达式": "regex",
}

TRUE_VALUES = {"1", "true", "yes", "y", "on", "是", "启用", "开"}
FALSE_VALUES = {"0", "false", "no", "n", "off", "否", "禁用", "关"}

HEADER_ALIASES = {
    "text": "text",
    "word": "text",
    "term": "text",
    "phrase": "text",
    "wrong": "text",
    "name": "text",
    "词": "text",
    "词条": "text",
    "词语": "text",
    "文本": "text",
    "错词": "text",
    "敏感词": "text",
    "姓名": "text",
    "type": "kind",
    "kind": "kind",
    "类型": "kind",
    "replacement": "replacement",
    "right": "replacement",
    "correct": "replacement",
    "suggest": "replacement",
    "正词": "replacement",
    "替换为": "replacement",
    "建议替换为": "replacement",
    "改为": "replacement",
    "title": "title",
    "role": "title",
    "position": "title",
    "职务": "title",
    "头衔": "title",
    "职称": "title",
    "severity": "severity",
    "level": "severity",
    "级别": "severity",
    "严重程度": "severity",
    "match": "match",
    "匹配": "match",
    "匹配方式": "match",
    "rules": "rules",
    "rule": "rules",
    "规则": "rules",
    "规则范围": "rules",
    "note": "note",
    "备注": "note",
    "说明": "note",
    "enabled": "enabled",
    "enable": "enabled",
    "启用": "enabled",
    "状态": "enabled",
}


class DictionaryError(Exception):
    """词库文件解析/写入失败。"""


@dataclass(frozen=True)
class ConfusionPair:
    wrong: str
    right: str
    severity: str = "error"
    note: str = ""


@dataclass(frozen=True)
class PatternRuleSpec:
    rule_id: str
    category: str
    severity: str
    pattern: str
    message: str
    suggestion: str = ""
    replacement: str | None = None
    replacement_template: str | None = None
    fixable: bool = False
    note: str = ""
    description: str = ""


@dataclass(frozen=True)
class Entry:
    """用户词库条目（五类：正词 / 错词 / 敏感词 / 术语 / 姓名职务）。"""

    text: str
    kind: str = "whitelist"
    match: str = "substring"
    rules: tuple[str, ...] = ()
    note: str = ""
    enabled: bool = True
    replacement: str = ""
    title: str = ""
    severity: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "text": self.text,
            "type": self.kind,
            "match": self.match,
            "rules": list(self.rules),
            "note": self.note,
            "enabled": self.enabled,
        }
        if self.replacement:
            payload["replacement"] = self.replacement
        if self.title:
            payload["title"] = self.title
        if self.severity:
            payload["severity"] = self.severity
        return payload


def entry_api_dict(entry: Entry) -> dict[str, Any]:
    """API 输出视图：始终包含统一字段，方便前端渲染。"""
    return {
        "text": entry.text,
        "type": entry.kind,
        "kind": entry.kind,
        "match": entry.match,
        "rules": list(entry.rules),
        "note": entry.note,
        "enabled": entry.enabled,
        "replacement": entry.replacement,
        "title": entry.title,
        "severity": entry.severity,
    }


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return default


def normalize_kind(value: str | None) -> str:
    key = KIND_ALIASES.get(str(value or "whitelist").strip().lower())
    if key is None:
        raise ValueError(f"未知词库条目类型：{value!r}")
    return key


def normalize_match(value: str | None) -> str:
    key = MATCH_ALIASES.get(str(value or "substring").strip().lower())
    if key is None:
        raise ValueError(f"未知匹配方式：{value!r}")
    return key


def normalize_rules(value: Any) -> tuple[str, ...]:
    """把规则范围统一成元组；中文类别名转为内部键，规则 ID 保留原样。"""
    if value is None:
        return ()
    if isinstance(value, str):
        parts: list[str] = re.split(r"[;,，、]", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        parts = [str(value)]
    result: list[str] = []
    for part in parts:
        item = part.strip()
        if not item:
            continue
        key = CATEGORY_ALIASES.get(item.lower())
        result.append(key if key else item)
    # 去重并保持顺序
    return tuple(dict.fromkeys(result))


def _read_text_file(path: Path) -> tuple[str, list[str]]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise DictionaryError(f"无法读取词库文件 {path}：{exc}") from exc
    return decode_bytes(data, source=path.name)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def load_confusion_pairs(path: str | Path) -> tuple[list[ConfusionPair], list[str]]:
    p = Path(path)
    text, warnings = _read_text_file(p)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise DictionaryError(f"{p.name} 不是有效的 CSV（缺少表头）。")
    fieldnames = {(name or "").strip().lower() for name in reader.fieldnames}
    if not {"wrong", "right"} <= fieldnames:
        raise DictionaryError(f"{p.name} 需要 wrong,right 两列表头。")

    pairs: list[ConfusionPair] = []
    seen: set[str] = set()
    for line_no, row in enumerate(reader, start=2):
        normalized = {(key or "").strip().lower(): (value or "").strip() for key, value in row.items()}
        wrong = normalized.get("wrong", "")
        right = normalized.get("right", "")
        where = f"{p.name}:{line_no}"
        if not wrong or not right:
            warnings.append(f"{where} 缺少 wrong/right，已跳过。")
            continue
        if wrong in seen:
            warnings.append(f"{where} 重复的错词「{wrong}」，已跳过。")
            continue
        try:
            severity = normalize_severity(normalized.get("severity") or "error")
        except ValueError:
            severity = "error"
            warnings.append(f"{where} 未知严重级别，按 error 处理。")
        note = normalized.get("note", "")
        seen.add(wrong)
        pairs.append(ConfusionPair(wrong=wrong, right=right, severity=severity, note=note))
    return pairs, warnings


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def load_pattern_specs(path: str | Path) -> tuple[list[PatternRuleSpec], list[str]]:
    p = Path(path)
    text, warnings = _read_text_file(p)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DictionaryError(f"{p.name} JSON 解析失败：{exc}") from exc

    if isinstance(data, dict):
        raw = data.get("patterns", [])
    elif isinstance(data, list):
        raw = data
    else:
        raise DictionaryError(f"{p.name} 根节点应为对象或数组。")
    if not isinstance(raw, list):
        raise DictionaryError(f"{p.name} 的 patterns 字段应为数组。")

    specs: list[PatternRuleSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(raw, start=1):
        where = f"{p.name} 第 {index} 条"
        if not isinstance(item, dict):
            warnings.append(f"{where} 不是对象，已跳过。")
            continue
        rule_id = str(item.get("id") or item.get("rule_id") or "").strip()
        pattern = str(item.get("pattern") or "").strip()
        message = str(item.get("message") or "").strip()
        if not rule_id or not pattern or not message:
            warnings.append(f"{where} 缺少 id/pattern/message，已跳过。")
            continue
        if rule_id in seen:
            warnings.append(f"{where} 规则 ID「{rule_id}」重复，已跳过。")
            continue
        try:
            re.compile(pattern)
        except re.error as exc:
            warnings.append(f"{where} 正则无效（{exc}），已跳过。")
            continue

        try:
            category = normalize_category(item.get("category") or "collocation")
        except ValueError:
            category = "collocation"
            warnings.append(f"{where} 未知类别，按 collocation 处理。")
        try:
            severity = normalize_severity(item.get("severity") or "warning")
        except ValueError:
            severity = "warning"
            warnings.append(f"{where} 未知严重级别，按 warning 处理。")

        replacement = _optional_str(item.get("replacement"))
        replacement_template = _optional_str(item.get("replacement_template"))
        fixable = _as_bool(item.get("fixable", False), False)
        if fixable and replacement is None and replacement_template is None:
            warnings.append(f"{where} 标记了 fixable 却没有 replacement，已改为不可自动修正。")
            fixable = False

        suggestion = str(item.get("suggestion") or "").strip()
        if not suggestion and replacement is not None:
            suggestion = replacement
        description = str(item.get("description") or "").strip() or message
        note = str(item.get("note") or "").strip()
        seen.add(rule_id)
        specs.append(
            PatternRuleSpec(
                rule_id=rule_id,
                category=category,
                severity=severity,
                pattern=pattern,
                message=message,
                suggestion=suggestion,
                replacement=replacement,
                replacement_template=replacement_template,
                fixable=fixable,
                note=note,
                description=description,
            )
        )
    return specs, warnings


def _build_entry(
    *,
    text_value: Any,
    kind_value: Any,
    match_value: Any,
    rules_value: Any,
    note_value: Any,
    enabled_value: Any,
    replacement_value: Any = None,
    title_value: Any = None,
    severity_value: Any = None,
    default_kind: str | None = None,
    where: str,
    warnings: list[str],
) -> Entry | None:
    text = str(text_value or "").strip()
    if not text:
        warnings.append(f"{where} 缺少文本，已跳过。")
        return None
    raw_kind = kind_value if kind_value not in (None, "") else (default_kind or "whitelist")
    try:
        kind = normalize_kind(raw_kind)
    except ValueError:
        warnings.append(f"{where} 未知类型，已跳过。")
        return None
    try:
        match = normalize_match(match_value)
    except ValueError:
        warnings.append(f"{where} 未知匹配方式，已跳过。")
        return None
    if match == "regex":
        try:
            re.compile(text)
        except re.error as exc:
            warnings.append(f"{where} 正则无效（{exc}），已跳过。")
            return None
    rules = normalize_rules(rules_value)
    note = str(note_value or "").strip()
    enabled = _as_bool(enabled_value, True)
    replacement = str(replacement_value or "").strip()
    title = str(title_value or "").strip()
    severity = ""
    if severity_value not in (None, ""):
        try:
            severity = normalize_severity(str(severity_value))
        except ValueError:
            warnings.append(f"{where} 未知严重级别，已忽略。")
    return Entry(
        text=text,
        kind=kind,
        match=match,
        rules=rules,
        note=note,
        enabled=enabled,
        replacement=replacement,
        title=title,
        severity=severity,
    )


def _first_value(mapping: dict[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ""):
            return value
    return None


def _parse_entries_json(
    text: str,
    source: str = "JSON 词库",
    *,
    default_kind: str | None = None,
) -> tuple[list[Entry], list[str]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DictionaryError(f"{source} 解析失败：{exc}") from exc

    if isinstance(data, dict):
        raw = data.get("entries", data.get("words", data.get("terms", [])))
    elif isinstance(data, list):
        raw = data
    else:
        raise DictionaryError(f"{source} 根节点应为对象或数组。")
    if not isinstance(raw, list):
        raise DictionaryError(f"{source} 的 entries 字段应为数组。")

    entries: list[Entry] = []
    warnings: list[str] = []
    for index, item in enumerate(raw, start=1):
        where = f"{source} 第 {index} 条"
        if not isinstance(item, dict):
            warnings.append(f"{where} 不是对象，已跳过。")
            continue
        text_value = _first_value(item, ["text", "word", "term", "phrase", "wrong", "name", "词", "词条", "文本", "错词", "敏感词", "姓名"])
        entry = _build_entry(
            text_value=text_value,
            kind_value=_first_value(item, ["type", "kind", "类型"]),
            match_value=_first_value(item, ["match", "匹配"]),
            rules_value=_first_value(item, ["rules", "rule", "规则", "规则范围"]),
            note_value=_first_value(item, ["note", "备注", "说明"]),
            enabled_value=item.get("enabled", item.get("启用")),
            replacement_value=_first_value(item, ["replacement", "right", "correct", "suggest", "正词", "替换为", "改为"]),
            title_value=_first_value(item, ["title", "role", "position", "职务", "头衔", "职称"]),
            severity_value=_first_value(item, ["severity", "level", "级别"]),
            default_kind=default_kind,
            where=where,
            warnings=warnings,
        )
        if entry is not None:
            entries.append(entry)
    return entries, warnings


def _parse_entries_csv(
    text: str,
    delimiter: str = ",",
    source: str = "CSV 词库",
    *,
    default_kind: str | None = None,
) -> tuple[list[Entry], list[str]]:
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise DictionaryError(f"{source} 不是有效的 CSV（缺少表头）。")

    field_map: dict[str, str] = {}
    for field in reader.fieldnames:
        key = HEADER_ALIASES.get((field or "").strip().lower())
        if key and key not in field_map:
            field_map[key] = field  # type: ignore[assignment]
    if "text" not in field_map:
        raise DictionaryError(f"{source} 需要 text/word/词条 列。")

    entries: list[Entry] = []
    warnings: list[str] = []
    for line_no, row in enumerate(reader, start=2):
        where = f"{source} 第 {line_no} 行"
        def cell(key: str) -> Any:
            field = field_map.get(key)
            return row.get(field) if field else None

        entry = _build_entry(
            text_value=cell("text"),
            kind_value=cell("kind"),
            match_value=cell("match"),
            rules_value=cell("rules"),
            note_value=cell("note"),
            enabled_value=cell("enabled"),
            replacement_value=cell("replacement"),
            title_value=cell("title"),
            severity_value=cell("severity"),
            default_kind=default_kind,
            where=where,
            warnings=warnings,
        )
        if entry is not None:
            entries.append(entry)
    return entries, warnings


_ARROW_SPLIT_RE = re.compile(r"\s*(?:->|=>|→)\s*")


def _parse_entries_txt(
    text: str,
    *,
    default_kind: str = "whitelist",
    source: str = "TXT 词库",
) -> tuple[list[Entry], list[str]]:
    kind = normalize_kind(default_kind)
    entries: list[Entry] = []
    warnings: list[str] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        where = f"{source} 第 {line_no} 行"
        word = ""
        replacement = ""
        title = ""
        note = ""
        if kind == "wrong":
            if _ARROW_SPLIT_RE.search(line):
                parts = _ARROW_SPLIT_RE.split(line, maxsplit=1)
                word, replacement = parts[0].strip(), parts[1].strip()
                if "\t" in replacement:
                    replacement, note = [p.strip() for p in replacement.split("\t", 1)]
            elif "\t" in line:
                parts = [p.strip() for p in line.split("\t")]
                word = parts[0]
                replacement = parts[1] if len(parts) > 1 else ""
                note = parts[2] if len(parts) > 2 else ""
            elif "," in line or "，" in line:
                parts = [p.strip() for p in re.split(r"[,，]", line, maxsplit=2)]
                word = parts[0]
                replacement = parts[1] if len(parts) > 1 else ""
                note = parts[2] if len(parts) > 2 else ""
            else:
                warnings.append(f"{where} 错词缺少正词分隔符（如 错词->正词），已跳过。")
                continue
            if not word or not replacement:
                warnings.append(f"{where} 错词或正词为空，已跳过。")
                continue
        elif kind == "sensitive":
            if _ARROW_SPLIT_RE.search(line):
                parts = _ARROW_SPLIT_RE.split(line, maxsplit=1)
                word, replacement = parts[0].strip(), parts[1].strip()
                if "\t" in replacement:
                    replacement, note = [p.strip() for p in replacement.split("\t", 1)]
            elif "\t" in line:
                parts = [p.strip() for p in line.split("\t")]
                word = parts[0]
                replacement = parts[1] if len(parts) > 1 else ""
                note = parts[2] if len(parts) > 2 else ""
            else:
                word = line
        elif kind == "person_title":
            if "\t" in line:
                parts = [p.strip() for p in line.split("\t")]
                word = parts[0]
                title = parts[1] if len(parts) > 1 else ""
                note = parts[2] if len(parts) > 2 else ""
            elif ":" in line or "：" in line:
                parts = [p.strip() for p in re.split(r"[:：]", line, maxsplit=1)]
                word, title = parts[0], parts[1]
            elif "," in line or "，" in line:
                parts = [p.strip() for p in re.split(r"[,，]", line, maxsplit=2)]
                word = parts[0]
                title = parts[1] if len(parts) > 1 else ""
                note = parts[2] if len(parts) > 2 else ""
            else:
                ws_parts = re.split(r"\s+", line, maxsplit=1)
                if len(ws_parts) == 2:
                    word, title = ws_parts[0].strip(), ws_parts[1].strip()
                else:
                    warnings.append(f"{where} 姓名职务缺少职务信息（如 姓名\t职务），已跳过。")
                    continue
            if not word or not title:
                warnings.append(f"{where} 姓名或职务为空，已跳过。")
                continue
        else:
            if "\t" in line:
                parts = [p.strip() for p in line.split("\t", 1)]
                word, note = parts[0], parts[1]
            else:
                word = line
        entry = _build_entry(
            text_value=word,
            kind_value=kind,
            match_value="substring",
            rules_value=(),
            note_value=note,
            enabled_value=True,
            replacement_value=replacement,
            title_value=title,
            default_kind=kind,
            where=where,
            warnings=warnings,
        )
        if entry is not None:
            entries.append(entry)
    return entries, warnings


def dedupe_entries(entries: Iterable[Entry]) -> list[Entry]:
    """按 (text, kind, match) 去重，后出现的覆盖先出现的。"""
    result: dict[tuple[str, str, str], Entry] = {}
    for entry in entries:
        result[(entry.text, entry.kind, entry.match)] = entry
    return list(result.values())


def merge_entries(base: Iterable[Entry], incoming: Iterable[Entry]) -> tuple[list[Entry], int, int]:
    """合并两组条目，返回 (结果, 新增数, 覆盖数)。"""
    result = list(base)
    positions: dict[tuple[str, str, str], int] = {
        (entry.text, entry.kind, entry.match): index for index, entry in enumerate(result)
    }
    added = updated = 0
    for entry in incoming:
        key = (entry.text, entry.kind, entry.match)
        if key in positions:
            result[positions[key]] = entry
            updated += 1
        else:
            positions[key] = len(result)
            result.append(entry)
            added += 1
    return result, added, updated


def load_entries_file(path: str | Path, *, default_kind: str | None = None) -> tuple[list[Entry], list[str]]:
    p = Path(path)
    text, warnings = _read_text_file(p)
    suffix = p.suffix.lower()
    if suffix == ".json":
        entries, extra_warnings = _parse_entries_json(text, source=p.name, default_kind=default_kind)
    elif suffix in {".csv", ".tsv"}:
        entries, extra_warnings = _parse_entries_csv(
            text,
            delimiter="\t" if suffix == ".tsv" else ",",
            source=p.name,
            default_kind=default_kind,
        )
    elif suffix == ".txt":
        entries, extra_warnings = _parse_entries_txt(
            text,
            default_kind=default_kind or "whitelist",
            source=p.name,
        )
    else:
        try:
            entries, extra_warnings = _parse_entries_json(text, source=p.name, default_kind=default_kind)
        except DictionaryError:
            try:
                entries, extra_warnings = _parse_entries_csv(text, source=p.name, default_kind=default_kind)
                warnings.append(f"{p.name} 扩展名未知，按 CSV 尝试解析。")
            except DictionaryError:
                entries, extra_warnings = _parse_entries_txt(
                    text,
                    default_kind=default_kind or "whitelist",
                    source=p.name,
                )
                warnings.append(f"{p.name} 扩展名未知，按 TXT 尝试解析。")
    return dedupe_entries(entries), warnings + extra_warnings


def write_entries_file(path: str | Path, entries: Iterable[Entry], fmt: str | None = None) -> None:
    p = Path(path)
    if fmt is None:
        suffix = p.suffix.lower()
        if suffix in {".csv", ".tsv"}:
            fmt = "csv"
        elif suffix == ".txt":
            fmt = "txt"
        else:
            fmt = "json"
    fmt = fmt.lower()
    entries = list(entries)

    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(["text", "type", "replacement", "title", "match", "rules", "note", "enabled"])
        for entry in entries:
            writer.writerow(
                [
                    entry.text,
                    entry.kind,
                    entry.replacement,
                    entry.title,
                    entry.match,
                    ";".join(entry.rules),
                    entry.note,
                    "1" if entry.enabled else "0",
                ]
            )
        data = buffer.getvalue().encode("utf-8-sig")
    elif fmt == "txt":
        lines: list[str] = []
        for entry in entries:
            if entry.kind == "wrong":
                line = f"{entry.text}->{entry.replacement}"
                if entry.note:
                    line += f"\t{entry.note}"
            elif entry.kind == "sensitive":
                line = f"{entry.text}->{entry.replacement}" if entry.replacement else entry.text
                if entry.note:
                    line += f"\t{entry.note}"
            elif entry.kind == "person_title":
                line = f"{entry.text}\t{entry.title}"
                if entry.note:
                    line += f"\t{entry.note}"
            else:
                line = f"{entry.text}\t{entry.note}" if entry.note else entry.text
            lines.append(line)
        data = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    elif fmt == "json":
        payload = {"version": 1, "entries": [entry.to_dict() for entry in entries]}
        data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    else:
        raise DictionaryError(f"未知导出格式：{fmt}（仅支持 json/csv/txt）")
    _atomic_write(p, data)


def load_user_entries(user_file: str | Path | None = None) -> tuple[list[Entry], list[str]]:
    path = Path(user_file).expanduser() if user_file else DEFAULT_USER_DICT
    if not path.is_file():
        return [], []
    return load_entries_file(path)


def save_user_entries(entries: Iterable[Entry], user_file: str | Path | None = None) -> Path:
    path = Path(user_file).expanduser() if user_file else DEFAULT_USER_DICT
    write_entries_file(path, dedupe_entries(entries), fmt="json")
    return path


def upsert_user_entries(
    incoming: Iterable[Entry],
    user_file: str | Path | None = None,
) -> tuple[list[Entry], int, int]:
    existing, _warnings = load_user_entries(user_file)
    merged, added, updated = merge_entries(existing, incoming)
    save_user_entries(merged, user_file)
    return merged, added, updated


def delete_user_entries(
    targets: Iterable[dict[str, Any]],
    user_file: str | Path | None = None,
) -> tuple[list[Entry], int]:
    existing, _warnings = load_user_entries(user_file)
    target_keys: list[tuple[str, str, str | None]] = []
    for item in targets:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        raw_kind = item.get("type") if item.get("type") not in (None, "") else item.get("kind")
        kind = normalize_kind(str(raw_kind)) if raw_kind not in (None, "") else ""
        raw_match = item.get("match")
        match = normalize_match(str(raw_match)) if raw_match not in (None, "") else None
        target_keys.append((text, kind, match))

    if not target_keys:
        return existing, 0

    kept: list[Entry] = []
    deleted = 0
    for entry in existing:
        matched = False
        for t_text, t_kind, t_match in target_keys:
            if entry.text != t_text:
                continue
            if t_kind and entry.kind != t_kind:
                continue
            if t_match is not None and entry.match != t_match:
                continue
            matched = True
            break
        if matched:
            deleted += 1
        else:
            kept.append(entry)
    if deleted:
        save_user_entries(kept, user_file)
    return kept, deleted


def toggle_user_entry(
    text: str,
    kind: str,
    enabled: bool,
    *,
    match: str | None = None,
    user_file: str | Path | None = None,
) -> tuple[list[Entry], bool]:
    existing, _warnings = load_user_entries(user_file)
    norm_kind = normalize_kind(kind)
    norm_match = normalize_match(match) if match not in (None, "") else None
    target_text = str(text or "").strip()
    changed = False
    updated_list: list[Entry] = []
    for entry in existing:
        if (
            entry.text == target_text
            and entry.kind == norm_kind
            and (norm_match is None or entry.match == norm_match)
        ):
            updated_list.append(
                Entry(
                    text=entry.text,
                    kind=entry.kind,
                    match=entry.match,
                    rules=entry.rules,
                    note=entry.note,
                    enabled=bool(enabled),
                    replacement=entry.replacement,
                    title=entry.title,
                    severity=entry.severity,
                )
            )
            changed = True
        else:
            updated_list.append(entry)
    if changed:
        save_user_entries(updated_list, user_file)
    return updated_list, changed


class DictionaryStore:
    """内置词表 + 用户词库的合并视图。"""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        extra_files: Sequence[str | Path] | None = None,
        user_file: str | Path | None = None,
        load_user: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser() if data_dir else DEFAULT_DATA_DIR
        self.extra_files = [Path(item).expanduser() for item in (extra_files or [])]
        self.user_file = Path(user_file).expanduser() if user_file else DEFAULT_USER_DICT
        self.load_user = load_user

        self.warnings: list[str] = []
        self.confusion_pairs: list[ConfusionPair] = []
        self.pattern_specs: list[PatternRuleSpec] = []
        self.builtin_entries: list[Entry] = []
        self.user_entries: list[Entry] = []
        self.extra_entries: list[Entry] = []
        self._load()

    def _load_entries_into(
        self,
        path: Path,
        target: list[Entry],
        *,
        missing_ok: bool = True,
    ) -> None:
        if not path.is_file():
            if not missing_ok:
                self.warnings.append(f"词库文件不存在：{path}")
            return
        try:
            entries, warnings = load_entries_file(path)
        except DictionaryError as exc:
            self.warnings.append(str(exc))
            return
        self.warnings.extend(warnings)
        target.extend(entries)

    def _load(self) -> None:
        confusion_path = self.data_dir / "confusion_pairs.csv"
        if confusion_path.is_file():
            try:
                pairs, warnings = load_confusion_pairs(confusion_path)
            except DictionaryError as exc:
                self.warnings.append(str(exc))
            else:
                self.confusion_pairs.extend(pairs)
                self.warnings.extend(warnings)
        else:
            self.warnings.append(f"未找到内置错别字词表：{confusion_path}")

        patterns_path = self.data_dir / "patterns.json"
        if patterns_path.is_file():
            try:
                specs, warnings = load_pattern_specs(patterns_path)
            except DictionaryError as exc:
                self.warnings.append(str(exc))
            else:
                self.pattern_specs.extend(specs)
                self.warnings.extend(warnings)
        else:
            self.warnings.append(f"未找到内置上下文规则：{patterns_path}")

        self._load_entries_into(self.data_dir / "builtin_whitelist.json", self.builtin_entries)

        if self.load_user:
            self._load_entries_into(self.user_file, self.user_entries, missing_ok=True)

        for path in self.extra_files:
            self._load_entries_into(path, self.extra_entries, missing_ok=False)

    @property
    def entries(self) -> list[Entry]:
        return [*self.builtin_entries, *self.user_entries, *self.extra_entries]

    @property
    def protection_entries(self) -> list[Entry]:
        return [e for e in self.entries if e.enabled and e.kind in PROTECTION_KINDS]

    @property
    def wrong_entries(self) -> list[Entry]:
        return [e for e in self.entries if e.enabled and e.kind == "wrong"]

    @property
    def sensitive_entries(self) -> list[Entry]:
        return [e for e in self.entries if e.enabled and e.kind == "sensitive"]

    @property
    def person_title_entries(self) -> list[Entry]:
        return [e for e in self.entries if e.enabled and e.kind == "person_title"]

    def source_info(self) -> dict[str, Any]:
        return {
            "data_dir": str(self.data_dir),
            "confusion_pairs": len(self.confusion_pairs),
            "pattern_rules": len(self.pattern_specs),
            "protection_entries": len(self.entries),
            "builtin_entries": len(self.builtin_entries),
            "user_entries": len(self.user_entries),
            "extra_entries": len(self.extra_entries),
            "user_file": str(self.user_file),
            "warnings": list(self.warnings),
        }
