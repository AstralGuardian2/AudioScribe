# Per-provider web-search & reasoning parameters (LiteLLM 1.112.0)

**Research date:** 2026-12-03 (Asia/Shanghai)
**Target:** `litellm==1.112.0` from `.venv/Lib/site-packages/litellm`; `openai==3.62.2` in the same venv.
**Scope:** the app calls `completion(model="<prefix>/<model>", messages=..., stream=True, stream_options={"include_usage": True}, ...)` and **always** wants the model to be able to search the web by itself (server-side search; no client-side search loop).

**Verdict legend**

| Verdict | Meaning |
|---|---|
| ✅ supported | Works through LiteLLM `completion()` with the printed parameters; citations/usage are reachable. |
| ⚠️ supported with caveats | Works, but citations/usage need special handling or a LiteLLM limitation applies. |
| ❌ unsupported | Not available on the Chat Completions route used by `completion()` (server-side). |
| ❓ unverified | Deduced from vendor docs/LiteLLM code but not exercised against the live API here (no API keys). |

**Method / evidence.** Vendor docs were fetched on 2026-12-02/03 (saved copies under `docs/research/_src_llm/` where noted). LiteLLM behaviour was verified from the installed wheel source and by executing `litellm.utils.get_optional_params(...)` and the provider `transform_request(...)` locally (probe output in §8). Anything not covered by vendor docs **and** wheel code is marked ❓.

---

## 0. TL;DR matrix

| Provider (prefix) | Server-side search via `completion()`? | Parameter to send | Citation channel | Reasoning control (LiteLLM param) |
|---|---|---|---|---|
| `openai/` | ✅ only on search models (`gpt-5-search-api`) | `web_search_options={...}` | `message.annotations[].url_citation` | `reasoning_effort` (model-dependent enum) |
| `anthropic/` | ✅ all current Claude models | `web_search_options={...}` → `tools:[{type:web_search_20250305,…}]` | content blocks `web_search_tool_result` + text `citations[]` | `reasoning_effort` (adaptive) or `thinking={...}` (legacy) |
| `xai/` | ✅ (LiteLLM auto-routes to xAI Responses API) | `web_search_options={...}` | inline markdown `[[n]](url)` in text; non-stream `annotations` | `reasoning_effort` |
| `gemini/` | ✅ | `web_search_options={...}` → `tools:[{googleSearch:{}}]` | `candidates[].groundingMetadata` → non-stream `message.annotations`; **lost in LiteLLM streams** | `reasoning_effort` → `thinkingConfig.thinkingLevel` / `thinkingBudget` |
| `deepseek/` | ✅ via server tools, **not** `web_search_options` | `extra_body={"tools":[{"type":"deepseek_web_search"}]}` | `message.annotations[]` + `message.server_tool_calls[]` (last chunk when streaming) | `thinking={"type":"enabled"/"disabled"}` (no effort levels) |
| `moonshot/` | ❌ on Chat Completions | — (Web search exists only on Kimi Responses `/v1/responses`, not reachable via `completion()`) | n/a | `reasoning_effort` low/high/max (K3.x); `thinking` only via `extra_body` (K2.6) |
| `volcengine/` | ✅ Doubao-search via `web_search_options` | `extra_body={"web_search_options":{}}` (direct param raises in LiteLLM) | `message.annotations[].url_citation`; `usage.tool_usage.web_search` | `thinking={"type":"enabled"/"disabled"}` (no graded effort documented) |
| `dashscope/` | ⚠️ answer only (no citations in OpenAI-compatible mode) | `extra_body={"enable_search":True,"search_options":{...},"include_tool_usage":True}` | **none** on Chat Completions; use Responses/Anthropic protocol for sources | `extra_body={"enable_thinking":True,"reasoning_effort":"low|high|xhigh"}` |
| `bigmodel/` | ✅ GLM `web_search` tool | `tools=[{"type":"web_search","web_search":{...}}]` | inline `[来源：ref_n]` + top-level `web_search[]` (non-stream doc) | `thinking` (auto → `extra_body`) + `reasoning_effort` |
| `zai/` | ✅ GLM `web_search` tool | `tools=[{"type":"web_search","web_search":{...}}]` | inline `[来源：ref_n]` + top-level `web_search[]` (non-stream doc) | `thinking`; `reasoning_effort` only via `extra_body` (LiteLLM rejects it as a first-class param) |

---

## 1. How LiteLLM 1.112.0 handles `web_search_options`

`web_search_options` is a first-class `completion()` argument (`litellm/main.py:~726`, typed `OpenAIWebSearchOptions`) and is listed in `OPENAI_CHAT_COMPLETION_PARAMS` (`litellm/constants.py:948-988`). Runtime routing depends on the provider config:

| Provider | What LiteLLM does with `web_search_options` | Code reference |
|---|---|---|
| `openai` | Forwarded to the wire **unchanged** as `web_search_options` (no tool synthesis). | `llms/openai/chat/gpt_transformation.py:264-306` |
| `anthropic` | Converted to a tool `{"type":"web_search_20250305","name":"web_search"}`; `search_context_size` → `max_uses` (low=1, medium=5, high=10); `user_location.approximate` → Anthropic `user_location`. | `llms/anthropic/chat/transformation.py:2022` (`map_web_search_tool`), branch at `:2281`; constants in `constants.py` |
| `xai` | Sets the request to **Responses API mode** (`responses/bridge_check.py:199-201`); the chat→Responses bridge appends `{"type":"web_search", **options}` to `tools` and drops `search_context_size` in the xAI transformation. The pure-chat path explicitly strips the option if it is ever used (`llms/xai/chat/transformation.py:269-275`). | `responses/bridge_check.py:199`; `completion_extras/litellm_responses_transformation/transformation.py:1377,2188-2214`; `llms/xai/responses/transformation.py:67-101` |
| `gemini` (AI Studio) / `vertex_ai` | Converted to `tools:[{"googleSearch":{}}]`. **`search_context_size` and `user_location` are ignored** by design. | `llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py:1296-1310`, branch `:2513-2515`; `llms/gemini/chat/transformation.py:95-120` |
| `deepseek`, `moonshot`, `dashscope` | Forwarded raw as top-level `web_search_options` (accepted by LiteLLM, but the vendor does not document that field → usually ignored or 4xx). | probe in §8 |
| `volcengine`, `bigmodel`, `zai` | **`UnsupportedParamsError`** — LiteLLM refuses the parameter. Must be placed in `extra_body` / vendor `tools`. | probe in §8 |

`litellm.supports_web_search(model=...)` is only a model-registry lookup (`litellm/utils.py:3579-3603`); it does **not** imply the provider config maps the parameter. Registry flags in `model_prices_and_context_window_backup.json`:

| Provider | models | `supports_web_search=true` | `supports_reasoning=true` |
|---|---:|---:|---:|
| gemini | 89 | 44 | 49 |
| openai | 228 | 66 | 81 |
| anthropic | 24 | 15 | 24 |
| xai | 61 | 39 | 34 |
| deepseek | 17 | 8 | 12 |
| moonshot | 13 | 0 | 6 |
| volcengine | 20 | 0 | 11 |
| dashscope | 64 | 3 | 41 |
| bigmodel | 3 | 0 | 3 |
| zai | 17 | 0 | 10 |

> The registry flags are useful for UI gating (`litellm.supports_web_search`, `litellm.supports_reasoning`) but are not a guarantee that `web_search_options` is mapped (e.g. `deepseek-v4-pro` is flagged, yet the chat config drops non-function tools).

---

## 2. Provider details

### 2.1 OpenAI (`openai/`)

**Web search — ⚠️ supported only on dedicated Chat Completions search models.**

