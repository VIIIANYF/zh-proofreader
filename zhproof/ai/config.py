"""Provider 配置读取、保存与环境变量替换。"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path.home() / ".zhproof" / "providers.json"
ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
SUPPORTED_TYPES = {"mock", "openai_compatible", "acp_stdio"}

BUILTIN_CONFIG: dict[str, Any] = {
    "version": 1,
    "active_provider": "mock",
    "providers": [
        {
            "id": "mock",
            "type": "mock",
            "display_name": "本地演示（规则引擎，无需联网）",
            "model": "zhproof-mock",
            "timeout_seconds": 60,
        },
        {
            "id": "openai-compatible",
            "type": "openai_compatible",
            "display_name": "OpenAI 兼容服务",
            "base_url": "https://api.openai.com/v1",
            "chat_path": "/chat/completions",
            "models_path": "/models",
            "api_key_env": "OPENAI_API_KEY",
            "model": "gpt-4o-mini",
            "temperature": 0.0,
            "max_tokens": None,
            "timeout_seconds": 180,
            "thinking_mode": "default",
            "reasoning_effort": "medium",
            "thinking_dialect": "auto",
            "extra_body": {},
        },
        {
            "id": "opencode-go",
            "type": "acp_stdio",
            "display_name": "OpenCode Go（ACP）",
            "command": "opencode",
            "args": ["acp"],
            "cwd": "",
            "model": "",
            "timeout_seconds": 300,
            "permission_mode": "deny",
        },
    ],
    "embedding": {
        "base_url": "",
        "embeddings_path": "/embeddings",
        "api_key": "",
        "api_key_env": "",
        "model": "text-embedding-v3",
        "dimensions": None,
        "batch_size": 16,
        "timeout_seconds": 60,
        "use_active_provider_auth": False,
        "headers": {},
    },
    "review": {"custom_rules_path": ""},
    "server": {"host": "127.0.0.1", "port": 8765, "token": ""},
}


class ConfigError(Exception):
    """配置不合法。"""


def _substitute_env(value: Any, missing: set[str]) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            env_value = os.environ.get(name)
            if env_value is None:
                missing.add(name)
                return ""
            return env_value
        return ENV_PATTERN.sub(replace, value)
    if isinstance(value, list):
        return [_substitute_env(item, missing) for item in value]
    if isinstance(value, dict):
        return {key: _substitute_env(item, missing) for key, item in value.items()}
    return value


def _validate_provider(provider: Any, warnings: list[str]) -> dict[str, Any]:
    if not isinstance(provider, dict):
        raise ConfigError("provider 必须是 JSON 对象")
    provider = copy.deepcopy(provider)
    provider_id = str(provider.get("id") or "").strip()
    provider_type = str(provider.get("type") or "").strip()
    if not provider_id:
        raise ConfigError("provider.id 不能为空")
    if provider_type not in SUPPORTED_TYPES:
        raise ConfigError(f"不支持的 provider.type：{provider_type!r}（支持 {sorted(SUPPORTED_TYPES)}）")
    provider["id"] = provider_id
    provider["type"] = provider_type
    provider.setdefault("display_name", provider_id)
    if "preset_id" in provider:
        provider["preset_id"] = str(provider.get("preset_id") or "").strip()
    if "models" in provider and provider.get("models") is not None:
        raw_models = provider.get("models")
        if not isinstance(raw_models, list):
            raise ConfigError(f"{provider_id}: models 必须是字符串数组")
        deduped_models: list[str] = []
        seen_models: set[str] = set()
        for entry in raw_models:
            name = str(entry or "").strip()
            if name and name not in seen_models:
                seen_models.add(name)
                deduped_models.append(name)
        provider["models"] = deduped_models
    if provider_type == "openai_compatible":
        if not str(provider.get("base_url") or "").strip():
            warnings.append(f"{provider_id}: 未设置 base_url")
        if not str(provider.get("model") or "").strip():
            warnings.append(f"{provider_id}: 未设置 model")
    if provider_type == "acp_stdio":
        if not str(provider.get("command") or "").strip():
            raise ConfigError(f"{provider_id}: acp_stdio 需要 command")
        args = provider.get("args", [])
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            raise ConfigError(f"{provider_id}: args 必须是字符串数组")
    return provider


def validate_config(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    missing: set[str] = set()
    data = _substitute_env(copy.deepcopy(raw), missing)
    warnings: list[str] = []
    if missing:
        warnings.append("缺少环境变量：" + ", ".join(sorted(missing)))

    if not isinstance(data, dict):
        raise ConfigError("配置根节点必须是对象")
    providers_raw = data.get("providers")
    if not isinstance(providers_raw, list) or not providers_raw:
        raise ConfigError("providers 必须是非空数组")
    providers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in providers_raw:
        provider = _validate_provider(item, warnings)
        if provider["id"] in seen:
            warnings.append(f"重复的 provider.id：{provider['id']}，已保留第一个")
            continue
        seen.add(provider["id"])
        providers.append(provider)
    data["providers"] = providers
    active = str(data.get("active_provider") or "")
    if active not in seen:
        active = providers[0]["id"]
        if data.get("active_provider"):
            warnings.append(f"active_provider 不存在，已切换为 {active}")
    data["active_provider"] = active
    data.setdefault("version", 1)
    # 旧版配置可能没有 embedding/review 段：静默补齐默认值，不产生警告。
    embedding = copy.deepcopy(BUILTIN_CONFIG["embedding"])
    if isinstance(data.get("embedding"), dict):
        embedding.update(copy.deepcopy(data["embedding"]))
    data["embedding"] = embedding
    review = copy.deepcopy(BUILTIN_CONFIG["review"])
    if isinstance(data.get("review"), dict):
        review.update(copy.deepcopy(data["review"]))
    data["review"] = review
    return data, warnings


def load_config(path: str | Path | None = None) -> tuple[dict[str, Any], list[str]]:
    config_path = Path(path).expanduser() if path else DEFAULT_CONFIG_PATH
    raw = copy.deepcopy(BUILTIN_CONFIG)
    if config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError) as exc:
            warnings = [f"读取配置失败，已使用内置默认配置：{exc}"]
            data, extra = validate_config(raw)
            return data, warnings + extra
    return validate_config(raw)


def save_config(data: dict[str, Any], path: str | Path | None = None) -> Path:
    config_path = Path(path).expanduser() if path else DEFAULT_CONFIG_PATH
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(dir=str(config_path.parent), prefix=config_path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(temp_name, config_path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return config_path


def get_provider(data: dict[str, Any], provider_id: str | None = None) -> dict[str, Any]:
    if provider_id:
        for provider in data.get("providers", []):
            if provider.get("id") == provider_id:
                return provider
        raise ConfigError(f"未找到 provider：{provider_id}")
    return get_provider(data, data.get("active_provider"))


def upsert_provider(
    data: dict[str, Any],
    provider: dict[str, Any],
    *,
    set_active: bool = False,
) -> dict[str, Any]:
    warnings: list[str] = []
    validated = _validate_provider(provider, warnings)
    result = copy.deepcopy(data)
    providers = result.setdefault("providers", [])
    for index, existing in enumerate(providers):
        if existing.get("id") == validated["id"]:
            providers[index] = validated
            break
    else:
        providers.append(validated)
    if set_active:
        result["active_provider"] = validated["id"]
    result.setdefault("active_provider", validated["id"])
    return result


def delete_provider(data: dict[str, Any], provider_id: str) -> dict[str, Any]:
    """删除指定供应商；禁止删除 mock 或最后一个供应商。"""
    target = str(provider_id or "").strip()
    if not target:
        raise ConfigError("provider_id 不能为空")
    if target == "mock":
        raise ConfigError("内置本地演示供应商 mock 不可删除")
    result = copy.deepcopy(data)
    providers = list(result.get("providers") or [])
    if not any(item.get("id") == target for item in providers):
        raise ConfigError(f"未找到 provider：{target}")
    remaining = [item for item in providers if item.get("id") != target]
    if not remaining:
        raise ConfigError("至少需要保留一个供应商")
    result["providers"] = remaining
    if result.get("active_provider") == target:
        result["active_provider"] = remaining[0]["id"]
    return result


def provider_public_view(provider: dict[str, Any]) -> dict[str, Any]:
    """返回给本地 UI 的配置；本地单机，保留字段以便编辑。"""
    view = copy.deepcopy(provider)
    if not view.get("api_key") and not view.get("api_key_env"):
        view["api_key_hint"] = ""
    return view


def get_embedding_config(data: dict[str, Any]) -> dict[str, Any]:
    """返回合并默认值后的 embedding 配置，并按需继承当前 chat provider 的鉴权信息。"""
    defaults = copy.deepcopy(BUILTIN_CONFIG["embedding"])
    raw = data.get("embedding") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        defaults.update(copy.deepcopy(raw))
    emb = defaults

    active_provider: dict[str, Any] | None = None
    if isinstance(data, dict):
        try:
            candidate = get_provider(data)
        except ConfigError:
            candidate = None
        if isinstance(candidate, dict) and candidate.get("type") == "openai_compatible":
            active_provider = candidate

    use_active = bool(emb.get("use_active_provider_auth"))
    explicit_base_url = str(emb.get("base_url") or "").strip()
    if active_provider is not None and (use_active or not explicit_base_url):
        if not str(emb.get("base_url") or "").strip():
            emb["base_url"] = str(active_provider.get("base_url") or "")
        if not str(emb.get("api_key") or "").strip() and not str(emb.get("api_key_env") or "").strip():
            provider_key = str(active_provider.get("api_key") or "").strip()
            provider_key_env = str(active_provider.get("api_key_env") or "").strip()
            if provider_key:
                emb["api_key"] = provider_key
            if provider_key_env:
                emb["api_key_env"] = provider_key_env
        if not emb.get("headers") and isinstance(active_provider.get("headers"), dict):
            emb["headers"] = copy.deepcopy(active_provider["headers"])
    return emb


def update_embedding_config(data: dict[str, Any], emb: dict[str, Any]) -> dict[str, Any]:
    """不改动入参，返回更新 embedding 配置后的新配置。"""
    result = copy.deepcopy(data)
    merged = copy.deepcopy(BUILTIN_CONFIG["embedding"])
    if isinstance(result.get("embedding"), dict):
        merged.update(copy.deepcopy(result["embedding"]))
    if isinstance(emb, dict):
        merged.update(copy.deepcopy(emb))
    result["embedding"] = merged
    return result


def get_review_config(data: dict[str, Any]) -> dict[str, Any]:
    """返回合并默认值后的 review 配置。"""
    defaults = copy.deepcopy(BUILTIN_CONFIG["review"])
    raw = data.get("review") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        defaults.update(copy.deepcopy(raw))
    return defaults


def update_review_config(data: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """不改动入参，返回更新 review 配置后的新配置。"""
    result = copy.deepcopy(data)
    merged = copy.deepcopy(BUILTIN_CONFIG["review"])
    if isinstance(result.get("review"), dict):
        merged.update(copy.deepcopy(result["review"]))
    if isinstance(review, dict):
        merged.update(copy.deepcopy(review))
    result["review"] = merged
    return result

