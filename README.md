# AudioScribe

Windows 本地语音转写与文本校正工具：把课程录音（以及其他音视频文件）交给阿里云百炼
**Qwen-Audio-ASR-Filetrans**（`qwen-audio-3.1-asr-flash-filetrans`）转成 Markdown，再用
Gemini / OpenAI / Claude / DeepSeek / 阿里云百炼 / 火山引擎 / x.ai / 月之暗面 / 智谱ai / Z.AI
等模型做初步校对与段落整理。

- 图形界面：PySide6（不打包 EXE，直接 `python` 运行）
- 业务逻辑与 GUI 解耦：`audio_scribe/services`、`providers` 不依赖 Qt
- 任务、执行历史与重命名历史持久化在 SQLite，可恢复、可追溯

## 功能概览

| 模块 | 能力 |
| --- | --- |
| 语音转文字 | 拖放/选择多个音频，每个文件独立任务；自动上传百炼临时 OSS、提交异步转写、轮询、保存 Markdown；可在「设置」页的「ASR 识别参数」中调整语种、说话人分离、热词、上下文等参数 |
| 文本校正 | 拖放/选择 `.md`，每个文件一次完整模型调用；流式输出；模型可切换、可保存多套配置 |
| 联网搜索 | 始终启用，按服务商原生方式构造参数；模型自行决定是否搜索；不支持搜索的供应商/模型会明确标注，不会静默假装搜索 |
| 任务管理 | ASR / LLM 两个独立队列，并发默认 2，可分别调整；状态筛选；右键菜单；重试 / 重新执行 / 删除 |
| 恢复 | 重启后恢复已提交 ASR 任务的云端查询；其他中断任务标记失败并保留部分输出，可手动重试 |
| 批量重命名 | 选择文件夹，批量新增/替换/删除前后缀；冲突阻止并整体回滚；支持撤销/重做 |
| 安全 | API Key 存 Windows 凭据管理器或使用环境变量；配置文件不保存 Key；日志不记录 Key |

界面为四个并列标签页：**语音转文字 / 文本校正 / 批量重命名 / 设置**；统一浅色主题
（`gui/theme.py`），主操作使用蓝色强调，辅助说明使用中性灰，参数说明用「?」悬停提示。

## 环境要求

- Windows 10 / 11
- Python 3.11+（本项目在 3.14.3 上开发与测试）
- 可访问百炼、所选 LLM 服务商的网络

## 快速开始

1. 双击项目根目录的 `run.bat`。
   首次运行会自动创建 `.venv`、安装 `requirements.txt` 依赖，然后启动 GUI；失败时窗口会保留并显示错误。
2. 也可以手动启动：

