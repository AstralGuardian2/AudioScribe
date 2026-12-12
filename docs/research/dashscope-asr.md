# 阿里云百炼 Qwen3-ASR-Flash-Filetrans（`qwen3-asr-flash-filetrans`）录音文件识别 — 官方文档研究报告

> **历史报告（2026-12-02）**：本项目自 2026-12-12 起已切换到
> `qwen-audio-3.1-asr-flash-filetrans`。新模型使用 `input.file_urls`、`parameters` 必填、
> `language_hints` / `diarization_enabled` 等参数，结果结构也不同。请以
> [qwen-audio-asr-filetrans.md](qwen-audio-asr-filetrans.md) 为准，本文件仅保留作旧版核对记录。

- 调研日期：2026-12-02
- 目标模型：`qwen3-asr-flash-filetrans`（Qwen3-ASR-Filetrans / 千问3-ASR-Flash-Filetrans）
- 调研方式：只使用官方文档（help.aliyun.com 中/英/日文版、alibabacloud.com 国际站），所有结论均附文档 URL。
- 原始页面备份：`docs/research/_src/`（离线保存的官方 `.md` 原文，便于复核）
  - `qwen-asr-api.md`（Qwen-ASR HTTP API，含 Qwen3-ASR-Filetrans 异步调用、结果说明）
  - `nonrt.md`（非实时语音识别，含音频规格表）
  - `filetrans-http.md`（Qwen-Audio-ASR-Filetrans HTTP API，含 `file_urls` 版本与完整结果 schema）
  - `temp-url.md`（上传本地文件获取临时 URL，上传凭证 + OSS 直传）
  - `async-tasks.md`（异步任务管理：查询 / 批量查询 / 取消）
  - `ratelimit.md`（限流表）
  - `error-code.md`（错误码）
  - `model-qwen3-asr-filetrans.md`（模型信息、价格、RPM）

> 图例：**✅ 官方明确** = 文档直述；**⚠️ 推断** = 由多条官方描述组合得出，文档未逐字写出；**❌ 未能确认** = 官方文档未找到。

---

## 0. 结论速览（TL;DR）

| 环节 | 方法 / 端点 | 关键点 |
|---|---|---|
| 模型名 | `qwen3-asr-flash-filetrans` | 无日期快照别名，官方标注“稳定版” |
| 取上传凭证 | `GET https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans` | Header: `Authorization: Bearer sk-xxx`、`Content-Type: application/json` |
| 上传音频 | `POST {data.upload_host}`（multipart/form-data） | `file` 必须是**最后一个**表单域；成功后**无响应体** |
| 拼 URL | `oss://` + `key`（= `upload_dir` + `/` + 文件名） | 临时 URL 有效期 **48 小时** |
| 提交任务 | `POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/asr/transcription` | Header `X-DashScope-Async: enable`；body `input.file_url`（**单数**）；用 `oss://` 时还需 `X-DashScope-OssResourceResolve: enable` |
| 查询任务 | `GET https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/tasks/{task_id}` | 结果在 `output.result.transcription_url` |
| 下载结果 | `GET {transcription_url}`（公网可下载，无需鉴权） | 有效期 **24 小时** |
| 取消任务 | `POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/tasks/{task_id}/cancel` | 仅 `PENDING` 可取消 |
| 音频限制 | ≤ 2 GB、≤ 12 小时、单次 1 个 URL | PCM 需 16 kHz，其他格式服务端重采样到 16 kHz |
| 限流 | 提交/模型调用 **100 RPM**；查询 **20 QPS**；上传凭证 **100 QPS** | |

**域名说明（重要）**：2026 版文档已把「业务空间专属域名」作为当前形态，并在多处提示从旧域名迁移：

- 华北2（北京）：`dashscope.aliyuncs.com` → `{WorkspaceId}.cn-beijing.maas.aliyuncs.com`
- 新加坡：`dashscope-intl.aliyuncs.com` → `{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com`
- 旧域名 `https://dashscope.aliyuncs.com/api/v1/...` 仍是经典 DashScope 路径，文档中「上传凭证」示例仍直接使用 `https://dashscope.aliyuncs.com/api/v1/uploads`；ASR 的提交/查询示例则只用新域名。
  - 来源：<https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference>（迁移提示 Tip 块）、<https://help.aliyun.com/zh/model-studio/get-temporary-file-url>

⚠️ 因此：`https://dashscope.aliyuncs.com/api/v1/services/audio/asr/transcription` 这种「旧域名 + 提交任务」组合**在 2026-12 的官方示例中已不再出现**，只在迁移说明里作为“迁移前”的地址被提及。工程上建议把 base URL 做成配置项，默认用业务空间域名。

---

## 1. 模型标识符与别名 ✅

| 项 | 值 | 来源 |
|---|---|---|
| API `model` 字符串 | `qwen3-asr-flash-filetrans` | <https://help.aliyun.com/zh/model-studio/qwen3-asr-flash-filetrans> |
| 官方中文名 | 千问3-ASR-Flash-Filetrans / Qwen3-ASR-Filetrans | <https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide> |
| 版本标签 | “稳定版”（无日期快照后缀） | 同上（“Qwen3-ASR-Filetrans：qwen3-asr-flash-filetrans（稳定版）”） |
| 接入方式 | **仅支持 DashScope 异步调用**（不支持 OpenAI 兼容、不支持同步） | <https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference> |
| 地域 | 华北2（北京）、新加坡；美国（弗吉尼亚）**不支持**该 filetrans 模型（美国仅有 `qwen3-asr-flash`） | <https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide> |

**别名情况**：✅ 文档中没有 `qwen3-asr-flash-filetrans-YYYY-MM-DD` 形式的快照名，也没有第二个可直接传的字符串；`Qwen3-ASR-Filetrans` 只是展示名，**不能**当作 `model` 传参。

