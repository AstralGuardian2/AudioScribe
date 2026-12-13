# AudioScribe 架构说明

这份文档描述结构与关键决策；接口参数和官方依据见 `docs/research/` 下的核实报告。

## 分层

```text
┌──────────────────────────────────────────────┐
│ GUI（PySide6，主线程）                        │
│  转写页 / 校正页 / 重命名页 / 设置页          │
│  （ASR 识别参数内嵌设置页）                    │
│  统一主题：gui/theme.py                       │
└───────────────┬──────────────────────────────┘
                │ 方法调用 + Qt 信号（跨线程安全）
┌───────────────▼──────────────────────────────┐
│ 服务层（不依赖 Qt）                           │
│  TaskManager  双队列、并发、取消、重试、重跑   │
│  AsrTaskRunner / CorrectionTaskRunner         │
│  renamer（批量重命名 + 撤销/重做）             │
│  model_refresh（模型列表）                    │
└───────────────┬──────────────────────────────┘
                │
┌───────────────▼──────────────────────────────┐
│ 适配层                                        │
│  providers/asr.py   DashScope HTTP 客户端     │
│  providers/asr_params.py ASR 参数与请求构造    │
│  providers/llm.py   LiteLLM + 原生搜索/推理   │
│  providers/catalog.py 服务商注册表            │
└───────────────┬──────────────────────────────┘
                │
     阿里云百炼 / Gemini / OpenAI / Claude / ...
```

持久化：`database.Database`（SQLite，标准库 `sqlite3`）+ `cache/history/` 文件快照。
`paths.py` 是路径的唯一来源；`run.py` 负责进程级初始化，GUI 只消费已经初始化好的上下文。

## 用户数据与运行数据

| 目录 | 内容 | 是否可删 |
| --- | --- | --- |
| `userconfig/` | settings.json、correction_prompt.md、models_cache.json | 否（唯一需要备份） |
| `result/stt_raw`、`result/stt_fixed` | 正式输出 | 由用户决定 |
| `cache/` | app.db、history/、temp/、工具缓存 | 可整体删除 |
| `logs/` | 轮转日志 | 可删除 |

删除 `cache/` 只会丢失任务记录、执行历史与重命名撤销历史，不影响 `result/`。

## 任务生命周期

```text
添加文件 ──> PENDING(queued=0)
用户点开始 ──> PENDING(queued=1)
调度器取任务 ──> RUNNING → [ASR] UPLOADING → SUBMITTED → RUNNING → COMPLETED
                                    └─ 失败/取消 → FAILED / REMOVED
```

- 两个独立队列，分别读取 `settings.asr.max_concurrency` / `settings.llm.max_concurrency`（1–8，默认 2）。
- `queued` 是持久化字段，表示“用户已请求执行”；调度线程只分发 `PENDING + queued=1` 的任务。
- 取消：`remove_task()` 对运行中的任务只设置取消事件；runner 在轮询/流式接收的安全点检查，
  抛 `TaskCancelled`，由调度器统一落状态。ASR 取消会尝试调用官方取消接口；LLM 取消只保证本地停止接收。
- 状态只有：等待中、上传中、已提交、处理中、已完成、失败、已移除。**没有单独的“中断”状态**：
  应用退出导致的中断统一标记为失败，并保留部分输出。
- 重试失败（`retry_failed`）：ASR 已有 `cloud_task_id` 时保留并恢复查询，不重复提交；否则重新提交。
- 重新执行（`rerun_task`）：强制新请求，清空 `cloud_task_id`，新 run、新输出，旧记录保留。
- 添加文件去重：按**绝对路径**判断；存在未开始任务时拒绝；已开始过的任务弹确认后允许新增。
  内容指纹（SHA-256）仍会写入任务记录，但不再作为重复判断条件。

## 数据模型

`cache/app.db`（WAL）四张表：

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `tasks` | id, kind, source_path, fingerprint, status, stage, progress, output_path, cloud_task_id, error, queued | 一个输入文件一条任务 |
| `runs` | task_id, run_number, provider, model, prompt, params_json, output_path, cloud_task_id, usage_json, error | 每次执行新增一条，从不覆盖旧记录 |
| `task_events` | task_id, run_id, level, message | 详情对话框展示的事件流 |
| `rename_batches` | created_at, state_changed_at, label, state, entries_json | 批量重命名批次，用于撤销/重做 |

