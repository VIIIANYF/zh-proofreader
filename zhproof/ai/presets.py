"""内置 AI 供应商预设目录（OpenAI 兼容常见厂商与本地网关）。"""

from __future__ import annotations

import copy
import os
from typing import Any

PROVIDER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "deepseek",
        "type": "openai_compatible",
        "display_name": "DeepSeek（深度求索）",
        "short_name": "DeepSeek",
        "category": "china",
        "popular": True,
        "icon": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "DEEPSEEK_API_KEY",
        "default_model": "deepseek-reasoner",
        "recommended_models": ["deepseek-reasoner", "deepseek-chat"],
        "thinking_mode": "enabled",
        "reasoning_effort": "medium",
        "thinking_dialect": "deepseek",
        "timeout_seconds": 300,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "深度求索官方 OpenAI 兼容接口，支持 DeepSeek-R1/Reasoner 深度思考模式。",
    },
    {
        "id": "dashscope",
        "type": "openai_compatible",
        "display_name": "通义千问（阿里云百炼 DashScope）",
        "short_name": "通义千问",
        "category": "china",
        "popular": True,
        "icon": "dashscope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "DASHSCOPE_API_KEY",
        "default_model": "qwen-plus",
        "recommended_models": [
            "qwen-plus",
            "qwen-max",
            "qwen3-max",
            "qwq-plus",
            "qwen-turbo",
        ],
        "thinking_mode": "enabled",
        "reasoning_effort": "medium",
        "thinking_dialect": "dashscope",
        "timeout_seconds": 300,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "阿里云百炼兼容模式，支持 Qwen3 / QwQ 深度思考与长文本校对。",
    },
    {
        "id": "moonshot",
        "type": "openai_compatible",
        "display_name": "Kimi（月之暗面 Moonshot）",
        "short_name": "Kimi",
        "category": "china",
        "popular": True,
        "icon": "moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "MOONSHOT_API_KEY",
        "default_model": "kimi-k2-0711-preview",
        "recommended_models": [
            "kimi-k2-0711-preview",
            "moonshot-v1-32k",
            "moonshot-v1-128k",
        ],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "auto",
        "timeout_seconds": 240,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "月之暗面 Kimi 开放平台，适合长文稿与全文语境一致性审校。",
    },
    {
        "id": "zhipu",
        "type": "openai_compatible",
        "display_name": "智谱清言（GLM）",
        "short_name": "智谱 GLM",
        "category": "china",
        "popular": False,
        "icon": "zhipu",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "ZHIPU_API_KEY",
        "default_model": "glm-4.5",
        "recommended_models": ["glm-4.5", "glm-4-plus", "glm-4-air"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "deepseek",
        "timeout_seconds": 240,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "智谱开放平台 OpenAI 兼容接口，支持 GLM-4.5 等中文模型。",
    },
    {
        "id": "volcengine",
        "type": "openai_compatible",
        "display_name": "火山方舟（豆包 / Volcengine）",
        "short_name": "火山方舟",
        "category": "china",
        "popular": False,
        "icon": "volcengine",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "ARK_API_KEY",
        "default_model": "deepseek-r1",
        "recommended_models": ["doubao-seed-1-6", "deepseek-r1", "deepseek-v3"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "deepseek",
        "timeout_seconds": 300,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "火山引擎方舟大模型平台，兼容豆包与托管 DeepSeek 系列模型。",
    },
    {
        "id": "siliconflow",
        "type": "openai_compatible",
        "display_name": "硅基流动（SiliconFlow）",
        "short_name": "硅基流动",
        "category": "china",
        "popular": False,
        "icon": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "SILICONFLOW_API_KEY",
        "default_model": "deepseek-ai/DeepSeek-R1",
        "recommended_models": [
            "deepseek-ai/DeepSeek-R1",
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen2.5-72B-Instruct",
        ],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "deepseek",
        "timeout_seconds": 300,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "聚合多款开源大模型的高速推理平台，支持在线拉取模型清单。",
    },
    {
        "id": "openai",
        "type": "openai_compatible",
        "display_name": "OpenAI",
        "short_name": "OpenAI",
        "category": "global",
        "popular": True,
        "icon": "openai",
        "base_url": "https://api.openai.com/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
        "recommended_models": ["gpt-4o", "gpt-4o-mini", "o3-mini", "gpt-4.1"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "openai",
        "timeout_seconds": 180,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "OpenAI 官方 API，支持 GPT-4o / GPT-4.1 及 o3 系列推理模型。",
    },
    {
        "id": "openrouter",
        "type": "openai_compatible",
        "display_name": "OpenRouter",
        "short_name": "OpenRouter",
        "category": "global",
        "popular": False,
        "icon": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "OPENROUTER_API_KEY",
        "default_model": "deepseek/deepseek-r1",
        "recommended_models": [
            "deepseek/deepseek-r1",
            "openai/gpt-4o",
            "anthropic/claude-3.7-sonnet",
        ],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "openrouter",
        "timeout_seconds": 300,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "多模型统一聚合路由网关，填入密钥后可拉取全部可用模型。",
    },
    {
        "id": "gemini",
        "type": "openai_compatible",
        "display_name": "Google Gemini（OpenAI 兼容）",
        "short_name": "Gemini",
        "category": "global",
        "popular": False,
        "icon": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "GEMINI_API_KEY",
        "default_model": "gemini-2.5-pro",
        "recommended_models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "openai",
        "timeout_seconds": 240,
        "max_tokens": None,
        "requires_api_key": True,
        "editable_base_url": False,
        "description": "Google Gemini 官方 OpenAI 兼容端点，支持超长文档上下文。",
    },
    {
        "id": "dsh",
        "type": "openai_compatible",
        "display_name": "DSH / 本地兼容网关",
        "short_name": "DSH 网关",
        "category": "local",
        "popular": True,
        "icon": "dsh",
        "base_url": "http://127.0.0.1:8000/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "DSH_API_KEY",
        "default_model": "",
        "recommended_models": ["deepseek-reasoner", "deepseek-chat"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "auto",
        "timeout_seconds": 240,
        "max_tokens": None,
        "requires_api_key": False,
        "editable_base_url": True,
        "description": "适用于 DSH、OneAPI、NewAPI、LiteLLM 等本地或局域网 OpenAI 兼容网关，支持自定义端口后一键获取模型。",
    },
    {
        "id": "ollama",
        "type": "openai_compatible",
        "display_name": "Ollama（本地模型）",
        "short_name": "Ollama",
        "category": "local",
        "popular": False,
        "icon": "ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "chat_path": "/chat/completions",
        "models_path": "/models",
        "api_key_env": "",
        "default_model": "qwen2.5:14b",
        "recommended_models": ["qwen2.5:14b", "deepseek-r1:14b", "llama3.1:8b"],
        "thinking_mode": "default",
        "reasoning_effort": "medium",
        "thinking_dialect": "auto",
        "timeout_seconds": 240,
        "max_tokens": None,
        "requires_api_key": False,
        "editable_base_url": True,
        "description": "本机运行的 Ollama OpenAI 兼容服务，默认无需 API 密钥。",
    },
)

_PRESETS_BY_ID: dict[str, dict[str, Any]] = {
    preset["id"]: preset for preset in PROVIDER_PRESETS
}

_HOST_MATCHERS: tuple[tuple[str, str], ...] = (
    ("api.deepseek.com", "deepseek"),
    ("dashscope.aliyuncs.com", "dashscope"),
    ("api.openai.com", "openai"),
    ("api.moonshot.cn", "moonshot"),
    ("open.bigmodel.cn", "zhipu"),
    ("ark.cn-beijing.volces.com", "volcengine"),
    ("volces.com", "volcengine"),
    ("api.siliconflow.cn", "siliconflow"),
    ("openrouter.ai", "openrouter"),
    ("generativelanguage.googleapis.com", "gemini"),
    (":11434", "ollama"),
)


def list_provider_presets() -> list[dict[str, Any]]:
    """返回内置预设副本，并附带当前进程环境变量检测结果（绝不暴露密钥值）。"""
    items: list[dict[str, Any]] = []
    for preset in PROVIDER_PRESETS:
        entry = copy.deepcopy(preset)
        env_name = str(entry.get("api_key_env") or "").strip()
        entry["env_detected"] = bool(env_name and os.environ.get(env_name))
        items.append(entry)
    return items


def get_provider_preset(preset_id: str) -> dict[str, Any] | None:
    """按 ID 获取单个内置预设的深拷贝。"""
    key = str(preset_id or "").strip().lower()
    preset = _PRESETS_BY_ID.get(key)
    if preset is None:
        return None
    entry = copy.deepcopy(preset)
    env_name = str(entry.get("api_key_env") or "").strip()
    entry["env_detected"] = bool(env_name and os.environ.get(env_name))
    return entry


def infer_preset_id(provider: dict[str, Any]) -> str:
    """从 provider 的显式 preset_id 或 base_url 域名推断对应的预设 ID。"""
    if not isinstance(provider, dict):
        return ""
    explicit = str(provider.get("preset_id") or "").strip().lower()
    if explicit in _PRESETS_BY_ID:
        return explicit
    base_url = str(provider.get("base_url") or "").strip().lower()
    if not base_url:
        return ""
    for needle, preset_id in _HOST_MATCHERS:
        if needle in base_url:
            return preset_id
    return ""


def collect_env_status(providers: list[dict[str, Any]] | None = None) -> dict[str, bool]:
    """收集预设及已保存供应商引用的环境变量存在性（仅返回布尔值）。"""
    names: set[str] = set()
    for preset in PROVIDER_PRESETS:
        env_name = str(preset.get("api_key_env") or "").strip()
        if env_name:
            names.add(env_name)
    for provider in providers or []:
        if not isinstance(provider, dict):
            continue
        env_name = str(provider.get("api_key_env") or "").strip()
        if env_name:
            names.add(env_name)
    return {name: bool(os.environ.get(name)) for name in sorted(names)}


def build_provider_from_preset(
    preset_id: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """基于内置预设构建完整的供应商配置字典。"""
    preset = get_provider_preset(preset_id)
    if preset is None:
        raise ValueError(f"未找到预设供应商：{preset_id}")
    provider: dict[str, Any] = {
        "id": preset["id"],
        "preset_id": preset["id"],
        "type": preset["type"],
        "display_name": preset["display_name"],
        "base_url": preset["base_url"],
        "chat_path": preset["chat_path"],
        "models_path": preset["models_path"],
        "api_key_env": preset["api_key_env"],
        "model": preset["default_model"],
        "models": [],
        "temperature": 0.0,
        "max_tokens": preset["max_tokens"],
        "timeout_seconds": preset["timeout_seconds"],
        "thinking_mode": preset["thinking_mode"],
        "reasoning_effort": preset["reasoning_effort"],
        "thinking_dialect": preset["thinking_dialect"],
        "extra_body": {},
    }
    if isinstance(overrides, dict):
        for key, value in copy.deepcopy(overrides).items():
            provider[key] = value
    return provider


__all__ = [
    "PROVIDER_PRESETS",
    "list_provider_presets",
    "get_provider_preset",
    "infer_preset_id",
    "collect_env_status",
    "build_provider_from_preset",
]