**易混淆点**：`qwen3-asr-flash`（无 `-filetrans`）是同步/OpenAI 兼容的短音频模型（≤10 MB、≤5 分钟、无时间戳）；文件转写必须用 `qwen3-asr-flash-filetrans`。

---

## 2. 音频格式、大小、时长、采样率/声道 ✅

官方「使用限制」表（`qwen3-asr-flash-filetrans` 行）：

| 项目 | 规定 |
|---|---|
| 输入方式 | 公网可访问的文件 URL，**单次 1 个** |
| 音频/视频格式 | `aac`、`amr`、`avi`、`flac`、`flv`、`m4a`、`mkv`、`mov`、`mp3`、`mp4`、`mpeg`、`ogg`、`opus`、`wav`、`webm`、`wma`、`wmv` |
| 采样率 | PCM 需 16 kHz；其他格式任意，**服务端重采样为 16 kHz** |
| 文件大小 | **≤ 2 GB** |
| 时长 | **≤ 12 小时** |
| 声道 | 无单声道硬性要求；仅「说话人分离」要求单声道（且该能力属于 Qwen-Audio-ASR-Filetrans，见 §2.3） |

来源：<https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide#usage-limits>（原文：“| qwen3-asr-flash-filetrans | 公网可访问的文件 URL，单次 1 个 | aac、amr、…、wmv | PCM 为 16 kHz；其他格式任意，服务端重采样为 16 kHz | ≤2 GB；≤12 小时 |”）

补充 ✅：
- `qwen3-asr-flash`（短音频同步模型）限制为 ≤10 MB、≤5 分钟；`qwen-audio-3.1/3.0-asr-flash-filetrans` 与本模型同为 ≤2 GB / ≤12 小时。
- 本地文件不能直接传路径；要么公网 URL，要么用 §3/§4 的临时 OSS 上传拿到 `oss://` URL。
  （“Qwen3-ASR-Flash 的本地文件输入需由客户端编码或上传，不能将本地路径直接作为 HTTP 音频 URL。”）

### 2.1 多音轨（`channel_id`）✅
- `parameters.channel_id`：从 0 开始的音轨索引数组，默认 `[0]`；`[0,1]` 表示前两个音轨，**每个音轨独立计费**。
  来源：<https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference>（提交任务 → 请求体 → `channel_id`）

### 2.2 时间戳 ✅
- 时间戳**固定开启**，`enable_words` 只控制「句级 vs 字级」，不能关闭。
  （“Qwen3-ASR-Filetrans 的异步调用也固定返回时间戳，`enable_words` 控制返回句级或字级时间戳，不用于关闭时间戳。”）
  来源：<https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide>（处理识别结果）

### 2.3 说话人分离 / 热词 / 上下文
- `diarization_enabled` / `speaker_count` / `context` / `vocabulary` / `vocabulary_id` / `special_word_filter` / `keep_dialect` / `language_hints` 均属 **Qwen-Audio-ASR-Filetrans**（`qwen-audio-3.1/3.0-asr-flash-filetrans`）参数；`qwen3-asr-flash-filetrans` 的官方参数表只有 `language`、`enable_itn`、`enable_words`、`channel_id`。⚠️ 不要把 qwen-audio 的参数照搬到 qwen3 上。
  来源：<https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api> vs <https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference>

---

## 3. 获取临时 OSS 上传凭证（upload policy）✅

### 3.1 请求

```http
GET https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans
```
- 新加坡：`GET https://dashscope-intl.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans`

| 位置 | 字段 | 必选 | 值 |
|---|---|---|---|
| Header | `Authorization` | 是 | `Bearer sk-xxx` |
| Header | `Content-Type` | 是 | `application/json` |
| Query | `action` | 是 | `getPolicy` |
| Query | `model` | 是 | `qwen3-asr-flash-filetrans`（必须与后续调用模型**完全一致**） |

**注意** ✅：这一步**不需要** `X-DashScope-OssResourceResolve`。该 Header 是**调用模型接口**时用的（见 §5）。

curl 示例（官方原文，`model` 换成目标模型即可）：

```bash
curl --location 'https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen3-asr-flash-filetrans' \
--header "Authorization: Bearer $DASHSCOPE_API_KEY" \
--header 'Content-Type: application/json'
```

### 3.2 响应 JSON（官方示例）✅

```json
{
    "request_id": "52f4383a-c67d-9f8c-xxxxxx",
    "data": {
        "policy": "eyJl...1ZSJ=",
        "signature": "YOUR_SIGNATURE",
        "upload_dir": "dashscope-instant/xxx/2024-07-18/xxx",
        "upload_host": "https://dashscope-file-xxx.oss-cn-beijing.aliyuncs.com",
        "expire_in_seconds": 300,
        "max_file_size_mb": 100,
        "capacity_limit_mb": 999999999,
        "oss_access_key_id": "LTA...",
        "x_oss_object_acl": "private",
        "x_oss_forbid_overwrite": "true"
    }
}
```

| 字段 | 类型 | 含义 |
|---|---|---|
| `request_id` | string | 请求唯一码 |
| `data.policy` | string | 上传凭证（base64 policy） |
| `data.signature` | string | 凭证签名 |
| `data.upload_dir` | string | 上传目录，如 `dashscope-instant/xxx/2024-07-18/xxxx` |
| `data.upload_host` | string | OSS 上传 host，如 `https://dashscope-file-xxx.oss-cn-beijing.aliyuncs.com` |
| `data.expire_in_seconds` | number/string | **凭证**有效期（秒），典型 `300`；过期需重新获取 |
| `data.max_file_size_mb` | number/string | 该模型允许的最大上传 MB（随模型不同） |
| `data.capacity_limit_mb` | number/string | 同一主账号每日上传容量上限（MB） |
| `data.oss_access_key_id` | string | 上传用 AccessKeyId |
| `data.x_oss_object_acl` | string | 上传文件 ACL，`private` |
| `data.x_oss_forbid_overwrite` | string | `true` 表示同名不覆盖 |

