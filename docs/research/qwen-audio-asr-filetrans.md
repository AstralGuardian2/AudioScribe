# 阿里云百炼 Qwen-Audio-ASR-Filetrans（`qwen-audio-3.1-asr-flash-filetrans`）— API 核实报告

- 核实日期：2026-12-12
- 目标模型：`qwen-audio-3.1-asr-flash-filetrans`
- 官方文档：<https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api>
- 离线快照：`docs/research/_src/qwen-audio-asr-filetrans-http-api.md`（`.gitignore` 忽略，仅本地复核用）
- 真实探测：2026-12-12 使用经典域名 `https://dashscope.aliyuncs.com/api/v1` 上传并转写
  `tests/fixtures/sample-speech-1m.mp3`，提交返回 HTTP 200、任务 `SUCCEEDED`，结果可正常下载。

> 本报告只记录 ASR 接口本身，不涉及文本校正。未启用的可选参数按官方要求省略，不发送 `null`。

## 1. 与旧模型（`qwen3-asr-flash-filetrans`）的关键差异

| 项 | 旧模型 | 新模型（本报告） |
| --- | --- | --- |
| 提交请求的音频字段 | `input.file_url`（单数、字符串） | `input.file_urls`（数组、单次 1 个） |
| `parameters` | 可省略 | **必须传**；无参数时传 `{}`，省略会导致识别失败 |
| 语言 | `language`（单值） | `language_hints`（数组，最多 4 个） |
| 识别选项 | `enable_itn` / `enable_words` / `channel_id` | 无 `enable_itn` / `enable_words`；新增说话人分离、热词、上下文等 |
| 说话人分离 | 不支持 | `diarization_enabled`（**不是**同步 API 的 `speaker_diarization_enabled`）+ `speaker_count` |
| 查询结果 | `output.result.transcription_url` | `output.results[].subtask_status` / `.transcription_url` |
| 用量 | `usage.seconds` | 3.1 按 Token：`input_tokens` / `output_tokens` / `total_tokens`；仍有 `duration` |

## 2. 端点

| 操作 | 方法 / 地址 | 说明 |
| --- | --- | --- |
| 取上传凭证 | `GET https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=qwen-audio-3.1-asr-flash-filetrans` | 新加坡用 `dashscope-intl.aliyuncs.com`；凭证 300 秒、文件 48 小时 |
| 上传音频 | `POST {data.upload_host}` multipart/form-data | `file` 必须是最后一个表单域 |
| 提交任务 | `POST {base}/services/audio/asr/transcription` | 经典域名与业务空间域名均可；需 `X-DashScope-Async: enable` |
| 查询任务 | `GET {base}/tasks/{task_id}` | 建议 2–5 秒间隔，查询限流 20 QPS |
| 下载结果 | `GET {transcription_url}` | 有效期 24 小时，无需鉴权 |
| 取消任务 | `POST {base}/tasks/{task_id}/cancel` | 仅 `PENDING` 可取消 |

业务空间专属域名为 `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1`（新加坡对应
`ap-southeast-1.maas.aliyuncs.com`）。程序保留“覆盖 Base URL”配置项以支持该形态。

## 3. 提交请求

```json
{
  "model": "qwen-audio-3.1-asr-flash-filetrans",
  "input": {
    "file_urls": ["oss://bucket/audio.mp3"],
    "context": [
      {"role": "user", "content": [{"type": "input_text", "text": "课程背景与专有名词"}]}
    ]
  },
  "parameters": {
    "language_hints": ["zh", "en"],
    "diarization_enabled": true,
    "speaker_count": 2,
    "keep_dialect": true,
    "channel_id": [0, 1],
    "vocabulary_id": "预编译热词表 ID",
    "vocabulary": {"璇枢": 50},
    "special_word_filter": "{\"system_reserved_filter\":false}"
  }
}
```

- `parameters` 必填；所有可选参数只在启用时出现。
- 使用 `oss://` 临时 URL 时，提交请求需 `X-DashScope-OssResourceResolve: enable`。
- 音频规格：单文件 ≤2 GB、≤12 小时；PCM 16 kHz，其他格式服务端重采样；单次提交 1 个 URL。
- 上传凭证接口单文件上限 1 GB，因此实际可上传的本地文件以两者较小值为准。

