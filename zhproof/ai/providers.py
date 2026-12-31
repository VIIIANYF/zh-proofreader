"""AI Provider 实现：OpenAI 兼容、ACP(stdio)、本地 Mock。"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from ..dictionaries import DictionaryStore
from ..engine import ProofreadEngine
from ..fixer import apply_fixes

try:  # httpx 只用于真正的 SSE 流式读取；缺失时回退到 urllib。
    import httpx
except ImportError:  # pragma: no cover - 环境未安装 httpx 时
    httpx = None  # type: ignore[assignment]

BLOCK_TAG_RE = re.compile(r"<p(\d+)>(.*?)</p\1>", re.S)


class ProviderError(Exception):
    """Provider 调用失败。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code or "")
        self.status_code = status_code


_HTTPX_TRUST_ENV: bool | None = None


def _make_httpx_client(timeout: float) -> Any:
    """创建 httpx 客户端；环境代理变量异常时退回不读取环境代理（仅探测一次）。"""
    global _HTTPX_TRUST_ENV
    if _HTTPX_TRUST_ENV is False:
        return httpx.Client(timeout=timeout, trust_env=False)
    try:
        client = httpx.Client(timeout=timeout)
    except Exception:
        _HTTPX_TRUST_ENV = False
        try:
            return httpx.Client(timeout=timeout, trust_env=False)
        except Exception as exc:
            raise ProviderError(f"初始化 HTTP 客户端失败：{exc}") from exc
    _HTTPX_TRUST_ENV = True
    return client


_ENV_REF_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def _resolve_api_key(config: dict[str, Any]) -> str:
    key = str(config.get("api_key") or "").strip()
    if key:
        match = _ENV_REF_RE.match(key)
        if match:
            return os.environ.get(match.group(1), "")
        return key
    env_name = str(config.get("api_key_env") or "").strip()
    if env_name:
        return os.environ.get(env_name, "")
    return ""


@dataclass
class CompletionResult:
    """一次模型调用的结果：最终正文 + 思维链 + usage。"""

    content: str
    reasoning: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str = ""