来源：<https://help.aliyun.com/zh/model-studio/get-temporary-file-url>（附接口说明 → 步骤1）
英文：<https://www.alibabacloud.com/help/en/model-studio/get-temporary-file-url>

### 3.3 上传临时存储的硬性限制 ✅

| 约束 | 说明 |
|---|---|
| 文件与模型绑定 | 上传时指定模型，后续调用必须同一模型，文件不能跨模型共享 |
| 文件大小 | 接口上限 **1 GB**，且不得超过模型自身限制（`max_file_size_mb`）；`qwen3-asr-flash-filetrans` 模型侧 ≤2 GB，故实际以两者较小者为准 ⚠️ |
| 文件与主账号绑定 | 上传与调用的 API Key 必须属于**同一阿里云主账号**（不同 Key 可，不同账号不可） |
| 有效期 | 文件 48 小时后自动清理 |
| 不可管理 | 上传后不可查询/修改/下载，只能作为模型调用参数 |
| 限流 | 上传凭证接口 **100 QPS**（按“主账号+模型”），不扩容 |
| 不支持场景 | 官方明确：**不要用于生产/高并发/压测**，生产请用阿里云 OSS |

---

## 4. 上传音频到临时 OSS ✅

### 4.1 请求

```http
POST {data.upload_host}
```
例如：`POST https://dashscope-file-xxx.oss-cn-beijing.aliyuncs.com`

| 位置 | 字段 | 必选 | 取值 |
|---|---|---|---|
| Header | `Content-Type` | 否（客户端自动生成） | `multipart/form-data; boundary=...` |
| form-data | `OSSAccessKeyId` | 是 | `data.oss_access_key_id` |
| form-data | `policy` | 是 | `data.policy` |
| form-data | `Signature` | 是 | `data.signature` |
| form-data | `key` | 是 | `data.upload_dir` + `/` + 文件名 |
| form-data | `x-oss-object-acl` | 是 | `data.x_oss_object_acl`（`private`） |
| form-data | `x-oss-forbid-overwrite` | 是 | `data.x_oss_forbid_overwrite`（`true`） |
| form-data | `success_action_status` | 否 | `200` |
| form-data | `file` | 是 | 文件内容；**必须是最后一个表单域**；一次只能 1 个文件 |

**顺序要求** ✅（原文）：
> “一次只支持上传一个文件。`file` 必须为最后一个表单域，除 `file` 以外的其他表单域并无顺序要求。”

即：除 `file` 必须放最后外，其余字段顺序无所谓。官方 curl / Python 示例的书写顺序为
`OSSAccessKeyId → Signature → policy → x-oss-object-acl → x-oss-forbid-overwrite → key → success_action_status → file`。

**Header** ✅：此步骤**不需要** `Authorization`（鉴权由表单里的 policy+Signature 完成），也**不需要** `X-DashScope-OssResourceResolve`。

**响应** ✅：成功返回 HTTP 200，**无响应体**。

curl 示例（官方原文）：

```bash
curl --location 'https://dashscope-file-xxx.oss-cn-beijing.aliyuncs.com' \
--form 'OSSAccessKeyId="LTAm5xxx"' \
--form 'Signature="Sm/tv7DcZuTZftFVvt5yOoSETsc="' \
--form 'policy="eyJleHBpcmF0aW9u ... ... dHJ1ZSJ9XX0="' \
--form 'x-oss-object-acl="private"' \
--form 'x-oss-forbid-overwrite="true"' \
--form 'key="dashscope-instant/xxx/2024-07-18/xxx/cat.png"' \
--form 'success_action_status="200"' \
--form 'file=@"/tmp/cat.png"'
```

### 4.2 `oss://` URL 的构造 ✅

```
oss:// + key        # key = upload_dir + "/" + 文件名
```
例如 `upload_dir = dashscope-instant/xxx/2024-07-18/xxxx`、文件名 `sample.mp3`：

```text
oss://dashscope-instant/xxx/2024-07-18/xxxx/sample.mp3
```

该 URL 有效期 **48 小时**（“该URL有效期为 48 小时”）。

Python 参考实现（官方示例逻辑，`requests`）：

```python
import os, requests
from pathlib import Path

def get_upload_policy(api_key: str, model_name: str) -> dict:
    url = "https://dashscope.aliyuncs.com/api/v1/uploads"   # 新加坡: https://dashscope-intl.aliyuncs.com/api/v1/uploads
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    params = {"action": "getPolicy", "model": model_name}
    r = requests.get(url, headers=headers, params=params)
    r.raise_for_status()
    return r.json()["data"]

def upload_file_to_oss(policy_data: dict, file_path: str) -> str:
    file_name = Path(file_path).name
    key = f"{policy_data['upload_dir']}/{file_name}"
    with open(file_path, "rb") as f:
        files = {                                   # 顺序即表单顺序；file 必须最后
            "OSSAccessKeyId": (None, policy_data["oss_access_key_id"]),
            "Signature": (None, policy_data["signature"]),
            "policy": (None, policy_data["policy"]),
            "x-oss-object-acl": (None, policy_data["x_oss_object_acl"]),
            "x-oss-forbid-overwrite": (None, policy_data["x_oss_forbid_overwrite"]),
            "key": (None, key),
            "success_action_status": (None, "200"),
            "file": (file_name, f),
        }
        r = requests.post(policy_data["upload_host"], files=files)
        r.raise_for_status()                        # 成功时无响应体
    return f"oss://{key}"
```

> ⚠️ 易错点：`requests` 的 `files={...}` 必须让 `file` 在最后；某些实现（httpx）同理。

---

## 5. 提交异步转写任务 ✅

### 5.1 端点与 Header

```http
POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/asr/transcription
```
新加坡：`POST https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/api/v1/services/audio/asr/transcription`

