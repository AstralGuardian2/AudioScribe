# Provider registry for AudioScribe — LiteLLM 1.112.0

Status: **verified 2026-12-03** against the installed wheel at `.venv/Lib/site-packages/litellm` (dist-info `litellm-1.112.0.dist-info/METADATA` → `Version: 1.112.0`) and against vendor documentation as published on 2026-12-02/03.

Scope of evidence used below:

1. **Wheel source** — every prefix, env var, default base URL and model-support list is backed by a `path:line` reference into the installed package.
2. **Official LiteLLM docs** — `https://docs.litellm.ai/docs/providers/<name>.md` (raw markdown, `last_updated: 2026-12-02`). Copies saved in `docs/research/_src_provider/litellm/`.
3. **Vendor docs** — links inline per provider. Copies saved in `docs/research/_src_provider/vendor/`.
4. **Live probes** — unauthenticated `GET` against each list-models URL (expect 401/403 when the route exists and auth is required; 404 means no route). Results are listed in §12.

> Cost-map statement means the model ID is present in the bundled `litellm/model_prices_and_context_window_backup.json` (loaded by `.venv/Lib/site-packages/litellm/litellm_core_utils/get_model_cost_map.py:99`). At runtime LiteLLM may refresh that file from GitHub; set `LITELLM_LOCAL_MODEL_COST_MAP=True` to pin it.

---

## 1. Registry at a glance

| # | Provider | LiteLLM prefix | Default `api_base` in LiteLLM 1.112.0 | API-key env var | `*_API_BASE` override(s) | Recommended default model | In cost map? |
|---|----------|----------------|---------------------------------------|-----------------|--------------------------|---------------------------|--------------|
| 1 | OpenAI | `openai/` | `https://api.openai.com/v1` | `OPENAI_API_KEY` | `OPENAI_BASE_URL`, then `OPENAI_API_BASE` | `openai/gpt-6.2-sol` | yes |
| 2 | Anthropic | `anthropic/` | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` (alt `ANTHROPIC_AUTH_TOKEN`) | `ANTHROPIC_API_BASE`, then `ANTHROPIC_BASE_URL` | `anthropic/claude-sonnet-5-5` | yes |
| 3 | xAI | `xai/` | `https://api.x.ai/v1` | `XAI_API_KEY` (also `litellm.xai_key`) | `XAI_API_BASE` | `xai/grok-4.7` | yes |
| 4 | Moonshot / Kimi | `moonshot/` | `https://api.moonshot.ai/v1` | `MOONSHOT_API_KEY` | `MOONSHOT_API_BASE` | `moonshot/kimi-k3.1-pro` | yes |
| 5 | Volcengine Ark | `volcengine/` | `https://ark.cn-beijing.volces.com/api/v3` | `VOLCENGINE_API_KEY` (chat)¹ | `VOLCENGINE_API_BASE` (chat) | `volcengine/doubao-seed-2-1-pro-260915` | yes |
| 6 | DashScope / Qwen | `dashscope/` (aliases `qwencloud/`, `qwen_ai_platform/`) | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `DASHSCOPE_API_KEY` | `DASHSCOPE_API_BASE` | `dashscope/qwen3.8-flash` | yes |
| 7 | BigModel / 智谱 | `bigmodel/` | `https://open.bigmodel.cn/api/paas/v4` | `BIGMODEL_API_KEY` | `BIGMODEL_API_BASE` | `bigmodel/glm-5.3` | yes (`glm-5.4` missing) |
| 8 | Z.AI / 智谱国际 | `zai/` | `https://api.z.ai/api/paas/v4` | `ZAI_API_KEY` | `ZAI_API_BASE` | `zai/glm-5.3` | yes (`glm-5.4` missing) |
| 9 | Google Gemini | `gemini/` | `https://generativelanguage.googleapis.com` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | `GEMINI_API_BASE` | `gemini/gemini-4-hydrogen` | yes |
| 10 | DeepSeek | `deepseek/` | `https://api.deepseek.com/beta` ² | `DEEPSEEK_API_KEY` | `DEEPSEEK_API_BASE` | `deepseek/deepseek-v4-pro` | yes |

¹ **Volcengine discrepancy:** LiteLLM docs say `ARK_API_KEY` *or* `VOLCENGINE_API_KEY`, but in 1.112.0 the **chat** path only reads `VOLCENGINE_API_KEY` (`get_llm_provider_logic.py:744`); `ARK_API_KEY` is only consulted by embeddings (`main.py:8077-8078`), Responses (`llms/volcengine/responses/transformation.py:123-124`) and video (`llms/volcengine/videos/transformation.py:597-600`). Verified by experiment: with only `ARK_API_KEY` set, `get_llm_provider("volcengine/…")` returns `dynamic_api_key=None`. Use `VOLCENGINE_API_KEY` or pass `api_key=` explicitly.

² **DeepSeek discrepancy:** vendor docs give `https://api.deepseek.com` (OpenAI format); LiteLLM 1.112.0 defaults to **`/beta`** in both the resolver and the chat config (`get_llm_provider_logic.py:773-777`, `llms/deepseek/chat/transformation.py:381,397`). Override with `api_base="https://api.deepseek.com/v1"` if you want the documented non-beta base.

### Prefix registration proof

`litellm.provider_list` is a lazy list of the `LlmProviders` enum (`.venv/Lib/site-packages/litellm/_lazy_imports.py:112-115`), and `get_llm_provider()` treats any `model.split("/")[0]` found in it as a provider prefix (`litellm/litellm_core_utils/get_llm_provider_logic.py:283-305`).

| Prefix | Enum member | `types/utils.py` line |
|---|---|---|
| `openai` | `LlmProviders.OPENAI` | 4752 |
| `xai` | `LlmProviders.XAI` | 4756 |
| `zai` | `LlmProviders.ZAI` | 4757 |
| `bigmodel` | `LlmProviders.BIGMODEL` | 4758 |
| `anthropic` | `LlmProviders.ANTHROPIC` | 4764 |
| `gemini` | `LlmProviders.GEMINI` | 4779 |
| `volcengine` | `LlmProviders.VOLCENGINE` | 4821 |
| `dashscope` | `LlmProviders.DASHSCOPE` | 4824 |
| `moonshot` | `LlmProviders.MOONSHOT` | 4828 |
| `deepseek` | `LlmProviders.DEEPSEEK` | 4837 |

Live check (`litellm.get_llm_provider`, env unset) returned the expected `(model, provider, key, base)` tuple for all ten prefixes; see §12.

