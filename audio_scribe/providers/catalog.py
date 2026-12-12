"""LLM / ASR 服务商目录：默认地址、默认模型与适配方式。

provider id 不是 LiteLLM 前缀时通过 route 字段指定。模型刷新、联网搜索与推理参数
的实现方式由各 provider 的字段声明，具体请求构造见 providers/llm.py 与
services/model_refresh.py。
"""

from __future__ import annotations

from dataclasses import dataclass

from .asr_params import MODEL_ID

ASR_MODEL_ID = MODEL_ID


# -- LLM 服务商 -----------------------------------------------------------
@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    route: str
    default_api_base: str
    default_model: str
    models: tuple[str, ...]
    search_mode: str
    model_list_mode: str
    reasoning_mode: str
    requires_api_base: bool = False
    note: str = ""


PROVIDERS: tuple[ProviderInfo, ...] = (
    ProviderInfo(
        id="gemini",
        label="Gemini",
        route="gemini",
        default_api_base="https://generativelanguage.googleapis.com",
        default_model="gemini-4-hydrogen",
        models=("gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-neon", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"),
        search_mode="litellm_web_search",
        model_list_mode="gemini",
        reasoning_mode="reasoning_effort",
    ),
    ProviderInfo(
        id="openai",
        label="OpenAI",
        route="openai",
        default_api_base="https://api.openai.com/v1",
        default_model="gpt-6.2-sol",
        models=("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna", "gpt-5.5", "gpt-5-search-api"),
        search_mode="litellm_web_search",
        model_list_mode="openai",
        reasoning_mode="reasoning_effort",
        note="普通 OpenAI 模型不支持 Chat Completions 服务端搜索；需要联网时请选择 gpt-5-search-api。",
    ),
    ProviderInfo(
        id="anthropic",
        label="Claude",
        route="anthropic",
        default_api_base="https://api.anthropic.com",
        default_model="claude-sonnet-5-5",
        models=("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2", "claude-opus-5"),
        search_mode="litellm_web_search",
        model_list_mode="anthropic",
        reasoning_mode="reasoning_effort",
    ),
    ProviderInfo(
        id="deepseek",
        label="DeepSeek",
        route="deepseek",
        default_api_base="https://api.deepseek.com/v1",
        default_model="deepseek-v4-pro",
        models=("deepseek-v4-pro", "deepseek-flash"),
        search_mode="deepseek_tools",
        model_list_mode="openai",
        reasoning_mode="deepseek_thinking",
    ),
    ProviderInfo(
        id="dashscope",
        label="阿里云百炼",
        route="dashscope",
        default_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen3.8-flash",
        models=("qwen3.8-flash", "qwen3.8-max", "qwen4-max", "qwen3.7-plus", "qwen3.5-plus"),
        search_mode="dashscope_search",
        model_list_mode="dashscope",
        reasoning_mode="dashscope_effort",
        note="联网搜索只返回答案，OpenAI 兼容模式下没有来源链接。",
    ),
    ProviderInfo(
        id="volcengine",
        label="字节跳动火山引擎",
        route="volcengine",
        default_api_base="https://ark.cn-beijing.volces.com/api/v3",
        default_model="doubao-seed-2-1-pro-260915",
        models=(
            "doubao-seed-2-1-pro-260915",
            "doubao-seed-2-1-pro-260628",
            "doubao-seed-2-1-turbo-260628",
            "doubao-seed-2-1-lite-260915",
            "doubao-seed-2-0-pro-260215",
        ),
        search_mode="volcengine_extra",
        model_list_mode="volcengine",
        reasoning_mode="volcengine_thinking",
    ),
    ProviderInfo(
        id="xai",
        label="x.ai",
        route="xai",
        default_api_base="https://api.x.ai/v1",
        default_model="grok-4.7",
        models=("grok-4.7", "grok-4.5", "grok-4.3"),
        search_mode="litellm_web_search",
        model_list_mode="openai",
        reasoning_mode="reasoning_effort",
    ),
    ProviderInfo(
        id="moonshot",
        label="月之暗面",
        route="moonshot",
        default_api_base="https://api.moonshot.ai/v1",
        default_model="kimi-k3.1-pro",
        models=("kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3", "kimi-k2.6", "kimi-k2.5"),
        search_mode="none",
        model_list_mode="openai",
        reasoning_mode="moonshot_effort",
        note="月之暗面 Chat Completions 不支持服务端联网搜索，本模型不会启用搜索。",
    ),
    ProviderInfo(
        id="bigmodel",
        label="智谱ai",
        route="bigmodel",
        default_api_base="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-5.3",
        models=("glm-5.3", "glm-5.3-flash", "glm-5.3-flashx"),
        search_mode="glm_tools",
        model_list_mode="openai",
        reasoning_mode="glm_effort",
    ),
    ProviderInfo(
        id="zai",
        label="GLM（Z.AI）",
        route="zai",
        default_api_base="https://api.z.ai/api/paas/v4",
        default_model="glm-5.3",
        models=("glm-5.3", "glm-5.3-flash", "glm-5.2", "glm-5"),
        search_mode="glm_tools",
        model_list_mode="openai",
        reasoning_mode="zai_effort",
    ),
    ProviderInfo(
        id="custom",
        label="自定义（OpenAI 兼容）",
        route="openai",
        default_api_base="",
        default_model="",
        models=(),
        search_mode="none",
        model_list_mode="openai",
        reasoning_mode="none",
        requires_api_base=True,
        note="自定义接口不支持原生联网搜索",
    ),
)

_PROVIDER_BY_ID = {provider.id: provider for provider in PROVIDERS}


# 服务商已明确对新用户下线、但可能仍出现在 models.list 结果里的模型。
RETIRED_MODEL_IDS = frozenset(
    {
        # Google 返回 404：no longer available to new users，建议 3.5 Flash Lite
        "gemini-2.5-flash-lite",
    }
)


def provider_info(provider_id: str) -> ProviderInfo | None:
    return _PROVIDER_BY_ID.get(provider_id)


def provider_labels() -> list[str]:
    return [provider.label for provider in PROVIDERS]


def supports_web_search(provider_id: str) -> bool:
    info = provider_info(provider_id)
    return bool(info and info.search_mode != "none")


# -- ASR 服务商 -----------------------------------------------------------
# ASR_MODEL_ID 由 providers.asr_params 定义，此处 re-export 供设置页与任务层使用。


@dataclass(frozen=True)
class AsrProviderInfo:
    id: str
    label: str
    base_url: str


ASR_PROVIDERS: tuple[AsrProviderInfo, ...] = (
    AsrProviderInfo(
        id="bailian_bj",
        label="阿里云百炼（北京）",
        base_url="https://dashscope.aliyuncs.com/api/v1",
    ),
    AsrProviderInfo(
        id="bailian_sg",
        label="阿里云百炼（新加坡）",
        base_url="https://dashscope-intl.aliyuncs.com/api/v1",
    ),
)

ASR_DEFAULT_PROVIDER = ASR_PROVIDERS[0].id
_ASR_BY_ID = {provider.id: provider for provider in ASR_PROVIDERS}


def asr_provider_info(provider_id: str) -> AsrProviderInfo | None:
    return _ASR_BY_ID.get(provider_id)