| Header | 必选 | 值 |
|---|---|---|
| `Authorization` | 是 | `Bearer <API Key>` |
| `Content-Type` | 是 | `application/json` |
| `X-DashScope-Async` | 是 | `enable`（**不能省**，否则无法提交异步任务） |
| `X-DashScope-OssResourceResolve` | 条件必选 | 当 `input.file_url` 是 `oss://...` 临时 URL 时必须 `enable` |

**关于 `X-DashScope-OssResourceResolve`** ✅：
> “（不推荐使用）仅 HTTP API 支持文件上传接口生成的临时 `oss://` URL。使用时，将请求头 `X-DashScope-OssResourceResolve` 设为 `enable`。临时 URL 有效期为 48 小时，上传凭证接口限流为 100 QPS，不支持扩容。”

同样明确：**使用 SDK 时不支持 `oss://` 临时 URL**（只有 RESTful/HTTP 调用才支持）。若用 SDK，必须传入公网可访问的 http(s) URL 或自有 OSS 的签名 URL。

### 5.2 请求体

```json
{
    "model": "qwen3-asr-flash-filetrans",
    "input": {
        "file_url": "oss://dashscope-instant/xxx/2026-12-02/xxxx/sample.mp3"
    },
    "parameters": {
        "channel_id": [0],
        "language": "zh",
        "enable_itn": false,
        "enable_words": true
    }
}
```

字段说明 ✅：

| 字段 | 类型 | 必选 | 说明 |
|---|---|---|---|
| `model` | string | 是 | 固定 `qwen3-asr-flash-filetrans` |
| `input` | object | 是 | 输入对象 |
| `input.file_url` | **string（单数）** | 是 | 待识别音频 URL，必须公网可访问（或 `oss://` 临时 URL + 解析 Header）。**注意：qwen3 系列是 `file_url`，不是 `file_urls`** |
| `parameters` | object | 否 | qwen3-asr 文档标为“(可选)”；但请**始终传 `{}` 或具体参数**（Qwen-Audio-Filetrans 文档明确“省略该字段会导致已提交的任务识别失败”⚠️ 建议照此防御） |
| `parameters.language` | string | 否 | 指定语种；只能 1 个；**混合语种不要传**（详 §11） |
| `parameters.enable_itn` | boolean | 否 | 默认 `false`；逆文本标准化（数字转阿拉伯数字），**仅中文/英文**生效 |
| `parameters.enable_words` | boolean | 否 | 默认 `false`；`true` 返回字级时间戳，`false` 句级。同时影响断句：`false`=VAD，`true`=VAD+标点 |
| `parameters.channel_id` | array[int] | 否 | 默认 `[0]`；多音轨索引，各轨独立计费 |

> 官方对 `enable_words` 的说明：
> “控制是否返回字级别时间戳：`false`：返回句级时间戳；`true`：返回字级时间戳。字级别时间戳仅支持以下语种：中文、英语、日语、韩语、德语、法语、西班牙语、意大利语、葡萄牙语、俄语，其他语种可能无法保证准确性。同时，该参数还影响断句规则：`false`：基于 VAD 断句；`true`：基于 VAD + 标点符号断句。”

### 5.3 响应体

```json
{
    "request_id": "92e3decd-0c69-47a8-************",
    "output": {
        "task_id": "8fab76d0-0eed-4d20-************",
        "task_status": "PENDING"
    }
}
```

- `output.task_id`：任务 ID，查询时使用
- `output.task_status`：提交成功固定为 `PENDING`

### 5.4 官方 curl 示例（原文）

```bash
curl --location --request POST 'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/asr/transcription' \
--header "Authorization: Bearer $DASHSCOPE_API_KEY" \
--header "Content-Type: application/json" \
--header "X-DashScope-Async: enable" \
--data '{
    "model": "qwen3-asr-flash-filetrans",
    "input": {
        "file_url": "{YOUR_AUDIO_URL}"
    },
    "parameters": {
        "channel_id":[
            0
        ],
        "enable_itn": false
    }
}'
```

来源：<https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference#88657039c4x0g>（提交任务）
对照（`file_urls` 版本，仅 Qwen-Audio-ASR-Filetrans 用）：<https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api>

---

## 6. 查询任务 + 下载结果 ✅

### 6.1 查询

```http
GET https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/tasks/{task_id}
```
Header：`Authorization: Bearer <API Key>`（官方示例还带 `Content-Type: application/json`，非必需）

### 6.2 任务状态取值 ✅

| `task_status` | 含义 |
|---|---|
| `PENDING` | 排队中 |
| `RUNNING` | 执行中 |
| `SUCCEEDED` | 成功（多子任务时只要一个成功整体即 SUCCEEDED，需看 `results[].subtask_status`——该数组属于 Qwen-Audio-Filetrans；qwen3 的 `result` 是单数） |
| `FAILED` | 失败，看 `output.code` / `output.message` |
| `UNKNOWN` | 任务不存在或状态未知 |

### 6.3 响应示例（官方原文，三种状态）

`RUNNING`：

```json
{
    "request_id": "6769df07-2768-4fb0-ad59-************",
    "output": {
        "task_id": "9be1700a-0f8e-4778-be74-************",
        "task_status": "RUNNING",
        "submit_time": "2025-10-27 14:19:31.150",
        "scheduled_time": "2025-10-27 14:19:31.233",
        "task_metrics": { "TOTAL": 1, "SUCCEEDED": 0, "FAILED": 0 }
    }
}
```

`SUCCEEDED`：

```json
{
    "request_id": "1dca6c0a-0ed1-4662-aa39-************",
    "output": {
        "task_id": "8fab76d0-0eed-4d20-929f-************",
        "task_status": "SUCCEEDED",
        "submit_time": "2025-10-27 13:57:45.948",
        "scheduled_time": "2025-10-27 13:57:46.018",
        "end_time": "2025-10-27 13:57:47.079",
        "result": {
            "transcription_url": "http://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/pre/pre-funasr-mlt-v1/20251027/13%3A57/7a3a8236-ffd1-4099-a280-0299686ac7da.json?Expires=1761631066&OSSAccessKeyId=YOUR_ACCESS_KEY_ID&Signature=YOUR_SIGNATURE&response-content-disposition=attachment%3Bfilename%3D7a3a8236-ffd1-4099-a280-0299686ac7da.json"
        }
    },
    "usage": { "seconds": 3 }
}
```

