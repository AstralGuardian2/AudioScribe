# ASR 真实 API 测试记录（2026-12-12）

- 模型：`qwen-audio-3.1-asr-flash-filetrans`
- 接口：`https://dashscope.aliyuncs.com/api/v1/services/audio/asr/transcription`（经典域名）
- 测试脚本走完整生产流程：`AsrTaskRunner`（上传 → 提交 → 轮询 → 下载 → 写 Markdown → 执行记录/历史）。
- 本次只测试 ASR，**未调用任何文本校正模型**；校正代码未修改。
- 开发期辅助脚本与原始输出在 `cache/temp/real_asr_*`（`cache/` 已被 `.gitignore` 忽略），
  本文件记录可复核的模型、参数与返回状态。

## 0. UI 重构后的复验（2026-12-12 第二轮）

按要求仅使用 `tests/fixtures/sample-speech-1m.mp3` 复验一次，未再使用长音频：

| 模型 | 参数 | 云端 task_id | 状态 | 音频时长 | 用量 | 输出字数 | 总耗时 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen-audio-3.1-asr-flash-filetrans` | 默认：`language_hints=["zh","en"]`、`special_word_filter` 关闭系统预置词表 | `72f264bd-c93d-46a1-9451-042657832a76` | `SUCCEEDED` / COMPLETED | 60 s | 933 tokens（入 750 / 出 183） | 959 | 5.0 s |

本次代码变更只涉及参数 UI 位置/配色与批量重命名标签页，ASR 请求构造未改；上述结果确认
上传、提交、轮询、结果下载与 Markdown 落盘流程正常。

## 0.1 识别参数开关/折叠 UI 后的复验（2026-12-12 第三轮）

按要求仍只使用 `tests/fixtures/sample-speech-1m.mp3`，通过生产入口
`python -m audio_scribe.manual_check --skip-llm --transcribe` 复验一次：

| 模型 | 识别参数开关 | 实际参数 | 云端 task_id | 状态 | 音频时长 | 用量 | 输出字数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen-audio-3.1-asr-flash-filetrans` | 关闭（使用模型默认参数） | `language_hints=["zh","en"]`、`special_word_filter` 关闭系统预置词表 | `58fb0145-de23-4f54-8443-b33f3c8fba45` | `SUCCEEDED` | 60 s | 933 tokens（入 750 / 出 183） | 958 |

本次只改了 UI 布局与参数开关逻辑；开关关闭时 `effective_params()` 回退默认参数，
真实调用结果确认上传、提交、轮询、下载流程正常。

## 1. 真实调用结果

| # | 音频 | 场景 / 参数 | 云端 task_id | 状态 | 音频时长 | 用量 | 输出字数 | 总耗时 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `tests/fixtures/sample-speech-1m.mp3` | 默认：`language_hints=["zh","en"]`，`special_word_filter` 关闭系统预置词表 | `b3aa09d5-c82d-49a1-9b2e-fc9462e31b1a` | `SUCCEEDED` / COMPLETED | 60 s | 932 tokens（入 750 / 出 182） | 965 | 5.5 s |
| 2 | `tests/fixtures/sample-speech-1m.mp3` | 高级：`channel_id=[0]`、`diarization_enabled=true`、`speaker_count=2`、`keep_dialect=true`、`vocabulary={"samplelet":50}`、`context`、自定义 `special_word_filter` 列表 | `4e2328e2-2f7b-43da-89e1-bfd2303fd070` | `SUCCEEDED` / COMPLETED | 60 s | 948 tokens（入 763 / 出 185） | 970 | 14.4 s |
| 3 | `tests/fixtures/12.04 （彩蛋）追寻曙光 .mp3` | 默认：`language_hints=["zh","en"]`，`special_word_filter` 关闭系统预置词表 | `148a3602-b0fa-4126-80a1-27f6b5a10e2f` | `SUCCEEDED` / COMPLETED | 938 s | 14365 tokens（入 11951 / 出 2414） | 4261 | 16.3 s |

说明：