---

## 2. OpenAI

**Docs:** <https://docs.litellm.ai/docs/providers/openai> · <https://platform.openai.com/docs/models> · <https://platform.openai.com/docs/api-reference/models/list>

### 2.1 Prefix and base URL
- Prefix: **`openai/`** (bare `gpt-*` names also resolve to `openai`).
- Default base: `https://api.openai.com/v1`.
- Key: `OPENAI_API_KEY`. Optional `OPENAI_ORGANIZATION`.
- Base env resolution order: `OPENAI_BASE_URL` → `OPENAI_API_BASE` → default
  (`llms/openai/common_utils.py:522-530`; also `llms/openai/chat/gpt_transformation.py:1026-1034`).
- `get_llm_provider("openai/gpt-6.2-sol")` → provider `openai`, base `None` (the OpenAI client applies its own default base), key `None` when env unset.

### 2.2 Current models (late 2026)

Vendor model cards (OpenAI "Models" page, fetched 2026-12-03):

| Model ID | Positioning | Price (in/out per MTok) | Cost map |
|---|---|---|---|
| `gpt-6.2-astra` | Most capable, hardest projects | $8 / $40 | ✅ |
| **`gpt-6.2-sol`** | **Go-to everyday/coding/agents — recommended default** | $2 / $10 | ✅ |
| `gpt-6.1-terra` | Fast/efficient, writing + visual reasoning | $1 / $5 | ✅ |
| `gpt-6-luna` | Cheapest, high-volume | $0.1 / $0.5 | ✅ |
| `gpt-5.5` | Previous flagship, still listed | — | ✅ |
| `gpt-5.4-mini` | Small previous-gen tier | — | ✅ |

All six verified present via `litellm.get_model_info()` (context 922k for GPT‑6.2 family in LiteLLM; vendor card says 1.05M context window). Flag: `openai/gpt-6.2-*` are in the 1.112.0 bundled map; older clients would need a newer cost map.