`FAILED`：

```json
{
    "request_id": "3d141841-858a-466a-9ff9-************",
    "output": {
        "task_id": "c58c7951-7789-4557-9ea3-************",
        "task_status": "FAILED",
        "submit_time": "2025-10-27 15:06:06.915",
        "scheduled_time": "2025-10-27 15:06:06.967",
        "end_time": "2025-10-27 15:06:07.584",
        "code": "FILE_403_FORBIDDEN",
        "message": "FILE_403_FORBIDDEN"
    }
}
```

字段 ✅：`output.task_id` / `task_status` / `submit_time` / `scheduled_time` / `end_time` / `result.transcription_url` / `task_metrics{TOTAL,SUCCEEDED,FAILED}` / `code` / `message` / `usage.seconds`（千问3-ASR 音频时长，秒）。

> ⚠️ 文档自身有一处不一致：请求/响应**参数表**里把该字段写作 `schedule_time`，而**实际 JSON 示例**是 `scheduled_time`（带 `d`）。以 JSON 示例为准，解析时建议两个都兼容。

### 6.4 下载结果文件 ✅

```bash
# 将 {transcription_url} 替换为查询接口返回的 transcription_url 值
curl -sS '{transcription_url}' -o transcription.json
cat transcription.json | jq .
```
- `transcription_url` 是**公网可下载的预签名 URL**（含 `Expires` / `OSSAccessKeyId` / `Signature`），下载时**不需要** DashScope 的 `Authorization`。
- 有效期 **24 小时**。

### 6.5 结果 JSON schema（`qwen3-asr-flash-filetrans`）✅

字段定义（官方「异步调用识别结果说明」）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `file_url` | string | 被识别的音频文件 URL |
| `audio_info.format` | string | 音频格式 |
| `audio_info.sample_rate` | integer | 音频采样率 |
| `transcripts` | array | 识别结果列表，每个元素对应一条音轨 |
| `transcripts[].channel_id` | integer | 音轨索引，从 0 开始 |
| `transcripts[].text` | string | 识别结果文本 |
| `transcripts[].sentences` | array | 句子级结果列表 |
| `sentences[].begin_time` | integer | 句子开始时间戳（毫秒） |
| `sentences[].end_time` | integer | 句子结束时间戳（毫秒） |
| `sentences[].text` | string | 该句文本 |
| `sentences[].sentence_id` | integer | 句子索引，从 0 开始 |
| `sentences[].language` | string | 该句语种（若请求指定 `language`，与之相同） |
| `sentences[].emotion` | string | 情感：`surprised`/`neutral`/`happy`/`sad`/`disgusted`/`angry`/`fearful`（固定开启） |
| `sentences[].words` | array | 词级结果，仅 `enable_words=true` 时返回 |
| `words[].begin_time` / `end_time` | integer | 词起止时间戳（毫秒） |
| `words[].text` | string | 词文本 |
| `words[].punctuation` | string | 该词后的标点（可能为空串） |

官方结果示例（原文）：

```json
{
    "file_url": "https://***.mp3",
    "audio_info": {
        "format": "mp3",
        "sample_rate": 22050
    },
    "transcripts": [
        {
            "channel_id": 0,
            "text": "欢迎使用阿里云。",
            "sentences": [
                {
                    "sentence_id": 0,
                    "begin_time": 0,
                    "end_time": 1440,
                    "language": "zh",
                    "emotion": "neutral",
                    "text": "欢迎使用阿里云。",
                    "words": [
                        { "begin_time": 0,   "end_time": 160,  "text": "欢", "punctuation": "" },
                        { "begin_time": 160, "end_time": 320,  "text": "迎", "punctuation": "" },
                        { "begin_time": 320, "end_time": 640,  "text": "使", "punctuation": "" },
                        { "begin_time": 640, "end_time": 720,  "text": "用", "punctuation": "" },
                        { "begin_time": 880, "end_time": 960,  "text": "阿", "punctuation": "" },
                        { "begin_time": 1040,"end_time": 1120, "text": "里", "punctuation": "" },
                        { "begin_time": 1120,"end_time": 1440, "text": "云", "punctuation": "。" }
                    ]
                }
            ]
        }
    ]
}
```

来源：<https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference#2c27ad3e80p4y>（异步调用识别结果说明）

> 对照：`qwen-audio-3.x-asr-flash-filetrans` 的结果 schema **不同**（`properties{audio_format,channels,original_sampling_rate,original_duration_in_milliseconds}` + `transcripts[].content_duration_in_milliseconds`，无 `audio_info`/`emotion`/`language`），见 <https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api#5882b67243tcg>。写代码时不要混用两套 schema。

**“完整文本”怎么取** ✅：`transcripts[].text` 是整条音轨的段落级文本；逐句取 `transcripts[].sentences[].text`；字幕/对齐用 `begin_time`/`end_time`。

---

## 7. 取消任务 ✅

```http
POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/tasks/{task_id}/cancel
```
Header：`Authorization: Bearer <API Key>`（无 body）

- 仅支持取消 `PENDING`（排队中、尚未开始处理）的任务；其他状态无法取消。
- 成功响应：`{ "request_id": "45ac7f13-xxxx-xxxx-xxxx-e03c35068d83" }`
- 失败：HTTP 400 `UnsupportedOperation`，message `Failed to cancel the task, please confirm if the task is in PENDING status.`
- Python SDK：`client.audio.asr.jobs.cancel(task_id)`（其他状态会抛 `DashScopeError`／`UnsupportedOperation`）

来源：<https://help.aliyun.com/zh/model-studio/manage-asynchronous-tasks>
注意：`qwen-asr-api-reference` 本身没有“取消”章节，取消能力来自通用「异步任务管理 API」，官方在那里明确“仅 PENDING 可取消”。