`params_json` 保存本次请求的最终参数（温度、推理强度、搜索参数等），便于复现。

文件快照在 `cache/history/`：

- ASR：`001_request.json`（模型、文件、`oss://` 地址、task_id、parameters）、`001_result.json`。
- 校正：`001_input.md`、`001_stream.md`（失败/中断时保留）、`001_request.json`
  （完整提示词与请求参数）、`001_meta.json`（耗时、字符数、引用、实际搜索状态）。

## 启动恢复

`Database.reset_interrupted()` 在 GUI 构建前执行：

| 上次状态 | 本次处理 |
| --- | --- |
| ASR 上传中/已提交/处理中，且有 `cloud_task_id` | 回到 PENDING + `queued=1`，自动恢复查询（不重新提交） |
| ASR 上传中/已提交，但没有 `cloud_task_id` | 标记 FAILED，写明“提交状态未知，为避免重复计费不自动重试” |
| LLM 处理中 | 标记 FAILED，部分输出保留在 `cache/history`，等待用户手动重试 |
| 未结束的 `runs` | 标记 FAILED |

第一版不提供旧数据库迁移：schema 版本不匹配时把旧库备份为 `app.db.vN.bak` 并重建空库。

## 设置与凭据

`userconfig/settings.json` 只包含非敏感配置：

- `asr`：provider、base_url_override、base_url、credential {source, env_var}、model、params、max_concurrency；
  `params` 是 `providers/asr_params.AsrParams` 的 `to_dict()` 结果（language_hints、
  diarization_enabled、speaker_count、vocabulary、vocabulary_id、keep_dialect、channel_id、
  context、special_word_filter）；`params_enabled` 控制是否把这些参数提交给 API
  （关闭时 `effective_params()` 返回模型默认参数）。settings.json 当前 version 5；
  旧版 ASR params 不迁移，回退到新模型默认值。
- `ui`：窗口几何、当前标签页、ASR/LLM 参数内容展开状态、ASR 语言/热词/高级参数状态、
  LLM 配置列表展开状态与高度、批量重命名的选择框/原名框高度；每次布局变化即时保存，
  退出时再强制保存一次。
- 参数面板修改后立即写入，无需点击「保存设置」。
- `llm`：max_concurrency、active_profile_id、profiles[]（provider、model、base_url、credential、params）；
  首次初始化不写入任何 Model ID，用户点击“刷新可用模型”后列表保存到 `models_cache.json`，
  再选择具体模型。
- `output`、`prompt`（是否用自定义）、`logging.retention_days`、`rename.undo_depth`。

凭据解析在 `credentials.CredentialStore.resolve(ref, source, env_var)`：

- `source=store`：从 Windows 凭据管理器按 ref 读取（ref 形如 `asr:bailian_bj`、`llm:<profile_id>`）；
- `source=env`：只保存变量名，调用时实时读取，不做隐式回退。

## ASR 参数与请求

- `providers/asr_params.py` 是唯一参数定义：`AsrParams` 数据类、官方语言表/权重规则/长度限制、
  `validate()`、`build_parameters()`、`build_context()`、`build_request_payload()`。
  未启用的可选参数省略；`special_word_filter` 默认显式发送 `system_reserved_filter=false`
  （官方不传该字段会启用预置敏感词表，与产品要求相反）。
- `gui/asr_params_panel.py` 只做控件与 `AsrParams` 双向映射，修改后发出 `params_changed`；
  面板内嵌在 `SettingsTab` 的「ASR 设置」分组中，由「启用 ASR 识别参数」开关控制是否
  显示/提交；设置页统一负责纵向滚动。`SettingsTab` 把参数写回 `ctx.settings.asr.params` 并
  `save_settings()`；自动保存有 400ms 防抖，关闭设置页/保存设置/退出前会 flush。
- `AsrTaskRunner` 使用 `settings.asr.effective_params()`：开关关闭时不提交已保存参数。
- `gui/theme.py` 集中定义浅色配色与全局样式（标签页、分组卡片、按钮、输入框、表格、
  提示文字、滚动条），在 `create_application` 中一次性应用；`gui/app.py` 不散落颜色。