```bat
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

首次启动会自动创建 `userconfig/`、`result/stt_raw/`、`result/stt_fixed/`、`cache/`、`logs/`，
并初始化 `userconfig/settings.json`、`userconfig/correction_prompt.md`、`cache/app.db`。

## 目录说明

```text
AudioScribe/
├── run.bat                  # 一键启动：检查/创建 .venv、安装依赖、启动 run.py
├── run.py                   # 入口：初始化路径、日志、配置、数据库、GUI
├── requirements.txt
├── pytest.ini / ruff.toml   # 工具缓存统一放进 cache/
├── userconfig/              # ★ 唯一需要单独备份的用户配置（首次运行生成）
│   ├── settings.json
│   ├── correction_prompt.md
│   └── models_cache.json    # 模型刷新缓存
├── audio_scribe/
│   ├── paths.py             # 所有路径的唯一来源（不依赖当前工作目录）
│   ├── settings.py          # 设置读写/校验
│   ├── credentials.py       # keyring + 环境变量解析
│   ├── database.py          # SQLite 任务 / 执行记录 / 重命名批次
│   ├── models.py            # 任务状态与记录
│   ├── prompts.py           # 默认提示词与读写
│   ├── manual_check.py      # 手动真实 API 检查
│   ├── providers/
│   │   ├── asr.py           # 百炼文件转写 HTTP 客户端
│   │   ├── asr_params.py    # ASR 参数定义/默认值/校验/请求构造
│   │   ├── llm.py           # LiteLLM 封装 + 各家原生搜索/推理参数
│   │   └── catalog.py       # 服务商、默认地址、默认模型
│   ├── services/
│   │   ├── task_manager.py  # 双队列调度、并发、取消、重试、重新执行
│   │   ├── asr_service.py   # 转写流程编排
│   │   ├── correction_service.py
│   │   ├── renamer.py       # 批量重命名 + 撤销/重做
│   │   ├── model_refresh.py # 模型列表刷新
│   │   └── files.py         # 校验、指纹、输出命名
│   └── gui/                 # PySide6 界面
├── result/
│   ├── stt_raw/             # 原始转写（默认）
│   └── stt_fixed/           # 校正结果（默认）
├── cache/                   # app.db、history/、temp/、工具缓存（可整个删除）
├── logs/                    # app.log，按 2MB × 5 轮转 + 天数清理
├── tests/                   # pytest，全部 Mock，不调用真实收费接口
└── docs/                    # 架构说明 + API 核实报告
```

`cache/` 与 `logs/` 可随时删除；删除 `cache/` 会同时丢失任务记录、执行历史和重命名撤销历史，
但不会影响 `result/` 中已生成的文件。`userconfig/` 是唯一需要备份的目录。

## 配置 API Key

在「设置 → ASR / LLM」里，每个配置先选择**凭据来源**：

- **直接输入 Key**：保存后写入 Windows 凭据管理器（keyring），配置文件只保存引用；
  输入框默认隐藏，可用“显示/隐藏”眼睛按钮查看；已保存的 Key 可删除。
- **使用环境变量**：只保存环境变量名（例如 `MY_GEMINI_KEY`），调用时实时读取；
  不会把变量值写入配置、数据库或日志。变量未设置时任务会明确失败。

新建配置时，环境变量模式会预填该服务商的常用变量名：

| 服务商 | 常用环境变量 |
| --- | --- |
| 阿里云百炼（ASR / LLM） | `DASHSCOPE_API_KEY` |
| Gemini | `GEMINI_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Claude | `ANTHROPIC_API_KEY` |
| DeepSeek | `DEEPSEEK_API_KEY` |
| x.ai | `XAI_API_KEY` |
| 月之暗面 | `MOONSHOT_API_KEY` |
| 火山引擎 | `VOLCENGINE_API_KEY` |
| 智谱ai | `BIGMODEL_API_KEY` |
| GLM（Z.AI） | `ZAI_API_KEY` |
| 自定义接口 | `CUSTOM_API_KEY` |

程序**不会**在两种来源之间自动回退；来源由配置显式决定。

## 设置说明

### ASR

- 服务商：阿里云百炼（北京）/（新加坡）；Base URL 自动填入并以只读展示。
- 高级里可勾选“覆盖 Base URL”，用于业务空间专属域名，例如
  `https://<业务空间ID>.cn-beijing.maas.aliyuncs.com/api/v1`。
- 模型固定 `qwen-audio-3.1-asr-flash-filetrans`（无模型刷新）。
- **识别参数在同一「ASR 设置」分组内**：行首小箭头控制内容展开/收起，
  「启用 ASR 识别参数」复选框只控制是否提交，两者互不影响；启用但收起时仍提交已保存参数。
- 参数直接内嵌在设置页里，没有独立弹窗或内部上下滚动区域；修改即时保存到
  `userconfig/settings.json`，重启后仍然保留。
- 从旧版本升级时该开关默认关闭；之前保存的识别参数会保留，需要重新勾选后才会提交。
- 并发数在本区块设置。

#### ASR 识别参数（ASR 设置内嵌）

参数区与整个设置页一起滚动，没有独立的上下滚动窗口；基础参数直接显示，高级参数默认收起。
修改后自动保存；「恢复默认参数」可一键恢复。

- **识别语言**：可点击标题收缩/展开；标题行「?」后直接显示当前选择（例如
  「当前：中文 zh、英文 en」或「当前：自动识别」）。多选语言按钮显示名称+代码，最多 4 种，
  默认中文+英文；提供常用组合快速选择；「自动识别」勾选时不向 API 传递 `language_hints`。