---

## 8. 保留 / 过期规则 ✅

| 对象 | 有效期 | 来源 |
|---|---|---|
| 上传凭证 `data.policy` / `Signature` | `expire_in_seconds` 秒（示例 `300`，即 5 分钟） | temp-url.md |
| 临时 OSS 文件（`oss://` URL） | **48 小时**，到期自动清理 | temp-url.md / qwen-asr-api-reference |
| 任务记录（可用 `task_id` 查询） | 完成后**通常保留 24 小时** | async-tasks.md（“异步任务在完成后通常保留 24 小时”） |
| `transcription_url` 结果文件 | **24 小时**；过期后无法查询任务，也无法再用旧 URL 下载 | qwen-asr-api-reference（“链接有效期为 24 小时。过期后无法查询任务，也无法通过先前的 URL 下载结果。”） |
| 批量查询窗口 | 最近 24 小时（`start_time`/`end_time` 跨度 ≤ 24 小时） | async-tasks.md |

工程含义：拿到 `SUCCEEDED` 后应**立即下载并落盘**结果 JSON（本项目应存 SQLite / 文件），不要依赖 `transcription_url` 长期可用。

---

## 9. 限流与错误码

### 9.1 限流 ✅

| 维度 | 限制 | 来源 |
|---|---|---|
| `qwen3-asr-flash-filetrans` 模型调用（提交任务） | **100 RPM**（北京 / 新加坡同） | <https://help.aliyun.com/zh/model-studio/qwen3-asr-flash-filetrans>、<https://help.aliyun.com/zh/model-studio/rate-limit> |
| 查询任务 `GET /api/v1/tasks/{task_id}` | **20 QPS**（主账号含子账号），可提额到 100 QPS | async-tasks.md、qwen-asr-api-reference |
| 上传凭证 `GET /api/v1/uploads` | **100 QPS**（主账号+模型），不扩容 | temp-url.md |
| 建议轮询间隔 | 每个任务 **2～5 秒**起步 | qwen-asr-api-reference |

> 官方给出的排队/超时建议：轮询 2–5 秒；限流时降低频率，不要立即死循环重试（“不立即循环重试”）。

### 9.2 值得处理的错误码 ✅

| HTTP | `code` | message 示例 | 含义 / 处理 |
|---|---|---|---|
| 400 | `DataInspectionFailed` / `data_inspection_failed` | `Input or output data may contain inappropriate content.` | 内容安全拦截；改输入/申请加白 |
| 400 | `InvalidFile.DownloadFailed` | `The audio file cannot be downloaded.` | 文件下载失败；检查 URL 公网可达 |
| 400 | `BadRequest.InputDownloadFailed` | `Failed to download the input file: xxx.` | 下载超时/失败/超限；按 message 排查 |
| 400 | `UnsupportedOperation` | `Failed to cancel the task, please confirm if the task is in PENDING status.` | 取消非 PENDING 任务 |
| 429 | `Throttling` / `Throttling.RateQuota` | `Requests rate limit exceeded, please try again later.` | 触发限流；退避重试 |
| 429 | `Throttling.AllocationQuota` | `Free allocated quota exceeded.` 等 | 配额/资源上限 |
| subtask/任务级 | `FILE_403_FORBIDDEN` | `FILE_403_FORBIDDEN` | 无权限下载音频（URL 鉴权失败、临时 URL 过期、缺 `X-DashScope-OssResourceResolve`） |
| 任务级 | `FILE_404_NOT_FOUND` | — | 文件不存在，检查 URL |
| 任务级 | `FILE_SERVER_ERROR` | — | 文件所在服务不可用，稍后重试 |
| 任务级 | `AUDIO_DURATION_TOO_LONG` | — | 文件时长 > 12 小时；用 FFmpeg 切分后分多次提交 |
| 任务级 | `DECODE_ERROR` | — | 音频文件信息检测/解码失败 |
| 上传 | `invalid_parameter_error` | `InternalError.Algo.InvalidParameter: The provided URL does not appear to be valid...` | URL 非法；`oss://` 缺解析 Header |
| 上传 | `InvalidParameter.DataInspection` | `The media format is not supported or incorrect for the data inspection.` | 缺 `X-DashScope-OssResourceResolve: enable` 或格式不支持 |
| 上传 | `AccessDenied` | `Invalid according to Policy: Policy expired.` | 上传凭证过期，重新取凭证 |
| 上传 | `Throttling.RateQuota` | `Requests rate limit exceeded...` | 上传凭证 >100 QPS |

来源：<https://help.aliyun.com/zh/model-studio/error-code>、<https://help.aliyun.com/zh/model-studio/manage-asynchronous-tasks>、<https://help.aliyun.com/zh/model-studio/get-temporary-file-url>

⚠️ 注意：`FileTooLarge`、`UnsupportedFormat` 这两个**具体字符串**在官方错误码页未检出（该页用 `BadRequest.InputDownloadFailed`、`AUDIO_DURATION_TOO_LONG`、`DECODE_ERROR`、`InvalidFile.AudioLengthError` 等表达同类问题）。**未能确认**存在字面为 `FileTooLarge` / `UnsupportedFormat` 的错误码。

---

## 10. SDK 还是裸 HTTP？✅

官方**两条路都文档化**了：RESTful（curl / requests / OkHttp）与 DashScope SDK（Python、Java）。

### 10.1 Python SDK（新版 Client API，推荐）

官方示例（`qwen-asr-api-reference` → 完整示例 → Python SDK）：

```python
import dashscope

client = dashscope.Client(
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",     # 业务空间 ID
    region="cn-beijing",           # 或 ap-southeast-1
)

# 提交
job = client.audio.asr.jobs.create(
    model='qwen3-asr-flash-filetrans',
    file_urls=['{YOUR_AUDIO_URL}'],      # 注意：SDK 侧是 file_urls（列表），REST 是 file_url（单数）
    parameters={
        # 'language': 'zh',
        'enable_itn': False,
        'enable_words': True,
    },
)
print(job.task_id)

# 查询 / 等待
job = client.audio.asr.jobs.fetch(job.task_id)
job = client.audio.asr.jobs.wait(job.task_id)
```