- `gui/rename_tab.py` 是并列标签页（位于设置左侧），不再以对话框形式打开；页面外层可滚动，
  使用显式高度与三个拖动手柄：选择框下边界、原名框上/下边界；规则框固定高度，
  原名框上边界拖动时在选择框与原名框之间转移高度，页面总高不变。
  「选择」列表头内嵌三态全选框，由 `RenameTab` 根据行勾选情况更新。
- `MainWindow` 在关闭时把窗口几何、当前标签页与各区块的展开/高度状态写入 `settings.ui`。
- `providers/asr.py` 只负责 HTTP：上传临时 OSS、提交（`input.file_urls`）、轮询
  `output.results[].subtask_status`、下载结果、取消；不解释业务参数。
- `services/asr_service.py` 在提交前把 `AsrParams` 传给客户端，并把
  `request_snapshot()`（parameters + 可选 context）写入 `runs.params_json` 与
  `cache/history/asr/<task_id>/001_request.json`，便于复现实际请求。

## LLM 适配

`providers/catalog.py` 声明每个服务商的 route、默认地址、默认模型、搜索模式、模型列表模式、
推理模式。`providers/llm.py` 按这些声明构造请求：

- 搜索：Gemini/Claude/xAI 走 `web_search_options`；DeepSeek 走 `extra_body.tools`；
  DashScope 走 `extra_body.enable_search`；Volcengine 走 `extra_body.web_search_options`；
  智谱/Z.AI 走 `web_search` 工具；月之暗面与自定义接口不支持。
- 搜索始终启用；供应商/模型不支持搜索时不发送搜索参数，并在执行历史标注；请求失败直接返回错误，不做自动降级重试。
- 推理强度：统一为“默认/低/中/高”，再映射到各服务商的 `reasoning_effort`、`thinking`、
  `enable_thinking` 或厂商枚举。
- 流式调用统一收集 `content` 与最终 usage；中断时保留已接收文本，不写正式输出。
- 模型列表刷新：每家一个适配器，失败回退内置列表；结果缓存到 `userconfig/models_cache.json`。

## 批量重命名

`services/renamer.py`：

1. 生成预览：应用前缀/后缀规则（新增/替换/删除），检查非法字符、Windows 保留名、
   目标冲突、任务引用。
2. 执行：先整体校验，再逐个 `rename`；任何一步失败按已完成列表反向恢复。
3. 同步数据库：`tasks.source_path/file_name/output_path`、`runs.input_path/output_path`；
   数据库失败则回滚文件。
4. 记录批次：`rename_batches`（state=active）；撤销后 state=undone，重做恢复 active；
   新批次清空重做栈，并按设置裁剪到指定深度。
5. 撤销/重做前逐条校验当前文件路径；有一条不符就整批中止，不部分执行。

## 线程模型

- GUI 主线程只做界面与数据库读取；API 调用和文件写入在 `ThreadPoolExecutor`（16 worker，
  两个队列各最多 8 并发）中执行。
- `TaskManager` 通过 `TaskListener` 协议通知界面；`GuiBridge` 把回调转成 Qt 信号，
  由 Qt 自动排队到主线程。
- 设置页连通性测试、模型刷新、添加文件（含哈希）都通过 `AsyncCall(QThread)` 执行，不阻塞界面。

## 日志

`logging_setup.py`：

- `RotatingFileHandler`：2MB × 5；
- `prune_logs(retention_days)`：启动时和保存设置时删除超过保留天数的 `app.log*`，0 表示永久；
- 日志不记录 API Key、完整音频或完整请求正文。

## 扩展点

- **新增 LLM 服务商**：在 `providers/catalog.py` 注册 `ProviderInfo`（route、默认地址、默认模型、
  search_mode、model_list_mode、reasoning_mode），在 `providers/llm.py` 补参数映射，
  在 `services/model_refresh.py` 补模型列表适配器。
- **新增 ASR 服务商**：实现与 `DashScopeAsrClient` 相同的方法（upload/submit/wait/download/cancel），
  在 `AsrTaskRunner` 中注入；任务与历史层不需要改动。
- **增加 FastAPI 后端**：复用 `AppSettings`、`Database`、`TaskManager` 与两个 runner，
  把 `TaskListener` 换成 WebSocket/SSE 推送即可。