- **即时热词**：标题可点击收缩/展开；标题行「?」后显示当前热词数量。热词表逐词设置权重
  1–5 或 50（超级热词），可增删改，随配置保存复用。
- 其余**基础参数**：`diarization_enabled`（说话人分离，默认关闭，提示仅支持单声道且建议 ≤2 小时）。
- **高级参数**（默认收起）：`keep_dialect`、`channel_id`（默认不传递，可填多个音轨）、
  `vocabulary_id`（预编译热词表 ID，留空不传递）、`context`（≤400 字符，作为一条
  `user/input_text` 消息）、`special_word_filter`（系统预置词表开关 + 替换/删除词列表）、
  `speaker_count`（仅说话人分离开启时显示，2–100，默认自动）。
- 每个参数右侧有「?」，悬停显示官方说明。
- 未启用的可选参数不会发送；`special_word_filter` 例外：官方不传时会启用预置敏感词表，
  因此程序默认显式发送 `system_reserved_filter=false` 关闭它（自定义词表仍生效）。
- 所有参数由 `providers/asr_params.py` 统一建模和校验，UI 不直接拼接请求 JSON。

### LLM

- 服务商（带默认地址）：Gemini、OpenAI、Claude、DeepSeek、阿里云百炼、字节跳动火山引擎、
  x.ai、月之暗面、智谱ai、GLM（Z.AI）、自定义（OpenAI 兼容）。
- 首次启动**不预置任何 Model ID**；请点击“刷新可用模型”获取并保存列表
  （`userconfig/models_cache.json`），再选择模型。之后启动会直接加载缓存的列表。
- Base URL 自动填入，只读；高级里可覆盖；自定义接口必须填写。
- 凭据来源同上；每个模型配置独立保存。
- Model ID 可手动输入，也可点击“刷新可用模型”从服务商获取；失败时回退内置列表并提示。
- 参数默认**全部不发送**；勾选“启用模型参数”后才显示参数区（4 列布局，含自定义 JSON）。
  `temperature`、`top_p`、`max_tokens`、`seed`、`frequency_penalty`、`presence_penalty`、`stop`、
  推理强度留空/默认即不发送，推理强度不再显式写入“关闭”。
- 配置项以两列网格紧凑排列；所有下拉框和数字输入框都禁用了鼠标滚轮，避免误改。
- 已保存配置列表底部是深色整栏拖拽条（中间抓手点）：单击展开/收起，按住拖动调整高度；
  收起后上边界不变，只显示第一条配置。展开高度 80–400px，每次改变立即保存。
- 行首箭头控制「启用模型参数」内容区的展开/收起；复选框只控制是否发送参数，两者独立。
- 并发数在本区块设置。
- 可保存多套配置并随时切换“当前使用模型”。

### 输出与提示词

- 原始转写默认 `result/stt_raw`，校正默认 `result/stt_fixed`，可独立修改。
- 校正提示词是**全局**配置：开关关闭时使用内置默认值（编辑框灰显只读）；
  开启时可编辑并自动保存到 `userconfig/correction_prompt.md`。

### 日志与工具

- 日志保留天数 0–365，`0` 表示永久保留；按 2MB × 5 轮转，并在启动/保存设置时清理超期日志。
- 批量重命名撤销深度 1–100，默认 20。
- 所有数字输入框禁用滚轮，键盘输入后按 Enter 或失焦生效。

### 界面状态

退出时把当前界面布局保存到 `userconfig/settings.json` 的 `ui` 字段，下次启动恢复：

- 窗口大小/位置与当前标签页；
- ASR 识别语言、即时热词、高级参数、整块参数内容的展开/收起状态；
- LLM 模型参数区、LLM 配置列表的展开状态与展开高度；
- 批量重命名选择框、原名框的高度（页面高度随拖动变化）。

关闭启用开关或修改参数不会立即改变窗口布局，只在退出时保存布局状态。

## 使用流程