OpenAI's Chat Completions route supports server-side search only through the search models (`gpt-5-search-api`, and the `gpt-4o-search-preview` / `gpt-4o-mini-search-preview` pair, which are deprecated and shut down on 2026-07-23). Regular models (`gpt-6.x`, `gpt-5.x`) require the Responses API `web_search` tool, which is **not** reachable through `completion()` in LiteLLM 1.112.0 (the OpenAI `web_search_options` path is forwarded as-is; there is no chat→Responses bridge for it, except for Bedrock Mantle / GPT-5.4+ function-tool paths). (`developers.openai.com/api/docs/guides/tools-web-search` → "Limitations".)

LiteLLM call (uses the app's exact style):

```python
resp = completion(
    model="openai/gpt-5-search-api",
    messages=[{"role": "user", "content": "What is today's top tech news?"}],
    stream=True,
    stream_options={"include_usage": True},
    web_search_options={
        "search_context_size": "medium",              # "low" | "medium" | "high"
        "user_location": {                            # optional
            "type": "approximate",
            "approximate": {"city": "Hangzhou", "region": "Zhejiang", "country": "CN", "timezone": "Asia/Shanghai"},
        },
    },
)
```

Wire body (LiteLLM forwards it verbatim):

```json
{
  "model": "gpt-5-search-api",
  "messages": [{"role": "user", "content": "What is today's top tech news?"}],
  "stream": true,
  "stream_options": {"include_usage": true},
  "web_search_options": {"search_context_size": "medium"}
}
```

* Search models search **before** answering even without the parameter; use the parameter only to set `search_context_size` / `user_location`.
* Response: `choices[].message.annotations[]` items like
  `{"type":"url_citation","url_citation":{"url":"https://…","title":"…","start_index":0,"end_index":42}}`;
  usage: `usage.prompt_tokens_details.web_search_requests` (LiteLLM cost tracking reads this).
* Streaming: annotations arrive on the message/delta path as OpenAI emits them; LiteLLM's OpenAI streaming handler forwards the raw chunks, so the final assistant message must be assembled to get `annotations`. No schema conflict with `stream_options.include_usage`.

**Reasoning — `reasoning_effort` (string).**

```python
reasoning_effort="medium"   # litellm normalizes a dict {"effort": "...", "summary": "..."} to the string for chat
```

* Supported values are **model-dependent** (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` are the possible universe; the vendor page says so explicitly). Current families: `gpt-6.2-astra`/`gpt-6.2-sol` reject `none`; `gpt-6.1-sol` rejects `none` and `minimal` and defaults to `medium`; `gpt-5.2` supports `none`+`xhigh` but not `minimal` (registry flags); `gpt-5-search-api` registry: `minimal=true`, `xhigh=false`.
* LiteLLM: passes the string through for OpenAI chat; a dict is normalized (`llms/openai/chat/gpt_reasoning_transformation.py:97-113,389-419`). Levels the model map explicitly refuses are dropped with a warning if `drop_params`/declared levels allow; a hard API 400 is still possible on models newer than the installed map.
* If you send `reasoning_effort` together with **function tools** on `gpt-5.4+`, LiteLLM silently switches the request to the Responses API (`responses/bridge_check.py:253-285`). That is *not* triggered by `web_search_options` for regular OpenAI models.
* UI: expose `reasoning_effort`; enum per model, default `medium` for most GPT-5/6 families.

---

### 2.2 Anthropic (`anthropic/`)

**Web search — ✅ supported (all current Claude models).**

LiteLLM call:

```python
resp = completion(
    model="anthropic/claude-sonnet-5",
    messages=[{"role": "user", "content": "What changed in AI this week?"}],
    stream=True,
    stream_options={"include_usage": True},
    web_search_options={
        "search_context_size": "medium",     # low→max_uses 1, medium→5, high→10
        "user_location": {"type": "approximate", "approximate": {"city": "San Francisco", "country": "US"}},
    },
)
```

Wire body (LiteLLM synthesizes the tool):

```json
{
  "model": "claude-sonnet-5",
  "max_tokens": 4096,
  "messages": [{"role": "user", "content": "What changed in AI this week?"}],
  "stream": true,
  "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]
}
```

Notes:

* LiteLLM 1.112.0 always emits the **basic** `web_search_20250305` tool. Anthropic now also has `web_search_20260209` (dynamic filtering) and `web_search_20260318` (response inclusion) versions (`platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool`). To use those, pass them yourself: `tools=[{"type":"web_search_20260209","name":"web_search","allowed_callers":["direct"]}]` — the Anthropic provider passes `tools` through.
* Response: content blocks `server_tool_use` (name `web_search`, input.query), `web_search_tool_result` (content[] with `url`, `title`, `page_age`, `encrypted_content`), and text blocks with `citations[]` of `{"type":"web_search_result_location","url","title","encrypted_index","cited_text"}`. Usage: `usage.server_tool_use.web_search_requests` (LiteLLM maps it to `usage.prompt_tokens_details.web_search_requests`).
* **Multi-turn caveat:** when `thinking` is enabled and the assistant message contains tool calls (incl. server tool use), the next request must resend `thinking_blocks` (and the `web_search_tool_result` blocks with their `encrypted_content`). LiteLLM passes `thinking_blocks` if the caller includes them; otherwise the API returns 400 unless `litellm.modify_params=True` drops thinking (`docs.litellm.ai/docs/reasoning_content`).
* Streaming: Anthropic streams `content_block_start` for `server_tool_use`/`web_search_tool_result` and `citations_delta`. LiteLLM stores the tool results in `provider_specific_fields.web_search_results` and per-chunk citations in `provider_specific_fields.citation`; `stream_chunk_builder` reassembles `citations` on the final message (`llms/anthropic/chat/handler.py:889-1216`, `litellm_core_utils/streaming_chunk_builder_utils.py:1812-1840`). Without assembling the chunks, you must read those provider fields yourself.

**Reasoning — adaptive for 4.6+, legacy budget for ≤4.5.**

| Model generation | Recommended LiteLLM parameter | What LiteLLM sends |
|---|---|---|
| Claude 4.6+/5.x (adaptive) | `reasoning_effort="low|medium|high|xhigh|max"` | `{"thinking":{"type":"adaptive","display":"summarized"},"output_config":{"effort":"<level>"}}` |
| Claude ≤4.5 (legacy) | `thinking={"type":"enabled","budget_tokens":N}` (N ≥ 1024, N < max_tokens) | `{"thinking":{"type":"enabled","budget_tokens":N}}` |

* Effort mapping for adaptive models: `minimal→low`, `low→low`, `medium→medium`, `high→high`, `xhigh→xhigh`, `max→max` (`REASONING_EFFORT_TO_OUTPUT_CONFIG_EFFORT`, `llms/anthropic/chat/transformation.py`). `none` → `{"type":"disabled"}` where allowed; always-on models (Opus 5.5, Fable/Mythos 5.x) simply get no thinking parameter.
* Legacy budget mapping via `reasoning_effort` (`_map_reasoning_effort`): `minimal`=1024, `low`=1024, `medium`=2048, `high`=4096, `xhigh`=8192, `max`=16384 (`constants.py`).
* If you send `thinking={"type":"enabled","budget_tokens":2000}` to a Claude 4.6+ model, LiteLLM translates it to an adaptive effort instead of passing the budget (probe: → `{"thinking":{"type":"adaptive"},"output_config":{"effort":"low"}}`). Prefer `reasoning_effort` for those models.
* UI: expose `reasoning_effort` with `low, medium, high, xhigh, max`; label `xhigh`/`max` as high-cost. For older Claude 4.5 snapshots, expose a token-budget slider instead.

---

### 2.3 xAI (`xai/`)

**Web search — ✅ supported via automatic Responses API bridge.**

xAI deprecated Live Search on `/v1/chat/completions`; the current search path is the Agent Tools API on `/v1/responses`. LiteLLM 1.112.0 detects `web_search_options` for `xai` and reroutes the chat request to the Responses API, then converts the response back to a chat completion (`responses/bridge_check.py:199-201`; bridge at `completion_extras/litellm_responses_transformation/`).

```python
resp = completion(
    model="xai/grok-4.7",
    messages=[{"role": "user", "content": "What is xAI's latest model?"}],
    stream=True,
    stream_options={"include_usage": True},
    web_search_options={"filters": {"allowed_domains": ["x.ai"]}},   # any dict; search_context_size is dropped for xAI
)
```

Wire request (Responses API, built by the bridge):

```json
{
  "model": "grok-4.7",
  "input": [{"role": "user", "content": "What is xAI's latest model?"}],
  "tools": [{"type": "web_search", "filters": {"allowed_domains": ["x.ai"]}}],
  "stream": true
}
```

`web_search_options` keys supported by xAI's tool: `filters.allowed_domains` / `filters.excluded_domains` (≤5 each, not both), `enable_image_understanding`, `enable_image_search`, `user_location` (`{type:"approximate", country, city, region, timezone}`); `search_context_size` is **removed** by the xAI transformation (`llms/xai/responses/transformation.py:67-101`). `x_search` (X/Twitter) exists only on the Responses API and is **not** reachable through `completion()`; call `litellm.responses()` with `tools=[{"type":"x_search"}]` if you need it.

Response/citations:

* Default Responses API behavior: inline markdown links `[[1]](https://…)` embedded in the answer text (`docs.grok.com/developers/tools/citations`).
* Top-level `response.citations` = complete URL list (only on the Responses API object, not in the chat bridge).
* `output[].content[].annotations[]` = `{"type":"url_citation","url","start_index","end_index","title":"<number>"}`. LiteLLM's non-stream chat bridge converts these to `choices[].message.annotations` (`completion_extras/.../transformation.py:1122-1130`); the **stream** bridge does not map annotations (verified: no annotation handling in `OpenAiResponsesToChatCompletionStreamIterator`), so streamed text carries the inline `[[n]](url)` links only.
* Usage: `usage.server_side_tool_usage_details.web_search_calls`; LiteLLM also folds xAI's `usage.cost` into response cost (`docs.litellm.ai/docs/completion/web_search`).

**Reasoning — `reasoning_effort` (string, model-dependent).**

```python
reasoning_effort="high"     # message parameter; LiteLLM forwards it on chat / maps to reasoning.effort on Responses
```

| Model | Accepted `reasoning_effort` |
|---|---|
| grok-4.7 / grok-4.6 | `low`, `medium`, `high` (default), `xhigh` |
| grok-4.5 | `low`, `medium`, `high` (default); `xhigh` is treated as `high` |
| grok-4.3 | `none`, `low` (default), `medium` — only model that can disable reasoning |
| grok-4.20-multi-agent | `low`, `medium`, `high`, `xhigh` (controls agent count) |

(`docs.grok.com/developers/model-capabilities/text/reasoning`.) Do **not** send `presence_penalty`, `frequency_penalty`, or `stop` with reasoning models on chat completions — xAI returns 400.

---

### 2.4 Gemini (`gemini/`)

**Web search — ✅ supported.**

```python
resp = completion(
    model="gemini/gemini-3.8-flash",
    messages=[{"role": "user", "content": "What is the latest Gemini release?"}],
    stream=True,
    stream_options={"include_usage": True},
    web_search_options={},     # search_context_size/user_location are ignored for Gemini
    reasoning_effort="high",   # optional; drives generationConfig.thinkingConfig below
)
```

Wire body (Google AI Studio `generateContent`):

```json
{
  "contents": [{"role": "user", "parts": [{"text": "What is the latest Gemini release?"}]}],
  "tools": [{"googleSearch": {}}],
  "generationConfig": {"thinkingConfig": {"thinkingLevel": "high", "includeThoughts": true}}
}
```

* The native tool is `googleSearch` (legacy `google_search` / `googleSearchRetrieval` / `enterpriseWebSearch` / `urlContext` also accepted by LiteLLM). Vertex AI uses the same mapping. `search_context_size`/`user_location` have no equivalent — LiteLLM intentionally drops them (`_map_web_search_options` docstring).
* Response (non-streaming): `candidates[0].groundingMetadata` with
  `webSearchQueries: [...]`, `groundingChunks[].web.{uri,title}`, `groundingSupports[].{segment,groundingChunkIndices,confidenceScores}`, `searchEntryPoint`.
  LiteLLM converts this to OpenAI-style `choices[].message.annotations` (`_convert_grounding_metadata_to_annotations`, `vertex_and_google_ai_studio_gemini.py:3458-3613`); Gemini 2.x usage is clamped to 1 per prompt, Gemini 3.x counts each `webSearchQueries` entry (`web_search_billing_unit: per_query` in the cost map).
* **Streaming limitation (LiteLLM):** the annotation conversion is only called from `transform_response` (non-streaming). The Gemini streaming handler does not convert `groundingMetadata`, so streamed LiteLLM chunks expose **no `annotations`** and (consequently) LiteLLM cannot count `web_search_requests` from the stream. If citations are required, call the same model with `stream=False` for the citation display path, or read the raw provider response outside LiteLLM. ❓ vendor streaming does include grounding metadata in GenerateContent chunks; LiteLLM just doesn't surface it.
* If you also pass function tools, avoid `googleSearchRetrieval` (removed on Gemini 3+ next to function declarations); plain `googleSearch` + function declarations is accepted by the Gemini API, and LiteLLM keeps `googleSearch` when `keeps_search_tools_with_functions` is true.

**Reasoning — `reasoning_effort` → `thinkingConfig`.**

| Gemini family | LiteLLM sends | `reasoning_effort` accepted |
|---|---|---|
| Gemini 3+ (`3.8-flash`, `3.1-pro`, `3-pro`, `3-flash`) | `thinkingConfig.thinkingLevel` | `low`, `medium`, `high` (+ `minimal` only on models whose API supports it, e.g. 3.6-flash/3.5-flash-lite/3-flash; `3.8-flash` rejects `minimal`); `none`/`disable` → `low` (or `minimal` where supported) because Gemini 3 cannot disable thinking |
| Gemini 2.5 and earlier | `thinkingConfig.thinkingBudget` | `none`→0, `low`→1024, `medium`→2048, `high`→4096 |

* Google's per-model level table (fetched 2026-12-03): `gemini-3.8-flash` → low/medium/high; `3.6-flash` → minimal/low/medium/high; `3.1-pro-preview` → low/medium/high; `3-pro-preview` → low/high; `gemini-2.5-*` default off with low/medium/high; Gemini 4 families add `xhigh`.
* LiteLLM **does not send a default level** when `reasoning_effort` is omitted — the Gemini API default applies (e.g. 3.8-flash defaults to `medium`, 3-pro to `high`). If the UI should be deterministic, always send a level.
* For Gemini 3+ prefer `reasoning_effort`; an Anthropic-style `thinking={"type":"enabled","budget_tokens":N}` is accepted but the budget is **dropped with a warning** (probe in §8). `includeThoughts` defaults to true in LiteLLM (`litellm.gemini_include_thoughts_default`); thought summaries therefore appear in `reasoning_content`.
* Native control via `extra_body` is possible because the Gemini body merges `extra_body` last: `extra_body={"generationConfig":{"thinkingConfig":{"thinkingLevel":"high","includeThoughts":True}}}` (`llms/vertex_ai/gemini/transformation.py:1288,1559`).

---

### 2.5 DeepSeek (`deepseek/`)

**Web search — ✅ native server tools, but ❌ `web_search_options`.**

DeepSeek supports server-side web search in Chat Completions via extension tool types, **not** via `web_search_options` (`api-docs.deepseek.com/guides/web_tools`). LiteLLM's DeepSeek chat config silently drops every non-`function` tool (`llms/deepseek/chat/transformation.py:258-325`, warning at transform time), so a normal `tools=[{"type":"deepseek_web_search"}]` never reaches the wire. Use `extra_body`, which the HTTP handler merges **after** the provider transform and therefore overrides the body (`llms/custom_httpx/llm_http_handler.py:1147,1187-1196`).

```python
resp = completion(
    model="deepseek/deepseek-flash",                 # web tools are documented for deepseek-flash
    messages=[{"role": "user", "content": "What is new in DeepSeek V4.1?"}],
    stream=True,
    stream_options={"include_usage": True},
    thinking={"type": "enabled"},                    # optional: deep-thinking search
    extra_body={
        "tools": [
            {"type": "deepseek_web_search"},         # search (and deep thinking search)
            {"type": "deepseek_read_url"},           # optional URL reading
        ]
    },
)
```

Wire body after `extra_body` merge:

```json
{
  "model": "deepseek-flash",
  "messages": [{"role": "user", "content": "What is new in DeepSeek V4.1?"}],
  "stream": true,
  "stream_options": {"include_usage": true},
  "thinking": {"type": "enabled"},
  "tools": [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}]
}
```

Behaviour/response:

* Thinking disabled → the model decides whether to search. Thinking enabled + `deepseek_web_search` → *deep thinking search* (multi-step search/open/find).
* Non-stream: `message.annotations[]` = `{"type":"url_citation","url_citation":{"url","title","start_index","end_index"}}` (indices count code points in `content`); `message.server_tool_calls[]` = steps `{reasoning_content, calls:[{type,kind,action,sources,page,status,error}]}`; usage `usage.server_tool_use.web_search_requests`.
* Streaming: `delta.reasoning_content`/`delta.content` as usual; progress in `choice.server_tool_event` (`step_reasoning_done`, `call_started`, `call_completed`); the complete `server_tool_calls` and `annotations` are sent **once in the last chunk** (the one carrying `finish_reason`). Collect the last chunk or you lose citations.
* Restrictions: `web_search_options` returns 400 when these tools are declared (and is unsupported anyway); `response_format` other than `text`, `logprobs`, `top_logprobs` return 400; `tool_choice` cannot force the search tools; only `deepseek_web_search` / `deepseek_read_url` / `safety_check` / `title` may be combined; multi-turn must resend `server_tool_calls` (and thinking mode must resend `reasoning_content`).
* LiteLLM caveat: DeepSeek's `annotations`/`server_tool_calls` are not part of LiteLLM's typed chat model; whether they survive in `provider_specific_fields` is ❓. The reliable route for citations is to inspect the raw response (or use DeepSeek's standalone Search API via `litellm.search(provider="deepseek")`, `llms/deepseek/search/transformation.py`).
* There is also a separate DeepSeek **Search API** `POST /v1/tools/search` (max query 128 chars, count ≤50) that LiteLLM exposes through its search abstraction — not a server-side chat tool, but useful if the app can run a search step itself.

**Reasoning — `thinking` toggle only.**

* `thinking={"type":"enabled"}` / `{"type":"disabled"}`; no `budget_tokens` (LiteLLM warns and drops it).
* `reasoning_effort`: any value except `"none"` enables thinking; `"none"` disables it; if thinking is on, the string is forwarded (`SUPPORTED_REASONING_EFFORTS = minimal, low, medium, high, xhigh, max, ultra`). DeepSeek's current API documents only the enabled/disabled toggle, so treat the effort string as pass-through, not a graded control.
* UI: expose a boolean **Thinking on/off** (values `enabled`/`disabled`), not a level slider.

---

### 2.6 Moonshot / Kimi (`moonshot/`)

**Web search — ❌ on the Chat Completions route used by `completion()`.**

Current Kimi docs (2026-12-03) document `web_search` as a **Responses API** server-side tool: "`tools` supports four tool types: `function`, `namespace`, `custom` (only `apply_patch`), and `web_search`. … `web_search` runs on the server side" (`platform.kimi.ai/docs/api/responses`). The Chat Completions API does not document a server-side search tool. Two non-equivalent alternatives:

1. `litellm.responses(model="moonshot/...", tools=[{"type":"web_search"}])` — ❓ LiteLLM 1.112.0's Moonshot config is chat-only; there is no `moonshot` Responses provider config, so this is not available through LiteLLM.
2. Kimi **official tools** (Formula API): the model emits a normal `function` tool call and **your code** must call `POST /v1/formulas/moonshot/web-search:latest/fibers` and send the result back (`platform.kimi.ai/docs/guide/use-official-tools`). This is client-executed, not server-side.
3. Legacy `$web_search` `builtin_function` tool (older Kimi docs, now removed from the docs index): `tools=[{"type":"builtin_function","function":{"name":"$web_search"}}]`. LiteLLM passes this tool through unchanged (verified transform output), but whether Kimi still accepts it in 2026-12 is ❓. Do not rely on it.

If search must be server-side on Kimi, the practical answer is: **use the Responses API directly (outside `completion()`), or accept a client-side search loop** with the Formula search tool.

**Reasoning — `reasoning_effort` for K3.x.**

| Model | Parameter | Values |
|---|---|---|
| `kimi-k3`, `kimi-k3.1-pro`, `kimi-k3.1-pro-highspeed` | top-level `reasoning_effort` | `low`, `high`, `max` (default `max`); always reasons; `thinking` **not supported** |
| `kimi-k2.7-code` | — | thinking always on, no parameter |
| `kimi-k2.6` | `thinking: {"type":"enabled"|"disabled"}` | on by default; can be disabled |

* LiteLLM 1.112.0 declares `reasoning_effort` for reasoning Moonshot models and forwards it as a bare string (it unwraps `{"effort":...}`) (`llms/moonshot/chat/transformation.py:20-26,99-144`).
* LiteLLM **rejects** `thinking=` for Moonshot (`UnsupportedParamsError`, probe §8). For `kimi-k2.6` send `extra_body={"thinking":{"type":"disabled"}}`.
* Multi-turn: K3/K3.1 must resend the full assistant message including `reasoning_content` (Preserved Thinking); temperature is fixed at 1.0 — do not send it.
* UI: `reasoning_effort` enum `low/high/max` (default max).

---

### 2.7 Volcengine Ark / Doubao (`volcengine/`)

**Web search — ✅ via `web_search_options` in Chat Completions (Doubao Search Custom).**

Ark's Chat Completions (OpenAI-compatible) enables built-in search with an **empty `web_search_options` object**: "`web_search_options` 传入空对象即可启用 Chat API 内置联网搜索，模型会按用户问题自行判断是否搜索。`search_context_size` 和 `user_location` 当前不生效" (`docs.volcengine.com/docs/ark/web-search`; extracted text saved to `docs/research/_src_params/volcengine-web-search.txt`). The older "联网内容插件" only works on the Responses API.

LiteLLM **rejects** `web_search_options=` as a first-class parameter (`UnsupportedParamsError`), because `VolcEngineChatConfig.get_supported_openai_params` does not list it. Put it in `extra_body`:

```python
resp = completion(
    model="volcengine/doubao-seed-2-1-pro-260915",
    messages=[{"role": "user", "content": "今天有什么 AI 热点新闻？"}],
    stream=True,
    stream_options={"include_usage": True},
    thinking={"type": "disabled"},                       # LiteLLM moves this into extra_body
    extra_body={"web_search_options": {}},               # enables Doubao built-in search
)
```

Wire body after merge:

```json
{
  "model": "doubao-seed-2-1-pro-260915",
  "messages": [{"role": "user", "content": "今天有什么 AI 热点新闻？"}],
  "stream": true,
  "stream_options": {"include_usage": true},
  "thinking": {"type": "disabled"},
  "web_search_options": {}
}
```

* Response (Chat API): `choices[].message.annotations[]` = `{"type":"url_citation","url_citation":{"title","url"}}`; `usage.tool_usage.web_search` = search count (vendor example). Streaming: ❓ where the annotation lands in a stream (likely the final delta); the vendor page only shows a non-stream Chat response. `search_context_size`/`user_location` are ignored.
* The Responses API variant (not this app's route) uses `tools:[{"type":"web_search","sources":["doubao"]}]` or `[{"type":"web_search","max_keyword":2}]` for the content plugin, and returns `web_search_call.action.sources` + `annotations` with `publish_time`/`summary`/`site_name`.
* Reasoning: `thinking={"type":"enabled"|"disabled"}` is documented ("深度思考" page, saved to `_src_params/volcengine-deep-thinking.txt`); LiteLLM additionally accepts `"auto"` (per `VolcEngineChatConfig` comment) — ❓ vendor docs in this snapshot list only enabled/disabled. `reasoning_effort` is **not** supported: LiteLLM raises, and the Ark docs show no graded effort parameter. UI: boolean toggle.
* Prerequisite: the Doubao Search service must be activated in the Ark console, otherwise the call errors.

---

### 2.8 DashScope / Qwen (`dashscope/`)

**Web search — ⚠️ answer-only on OpenAI-compatible Chat Completions (no citations).**

Enable with `enable_search: true` and `search_options` in the request body; because LiteLLM doesn't declare these names, they go through `extra_body` (the provider is on `litellm.openai_compatible_providers`, and unknown kwargs are routed there — verified: `enable_thinking=True` → `{"extra_body":{"enable_thinking":true}}`).

```python
resp = completion(
    model="dashscope/qwen4-max",
    messages=[{"role": "user", "content": "杭州明天天气怎么样？"}],
    stream=True,
    stream_options={"include_usage": True},
    extra_body={
        "enable_search": True,
        "include_tool_usage": True,                       # gives usage.x_tools.search.count
        "search_options": {
            "search_strategy": "max",                     # Qwen4/Qwen3.8: turbo (default) | max; NOT agent
            "forced_search": True,                        # optional; always search
            # "freshness": 7,                             # turbo only
            # "assigned_site_list": ["baidu.com"],        # turbo only, ≤25
            # "intention_options": {"prompt_intervene": "..."},
            # "enable_search_extension": True,            # weather/stocks/... vertical data
        },
    },
)
```

Wire body after merge:

```json
{
  "model": "qwen4-max",
  "messages": [{"role": "user", "content": "杭州明天天气怎么样？"}],
  "stream": true,
  "stream_options": {"include_usage": true},
  "enable_search": true,
  "include_tool_usage": true,
  "search_options": {"search_strategy": "max", "forced_search": true}
}
```

* **Citations:** the vendor table explicitly says OpenAI-compatible Chat Completions does **not** return search sources or `[n]` citation markers ("返回搜索来源/角标引用标注 — 不支持"); only the DashScope native protocol returns `search_info.search_results[]` (`index,title,url`) and only DashScope supports `enable_citation`/`citation_format`. On the Responses/Anthropic-compatible protocols (not `completion()`) sources arrive in `web_search_call.action.sources` / `web_search_tool_result`. So with this app's call shape expect grounded answers but **no citation URLs** — if the UI must show sources, use the Responses API directly or the native DashScope endpoint.
* Qwen4/Qwen3.8 restriction: `search_strategy: "agent"` is not supported on Chat Completions (use Responses `web_search` for agentic retrieval); `turbo`/`max` are supported. Omni/Qwen3.5-3.7 can use `agent`.
* Usage: `usage.x_tools.search.count` (with `include_tool_usage: true`) or `usage.plugins.search.count` on native DashScope. `prompt_tokens_details.cached_tokens` etc. are unaffected by search.
* Multimodal Qwen models must use the multimodal endpoint and streaming when search is enabled — irrelevant for LiteLLM `completion()` (text endpoint), so prefer text models or Qwen4-Max for this app.

**Reasoning — `enable_thinking` + `reasoning_effort` / `thinking_budget`.**

| Model family | Default thinking | Effort control |
|---|---|---|
| qwen4-max | on | `reasoning_effort`: `low`, `high`, `xhigh` documented (vendor also accepts `medium→high`, `max→xhigh`, `none` disables); `thinking_budget` 1–262144 mutually exclusive with `reasoning_effort`; default budget 131072 |
| qwen3.8-max | on | `reasoning_effort`: `low`, `medium`, `xhigh` (default xhigh); no `thinking_budget` mixing |
| qwen3.x plus/flash | mostly on (3.6/3.5) / off (qwen-plus, qwen-flash) | `enable_thinking` bool + `thinking_budget`; `reasoning_effort` support varies |

LiteLLM call:

```python
completion(
    model="dashscope/qwen4-max",
    messages=[...],
    reasoning_effort="high",        # declared by DashScope provider; forwarded top-level
    extra_body={
        "enable_thinking": True,    # must be extra_body; `thinking` is NOT the DashScope name
        # "thinking_budget": 8192,  # alternative; do not combine with reasoning_effort
        "preserve_thinking": True,  # multi-turn: resend reasoning_content
    },
)
```

* UI: expose `reasoning_effort` enum `low / high / xhigh` for qwen4-max (show `medium`/`max` as aliases that the vendor maps), plus a "thinking on/off" switch (`enable_thinking`). Keep `thinking_budget` out of the normal UI or put it behind "advanced".

---

### 2.9 BigModel / 智谱 GLM (`bigmodel/`)

**Web search — ✅ GLM `web_search` tool.**

```python
resp = completion(
    model="bigmodel/glm-5.3",
    messages=[{"role": "user", "content": "2025年4月的重要财经事件"}],
    stream=True,
    stream_options={"include_usage": True},
    tools=[{
        "type": "web_search",
        "web_search": {
            "enable": "true",
            "search_engine": "search_pro",       # search_std | search_pro | search_pro_sogou | search_pro_quark
            "search_result": "true",
            "count": "5",                        # 1–50
            "search_recency_filter": "noLimit",  # oneDay | oneWeek | oneMonth | oneYear | noLimit
            "search_domain_filter": "www.sohu.com",
            "content_size": "high",              # summary length
            "search_prompt": "你是一位财经分析师…",
        },
    }],
)
```

Wire: the tool object is passed through verbatim by `BigModelChatConfig` (verified §8). LiteLLM does not map `web_search_options` for BigModel (it raises), so do not use it.

* Response: answer `content` contains inline `[来源：ref_n]` markers; the response also carries a top-level `web_search` array of `{content, icon, link, media, publish_date, refer, title}` (vendor non-stream example). Streaming behaviour/citation shape: ❓ (vendor example is non-streaming; likely the same array on the final chunk).
* `thinking` is automatically placed in `extra_body` by LiteLLM; `reasoning_effort` is a declared first-class param for BigModel and is sent top-level.
* Reasoning: `thinking={"type":"enabled"|"disabled"}`; `reasoning_effort` (`max` default, `high`, `low` for GLM-5.3/5.4; GLM-5.2 additionally `xhigh/medium/minimal/none` with vendor mappings). GLM-5.3/5.4 use **forced thinking** — `thinking.type=disabled` returns an error.
* UI for GLM-5.3/5.4: hide the off switch, expose `reasoning_effort` enum `low/high/max`.

---

### 2.10 Z.AI (`zai/`)

**Web search — ✅ GLM `web_search` tool (same shape as BigModel).**

```python
resp = completion(
    model="zai/glm-5.3",
    messages=[{"role": "user", "content": "What are the latest AI news today?"}],
    stream=True,
    stream_options={"include_usage": True},
    tools=[{
        "type": "web_search",
        "web_search": {
            "enable": "True",
            "search_engine": "search-prime",   # Z.AI English docs: search-prime (BigModel uses search_pro)
            "search_result": "True",
            "count": "5",
            "search_recency_filter": "noLimit",
            "content_size": "high",
        },
    }],
)
```

Wire: `tools` passes through unchanged (verified §8). LiteLLM raises if `web_search_options` is passed to `zai`; use the tool.

* Response: inline `[来源：ref_n]` in `content` + top-level `web_search` array (`link/title/content/media/refer`), per the Z.AI non-stream example. Streaming citation shape ❓.
* Reasoning: `thinking={"type":"enabled"|"disabled"}` is declared for reasoning GLM models and goes top-level. `reasoning_effort` is **not** declared by `ZAIChatConfig` and LiteLLM raises (`UnsupportedParamsError`); Z.AI documents `reasoning_effort` for GLM-5.2+ — send it via `extra_body={"reasoning_effort":"high"}` ❓ (likely reaches the wire; not exercised).
* GLM-5.4/5.3/5.3-Flash use forced thinking (disabled errors), same as BigModel. UI: `low/high/max` for GLM-5.3+, hide off toggle.

---

## 3. Reasoning UI matrix ("推理强度")

| Provider | UI control | Wire parameter | Enum / range | Notes |
|---|---|---|---|---|
| openai | Level | `reasoning_effort` | model-dependent subset of `none, minimal, low, medium, high, xhigh, max` | default `medium` most models; `gpt-5-search-api` supports at least `minimal/low/medium/high` |
| anthropic | Level | `reasoning_effort` | `low, medium, high, xhigh, max` | maps to adaptive `output_config.effort` + `thinking.type=adaptive`; `minimal`→`low`; `none` disables where allowed |
| anthropic (≤4.5) | Budget | `thinking={"type":"enabled","budget_tokens":N}` | N ≥ 1024 and < `max_tokens` | LiteLLM maps `low/medium/high/xhigh/max` → 1024/2048/4096/8192/16384 |
| xai | Level | `reasoning_effort` | grok-4.7/4.6: `low, medium, high, xhigh`; grok-4.5: `low, medium, high`; grok-4.3: `none, low, medium` | `none` only on grok-4.3 |
| gemini | Level | `reasoning_effort` | 3.8-flash/pro: `low, medium, high`; 3.6-flash/3.5-flash-lite: +`minimal`; 2.5: `low, medium, high` (+`none`) | maps to `thinkingLevel` (3+) / `thinkingBudget` (2.5); no default sent if omitted |
| deepseek | On/Off | `thinking` | `{"type":"enabled"}` / `{"type":"disabled"}` | no budget; `reasoning_effort` only toggles on/off and is forwarded |
| moonshot | Level (K3.x) | `reasoning_effort` | `low, high, max` (default max) | K2.6: on/off via `extra_body={"thinking":{"type":"disabled"}}`; K3 ignores `thinking` |
| volcengine | On/Off | `thinking` | `{"type":"enabled"}` / `{"type":"disabled"}` (`auto` in LiteLLM code) | no graded effort documented |
| dashscope | Level + On/Off | `reasoning_effort` (top-level) + `extra_body.enable_thinking` | qwen4-max: `low, high, xhigh` (accepts medium/max with mapping); qwen3.8-max: `low, medium, xhigh` | `thinking_budget` alternative (1–262144) in `extra_body`; never combine with `reasoning_effort` |
| bigmodel | Level + On/Off | `reasoning_effort` (top-level) + `thinking` (auto extra_body) | GLM-5.3/5.4: `low, high, max`; GLM-5.2: `max, xhigh, high, medium, low, minimal, none` | 5.3/5.4 forced thinking |
| zai | Level + On/Off | `extra_body.reasoning_effort` + `thinking` | GLM-5.3/5.4: `low, high, max`; GLM-5.2: as above | 5.3/5.4 forced thinking; LiteLLM rejects first-class `reasoning_effort` |

> **UI safety:** store the value as a provider-specific enum, not a single global scale. Providers that only accept on/off (DeepSeek, Volcengine) must not receive `"high"`, and providers with forced thinking (GLM-5.3/5.4, Claude Opus 5.5, Kimi K3) must not receive an "off" request.

---

## 4. Model-list metadata (cross-check)

| Provider list endpoint | Search-capable flag? | Reasoning-capable flag? | Practical source |
|---|---|---|---|
| Anthropic `GET /v1/models` | **Yes** — `capabilities.server_tools.web_search.supported` (true if any tool version accepted) | **Yes** — `capabilities.thinking.types.<type>.supported` (e.g. `adaptive`, `between_tools`, `disabled`), plus effort availability | `platform.claude.com/docs/en/models/overview#using-the-models-api` and web-search page |
| Gemini `GET /v1beta/models` (`models.list`) | No | **Yes** — `thinking: boolean` (whether the model supports thinking); no thinking-level/level list | `aistudio.google.com/api-reference/models/list-models` |
| OpenAI `GET /v1/models` | No (id/object/created/owned_by only) | No | model pages / LiteLLM registry |
| xAI `GET /v1/models` | No | No | docs / registry |
| DeepSeek `GET /models` | No | No | docs / registry |
| Moonshot `GET /v1/models` | No | No | docs / registry |
| Volcengine Ark model list | ❓ (Ark's model list has capability tags such as "深度思考" in the *console*, but the OpenAI-compatible `/models` response is bare) | ❓ | docs model list page |
| DashScope / Qwen | No | No | docs model list |
| BigModel / Z.AI | No | No | docs model list |

Practical recommendation: gate the UI from `litellm.supports_web_search(model)` / `litellm.supports_reasoning(model)` plus your own per-provider allow-list (the registry flags are incomplete for the Chinese providers and for `web_search_options` mapping).

---

## 5. Parameters LiteLLM drops/rejects, and streaming conflicts

### 5.1 Rejected or silently dropped

| Situation | Effect | Workaround |
|---|---|---|
| `web_search_options=` for `volcengine`, `bigmodel`, `zai` | `UnsupportedParamsError` before any request | `extra_body={"web_search_options":{}}` (Volcengine) or vendor `tools` (BigModel/Z.AI) |
| `thinking=` for `moonshot`, `dashscope` | `UnsupportedParamsError` (not a declared param) | `extra_body={"thinking": ...}` (Moonshot K2.6) / `extra_body={"enable_thinking": ...}` (DashScope) |
| `reasoning_effort=` for `zai`, `volcengine` | `UnsupportedParamsError` | Z.AI: `extra_body={"reasoning_effort": ...}`; Volcengine: no equivalent documented |
| `tools=[{"type":"deepseek_web_search"}]` | **Silently dropped** by `DeepSeekChatConfig.drop_unsupported_tools` (warning only) | `extra_body={"tools":[...]}` (extra_body merges last) |
| `web_search_options` for `openai` on a non-search model | Forwarded as-is; OpenAI returns 400 | Use `gpt-5-search-api`, or call the Responses API (`litellm.responses`) for `gpt-6.x`/`gpt-5.x` |
| `web_search_options` for `deepseek`/`moonshot`/`dashscope` | Accepted by LiteLLM and forwarded raw; vendor ignores or 400s | Use the provider-native parameter in §2 |
| Gemini `search_context_size` / `user_location` | Silently ignored (tool is always plain `googleSearch`) | Not available through this path |
| xAI `search_context_size` | Removed with an INFO log | Not supported by xAI |
| Anthropic `search_context_size` | Mapped to `max_uses` (1/5/10), not a context size | Fine, just documented behaviour |
| Gemini 3+ `thinking.budget_tokens` | Budget dropped with warning; only `includeThoughts` used | Send `reasoning_effort` (thinking level) |
| `thinking.budget_tokens` for DeepSeek | Budget dropped with warning | Enabled/disabled only |
| `response_format` (≠ text), `logprobs`, `top_logprobs` with DeepSeek web tools | Vendor 400 | Don't combine |
| `presence_penalty`/`frequency_penalty`/`stop` on xAI reasoning models (chat) | Vendor 400 | Omit |
| `temperature` on Kimi K3 / K2.6-with-thinking | Vendor error (fixed at 1.0 / 0.6) | Omit |
| `thinking.type=disabled` on GLM-5.3/5.4, Claude Opus 5.5, Kimi K3 | Vendor 400 | Hide the off switch for those models |

### 5.2 Streaming / usage collection

| Provider | `stream_options.include_usage` | Where search usage/citations land |
|---|---|---|
| openai (search models) | OK | `usage.prompt_tokens_details.web_search_requests` in the final usage chunk; annotations in streamed message deltas |
| anthropic | OK | usage `server_tool_use.web_search_requests`; citation deltas in `provider_specific_fields.citation`; tool results in `provider_specific_fields.web_search_results`; assemble with `stream_chunk_builder` to get `message.citations` |
| xai (bridge) | OK | `usage.server_side_tool_usage_details.web_search_calls`; **annotations are not mapped in the stream bridge** — inline `[[n]](url)` markdown remains in text |
| gemini | OK | **citations/annotations are absent in LiteLLM streams**; `web_search_requests` not populated from streamed `groundingMetadata` (code-verified) → cost/usage for search may be 0 on streaming calls |
| deepseek | OK | annotations + `server_tool_calls` only in the **last** chunk; `usage.server_tool_use` in final usage chunk; LiteLLM does not type these extension fields ❓ |
| moonshot | OK | n/a (no server search) |
| volcengine | OK | `usage.tool_usage.web_search` on Chat; annotations likely final delta ❓ |
| dashscope | OK | `usage.x_tools.search.count` only with `include_tool_usage: true`; no sources/citations in OpenAI-compatible Chat |
| bigmodel / zai | OK | inline `[来源：ref_n]` in text; top-level `web_search[]` documented non-stream only ❓ |

**Bottom line for the app:** keep `stream=True` + `stream_options={"include_usage": True}` everywhere. If the UI must show clickable sources, the safe providers are OpenAI search models, Anthropic, xAI (inline links), DeepSeek (last chunk), Volcengine (annotations), BigModel/Z.AI (inline refs). Gemini and DashScope lose citations on this streaming path.

---

## 6. Recommended implementation matrix (app's call shape)

```python
# Pseudocode: one branch per provider, same completion(...) shell
common = dict(model=..., messages=..., stream=True, stream_options={"include_usage": True})

openai:      completion(**common, web_search_options={"search_context_size": "medium"})          # gpt-5-search-api only
anthropic:   completion(**common, web_search_options={"search_context_size": "medium"},
                        reasoning_effort="high")
xai:         completion(**common, web_search_options={}, reasoning_effort="high")
gemini:      completion(**common, web_search_options={}, reasoning_effort="high")
deepseek:    completion(**common, thinking={"type": "enabled"},
                        extra_body={"tools": [{"type": "deepseek_web_search"}]})
moonshot:    # no server-side search on completion(); use Responses API outside LiteLLM
             completion(**common, reasoning_effort="high")
volcengine:  completion(**common, thinking={"type": "enabled"},
                        extra_body={"web_search_options": {}})
dashscope:   completion(**common, reasoning_effort="high",
                        extra_body={"enable_search": True, "include_tool_usage": True,
                                    "search_options": {"search_strategy": "max"},
                                    "enable_thinking": True})
bigmodel:    completion(**common, reasoning_effort="max",
                        tools=[{"type": "web_search", "web_search": {...}}])
zai:         completion(**common, thinking={"type": "enabled"},
                        extra_body={"reasoning_effort": "high"},
                        tools=[{"type": "web_search", "web_search": {...}}])
```

Operationalisation notes:

1. Do **not** pass `web_search_options` as a generic "always on" switch across all providers: it raises for Volcengine/BigModel/Z.AI and silently does the wrong thing for DeepSeek/Moonshot/DashScope. Use a per-provider adapter.
2. Set `litellm.drop_params=False` (default) so unsupported parameters fail loudly in integration tests; in production, either branch correctly or turn `drop_params=True` only after the per-provider matrix is validated.
3. Collect the final streamed message (`stream_chunk_builder` / accumulate chunks) before reading `annotations`, `provider_specific_fields`, `citations`, and `usage.prompt_tokens_details.web_search_requests`.
4. For Anthropic multi-turn with thinking + search: persist and resend `thinking_blocks` and `web_search_tool_result` blocks (`encrypted_content`), or use one-shot requests.
5. Cost: LiteLLM adds per-search cost when it can read the provider's search count (`search_context_cost_per_query` on Gemini/OpenAI/Anthropic/Perplexity). DeepSeek/Volcengine/DashScope/BigModel/Z.AI search counts are not mapped by 1.112.0 — budget for them outside LiteLLM.

---

## 7. Sources

**LiteLLM**

- Web search docs: <https://docs.litellm.ai/docs/completion/web_search> (mentions `openai, xai, vertex_ai, anthropic, gemini, perplexity`; xAI bridge note; usage field mapping)
- Reasoning docs: <https://docs.litellm.ai/docs/reasoning_content> (anthropic budgets, adaptive migration, `thinking` vs `reasoning_effort`, provider list)
- Provider docs: <https://docs.litellm.ai/docs/providers/deepseek>, <https://docs.litellm.ai/docs/providers/zai>, <https://docs.litellm.ai/docs/providers/bigmodel>, <https://docs.litellm.ai/docs/providers/gemini>
- Wheel code: `.venv/Lib/site-packages/litellm/constants.py:948-988`, `litellm/main.py:726`, `litellm/utils.py:3579`, `responses/bridge_check.py:156-287`, `llms/anthropic/chat/transformation.py:2022-2050,2281`, `llms/vertex_ai/gemini/vertex_and_google_ai_studio_gemini.py:1296-1310,1916-2128,2513-2515,3458-3613`, `llms/xai/chat/transformation.py:264-280`, `llms/xai/responses/transformation.py:67-101`, `llms/deepseek/chat/transformation.py:258-353`, `llms/moonshot/chat/transformation.py:20-160`, `llms/volcengine/chat/transformation.py:47-107`, `llms/dashscope/chat/transformation.py:16-85`, `llms/bigmodel/chat/transformation.py:8-63`, `llms/zai/chat/transformation.py:79-119`, `llms/custom_httpx/llm_http_handler.py:1147,1187-1196`, `completion_extras/litellm_responses_transformation/transformation.py:1377,2188-2214`
- Local model registry: `.venv/Lib/site-packages/litellm/model_prices_and_context_window_backup.json` (`supports_web_search`, `supports_reasoning`, `reasoning_effort_levels`, `supports_*_reasoning_effort`)

**OpenAI**

- Web search guide: <https://developers.openai.com/api/docs/guides/tools-web-search>
- Reasoning guide: <https://developers.openai.com/api/docs/guides/reasoning>

**Anthropic**

- Web search tool: <https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool>
- Extended thinking: <https://platform.claude.com/docs/en/build-with-claude/extended-thinking>
- Effort: <https://platform.claude.com/docs/en/build-with-claude/effort>
- Models API capabilities: <https://platform.claude.com/docs/en/models/overview>

**xAI**

- Web search tool: <https://docs.grok.com/developers/tools/web-search>
- Citations: <https://docs.grok.com/developers/tools/citations>
- Reasoning: <https://docs.grok.com/developers/model-capabilities/text/reasoning>

**Google Gemini**

- Thinking levels: <https://aistudio.google.com/docs/thinking> (saved copy `_src_llm/gemini_google_search.md` and fetched 2026-12-03)
- Grounding with Google Search: <https://aistudio.google.com/docs/grounding/google-search> (saved copy `_src_llm/gemini_google_search.md`)
- Model list resource: <https://aistudio.google.com/api-reference/models/list-models>

**DeepSeek**

- Web tools (Chat/Responses/Messages): <https://api-docs.deepseek.com/guides/web_tools> (saved `_src_llm/https___api_docs_deepseek_com_guides_web_tools_md.txt`)
- Search & Fetch APIs: <https://api-docs.deepseek.com/guides/search>
- Thinking mode: <https://api-docs.deepseek.com/guides/thinking_mode>

**Moonshot / Kimi**

- Responses API `web_search` tool: <https://platform.kimi.ai/docs/api/responses>
- Thinking models / reasoning effort: <https://platform.kimi.ai/docs/guide/use-thinking-models>, <https://platform.kimi.ai/docs/guide/use-reasoning-effort>
- Official tools (Formula API): <https://platform.kimi.ai/docs/guide/use-official-tools>
- Model parameter reference: <https://platform.kimi.ai/docs/api/models-overview>

**Volcengine Ark**

- Web search (Chat `web_search_options`, Responses tools): <https://docs.volcengine.com/docs/ark/web-search> (extracted text in `_src_params/volcengine-web-search.txt`)
- Deep thinking (`thinking.type`): <https://docs.volcengine.com/docs/ark/deep-thinking> (extracted text in `_src_params/volcengine-deep-thinking.txt`)

**DashScope / Qwen**

- Web search: <https://help.aliyun.com/zh/model-studio/web-search> and <https://platform.qianwenai.com/docs/developer-guides/tool-calling/web-search>
- Thinking: <https://platform.qianwenai.com/docs/developer-guides/text-generation/thinking>
- DashScope API reference (reasoning_effort/thinking_budget): <https://help.aliyun.com/zh/model-studio/qwen-api-via-dashscope>

**BigModel**

- Web search: <https://docs.bigmodel.cn/cn/guide/tools/web-search>
- Deep thinking: <https://docs.bigmodel.cn/cn/guide/capabilities/thinking>

**Z.AI**

- Web search: <https://docs.z.ai/guides/tools/web-search>
- Deep thinking: <https://docs.z.ai/guides/capabilities/thinking>

---

## 8. Verification log (local, no API keys)

Command shape used:

```python
from litellm.utils import get_optional_params
get_optional_params(model="<model>", custom_llm_provider="<provider>", web_search_options={"search_context_size": "medium"})
```

Observed `optional_params` (what LiteLLM would hand to the provider transform):

| Model | Result |
|---|---|
| `openai/gpt-5-search-api` | `{"stream": false, "web_search_options": {"search_context_size": "medium"}, "extra_body": {}}` |
| `anthropic/claude-sonnet-5` | `{"tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]}` |
| `xai/grok-4.7` | `{"stream": false, "web_search_options": {...}, "extra_body": {}}` (then bridge_check turns on Responses) |
| `gemini/gemini-3.8-flash` | `{"tools": [{"googleSearch": {}}]}` |
| `deepseek/deepseek-flash` | `{"stream": false, "web_search_options": {...}, "extra_body": {}}` |
| `moonshot/kimi-k3.1-pro` | `{"stream": false, "web_search_options": {...}, "extra_body": {}}` |
| `volcengine/doubao-seed-2-1-pro-260915` | `UnsupportedParamsError: volcengine does not support parameters: ['web_search_options']` |
| `dashscope/qwen4-max` | `{"stream": false, "web_search_options": {...}, "extra_body": {}}` |
| `bigmodel/glm-5.3` | `UnsupportedParamsError: bigmodel does not support parameters: ['web_search_options']` |
| `zai/glm-5.3` | `UnsupportedParamsError: zai does not support parameters: ['web_search_options']` |

Reasoning probes:

| Call | Result |
|---|---|
| `anthropic/claude-opus-4-7, thinking={"type":"enabled","budget_tokens":2000}` | `{"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}` |
| `anthropic/claude-opus-4-7, reasoning_effort="high"` | `{"thinking": {"type": "adaptive", "display": "summarized"}, "output_config": {"effort": "high"}}` |
| `gemini/gemini-3.8-flash, thinking={"type":"enabled","budget_tokens":2000}` | `{"thinkingConfig": {"includeThoughts": true}}` + warning "Dropping thinking.budget_tokens … send reasoning_effort" |
| `gemini/gemini-3.8-flash, reasoning_effort="high"` | `{"thinkingConfig": {"thinkingLevel": "high", "includeThoughts": true}}` |
| `moonshot/kimi-k2.6, thinking={"type":"disabled"}` | `UnsupportedParamsError` → use `extra_body` |
| `volcengine/…, reasoning_effort="high"` | `UnsupportedParamsError` |
| `zai/glm-5.3, reasoning_effort="high"` | `UnsupportedParamsError` → use `extra_body` |
| `zai/glm-5.3, thinking={"type":"enabled"}` | `{"thinking": {"type": "enabled"}}` (top-level) |
| `bigmodel/glm-5.3, thinking=…, reasoning_effort="max"` | `{"reasoning_effort": "max", "extra_body": {"thinking": {"type": "enabled"}}}` |
| `dashscope/qwen4-max, enable_thinking=True` | `{"stream": false, "extra_body": {"enable_thinking": true}}` |
| `deepseek/deepseek-flash, thinking=…, reasoning_effort="high"` | `{"thinking": {"type": "enabled"}, "reasoning_effort": "high"}` |

`DeepSeekChatConfig.transform_request` with `optional_params["tools"] = [{"type":"deepseek_web_search"}]` produced
`{"model":"deepseek-flash","messages":[...]}` — the tool is dropped with the warning "DeepSeek chat completions only supports function tools".
With `extra_body={"tools":[...]}` the handler merges it after the transform (final body contains `tools`).

`ZAIChatConfig` / `BigModelChatConfig.transform_request` with the GLM `web_search` tool produced the tool unchanged in the body.
`MoonshotChatConfig.transform_request` with the legacy `builtin_function` tool produced it unchanged (vendor acceptance unverified).
`VolcEngineChatConfig.transform_request` with `extra_body={"web_search_options":{}}` produced `extra_body: {"web_search_options": {}}` (merged by the HTTP handler).

---

## 9. Open items / unverified

1. **Moonshot server-side search on Chat Completions** — current docs expose `web_search` only on `/v1/responses`; the legacy `$web_search` `builtin_function` tool could not be confirmed (docs page removed). ❓
2. **Streaming citation placement** for Volcengine, BigModel, Z.AI — vendor examples are non-streaming. ❓
3. **LiteLLM survival of DeepSeek extension fields** (`annotations`, `server_tool_calls`) in `ModelResponse`/stream chunks. ❓
4. **Z.AI `reasoning_effort` via `extra_body`** — vendor documents it, LiteLLM rejects the first-class param; passthrough not exercised. ❓
5. **Volcengine `thinking.type="auto"`** — accepted by LiteLLM, not found in the fetched vendor deep-thinking page (only enabled/disabled). ❓
6. **Exact GPT-5/6 model-level effort enums** — vendor docs say model-dependent and the installed registry is a snapshot; read the model page (or `supports_*_reasoning_effort` registry flags) at runtime. ❓