- 通用任务方法 `fetch` / `list` / `cancel` 在任意异步任务资源上都可调用，底层都请求 `/api/v1/tasks`。
- 已知限制 ✅：**SDK 不支持 `oss://` 临时 URL**；用 SDK 时必须给公网 http(s) URL（或自有 OSS 的签名 URL）。
- 相关：临时文件上传若走 SDK，`client.files.upload(file_path, purpose)`（`purpose='inference'`），**但该 API 无 `model` 参数**，与 filetrans 的“文件-模型绑定”不匹配；因此 **filetrans + 本地文件** 的官方推荐组合是：REST 上传 + REST 提交（带 `X-DashScope-OssResourceResolve`）。⚠️ 这条组合结论是基于两篇文档的限制描述推得，文档没有一句话直接这样写。

### 10.2 Python SDK（旧版 `QwenTranscription`，仍文档化）

```python
import os, dashscope
from dashscope.audio.qwen_asr import QwenTranscription

dashscope.api_key = os.getenv("DASHSCOPE_API_KEY")
dashscope.base_http_api_url = 'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1'

task_response = QwenTranscription.async_call(
    model='qwen3-asr-flash-filetrans',
    file_url='{YOUR_AUDIO_URL}',
    enable_itn=False,
    enable_words=True,
)
# task_response.output.task_id
query_response = QwenTranscription.fetch(task=task_response.output.task_id)
task_result   = QwenTranscription.wait(task=task_response.output.task_id)
```

### 10.3 裸 HTTP
完全文档化（§3–§6 的 curl + `requests` 示例）。
⚠️ **注意参数名差异**：REST 用 `input.file_url`（单数），新版 Python SDK 用 `file_urls=[...]`（列表）。二者不可混。

**结论**：本项目用 `httpx` 走裸 HTTP 是**官方支持且更可控**的路线（尤其是 `oss://` 临时上传 + `X-DashScope-OssResourceResolve`）；SDK 仅适合已有公网 URL 的场景。

---

## 11. 语种参数与中英混说 ✅

- `parameters.language`：**只能指定 1 个**语种；取值
  `zh`（普通话、四川话、闽南语、吴语）、`yue`（粤语）、`en`、`ja`、`de`、`ko`、`ru`、`fr`、`pt`、`ar`、`it`、`es`、`hi`、`id`、`th`、`tr`、`uk`、`vi`、`cs`、`da`、`fil`、`fi`、`is`、`ms`、`no`、`pl`、`sv`。
- **没有 `auto` 这个取值**。官方原文：
  > “若已知音频的语种，可通过该参数指定待识别语种，以提升识别准确率。只能指定一个语种。若音频语种不确定，或包含多种语种（例如中英日韩混合），请勿指定该参数。”
  → “自动识别”= **不传 `language`**（不是传 `"auto"`）。⚠️ 传 `"auto"` 属于未文档化取值，可能 400 或被忽略，**不要用**。
- 不传 `language` 时，模型自动判定；每句的判定结果会出现在结果的 `transcripts[].sentences[].language`。
- Qwen3-ASR 系列支持语种（含 `qwen3-asr-flash-filetrans`）：
  中文（普通话、四川话、闽南语、吴语、粤语）、英语、日语、德语、韩语、俄语、法语、葡萄牙语、阿拉伯语、意大利语、西班牙语、印地语、印尼语、泰语、土耳其语、乌克兰语、越南语、捷克语、丹麦语、菲律宾语、芬兰语、冰岛语、马来语、挪威语、波兰语、瑞典语。
  来源：<https://help.aliyun.com/zh/model-studio/asr-model#asr_all02>
- **中英混说建议** ✅：不要传 `language`（官方明确“包含多种语种请勿指定”）；`enable_itn=true` 只对中/英数字规范化有效，可开。
- `enable_words=true` 的字级时间戳“仅支持中文、英语、日语、韩语、德语、法语、西班牙语、意大利语、葡萄牙语、俄语，其他语种可能无法保证准确性”。

---

## 12. 长音频直传能力与建议 ✅

- **支持长音频直接转写**：单个文件 **≤ 12 小时、≤ 2 GB**，无需自行切分。
  （“长音频转写：支持单个时长不超过 12 小时、大小不超过 2 GB 的音视频文件异步转写。”）
- 超过 12 小时 → `AUDIO_DURATION_TOO_LONG`，官方建议：
  > “建议将音频进行切分，分多次提交识别任务。可使用 FFmpeg 等工具切分。”
- 说话人分离（仅 Qwen-Audio-Filetrans）官方建议音频 ≤ 2 小时以降低失败/超时风险；`qwen3-asr-flash-filetrans` 无此参数。
- 高并发/生产：官方反复建议**不要用临时 OSS**（48h + 100 QPS 不扩容），改用阿里云 OSS 稳定 URL；批量场景建议配「异步任务回调」减少轮询（<https://help.aliyun.com/zh/model-studio/async-task-api>）。
- 轮询：2–5 秒/任务，总查询频率 ≤ 20 QPS。

---

## 13. 端到端参考实现（httpx，可直接落地）

