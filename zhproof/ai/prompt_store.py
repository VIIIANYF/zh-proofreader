"""校对提示词预设存储（内置预设 + 用户自定义预设，JSON 原子写入）。"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_PROMPTS_PATH = Path.home() / ".zhproof" / "prompts.json"

CHECK_OPTION_KEYS = (
    "typo",
    "grammar",
    "punctuation",
    "logic_consistency",
    "terminology",
    "numbering",
    "space",
    "enter",
)

DEFAULT_PRESET_ID = "journal_full_context"

_JOURNAL_PROMPT = (
    "在全文语境下，修正所有类型的错误，包括但不限于：错别字、语病、逻辑、标点、"
    "序号混乱、用词不当、术语不一致等；结合上下文，把控逻辑与信息一致性，避免断章取义改错；"
    "核验专业术语、数据、引用。\n\n"
    "【专业记号保护】\n"
    "1. 学术论文中合规的写法与统计记号应原样保留，例如 c²、χ²、±SD、P<0.05、*、△、#，"
    "以及“1.2 纳排标准”这类常规序号标题，不得擅自改写、增删空格或替换符号。\n"
    "2. 不得编造、补全或改动研究数据、样本量、统计结果与参考文献；原文没有的信息不要新增。\n"
    "3. 对可疑但无法确定的内容，不要臆造数字或术语，请在输出末尾用 "
    "<zhproof_notes>...</zhproof_notes> 给出提示性说明"
    "（JSON 数组，字段：p、original、revised、reason、category），不要为了“改对”而虚构原文依据。\n\n"
    "【参考文献规范（GB/T 7714 通用）】\n"
    "1. 参考文献中统一使用英文半角符号（, . : ( ) [ ] -），且英文符号后空一格；"
    "严禁将参考文献的英文标点或刊名中的 (中英文) 等括号改为中文全角标点。\n"
    "2. 正文引用角标区间使用短横线连接，如 [3-4]。\n\n"
    "【常用学术体例提示】\n"
    "1. 保留统计与单位规范写法，如（X±SD）、（X±SD，单位）、[n(%)]、mmol·L-1、Cronbach′s α、×、·、～、- 等；"
    "具体单位、小数位数与表注格式请以用户自行导入本地知识库的期刊体例为准。\n"
    "2. 数字与英文单位之间一般空一格（如 20 d、55 kg）；注意核对层级序号连续性与英文摘要/关键词大小写一致性。\n"
    "3. 不编造临床或实验数据、文献与结论。\n\n"
    "【理由要求】\n"
    "每处修改必须在 <zhproof_notes> 中给出 20 字以内的简明理由，禁止写“AI 校对建议”。"
)


def _options(enabled: bool = True, **overrides: bool) -> dict[str, bool]:
    values = {key: enabled for key in CHECK_OPTION_KEYS}
    values.update({key: bool(value) for key, value in overrides.items() if key in values})
    return values


BUILTIN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "journal_full_context",
        "name": "默认 · 期刊论文全文语境校对",
        "mode": "custom",
        "builtin": True,
        "check_options": _options(True),
        "custom_prompt": _JOURNAL_PROMPT,
    },
    {
        "id": "general_options",
        "name": "通用中文校对（勾选模式）",
        "mode": "options",
        "builtin": True,
        "check_options": _options(True),
        "custom_prompt": "",
    },
    {
        "id": "typos_conservative",
        "name": "仅纠错别字（保守模式）",
        "mode": "options",
        "builtin": True,
        "check_options": _options(False, typo=True),
        "custom_prompt": "",
    },
]

_BUILTIN_IDS = {preset["id"] for preset in BUILTIN_PRESETS}
_BUILTIN_BY_ID = {preset["id"]: preset for preset in BUILTIN_PRESETS}


def _resolve_path(path: str | Path | None) -> Path:
    if path is None:
        return Path(DEFAULT_PROMPTS_PATH)
    return Path(path).expanduser()


def _normalize_preset(raw: dict[str, Any], *, builtin: bool = False) -> dict[str, Any]:
    mode = str(raw.get("mode") or "options").strip().lower()
    if mode not in {"options", "custom"}:
        mode = "options"
    raw_options = raw.get("check_options")
    if isinstance(raw_options, dict):
        check_options = {key: bool(raw_options.get(key, False)) for key in CHECK_OPTION_KEYS}
    else:
        check_options = _options(True)
    preset: dict[str, Any] = {
        "id": str(raw.get("id") or "").strip() or uuid.uuid4().hex,
        "name": str(raw.get("name") or "").strip() or "未命名预设",
        "mode": mode,
        "builtin": bool(builtin),
        "check_options": check_options,
        "custom_prompt": str(raw.get("custom_prompt") or ""),
    }
    if isinstance(raw.get("created_at"), (int, float)):
        preset["created_at"] = float(raw["created_at"])
    if isinstance(raw.get("updated_at"), (int, float)):
        preset["updated_at"] = float(raw["updated_at"])
    return preset


def _with_builtin_overrides(data: dict[str, Any]) -> dict[str, Any]:
    """把已保存的内置覆盖项合并回内置列表，并去掉重复 ID。"""
    stored: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in data.get("presets") or []:
        if not isinstance(raw, dict):
            continue
        preset = _normalize_preset(raw)
        if preset["id"] in seen:
            continue
        seen.add(preset["id"])
        if preset["id"] in _BUILTIN_BY_ID:
            preset["builtin"] = True
            preset["overridden"] = True
        stored.append(preset)

    merged: list[dict[str, Any]] = []
    for builtin in BUILTIN_PRESETS:
        match = next((p for p in stored if p["id"] == builtin["id"]), None)
        if match is None:
            merged.append(copy.deepcopy(builtin))
        else:
            merged.append(match)
    merged.extend(p for p in stored if p["id"] not in _BUILTIN_BY_ID)
    return {"version": 1, "active_id": data.get("active_id"), "presets": merged}


def load_prompts(path: str | Path | None = None) -> dict[str, Any]:
    """读取预设；不存在或文件损坏时回退到纯内置预设。"""
    target = _resolve_path(path)
    raw: Any = None
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None

    payload: dict[str, Any] = {}
    if isinstance(raw, list):
        payload = {"presets": raw}
    elif isinstance(raw, dict):
        payload = {
            "active_id": raw.get("active_id") or raw.get("active") or raw.get("active_preset_id"),
            "presets": raw.get("presets") if isinstance(raw.get("presets"), list) else [],
        }
    data = _with_builtin_overrides(payload)
    ids = {preset["id"] for preset in data["presets"]}
    active = data.get("active_id")
    if not isinstance(active, str) or active not in ids:
        data["active_id"] = DEFAULT_PRESET_ID if DEFAULT_PRESET_ID in ids else data["presets"][0]["id"]
    # 兼容读取端可能使用的字段名（只读别名，写回统一使用 active_id）。
    data["active_prompt_id"] = data["active_id"]
    data["active"] = data["active_id"]
    return data


def _write_prompts(data: dict[str, Any], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    # 只把用户预设与“被覆盖的内置预设”写入文件；纯内置预设由代码提供，
    # 这样重新加载时才能区分「没有覆盖」与「覆盖后恰好与内置相同」。
    stored_presets = []
    for preset in data.get("presets", []):
        if preset.get("id") in _BUILTIN_IDS and not preset.get("overridden"):
            continue
        stored_presets.append(
            {key: value for key, value in preset.items() if key != "overridden"}
        )
    payload = {
        "version": 1,
        "active_id": data.get("active_id"),
        "presets": stored_presets,
    }
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_prompt_preset(data: dict[str, Any] | None, preset_id: str | None = None) -> dict[str, Any]:
    """按 ID 取预设；ID 缺失或无效时回退到当前激活预设，再回退到默认预设。"""
    if data is None:
        data = load_prompts()
    if isinstance(data, list):
        data = {"presets": data}
    presets = [p for p in data.get("presets", []) if isinstance(p, dict)]
    if not presets:
        return copy.deepcopy(_BUILTIN_BY_ID[DEFAULT_PRESET_ID])
    if preset_id:
        for preset in presets:
            if preset.get("id") == preset_id:
                return copy.deepcopy(preset)
    active = data.get("active_id") or data.get("active") or data.get("active_preset_id")
    for preset in presets:
        if preset.get("id") == active:
            return copy.deepcopy(preset)
    return copy.deepcopy(presets[0])


def save_prompt_preset(
    preset: dict[str, Any],
    path: str | Path | None = None,
    *,
    set_active: bool = False,
) -> dict[str, Any]:
    """新增或覆盖预设；覆盖内置预设只保存覆盖项，不改动 BUILTIN_PRESETS。"""
    if not isinstance(preset, dict):
        raise ValueError("提示词预设必须是字典。")
    target = _resolve_path(path)
    data = load_prompts(target)
    raw_id = str(preset.get("id") or "").strip()
    is_builtin = raw_id in _BUILTIN_IDS
    normalized = _normalize_preset(preset, builtin=is_builtin)
    now = time.time()
    existing = next((p for p in data["presets"] if p["id"] == normalized["id"]), None)
    if existing is not None:
        normalized["created_at"] = existing.get("created_at", now)
    else:
        normalized.setdefault("created_at", now)
    normalized["updated_at"] = now

    replaced = False
    for index, current in enumerate(data["presets"]):
        if current["id"] == normalized["id"]:
            data["presets"][index] = normalized
            replaced = True
            break
    if not replaced:
        data["presets"].append(normalized)
    if is_builtin:
        normalized["builtin"] = True
        normalized["overridden"] = True
    if set_active:
        data["active_id"] = normalized["id"]
    _write_prompts(data, target)
    return copy.deepcopy(normalized)


def delete_prompt_preset(
    preset_id: str, path: str | Path | None = None
) -> dict[str, Any]:
    """删除用户预设或内置覆盖项；纯内置预设不可删除，删除覆盖后自动恢复内置版本。"""
    target = _resolve_path(path)
    data = load_prompts(target)
    pid = str(preset_id or "").strip()
    index = next((i for i, p in enumerate(data["presets"]) if p["id"] == pid), None)
    if index is None:
        raise ValueError(f"提示词预设不存在：{pid}")
    current = data["presets"][index]
    if pid in _BUILTIN_IDS and not current.get("overridden"):
        raise ValueError("内置提示词预设不可删除。")
    del data["presets"][index]
    if pid in _BUILTIN_IDS:
        data["presets"].insert(index, copy.deepcopy(_BUILTIN_BY_ID[pid]))
    if data.get("active_id") == pid:
        data["active_id"] = DEFAULT_PRESET_ID
    _write_prompts(data, target)
    return load_prompts(target)


__all__ = [
    "DEFAULT_PROMPTS_PATH",
    "CHECK_OPTION_KEYS",
    "BUILTIN_PRESETS",
    "load_prompts",
    "save_prompt_preset",
    "delete_prompt_preset",
    "get_prompt_preset",
]