1. **语音转文字**：拖入音频 →（可选）到「设置」页勾选「启用 ASR 识别参数」并调整 →
   右键“开始执行”或“开始全部待处理”。
   成功后输出 `result/stt_raw/<文件名>_stt_raw.md`，并自动加入「文本校正」队列（不会自动开始）。
2. **文本校正**：确认顶部“校正模型” → 右键开始。
   输出 `result/stt_fixed/<文件名>_stt_fixed.md`。
3. 输出命名：
   - `lecture_01.mp3 → lecture_01_stt_raw.md`
   - `lecture_01_stt_raw.md → lecture_01_stt_fixed.md`
   - 输入末尾带 `(n)` 时保留编号：`lecture_stt_raw (1).md → lecture_stt_fixed (1).md`；
     编号被占用时递增，绝不静默覆盖。
4. 状态筛选：全部 / 待处理 / 进行中 / 已完成 / 失败 / 已移除，带计数。
5. 任务状态和进度每秒自动刷新，不需要点击其他控件触发。
6. 右键菜单：开始执行、重试失败任务、重新执行、查看详情、删除任务、打开源文件目录、打开输出目录。
7. **重试失败**与**重新执行**的区别：
   - 重试失败：只针对失败任务；ASR 已有云端 task_id 时优先恢复查询，不重复提交；
   - 重新执行：对已有任务强制发起全新请求（ASR 重新上传提交、LLM 重新调用），
     二次确认费用，新结果按 `(1)(2)` 递增，旧记录保留。
7. 删除任务只标记为已移除，保留任务记录、执行历史、原始文件和正式输出文件；
   删除正在执行的任务会二次确认并尝试取消云端任务。

## 联网搜索

**始终启用**，不再提供开关。不同服务商的实际能力不同（实现依据 2026-12-03 核实资料）：

| 服务商 | 启用方式 | 说明 |
| --- | --- | --- |
| Gemini | `web_search_options` → Google Search Grounding | 模型按需搜索；流式响应拿不到引用注解 |
| Claude | `web_search_options` → Anthropic web search 工具 | 支持；引用在工具结果/文本 citations 中 |
| x.ai | `web_search_options` → 自动切换 Responses API | 支持；流式文本含内联引用 |
| DeepSeek | `extra_body.tools` 原生服务端工具 | 文档主推 `deepseek-flash` |
| 火山引擎 | `extra_body.web_search_options={}` | 需在方舟控制台开通 Doubao Search |
| 阿里云百炼 | `extra_body.enable_search` + `search_options` | OpenAI 兼容模式只返回答案，没有来源链接 |
| 智谱ai / GLM（Z.AI） | `web_search` 工具 | 回答内联 `[来源：ref_n]` |
| OpenAI | `web_search_options` | 仅 `gpt-5-search-api` 等搜索模型支持；普通模型不会发送搜索参数，执行历史标注“未启用联网搜索” |
| 月之暗面 | — | Chat Completions 不支持服务端搜索，本次不会启用 |
| 自定义接口 | — | 不支持原生搜索 |

- 搜索参数不被服务商接受时，任务直接失败并显示服务商原始错误（含 HTTP 状态码），不会自动去掉参数重试。
- 搜索结果/引用不写入最终 Markdown；执行历史只保留用量和元数据。
- 流式中断或失败时，已接收内容保留在 `cache/history/correction/`，不会产生不完整的正式输出。

## ASR 实现与限制

- 模型：`qwen-audio-3.1-asr-flash-filetrans`，流程：取临时上传凭证 → multipart 上传 →
  提交异步任务 → 轮询 → 下载结果 JSON → 只把 `transcripts[].text` 写入 Markdown。
- 请求结构按官方 2026-12 文档：`input.file_urls`（数组）、`input.context`（可选）、
  `parameters`（必填，可为 `{}`）；查询结果取 `output.results[].subtask_status` 与
  `transcription_url`，`SUCCEEDED` 时仍会检查子任务状态。
- 参数：`language_hints`、`diarization_enabled`、`speaker_count`、`keep_dialect`、
  `channel_id`、`vocabulary`、`vocabulary_id`、`special_word_filter`、`context`。
  默认只发送 `language_hints=["zh","en"]` 与关闭系统预置敏感词的 `special_word_filter`；
  其余未启用参数省略，不发送 `null`。