### 3.1 参数细节

- `channel_id`：音轨索引数组，从 0 开始，默认 `[0]`；不传时使用 API 默认值。本次实现默认不传。
- `diarization_enabled`：默认 `false`；开启后句子结果含 `speaker_id`。仅支持单声道，建议 ≤2 小时。
- `speaker_count`：仅 `diarization_enabled=true` 时生效，取值 2–100；不传由模型判断。
- `keep_dialect`：仅 3.1 支持；`false`（默认）方言转写为普通话，`true` 保留方言。
- `language_hints`：最多 4 个，超出只取前 4 个；不传则自动识别。支持代码：
  `zh en ja ko vi th id ms tl hi ar fr de es pt ru it nl sv da fi no el pl cs hu ro bg hr sk`。
- `vocabulary_id`：预编译热词表 ID，需另行创建；可与即时热词同时使用。
- `vocabulary`：对象，键为热词、值为权重；`1–5` 越大越倾向输出，`50` 为超级热词（最多 50 个）；
  与 `vocabulary_id` 合并后超过 2000 个时随机选用 2000 个。
- `special_word_filter`：**JSON 字符串**，字段：
  - `filter_with_signed.word_list`：替换为等长 `*`；
  - `filter_with_empty.word_list`：从结果删除；
  - `system_reserved_filter`：默认 `true`，控制是否同时使用系统预置词表。
  - 官方行为：**不传该参数**会启用预置敏感词表并替换为 `*`。因此本程序默认发送
    `{"system_reserved_filter": false}` 显式关闭，避免正常内容被意外屏蔽；自定义规则仍生效。
- `input.context`：消息数组，`input_text` 与 `text` 各最多 5 条；每轮 user/assistant 文本合计
  ≤400 字符，超出从末尾截断；每轮 user 必须在 assistant 之前。本程序将输入框内容作为
  单条 `user/input_text` 消息（≤400 字符）发送，为空时省略。

## 4. 查询响应

```json
{
  "output": {
    "task_id": "…",
    "task_status": "SUCCEEDED",
    "results": [
      {
        "subtask_status": "SUCCEEDED",
        "file_url": "…",
        "transcription_url": "https://…/result.json"
      }
    ]
  },
  "usage": {"duration": 60, "total_tokens": 933, "input_tokens": 750, "output_tokens": 183}
}
```

- `SUCCEEDED` 表示至少一个子任务成功，必须看 `results[].subtask_status`；子任务失败时
  `results[]` 带 `code` / `message`。
- 真实探测响应中 `output` 内还出现过嵌套的 `output` 对象，解析以顶层 `output.results` 为准，
  并兼容 `output.result.transcription_url` 旧结构。
- 任务状态：`PENDING` / `RUNNING` / `SUCCEEDED` / `FAILED` / `UNKNOWN`。

## 5. 下载结果 JSON

```json
{
  "file_url": "…",
  "properties": {
    "audio_format": "pcm_s16le",
    "channels": [0],
    "original_sampling_rate": 16000,
    "original_duration_in_milliseconds": 6228
  },
  "transcripts": [
    {
      "channel_id": 0,
      "content_duration_in_milliseconds": 6050,
      "text": "段落级转写",
      "sentences": [
        {
          "sentence_id": 1,
          "begin_time": 160,
          "end_time": 6210,
          "text": "句级转写",
          "speaker_id": 0,
          "words": [{"begin_time": 160, "end_time": 600, "text": "词", "punctuation": ""}]
        }
      ]
    }
  ]
}
```

程序沿用既有提取逻辑：优先取 `transcripts[].text`，缺失时拼接 `sentences[].text`，多个音轨按
顺序用空行分隔；`speaker_id` 不写入 Markdown，保持原有输出格式。

## 6. 实现映射

| 职责 | 位置 |
| --- | --- |
| 参数定义、默认值、校验、请求构造 | `audio_scribe/providers/asr_params.py` |
| 配置持久化（settings.json） | `audio_scribe/settings.py`（`AsrSettings.params`） |
| 参数设置 UI | `audio_scribe/gui/asr_params_panel.py`（内嵌设置页） |
| 提交/轮询/下载/取消 | `audio_scribe/providers/asr.py` |
| 执行流程与结果写入 | `audio_scribe/services/asr_service.py` |
