"""通用科学性审校自定义规则读取与内置模板加载。

支持两类自定义规则来源：
  1. 单个 Markdown / TXT 文件（例如 ``my-review-rules.md``）；
  2. 规则目录（按顺序读取 ``review-rules.md`` / ``references/review-rules.md`` /
     ``SKILL.md`` / 目录内首个可读规则文件，可选搭配 ``comment-style.md``）。

所有自定义规则仅作为只读批注审校的补充指引，不改变系统固定 JSON 协议、
只读限制或 Stage 2 确定性核验门禁。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..desktop.paths import data_dir

CUSTOM_RULES_MAX_CHARS = 24_000
TEMPLATE_FILENAME = "zhproof-review-rules-template.md"
ALLOWED_RULE_EXTENSIONS = {".md", ".markdown", ".txt"}

_FALLBACK_TEMPLATE = (
    "# 通用审校规则模板（zhproof）\n\n"
    "## 一、适用文档类型与审校定位\n\n"
    "- 请在此填写目标文档类型与重点关注方向。\n\n"
    "## 二、默认合规豁免项（以下写法不要报）\n\n"
    "- 请在此列出约定合规、无需报错的写法。\n\n"
    "## 三、重点排查清单（按优先级）\n\n"
    "1. 核心论证与因果边界。\n"
    "2. 方法、数据与可复现性。\n"
    "3. 图表与正文一致性。\n\n"
    "## 四、数据、统计与图表口径约定\n\n"
    "- 请在此填写单位、小数位数、统计口径要求。\n\n"
    "## 五、批注语气与处置用语规范\n\n"
    "- 每条批注用自然一句话说明问题、依据与修改建议，不改写原稿、不打分。\n"
)


def _read_text_safe(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_review_rules_template() -> str:
    """读取随安装包分发的通用审校规则模板 Markdown。"""
    candidates = [
        data_dir() / "review_rules_template.md",
        Path(__file__).resolve().parents[1] / "data" / "review_rules_template.md",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return _read_text_safe(candidate)
    return _FALLBACK_TEMPLATE


def _empty_result(source: str, path: str = "", warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "source": source,
        "found": False,
        "path": path,
        "rules_text": "",
        "comment_style_text": "",
        "files": [],
        "warnings": list(warnings or []),
    }


def _truncate_text(text: str, limit: int, label: str, warnings: list[str]) -> str:
    if len(text) <= limit:
        return text
    warnings.append(f"{label} 内容超过 {limit} 字符，已自动截断至前 {limit} 字符。")
    return text[:limit]


def _pick_dir_files(directory: Path) -> tuple[Path | None, Path | None]:
    rule_candidates = [
        directory / "review-rules.md",
        directory / "references" / "review-rules.md",
        directory / "SKILL.md",
    ]
    rule_file = next((p for p in rule_candidates if p.is_file()), None)

    style_candidates = [
        directory / "comment-style.md",
        directory / "references" / "comment-style.md",
    ]
    style_file = next((p for p in style_candidates if p.is_file()), None)

    if rule_file is None:
        excluded_names = {"readme.md", "comment-style.md"}
        for child in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_file():
                continue
            if child.suffix.lower() not in ALLOWED_RULE_EXTENSIONS:
                continue
            if child.name.lower() in excluded_names:
                continue
            rule_file = child
            break
    return rule_file, style_file


def load_custom_review_rules(custom_path: str | Path | None) -> dict[str, Any]:
    """加载用户自定义的通用审校规则（单文件或目录）。"""
    raw = str(custom_path or "").strip()
    if not raw:
        return _empty_result("builtin")

    target = Path(raw).expanduser()
    if not target.exists():
        return _empty_result(
            "missing",
            str(target),
            [f"自定义审校规则路径不存在：{target}，已自动回退为内置通用规则。"],
        )

    warnings: list[str] = []
    if target.is_file():
        if target.suffix.lower() not in ALLOWED_RULE_EXTENSIONS:
            return _empty_result(
                "missing",
                str(target),
                [
                    f"不支持的审校规则文件类型：{target.suffix or '无扩展名'}（仅支持 .md / .txt），"
                    "已自动回退为内置通用规则。"
                ],
            )
        try:
            content = _read_text_safe(target).strip()
        except OSError as exc:
            return _empty_result(
                "missing",
                str(target),
                [f"读取自定义审校规则文件失败：{exc}，已自动回退为内置通用规则。"],
            )
        if not content:
            return _empty_result(
                "missing",
                str(target),
                [f"自定义审校规则文件为空：{target.name}，已自动回退为内置通用规则。"],
            )
        content = _truncate_text(content, CUSTOM_RULES_MAX_CHARS, target.name, warnings)
        return {
            "source": "custom_file",
            "found": True,
            "path": str(target),
            "rules_text": content,
            "comment_style_text": "",
            "files": [target.name],
            "warnings": warnings,
        }

    if target.is_dir():
        rule_file, style_file = _pick_dir_files(target)
        if rule_file is None and style_file is None:
            return _empty_result(
                "missing",
                str(target),
                [
                    f"目录中未找到可读的审校规则文件（.md / .txt）：{target}，"
                    "已自动回退为内置通用规则。"
                ],
            )
        files: list[str] = []
        rules_text = ""
        style_text = ""
        remaining = CUSTOM_RULES_MAX_CHARS

        if rule_file is not None:
            try:
                rules_text = _read_text_safe(rule_file).strip()
                if rules_text:
                    rules_text = _truncate_text(rules_text, remaining, rule_file.name, warnings)
                    remaining = max(0, remaining - len(rules_text))
                    files.append(str(rule_file.relative_to(target)))
            except OSError as exc:
                warnings.append(f"读取规则文件 {rule_file.name} 失败：{exc}")

        if style_file is not None and remaining > 0:
            try:
                style_text = _read_text_safe(style_file).strip()
                if style_text:
                    style_text = _truncate_text(style_text, remaining, style_file.name, warnings)
                    files.append(str(style_file.relative_to(target)))
            except OSError as exc:
                warnings.append(f"读取批注风格文件 {style_file.name} 失败：{exc}")
        elif style_file is not None and remaining <= 0:
            warnings.append(f"已达自定义规则长度上限，已忽略 {style_file.name}。")

        if not rules_text and not style_text:
            return _empty_result(
                "missing",
                str(target),
                warnings + [f"目录中的审校规则文件内容为空：{target}，已自动回退为内置通用规则。"],
            )
        return {
            "source": "custom_dir",
            "found": True,
            "path": str(target),
            "rules_text": rules_text,
            "comment_style_text": style_text,
            "files": files,
            "warnings": warnings,
        }

    return _empty_result(
        "missing",
        str(target),
        [f"自定义审校规则路径无效：{target}，已自动回退为内置通用规则。"],
    )
