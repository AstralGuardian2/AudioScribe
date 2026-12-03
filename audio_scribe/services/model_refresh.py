"""从各服务商获取可用模型列表；失败时回退到内置静态列表。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from .. import paths
from ..logging_setup import get_logger
from ..providers.catalog import RETIRED_MODEL_IDS, ProviderInfo, provider_info
from ..settings import LlmProfile

log = get_logger("model_refresh")

ANTHROPIC_VERSION = "2026-10-21"
NON_CHAT_HINTS = (
    "embedding",
    "whisper",
    "tts",
    "dall-e",
    "moderation",
    "realtime",
    "transcribe",
    "image",
    "audio",
)


@dataclass
class ModelListResult:
    models: list[str]
    source: str  # provider / builtin
    message: str = ""


def _api_base(profile: LlmProfile, info: ProviderInfo) -> str:
    return (profile.resolved_api_base() or info.default_api_base).rstrip("/")


def _filter_openai_models(ids: list[str]) -> list[str]:
    cleaned = []
    for model_id in ids:
        lowered = model_id.lower()
        if any(hint in lowered for hint in NON_CHAT_HINTS):
            continue
        cleaned.append(model_id)
    return cleaned


def _fetch_openai(base: str, api_key: str, timeout: float) -> list[str]:
    response = httpx.get(
        f"{base}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("模型列表响应格式异常")
    return _filter_openai_models(
        [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]
    )


def _fetch_anthropic(base: str, api_key: str, timeout: float) -> list[str]:
    response = httpx.get(
        f"{base}/v1/models",
        headers={"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("模型列表响应格式异常")
    return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]


def _fetch_gemini(base: str, api_key: str, timeout: float) -> list[str]:
    base = base.rstrip("/")
    root = base[:-len("/v1beta")] if base.endswith("/v1beta") else base
    response = httpx.get(
        f"{root}/v1beta/models",
        headers={"x-goog-api-key": api_key},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("模型列表响应格式异常")
    models: list[str] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods") or []
        if methods and "generateContent" not in methods:
            continue
        name = str(item.get("name") or "")
        if name.startswith("models/"):
            name = name[len("models/"):]
        if name:
            models.append(name)
    return models


def _fetch_dashscope(base: str, api_key: str, timeout: float) -> list[str]:
    root = base.rstrip("/")
    if root.endswith("/compatible-mode/v1"):
        url = f"{root}/models"
    else:
        url = f"{root}/models"
    response = httpx.get(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("模型列表响应格式异常")
    return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]


def _fetch_volcengine(base: str, api_key: str, timeout: float) -> list[str]:
    response = httpx.get(
        f"{base.rstrip('/')}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("模型列表响应格式异常")
    return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]


_FETCHERS = {
    "openai": _fetch_openai,
    "anthropic": _fetch_anthropic,
    "gemini": _fetch_gemini,
    "dashscope": _fetch_dashscope,
    "volcengine": _fetch_volcengine,
}


def fetch_models(
    profile: LlmProfile, api_key: str, *, timeout: float = 30.0
) -> ModelListResult:
    info = provider_info(profile.provider)
    if info is None:
        raise ValueError(f"未知服务商：{profile.provider}")
    base = _api_base(profile, info)
    fetcher = _FETCHERS.get(info.model_list_mode)
    if fetcher is None or not base:
        return ModelListResult(
            models=list(info.models),
            source="builtin",
            message="该服务商不支持自动获取，已使用内置列表",
        )
    try:
        models = sorted(
            model for model in set(fetcher(base, api_key, timeout))
            if model not in RETIRED_MODEL_IDS
        )
        if not models:
            raise ValueError("服务商没有返回可用模型")
        save_cached_models(profile.provider, models)
        return ModelListResult(
            models=models,
            source="provider",
            message=f"已获取 {len(models)} 个模型，并保存到本地",
        )
    except Exception as exc:  # noqa: BLE001 - 刷新失败回退内置列表
        log.warning("获取模型列表失败（%s）：%s", profile.provider, exc)
        return ModelListResult(
            models=list(info.models),
            source="builtin",
            message=f"获取失败（{exc}），已使用内置列表",
        )


def load_cached_models(provider_id: str) -> list[str]:
    payload = _read_cache()
    entry = payload.get(provider_id)
    if not isinstance(entry, dict):
        return []
    models = entry.get("models")
    return [str(model) for model in models] if isinstance(models, list) else []


def save_cached_models(provider_id: str, models: list[str]) -> None:
    payload = _read_cache()
    payload[provider_id] = {
        "models": models,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        paths.USERCONFIG_DIR.mkdir(parents=True, exist_ok=True)
        paths.MODELS_CACHE_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        log.warning("写入模型缓存失败：%s", exc)


def _read_cache() -> dict:
    try:
        payload = json.loads(paths.MODELS_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def model_choices(profile: LlmProfile) -> list[str]:
    """界面初始候选：内置 + 缓存 + 当前模型。"""
    choices: list[str] = []
    for model in load_cached_models(profile.provider):
        if model not in choices:
            choices.append(model)
    choices = [model for model in choices if model not in RETIRED_MODEL_IDS]
    if (
        profile.model
        and profile.model not in choices
        and profile.model not in RETIRED_MODEL_IDS
    ):
        choices.insert(0, profile.model)
    return choices


def cache_path() -> Path:
    return paths.MODELS_CACHE_PATH