- 调用 1 的请求参数快照：
  `{"language_hints":["zh","en"],"special_word_filter":"{\"system_reserved_filter\":false}"}`。
- 调用 2 的请求额外包含 `input.context=[{role:"user",content:[{type:"input_text",text:"…"}]}]`；
  返回的结果 JSON `transcripts[0].sentences[*].speaker_id` 存在（全部为 `0`，该音频为单人英语），
  说明新版结果 schema 能正常进入既有文本提取流程。
- 调用 3 使用目标课程音频，正文 4261 字；完整请求与结果快照保存在该任务的
  `cache/temp/real_asr_target/history/<task_id>/001_request.json` / `001_result.json`。
- 三次调用均通过经典域名完成，未使用业务空间专属域名；程序仍保留“覆盖 Base URL”配置项。

## 2. 持久化 / 重启验证

使用两个独立进程：

1. 进程 A 写入 `cache/temp/restart_test/settings.json`：`language_hints=["zh","en","ja"]`、
   `diarization_enabled=true`、`speaker_count=4`、`vocabulary={"璇枢":50,"洛柯":5}`、
   `vocabulary_id="vocab-abc"`、`keep_dialect=true`、`channel_id=[0,1]`、`context`、
   自定义敏感词列表。
2. 进程 B 重新 `AppSettings.load()` 并构建主窗口，把设置页内嵌的「ASR 识别参数」控件还原后读取
   `current_params()`，与 settings.json 完全一致。

结果：界面控件与持久化配置一致，`✓`；同一测试同时覆盖了 `settings.json` 的
`special_word_filter` 嵌套结构序列化与反序列化。

## 3. Mock 覆盖（pytest）

`python -m pytest -q`：160 passed。相关用例：

- 默认参数只发送 `language_hints` 与 `special_word_filter=false`，其余可选参数省略；
- 识别参数开关关闭时 `effective_params()` 回退默认参数，开启后使用保存的参数；
- 自动识别时不发送 `language_hints`；最多 4 种语言（第 5 种被拒绝并有提示）；
- `diarization_enabled` / `speaker_count` / `keep_dialect` / `channel_id` / `vocabulary` /
  `vocabulary_id` / `context` 的请求构造、省略规则与边界校验；
- `special_word_filter` 是 JSON 字符串：自定义替换/删除列表、引号/反斜杠转义、默认关闭系统词表；
- 提交体使用 `input.file_urls` 数组、`parameters` 必填、`X-DashScope-Async` /
  `X-DashScope-OssResourceResolve` 请求头；
- 查询 `output.results[].subtask_status` / `transcription_url`，任务级/子任务级失败、
  `UNKNOWN`、取消、Token 用量解析；
- 结果 JSON → Markdown、执行记录参数快照与历史请求文件；
- 参数面板：内嵌 ASR 设置分组、启用开关、语言/热词/高级区块折叠、问号后当前选择、
  自动保存、切换标签页后保留设置、模拟重启后恢复、恢复默认参数；
- LLM 配置列表点击底部边界收缩，收缩高度等于「新增配置」按钮；
- 批量重命名分隔条调整两侧列表高度、页面整体滚动、UI 状态退出保存并在新窗口恢复；
- 旧版（version 2）settings.json 的 ASR 参数不迁移、回退新模型默认值，其他配置保留。

## 4. 未做真实验证的项目

- 预编译热词表 `vocabulary_id`：需要先在云端创建词表，本次未创建、未传真实 ID。
- 多音轨 `channel_id`：测试音频为单声道/单轨，未验证多轨分离效果。
- `speaker_count` 预估准确度：仅验证参数传递与 `speaker_id` 返回，未评估准确率。
- `keep_dialect` 的方言保留效果：测试音频为普通话/英语，未做方言对比。
- 取消 `PENDING` 云端任务：真实测试没有触发取消路径，Mock 已覆盖本地取消与云端取消调用。
- 文本校正联动：按要求未运行校正队列；仅确认 ASR 完成后仍按原逻辑自动加入校正队列（Mock 测试）。