class ThinkTagSplitter:
    """把内联 ``<think>...</think>`` 思维链拆成 reasoning / content 流。

    ``feed`` 接受任意切分的文本块（包括切在标签中间），并返回
    ``[("reasoning" | "content", chunk), ...]``；未闭合的 ``<think>`` 会在
    ``flush`` 时按 reasoning 输出。
    """

    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._buffer = ""
        self._in_reasoning = False

    @staticmethod
    def _emit(out: list[tuple[str, str]], kind: str, text: str) -> None:
        if text:
            out.append((kind, text))

    @staticmethod
    def _partial_suffix_len(text: str, tag: str) -> int:
        """text 结尾有多长是 tag 的前缀（最长 len(tag)-1）。"""
        lowered = text.lower()
        for size in range(min(len(lowered), len(tag) - 1), 0, -1):
            if tag.startswith(lowered[-size:]):
                return size
        return 0

    def feed(self, text: str) -> list[tuple[str, str]]:
        if text:
            self._buffer += str(text)
        out: list[tuple[str, str]] = []
        while self._buffer:
            lowered = self._buffer.lower()
            if self._in_reasoning:
                index = lowered.find(self.CLOSE_TAG)
                if index >= 0:
                    self._emit(out, "reasoning", self._buffer[:index])
                    self._buffer = self._buffer[index + len(self.CLOSE_TAG):]
                    self._in_reasoning = False
                    continue
                keep = self._partial_suffix_len(self._buffer, self.CLOSE_TAG)
                emit_len = len(self._buffer) - keep
                if emit_len > 0:
                    self._emit(out, "reasoning", self._buffer[:emit_len])
                    self._buffer = self._buffer[emit_len:]
                break

            open_index = lowered.find(self.OPEN_TAG)
            close_index = lowered.find(self.CLOSE_TAG)
            if open_index >= 0 and (close_index < 0 or open_index < close_index):
                self._emit(out, "content", self._buffer[:open_index])
                self._buffer = self._buffer[open_index + len(self.OPEN_TAG):]
                self._in_reasoning = True
                continue
            if close_index >= 0:
                # 思维链之外的孤立闭合标签直接丢弃。
                self._emit(out, "content", self._buffer[:close_index])
                self._buffer = self._buffer[close_index + len(self.CLOSE_TAG):]
                continue
            keep = max(
                self._partial_suffix_len(self._buffer, self.OPEN_TAG),
                self._partial_suffix_len(self._buffer, self.CLOSE_TAG),
            )
            emit_len = len(self._buffer) - keep
            if emit_len > 0:
                self._emit(out, "content", self._buffer[:emit_len])
                self._buffer = self._buffer[emit_len:]
            break
        return out

    def flush(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self._buffer:
            self._emit(out, "reasoning" if self._in_reasoning else "content", self._buffer)
            self._buffer = ""
        self._in_reasoning = False
        return out


def strip_think_tags(text: str) -> tuple[str, str]:
    """从完整文本中拆出 ``(clean_content, reasoning_text)``。"""
    splitter = ThinkTagSplitter()
    pieces = splitter.feed(text or "")
    pieces.extend(splitter.flush())
    content = "".join(value for kind, value in pieces if kind == "content")
    reasoning = "".join(value for kind, value in pieces if kind == "reasoning")
    return content.strip(), reasoning.strip()


_DIALECT_DEFAULT = "deepseek"
_VALID_THINKING_MODES = {"default", "enabled", "disabled"}
_VALID_REASONING_EFFORTS = {"low", "medium", "high"}


def _is_strict_reasoning_model(model: str) -> bool:
    """o1/o3/o4 与 deepseek-reasoner 这类不接受 temperature 的模型。"""
    name = str(model or "").strip().lower()
    if not name:
        return False
    last = name.rsplit("/", 1)[-1]
    if "deepseek-reasoner" in last:
        return True
    return re.search(r"(?<![a-z0-9])o[134](?![a-z0-9])", name) is not None


def detect_thinking_dialect(base_url: str, model: str, configured: str = "auto") -> str:
    """根据 base_url / model 推断思考参数方言；configured 非 auto 时优先。"""
    configured_value = str(configured or "auto").strip().lower()
    if configured_value and configured_value != "auto":
        return configured_value

    url_text = str(base_url or "").lower()
    model_text = str(model or "").lower()

    # 网关/官方域名优先于模型名：例如 openrouter.ai 上的 deepseek 模型仍走 OpenRouter 方言。
    if "dashscope.aliyuncs.com" in url_text:
        return "dashscope"
    if "openrouter.ai" in url_text:
        return "openrouter"
    if "api.openai.com" in url_text or "generativelanguage.googleapis.com" in url_text:
        return "openai"
    if "deepseek.com" in url_text or "ark.cn" in url_text or "bigmodel.cn" in url_text:
        return "deepseek"

    if "qwen3" in model_text or "qwq" in model_text:
        return "dashscope"
    if any(
        token in model_text
        for token in (
            "deepseek.com",
            "deepseek-reasoner",
            "deepseek-r1",
            "deepseek-v3.2",
            "deepseek-v4",
            "ark.cn",
            "bigmodel.cn",
            "glm-4.5",
            "doubao",
        )
    ):
        return "deepseek"
    if re.search(r"(?<![a-z0-9])(o1|o3|o4|gpt-5)(?![a-z0-9])", model_text):
        return "openai"
    return _DIALECT_DEFAULT


def build_thinking_payload(
    config: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """按方言构造思考参数。不修改 config；thinking_mode=default 时不发任何思考参数。"""
    overrides = overrides if isinstance(overrides, dict) else {}

    def pick(key: str, fallback: Any) -> Any:
        if key in overrides and overrides[key] is not None:
            return overrides[key]
        value = config.get(key)
        return fallback if value is None else value

    mode = str(pick("thinking_mode", "default") or "default").strip().lower()
    if mode not in _VALID_THINKING_MODES:
        mode = "default"
    effort = str(pick("reasoning_effort", "medium") or "medium").strip().lower()
    if effort not in _VALID_REASONING_EFFORTS:
        effort = "medium"
    configured_dialect = str(pick("thinking_dialect", "auto") or "auto")
    dialect = detect_thinking_dialect(
        str(config.get("base_url") or ""),
        str(config.get("model") or ""),
        configured_dialect,
    ).strip().lower()
    if dialect not in {"dashscope", "deepseek", "openai", "openrouter"}:
        dialect = _DIALECT_DEFAULT

    if mode == "default" or configured_dialect.strip().lower() == "none" or dialect == "none":
        return {}, False

    if mode == "enabled":
        if dialect == "dashscope":
            return {"enable_thinking": True}, True
        if dialect == "deepseek":
            return {"thinking": {"type": "enabled"}}, True
        if dialect == "openai":
            return {"reasoning_effort": effort}, True
        return {"reasoning": {"enabled": True, "effort": effort}}, True

    # mode == "disabled"
    if dialect == "dashscope":
        return {"enable_thinking": False}, False
    if dialect == "deepseek":
        return {"thinking": {"type": "disabled"}}, False
    if dialect == "openai":
        return {}, False
    return {"reasoning": {"enabled": False}}, False


def compute_dynamic_timeout(
    config: dict[str, Any],
    messages: list[dict[str, str]],
    thinking_enabled: bool,
) -> float:
    """按输入长度与是否开启思考动态放大超时，上限 900 秒。"""
    base_timeout = float(config.get("timeout_seconds") or 180)
    total_chars = sum(len(str(message.get("content") or "")) for message in messages)
    scale = 60.0 if thinking_enabled else 20.0
    return min(900.0, max(base_timeout, 90.0 + (total_chars / 1000.0) * scale))


class BaseProvider:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.id = str(config.get("id") or "provider")

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> str:  # pragma: no cover - 抽象接口
        raise NotImplementedError

    def complete_with_reasoning(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> CompletionResult:
        content = self.complete(messages, overrides=overrides)
        return CompletionResult(content=str(content or "").strip())

    def stream_complete(
        self,
        messages: list[dict[str, str]],
        *,
        on_reasoning: Callable[[str], None] | None = None,
        on_content: Callable[[str], None] | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> CompletionResult:
        """没有原生流式的 Provider 回退：调用一次完整请求并各回调一次。"""
        result = self.complete_with_reasoning(messages, overrides=overrides)
        if result.reasoning and on_reasoning is not None:
            on_reasoning(result.reasoning)
        if result.content and on_content is not None:
            on_content(result.content)
        return result

    def list_models(self) -> dict[str, Any]:
        raise ProviderError(
            "当前供应商类型不支持远程获取模型列表，请手动填写模型名称。",
            code="unsupported_provider",
        )

    def test(self) -> str:
        return self.complete([{"role": "user", "content": "请只回复两个字母：OK"}])[:500]


class MockProvider(BaseProvider):
    """完全离线的本地演示 Provider：用现有规则引擎修正文本。"""

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self._engine = ProofreadEngine(DictionaryStore(load_user=False))

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> str:
        content = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                content = str(message.get("content") or "")
                break
        matches = list(BLOCK_TAG_RE.finditer(content))
        if not matches:
            return content
        pieces: list[str] = []
        last = 0
        for match in matches:
            index = match.group(1)
            text = match.group(2)
            issues = self._engine.check(text)
            fixed, _ = apply_fixes(text, issues)
            pieces.append(content[last : match.start()])
            pieces.append(f"<p{index}>{fixed}</p{index}>")
            last = match.end()
        pieces.append(content[last:])
        return "".join(pieces)

    def list_models(self) -> dict[str, Any]:
        return {
            "endpoint": "local://mock",
            "models": [
                {
                    "id": "zhproof-mock",
                    "owned_by": "zhproof",
                    "display_name": "本地规则引擎（离线演示）",
                }
            ],
        }

    def test(self) -> str:
        return "OK（本地 Mock）"


class _HttpStatusError(Exception):
    """内部使用：保留 HTTP 状态与响应体，便于 400 参数回退重试。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


def _strip_unsupported_params(payload: dict[str, Any], detail: str) -> dict[str, Any] | None:
    """HTTP 400 响应体提到不支持的思考/温度/长度参数时，返回去掉这些参数的新 payload。"""
    text = str(detail or "").lower()
    keys: list[str] = []
    if "temperature" in text:
        keys.append("temperature")
    if "enable_thinking" in text:
        keys.append("enable_thinking")
    if "thinking" in text:
        keys.append("thinking")
    if "reasoning_effort" in text:
        keys.append("reasoning_effort")
    if "reasoning" in text:
        keys.append("reasoning")
    if "max_tokens" in text:
        keys.append("max_tokens")
    if "max_completion_tokens" in text:
        keys.append("max_completion_tokens")
    stripped = copy.deepcopy(payload)
    removed = False
    for key in keys:
        if key in stripped:
            del stripped[key]
            removed = True
    return stripped if removed else None


def _extract_error_message(error_obj: Any) -> str:
    if isinstance(error_obj, dict):
        message = error_obj.get("message") or error_obj.get("error") or ""
        if message:
            return str(message)
        return json.dumps(error_obj, ensure_ascii=False)[:300]
    return str(error_obj)[:300]


_CONTENT_FILTER_RE = re.compile(
    r"inappropriate\s+content|data_?inspection_?failed|content[_\s-]?filter"
    r"|content\s+management\s+policy|safety[_\s-]?check|sensitive\s+content"
    r"|moderation|内容安全|敏感内容|审核不通过|风控拦截",
    re.I,
)


def is_content_filter_error(exc_or_text: Any) -> bool:
    """判断异常或错误信息是否属于上游模型服务的内容安全审核拦截。"""
    if exc_or_text is None:
        return False
    if str(getattr(exc_or_text, "code", "") or "").strip().lower() == "content_filter":
        return True
    return bool(_CONTENT_FILTER_RE.search(str(exc_or_text)))


def format_content_filter_hint(raw_error: str = "") -> str:
    """生成面向用户的中文内容安全审核拦截提示。"""
    base = "模型服务触发内容安全审核拦截（通常因医学/专业词汇或敏感表述误判，可尝试切换其他模型或关闭深度思考）"
    detail = str(raw_error or "").strip()
    if detail and detail not in base:
        return f"{base}：{detail[:200]}"
    return base


def _format_empty_content_error(
    *,
    finish_reason: str = "",
    reasoning: str = "",
    usage: dict[str, Any] | None = None,
    max_tokens: Any = None,
) -> str:
    usage_dict = usage if isinstance(usage, dict) else {}
    completion_tokens = usage_dict.get("completion_tokens")
    details = usage_dict.get("completion_tokens_details")
    reasoning_tokens = (
        details.get("reasoning_tokens")
        if isinstance(details, dict)
        else None
    )
    if reasoning_tokens is None:
        reasoning_tokens = usage_dict.get("completion_thinking_tokens")

    stats_parts: list[str] = []
    if finish_reason:
        stats_parts.append(f"finish_reason={finish_reason}")
    if max_tokens is not None and not isinstance(max_tokens, bool):
        try:
            mt_int = int(max_tokens)
            if mt_int > 0:
                stats_parts.append(f"max_tokens={mt_int}")
        except (TypeError, ValueError):
            pass
    if reasoning:
        stats_parts.append(f"思考 {len(reasoning)} 字")
    if completion_tokens is not None:
        stats_parts.append(f"completion_tokens={completion_tokens}")
    if reasoning_tokens is not None:
        stats_parts.append(f"reasoning_tokens={reasoning_tokens}")

    if finish_reason == "content_filter":
        return "模型输出被内容安全审核拦截（finish_reason=content_filter）"
    if finish_reason == "length":
        meta = "，".join(stats_parts)
        return (
            f"模型返回了空内容：思考或输出触及长度上限（{meta}）。"
            "请在「设置 → AI 供应商」中将 Max Tokens 留空（不限制）或调大，"
            "也可调低 Effort 或关闭 DeepThink。"
        )
    if reasoning:
        meta = "，".join(stats_parts)
        return (
            f"模型返回了空内容：仅返回了思考过程而无最终正文（{meta}）。"
            "请重试，或检查 Max Tokens 与 DeepThink 设置。"
        )
    if finish_reason:
        return f"模型返回了空内容（finish_reason={finish_reason}）"
    return "模型返回了空内容"


def _text_from_field(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            str(part.get("text", "")) for part in value if isinstance(part, dict)
        )
    return ""


class _StrippingEmitter:
    """流式回调用的去首尾空白发射器：合并结果与最终 strip 后的结果一致。"""

    def __init__(self, callback: Callable[[str], None] | None) -> None:
        self._callback = callback
        self._pending = ""
        self._started = False

    def push(self, text: str) -> None:
        if not text or self._callback is None:
            return
        if not self._started:
            text = text.lstrip()
            if not text:
                return
            self._started = True
        combined = self._pending + text
        core = combined.rstrip()
        if core:
            self._pending = combined[len(core):]
            self._callback(core)
        else:
            self._pending = combined


class OpenAICompatibleProvider(BaseProvider):
    """OpenAI /chat/completions 兼容协议（含思考、SSE 流式与 400 参数回退）。"""

    def _endpoint(self) -> tuple[str, str]:
        base_url = str(self.config.get("base_url") or "").strip()
        if not base_url:
            raise ProviderError("未设置 base_url")
        model = str(self.config.get("model") or "").strip()
        if not model:
            raise ProviderError("未设置 model")
        chat_path = str(self.config.get("chat_path") or "/chat/completions").strip()
        url = (
            chat_path
            if chat_path.startswith(("http://", "https://"))
            else base_url.rstrip("/") + "/" + chat_path.lstrip("/")
        )
        return url, model

    def _models_urls(self) -> list[str]:
        base_url = str(self.config.get("base_url") or "").strip()
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ProviderError(
                "配置错误：请填写有效的 Base URL（需以 http:// 或 https:// 开头）。",
                code="invalid_config",
            )
        models_path = str(self.config.get("models_path") or "/models").strip() or "/models"
        if models_path.startswith(("http://", "https://")):
            return [models_path]
        primary = base_url.rstrip("/") + "/" + models_path.lstrip("/")
        urls = [primary]
        if (
            models_path.lstrip("/") == "models"
            and not base_url.rstrip("/").endswith("/v1")
        ):
            fallback = base_url.rstrip("/") + "/v1/models"
            if fallback not in urls:
                urls.append(fallback)
        return urls

    @staticmethod
    def _format_http_detail(detail: str) -> str:
        text = str(detail or "").strip()
        if not text:
            return ""
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                if "error" in parsed:
                    return _extract_error_message(parsed["error"])[:200]
                if "message" in parsed:
                    return _extract_error_message(parsed["message"])[:200]
        except json.JSONDecodeError:
            pass
        return re.sub(r"\s+", " ", text)[:200]

    def _get_json_once(self, url: str, timeout: float) -> Any:
        headers = self._headers("application/json")
        headers.pop("Content-Type", None)
        host = urlparse(url).netloc or url
        if httpx is not None:
            try:
                with _make_httpx_client(timeout) as client:
                    response = client.get(url, headers=headers)
            except httpx.TimeoutException as exc:
                raise ProviderError(
                    f"获取模型列表超时（{timeout:.0f}s）：请检查网络或服务响应。",
                    code="timeout",
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderError(
                    f"无法连接模型服务（{host}）：{exc}",
                    code="network_error",
                ) from exc
            if response.status_code >= 400:
                raise _HttpStatusError(response.status_code, response.text[:800])
            text = response.text
        else:
            request = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    text = response.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
                raise _HttpStatusError(exc.code, detail) from exc
            except urllib.error.URLError as exc:
                raise ProviderError(
                    f"无法连接模型服务（{host}）：{exc.reason}",
                    code="network_error",
                ) from exc
            except TimeoutError as exc:
                raise ProviderError(
                    f"获取模型列表超时（{timeout:.0f}s）：请检查网络或服务响应。",
                    code="timeout",
                ) from exc
            except OSError as exc:
                raise ProviderError(
                    f"无法连接模型服务（{host}）：{exc}",
                    code="network_error",
                ) from exc
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "返回格式异常：接口返回的不是 JSON，请检查 Base URL 或手动添加模型。",
                code="parse_error",
            ) from exc

    @staticmethod
    def _parse_models_payload(data: Any) -> list[dict[str, Any]]:
        raw_items: Any = None
        if isinstance(data, dict):
            if isinstance(data.get("data"), list):
                raw_items = data["data"]
            elif isinstance(data.get("models"), list):
                raw_items = data["models"]
        elif isinstance(data, list):
            raw_items = data
        if raw_items is None:
            raise ProviderError(
                "返回格式异常：接口未返回有效的模型列表 JSON，请检查 Base URL 或手动添加模型。",
                code="parse_error",
            )
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in raw_items:
            model_id = ""
            owned_by = ""
            display_name = ""
            created: Any = None
            if isinstance(entry, str):
                model_id = entry.strip()
            elif isinstance(entry, dict):
                model_id = str(
                    entry.get("id")
                    or entry.get("name")
                    or entry.get("model")
                    or ""
                ).strip()
                owned_by = str(
                    entry.get("owned_by")
                    or entry.get("publisher")
                    or entry.get("provider")
                    or ""
                ).strip()
                raw_display = str(
                    entry.get("display_name") or entry.get("name") or ""
                ).strip()
                if raw_display and raw_display != model_id:
                    display_name = raw_display
                created = entry.get("created")
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            item: dict[str, Any] = {"id": model_id}
            if owned_by:
                item["owned_by"] = owned_by
            if display_name:
                item["display_name"] = display_name
            if created is not None:
                item["created"] = created
            models.append(item)
        models.sort(key=lambda m: m["id"].lower())
        return models

    def list_models(self) -> dict[str, Any]:
        urls = self._models_urls()
        try:
            raw_timeout = float(self.config.get("timeout_seconds") or 30)
        except (TypeError, ValueError):
            raw_timeout = 30.0
        timeout = min(max(raw_timeout, 5.0), 30.0)
        used_url = urls[0]
        data: Any = None
        for idx, url in enumerate(urls):
            used_url = url
            try:
                data = self._get_json_once(url, timeout)
                break
            except _HttpStatusError as exc:
                if exc.status_code == 404 and idx + 1 < len(urls):
                    continue
                detail = self._format_http_detail(exc.detail)
                suffix = f"（{detail}）" if detail else ""
                if exc.status_code == 401:
                    raise ProviderError(
                        f"鉴权失败（HTTP 401）：API 密钥无效、已过期或未填写，请检查 API 密钥与环境变量。{suffix}",
                        code="auth_error",
                        status_code=401,
                    ) from exc
                if exc.status_code == 403:
                    raise ProviderError(
                        f"权限不足（HTTP 403）：当前 API 密钥无权访问模型列表接口。{suffix}",
                        code="auth_error",
                        status_code=403,
                    ) from exc
                if exc.status_code == 404:
                    raise ProviderError(
                        f"模型列表接口不存在（HTTP 404）：{url}。请检查 Base URL 或手动添加模型名称。",
                        code="not_found",
                        status_code=404,
                    ) from exc
                if exc.status_code == 429:
                    raise ProviderError(
                        f"请求过于频繁或账户额度不足（HTTP 429），请稍后重试。{suffix}",
                        code="rate_limit",
                        status_code=429,
                    ) from exc
                if 500 <= exc.status_code < 600:
                    raise ProviderError(
                        f"上游模型服务异常（HTTP {exc.status_code}），请稍后重试。{suffix}",
                        code="server_error",
                        status_code=exc.status_code,
                    ) from exc
                raise ProviderError(
                    f"配置或请求参数错误（HTTP {exc.status_code}）：{detail or '请检查网关配置'}",
                    code="http_error",
                    status_code=exc.status_code,
                ) from exc
        models = self._parse_models_payload(data)
        return {"endpoint": used_url, "models": models}

    def _headers(self, accept: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": accept}
        api_key = _resolve_api_key(self.config)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        extra_headers = self.config.get("headers") or {}
        if isinstance(extra_headers, dict):
            headers.update({str(key): str(value) for key, value in extra_headers.items()})
        return headers

    def _build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None,
        stream: bool,
    ) -> tuple[dict[str, Any], bool]:
        model = str(self.config.get("model") or "").strip()
        if not model:
            raise ProviderError("未设置 model")
        thinking_params, thinking_enabled = build_thinking_payload(self.config, overrides)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": stream,
        }
        temperature = self.config.get("temperature")
        if temperature is not None and not (
            thinking_enabled and _is_strict_reasoning_model(model)
        ):
            payload["temperature"] = float(temperature)
        raw_max_tokens = (
            overrides["max_tokens"]
            if isinstance(overrides, dict) and "max_tokens" in overrides
            else self.config.get("max_tokens")
        )
        if raw_max_tokens is not None and not isinstance(raw_max_tokens, bool) and str(raw_max_tokens).strip() != "":
            try:
                max_tokens_val = int(raw_max_tokens)
            except (TypeError, ValueError):
                max_tokens_val = 0
            if max_tokens_val > 0:
                payload["max_tokens"] = max_tokens_val
        extra_body = self.config.get("extra_body")
        if isinstance(extra_body, dict):
            for key, value in copy.deepcopy(extra_body).items():
                if key in {"model", "messages", "stream"}:
                    continue
                payload[key] = value
        for key, value in thinking_params.items():
            payload[key] = copy.deepcopy(value)
        return payload, thinking_enabled

    def _post_json_once(self, url: str, payload: dict[str, Any], timeout: float) -> Any:
        headers = self._headers("application/json")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if httpx is not None:
            try:
                with _make_httpx_client(timeout) as client:
                    response = client.post(url, content=body, headers=headers)
            except httpx.TimeoutException as exc:
                raise ProviderError(f"模型请求超时（{timeout}s）") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(f"无法连接模型服务：{exc}") from exc
            if response.status_code >= 400:
                raise _HttpStatusError(response.status_code, response.text[:800])
            text = response.text
        else:
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    text = response.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
                raise _HttpStatusError(exc.code, detail) from exc
            except urllib.error.URLError as exc:
                raise ProviderError(f"无法连接模型服务：{exc.reason}") from exc
            except TimeoutError as exc:
                raise ProviderError(f"模型请求超时（{timeout}s）") from exc
            except OSError as exc:
                raise ProviderError(f"无法连接模型服务：{exc}") from exc
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"模型返回的不是 JSON：{text[:300]}") from exc

    def _post_json_with_payload(
        self, url: str, payload: dict[str, Any], timeout: float
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        current = payload
        data: Any = None
        for attempt in range(2):
            try:
                data = self._post_json_once(url, current, timeout)
                break
            except _HttpStatusError as exc:
                retry_payload = (
                    _strip_unsupported_params(current, exc.detail)
                    if exc.status_code == 400
                    else None
                )
                if attempt == 0 and retry_payload is not None:
                    current = retry_payload
                    continue
                raise ProviderError(
                    f"API 返回 HTTP {exc.status_code}：{exc.detail}",
                    code="content_filter" if is_content_filter_error(exc.detail) else "",
                ) from exc
        if not isinstance(data, dict):
            preview = json.dumps(data, ensure_ascii=False)[:300]
            raise ProviderError(f"模型返回格式异常：{preview}")
        return data, current

    def _post_json(self, url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        data, _effective = self._post_json_with_payload(url, payload, timeout)
        return data

    def _extract_completion_parts(
        self, data: dict[str, Any]
    ) -> tuple[str, str, dict[str, Any], str]:
        """解析完整 JSON 响应，返回 ``(content, reasoning, usage, finish_reason)``。"""
        choices = data.get("choices") or []
        if data.get("error") and not choices:
            err_msg = _extract_error_message(data["error"])
            raise ProviderError(
                f"模型服务返回错误：{err_msg}",
                code="content_filter" if is_content_filter_error(err_msg) else "",
            )
        if not isinstance(choices, list) or not choices:
            preview = json.dumps(data, ensure_ascii=False)[:300]
            raise ProviderError(f"模型返回缺少 choices：{preview}")
        first = choices[0] if isinstance(choices[0], dict) else {}
        finish_reason = str(first.get("finish_reason") or "").strip()
        message = first.get("message")
        if not isinstance(message, dict):
            message = first.get("delta") if isinstance(first.get("delta"), dict) else {}
        content_text = _text_from_field(message.get("content"))
        content, inline_reasoning = strip_think_tags(content_text)
        reasoning_parts: list[str] = []
        seen_reasoning: set[str] = set()
        for key in ("reasoning_content", "reasoning"):
            value = _text_from_field(message.get(key)).strip()
            if value and value not in seen_reasoning:
                seen_reasoning.add(value)
                reasoning_parts.append(value)
        if inline_reasoning and inline_reasoning not in seen_reasoning:
            reasoning_parts.append(inline_reasoning)
        usage = data.get("usage")
        return (
            content.strip(),
            "\n".join(reasoning_parts).strip(),
            copy.deepcopy(usage) if isinstance(usage, dict) else {},
            finish_reason,
        )

    def _parse_completion_data(
        self, data: dict[str, Any], *, sent_max_tokens: Any = None
    ) -> CompletionResult:
        """解析非流式（或流式接口返回的完整 JSON）响应。"""
        content, reasoning, usage, finish_reason = self._extract_completion_parts(data)
        if not content:
            raise ProviderError(
                _format_empty_content_error(
                    finish_reason=finish_reason,
                    reasoning=reasoning,
                    usage=usage,
                    max_tokens=sent_max_tokens,
                ),
                code="content_filter" if finish_reason == "content_filter" else "",
            )
        return CompletionResult(
            content=content,
            reasoning=reasoning,
            usage=usage,
            finish_reason=finish_reason,
        )

    def complete_with_reasoning(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> CompletionResult:
        url, _model = self._endpoint()
        current, thinking_enabled = self._build_payload(
            messages, overrides=overrides, stream=False
        )
        timeout = compute_dynamic_timeout(self.config, messages, thinking_enabled)
        for length_attempt in range(2):
            data, effective = self._post_json_with_payload(url, current, timeout)
            content, reasoning, usage, finish_reason = self._extract_completion_parts(data)
            if content:
                return CompletionResult(
                    content=content,
                    reasoning=reasoning,
                    usage=usage,
                    finish_reason=finish_reason,
                )
            if (
                length_attempt == 0
                and finish_reason == "length"
                and "max_tokens" in effective
            ):
                current = dict(effective)
                current.pop("max_tokens", None)
                continue
            raise ProviderError(
                _format_empty_content_error(
                    finish_reason=finish_reason,
                    reasoning=reasoning,
                    usage=usage,
                    max_tokens=effective.get("max_tokens"),
                )
            )
        raise ProviderError("模型返回了空内容")

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> str:
        return self.complete_with_reasoning(messages, overrides=overrides).content

    @staticmethod
    def _consume_sse_lines(
        lines: Any,
        on_data: Callable[[str], bool],
    ) -> None:
        data_lines: list[str] = []
        for raw in lines:
            line = (
                raw.rstrip("\r\n")
                if isinstance(raw, str)
                else raw.decode("utf-8", errors="replace").rstrip("\r\n")
            )
            if not line.strip():
                if data_lines:
                    payload_text = "\n".join(data_lines)
                    data_lines = []
                    if on_data(payload_text):
                        return
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                value = line[5:]
                if value.startswith(" "):
                    value = value[1:]
                data_lines.append(value)
            # event: / id: / retry: 等字段对文本增量无意义，忽略。
        if data_lines:
            on_data("\n".join(data_lines))

    def _stream_once(
        self,
        url: str,
        payload: dict[str, Any],
        timeout: float,
        *,
        on_data: Callable[[str], bool],
        on_text: Callable[[str], None],
    ) -> None:
        headers = self._headers("text/event-stream")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if httpx is not None:
            try:
                with _make_httpx_client(timeout) as client:
                    with client.stream("POST", url, content=body, headers=headers) as response:
                        if response.status_code >= 400:
                            detail = response.read().decode("utf-8", errors="replace")[:800]
                            raise _HttpStatusError(response.status_code, detail)
                        content_type = str(response.headers.get("content-type") or "").lower()
                        if "text/event-stream" in content_type:
                            self._consume_sse_lines(response.iter_lines(), on_data)
                            return
                        text = response.read().decode("utf-8", errors="replace")
                        on_text(text)
                        return
            except (_HttpStatusError, ProviderError):
                raise
            except httpx.TimeoutException as exc:
                raise ProviderError(f"模型请求超时（{timeout}s）") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(f"无法连接模型服务：{exc}") from exc
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                content_type = str(response.headers.get("Content-Type") or "").lower()
                if "text/event-stream" in content_type:
                    self._consume_sse_lines(response, on_data)
                    return
                text = response.read().decode("utf-8", errors="replace")
                on_text(text)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:800]
            raise _HttpStatusError(exc.code, detail) from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"无法连接模型服务：{exc.reason}") from exc
        except TimeoutError as exc:
            raise ProviderError(f"模型请求超时（{timeout}s）") from exc
        except OSError as exc:
            raise ProviderError(f"无法连接模型服务：{exc}") from exc

    def stream_complete(
        self,
        messages: list[dict[str, str]],
        *,
        on_reasoning: Callable[[str], None] | None = None,
        on_content: Callable[[str], None] | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> CompletionResult:
        url, _model = self._endpoint()
        current, thinking_enabled = self._build_payload(
            messages, overrides=overrides, stream=True
        )
        timeout = compute_dynamic_timeout(self.config, messages, thinking_enabled)

        all_reasoning_parts: list[str] = []
        reasoning_emitter = _StrippingEmitter(on_reasoning)

        for length_attempt in range(2):
            content_parts: list[str] = []
            attempt_reasoning_parts: list[str] = []
            usage: dict[str, Any] = {}
            finish_reason = ""
            splitter = ThinkTagSplitter()
            content_emitter = _StrippingEmitter(on_content)

            def emit_reasoning(text: str) -> None:
                if not text:
                    return
                all_reasoning_parts.append(text)
                attempt_reasoning_parts.append(text)
                reasoning_emitter.push(text)

            def emit_content(text: str) -> None:
                if not text:
                    return
                content_parts.append(text)
                content_emitter.push(text)

            def feed_content(text: str) -> None:
                for kind, piece in splitter.feed(text):
                    if kind == "reasoning":
                        emit_reasoning(piece)
                    else:
                        emit_content(piece)

            def handle_chunk(chunk: Any) -> None:
                nonlocal usage, finish_reason
                if not isinstance(chunk, dict):
                    return
                chunk_usage = chunk.get("usage")
                if isinstance(chunk_usage, dict):
                    usage = copy.deepcopy(chunk_usage)
                choices = chunk.get("choices")
                if chunk.get("error") and not choices:
                    err_msg = _extract_error_message(chunk["error"])
                    raise ProviderError(
                        f"模型服务返回错误：{err_msg}",
                        code="content_filter" if is_content_filter_error(err_msg) else "",
                    )
                if not isinstance(choices, list):
                    return
                for choice in choices:
                    if not isinstance(choice, dict):
                        continue
                    choice_finish = str(choice.get("finish_reason") or "").strip()
                    if choice_finish:
                        finish_reason = choice_finish
                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        delta = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                    seen_delta_reasoning: set[str] = set()
                    for key in ("reasoning_content", "reasoning"):
                        value = _text_from_field(delta.get(key))
                        if value and value not in seen_delta_reasoning:
                            seen_delta_reasoning.add(value)
                            emit_reasoning(value)
                    content_value = _text_from_field(delta.get("content"))
                    if content_value:
                        feed_content(content_value)

            def handle_data(data_text: str) -> bool:
                stripped = data_text.strip()
                if not stripped:
                    return False
                if stripped == "[DONE]":
                    return True
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    # 兼容：多个单行 data 被合并，或服务器省略了事件间空行。
                    handled = False
                    for line in stripped.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        if line == "[DONE]":
                            return True
                        try:
                            obj_line = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        handled = True
                        handle_chunk(obj_line)
                    if not handled:
                        raise ProviderError(f"模型返回了无法解析的流数据：{stripped[:300]}")
                    return False
                handle_chunk(obj)
                return False

            def handle_text(text: str) -> None:
                nonlocal usage, finish_reason
                stripped = text.strip()
                if not stripped:
                    raise ProviderError("模型返回了空内容")
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    # Content-Type 标错但实际是 SSE 文本时的兜底。
                    data_lines: list[str] = []
                    for raw_line in stripped.splitlines():
                        line = raw_line.strip()
                        if not line:
                            if data_lines:
                                handle_data("\n".join(data_lines))
                                data_lines = []
                            continue
                        if line.startswith("data:"):
                            value = line[5:].strip()
                            data_lines.append(value)
                        elif line == "[DONE]":
                            return
                    if data_lines:
                        handle_data("\n".join(data_lines))
                    return
                if not isinstance(obj, dict):
                    raise ProviderError(f"模型返回格式异常：{stripped[:300]}")
                parsed_content, parsed_reasoning, parsed_usage, parsed_finish = (
                    self._extract_completion_parts(obj)
                )
                usage = copy.deepcopy(parsed_usage)
                finish_reason = parsed_finish
                emit_reasoning(parsed_reasoning)
                emit_content(parsed_content)

            for attempt in range(2):
                try:
                    self._stream_once(
                        url,
                        current,
                        timeout,
                        on_data=handle_data,
                        on_text=handle_text,
                    )
                    break
                except _HttpStatusError as exc:
                    retry_payload = (
                        _strip_unsupported_params(current, exc.detail)
                        if exc.status_code == 400
                        else None
                    )
                    if attempt == 0 and retry_payload is not None:
                        current = retry_payload
                        continue
                    raise ProviderError(f"API 返回 HTTP {exc.status_code}：{exc.detail}") from exc

            for kind, piece in splitter.flush():
                if kind == "reasoning":
                    emit_reasoning(piece)
                else:
                    emit_content(piece)

            content = "".join(content_parts).strip()
            reasoning = "".join(all_reasoning_parts).strip()
            attempt_reasoning = "".join(attempt_reasoning_parts).strip()
            if content:
                return CompletionResult(
                    content=content,
                    reasoning=reasoning,
                    usage=usage,
                    finish_reason=finish_reason,
                )
            if (
                length_attempt == 0
                and finish_reason == "length"
                and "max_tokens" in current
            ):
                old_limit = current.pop("max_tokens", None)
                notice = (
                    f"\n\n[提示：思考过程已触及 max_tokens={old_limit} 上限，"
                    "已自动取消 max_tokens 限制并重试…]\n\n"
                )
                all_reasoning_parts.append(notice)
                if callable(on_reasoning):
                    on_reasoning(notice)
                continue
            raise ProviderError(
                _format_empty_content_error(
                    finish_reason=finish_reason,
                    reasoning=attempt_reasoning or reasoning,
                    usage=usage,
                    max_tokens=current.get("max_tokens"),
                ),
                code="content_filter" if finish_reason == "content_filter" else "",
            )
        raise ProviderError("模型返回了空内容")


class _ACPProcess:
    """最小 ACP JSON-RPC stdio 客户端。"""

    def __init__(
        self,
        command: str,
        args: list[str],
        *,
        cwd: str | None,
        env: dict[str, str],
        timeout: float,
        permission_mode: str,
    ) -> None:
        self.command = command
        self.args = args
        self.cwd = cwd
        self.env = env
        self.timeout = timeout
        self.permission_mode = permission_mode
        self.process: subprocess.Popen[bytes] | None = None
        self._queue: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=80)
        self._next_id = 1
        self._lock = threading.Lock()

    def start(self) -> None:
        if not self.command:
            raise ProviderError("ACP provider 未设置 command")
        executable = shutil.which(self.command)
        if executable is None and not os.path.isfile(self.command):
            raise ProviderError(
                f"找不到 ACP 命令 {self.command!r}。请先安装对应 CLI，或在供应商配置中填写绝对路径。"
            )
        command = [executable or self.command, *self.args]
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd or None,
                env=self.env,
            )
        except OSError as exc:
            raise ProviderError(f"启动 ACP 进程失败：{exc}") from exc
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        try:
            for raw in iter(self.process.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict):
                    self._queue.put(message)
        except (OSError, ValueError):
            pass
        self._queue.put(None)

    def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        try:
            for raw in iter(self.process.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._stderr_tail.append(line)
        except (OSError, ValueError):
            pass

    def stderr_text(self) -> str:
        return " | ".join(list(self._stderr_tail)[-10:])

    def _send(self, message: dict[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise ProviderError("ACP 进程未启动")
        try:
            self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise ProviderError(f"写入 ACP 进程失败：{exc}；stderr={self.stderr_text()}") from exc

    def _handle_agent_request(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        method = str(message.get("method") or "")
        params = message.get("params") or {}
        if method == "session/request_permission":
            options = params.get("options") if isinstance(params, dict) else None
            option_id = "reject_once"
            if isinstance(options, list):
                for option in options:
                    if not isinstance(option, dict):
                        continue
                    kind = str(option.get("kind") or "")
                    if self.permission_mode == "allow":
                        if kind in {"allow_once", "allow_always"}:
                            option_id = str(option.get("optionId") or option_id)
                            break
                    else:
                        if kind in {"reject_once", "reject_always"} or "reject" in kind:
                            option_id = str(option.get("optionId") or option_id)
                            break
            self._send({"jsonrpc": "2.0", "id": request_id, "result": {"optionId": option_id}})
            return
        # 我们只做文本校对，不授予文件读写/终端权限。
        self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"zhproof 不支持客户端方法：{method}"},
            }
        )

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float | None = None,
        on_notification: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            request_id = self._next_id
            self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderError(f"ACP 请求 {method} 超时；stderr={self.stderr_text()}")
            try:
                message = self._queue.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                if self.process is not None and self.process.poll() is not None:
                    raise ProviderError(
                        f"ACP 进程已退出（{self.process.returncode}）；stderr={self.stderr_text()}"
                    )
                continue
            if message is None:
                raise ProviderError(f"ACP 进程已退出；stderr={self.stderr_text()}")
            if "id" in message and "method" in message:
                self._handle_agent_request(message)
                continue
            if "id" in message and ("result" in message or "error" in message):
                if message.get("id") != request_id:
                    continue
                if message.get("error"):
                    error = message["error"]
                    raise ProviderError(f"ACP 返回错误：{error}")
                result = message.get("result")
                return result if isinstance(result, dict) else {"result": result}
            if "method" in message:
                if on_notification and method == "session/prompt":
                    update = message.get("params", {}).get("update") if isinstance(message.get("params"), dict) else None
                    if isinstance(update, dict):
                        on_notification(update)
                continue

    def close(self) -> None:
        if self.process is None:
            return
        process = self.process
        try:
            if process.stdin:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.terminate()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for stream in (process.stdout, process.stderr):
            try:
                if stream:
                    stream.close()
            except (OSError, ValueError):
                pass


class ACPStdioProvider(BaseProvider):
    """通过 ACP（Agent Client Protocol）stdio 接入外部代理，如 OpenCode。"""

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.command = str(config.get("command") or "").strip()
        self.args = [str(item) for item in (config.get("args") or [])]
        self.cwd = str(config.get("cwd") or "").strip() or None
        self.model = str(config.get("model") or "").strip()
        self.timeout = float(config.get("timeout_seconds") or 300)
        self.permission_mode = str(config.get("permission_mode") or "deny")
        self.env = os.environ.copy()
        env_extra = config.get("env") or {}
        if isinstance(env_extra, dict):
            self.env.update({str(key): str(value) for key, value in env_extra.items()})

    def _prompt_text(self, messages: list[dict[str, str]]) -> str:
        parts: list[str] = []
        for message in messages:
            role = str(message.get("role") or "user")
            content = str(message.get("content") or "")
            prefix = {"system": "系统要求", "user": "任务", "assistant": "此前回复"}.get(role, role)
            parts.append(f"【{prefix}】\n{content}")
        return "\n\n".join(parts)

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        overrides: dict[str, Any] | None = None,
    ) -> str:
        process = _ACPProcess(
            self.command,
            self.args,
            cwd=self.cwd,
            env=self.env,
            timeout=self.timeout,
            permission_mode=self.permission_mode,
        )
        process.start()
        collected: list[str] = []

        def on_update(update: dict[str, Any]) -> None:
            kind = str(update.get("sessionUpdate") or update.get("type") or "")
            content = update.get("content")
            if kind == "agent_message_chunk":
                if isinstance(content, dict) and content.get("type") in (None, "text"):
                    collected.append(str(content.get("text") or ""))
                elif isinstance(content, str):
                    collected.append(content)
                elif isinstance(content, list):
                    collected.append(
                        "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
                    )

        try:
            process.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {"terminal": False},
                    "clientInfo": {"name": "zhproof", "title": "zhproof 校对助手", "version": "0.2.0"},
                },
            )
            session = process.request("session/new", {"cwd": self.cwd or os.getcwd(), "mcpServers": []})
            session_id = session.get("sessionId")
            if not session_id:
                raise ProviderError("ACP session/new 未返回 sessionId")
            if self.model:
                for method in ("session/set_model", "unstable_setSessionModel"):
                    try:
                        process.request(method, {"sessionId": session_id, "modelId": self.model}, timeout=30)
                        break
                    except ProviderError:
                        continue
            process.request(
                "session/prompt",
                {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": self._prompt_text(messages)}],
                },
                timeout=self.timeout,
                on_notification=on_update,
            )
        finally:
            process.close()
        text = "".join(collected).strip()
        if not text:
            raise ProviderError(
                "ACP 代理没有返回文本。请确认该 Agent 支持文本对话，或检查其权限/模型配置。"
            )
        return text

    def list_models(self) -> dict[str, Any]:
        raise ProviderError(
            "当前供应商类型不支持远程获取模型列表，请手动填写模型名称。",
            code="unsupported_provider",
        )

    def test(self) -> str:
        return self.complete([{"role": "user", "content": "请只回复两个字母：OK"}])[:500]


class OpenAIEmbeddingClient:
    """OpenAI 兼容 /embeddings 客户端：分批、按 index 排序。"""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = dict(config or {})

    def _endpoint(self) -> str:
        base_url = str(self.config.get("base_url") or "").strip()
        if not base_url:
            raise ProviderError("未设置 embedding.base_url")
        path = str(self.config.get("embeddings_path") or "/embeddings").strip()
        if path.startswith(("http://", "https://")):
            return path
        return base_url.rstrip("/") + "/" + path.lstrip("/")

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        api_key = _resolve_api_key(self.config)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        extra_headers = self.config.get("headers") or {}
        if isinstance(extra_headers, dict):
            headers.update({str(key): str(value) for key, value in extra_headers.items()})
        return headers

    def _post_batch(
        self,
        url: str,
        payload: dict[str, Any],
        timeout: float,
    ) -> Any:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self._headers()
        if httpx is not None:
            try:
                with _make_httpx_client(timeout) as client:
                    response = client.post(url, content=body, headers=headers)
            except httpx.TimeoutException as exc:
                raise ProviderError(f"Embedding 请求超时（{timeout}s）") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(f"无法连接 Embedding 服务：{exc}") from exc
            if response.status_code >= 400:
                raise ProviderError(
                    f"Embedding API 返回 HTTP {response.status_code}：{response.text[:800]}"
                )
            text = response.text
        else:
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    text = response.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:800]
                raise ProviderError(f"Embedding API 返回 HTTP {exc.code}：{detail}") from exc
            except urllib.error.URLError as exc:
                raise ProviderError(f"无法连接 Embedding 服务：{exc.reason}") from exc
            except TimeoutError as exc:
                raise ProviderError(f"Embedding 请求超时（{timeout}s）") from exc
            except OSError as exc:
                raise ProviderError(f"无法连接 Embedding 服务：{exc}") from exc
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Embedding 返回的不是 JSON：{text[:300]}") from exc

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        base_url = str(self.config.get("base_url") or "").strip()
        if not base_url:
            raise ProviderError("未设置 embedding.base_url")
        model = str(self.config.get("model") or "").strip()
        if not model:
            raise ProviderError("未设置 embedding.model")
        url = self._endpoint()
        timeout = float(self.config.get("timeout_seconds") or 60)
        try:
            batch_size = int(self.config.get("batch_size") or 16)
        except (TypeError, ValueError) as exc:
            raise ProviderError("embedding.batch_size 必须是正整数") from exc
        if batch_size < 1:
            batch_size = 1
        dimensions: int | None = None
        raw_dimensions = self.config.get("dimensions")
        if raw_dimensions is not None and str(raw_dimensions).strip() != "":
            try:
                dimensions = int(raw_dimensions)
            except (TypeError, ValueError) as exc:
                raise ProviderError("embedding.dimensions 必须是整数") from exc
        if dimensions is not None and dimensions <= 0:
            raise ProviderError("embedding.dimensions 必须是正整数")

        items = [str(text) for text in (texts or [])]
        if not items:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(items), batch_size):
            batch = items[start:start + batch_size]
            payload: dict[str, Any] = {"model": model, "input": batch}
            if dimensions is not None:
                payload["dimensions"] = dimensions
            data = self._post_batch(url, payload, timeout)
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                preview = json.dumps(data, ensure_ascii=False)[:300] if not isinstance(data, str) else data[:300]
                raise ProviderError(f"Embedding 返回格式异常（缺少 data）：{preview}")
            raw_items = data["data"]
            if len(raw_items) != len(batch):
                raise ProviderError(
                    f"Embedding 返回数量不匹配：期望 {len(batch)}，实际 {len(raw_items)}"
                )
            ordered: list[tuple[int, list[float]]] = []
            try:
                for index, item in enumerate(raw_items):
                    if not isinstance(item, dict):
                        raise ProviderError("Embedding 返回格式异常（data 项不是对象）")
                    order = item.get("index", index)
                    order_int = int(order) if order is not None else index
                    embedding = item.get("embedding")
                    if not isinstance(embedding, list):
                        raise ProviderError("Embedding 返回格式异常（缺少 embedding 数组）")
                    vector = [float(value) for value in embedding]
                    if not vector:
                        raise ProviderError("Embedding 返回格式异常（空向量）")
                    ordered.append((order_int, vector))
            except ProviderError:
                raise
            except (TypeError, ValueError) as exc:
                raise ProviderError(f"Embedding 返回格式异常：{exc}") from exc
            ordered.sort(key=lambda pair: pair[0])
            vectors.extend(vector for _order, vector in ordered)
        return vectors

    def test(self) -> dict[str, Any]:
        started = time.monotonic()
        vectors = self.embed_texts(["测试文本"])
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if not vectors or not vectors[0]:
            raise ProviderError("Embedding 返回了空向量")
        return {
            "ok": True,
            "model": str(self.config.get("model") or "").strip(),
            "dimensions": len(vectors[0]),
            "latency_ms": elapsed_ms,
        }


def build_provider(config: dict[str, Any]) -> BaseProvider:
    provider_type = str(config.get("type") or "")
    if provider_type == "mock":
        return MockProvider(config)
    if provider_type == "openai_compatible":
        return OpenAICompatibleProvider(config)
    if provider_type == "acp_stdio":
        return ACPStdioProvider(config)
    raise ProviderError(f"不支持的 provider.type：{provider_type!r}")
