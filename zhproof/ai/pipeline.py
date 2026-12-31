"""AI 校对流水线：规则预检 + AI 修正 + 段内 diff + 词库保护。"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from ..dictionaries import DictionaryStore, Entry
from ..engine import ProofreadEngine
from ..rules.punctuation import is_reference_heading, is_reference_line
from .diffing import diff_to_items
from .prompts import build_evaluator_messages, build_messages
from .providers import (
    BaseProvider,
    MockProvider,
    ProviderError,
    format_content_filter_hint,
    is_content_filter_error,
    strip_think_tags,
)
from .types import Block, EditItem

_CODE_FENCE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*|\s*```\s*$", re.MULTILINE)
_NOTES_RE = re.compile(r"<zhproof_notes>(.*?)</zhproof_notes>", re.S | re.I)
_NOTES_TAG_RE = re.compile(r"<zhproof_notes>.*?</zhproof_notes>", re.S | re.I)
_TAG_RE = re.compile(r"<p(\d+)>(.*?)</p\1>", re.S)

_REFERENCE_EXIT_RE = re.compile(r"^\s*(?:附录|致谢|基金项目|作者简介|收稿日期)")
_HALF_TO_FULL_PUNCT = str.maketrans(
    {",": "，", ".": "。", ":": "：", ";": "；", "(": "（", ")": "）", "[": "【", "]": "】", "-": "—"}
)
_FULL_TO_HALF_PUNCT = str.maketrans(
    {"，": ",", "。": ".", "：": ":", "；": ";", "（": "(", "）": ")", "【": "[", "】": "]", "—": "-", "～": "-"}
)
_HALF_PUNCT_RE = re.compile(r"[,.:;()\[\]-]")
_FULL_PUNCT_RE = re.compile(r"[，。：；（）【】—～]")
_VAGUE_REASONS = frozenset({"", "AI校对建议", "校对建议", "修改错误", "修正错误", "AI建议"})


class PipelineError(Exception):
    """请求或模型输出不合法。"""


def _strip_code_fences(text: str) -> str:
    return _CODE_FENCE_RE.sub("", text).strip()


def _format_block_location(block: Block) -> str:
    if block.kind == "table_cell" and block.table_index:
        return f"表{block.table_index}({block.row or '?'}行{block.col or '?'}列)"
    return f"第 {block.index + 1} 段"


def _emit(on_event: Any, event_type: str, payload: dict[str, Any]) -> None:
    """事件回调对上层是“尽力通知”，回调异常不得中断校对。"""
    if on_event is None:
        return
    try:
        on_event(event_type, payload)
    except Exception:  # noqa: BLE001 - 回调异常一律吞掉
        pass


def _clean_for_matching(output: str) -> str:
    clean, _reasoning = strip_think_tags(output or "")
    clean = _NOTES_TAG_RE.sub("", clean)
    return _strip_code_fences(clean)


def parse_tagged_output(output: str, blocks: list[Block]) -> dict[int, str]:
    text = _clean_for_matching(output)
    matches = list(_TAG_RE.finditer(text))
    if not matches:
        if len(blocks) == 1 and text and "<p" not in text:
            return {blocks[0].index: text}
        raise ProviderError("模型输出中没有找到 <pN>...</pN> 段落标签")
    result: dict[int, str] = {}
    expected = {block.index for block in blocks}
    for match in matches:
        index = int(match.group(1))
        if index in expected:
            result[index] = match.group(2)
    missing = expected - set(result)
    if missing:
        raise ProviderError(f"模型输出缺少段落标签：{sorted(missing)[:10]}")
    return result


def parse_tagged_output_tolerant(output: str, blocks: list[Block]) -> dict[int, str]:
    """至少命中一个期望标签时，缺失段落用原文补齐；一个都没有仍报错。"""
    text = _clean_for_matching(output)
    expected = {block.index: block for block in blocks}
    result: dict[int, str] = {}
    for match in _TAG_RE.finditer(text):
        index = int(match.group(1))
        if index in expected:
            result[index] = match.group(2)
    if not result:
        raise ProviderError("模型输出中没有找到 <pN>...</pN> 段落标签")
    for index, block in expected.items():
        result.setdefault(index, block.text)
    return result


def _extract_json_values(text: str) -> list[Any]:
    """先整体 json.loads；失败时用 raw_decode 从每个 { / [ 处抢救。"""
    stripped = _strip_code_fences(text or "")
    try:
        return [json.loads(stripped)]
    except ValueError:
        pass
    values: list[Any] = []
    decoder = json.JSONDecoder()
    index = 0
    length = len(stripped)
    while index < length:
        if stripped[index] in "[{":
            try:
                value, end = decoder.raw_decode(stripped, index)
            except ValueError:
                index += 1
                continue
            values.append(value)
            index = max(end, index + 1)
        else:
            index += 1
    return values


def _normalize_note(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    raw_p = entry.get("p", entry.get("paragraph_index"))
    if isinstance(raw_p, bool) or raw_p is None:
        return None
    try:
        paragraph = int(raw_p)
    except (TypeError, ValueError):
        return None
    if paragraph < 0:
        return None
    original = str(entry.get("original") or "").strip()
    revised = str(entry.get("revised") or "").strip()
    reason = str(entry.get("reason") or "").strip()
    category = str(entry.get("category") or "").strip()
    if not (original or revised or reason or category):
        return None
    note: dict[str, Any] = {
        "p": paragraph,
        "original": original,
        "revised": revised,
        "reason": reason,
        "category": category,
    }
    confidence = _coerce_confidence(entry.get("confidence"))
    if confidence is not None:
        note["confidence"] = confidence
    return note


def parse_edit_notes(output: str) -> list[dict[str, Any]]:
    """解析 ``<zhproof_notes>`` 提示块；容忍代码围栏、前后缀文字与损坏条目。"""
    clean, _reasoning = strip_think_tags(output or "")
    blocks = [match.group(1) for match in _NOTES_RE.finditer(clean)]
    if not blocks:
        # 模型漏写包裹标签时也尝试从整体输出中抢救合法条目。
        blocks = [clean]
    notes: list[dict[str, Any]] = []
    for block in blocks:
        for value in _extract_json_values(block):
            entries: list[Any]
            if isinstance(value, list):
                entries = value
            elif isinstance(value, dict):
                nested = value.get("notes")
                entries = nested if isinstance(nested, list) else [value]
            else:
                continue
            for entry in entries:
                note = _normalize_note(entry)
                if note is not None:
                    notes.append(note)
    return notes


def _text_match_score(left: str, right: str) -> int:
    if not left or not right:
        return 0
    if left == right:
        return 2
    if left in right or right in left:
        return 1
    return 0


def _note_match_score(item: EditItem, note: dict[str, Any]) -> int:
    """精确原文+修改后 > 单侧精确 > 子串匹配；删除/插入按方向加分，避免串到别的修改。"""
    note_original = str(note.get("original") or "").strip()
    note_revised = str(note.get("revised") or "").strip()
    original = str(item.original or "").strip()
    revised = str(item.revised or "").strip()
    score = _text_match_score(original, note_original) + _text_match_score(revised, note_revised)
    kind = str(item.type or "").lower()
    if kind == "delete" and original and original == note_original and note_revised == "":
        score += 3
    elif kind == "insert" and revised and revised == note_revised and note_original == "":
        score += 3
    return score


def _note_matches(item: EditItem, note: dict[str, Any]) -> bool:
    return _note_match_score(item, note) > 0


def _apply_notes_to_items(items: Iterable[EditItem], notes: Iterable[dict[str, Any]]) -> None:
    """把提示块中的 reason/category（及可选 confidence）写回最匹配的 AI 建议。"""
    item_list = list(items)
    used: set[int] = set()
    for note in notes or []:
        if not isinstance(note, dict):
            continue
        paragraph = note.get("p")
        if isinstance(paragraph, bool):
            continue
        try:
            paragraph = int(paragraph)
        except (TypeError, ValueError):
            continue
        candidates: list[tuple[int, int]] = []
        for index, item in enumerate(item_list):
            if item.paragraph_index != paragraph:
                continue
            score = _note_match_score(item, note)
            if score > 0:
                candidates.append((score, index))
        if not candidates:
            continue
        # 分数高者优先；同分时优先未匹配过的条目，再按原文顺序。
        candidates.sort(key=lambda pair: (-pair[0], 1 if pair[1] in used else 0, pair[1]))
        best_index = candidates[0][1]
        used.add(best_index)
        item = item_list[best_index]
        reason = str(note.get("reason") or "").strip()
        category = str(note.get("category") or "").strip()
        if reason:
            item.reason = reason
        if category:
            item.category = category
        confidence = _coerce_confidence(note.get("confidence"))
        if confidence is not None:
            item.confidence = confidence


def _is_punctuation_only(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return False
    return all(
        unicodedata.category(char).startswith("P") or char in "～~·×"
        for char in stripped
    )


def _fallback_reason(item: EditItem, block_text: str) -> str:
    original = item.original or ""
    revised = item.revised or ""
    kind = str(item.type or "").lower()
    if kind == "delete":
        if original and not original.strip():
            return "删去多余空格"
        if original and block_text.count(original) >= 2:
            return f"语义重复，删去多余「{original[:4]}」"
        return "删去多余字词"
    if kind == "insert":
        if revised and not revised.strip():
            return "按规范补充空格"
        if revised and _is_punctuation_only(revised):
            return "补充缺失标点"
        return "补充漏字或缺失成分"
    if kind == "replace":
        if _is_punctuation_only(original) and _is_punctuation_only(revised):
            return "标点规范修正"
        if original and 1 <= len(original) == len(revised) <= 4:
            return "疑似错别字或用词误写"
        return "语病或表述规范修正"
    return "语病或表述规范修正"


def normalize_concise_reason(
    reason: str,
    item: EditItem,
    block_text: str = "",
    *,
    max_chars: int = 20,
) -> str:
    """把空泛/空缺/AI 套话理由替换为可执行的简明理由，并限制字数。"""
    text = re.sub(r"\s+", " ", str(reason or "")).strip()
    compact = re.sub(r"\s+", "", text).strip("。；;")
    if compact in _VAGUE_REASONS:
        text = _fallback_reason(item, block_text)
    text = re.sub(r"\s+", " ", text).strip().rstrip("。；;").strip()
    if not text:
        text = "语病或表述规范修正"
    if max_chars > 0 and len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


def _reference_block_indices(blocks: Iterable[Block]) -> set[int]:
    """跨块识别参考文献区：从「参考文献」标题起，到附录/致谢等标题止。"""
    indices: set[int] = set()
    in_ref_section = False
    for block in blocks:
        text = block.text or ""
        if _REFERENCE_EXIT_RE.match(text):
            in_ref_section = False
            continue
        if is_reference_heading(text):
            in_ref_section = True
            indices.add(block.index)
            continue
        if in_ref_section or is_reference_line(text):
            indices.add(block.index)
    return indices


def _canonical_punct(text: str) -> str:
    compact = re.sub(r"\s+", "", text or "")
    return compact.translate(_FULL_TO_HALF_PUNCT).translate(_HALF_TO_FULL_PUNCT)


def _is_ref_punct_to_fullwidth(item: EditItem) -> bool:
    """是否为把参考文献中的英文半角标点/括号改成中文全角标点的 AI 修改。"""
    original = item.original or ""
    revised = item.revised or ""
    if not original or not revised or original == revised:
        return False
    if not _HALF_PUNCT_RE.search(original) or not _FULL_PUNCT_RE.search(revised):
        return False
    return _canonical_punct(original) == _canonical_punct(revised)


def _coerce_confidence(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if 0.0 <= number <= 1.0:
        return number
    return None


def _entries_from_glossary(items: Any) -> list[Entry]:
    if not isinstance(items, list):
        return []
    entries: list[Entry] = []
    for item in items[:500]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("term") or "").strip()
        if not text:
            continue
        kind = str(item.get("type") or item.get("kind") or "term")
        kind = "whitelist" if kind in {"whitelist", "白名单"} else "term"
        match = str(item.get("match") or "substring")
        if match not in {"substring", "word", "regex"}:
            match = "substring"
        rules = item.get("rules") or ()
        if isinstance(rules, str):
            rules = tuple(part.strip() for part in re.split(r"[;,，、]", rules) if part.strip())
        elif isinstance(rules, list):
            rules = tuple(str(part).strip() for part in rules if str(part).strip())
        else:
            rules = ()
        note = str(item.get("note") or "")
        entries.append(Entry(text=text, kind=kind, match=match, rules=rules, note=note))
        variants = item.get("variants") or []
        if isinstance(variants, list):
            for variant in variants[:50]:
                variant_text = str(variant).strip()
                if variant_text and variant_text != text:
                    entries.append(
                        Entry(text=variant_text, kind=kind, match=match, rules=rules, note=note)
                    )
    return entries


def _chunks(blocks: list[Block], max_chars: int, max_blocks: int) -> list[list[Block]]:
    chunks: list[list[Block]] = []
    current: list[Block] = []
    size = 0
    for block in blocks:
        block_size = len(block.text)
        if current and (size + block_size > max_chars or len(current) >= max_blocks):
            chunks.append(current)
            current = []
            size = 0
        current.append(block)
        size += block_size
    if current:
        chunks.append(current)
    return chunks


def _overlaps(left: EditItem, right: EditItem) -> bool:
    if left.paragraph_index != right.paragraph_index:
        return False
    if left.start == left.end:
        return right.start <= left.start <= right.end
    if right.start == right.end:
        return left.start <= right.start <= left.end
    return left.start < right.end and right.start < left.end


def _decorate(item: EditItem, block: Block) -> EditItem:
    """把块级边界信息带到建议上，并落实“含对象不自动应用”。"""
    item.table_index = block.table_index
    item.row = block.row
    item.col = block.col
    item.has_objects = block.has_objects
    if block.has_objects:
        item.fixable = False
        labels = "、".join(block.object_labels) if block.object_labels else "内联对象"
        item.note = f"该段含{labels}，仅提示，不自动应用；请人工处理。"
    return item


def _format_rag_ref(chunk: dict[str, Any]) -> str:
    source = str(chunk.get("source_name") or "").strip()
    heading = str(chunk.get("heading") or "").strip()
    if source and heading:
        return f"{source}/{heading}"
    return source or heading


def _is_mock_provider(provider: Any) -> bool:
    try:
        if isinstance(provider, MockProvider):
            return True
    except Exception:  # noqa: BLE001
        pass
    return str(getattr(provider, "id", "") or "").strip().lower() in {"mock", "mockprovider"}


def _result_parts(result: Any) -> tuple[str, str]:
    if isinstance(result, str):
        return result, ""
    content = getattr(result, "content", None)
    reasoning = getattr(result, "reasoning", "") or ""
    if content is None:
        content = "" if result is None else str(result)
    return str(content), str(reasoning).strip()


def _call_stream(
    fn: Any,
    messages: list[dict[str, str]],
    on_reasoning: Any,
    overrides: dict[str, Any] | None,
    on_content: Any = None,
) -> Any:
    attempts: list[Any] = []
    if on_content is not None and overrides:
        attempts.append(
            lambda: fn(
                messages,
                on_reasoning=on_reasoning,
                on_content=on_content,
                overrides=overrides,
            )
        )
    if on_content is not None:
        attempts.append(
            lambda: fn(
                messages,
                on_reasoning=on_reasoning,
                on_content=on_content,
            )
        )
    if overrides:
        attempts.append(lambda: fn(messages, on_reasoning=on_reasoning, overrides=overrides))
    attempts.append(lambda: fn(messages, on_reasoning=on_reasoning))
    attempts.append(lambda: fn(messages))
    last: TypeError | None = None
    for attempt in attempts:
        try:
            return attempt()
        except TypeError as exc:
            last = exc
    raise last if last is not None else TypeError("stream_complete 调用失败")


def _call_with_reasoning(
    fn: Any,
    messages: list[dict[str, str]],
    overrides: dict[str, Any] | None,
) -> Any:
    attempts: list[Any] = []
    if overrides:
        attempts.append(lambda: fn(messages, overrides=overrides))
    attempts.append(lambda: fn(messages, overrides=None))
    attempts.append(lambda: fn(messages))
    for attempt in attempts:
        try:
            return attempt()
        except TypeError:
            continue
    return None


def _call_complete(
    fn: Any,
    messages: list[dict[str, str]],
    overrides: dict[str, Any] | None,
) -> Any:
    attempts: list[Any] = []
    if overrides:
        attempts.append(lambda: fn(messages, overrides=overrides))
    attempts.append(lambda: fn(messages))
    last: TypeError | None = None
    for attempt in attempts:
        try:
            return attempt()
        except TypeError as exc:
            last = exc
    raise last if last is not None else TypeError("complete 调用失败")


def _record_result_meta(result: Any, meta_out: dict[str, Any] | None) -> None:
    if meta_out is None or result is None:
        return
    if isinstance(result, dict):
        finish_reason = result.get("finish_reason")
        usage = result.get("usage")
    else:
        finish_reason = getattr(result, "finish_reason", None)
        usage = getattr(result, "usage", None)
    if finish_reason:
        meta_out["finish_reason"] = str(finish_reason).strip()
    if isinstance(usage, dict):
        meta_out["usage"] = dict(usage)


def _call_model(
    provider: Any,
    messages: list[dict[str, str]],
    *,
    on_event: Any = None,
    chunk_index: int = 0,
    overrides: dict[str, Any] | None = None,
    meta_out: dict[str, Any] | None = None,
    expected_chars: int = 0,
    total_chunks: int = 1,
) -> tuple[str, str]:
    """统一 Provider 调用：优先流式（需要 on_event），再 complete_with_reasoning，最后 complete。"""
    overrides = overrides or None
    stream_fn = getattr(provider, "stream_complete", None)
    if on_event is not None and callable(stream_fn):
        emitted: list[str] = []
        progress_state = {
            "phase": "",
            "last_emit": 0.0,
            "content_chars": 0,
        }
        denom = float(max(expected_chars, 1))

        def emit_stream_progress(phase: str, *, ratio: float | None = None, min_interval: float = 0.35) -> None:
            now = time.monotonic()
            phase_changed = phase != progress_state["phase"]
            if not phase_changed and (now - progress_state["last_emit"]) < min_interval:
                return
            progress_state["phase"] = phase
            progress_state["last_emit"] = now
            payload: dict[str, Any] = {
                "phase": phase,
                "chunk_index": chunk_index,
                "chunk_total": total_chunks,
            }
            if ratio is not None:
                payload["ratio"] = round(min(0.98, max(0.0, ratio)), 3)
            _emit(on_event, "stream_progress", payload)

        def on_reasoning(delta: str) -> None:
            if not delta:
                return
            text = str(delta)
            emitted.append(text)
            _emit(on_event, "thinking", {"text": text, "chunk_index": chunk_index})
            emit_stream_progress("thinking", min_interval=0.5)

        def on_content(delta: str) -> None:
            if not delta:
                return
            progress_state["content_chars"] += len(str(delta))
            emit_stream_progress(
                "generating",
                ratio=progress_state["content_chars"] / denom,
                min_interval=0.35,
            )

        try:
            result = _call_stream(
                stream_fn,
                messages,
                on_reasoning,
                overrides,
                on_content=on_content,
            )
        except TypeError:
            result = None
        if result is not None:
            _record_result_meta(result, meta_out)
            content, reasoning = _result_parts(result)
            streamed = "".join(emitted)
            if not streamed and reasoning:
                _emit(on_event, "thinking", {"text": reasoning, "chunk_index": chunk_index})
            return content, reasoning or streamed

    reasoning_fn = getattr(provider, "complete_with_reasoning", None)
    if callable(reasoning_fn):
        result = _call_with_reasoning(reasoning_fn, messages, overrides)
        if result is not None:
            _record_result_meta(result, meta_out)
            content, reasoning = _result_parts(result)
            if on_event is not None and reasoning:
                _emit(on_event, "thinking", {"text": reasoning, "chunk_index": chunk_index})
            return content, reasoning

    complete_fn = getattr(provider, "complete", None)
    if not callable(complete_fn):
        raise ProviderError("Provider 不支持 complete / complete_with_reasoning / stream_complete")
    content = _call_complete(complete_fn, messages, overrides)
    return str(content or ""), ""


def _parse_evaluator_output(output: str) -> list[dict[str, Any]]:
    clean, _reasoning = strip_think_tags(output or "")
    clean = _NOTES_TAG_RE.sub("", clean)
    values = _extract_json_values(clean)
    for value in values:
        if isinstance(value, list):
            return [entry for entry in value if isinstance(entry, dict)]
        if isinstance(value, dict):
            for key in ("results", "items", "evaluations", "checks", "decisions"):
                nested = value.get(key)
                if isinstance(nested, list):
                    return [entry for entry in nested if isinstance(entry, dict)]
    raise ValueError("Evaluator 输出中没有找到 JSON 数组")


def _decision_is_drop(decision: dict[str, Any]) -> bool:
    keep = decision.get("keep")
    if keep is False:
        return True
    if isinstance(keep, str) and keep.strip().lower() in {"false", "no", "0"}:
        return True
    return False


def _coerce_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"false", "0", "no", "off", ""}:
            return False
        if lowered in {"true", "1", "yes", "on"}:
            return True
        return default
    return bool(value)


class ProofreadPipeline:
    def __init__(self, *, user_dict_path: str | Path | None = None) -> None:
        # 每次 check 重新加载词库，确保运行期间修改的词库也能生效。
        self.user_dict_path = Path(user_dict_path).expanduser() if user_dict_path else None

    def check(
        self,
        blocks: list[Block],
        provider: BaseProvider,
        *,
        requirements: str = "",
        glossary: Any = None,
        tables: Any = None,
        options: dict[str, Any] | None = None,
        rag_store: Any = None,
        embed_client: Any = None,
        on_event: Any = None,
        evaluator_provider: Any = None,
    ) -> dict[str, Any]:
        options = options or {}
        store = DictionaryStore(user_file=self.user_dict_path, load_user=True)
        store.user_entries.extend(_entries_from_glossary(glossary))
        engine = ProofreadEngine(store)
        table_list = tables if isinstance(tables, list) else []

        try:
            max_chars = int(options.get("max_chars") or 24000)
        except (TypeError, ValueError):
            max_chars = 24000
        try:
            max_blocks = int(options.get("max_blocks") or 400)
        except (TypeError, ValueError):
            max_blocks = 400
        chunks = _chunks(blocks, max_chars, max_blocks)
        total_chunks = len(chunks)
        _emit(
            on_event,
            "status",
            {"stage": "start", "total_blocks": len(blocks), "chunk_total": total_chunks},
        )

        warnings: list[str] = []
        rule_items: list[EditItem] = []
        ref_block_indices = _reference_block_indices(blocks)
        block_text_by_index = {block.index: block.text for block in blocks}
        for block in blocks:
            for issue in engine.check(block.text):
                if block.index in ref_block_indices and (
                    issue.rule_id.startswith("PUNCT_HALF_") or issue.rule_id == "PUNCT_TILDE"
                ):
                    continue
                replacement = issue.replacement
                rule_items.append(
                    _decorate(
                        EditItem(
                            paragraph_index=block.index,
                            start=issue.start,
                            end=issue.end,
                            original=issue.excerpt,
                            revised=replacement if replacement is not None else "",
                            type="replace" if replacement is not None else "assist",
                            source="rule",
                            reason=issue.message,
                            severity=issue.severity,
                            rule_id=issue.rule_id,
                            fixable=replacement is not None,
                        ),
                        block,
                    )
                )

        prompt_mode = str(options.get("prompt_mode") or "options").strip().lower()
        custom_prompt = str(options.get("custom_prompt") or "")
        raw_check_options = options.get("check_options")
        check_options = raw_check_options if isinstance(raw_check_options, dict) else None
        check_punctuation = bool(options.get("check_punctuation", True))
        check_space = bool(options.get("check_space", True))
        check_enter = bool(options.get("check_enter", True))
        request_notes = _coerce_bool(options.get("request_notes"), not _is_mock_provider(provider))

        overrides: dict[str, Any] = {}
        for key in ("thinking_mode", "reasoning_effort", "thinking_dialect"):
            value = options.get(key)
            if value not in (None, ""):
                overrides[key] = value

        _emit(
            on_event,
            "stream_progress",
            {
                "phase": "rules_done",
                "chunk_index": 0,
                "chunk_total": total_chunks,
            },
        )
        raw_kb_ids = options.get("kb_ids")
        kb_ids = [str(kid) for kid in (raw_kb_ids or []) if str(kid).strip()] if isinstance(
            raw_kb_ids, (list, tuple, set)
        ) else []
        try:
            rag_top_k = int(options.get("rag_top_k") or 6)
        except (TypeError, ValueError):
            rag_top_k = 6
        embed_fn = getattr(embed_client, "embed_texts", None)
        if not callable(embed_fn):
            embed_fn = None
        embedding_model = str(
            options.get("embedding_model") or getattr(embed_client, "model", "") or ""
        )

        ai_items: list[EditItem] = []
        ai_error = ""
        reasoning_parts: list[str] = []
        aggregated_refs: list[str] = []
        all_rag_chunks: list[dict[str, Any]] = []
        seen_rag_keys: set[Any] = set()
        prev_chunk: list[Block] | None = None
        prev_chunk_had_filter = False
        content_filtered_blocks: list[Block] = []
        succeeded_blocks = 0
        evaluator_stats: dict[str, Any] = {}

        for chunk_index, chunk in enumerate(chunks):
            rag_chunks: list[dict[str, Any]] = []
            chunk_refs: list[str] = []
            if rag_store is not None and kb_ids and chunk:
                query_text = "\n".join(block.text for block in chunk).strip()
                if query_text:
                    try:
                        rag_chunks = list(
                            rag_store.query(
                                kb_ids,
                                query_text,
                                top_k=rag_top_k,
                                embed_fn=embed_fn,
                                embedding_model=embedding_model,
                            )
                            or []
                        )
                    except Exception as exc:  # noqa: BLE001 - 检索失败不阻断校对
                        rag_chunks = []
                        warnings.append(f"知识库检索失败，已忽略参考规范：{exc}")
                chunk_refs = list(
                    dict.fromkeys(
                        ref
                        for ref in (
                            _format_rag_ref(item)
                            for item in rag_chunks
                            if isinstance(item, dict)
                        )
                        if ref
                    )
                )
                for item in rag_chunks:
                    if not isinstance(item, dict):
                        continue
                    key: Any = item.get("chunk_id")
                    if key is None:
                        key = (
                            item.get("kb_id"),
                            item.get("doc_id"),
                            item.get("heading"),
                            item.get("content"),
                        )
                    if key in seen_rag_keys:
                        continue
                    seen_rag_keys.add(key)
                    all_rag_chunks.append(item)
                _emit(
                    on_event,
                    "rag",
                    {
                        "chunk_index": chunk_index,
                        "count": len(rag_chunks),
                        "refs": list(chunk_refs),
                        "chunks": [
                            {
                                "source_name": item.get("source_name", ""),
                                "heading": item.get("heading", ""),
                                "score": item.get("score"),
                                "mode": item.get("mode", ""),
                            }
                            for item in rag_chunks
                            if isinstance(item, dict)
                        ],
                    },
                )

            _emit(
                on_event,
                "stream_progress",
                {
                    "phase": "chunk_start",
                    "chunk_index": chunk_index,
                    "chunk_total": total_chunks,
                },
            )

            def _run_sub_chunk(
                sub_chunk: list[Block],
                *,
                context_prefix: list[Block] | None,
                budget_ref: list[int],
            ) -> list[EditItem]:
                nonlocal succeeded_blocks
                if not sub_chunk:
                    return []
                sub_messages = build_messages(
                    sub_chunk,
                    requirements=requirements,
                    glossary_entries=store.entries,
                    tables=table_list,
                    check_punctuation=check_punctuation,
                    check_space=check_space,
                    check_enter=check_enter,
                    prompt_mode=prompt_mode,
                    custom_prompt=custom_prompt,
                    check_options=check_options,
                    rag_chunks=rag_chunks,
                    context_prefix=context_prefix,
                    request_notes=request_notes,
                )
                sub_meta: dict[str, Any] = {}
                try:
                    corrected, sub_reasoning = _call_model(
                        provider,
                        sub_messages,
                        on_event=on_event,
                        chunk_index=chunk_index,
                        overrides=overrides,
                        meta_out=sub_meta,
                        expected_chars=sum(len(block.text) for block in sub_chunk),
                        total_chunks=total_chunks,
                    )
                    if sub_meta.get("finish_reason") == "length":
                        warnings.append(
                            f"第 {chunk_index + 1} 分片模型输出触及长度上限（finish_reason=length），后半段可能被截断；建议在设置中将 Max Tokens 留空或调大。"
                        )
                    if sub_reasoning:
                        reasoning_parts.append(sub_reasoning)
                    try:
                        revised_map = parse_tagged_output(corrected, sub_chunk)
                    except ProviderError as strict_exc:
                        if sub_meta.get("finish_reason") == "content_filter":
                            raise ProviderError(
                                "模型输出被内容安全审核拦截（finish_reason=content_filter）",
                                code="content_filter",
                            ) from strict_exc
                        if len(sub_chunk) > 1:
                            revised_map = parse_tagged_output_tolerant(corrected, sub_chunk)
                            warnings.append(
                                f"第 {chunk_index + 1} 分片模型输出缺少部分段落标签，已按原文补齐：{strict_exc}"
                            )
                        else:
                            raise
                except ProviderError as exc:
                    if not is_content_filter_error(exc):
                        raise
                    if len(sub_chunk) > 1 and budget_ref[0] > 0:
                        budget_ref[0] -= 1
                        _emit(
                            on_event,
                            "status",
                            {
                                "stage": "content_filter_split",
                                "message": f"第 {chunk_index + 1} 分片触发内容审核，正在自动拆段隔离敏感段落…",
                                "chunk_index": chunk_index,
                            },
                        )
                        mid = len(sub_chunk) // 2
                        left_items = _run_sub_chunk(
                            sub_chunk[:mid], context_prefix=None, budget_ref=budget_ref
                        )
                        right_items = _run_sub_chunk(
                            sub_chunk[mid:], context_prefix=None, budget_ref=budget_ref
                        )
                        return left_items + right_items
                    content_filtered_blocks.extend(sub_chunk)
                    return []

                sub_items: list[EditItem] = []
                for block in sub_chunk:
                    for item in diff_to_items(block.index, block.text, revised_map[block.index]):
                        decorated = _decorate(item, block)
                        if chunk_refs:
                            decorated.rag_refs = list(chunk_refs)
                        sub_items.append(decorated)

                if request_notes:
                    notes = parse_edit_notes(corrected)
                    if notes:
                        _apply_notes_to_items(sub_items, notes)

                normalized_items: list[EditItem] = []
                for item in sub_items:
                    block_text = block_text_by_index.get(item.paragraph_index, "")
                    item.reason = normalize_concise_reason(item.reason, item, block_text)
                    if item.paragraph_index in ref_block_indices and _is_ref_punct_to_fullwidth(item):
                        continue
                    normalized_items.append(item)
                succeeded_blocks += len(sub_chunk)
                return normalized_items

            filtered_before = len(content_filtered_blocks)
            initial_context = (
                None if prev_chunk_had_filter else (prev_chunk[-2:] if prev_chunk else None)
            )
            try:
                chunk_items = _run_sub_chunk(
                    chunk,
                    context_prefix=initial_context,
                    budget_ref=[12],
                )
            except ProviderError as exc:
                ai_error = str(exc)
                if succeeded_blocks > 0:
                    warnings.append(
                        f"第 {chunk_index + 1}/{total_chunks} 分片 AI 调用失败，已保留已完成分片结果：{exc}"
                    )
                else:
                    warnings.append(f"AI 校对失败，已仅返回规则结果：{exc}")
                break

            chunk_had_filter = len(content_filtered_blocks) > filtered_before
            ai_items.extend(chunk_items)
            for ref in chunk_refs:
                if ref not in aggregated_refs:
                    aggregated_refs.append(ref)
            _emit(
                on_event,
                "chunk_progress",
                {
                    "chunk_index": chunk_index,
                    "chunk_total": total_chunks,
                    "done": chunk_index + 1,
                    "total": total_chunks,
                    "blocks": len(chunk),
                },
            )
            prev_chunk = chunk
            prev_chunk_had_filter = chunk_had_filter

        if content_filtered_blocks:
            loc_list = [_format_block_location(b) for b in content_filtered_blocks[:6]]
            loc_text = "、".join(loc_list)
            if len(content_filtered_blocks) > 6:
                loc_text += f" 等 {len(content_filtered_blocks)} 处"
            if succeeded_blocks > 0:
                warnings.append(
                    f"模型服务内容安全审核拦截了 {len(content_filtered_blocks)} 处段落（{loc_text}），"
                    "已自动拆段跳过并保留其余段落的 AI 校对结果；"
                    "被跳过段落请人工核对，或切换其他模型/关闭深度思考后重试。"
                )
            elif not ai_error:
                ai_error = format_content_filter_hint()
                warnings.append(
                    f"AI 校对被模型服务内容安全审核拦截（涉及 {loc_text}），"
                    "已仅返回规则结果；建议切换其他模型或关闭深度思考后重试。"
                )

        if options.get("enable_evaluator") and ai_items:
            _emit(
                on_event,
                "stream_progress",
                {
                    "phase": "evaluating",
                    "chunk_index": total_chunks,
                    "chunk_total": total_chunks,
                },
            )
            eval_provider = evaluator_provider or provider
            try:
                eval_messages = build_evaluator_messages(
                    blocks,
                    ai_items,
                    rag_chunks=all_rag_chunks or None,
                    requirements=requirements,
                )
                raw_eval, _eval_reasoning = _call_model(
                    eval_provider, eval_messages, on_event=None, chunk_index=0, overrides=overrides
                )
                decisions = _parse_evaluator_output(raw_eval)
                by_index: dict[int, dict[str, Any]] = {}
                for decision in decisions:
                    raw_index = decision.get("index")
                    if isinstance(raw_index, bool):
                        continue
                    try:
                        decision_index = int(raw_index)
                    except (TypeError, ValueError):
                        continue
                    by_index.setdefault(decision_index, decision)
                checked = len(ai_items)
                kept_items: list[EditItem] = []
                for position, item in enumerate(ai_items):
                    decision = by_index.get(position)
                    if decision is not None:
                        if _decision_is_drop(decision):
                            continue
                        reason = str(decision.get("reason") or "").strip()
                        category = str(decision.get("category") or "").strip()
                        if reason:
                            item.reason = reason
                        if category:
                            item.category = category
                        confidence = _coerce_confidence(decision.get("confidence"))
                        if confidence is not None:
                            item.confidence = confidence
                    item.reason = normalize_concise_reason(
                        item.reason, item, block_text_by_index.get(item.paragraph_index, "")
                    )
                    kept_items.append(item)
                ai_items = kept_items
                evaluator_stats = {
                    "checked": checked,
                    "kept": len(kept_items),
                    "dropped": checked - len(kept_items),
                }
                _emit(on_event, "evaluator", dict(evaluator_stats))
            except (
                ProviderError,
                ValueError,
                json.JSONDecodeError,
                AttributeError,
                TypeError,
            ) as exc:
                warnings.append(f"复核（Evaluator）失败，已保留全部 AI 修改：{exc}")
                evaluator_stats = {
                    "checked": 0,
                    "kept": len(ai_items),
                    "dropped": 0,
                    "error": str(exc),
                }
                _emit(on_event, "evaluator", dict(evaluator_stats))

        protected: dict[int, list[Any]] = {
            block.index: engine.protection.scan(block.text) for block in blocks
        }

        def is_protected(item: EditItem) -> bool:
            for hit in protected.get(item.paragraph_index, []):
                if item.start == item.end:
                    if hit.start <= item.start <= hit.end:
                        return True
                elif hit.start < item.end and item.start < hit.end:
                    return True
            return False

        merged = list(rule_items)
        for item in ai_items:
            if is_protected(item):
                continue
            if any(_overlaps(item, existing) for existing in merged):
                continue
            merged.append(item)

        merged.sort(key=lambda item: (item.paragraph_index, item.start, item.end))
        stats = {
            "total": len(merged),
            "ai": sum(1 for item in merged if item.source == "ai"),
            "rule": sum(1 for item in merged if item.source == "rule"),
            "fixable": sum(1 for item in merged if item.fixable),
        }
        _emit(
            on_event,
            "status",
            {
                "stage": "done",
                "total": stats["total"],
                "ai": stats["ai"],
                "rule": stats["rule"],
                "ai_error": ai_error,
            },
        )
        return {
            "items": [item.to_dict() for item in merged],
            "stats": stats,
            "provider": getattr(provider, "id", ""),
            "warnings": warnings,
            "ai_error": ai_error,
            "reasoning": "\n".join(reasoning_parts).strip(),
            "rag_refs": aggregated_refs,
            "evaluator_stats": evaluator_stats,
        }
