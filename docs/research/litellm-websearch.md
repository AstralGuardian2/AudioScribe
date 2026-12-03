# LiteLLM + Gemini / DeepSeek / GLM — current API research (web search & grounding focus)

**Research date:** 2026-12-02 (Asia/Shanghai)
**Target library:** `litellm` **1.112.0** — latest on PyPI, uploaded `2026-12-01T22:23:47Z`, `requires_python >=3.10,<3.16`
(source: <https://pypi.org/pypi/litellm/json>)

**Method.** Every claim below is taken from the live docs or from the shipped source of `litellm==1.112.0`
(downloaded from PyPI and inspected, plus `model_prices_and_context_window.json` from the `main` branch).
Doc pages on `docs.litellm.ai` carry `last_updated: "2026-12-01"`. Where a claim could not be confirmed from
official documentation it is flagged **[UNCONFIRMED]**. Where docs and shipped code disagree, both are shown.

**Doc-host changes worth knowing (2026):**
- `https://ai.google.dev/gemini-api/docs/*` now **301-redirects** to `https://aistudio.google.com/docs/*`
  (verified: `.../docs/models` → `https://aistudio.google.com/docs/models`). The Gemini API's default surface is now
  the **Interactions API** (`client.interactions.create`); `generateContent` is documented as the legacy API.
- LiteLLM docs are available as raw markdown by appending `.md` to any docs URL (e.g. `.../docs/providers/gemini.md`),
  and there is an index at <https://docs.litellm.ai/llms.txt>.

---

## 1. LiteLLM Python SDK — chat completions

### 1.1 Canonical call

```python
import os
from litellm import completion

os.environ["GEMINI_API_KEY"] = "..."          # provider env var (see §6)

response = completion(
    model="gemini/gemini-3.8-flash",           # provider-prefixed model string
    messages=[{"role": "user", "content": "hello"}],
    # --- transport / reliability ---
    api_base=None,                             # optional override
    api_key=None,                              # optional per-request key
    timeout=60,                                # float | str | httpx.Timeout
    num_retries=2,                             # retries on APIError/Timeout/ServiceUnavailable
    # --- streaming ---
    stream=False,
    stream_options={"include_usage": True},    # only meaningful with stream=True
)
print(response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.total_tokens)
```

### 1.2 Parameter table (exact names)

| Param | Type | Meaning / exact doc wording | Source |
|---|---|---|---|
| `stream` | bool | "LiteLLM supports streaming the model response back by passing `stream=True`" | <https://docs.litellm.ai/docs/completion/stream> |
| `stream_options` | dict | "Options for streaming response. Only set this when you set `stream: true`" | <https://docs.litellm.ai/docs/completion/input> |
| `stream_options={"include_usage": True}` | bool inside dict | "an additional chunk will be streamed before the `data: [DONE]` message. The usage field on this chunk shows the token usage statistics for the entire request, and the choices field will always be an empty array. All other chunks will also include a usage field, but with a null value." | <https://docs.litellm.ai/docs/completion/usage> and `/docs/completion/input` |
| `api_base` | str | "The api endpoint you want to call the model with" (litellm-specific param) | <https://docs.litellm.ai/docs/completion/input> |
| `base_url` | str | "Provider API base URL. Alias for `api_base`." | same |
| `api_key` | str | "Provider API key to use for this request." | same |
| `timeout` | `float \| str \| httpx.Timeout \| None` | "Request timeout in seconds. A string can contain the numeric timeout value; use `httpx.Timeout` to configure timeout phases separately." | same |
| `num_retries` | int | "The number of times to retry the API call if an APIError, TimeoutError or ServiceUnavailableError occurs" | same |
| `max_retries` | int | "Maximum number of retries for the API call" (alias-style duplicate; both documented) | same |
| `web_search_options` | dict | First-class completion param (typed `OpenAIWebSearchOptions`), see §2 | `/docs/completion/web_search` |

Important note from the input-params page (applies to every provider):

> "`stream_options`, `extra_headers` and `max_retries` are not checked against this list and are accepted for every
> provider, and `stream_options={"include_usage": True}` returns usage on the final chunk for every provider"

### 1.3 Streaming + usage extraction (exact shape)

```python
from litellm import completion

stream = completion(
    model="zai/glm-5.3",                        # works the same for gemini/, deepseek/, bigmodel/
    messages=[{"role": "user", "content": "hello"}],
    stream=True,
    stream_options={"include_usage": True},
    timeout=120,
    num_retries=2,
)

text_parts, usage = [], None
for chunk in stream:
    if chunk.choices:                            # normal deltas
        text_parts.append(chunk.choices[0].delta.content or "")
    if getattr(chunk, "usage", None):            # final "usage-only" chunk: choices == []
        usage = chunk.usage

print("".join(text_parts))
print(usage.prompt_tokens, usage.completion_tokens, usage.total_tokens)
```

Notes:
- The final chunk has `choices == []` and the cumulative `usage` (OpenAI semantics, which LiteLLM normalises).
- `litellm.stream_chunk_builder(chunks, messages=messages)` rebuilds a full `ModelResponse` from chunks
  (`/docs/completion/stream`) — useful if you need `completion_cost()` on a stream.
- Infinite-loop guard: `litellm.REPEATED_STREAMING_CHUNK_LIMIT = 100` raises `litellm.InternalServerError`
  (`/docs/completion/stream`).

### 1.4 Exception classes to catch

All are importable both as `from litellm import X` and `from litellm.exceptions import X`
(<https://docs.litellm.ai/docs/exception_mapping>):

| HTTP | LiteLLM class | Inherits from |
|---|---|---|
| 400 | `BadRequestError` | `openai.BadRequestError` |
| 400 | `UnsupportedParamsError` | `litellm.BadRequestError` |
| 400 | `ContextWindowExceededError` | `litellm.BadRequestError` (enables context-window fallbacks) |
| 400 | `ContentPolicyViolationError` | `litellm.BadRequestError` |
| 401 | `AuthenticationError` | `openai.AuthenticationError` |
| 403 | `PermissionDeniedError` | `openai.PermissionDeniedError` |
| 404 | `NotFoundError` | `openai.NotFoundError` |
| 408 | **`Timeout`** | `openai.APITimeoutError` |
| 422 | `UnprocessableEntityError` | `openai.UnprocessableEntityError` |
| 429 | **`RateLimitError`** | `openai.RateLimitError` |
| 500 | **`APIConnectionError`** | `openai.APIConnectionError` ("If any unmapped error is returned, we return this error") |
| 500 | `APIError` | `openai.APIError` |
| 503 | `ServiceUnavailableError` | `openai.APIStatusError` |
| >=500 | `InternalServerError` | `openai.InternalServerError` |
| n/a | `BudgetExceededError` | `Exception` (proxy budgets) |

Exceptions carry `status_code`, `message`, `llm_provider`; retry decision helper: `litellm._should_retry(e.status_code)`.

```python
import litellm
from litellm.exceptions import (
    RateLimitError, Timeout, APIConnectionError, BadRequestError,
    AuthenticationError, ServiceUnavailableError, ContextWindowExceededError,
    UnsupportedParamsError,
)

try:
    resp = completion(model="gemini/gemini-3.8-flash", messages=msgs,
                      timeout=60, num_retries=2)
except RateLimitError as e:          # 429 — back off, respect retry-after
    ...
except Timeout as e:                 # 408, inherits openai.APITimeoutError
    ...
except APIConnectionError as e:      # 500 / network / unmapped
    ...
except BadRequestError as e:         # 400 — also catches UnsupportedParamsError,
    ...                              # ContextWindowExceededError, ContentPolicyViolationError
except AuthenticationError as e:     # 401
    ...
except litellm.exceptions.APIError as e:
    ...
```

Streaming errors surface from the iteration, not from the call — wrap the `for chunk in stream` loop in the same
`try/except` (documented example: `/docs/exception_mapping` → "Usage - Catching Streaming Exceptions").

### 1.5 Exact model strings (validated against `model_prices_and_context_window.json`, 2026-12-02)

Provider routing rule from the Gemini provider page: **`gemini/` prefix = Gemini API (API key); no prefix = Vertex AI
(GCP credentials)** — so always keep the prefix for AI Studio.

**Gemini — Google AI Studio (`gemini/`)**

| Model string | Status in LiteLLM cost map | Notes |
|---|---|---|
| `gemini/gemini-4-carbon` | present | strongest reasoning, 1M ctx, `supports_continuation` |
| `gemini/gemini-4-neon` | present | frontier |
| `gemini/gemini-4-hydrogen` | present | default AI Studio example model in docs |
| `gemini/gemini-4-argon` | present | efficient Gemini 4 reasoning |
| `gemini/gemini-3.8-flash` | present | previous-gen Flash, `supports_web_search` |
| `gemini/gemini-3.7-flash` / `gemini-3.6-flash` / `gemini-3.5-flash` / `gemini-3.5-flash-lite` | present | |
| `gemini/gemini-3.1-pro-preview` | present | the "3 Pro" survivor in the cost map |
| `gemini/gemini-3-pro-preview` | **MISSING** | Google still documents "Gemini 3 Pro Preview"; LiteLLM has no cost-map row → pricing/`supports_web_search` unknown. Use `gemini-3.1-pro-preview` or a 3.8/4 model. |
| `gemini/gemini-3-flash-preview` | present | preview |
| `gemini/gemini-2.5-pro`, `gemini/gemini-2.5-flash`, `gemini/gemini-2.5-flash-lite`, `gemini/gemini-2.0-flash` | present | legacy but still priced (grounding billed **per prompt**) |

**DeepSeek (`deepseek/`)**

| Model string | Status | Notes |
|---|---|---|
| `deepseek/deepseek-flash` | **current** | = DeepSeek-V4.1-Flash-1017, 1M ctx, 384K max output, `supports_web_search: true` |
| `deepseek/deepseek-v4-pro` | **current** | = DeepSeek-V4-Pro-0813, 1M ctx, reasoning, `supports_web_search: true` |
| `deepseek/deepseek-chat` | **deprecated** | cost map: `deprecation_date: 2026-07-24`, `successor_model: deepseek/deepseek-v4-flash` (the old DeepSeek docs table listing `deepseek-chat` is stale) |
| `deepseek/deepseek-reasoner` | **deprecated** | same deprecation date/successor |
| `deepseek/deepseek-v4-flash`, `deepseek/deepseek-v4-flash-vision-exp` | legacy aliases | served by V4.1-Flash, billed at Flash price |
| `deepseek/deepseek-v3`, `deepseek-v3.2`, `deepseek-r1`, `deepseek-coder` | legacy rows | still in cost map |
| `deepseek/deepseek-pro-latest`, `deepseek/deepseek-flash-latest` | aliases | `-latest` family aliases, since LiteLLM v1.109.0 |

**GLM (Zhipu / Z.AI)** — two distinct routes, **`zhipu/` is not a provider route** (docs page 404, zero `zhipu` keys
in the cost map, no `zhipu` string in the 1.112.0 wheel except a `# Zhipu GLM` comment; `ZHIPUAI_API_KEY` does not
exist in the wheel).

| Model string | Route | Notes |
|---|---|---|
| `zai/glm-5.3` | international Z.AI (`https://api.z.ai`) | newest GLM in the LiteLLM cost map; 1M ctx, reasoning, `reasoning_effort_levels: low/high/max` |
| `zai/glm-5.2`, `zai/glm-5.1`, `zai/glm-5`, `zai/glm-5-code`, `zai/glm-5v-turbo` | zai | |
| `zai/glm-4.7`, `zai/glm-4.7-flash`, `zai/glm-4.6`, `zai/glm-4.5*` | zai | the provider page's table ("glm-4.7 = latest flagship") lags the cost map |
| `zai/glm-latest` | alias | `alias_of: zai/glm-5.3` |
| `zai/glm-5.4` | — | **not in cost map**; Z.AI docs advertise GLM-5.4 as current. Not verified in LiteLLM (no pricing/metrics) — pass through at your own risk. |
| `bigmodel/glm-5.3`, `bigmodel/glm-5.3-flash`, `bigmodel/glm-5.3-flashx` | domestic BigModel (`https://open.bigmodel.cn`) | only 3 rows; `thinking_always_on: true`; supports `/v1/chat/completions`, `/v1/responses`, `/v1/messages` |

---

## 2. Web search / grounding per provider

### 2.1 LiteLLM's generic surface (what exists, what does not)

| Helper / param | Exists? | Providers | Source |
|---|---|---|---|
| `web_search_options={...}` on `completion()` | ✅ first-class param | `openai`, `xai`, `vertex_ai`, `anthropic`, **`gemini`**, `perplexity` | <https://docs.litellm.ai/docs/completion/web_search> |
| `litellm.search(query=..., search_provider=...)` / `litellm.asearch(...)` | ✅ | 20 providers: `perplexity, tavily, parallel_ai, exa_ai, brave, google_pse, dataforseo, firecrawl, searxng, linkup, duckduckgo, searchapi, serper, you_com, apiserpent, agentcore, nimble, bing_grounding, **deepseek**, webiq` | <https://docs.litellm.ai/docs/search/> |
| `litellm.web_search()` | ❌ **does not exist** (no such symbol; the helper is `litellm.search`/`asearch`) | — | wheel inspection |
| `litellm.supports_web_search(model="...")` | ✅ returns bool | — | `/docs/completion/web_search` |
| `model_info.supports_web_search` (proxy config) | ✅ per-deployment flag | — | same |

**Reliability across providers is NOT uniform.** `web_search_options` is a thin adapter: each provider gets its own
native shape, some fields are silently dropped (see Gemini below), and three of your four targets (DeepSeek, GLM
international/domestic) are **not** in the `web_search_options` provider list at all. Plan for per-provider code paths.

### 2.2 Gemini — Google Search grounding

Two documented spellings, both routed to the same `googleSearch` tool:

```python
# (a) LiteLLM's OpenAI-style parameter (recommended for provider-agnostic code)
resp = completion(
    model="gemini/gemini-3.8-flash",
    messages=[{"role": "user", "content": "What was a positive news story from today?"}],
    web_search_options={"search_context_size": "high"},   # low | medium | high
)

# (b) Gemini-native tools entry, exactly as documented on the provider page
resp = completion(
    model="gemini/gemini-3.8-flash",
    messages=[{"role": "user", "content": "What is the weather in San Francisco?"}],
    tools=[{"googleSearch": {}}],                          # camelCase, empty dict
)
```

**(a) is translated to `Tools(googleSearch={})` and `search_context_size` / `user_location` are discarded.**
Verbatim from the shipped code (`litellm/llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py`, v1.112.0):

```python
def _map_web_search_options(self, value: dict) -> Tools:
    """
    Base Case: empty dict

    Google doesn't support user_location or search_context_size params
    """
    return Tools(googleSearch={})
```

i.e. for Gemini the `search_context_size` knob is accepted for API compatibility but has **no effect** on the
request (harmless for billing: LiteLLM's Gemini grounding price is flat per query, see §3.3).

**(c) Server-side tool in the newer Responses/Interactions style** (Gemini 3+ only, for mixing search with your own
functions — "context circulation"):

```python
resp = completion(
    model="gemini/gemini-3.8-flash",
    messages=[{"role": "user", "content": "What's the weather in Buenos Aires? If it's raining, schedule a meeting."}],
    tools=[
        {"type": "web_search_preview"},          # Google Search, server-side
        {"type": "function", "function": {"name": "schedule_meeting", ...}},
    ],
    include_server_side_tool_invocations=True,   # required for Gemini 3+ tool mixing
)
psf = resp.choices[0].message.provider_specific_fields or {}
for inv in psf.get("server_side_tool_invocations", []):
    print(inv["tool_type"])   # e.g. "GOOGLE_SEARCH_WEB"
    print(inv["args"])        # e.g. {"queries": ["weather Buenos Aires"]}
```

**Response shape / citations.** LiteLLM converts Gemini's `groundingMetadata` into OpenAI-style `annotations` on the
assistant message (verified in code, function `_convert_grounding_metadata_to_annotations`, which reads
`groundingChunks[].web.uri/title` + `groundingSupports[].segment.startIndex/endIndex` and emits):

```python
response.choices[0].message.annotations
# [{"type": "url_citation",
#   "url_citation": {"url": "https://…", "title": "…", "start_index": 0, "end_index": 56}}, ...]
```

Notes:
- LiteLLM's public docs do **not** document `message.annotations` for Gemini grounding — **[UNCONFIRMED in docs,
  CONFIRMED in code]**. Treat as an implementation detail; validate with your pinned version.
- Raw Google fields (`groundingMetadata`, `groundingChunks`, `webSearchQueries`) are **not** re-exposed on
  `ModelResponse` by name; only the normalised annotation list and usage counters are.
- Google-side truth (for comparison): `generateContent` returns `groundingMetadata.groundingChunks[]` /
  `groundingSupports[]` / `webSearchQueries[]`; the new **Interactions** API returns `steps[]` of
  `google_search_call` (`arguments.queries`) and `google_search_result` (`search_suggestions`), with inline
  `text.annotations[] = {type: "url_citation", url, title, start_index, end_index}`
  (<https://aistudio.google.com/docs/google-search>).

**Models that support Google Search grounding** (Google's own table,
<https://aistudio.google.com/docs/google-search#supported-models>): Gemini 4 Carbon / Argon / Neon / Hydrogen,
Gemini 3.8 Flash, 3.6 Flash, 3.5 Flash-Lite, 3.1 Flash Image Preview, 3.1 Pro Preview, 3 Pro Image Preview,
3 Flash Preview, 2.5 Flash-Lite, 2.0 Flash. (LiteLLM cost map sets `supports_web_search: true` on 36 `gemini/*`
rows, incl. `gemini-3.8-flash`, `gemini-4-*`, `gemini-2.5-pro`, `gemini-2.5-flash`.)
Google's note: "Older models use a `google_search_retrieval` tool. For all current models, use the `google_search` tool."

### 2.3 DeepSeek — native server-side web tools + standalone Search/Fetch API

DeepSeek now ships **server-side tools inside the model call** (model decides, service executes — your client runs
no tool). Docs: <https://api-docs.deepseek.com/guides/web_tools>. Verbatim Chat Completions request:

```bash
curl https://api.deepseek.com/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${DEEPSEEK_API_KEY}" \
  -d '{
    "model": "deepseek-flash",
    "thinking": {"type": "enabled"},
    "tools": [
      {"type": "deepseek_web_search"},
      {"type": "deepseek_read_url"}
    ],
    "messages": [{"role": "user", "content": "What is new in DeepSeek V4.1?"}],
    "stream": true
  }'
```

Rules straight from the docs:
- Tools: `deepseek_web_search` (web search; with thinking enabled it becomes "deep thinking search"),
  `deepseek_read_url` (URL reading). Also available in the **Messages** API and the **Responses** API.
- **`web_search_options` returns `400`** in a request that declares these tools — "declare the tools in `tools`
  instead". (So do **not** use LiteLLM's `web_search_options` with DeepSeek.)
- `tool_choice` cannot name these tools (400); `tool_choice: "none"` turns all of them off.
- `response_format` other than `text`, `logprobs`, `top_logprobs` → 400 in that mode.
- Response in Chat Completions: `message.server_tool_calls` (steps with `reasoning_content`, each `calls[]` with
  `type`, `kind: search|deep_search|read_link|image_search`, `action.queries`, `sources[]` with
  `url/title/snippet/site_name/published_at`) plus OpenAI-shaped citations:
  `message.annotations = [{"type": "url_citation", "url_citation": {url, title, start_index, end_index}}]`.
- **Which models:** the guide says "Use the `deepseek-flash` model." LiteLLM's cost map marks both
  `deepseek/deepseek-flash` and `deepseek/deepseek-v4-pro` with `supports_web_search: true`; the legacy
  `deepseek-chat` / `deepseek-reasoner` are deprecated (2026-07-24). Image search is `kind: image_search`.
- Standalone (agent/RAG) APIs — <https://api-docs.deepseek.com/guides/search>:
  `POST https://api.deepseek.com/v1/tools/search` (`{query, count, need_content}`) and
  `POST https://api.deepseek.com/v1/tools/fetch`. Price: **$0.75 / 1,000 requests** each; and since
  **2026-11-18 12:00 Beijing time** server-side search/fetch triggered inside a model call is **no longer billed**
  (results are billed as input tokens) — <https://api-docs.deepseek.com/quick_start/pricing>.

**LiteLLM support for DeepSeek web search**
- ✅ `litellm.search(query=..., search_provider="deepseek", max_results=5)` → maps to the Search API; extra
  provider params `need_content`, `ori_question`, `localization`; `max_results` → DeepSeek `count` (clamped 1–50);
  `search_domain_filter` becomes `site:` operators; `country`/`max_tokens_per_page` are dropped
  (<https://docs.litellm.ai/docs/search/deepseek>). Cost row: `deepseek/search` = `$0.00075` per query.
- ⚠️ **No first-class support for `deepseek_web_search` / `deepseek_read_url`**: the string `deepseek_web_search`
  does not occur anywhere in the 1.112.0 wheel, and DeepSeek is **not** in the `web_search_options` provider list.
  Passing `tools=[{"type": "deepseek_web_search"}]` through `completion()` is an **unverified pass-through**
  **[UNCONFIRMED]** — LiteLLM forwards the `tools` array for OpenAI-compatible providers, but no doc or test covers
  this tool type. Verify against a live key, or call DeepSeek's `/chat/completions` directly / use `litellm.search`.

### 2.4 GLM (Zhipu / Z.AI) — Web Search API and Web Search in Chat

Two products, both documented (<https://docs.z.ai/guides/tools/web-search>,
<https://docs.bigmodel.cn/cn/guide/tools/web-search>):

**(a) Standalone Web Search API** — separate endpoint, **not** chat completions.

| | International (Z.AI) | Domestic (BigModel) |
|---|---|---|
| Base URL (from OpenAPI `servers:`) | `https://api.z.ai/api` | `https://open.bigmodel.cn/api` |
| Path | `POST /paas/v4/web_search` | `POST /paas/v4/web_search` |
| Auth | `Authorization: Bearer <key>` | `Authorization: Bearer <key>` |
| `search_engine` values | `search-prime` (default) | `search_std` (¥0.01/次), `search_pro` (¥0.03), `search_pro_sogou` (¥0.05), `search_pro_quark` (¥0.05) |

Request fields (both platforms): `search_engine`, `search_query`, `count` (1–50, default 10),
`search_domain_filter`, `search_recency_filter` (`noLimit` | date range), `content_size` (`medium` default | `high`).
Response: `{created, id, request_id, search_intent[], search_result[]{content, icon, link, media, publish_date,
refer, title}}` (BigModel also returns `search_intent`).

**(b) Web Search in Chat** — a `web_search` **tool** inside chat completions (this is the one you can send through an
OpenAI-compatible client):

```python
tools = [{
    "type": "web_search",
    "web_search": {
        "enable": "True",
        "search_engine": "search-prime",     # z.ai; domestic: search_std / search_pro / search_pro_sogou / search_pro_quark
        "search_result": "True",
        "search_prompt": "... summarize {{search_result}} ...",
        "count": "5",
        "search_domain_filter": "www.sohu.com",
        "search_recency_filter": "noLimit",
        "content_size": "high",
    },
}]
resp = client.chat.completions.create(model="glm-4-air", messages=messages, tools=tools)
```

Response carries a **top-level `web_search` array** (title/link/content/media/publish_date/refer/icon) alongside
`choices` and `usage` — i.e. GLM's citations are *not* inline annotations, they are a parallel result list that the
model references as `[Source: ref_1]`.

⚠️ **LiteLLM support for GLM web search: none documented.** There is no `zai`/`bigmodel` entry in
`/docs/search/`, no `web_search_options` support, and no `web_search` tool special-casing in the `zai`/`bigmodel`
transformations. Options, in order of confidence: (1) call the Web Search API with plain `httpx`/`requests` and
inject results into the prompt; (2) pass the tool dict through `extra_body` / `tools` and test — **[UNCONFIRMED]**,
LiteLLM may drop or reject an unknown tool `type`; (3) `litellm.completion(..., tools=[...])` with
`litellm.drop_params = True` so unsupported keys are dropped rather than raising `UnsupportedParamsError`.

### 2.5 Which provider to use for "search" in a gateways-style app

| Need | Best documented path |
|---|---|
| Grounded answer + citations, Google quality | Gemini `web_search_options` / `tools=[{"googleSearch": {}}]`, read `message.annotations` |
| Grounded answer + citations, cheap | DeepSeek `deepseek-flash` + `tools=[{"type": "deepseek_web_search"}]` (direct API) |
| Grounded answer, CN models | GLM `tools=[{"type": "web_search", "web_search": {...}}]` (direct API) or the standalone `web_search` endpoint |
| Raw SERP for RAG, provider-neutral | `litellm.search(query=..., search_provider="deepseek"|"perplexity"|"tavily"|...)` |

---

## 3. Streaming and token accounting per provider

### 3.1 Streaming support

| Provider | Streaming documented | `stream_options={"include_usage": True}` | Evidence |
|---|---|---|---|
| Gemini (`gemini/`) | ✅ (provider page + `/generateContent` streaming) | ✅ (generic rule "returns usage on the final chunk for every provider") | `/docs/providers/gemini`, `/docs/completion/usage` |
| DeepSeek (`deepseek/`) | ✅ ("Sample Usage - Streaming") | ✅ | `/docs/providers/deepseek` |
| GLM `zai/` | ✅ ("Sample Usage - Streaming") | ✅ | `/docs/providers/zai` |
| GLM `bigmodel/` | ✅ (explicit `stream_options={"include_usage": True}` example) | ✅ | `/docs/providers/bigmodel` |

### 3.2 Usage object

LiteLLM returns the OpenAI-compatible usage block for every provider
(<https://docs.litellm.ai/docs/completion/usage>):

```json
"usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
```

Access as `response.usage.prompt_tokens` / `.completion_tokens` / `.total_tokens` (works for all three providers;
non-stream and the final stream chunk). Details objects LiteLLM populates from provider metadata include
`usage.prompt_tokens_details.web_search_requests`.

### 3.3 Gemini grounding cost fields — yes, they exist

LiteLLM extracts the billed-search counter from `groundingMetadata.webSearchQueries`
(<https://docs.litellm.ai/docs/completion/web_search>):

```python
resp = completion(
    model="gemini/gemini-3.8-flash",
    messages=[{"role": "user", "content": "Latest tech news?"}],
    web_search_options={"search_context_size": "medium"},
)
print(resp.usage.prompt_tokens_details.web_search_requests)   # e.g. 3
print(litellm.completion_cost(completion_response=resp))       # tokens + search charge
```

Cost-map fields on Gemini rows:

| Field | Meaning |
|---|---|
| `search_context_cost_per_query` | `{search_context_size_low/medium/high: usd}` — e.g. `0.014` for Gemini 3.x/4, `0.035` for Gemini 2.5 |
| `web_search_billing_unit` | `"per_query"` (Gemini 3+/4 — every unique non-empty query billed) or absent = `"per_prompt"` (Gemini 2.x) |
| `search_free_requests` | `{count, period, shared_group}` e.g. `{5000, "month", "gemini-3"}`; only used when `litellm_settings.apply_search_free_tier: true` (off by default → **logged spend is an upper bound** before Google's free allowance) |
| `google_maps_grounding_cost_per_query` | Maps-grounding price (separate tool) |

Google's published numbers (for cross-check): Gemini 3 and newer = **5,000 free search requests/month, then
$14 per 1,000 search queries**, billed per query the model actually runs; Gemini 2.5 and older = per prompt
(<https://aistudio.google.com/docs/google-search#pricing>). DeepSeek-side: server-side search became free
(2026-11-18), standalone Search API $0.75/1k. GLM-side: see the per-engine CNY table in §2.4.

---

## 4. Gemini grounding + streaming — what actually happens

**Documented limitation?** Not explicitly in prose, but the shipped code makes the behaviour clear:

1. **Usage counters work in streams.** `chunk_parser` accumulates `groundingMetadata` per hop
   (`_grounding_through_this_hop`) and calls `set_grounding_usage_counters(...)` on every `usageMetadata`, so
   `usage.prompt_tokens_details.web_search_requests` is populated for streamed responses too.
2. **Inline citation annotations are NOT emitted for streams.** `_convert_grounding_metadata_to_annotations()` is
   called from exactly one place — the non-streaming path — and assigned as
   `chat_completion_message["annotations"] = annotations`. There is no equivalent assignment on the streaming
   `delta`. So in v1.112.0: `for chunk in stream: chunk.choices[0].delta.annotations` → nothing.
   **This is a real, code-verified gap in streaming + grounding.** (LiteLLM docs never promise streamed citations,
   so it is a limitation rather than a regression.)

**Consequences / fallbacks, in order of preference:**

| Fallback | How | Trade-off |
|---|---|---|
| A. Two-pass: stream for UX, then re-run non-streamed for citations | `stream=True` for the answer text; a second `stream=False` call with the same prompt for `message.annotations` | 2× cost/latency; acceptable for short answers |
| B. Non-streaming for grounded Q&A | `completion(..., stream=False, web_search_options=...)` | simplest, correct citations |
| C. Use the Interactions API surface | `litellm.interactions.create(model="gemini/gemini-3.8-flash", input=..., tools=[{"type": "google_search"}])` — `gemini`/`vertex_ai` are **native** (LiteLLM forwards to Google's Interactions API). Steps carry `google_search_call` / `google_search_result` / `text.annotations[]` | new API surface; verify your LiteLLM version (`/docs/interactions`) |
| D. Raw passthrough | `POST {api_base}/v1beta/models/…:streamGenerateContent` via `litellm.get_llm_provider` + httpx, parse `groundingMetadata` yourself | most work |
| E. `litellm.stream_chunk_builder(chunks)` | rebuilds the response — but annotations were never on the chunks, so this does **not** recover citations | — |

Also relevant when mixing search with your own tools on Gemini 3+: pass
`include_server_side_tool_invocations=True`, and note LiteLLM drops search tools when they are mixed with
`function_declarations` unless that flag (or `toolConfig`) allows it — code: `_drop_search_tools_mixed_with_functions`.

---

## 5. Current model IDs (late 2026)

**Gemini API / Google AI Studio** (<https://aistudio.google.com/docs/models>, redirect target of
`ai.google.dev/gemini-api/docs/models`):

| Family | Model IDs | Notes |
|---|---|---|
| Gemini 4 | `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-hydrogen`, `gemini-4-argon` | 1M ctx, 64K/1M output, text+image+audio+video+PDF, grounding ✔ |
| Gemini 3.8 | `gemini-3.8-flash` (+ `-tts`, `-lite-tts`), `gemini-3.8-live`, `gemini-3.8-live-extended-thinking` | previous-gen Flash, "Stable" |
| Gemini 3.6 / 3.5 | `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.5-transcribe` | |
| Gemini 3.1 | `gemini-3.1-pro-preview`, `gemini-3.1-flash-lite`, `gemini-3.1-flash-image`, `gemini-3.1-flash-live-preview` | |
| Gemini 3 (preview) | `gemini-3-flash-preview`, `gemini-3-pro-preview`, `gemini-3-pro-image` | |
| Legacy | `gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.0-flash` | grounding billed per prompt |

**DeepSeek** (<https://api-docs.deepseek.com/quick_start/pricing>): `deepseek-flash`
(DeepSeek-V4.1-Flash-1017) and `deepseek-v4-pro` (DeepSeek-V4-Pro-0813) — those are the **only two current models**;
1M context, max 384K output, thinking mode default-on, `deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` are
retired-but-accepted aliases. `deepseek-chat` / `deepseek-reasoner` are gone from the official model table (LiteLLM
cost map marks them deprecated 2026-07-24).

**GLM** (<https://docs.z.ai/llms.txt>, <https://docs.bigmodel.cn/llms.txt>): **GLM-5.4** (newest, migration guide
`/guides/overview/migrate-to-glm-new`), GLM-5.3, GLM-5.3-Flash / FlashX, GLM-5.2, GLM-5-Turbo, plus
GLM-OCR / GLM-Image / GLM-ASR-2512 / GLM-TTS. LiteLLM's cost map tops out at `zai/glm-5.3` and
`bigmodel/glm-5.3{,-flash,-flashx}`.

---

## 6. Environment variables LiteLLM recognises

| Env var | Provider route | Verified |
|---|---|---|
| `GEMINI_API_KEY` | `gemini/` (Google AI Studio) | ✅ provider page + wheel |
| `DEEPSEEK_API_KEY` | `deepseek/` | ✅ provider page + wheel (8 references) |
| `ZAI_API_KEY` | `zai/` (international) — provider reads `api_key or get_secret_str("ZAI_API_KEY")` | ✅ wheel: `litellm/llms/zai/chat/transformation.py` |
| `ZAI_API_BASE` | override base URL for `zai/` | ✅ same file |
| `BIGMODEL_API_KEY` | `bigmodel/` (domestic Zhipu) | ✅ provider page + wheel (13 references) |
| `BIGMODEL_API_BASE` | override base URL for `bigmodel/` (default `https://open.bigmodel.cn`) | ✅ provider page |
| `ZHIPUAI_API_KEY` | ❌ **not recognised** in 1.112.0 (0 occurrences in the wheel) | wheel inspection |
| `GEMINI_API_BASE` / per-provider `api_base=` | Gemini base is `https://generativelanguage.googleapis.com` | provider page |

Proxy equivalents (`config.yaml`): `api_key: os.environ/ZAI_API_KEY`, `api_key: os.environ/BIGMODEL_API_KEY`,
`api_key: os.environ/GEMINI_API_KEY`, `api_key: os.environ/DEEPSEEK_API_KEY`.

---

## 7. Could not confirm / discrepancies to watch

1. **[UNCONFIRMED] DeepSeek native web tools through LiteLLM.** `tools=[{"type": "deepseek_web_search"}]` is not
   implemented or documented in LiteLLM 1.112.0; only the standalone Search API wrapper
   (`litellm.search(search_provider="deepseek")`) is. Pass-through may work (OpenAI-compatible provider) but is
   untested; `web_search_options` **must not** be used (DeepSeek returns 400).
2. **[UNCONFIRMED] GLM `web_search` tool through LiteLLM.** No docs, no provider-specific handling. Passing the tool
   dict straight through `completion(tools=...)` may be dropped/rejected; `extra_body` or a direct HTTP call is safer.
3. **[UNCONFIRMED in docs] Gemini citations field.** `message.annotations[].url_citation` is produced by the code
   (`_convert_grounding_metadata_to_annotations`) but is not documented on the LiteLLM Gemini page; it also does not
   exist for streamed responses (§4).
4. **Docs vs code on Gemini `search_context_size`.** `/docs/completion/web_search` shows
   `web_search_options={"search_context_size": "low"}` for Gemini as if it mattered; the code drops it
   (`Google doesn't support user_location or search_context_size params`). Both providers bill per query, so the
   practical effect is nil — but do not build behaviour on it.
5. **`zai/glm-5.4`** is the current Z.AI flagship per Z.AI docs but has **no** row in LiteLLM's cost map
   (pricing/limits unknown, `completion_cost()` will not price it). LiteLLM's own `zai` page still bills
   `glm-4.7` as "latest flagship".
6. **`gemini/gemini-3-pro-preview`** is documented by Google but absent from LiteLLM's cost map (`gemini-3.1-pro-preview`
   is present). Prefer the latter, or accept unpriced calls.
7. **`deepseek-chat` / `deepseek-reasoner`** still appear in LiteLLM's DeepSeek provider table but are deprecated
   upstream (2026-07-24). Model strings that LiteLLM documents are not a guarantee the provider still serves them.
8. **Gemini API surface moved.** New work on Google's side targets the Interactions API
   (`POST /v1beta/interactions`, `Api-Revision: 2026-05-20`, `tools=[{"type": "google_search"}]`); `generateContent`
   is legacy. LiteLLM exposes both (`/docs/interactions`, `/docs/generateContent`) but `completion()` still maps to
   `generateContent`-style chat. Pick deliberately.

---

## 8. Sources

**LiteLLM (v1.112.0, docs last_updated 2026-12-01)**
- PyPI metadata: <https://pypi.org/pypi/litellm/json>
- Gemini provider: <https://docs.litellm.ai/docs/providers/gemini>
- DeepSeek provider: <https://docs.litellm.ai/docs/providers/deepseek>
- Z.AI provider: <https://docs.litellm.ai/docs/providers/zai>
- BigModel (Zhipu) provider: <https://docs.litellm.ai/docs/providers/bigmodel>
- Web search (chat): <https://docs.litellm.ai/docs/completion/web_search>
- Search API hub: <https://docs.litellm.ai/docs/search/> · DeepSeek search: <https://docs.litellm.ai/docs/search/deepseek>
- Streaming: <https://docs.litellm.ai/docs/completion/stream> · Usage: <https://docs.litellm.ai/docs/completion/usage>
- Input params: <https://docs.litellm.ai/docs/completion/input> · Exceptions: <https://docs.litellm.ai/docs/exception_mapping>
- Interactions: <https://docs.litellm.ai/docs/interactions> · generateContent: <https://docs.litellm.ai/docs/generateContent>
- Cost map: <https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json>
- Source inspected: `litellm-1.112.0-cp310-abi3-win_amd64.whl` →
  `litellm/llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py`, `litellm/llms/zai/chat/transformation.py`,
  `litellm/llms/deepseek/**`, `litellm/search/main.py`, `litellm/constants.py`, `litellm/main.py`

**Google**
- Models: <https://aistudio.google.com/docs/models> (from `ai.google.dev/gemini-api/docs/models`)
- Grounding with Google Search: <https://aistudio.google.com/docs/google-search> ·
  legacy `generateContent` variant: <https://aistudio.google.com/docs/google-search?generate-content=true>
- Pricing/billing: <https://aistudio.google.com/docs/pricing> · <https://aistudio.google.com/docs/billing>
- Docs index: <https://aistudio.google.com/llms.txt>

**DeepSeek**
- Models & pricing: <https://api-docs.deepseek.com/quick_start/pricing>
- Web tools (server-side search/read): <https://api-docs.deepseek.com/guides/web_tools>
- Search & Fetch APIs: <https://api-docs.deepseek.com/guides/search>

**GLM (Zhipu / Z.AI)**
- Z.AI web search guide: <https://docs.z.ai/guides/tools/web-search>
- Z.AI web search API reference (`POST /paas/v4/web_search`, server `https://api.z.ai/api`):
  <https://docs.z.ai/api-reference/tools/web-search>
- BigModel 联网搜索: <https://docs.bigmodel.cn/cn/guide/tools/web-search>
- BigModel Web Search API (`POST /paas/v4/web_search`, server `https://open.bigmodel.cn/api`):
  <https://docs.bigmodel.cn/api-reference/工具-api/网络搜索>
