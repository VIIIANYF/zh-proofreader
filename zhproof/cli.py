"""命令行入口：check / dict / rules。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .dictionaries import (
    DEFAULT_DATA_DIR,
    DEFAULT_USER_DICT,
    DictionaryError,
    DictionaryStore,
    Entry,
    load_entries_file,
    merge_entries,
    normalize_kind,
    normalize_match,
    normalize_rules,
    write_entries_file,
)
from .engine import ProofreadEngine
from .fixer import apply_fixes
from .model import category_label, severity_at_least, severity_label
from .report import build_json_report, format_text_report
from .textio import TextExtractionError, extract

EPILOG = """\
示例：
  python -X utf8 -m zhproof check examples/demo.txt
  python -X utf8 -m zhproof check doc.docx --format json --output out/report.json
  python -X utf8 -m zhproof check examples/demo.txt --fix out/fixed.txt
  python -X utf8 -m zhproof dict add --word "WPS" --kind term --match word --note "产品名"
  python -X utf8 -m zhproof dict import examples/terms.example.csv
"""


def _split_tokens(value: str | None) -> list[str]:
    if not value:
        return []
    return [item for item in re.split(r"[;,，、]", value) if item.strip()]


def _data_dir(args: argparse.Namespace) -> Path:
    value = getattr(args, "data_dir", None)
    return Path(value).expanduser() if value else DEFAULT_DATA_DIR


def _user_dict(args: argparse.Namespace) -> Path:
    value = getattr(args, "user_dict", None)
    return Path(value).expanduser() if value else DEFAULT_USER_DICT


def _print_warnings(warnings: Sequence[str]) -> None:
    for warning in dict.fromkeys(warnings):
        print(f"提示：{warning}", file=sys.stderr)


def _emit(content: str, output: str | None) -> None:
    if output:
        path = Path(output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
        print(f"报告已写入：{path}", file=sys.stderr)
    else:
        sys.stdout.write(content + ("" if content.endswith("\n") else "\n"))


def _load_entries_or_empty(path: Path) -> tuple[list[Entry], list[str]]:
    if not path.is_file():
        return [], []
    return load_entries_file(path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zhproof",
        description="本地自用中文校对工具：错别字 / 标点 / 搭配·冗余·语法规则 + 自定义词库白名单",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"zhproof {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="命令")

    # ---- check ----
    check = subparsers.add_parser("check", help="校对文件或标准输入")
    check.add_argument("path", help=".txt/.md/.docx；使用 - 表示从标准输入读取")
    check.add_argument("--format", choices=["text", "json"], default="text", help="报告格式（默认 text）")
    check.add_argument("--output", help="把报告写入文件（UTF-8）")
    check.add_argument(
        "--dict",
        action="append",
        default=[],
        dest="dict_files",
        metavar="PATH",
        help="额外词库文件（JSON/CSV），可重复",
    )
    check.add_argument("--data-dir", help="内置词表目录（默认使用包内 data/）")
    check.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")
    check.add_argument("--no-user-dict", action="store_true", help="不加载默认用户词库")
    check.add_argument("--disable", default="", help="禁用规则 ID 或类别，逗号分隔，如 PUNCT_TILDE,style")
    check.add_argument(
        "--min-severity",
        choices=["hint", "warning", "error"],
        default="hint",
        help="只显示不低于该级别的结果（默认 hint）",
    )
    check.add_argument(
        "--fail-on",
        choices=["none", "hint", "warning", "error"],
        default="none",
        help="存在不低于该级别的结果时以退出码 1 结束（默认 none）",
    )
    check.add_argument("--fix", metavar="OUT", help="把可自动修正的结果写入 OUT（产生新文件，不覆盖原文件）")

    # ---- dict ----
    dict_parser = subparsers.add_parser("dict", help="维护自定义白名单/术语表")
    dict_sub = dict_parser.add_subparsers(dest="dict_command", metavar="操作", required=True)

    list_parser = dict_sub.add_parser("list", help="列出词库条目")
    list_parser.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")
    list_parser.add_argument("--dict", action="append", default=[], dest="extra_dicts", help="额外词库文件，可重复")
    list_parser.add_argument("--builtin", action="store_true", help="同时列出内置白名单")
    list_parser.add_argument("--data-dir", help="内置词表目录")
    list_parser.add_argument("--format", choices=["table", "json"], default="table")

    add_parser = dict_sub.add_parser("add", help="新增一条词库条目")
    add_parser.add_argument("--word", required=True, help="词条文本")
    add_parser.add_argument(
        "--kind",
        choices=["whitelist", "wrong", "sensitive", "term", "person_title"],
        default="whitelist",
    )
    add_parser.add_argument("--replacement", default="", help="正词或建议替换词（错词/敏感词可选）")
    add_parser.add_argument("--title", default="", help="规范职务（姓名职务类使用）")
    add_parser.add_argument("--match", choices=["substring", "word", "regex"], default="substring")
    add_parser.add_argument("--rules", default="", help="只豁免指定规则 ID/类别（逗号分隔）；留空表示全部")
    add_parser.add_argument("--note", default="", help="备注")
    add_parser.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")

    remove_parser = dict_sub.add_parser("remove", help="删除词库条目")
    remove_parser.add_argument("--word", required=True, help="词条文本")
    remove_parser.add_argument(
        "--kind",
        choices=["whitelist", "wrong", "sensitive", "term", "person_title"],
        help="仅删除指定类型",
    )
    remove_parser.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")

    import_parser = dict_sub.add_parser("import", help="从 JSON/CSV 导入并合并到用户词库")
    import_parser.add_argument("source", help="待导入的 JSON/CSV 文件")
    import_parser.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")

    export_parser = dict_sub.add_parser("export", help="导出用户词库")
    export_parser.add_argument("target", help="输出文件（.json 或 .csv）")
    export_parser.add_argument("--format", choices=["auto", "json", "csv"], default="auto")
    export_parser.add_argument("--user-dict", help=f"用户词库路径（默认 {DEFAULT_USER_DICT}）")

    # ---- rules ----
    rules = subparsers.add_parser("rules", help="列出可用规则")
    rules.add_argument("--data-dir", help="内置词表目录")
    rules.add_argument("--format", choices=["table", "json"], default="table")

    # ---- version ----
    subparsers.add_parser("version", help="显示版本")
    return parser


def _cmd_check(args: argparse.Namespace) -> int:
    document = extract(args.path)

    store = DictionaryStore(
        data_dir=args.data_dir,
        extra_files=[Path(item).expanduser() for item in args.dict_files],
        user_file=Path(args.user_dict).expanduser() if args.user_dict else None,
        load_user=not args.no_user_dict,
    )
    engine = ProofreadEngine(
        store,
        disabled=_split_tokens(args.disable),
        min_severity=args.min_severity,
    )
    issues = engine.check(document.text)
    warnings = [*document.warnings, *engine.warnings]

    fix_info: dict[str, Any] | None = None
    if args.fix:
        if args.path != "-":
            try:
                same = Path(args.fix).expanduser().resolve() == Path(args.path).expanduser().resolve()
            except OSError:
                same = False
            if same:
                print("错误：--fix 输出不能与输入文件相同，以免覆盖原文件。", file=sys.stderr)
                return 2
        fixed_text, applied = apply_fixes(document.text, issues)
        output_path = Path(args.fix).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(fixed_text, encoding="utf-8")
        fix_info = {
            "output": str(output_path),
            "applied": len(applied),
            "skipped": sum(1 for issue in issues if issue.fixable) - len(applied),
        }
        if document.kind == "docx":
            fix_info["warning"] = "输入为 .docx，修正副本为纯文本；原格式与修订痕迹不会保留。"
        elif document.kind == "stdin":
            fix_info["warning"] = "输入来自标准输入，修正副本为纯文本。"

    store_info = store.source_info()
    _print_warnings(warnings)
    if args.format == "json":
        report = build_json_report(document, issues, store_info, warnings, fix_info)
        _emit(json.dumps(report, ensure_ascii=False, indent=2), args.output)
    else:
        _emit(format_text_report(document, issues, store_info, fix_info), args.output)

    if args.fail_on != "none":
        failed = any(severity_at_least(issue.severity, args.fail_on) for issue in issues)
        return 1 if failed else 0
    return 0


def _cmd_dict_list(args: argparse.Namespace) -> int:
    rows: list[tuple[str, Entry]] = []
    warnings: list[str] = []

    if args.builtin:
        builtin_path = _data_dir(args) / "builtin_whitelist.json"
        if builtin_path.is_file():
            entries, file_warnings = load_entries_file(builtin_path)
            rows.extend(("内置", entry) for entry in entries)
            warnings.extend(file_warnings)
        else:
            warnings.append(f"未找到内置白名单：{builtin_path}")

    user_path = _user_dict(args)
    user_entries, file_warnings = _load_entries_or_empty(user_path)
    rows.extend(("用户", entry) for entry in user_entries)
    warnings.extend(file_warnings)

    for extra in args.extra_dicts:
        entries, file_warnings = _load_entries_or_empty(Path(extra).expanduser())
        rows.extend(("额外", entry) for entry in entries)
        warnings.extend(file_warnings)

    _print_warnings(warnings)

    if args.format == "json":
        payload = {
            "user_file": str(user_path),
            "entries": [{"source": source, **entry.to_dict()} for source, entry in rows],
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    print(f"用户词库：{user_path}（{len(user_entries)} 条）")
    if not rows:
        print("（空）使用 dict add / dict import 添加白名单或专业术语。")
        return 0
    print("来源\t类型\t匹配\t启用\t文本\t规则范围\t备注")
    for source, entry in rows:
        print(
            "\t".join(
                [
                    source,
                    entry.kind,
                    entry.match,
                    "是" if entry.enabled else "否",
                    entry.text,
                    ";".join(entry.rules) if entry.rules else "（全部规则）",
                    entry.note,
                ]
            )
        )
    return 0


def _cmd_dict_add(args: argparse.Namespace) -> int:
    text = args.word.strip()
    if not text:
        print("错误：--word 不能为空。", file=sys.stderr)
        return 2
    if args.match == "regex":
        try:
            re.compile(text)
        except re.error as exc:
            print(f"错误：正则无效（{exc}）。", file=sys.stderr)
            return 2

    target = _user_dict(args)
    existing, warnings = _load_entries_or_empty(target)
    entry = Entry(
        text=text,
        kind=normalize_kind(args.kind),
        match=normalize_match(args.match),
        rules=normalize_rules(args.rules),
        note=args.note.strip(),
        enabled=True,
        replacement=str(getattr(args, "replacement", "") or "").strip(),
        title=str(getattr(args, "title", "") or "").strip(),
    )
    merged, added, updated = merge_entries(existing, [entry])
    write_entries_file(target, merged)
    _print_warnings(warnings)
    print(f"已写入 {target}：新增 {added} 条，覆盖 {updated} 条。")
    return 0


def _cmd_dict_remove(args: argparse.Namespace) -> int:
    text = args.word.strip()
    target = _user_dict(args)
    existing, warnings = _load_entries_or_empty(target)
    filtered = [
        entry
        for entry in existing
        if not (entry.text == text and (not args.kind or entry.kind == args.kind))
    ]
    removed = len(existing) - len(filtered)
    if removed:
        write_entries_file(target, filtered)
    _print_warnings(warnings)
    print(f"从 {target} 删除 {removed} 条（{text}）。")
    return 0


def _cmd_dict_import(args: argparse.Namespace) -> int:
    source = Path(args.source).expanduser()
    if not source.is_file():
        print(f"错误：找不到导入文件 {source}", file=sys.stderr)
        return 2
    incoming, import_warnings = load_entries_file(source)
    target = _user_dict(args)
    existing, target_warnings = _load_entries_or_empty(target)
    merged, added, updated = merge_entries(existing, incoming)
    write_entries_file(target, merged)
    _print_warnings([*import_warnings, *target_warnings])
    print(
        f"已导入 {source} → {target}：读取 {len(incoming)} 条，"
        f"新增 {added} 条，覆盖 {updated} 条。"
    )
    return 0


def _cmd_dict_export(args: argparse.Namespace) -> int:
    target = _user_dict(args)
    entries, warnings = _load_entries_or_empty(target)
    output = Path(args.target).expanduser()
    fmt = None if args.format == "auto" else args.format
    write_entries_file(output, entries, fmt=fmt)
    _print_warnings(warnings)
    print(f"已导出 {len(entries)} 条词库条目到 {output}。")
    return 0


def _cmd_rules(args: argparse.Namespace) -> int:
    store = DictionaryStore(data_dir=args.data_dir, load_user=False)
    engine = ProofreadEngine(store)
    infos = engine.rule_infos
    _print_warnings(engine.warnings)

    if args.format == "json":
        payload = {
            "count": len(infos),
            "rules": [info.to_dict() for info in infos],
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    print(f"可用规则：{len(infos)} 条")
    current_category = ""
    for info in sorted(infos, key=lambda item: (item.category, item.rule_id)):
        if info.category != current_category:
            current_category = info.category
            print(f"\n[{category_label(current_category)}]")
        print(f"  {info.rule_id:<24} {severity_label(info.severity):<3} {info.description}")
    return 0


def _cmd_dict(args: argparse.Namespace) -> int:
    handlers = {
        "list": _cmd_dict_list,
        "add": _cmd_dict_add,
        "remove": _cmd_dict_remove,
        "import": _cmd_dict_import,
        "export": _cmd_dict_export,
    }
    return handlers[args.dict_command](args)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "dict":
            return _cmd_dict(args)
        if args.command == "rules":
            return _cmd_rules(args)
        if args.command == "version":
            print(f"zhproof {__version__}（Python {sys.version.split()[0]}）")
            return 0
    except TextExtractionError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except DictionaryError as exc:
        print(f"词库错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件读写错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