- 音频限制：≤2GB、≤12 小时；格式 `aac amr avi flac flv m4a mkv mov mp3 mp4 mpeg ogg opus wav webm wma wmv`；
  PCM 要求 16kHz（其他格式服务端重采样）。上传凭证接口单文件上限 1GB。超限明确报错，不自动截断或切片。
- 临时 OSS 文件 48 小时；任务记录/结果链接约 24 小时；程序拿到 SUCCEEDED 后立即下载落盘。
- 取消仅对 `PENDING` 有效；云端已开始处理时会如实提示可能继续计费。
- 用量：新模型按 Token 计费，执行记录保存 `usage.duration/input_tokens/output_tokens/total_tokens`。

## 批量重命名

- 入口：顶部「批量重命名」标签页（与语音转文字、文本校正、设置并列，位于设置左侧）。
- 选择文件夹（**不递归子目录**），勾选文件，设置前缀/后缀规则后预览并执行。
- 「选择」列表头右侧有全选框：全选打勾、全不选空白、部分选中显示横线；点击它在
  全选/全不选之间切换，旧的“全选/全不选”按钮已移除。
- 两个文件名列表与「重命名规则」之间各有一条拖动手柄：拖选择框下边界只改选择框高度；
  拖原名框上边界在选择框/原名框之间转移高度且页面总高不变；拖原名框下边界改变原名框和
  页面高度。规则框高度固定，最小 80px、最大 1000px，列表内部与页面整体都可滚动。
- 退出时保存两个列表高度，下次启动恢复。
- 规则：前缀/后缀均可“新增 / 替换 / 删除”；后缀加在扩展名前；未匹配的文件保持原名。
- 冲突（目标重名、非法字符、文件被占用）**阻止整批执行**；执行中失败会整体回滚。
- 任务引用规则：
  - 被未开始/正在执行任务引用的文件禁止重命名；
  - 被已完成任务引用的文件允许重命名，同时更新任务与执行记录中的路径；
  - 无任务引用的文件只改文件名。
- 撤销/重做历史保存在 `cache/app.db`，最多保留“撤销深度”个批次；
  任一批次中的文件被外部移动/删除时，撤销/重做会校验失败并整批中止。
- 清空 `cache/` 会丢失撤销历史。

## 日志与数据

```text
cache/
├── app.db                 # tasks / runs / task_events / rename_batches
├── history/
│   ├── asr/<task_id>/      # 001_request.json、001_result.json
│   └── correction/<task_id>/  # 001_input.md、001_stream.md、001_request.json、001_meta.json
├── temp/
├── .pytest_cache/
└── .ruff_cache/
```

日志写入 `logs/app.log`，按 2MB × 5 轮转，并按设置保留天数清理；不记录 API Key、
完整音频或完整请求正文。

## 测试

```bat
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check audio_scribe tests run.py
```

- 测试全部使用 Mock 模拟阿里云与各 LLM 服务商，**不会**调用收费接口。
- 覆盖：设置/凭据（值与环境变量）/数据库恢复/并发与去重/ASR 提交恢复/LLM 搜索降级/
  输出命名 `(n)`/重新执行/批量重命名与撤销/日志清理/GUI 冒烟；新增 ASR 参数默认值、
  官方参数构造、省略规则、校验、JSON 字符串转义、设置页内嵌参数自动保存/重启恢复。

真实 API 手动检查（会产生少量费用）：

```bat
.venv\Scripts\python.exe -m audio_scribe.manual_check
.venv\Scripts\python.exe -m audio_scribe.manual_check --transcribe tests\fixtures\sample-speech-1m.mp3
```

本次升级的真实 ASR 测试记录（模型、参数、返回状态与用量）见
[docs/testing/asr-real-api-2026-12-12.md](docs/testing/asr-real-api-2026-12-12.md)。

## 已知限制

