"""LLM 调用封装（LiteLLM）。

- 统一各服务商的流式调用与 Token 用量收集；
- 联网搜索默认开启，按服务商原生方式构造参数（web_search_options 或 extra_body tools）；
- 服务商不支持搜索时不发送搜索参数，并在执行历史标注；搜索参数被拒绝时直接返回错误，不自动降级；
- 推理强度按服务商映射到各自参数。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from ..logging_setup import get_logger
from .catalog import ProviderInfo

log = get_logger("llm")

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
RETRYABLE_NAMES = {
    "RateLimitError",
    "Timeout",
    "APITimeoutError",
    "APIConnectionError",
    "ServiceUnavailableError",
    "InternalServerError",
    "ConnectError",
    "ReadTimeout",
}

# 推理强度统一取值 -> 各服务商的预算（仅用于需要 token 预算的服务商）
REASONING_LEVELS = ("default", "low", "medium", "high")


class LlmError(Exception):
    def __init__(
        self, message: str, *, retryable: bool = False, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class LlmCancelled(Exception):
    """本地取消信号触发；服务端是否停止生成无法确认。"""


@dataclass
class LlmResult:
    text: str
    model: str = ""
    provider: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    annotations: list[Any] = field(default_factory=list)
    search_active: bool = True
    params: dict[str, Any] = field(default_factory=dict)


def _merge_extra(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_extra(merged[key], value)
        else:
            merged[key] = value
    return merged


def build_search_params(info: ProviderInfo) -> dict[str, Any]:
    """返回需要合并进 completion() 的联网搜索参数（按 provider 原生方式）。"""
    mode = info.search_mode
    if mode == "litellm_web_search":
        if info.id == "anthropic":
            # Anthropic 把 search_context_size 映射为 max_uses（high=10）
            return {"web_search_options": {"search_context_size": "high"}}
        # Gemini / xAI 直接使用空对象即可；OpenAI 只有 search 模型支持
        return {"web_search_options": {}}
    if mode == "deepseek_tools":
        return {
            "extra_body": {
                "tools": [
                    {"type": "deepseek_web_search"},
                    {"type": "deepseek_read_url"},
                ]
            }
        }
    if mode == "glm_tools":
        engine = "search-prime" if info.id == "zai" else "search_pro"
        return {
            "extra_body": {
                "tools": [
                    {
                        "type": "web_search",
                        "web_search": {
                            "enable": "true",
                            "search_engine": engine,
                            "search_result": "true",
                            "count": "5",
                            "content_size": "high",
                            "search_recency_filter": "noLimit",
                        },
                    }
                ]
            }
        }
    if mode == "dashscope_search":
        return {
            "extra_body": {
                "enable_search": True,
                "include_tool_usage": True,
                "search_options": {"search_strategy": "max"},
            }
        }
    if mode == "volcengine_extra":
        return {"extra_body": {"web_search_options": {}}}
    return {}


def build_reasoning_params(info: ProviderInfo, level: str) -> dict[str, Any]:
    """把统一档位映射为各服务商的参数；default 返回空。"""
    if level not in REASONING_LEVELS or level == "default":
        return {}
    mode = info.reasoning_mode
    if mode == "reasoning_effort":
        return {"reasoning_effort": level}
    if mode == "moonshot_effort":
        return {"reasoning_effort": {"low": "low", "medium": "high", "high": "max"}[level]}
    if mode == "dashscope_effort":
        value = {"low": "low", "medium": "high", "high": "xhigh"}[level]
        return {"reasoning_effort": value, "extra_body": {"enable_thinking": True}}
    if mode == "glm_effort":
        value = {"low": "low", "medium": "high", "high": "max"}[level]
        return {"reasoning_effort": value}
    if mode == "zai_effort":
        value = {"low": "low", "medium": "high", "high": "max"}[level]
        return {"extra_body": {"reasoning_effort": value}}
    if mode == "deepseek_thinking":
        return {"extra_body": {"thinking": {"type": "enabled"}}}
    if mode == "volcengine_thinking":
        return {"extra_body": {"thinking": {"type": "enabled"}}}
    return {}


def build_llm_params(info: ProviderInfo, params: dict[str, Any] | None) -> dict[str, Any]:
    """把设置中的通用参数转换成 completion() 参数。"""
    params = params or {}
    result: dict[str, Any] = {}
    numeric = ("temperature", "top_p", "frequency_penalty", "presence_penalty")
    for name in numeric:
        value = params.get(name)
        if isinstance(value, (int, float)):
            result[name] = value
    for name in ("max_tokens", "seed"):
        value = params.get(name)
        if isinstance(value, int) and value > 0:
            result[name] = value
    stop = params.get("stop")
    if isinstance(stop, str) and stop.strip():
        result["stop"] = [item.strip() for item in stop.split(",") if item.strip()]
    elif isinstance(stop, list) and stop:
        result["stop"] = [str(item) for item in stop]
    reasoning = str(params.get("reasoning", "default"))
    result = _merge_extra(result, build_reasoning_params(info, reasoning))
    extra = params.get("extra")
    if isinstance(extra, dict) and extra:
        result = _merge_extra(result, {"extra_body": extra})
    return result


def _sanitize_params(info: ProviderInfo, model: str, params: dict[str, Any]) -> dict[str, Any]:
    """去掉已知会让厂商 400 的参数组合。"""
    result = dict(params)
    if info.id == "xai":
        for name in ("frequency_penalty", "presence_penalty", "stop"):
            result.pop(name, None)
    if info.id == "moonshot" and ("kimi-k3" in model or "kimi-k2.6" in model):
        result.pop("temperature", None)
    return result


def _usage_to_dict(usage: Any, previous: dict[str, Any]) -> dict[str, Any]:
    if usage is None:
        return previous
    values = dict(previous)
    if isinstance(usage, dict):
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(name)
            if value is not None:
                values[name] = value
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            for name in ("web_search_requests", "reasoning_tokens"):
                value = details.get(name)
                if value is not None:
                    values[name] = value
        return values
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, name, None)
        if value is not None:
            values[name] = value
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        for name in ("web_search_requests", "reasoning_tokens"):
            value = getattr(details, name, None)
            if value is not None:
                values[name] = value
    return values


def _wrap_error(provider: str, exc: Exception) -> LlmError:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = None
    name = exc.__class__.__name__
    retryable = (
        (status in RETRYABLE_STATUS) if status is not None else name in RETRYABLE_NAMES
    )
    message = str(exc).strip() or name
    if status == 401:
        hint = "API Key 无效或已过期"
    elif status == 403:
        hint = "没有访问该模型的权限"
    elif status == 404:
        hint = "模型不存在或接口地址错误"
        lowered = message.lower()
        if "no longer available" in lowered or "not found" in lowered or "not_found" in lowered:
            hint = "模型不存在或已下线，请刷新模型列表后改用服务商推荐的模型"
            recommended = _recommended_model(message)
            if recommended:
                hint += f"（推荐 {recommended}）"
    elif status == 429:
        hint = "触发服务商限流"
    elif name in ("Timeout", "APITimeoutError"):
        hint = "请求超时"
    elif name in ("APIConnectionError", "ConnectError"):
        hint = "网络连接失败"
    elif (
        name == "MidStreamFallbackError"
        or "server disconnected" in message.lower()
        or "midstreamfallback" in message.lower()
    ):
        hint = "服务商连接中断，可稍后重试或改用其他模型"
    else:
        hint = ""
    details = [item for item in (hint, f"HTTP {status}" if status else "") if item]
    text = f"{provider} 调用失败" + (f"（{'，'.join(details)}）" if details else "") + f"：{message}"
    return LlmError(text, retryable=retryable, status_code=status)


def _recommended_model(message: str) -> str:
    """从服务商的 404 文本里提取推荐模型，例如 Please ... use models/gemini-3.5-flash-lite。"""
    import re

    match = re.search(r"use\s+models/([A-Za-z0-9._-]+)", message, re.IGNORECASE)
    return match.group(1) if match else ""



class LlmClient:
    def __init__(
        self,
        *,
        provider: ProviderInfo,
        model: str,
        api_key: str,
        api_base: str = "",
        params: dict[str, Any] | None = None,
        timeout: float = 600.0,
        num_retries: int = 2,
        completion_fn: Callable[..., Any] | None = None,
    ) -> None:
        if not api_key.strip():
            raise LlmError("未配置该服务商的 API Key，请在设置中填写。")
        if not model.strip():
            raise LlmError("未填写 Model ID。")
        self.provider = provider
        self.model = model.strip()
        self.api_key = api_key.strip()
        api_base = api_base.strip()
        if (
            api_base
            and provider.default_api_base
            and not provider.requires_api_base
            and api_base.rstrip("/") == provider.default_api_base.rstrip("/")
        ):
            # 显式传入默认地址可能让 LiteLLM 走错路由（例如 Gemini 会 404），交回默认值
            api_base = ""
        self.api_base = api_base
        self.params = _sanitize_params(provider, model, build_llm_params(provider, params))
        self.timeout = timeout
        self.num_retries = num_retries
        self._completion = completion_fn
        self._search_params = build_search_params(provider)
        if provider.id == "openai" and "search" not in self.model.lower():
            # OpenAI 普通模型不支持 Chat Completions 服务端搜索，避免每次都先发一个 400
            self._search_params = {}

    @property
    def litellm_model(self) -> str:
        return f"{self.provider.route}/{self.model}"

    def _completion_call(self, **kwargs):
        if self._completion is not None:
            return self._completion(**kwargs)
        from litellm import completion  # 延迟导入，避免拖慢 GUI 启动

        return completion(**kwargs)

    def _base_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.litellm_model,
            "api_key": self.api_key,
            "timeout": self.timeout,
            **self.params,
        }
        if self.api_base:
            params["api_base"] = self.api_base
        return params

    def complete(
        self,
        *,
        system_prompt: str,
        user_text: str,
        on_delta: Callable[[str], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> LlmResult:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ]
        base = {
            **self._base_params(),
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "num_retries": self.num_retries,
        }
        chunks: list[str] = []
        usage: dict[str, Any] = {}
        annotations: list[Any] = []
        search_active = bool(self._search_params)
        response = self._stream(base, search=search_active)
        try:
            for chunk in _iter_chunks(response):
                if should_cancel is not None and should_cancel():
                    raise LlmCancelled()
                usage = _usage_to_dict(getattr(chunk, "usage", None), usage)
                for choice in getattr(chunk, "choices", None) or []:
                    delta = getattr(choice, "delta", None)
                    if delta is None:
                        continue
                    content = getattr(delta, "content", None)
                    if content:
                        chunks.append(content)
                        if on_delta is not None:
                            on_delta(content)
                    delta_annotations = getattr(delta, "annotations", None)
                    if delta_annotations:
                        annotations.extend(delta_annotations)
        except LlmCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _wrap_error(self.provider.label, exc) from exc
        finally:
            _close_stream(response)

        text = "".join(chunks)
        if not text.strip():
            raise LlmError("模型没有返回任何文本内容。")
        params_snapshot = {
            "model": self.litellm_model,
            "provider": self.provider.id,
            "web_search": search_active,
            "params": _jsonable(self.params),
            "search_params": _jsonable(self._search_params) if search_active else {},
        }
        return LlmResult(
            text=text,
            model=self.litellm_model,
            provider=self.provider.id,
            usage=usage,
            annotations=annotations,
            search_active=search_active,
            params=params_snapshot,
        )

    def _stream(self, base: dict[str, Any], *, search: bool):
        params = _merge_extra(base, self._search_params if search else {})
        try:
            return self._completion_call(**params)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_error(self.provider.label, exc) from exc

    def check_connection(self) -> dict[str, Any]:
        """最小化连通性测试：一次很短的普通调用（不启用搜索，避免产生搜索费用）。"""
        params = {
            **self._base_params(),
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
            "num_retries": 0,
            "timeout": 30,
        }
        try:
            response = self._completion_call(**params)
        except Exception as exc:  # noqa: BLE001
            raise _wrap_error(self.provider.label, exc) from exc
        usage = _usage_to_dict(getattr(response, "usage", None), {})
        return {"model": getattr(response, "model", self.litellm_model), "usage": usage}


def _iter_chunks(response: Any) -> Iterable[Any]:
    if isinstance(response, list):
        return response
    return response


def _close_stream(response: Any) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001
            log.debug("关闭流式响应失败", exc_info=True)


def _jsonable(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        return str(value)


def usage_json(usage: dict[str, Any]) -> str:
    return json.dumps(usage, ensure_ascii=False) if usage else ""