### 2.3 List-models endpoint
- `GET https://api.openai.com/v1/models`
- Header: `Authorization: Bearer $OPENAI_API_KEY`
- Works with a normal API key: yes.
- Response: `{"object":"list","data":[{"id","object":"model","created","owned_by","shutdown_date"?}]}`
  (official API reference; LiteLLM's own implementation only keeps `data[].id`, `llms/openai/chat/gpt_transformation.py:1008-1020`).
- Caveats: returns **every** OpenAI model — embeddings, TTS/STT, image, moderation, realtime, fine-tunes — not just chat models. Filter client-side (e.g. keep IDs matching `gpt-*`/`o*` and exclude `text-embedding`, `whisper`, `tts`, `dall-e`, `sora`, `*-realtime`, `*-transcribe`). Pagination: none (single list as of this snapshot). Probe: `401` without auth → route live.

### 2.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅ (transport-level, not provider-validated), `stream` ✅, `stream_options` ✅ (forwarded; OpenAI config supports it), unknown `extra_body` keys ✅ (passed through unvalidated; OpenAI decides whether to 400). All verified with `litellm.completion(..., mock_response=…)` and `litellm.utils.get_optional_params()`; see §11.

---

## 3. Anthropic (Claude)

**Docs:** <https://docs.litellm.ai/docs/providers/anthropic> · <https://platform.claude.com/docs/en/about-claude/models/overview> · <https://platform.claude.com/docs/en/api/models/list>

### 3.1 Prefix and base URL
- Prefix: **`anthropic/`** (bare `claude-*` also resolves to `anthropic`).
- Default base: `https://api.anthropic.com`; LiteLLM appends `/v1/messages` for chat.
- Key: `ANTHROPIC_API_KEY` (`llms/anthropic/common_utils.py:1717-1724`); `ANTHROPIC_AUTH_TOKEN` is an alternative bearer-token source.
- Base env: `ANTHROPIC_API_BASE` → `ANTHROPIC_BASE_URL` → default (`llms/anthropic/common_utils.py:1702-1710`).

### 3.2 Current models

Vendor "Models overview" (2026-12-03) lists four current API aliases:

| Model ID | Positioning | Cost map |
|---|---|---|
| `claude-fable-5-2` | Highest-end reasoning (1M ctx, $8/$40) | ✅ |
| `claude-opus-5-5` | Frontier Opus (1M ctx, $4/$20) | ✅ |
| **`claude-sonnet-5-5`** | **Balanced default (1M ctx, $2/$10) — recommended** | ✅ |
| `claude-haiku-5-5` | Cheapest current tier | ✅ |
| `claude-opus-5` | Previous generation, still in cost map | ✅ |

Vendor page also shows "Claude Mythos 5.2" in its "All models" table and the cost map has `claude-mythos-5-2`, but it is not in the current API-alias table — treat as unverified for API use. Older `claude-opus-4-*` / `claude-sonnet-4-5` IDs also remain priced in the map.

### 3.3 List-models endpoint
- `GET https://api.anthropic.com/v1/models`
- Headers: `anthropic-version: 2026-10-21` (required by API convention; LiteLLM sends its own version header) and `x-api-key: $ANTHROPIC_API_KEY`. The current official curl example uses `Authorization: Bearer $ANTHROPIC_API_KEY`; Anthropic accepts both. LiteLLM's `AnthropicModelInfo.get_models` uses `v1/models` with its standard auth headers (`llms/anthropic/common_utils.py:703-735, 760+`).
- Works with a normal API key: yes.
- Query params: `after_id`, `before_id`, `lifecycle` (`active|deprecated|retired`, ≤3), `limit` (1–1000, default 20).
- Response: `{"data":[{"type":"model","id":"claude-opus-5-5","display_name", "created_at", "lifecycle", "capabilities":{…}}], "first_id", "last_id", "has_more"}`; newest first.
- Caveats: **paginated** (default 20; follow `after_id`/`last_id` or request `limit=1000`); retired models omitted unless `lifecycle=retired`. Probe: `401` → route live.

### 3.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ⚠️ accepted at the LiteLLM surface but **not in the Anthropic supported-param list and dropped before the provider call** (verified `get_optional_params` returns no `stream_options`; `utils.py:6658` marks it unvalidated), unknown `extra_body` keys ✅ (merged into the Messages request body). `temperature`/`max_tokens` supported; `thinking` is a first-class LiteLLM param.

---

## 4. xAI (Grok)

**Docs:** <https://docs.litellm.ai/docs/providers/xai> · <https://docs.x.ai/developers/models> · <https://docs.x.ai/developers/rest-api-reference/inference/models>

### 4.1 Prefix and base URL
- Prefix: **`xai/`**.
- Default base: `https://api.x.ai/v1` (`litellm/constants.py:359`; `llms/xai/chat/transformation.py:75-80`).
- Key: `XAI_API_KEY` (also `litellm.xai_key`; `llms/xai/common_utils.py:63-73`).
- Base env: `XAI_API_BASE`.

### 4.2 Current models

| Model ID | Status / source | Cost map |
|---|---|---|
| **`xai/grok-4.7`** | **Flagship; current vendor page — recommended default** | ✅ |
| `xai/grok-4.20` | Current vendor page (multi-agent / 1M ctx; logprobs ignored) | ✅ |
| `xai/grok-4.6` | LiteLLM cost map only — vendor page not updated (unverified) | ✅ |
| `xai/grok-4.5` | LiteLLM docs page highlights it; cost map | ✅ |
| `xai/grok-code-fast-1` | Coding model in cost map; `_supports_stop_reason` special-cases it | ✅ |

Vendor page (fetched 2026-12-03) features only `grok-4.7` and `grok-4.20`; `grok-4.7` is "our flagship model", 500K context, $2/$6 per MTok. `grok-4.6`/`4.5`/`code-fast-1` are priced in the wheel but not currently listed by the vendor page — **treat as unverified for availability**.

### 4.3 List-models endpoint
- `GET https://api.x.ai/v1/models`
- Header: `Authorization: Bearer $XAI_API_KEY`
- Works with a normal API key: yes (documented).
- Response: `{"object":"list","data":[{"id":"grok-4.7","object":"model","created","owned_by","aliases":[…],"context_length","capabilities":{"reasoning_effort":[…],"default_reasoning_effort"},"pricing":{prompt_text_token_price, completion_text_token_price, …}}]}`.
- Caveats: includes image/video/realtime/voice models, so filter to chat models; prices are in "USD cents per 100M tokens" and image prices in 1/100,000,000ths of a cent — do not render naively. LiteLLM's own implementation (`llms/xai/common_utils.py:92-104`) prefixes every `data[].id` with `xai/` and drops all metadata. Live probe from this machine failed at the TLS/network layer (`curl` status `000`), so endpoint behavior is **documented + code-verified, not live-probed**.

### 4.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅ (in xAI's supported list, forwarded), unknown `extra_body` keys ✅. xAI's config also supports `web_search_options`, `reasoning_effort`, tools and `seed`; `stop` is dropped for `grok-4*`/`grok-code-fast*` models (`llms/xai/chat/transformation.py:153-201`).

---

## 5. Moonshot / Kimi (月之暗面)

**Docs:** <https://docs.litellm.ai/docs/providers/moonshot> · <https://platform.kimi.ai/docs/models> · <https://platform.kimi.ai/docs/api/list-models>

### 5.1 Prefix and base URL
- Prefix: **`moonshot/`**.
- Default base: `https://api.moonshot.ai/v1` (global). **China base:** `https://api.moonshot.cn/v1` via `api_base` or `MOONSHOT_API_BASE`.
- Key: `MOONSHOT_API_KEY`.
- Code: `llms/moonshot/chat/transformation.py:74,97`; LiteLLM docs explicitly document the two endpoints and the `MOONSHOT_API_BASE` override.

### 5.2 Current models

Vendor model list (2026-12-03) + cost map:

| Model ID | Notes | Cost map |
|---|---|---|
| **`moonshot/kimi-k3.1-pro`** | **Current flagship, 1M ctx — recommended default** | ✅ |
| `moonshot/kimi-k3.1-pro-highspeed` | Faster serving of K3.1 Pro | ✅ |
| `moonshot/kimi-k3` | Previous flagship, 1M ctx | ✅ |
| `moonshot/kimi-k2.7-code` | Coding specialist, 256K ctx | ✅ |
| `moonshot/kimi-k2.6` | Previous-gen multimodal, 256K ctx | ✅ |
| `moonshot/kimi-k2.5` | Older multimodal tier | ✅ |

Vendor page also shows the legacy `moonshot-v1-8k/32k/128k` series and `kimi-latest`; all are in the cost map. `kimi-thinking-preview` has tool calls disabled in LiteLLM (`llms/moonshot/chat/transformation.py:115-135`).

### 5.3 List-models endpoint
- Global: `GET https://api.moonshot.ai/v1/models`; China: `GET https://api.moonshot.cn/v1/models`.
- Header: `Authorization: Bearer $MOONSHOT_API_KEY`
- Works with a normal API key: yes.
- Response: `{"object":"list","data":[{"id":"kimi-k3.1-pro","object":"model","created","owned_by":"moonshot","context_length":…,"supports_image_in":bool,"supports_video_in":bool,"supports_reasoning":bool}]}`
- Caveats: keys from `platform.kimi.ai` and `platform.kimi.com` **are not interchangeable** (vendor warning); 401 means key/endpoint mismatch. Probe: `401` on both `.ai` and `.cn` domains → routes live.

### 5.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅ (forwarded), unknown `extra_body` keys ✅. Provider quirks handled by LiteLLM: `temperature` clamped to ≤1 (and dropped for reasoning models), `functions` unsupported, `tool_choice="required"` not supported, `max_completion_tokens` mapped to `max_tokens` (`llms/moonshot/chat/transformation.py:115-170`).

---

## 6. Volcengine Ark (字节跳动火山引擎方舟)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/volcano> · model list: <https://docs.volcengine.com/docs/ark/model-list> · Models API: <https://docs.volcengine.com/docs/ark/models-api>

### 6.1 Prefix and base URL
- Prefix: **`volcengine/`** (model string `volcengine/<model-or-endpoint-id>`).
- Default base: `https://ark.cn-beijing.volces.com/api/v3`.
- Key: `VOLCENGINE_API_KEY` for chat in 1.112.0; `ARK_API_KEY` also accepted for embeddings/responses/videos (see §1 footnote).
- Base env: `VOLCENGINE_API_BASE` (chat); `ARK_API_BASE` is honoured by the Responses/videos configs and proxy model checks.
- Code: `get_llm_provider_logic.py:741-744`; `llms/volcengine/chat/transformation.py`; `llms/volcengine/common_utils.py:24-36`.

### 6.2 Current models

Vendor Ark model list (2026-12-03) + cost map:

| Model ID | Notes | Cost map |
|---|---|---|
| **`volcengine/doubao-seed-2-1-pro-260915`** | **Newest Doubao Seed 2.1 Pro (1M ctx) — recommended default** | ✅ |
| `volcengine/doubao-seed-2-1-turbo-260628` | Faster/cheaper 2.1 Turbo (256K ctx) | ✅ |
| `volcengine/doubao-seed-2-1-lite-260915` | Lightweight 2.1 (1M ctx) | ✅ |
| `volcengine/doubao-seed-2-0-pro-260215` | Previous-gen Pro (256K ctx) | ✅ |
| `volcengine/doubao-seed-evolving` | Current "Seed Evolving" Coding/Agent model | ❌ missing |
| `volcengine/doubao-seed-2-0-lite-260428` | LTS lightweight model | ❌ missing |

Flag: the two ❌ IDs appear on the vendor list but have no price/context entry in the 1.112.0 cost map — LiteLLM will raise `ModelNotMappedError` for spend/context lookup (request itself still routes). Also note Volcengine distinguishes **base model IDs** (`doubao-seed-2-1-pro-260915`) from **endpoint IDs** (`ep-...`); both are accepted as the model string after `volcengine/`.

### 6.3 List-models endpoint
- `GET https://ark.cn-beijing.volces.com/api/v3/models`
- Auth: `Authorization: Bearer <Ark API key>` (the API supports signature auth too; light testing uses the API key).
- Works with a normal API key: yes.
- Response: `{"object":"list","data":[{"id","name","object":"model","created","domain","version","api_supported":{…},"context_window","max_output_tokens","modalities":{"input_modalities":[…],"output_modalities":[…]}, "features":{"tools":{…},"thinking":{…},"structured_outputs":{…},"batch":{…},"cache":{…}},"effort":{"supported_levels":[…],"default_level":…}}]}`
- Caveats: it enumerates **model versions visible to the account** (newest first), not endpoint IDs; filter `domain` in `{LLM, VLM}` and `api_supported` for chat. It can be empty if no models are visible to the key. Probe: `401` → route live.

### 6.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅, unknown `extra_body` keys ✅. Supported chat params are explicitly listed in `llms/volcengine/chat/transformation.py:59-84` (includes `stream`, `stream_options`, `thinking`, tools, `seed`). LiteLLM moves `thinking={"type":"enabled|disabled|auto"}` into `extra_body` (`map_openai_params`), so avoid duplicating it inside `extra_body`.

---

## 7. DashScope / Alibaba Cloud Bailian (阿里云百炼 Qwen)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/dashscope> · models: <https://help.aliyun.com/zh/model-studio/models> · OpenAI-compat: <https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope> · List models: <https://help.aliyun.com/en/model-studio/list-models>

### 7.1 Prefix and base URL
- Prefix: **`dashscope/`**. 1.112.0 also registers `qwencloud/` (international rebrand) and `qwen_ai_platform/` (mainland rebrand) as sibling routes.
- Default base: `https://dashscope.aliyuncs.com/compatible-mode/v1` (China/Beijing). International: `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`.
- Key: `DASHSCOPE_API_KEY` (also per-alias `QWENCLOUD_API_KEY` / `QWEN_AI_PLATFORM_API_KEY` accepted by the dashscope-family config).
- Base env: `DASHSCOPE_API_BASE`.
- Code: `llms/dashscope/common_utils.py:22,29,119-131`; `get_llm_provider_logic.py:918-922`.

### 7.2 Current models

Vendor "选择模型" page (2026-12-03) and cost map:

| Model ID | Positioning (vendor) | Cost map |
|---|---|---|
| `dashscope/qwen4-max` | 复杂推理与编程 (top reasoning/coding) | ✅ |
| `dashscope/qwen3.8-max` | 2.4T MoE flagship (vendor list API example; not on the 3-card selector) | ✅ |
| **`dashscope/qwen3.8-flash`** | **快速且低成本 — recommended default for bulk correction** | ✅ |
| `dashscope/qwen3.7-plus` | 性能、速度与成本均衡 | ✅ |
| `dashscope/qwen3.5-plus` | Previous-gen balanced | ✅ |
| `dashscope/qwen3-vl-plus` | Multimodal (vision) | ✅ |

All six priced in the bundled map (input context ~991,808 tokens for the max/flash/plus text models; 260,096 for `qwen3-vl-plus`). Vendor also offers `qwen-max-latest` / `qwen-flash-latest` aliases managed by LiteLLM's latest-alias mechanism (v1.109.0+).

### 7.3 List-models endpoint
- Official: `GET https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/models`
  (Singapore `…ap-southeast-1…`, Hong Kong `…cn-hongkong…`, Frankfurt `…eu-central-1…`, Tokyo `…ap-northeast-1…`; US: `https://dashscope-us.aliyuncs.com/api/v1/models`).
- Header: `Authorization: Bearer $DASHSCOPE_API_KEY`
- Works with a normal API key: yes, **but only with the workspace-scoped `maas.aliyuncs.com` host**; the `WorkspaceId` subdomain is mandatory (it is not the chat base `dashscope.aliyuncs.com`).
- Response: `{"code":null,"message":null,"success":true,"output":{"total":373,"page_no":1,"page_size":20,"models":[{"model":"qwen3.8-max","name","description","provider":"qwen","capabilities":["Reasoning","VU","TG"],"inference_provider":"aliyun-bailian","features":["cache","function-calling"],"prices":[…],"published_time","inference_metadata":{…}}]}}` — note the ID field is **`model`**, not `id`.
- Query params: `page_no`, `page_size`, `name` (fuzzy), provider/capability/deployment filters.
- Caveats: requires the workspace ID; not documented on the OpenAI-compatible base. The chat-compatible host also answers `GET /compatible-mode/v1/models` with **401** (route live), and `GET /api/v1/models` on `dashscope.aliyuncs.com` returns **401**; however, the official docs only describe the workspace-host schema above, so **do not rely on the compatible-mode list without checking the response shape** (unverified). Probes: 401 on all three.

### 7.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅ (forwarded), unknown `extra_body` keys ✅. `reasoning_effort` is explicitly supported (`llms/dashscope/chat/transformation.py`); `cache_control` is preserved for DashScope. For international/China region switches, set `api_base`/`DASHSCOPE_API_BASE` explicitly.

---

## 8. BigModel / 智谱 AI (国内)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/bigmodel> · GLM-5.4: <https://docs.bigmodel.cn/cn/guide/models/glm-5.4> · release notes: <https://docs.bigmodel.cn/cn/update/new-releases> · pricing: <https://docs.bigmodel.cn/cn/guide/start/pricing>

### 8.1 Prefix and base URL
- Prefix: **`bigmodel/`** (domestic platform). Use `zai/` for the international platform — separate credentials and base URL.
- Default base: `https://open.bigmodel.cn/api/paas/v4` (LiteLLM builds the full chat URL `/api/paas/v4/chat/completions`; it also recognises the coding path `/api/coding/paas/v4`).
- Key: `BIGMODEL_API_KEY`.
- Base env: `BIGMODEL_API_BASE` (`llms/bigmodel/common_utils.py:15,40-45`).

### 8.2 Current models

Vendor release notes: **GLM-5.4 API launched 2026-12-02** (one day before this report); GLM-5.3 was the previous flagship (2026-11); GLM-5.3-Flash/FlashX are the fast tiers.

| Model ID | Status | Cost map |
|---|---|---|
| `bigmodel/glm-5.4` | Newest flagship (1M ctx; Loop Transformer) — **missing from 1.112.0 map** | ❌ |
| **`bigmodel/glm-5.3`** | **Previous/current flagship, always-on thinking — recommended default** | ✅ |
| `bigmodel/glm-5.3-flash` | Fast multimodal tier | ✅ |
| `bigmodel/glm-5.3-flashx` | Fast text tier | ✅ |
| `bigmodel/glm-5.2` | Previous gen | ❌ |
| `bigmodel/glm-4.7` | Older gen | ❌ |

Flag: only the three GLM‑5.3 entries exist in the bundled map. `glm-5.4` requests will route but LiteLLM cannot price/context them until the cost map is refreshed. GLM-5.3/5.4 always run with thinking enabled (`thinking.type: "disabled"` is rejected); `reasoning_effort` accepts `low`, `high`, `max` (default `max`).

### 8.3 List-models endpoint
- **No officially documented public list-models endpoint.** The BigModel docs index (`https://docs.bigmodel.cn/llms.txt`) lists no "list models" API page, and the API reference only covers chat/responses/messages/images/audio/embeddings.
- Undocumented route: `GET https://open.bigmodel.cn/api/paas/v4/models` — unauthenticated probe returns **401** (route exists); the coding variant `https://open.bigmodel.cn/api/coding/paas/v4/models` also returns 401. A community report (2026) confirms `Authorization: Bearer <api_key>` returns OpenAI-style `{data:[{id, owned_by}]}`; the Responses-style host `https://open.bigmodel.cn/api/v1/models` reportedly returns `models[].slug`.
- Verdict for the refresh button: **implement it as an optional/experimental path, not a guaranteed contract** — it works in practice but is not documented; code defensively and fall back to the static curated list above. Works with a normal key: **unverified** (route existence verified via 401 only).

### 8.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅ (LiteLLM docs show `stream_options={"include_usage": true}` for GLM-5.3, forwarded), unknown `extra_body` keys ✅. `thinking` and `reasoning_effort` are first-class. Note GLM‑5.3 always-on thinking: sending `thinking.type="disabled"` returns an error from the provider.

---

## 9. Z.AI (智谱 AI 国际)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/zai> · GLM-5.4: <https://docs.z.ai/guides/llm/glm-5.4> · pricing: <https://docs.z.ai/guides/overview/pricing> · OpenAPI: <https://docs.z.ai/openapi.json>

### 9.1 Prefix and base URL
- Prefix: **`zai/`**.
- Default base: `https://api.z.ai/api/paas/v4` (`llms/zai/chat/transformation.py:14,54-57`).
- Key: `ZAI_API_KEY`.
- Base env: `ZAI_API_BASE`.
- Coding Plan keys use a different base (`https://api.z.ai/api/coding/paas/v4`); standard API keys and Coding Plan keys are managed separately since 2026-10-16 (Z.AI docs).

### 9.2 Current models

Z.AI docs index features GLM-5.4, GLM-5.3-Flash/FlashX, GLM-5.3, GLM-5.2, GLM-5-Turbo.

| Model ID | Status | Cost map |
|---|---|---|
| `zai/glm-5.4` | Newest flagship (1M ctx) — **missing from 1.112.0 map** | ❌ |
| **`zai/glm-5.3`** | **Current stable flagship, 1M ctx — recommended default** | ✅ |
| `zai/glm-5.3-flash` | Fast tier, 1M ctx | ✅ |
| `zai/glm-5.3-flashx` | Fast text tier | ❌ (not under `zai/`) |
| `zai/glm-5.2` | Previous gen | ✅ |
| `zai/glm-5` | Older flagship | ✅ |

Flag: `glm-5.4` and `zai/glm-5.3-flashx` have no entry in the bundled map (the `bigmodel/glm-5.3-flashx` entry does exist; do not reuse it across providers).

### 9.3 List-models endpoint
- **No documented public list-models endpoint.** `https://docs.z.ai/openapi.json` exposes 14 paths and none is `/models`; the docs index has no models-list page.
- Undocumented route: `GET https://api.z.ai/api/paas/v4/models` — unauthenticated probe returns **401** (route exists). A third-party report dated 2026-11-25 states an authenticated GET with a Coding Plan key returns 200 with 13 models, and `https://api.z.ai/api/coding/paas/v4/models` returns the same list. Another project's provider notes claim "Z.AI exposes no models-listing endpoint" — the two claims conflict, so treat this as **undocumented and unstable**.
- Verdict: implement refresh as best-effort only; ship the static curated list as the fallback. Works with a normal key: **unverified** (401 route probe only).

### 9.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅, unknown `extra_body` keys ✅. Same GLM always-on-thinking caveat as BigModel; `reasoning_effort` supported.

---

## 10. Google Gemini (confirm)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/gemini> · models: <https://ai.google.dev/gemini-api/docs/models> · Models API: <https://ai.google.dev/api/models>

### 10.1 Prefix and base URL
- Prefix: **`gemini/`** (Google AI Studio / Gemini API). Vertex AI is a separate `vertex_ai/` prefix.
- Default base: `https://generativelanguage.googleapis.com`; LiteLLM appends `/{v1beta}/models/...` (`llms/gemini/common_utils.py:405-410`).
- Key: `GEMINI_API_KEY` or `GOOGLE_API_KEY` — **`GOOGLE_API_KEY` wins** in the resolution order (`llms/gemini/common_utils.py:413-414`).
- Base env: `GEMINI_API_BASE`.

### 10.2 Current models

Vendor models page (2026-12-03): Gemini 4 family — Carbon (strongest reasoning), Neon (frontier fast), Hydrogen (everyday), Argon (deprecated); plus stable Gemini 3.8 Flash.

| Model ID | Status | Cost map |
|---|---|---|
| `gemini/gemini-4-carbon` | Strongest reasoning (1M ctx) | ✅ |
| `gemini/gemini-4-neon` | Frontier speed/intelligence | ✅ |
| **`gemini/gemini-4-hydrogen`** | **Default recommendation for new projects (vendor: "use Gemini 4 Hydrogen")** | ✅ |
| `gemini/gemini-4-argon` | **Deprecated** — routes to Carbon | ✅ |
| `gemini/gemini-3.8-flash` | Stable previous-generation Flash | ✅ |
| `gemini/gemini-3.6-flash` | Older stable Flash | ✅ |

All six in cost map. Note the `gemini-4-argon` deprecation: requests are auto-routed to `gemini-4-carbon` and billed at Carbon rates — do not ship it as a default.

### 10.3 List-models endpoint
- `GET https://generativelanguage.googleapis.com/v1beta/models`
- Header: `x-goog-api-key: $GEMINI_API_KEY` (**required**; the `?key=` query form also exists but the header is the recommended transport and is what LiteLLM uses, `llms/gemini/common_utils.py:437-440`).
- Query: `pageSize` (default 50, max 1000), `pageToken`; `nextPageToken` in the response means more pages.
- Works with a normal API key: yes.
- Response: `{"models":[{"name":"models/gemini-4-hydrogen","displayName","description","inputTokenLimit","outputTokenLimit","supportedGenerationMethods":["generateContent",…],"temperature",…}],"nextPageToken"?}`.
- Caveats: IDs come back as `models/<id>` — **strip the `models/` prefix** before prepending `gemini/` (LiteLLM does exactly this in `process_model_name`, `llms/gemini/common_utils.py:420-426`). Pagination is real; filter `supportedGenerationMethods` for `generateContent` to exclude embedding/imagen/veo models. Probe: `403` without a key → route live.

### 10.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅ (translated to `streamGenerateContent`), `stream_options` ⚠️ accepted but dropped before the provider call (not in Gemini's supported list; LiteLLM handles usage internally), unknown `extra_body` keys ✅ (merged into `generateContent` body — invalid shapes will be rejected by Google). `temperature` support is model-dependent: `get_supported_openai_params` returned `temperature=False` for `gemini-3.8-flash` but `True` for `gemini-4-hydrogen`.

---

## 11. DeepSeek (confirm)

**Docs:** LiteLLM: <https://docs.litellm.ai/docs/providers/deepseek> · pricing: <https://api-docs.deepseek.com/quick_start/pricing> · List models: <https://api-docs.deepseek.com/api/list-models>

### 11.1 Prefix and base URL
- Prefix: **`deepseek/`**.
- Default base in LiteLLM 1.112.0: **`https://api.deepseek.com/beta`** (`get_llm_provider_logic.py:773-777`; `llms/deepseek/chat/transformation.py:381,397`). Vendor documents `https://api.deepseek.com` for the OpenAI-compatible API and `https://api.deepseek.com/anthropic` for the Anthropic-compatible API. Override with `DEEPSEEK_API_BASE` or per-call `api_base`, e.g. `https://api.deepseek.com/v1`.
- Key: `DEEPSEEK_API_KEY`.

### 11.2 Current models

Vendor "Models & Pricing" (2026-12-03) currently lists exactly two models, both 1M context / 384K max output:

| Model ID | Notes | Cost map |
|---|---|---|
| **`deepseek/deepseek-v4-pro`** | **Flagship (V4-Pro-0813) — recommended default** | ✅ |
| `deepseek/deepseek-flash` | Fast/cheap (V4.1-Flash-1017), supports vision | ✅ |
| `deepseek/deepseek-v4-flash` | **Legacy name** — still accepted, served by V4.1 Flash and billed at Flash price | ✅ |
| `deepseek/deepseek-v4-flash-vision-exp` | Legacy experimental vision name, retired | ✅ |
| `deepseek/deepseek-chat` | Legacy alias, 131K ctx | ✅ |
| `deepseek/deepseek-reasoner` | Legacy reasoner, 131K ctx | ✅ |

Vendor footnote (1): `deepseek-flash` is the current name; `deepseek-v4-flash`/`-vision-exp` are retired and mapped to V4.1 Flash. Do not offer the legacy names as first-class choices.

### 11.3 List-models endpoint
- `GET https://api.deepseek.com/models`
- Header: `Authorization: Bearer $DEEPSEEK_API_KEY`
- Works with a normal API key: yes.
- Response: `{"object":"list","data":[{"id":"deepseek-flash","object":"model","owned_by":"deepseek","name":"DeepSeek-V4.1-Flash","context_window":1048576,"max_output_tokens":393216,"input_modalities":["text","image"],"output_modalities":["text"],"effort":{"supported_levels":["low","high","max"],"default_level":"high"},"api_capabilities":{…}}]}`
- Caveats: only two current models; legacy names may appear depending on account. Probe: `401` → route live.

### 11.4 Parameter validation
`api_base` ✅, `api_key` ✅, `timeout` ✅, `stream` ✅, `stream_options` ✅ (forwarded), unknown `extra_body` keys ✅. `thinking` (`{"type":"enabled"|"disabled"}`) and `reasoning_effort` are first-class (`llms/deepseek/chat/transformation.py`); vision content is forwarded only for models that support it.

---

## 12. Cross-provider evidence and validation results

### 12.1 List-models endpoint matrix

| Provider | URL | Auth header | Live probe (no key) | Normal key sufficient? | Documented |
|---|---|---|---|---|---|
| OpenAI | `https://api.openai.com/v1/models` | `Authorization: Bearer …` | 401 | yes | yes |
| Anthropic | `https://api.anthropic.com/v1/models` | `x-api-key` (+`anthropic-version`) or Bearer | 401 | yes | yes |
| xAI | `https://api.x.ai/v1/models` | `Authorization: Bearer …` | n/a (TLS `000`) | yes | yes |
| Moonshot | `https://api.moonshot.ai/v1/models` / `.cn/v1/models` | `Authorization: Bearer …` | 401 / 401 | yes | yes |
| Volcengine | `https://ark.cn-beijing.volces.com/api/v3/models` | `Authorization: Bearer …` | 401 | yes | yes |
| DashScope | `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/models` | `Authorization: Bearer …` | 401 | yes (needs WorkspaceId host) | yes |
| BigModel | `https://open.bigmodel.cn/api/paas/v4/models` | `Authorization: Bearer …` | 401 | unverified | **no** (undocumented) |
| Z.AI | `https://api.z.ai/api/paas/v4/models` | `Authorization: Bearer …` | 401 | unverified | **no** (undocumented) |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/models` | `x-goog-api-key` | 403 | yes | yes |
| DeepSeek | `https://api.deepseek.com/models` | `Authorization: Bearer …` | 401 | yes | yes |

### 12.2 Parameter validation matrix

| Param | All 10 providers? | Notes / evidence |
|---|---|---|
| `api_base` | ✅ | Completion/transport-level param; coerced to string with an explicit error if non-str (`get_llm_provider_logic.py:299-302`). Base must be the provider root (LiteLLM appends `/chat/completions`, `/v1/messages`, `:generateContent`, etc.). |
| `api_key` | ✅ | Transport-level; passed per call, also settable via env. |
| `timeout` | ✅ | Transport-level; accepts seconds or `httpx.Timeout`. Verified with `litellm.completion(..., timeout=12, mock_response=…)` for all ten. |
| `stream` | ✅ | In `PROVIDER_UNVALIDATED_PARAMS` (`litellm/utils.py:6658`) — never checked against a provider's supported list. |
| `stream_options` | ✅ accepted | Also in `PROVIDER_UNVALIDATED_PARAMS`. **Forwarded** for OpenAI/xAI/Moonshot/Volcengine/DashScope/BigModel/Z.AI/DeepSeek; **dropped** for Anthropic and Gemini (their `get_optional_params` output has no `stream_options`; LiteLLM reports usage itself). |
| unknown `extra_body` keys | ✅ | `extra_body` is a recognised LiteLLM parameter; its **contents are not validated** — merged into the provider request body. Providers may reject unknown fields. Verified via mock completion for all ten; provider transforms live in `llms/<provider>/…`. |

`litellm.utils.get_optional_params` (`litellm/utils.py:5900`) is the validation layer; `stream`, `stream_options`, `user` and `max_retries` are explicitly excluded from provider rejection (`litellm/utils.py:6650-6671`). For 8 of 10 providers `stream_options` survives `get_optional_params`; Anthropic/Gemini drop it there.

### 12.3 Live prefix resolution (`litellm.get_llm_provider`, env unset)

```
openai      openai/gpt-6.2-sol                 -> provider=openai      base=None (SDK default https://api.openai.com/v1)
anthropic   anthropic/claude-opus-5-5          -> provider=anthropic   base=None (SDK default https://api.anthropic.com)
xai         xai/grok-4.7                       -> provider=xai         base=https://api.x.ai/v1
moonshot    moonshot/kimi-k3.1-pro             -> provider=moonshot    base=https://api.moonshot.ai/v1
volcengine  volcengine/doubao-seed-2-1-pro-260915 -> provider=volcengine base=https://ark.cn-beijing.volces.com/api/v3
dashscope   dashscope/qwen4-max                -> provider=dashscope   base=https://dashscope.aliyuncs.com/compatible-mode/v1
bigmodel    bigmodel/glm-5.3                   -> provider=bigmodel    base=https://open.bigmodel.cn/api/paas/v4
zai         zai/glm-5.3                        -> provider=zai         base=https://api.z.ai/api/paas/v4
gemini      gemini/gemini-3.8-flash            -> provider=gemini      base=None (default https://generativelanguage.googleapis.com)
deepseek    deepseek/deepseek-v4-pro           -> provider=deepseek    base=https://api.deepseek.com/beta
```

Also verified: all curated model IDs resolve through `litellm.get_model_info()` **except** the explicitly flagged missing ones (`glm-5.4` under both `bigmodel/` and `zai/`, `zai/glm-5.3-flashx`, `doubao-seed-evolving`, `doubao-seed-2-0-lite-260428`, `bigmodel/glm-5.2`, `bigmodel/glm-4.7`).

---

## 13. Unverified / caveats / to-watch

1. **xAI `/v1/models` live behavior** — TLS probe failed from this machine (`curl` 000). URL/schema come from vendor docs and LiteLLM source; re-test from the app environment.
2. **BigModel and Z.AI list-models** — routes exist (401 without auth) but are **undocumented**. Community reports say they return OpenAI-style lists; treat as best-effort refresh with static fallback.
3. **DashScope `compatible-mode/v1/models`** — route answers 401, but only the workspace-scoped `maas.aliyuncs.com` endpoint has documented schema. If the app only has an API key (no WorkspaceId), the refresh button may need the workspace host from account settings, or fall back to the curated list.
4. **Volcengine `ARK_API_KEY`** — documented as accepted, but the 1.112.0 chat path only reads `VOLCENGINE_API_KEY`. Use `VOLCENGINE_API_KEY` for chat.
5. **DeepSeek `/beta` default** — LiteLLM default differs from vendor docs; pin `api_base=https://api.deepseek.com/v1` unless beta features are needed.
6. **Cost-map gaps** — `glm-5.4` (both Zhipu providers), `zai/glm-5.3-flashx`, `doubao-seed-evolving`, `doubao-seed-2-0-lite-260428`, `bigmodel/glm-5.2`, `bigmodel/glm-4.7`. Requests still route; spend/context lookups will raise `ModelNotMappedError` until the map is refreshed (`LITELLM_LOCAL_MODEL_COST_MAP` / remote cost map).
7. **Rapid model churn** — vendor pages are dated 2026-12-02/03; GLM‑5.4 shipped 2026-12-02 and is not in the wheel. Re-run the verification script (below) before freezing the app's catalogue.
8. **Anthropic auth header** — current vendor curl uses `Authorization: Bearer`; LiteLLM uses `x-api-key`. Both work for the Claude API; use `x-api-key` for parity with LiteLLM.
9. **Gemini `temperature`** — model-dependent; `gemini-3.8-flash` reports no `temperature` support via LiteLLM's supported-param list, while Gemini 4 models do. Do not send `temperature` blindly.
10. **DashScope/Qwen aliases** — `qwencloud/` and `qwen_ai_platform/` are registered in 1.112.0; `dashscope/` remains the most portable prefix.

---

## 14. Source index

### LiteLLM docs (markdown; `last_updated: 2026-12-02`)
- OpenAI — <https://docs.litellm.ai/docs/providers/openai>
- Anthropic — <https://docs.litellm.ai/docs/providers/anthropic>
- xAI — <https://docs.litellm.ai/docs/providers/xai>
- Moonshot — <https://docs.litellm.ai/docs/providers/moonshot>
- Volcengine — <https://docs.litellm.ai/docs/providers/volcano>
- DashScope — <https://docs.litellm.ai/docs/providers/dashscope>
- BigModel — <https://docs.litellm.ai/docs/providers/bigmodel>
- Z.AI — <https://docs.litellm.ai/docs/providers/zai>
- Gemini — <https://docs.litellm.ai/docs/providers/gemini>
- DeepSeek — <https://docs.litellm.ai/docs/providers/deepseek>
- Cost map source — <https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json>

### Vendor docs
- OpenAI models — <https://platform.openai.com/docs/models> · List models — <https://platform.openai.com/docs/api-reference/models/list>
- Anthropic models — <https://platform.claude.com/docs/en/about-claude/models/overview> · List models — <https://platform.claude.com/docs/en/api/models/list>
- xAI models — <https://docs.x.ai/developers/models> · List models — <https://docs.x.ai/developers/rest-api-reference/inference/models>
- Kimi models — <https://platform.kimi.ai/docs/models> · List models — <https://platform.kimi.ai/docs/api/list-models>
- Volcengine model list — <https://docs.volcengine.com/docs/ark/model-list> · Models API — <https://docs.volcengine.com/docs/ark/models-api>
- DashScope models — <https://help.aliyun.com/zh/model-studio/models> · List models — <https://help.aliyun.com/en/model-studio/list-models> · OpenAI compat — <https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope>
- BigModel GLM-5.4 — <https://docs.bigmodel.cn/cn/guide/models/glm-5.4> · releases — <https://docs.bigmodel.cn/cn/update/new-releases> · pricing — <https://docs.bigmodel.cn/cn/guide/start/pricing>
- Z.AI GLM-5.4 — <https://docs.z.ai/guides/llm/glm-5.4> · pricing — <https://docs.z.ai/guides/overview/pricing> · OpenAPI — <https://docs.z.ai/openapi.json>
- Gemini models — <https://ai.google.dev/gemini-api/docs/models> · Models API — <https://ai.google.dev/api/models>
- DeepSeek pricing — <https://api-docs.deepseek.com/quick_start/pricing> · List models — <https://api-docs.deepseek.com/api/list-models> · Quick start — <https://api-docs.deepseek.com/>

### Wheel source references (`.venv/Lib/site-packages/litellm/…`)
- `_lazy_imports.py:112-115` — `provider_list = list(LlmProviders)`
- `types/utils.py:4750-4840` — `class LlmProviders` enum members
- `litellm_core_utils/get_llm_provider_logic.py:283-305` — prefix detection
- `litellm_core_utils/get_llm_provider_logic.py:741-744` — volcengine base/key
- `litellm_core_utils/get_llm_provider_logic.py:773-777` — deepseek base/key
- `litellm_core_utils/get_llm_provider_logic.py:820-836` — xAI, bigmodel, zai
- `litellm_core_utils/get_llm_provider_logic.py:918-932` — dashscope, moonshot
- `llms/openai/common_utils.py:522-530` — OpenAI base/key resolution
- `llms/openai/chat/gpt_transformation.py:984-1034` — OpenAI `/v1/models` + base
- `llms/anthropic/common_utils.py:703-735, 1702-1724` — Anthropic `/v1/models`, base/key
- `llms/xai/chat/transformation.py:75-80` — xAI base; `constants.py:359` — `https://api.x.ai/v1`
- `llms/xai/common_utils.py:63-104` — xAI base/key + `/v1/models`
- `llms/moonshot/chat/transformation.py:74,97` — Moonshot base/URL
- `llms/volcengine/chat/transformation.py:59-84` — supported params
- `llms/volcengine/common_utils.py:24-53` — Volcengine base/headers
- `llms/dashscope/common_utils.py:22,29,119-131` — DashScope base resolution
- `llms/bigmodel/common_utils.py:15,40-45` — BigModel base/key/URL
- `llms/zai/chat/transformation.py:14,54-57` — Z.AI base/key
- `llms/gemini/common_utils.py:405-452` — Gemini `v1beta`, base/key, `/models`, `models/` strip
- `llms/deepseek/chat/transformation.py:381,397` — DeepSeek `/beta` base
- `utils.py:5551-5599` — `PreProcessNonDefaultParams`; `utils.py:5900` — `get_optional_params`
- `utils.py:6658` — `PROVIDER_UNVALIDATED_PARAMS = {"user","stream_options","stream","max_retries"}`
- `main.py:2921-2924` — `_openai_key_fallback`
- `main.py:8077-8078` — `ARK_API_KEY` for Volcengine embeddings
- `litellm_core_utils/get_model_cost_map.py:99` — bundled cost-map load
- `model_prices_and_context_window_backup.json` — the 1.112.0 model catalogue (7,149 entries)

### Downloaded source material (this workspace)
- `docs/research/_src_provider/litellm/*.md` — LiteLLM provider pages + `llms.txt`
- `docs/research/_src_provider/vendor/*.html` and `*.md` — vendor model/API pages fetched 2026-12-03 (31 files, ~5.7 MB)

---

## 15. Reproduce the verification

```powershell
# 1. Prefix + default base resolution (from repo root)
@'
import litellm
for m in ["openai/gpt-6.2-sol","anthropic/claude-sonnet-5-5","xai/grok-4.7",
          "moonshot/kimi-k3.1-pro","volcengine/doubao-seed-2-1-pro-260915",
          "dashscope/qwen4-max","bigmodel/glm-5.3","zai/glm-5.3",
          "gemini/gemini-4-hydrogen","deepseek/deepseek-v4-pro"]:
    print(m, "->", litellm.get_llm_provider(m))
'@ | .venv\Scripts\python.exe -

# 2. Cost-map presence for every curated ID
#    (set LITELLM_LOCAL_MODEL_COST_MAP=True to force the bundled snapshot)

# 3. Param validation smoke test (no network)
#    litellm.completion(model=<id>, messages=[...], api_key="sk-test",
#        api_base="https://example.com/v1", timeout=12,
#        extra_body={"probe": True}, mock_response="ok")
```

Report author: provider-researcher · Session date 2026-12-03 · LiteLLM 1.112.0