- 已完成真实 ASR 验证（2026-12-12，未调用文本校正）：
  - `qwen-audio-3.1-asr-flash-filetrans` + 默认参数转写 `tests/fixtures/sample-speech-1m.mp3`，
    云端 `SUCCEEDED`，输出 965 字，用量 932 tokens；
  - 高级参数（说话人分离、`speaker_count=2`、即时热词、`keep_dialect`、`context`、
    自定义敏感词列表）转写同一音频，云端 `SUCCEEDED`，输出 970 字，结果含 `speaker_id`；
  - 默认参数转写 `tests/fixtures/12.04 （彩蛋）追寻曙光 .mp3`（938 秒），云端 `SUCCEEDED`，
    输出 4261 字，用量 14365 tokens。
- 以下 ASR 能力只做了 Mock/请求构造验证，未做真实端到端验证：预编译热词表 `vocabulary_id`
  （需先在云端创建词表）、多音轨 `channel_id` 的实际分离效果、说话人数量预估准确度、
  `keep_dialect` 的方言效果、取消 `PENDING` 云端任务（真实测试未触发取消路径）。
- 其余 LLM 服务商仍需各自的 Key 才能实测；文本校正功能本次未改动。
- 环境变量是在进程启动时读取的：在 Windows 系统设置里新增/修改变量后，需要重启应用
  （由 Explorer 启动的程序还需要重新登录或重启 Explorer 才能继承新变量）才能生效。
- OpenAI 普通模型不支持 Chat Completions 服务端搜索；月之暗面 Chat Completions 不支持服务端搜索；
  这两类配置会标注“未启用联网搜索”，不是静默假装成功。
- Gemini 与阿里云百炼的 OpenAI 兼容聊天接口在流式模式下不返回引用链接。
- 火山引擎联网搜索需先在方舟控制台开通 Doubao Search；智谱/GLM 搜索按次计费。
- 不实现断点续生成或文本分块；一次校正任务对应一次完整模型调用。
- 不主动切分超过 12 小时 / 2GB 的音频。
- 第一版：不包含 Web 前端、EXE 打包、播放器、人工校对界面，也不做版本兼容。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| `401 Invalid API-key` | 检查 Key 与地域是否匹配（百炼北京/新加坡 Key 不同），或改用环境变量配置 |
| `404` / 接口不存在 | 检查 Base URL；百炼北京可能需要业务空间专属域名 |
| `429 Throttling` | 降低并发数，稍后重试；ASR 轮询间隔按官方建议 2–5 秒 |
| 模型已下线 / 404 | 刷新模型列表，改用服务商推荐的模型（例如 Gemini 2.5 Flash Lite 已对新用户下线，改用 3.5 Flash Lite） |
| Gemini 4 Neon 长文本连接中断 | 不会自动降级；可重试或改用 `gemini-4-hydrogen` / `gemini-3.5-flash-lite`（同一份长文本实测可完成） |
| 保存密钥报错 | 确认 Windows Credential Manager 服务正常；程序不会回退到明文保存 |
| 搜索未生效 | 查看任务详情/执行历史中的“未启用联网搜索”；OpenAI 需搜索模型，月之暗面不支持 |
| 云端任务过期 | 任务详情会提示；对该任务“重新执行”即可重新提交 |
| 重命名撤销失败 | 历史文件被外部移动/改名；先恢复文件或重新执行一次批量重命名 |

## 开发约定

- GUI 不直接承担业务逻辑；耗时操作在后台线程/线程池执行，通过 Qt 信号回到界面。
- 新增 LLM 服务商：在 `providers/catalog.py` 注册 ProviderInfo，并在 `providers/llm.py`
  补充搜索/推理参数映射；模型列表在 `services/model_refresh.py` 适配。
- 新增 ASR 服务商：实现与 `DashScopeAsrClient` 相同的方法，在 `AsrTaskRunner` 中注入。

API 核实报告见 [docs/research/qwen-audio-asr-filetrans.md](docs/research/qwen-audio-asr-filetrans.md)、
[docs/research/provider-registry.md](docs/research/provider-registry.md)、
[docs/research/provider-params.md](docs/research/provider-params.md)。旧版 Qwen3-ASR 报告
[docs/research/dashscope-asr.md](docs/research/dashscope-asr.md) 仅保留作历史核对。