```python
import httpx, time

BASE = "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1"   # 建议做成配置
UPLOAD_BASE = "https://dashscope.aliyuncs.com/api/v1"                # 上传凭证仍用经典域名
MODEL = "qwen3-asr-flash-filetrans"
H = {"Authorization": f"Bearer {API_KEY}"}

def submit(file_url: str) -> str:
    r = httpx.post(
        f"{BASE}/services/audio/asr/transcription",
        headers={**H, "Content-Type": "application/json", "X-DashScope-Async": "enable",
                 # 仅当 file_url 以 oss:// 开头时：
                 "X-DashScope-OssResourceResolve": "enable"},
        json={
            "model": MODEL,
            "input": {"file_url": file_url},
            "parameters": {"channel_id": [0], "enable_itn": True, "enable_words": True},
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["output"]["task_id"]

def poll(task_id: str, interval=3.0, timeout=6 * 3600) -> dict:
    deadline = time.time() + timeout
    while True:
        r = httpx.get(f"{BASE}/tasks/{task_id}", headers=H, timeout=30)
        r.raise_for_status()
        out = r.json()["output"]
        st = out["task_status"]
        if st == "SUCCEEDED":
            return out
        if st in ("FAILED", "UNKNOWN"):
            raise RuntimeError(f"{st}: {out.get('code')} / {out.get('message')}")
        if time.time() > deadline:
            raise TimeoutError(task_id)
        time.sleep(interval)

def download(out: dict) -> dict:
    url = out["result"]["transcription_url"]      # 24h 有效
    return httpx.get(url, timeout=120).json()     # 无需 Authorization
```

---

## 14. 未能从官方文档确认 / 需要注意的点（对照任务清单）

1. ❌ **`FileTooLarge`、`UnsupportedFormat` 字面错误码**：官方错误码库中未检出这两个字符串（同类问题以 `AUDIO_DURATION_TOO_LONG`、`DECODE_ERROR`、`BadRequest.InputDownloadFailed`、`InvalidFile.DownloadFailed` 表达）。**不要基于这两个字符串写分支**，建议按 HTTP 状态 + `code` 前缀 + `message` 兜底。
2. ❌ **`language: "auto"`**：官方无此取值；“自动识别”= 省略 `language`。
3. ⚠️ **旧域名 + ASR 提交**：`https://dashscope.aliyuncs.com/api/v1/services/audio/asr/transcription` 在 2026-12 的官方示例中已不出现（只在迁移说明里作为旧地址），当前示例统一用 `{WorkspaceId}.{region}.maas.aliyuncs.com`。若线上仍用旧域名，属于“兼容但非当前推荐”，**建议默认新域名 + 可配置**。
4. ⚠️ **`parameters` 是否必传**：`qwen3-asr-flash-filetrans` 文档标为“可选”，但 `Qwen-Audio-ASR-Filetrans` 文档明确“省略该字段会导致已提交的任务识别失败”。稳妥做法：**永远传 `parameters`（哪怕是 `{}`）**。
5. ⚠️ **临时 OSS 上限与模型上限叠加**：上传接口 1 GB，模型 2 GB；实际可用大小以 `data.max_file_size_mb` 为准（该值随模型返回）。
6. ⚠️ **`GET /api/v1/tasks` 批量查询**：文档说支持 `model_name`/`status`/`start_time` 等筛选，但返回结构是通用任务列表（`data[]`），**不是**转写结果；转写结果仍要逐个 `GET /tasks/{id}`。
7. ⚠️ **SDK + 本地文件**：官方分别声明（a）filetrans REST 支持 `oss://` 临时 URL，（b）SDK 不支持 `oss://` 临时 URL，（c）`client.files.upload` 无 `model` 参数、不能满足“文件-模型绑定”。三者组合后，“SDK 上传 + SDK 提交 filetrans”这条链路没有被官方示例覆盖 → 本项目应使用 REST 上传 + REST 提交。
8. ℹ️ **`qwen3-asr-flash-filetrans` 无 `diarization_enabled` / `context` / `vocabulary` / `keep_dialect` / `language_hints`**：这些是 `qwen-audio-3.x-asr-flash-filetrans` 的能力。需要说话人分离/热词/上下文时，应换模型或参考 qwen-audio 文档。

---

## 15. 引用来源（全部为官方站点）

| # | 文档 | URL |
|---|---|---|
| 1 | qwen3-asr-flash-filetrans 模型信息（价格、RPM 100） | <https://help.aliyun.com/zh/model-studio/qwen3-asr-flash-filetrans> |
| 2 | Qwen-ASR HTTP API（Qwen3-ASR-Filetrans 异步调用/查询/结果说明） | <https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference> |
| 3 | 非实时语音识别（音频规格、使用限制、长音频、时间戳说明） | <https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide> |
| 4 | Qwen-Audio-ASR-Filetrans HTTP API（对照 `file_urls`、`results[]`、`transcription_url` 完整 schema） | <https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api> |
| 5 | 上传本地文件获取临时 URL（上传凭证 + OSS 直传 + 错误码） | <https://help.aliyun.com/zh/model-studio/get-temporary-file-url> |
| 6 | 异步任务管理 API（查询/批量查询/取消） | <https://help.aliyun.com/zh/model-studio/manage-asynchronous-tasks> |
| 7 | 限流（RPM 表） | <https://help.aliyun.com/zh/model-studio/rate-limit> |
| 8 | 错误码 | <https://help.aliyun.com/zh/model-studio/error-code> |
| 9 | 语音识别概述（模型能力/语种矩阵） | <https://help.aliyun.com/zh/model-studio/asr-model> |
| 10 | 语音识别最佳实践（轮询/重试/结果保存） | <https://help.aliyun.com/zh/model-studio/speech-recognition-best-practices> |
| 11 | 异步任务回调 | <https://help.aliyun.com/zh/model-studio/async-task-api> |
| 12 | 英文版对照（同一内容） | <https://www.alibabacloud.com/help/en/model-studio/qwen-asr-api-reference>、<https://www.alibabacloud.com/help/en/model-studio/get-temporary-file-url> |

> 官方 demo 仓库核查结果：<https://github.com/aliyun/alibabacloud-bailian-speech-demo> 的 `samples/speech-recognition/` 下**没有** `qwen3-asr-flash-filetrans` 示例，只有 `recognize_speech_qwen-audio-3.0-asr-flash-filetrans`（旧模型）。因此本报告的请求/响应形状全部以 help.aliyun.com 文档为准。
