"""LLM 校正任务执行流程：读取 Markdown、流式调用、保存结果与历史。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

from .. import paths, prompts
from ..credentials import CredentialStore, redact
from ..database import Database
from ..logging_setup import get_logger
from ..models import RunRecord, TaskRecord, TaskStatus, utc_now
from ..providers.catalog import provider_info
from ..providers.llm import LlmCancelled, LlmClient, LlmError, LlmResult, usage_json
from ..settings import AppSettings, LlmProfile
from . import files
from .task_manager import TaskCancelled, TaskControl

log = get_logger("correction_service")

UPDATE_INTERVAL_SECONDS = 0.4


def clean_model_output(text: str) -> str:
    """去掉模型偶尔添加的一层 Markdown 代码围栏，保留正文。"""
    cleaned = text.strip()
    if cleaned.startswith("```") and cleaned.endswith("```") and cleaned.count("```") == 2:
        first_newline = cleaned.find("\n")
        if first_newline != -1:
            inner = cleaned[first_newline + 1: -3].strip()
            if inner:
                return inner
    return cleaned



class CorrectionTaskRunner:
    def __init__(
        self,
        db: Database,
        *,
        settings_provider: Callable[[], AppSettings],
        credentials: CredentialStore | None = None,
        client_factory: Callable[[LlmProfile, str], LlmClient] | None = None,
        history_dir: Path | None = None,
        prompt_loader: Callable[[bool], str] | None = None,
    ) -> None:
        self.db = db
        self._settings_provider = settings_provider
        self._credentials = credentials or CredentialStore()
        self._client_factory = client_factory
        self._history_dir = history_dir or paths.CORRECTION_HISTORY_DIR
        self._prompt_loader = prompt_loader or prompts.effective_prompt

    # -- 主流程 -----------------------------------------------------------
    def run(self, task: TaskRecord, control: TaskControl) -> None:
        settings = self._settings_provider()
        profile = self._resolve_profile(task, settings)
        info = provider_info(profile.provider)
        provider_label = info.label if info else profile.provider
        if not profile.model.strip():
            raise LlmError(
                "该配置尚未选择 Model ID。请先在「设置 → LLM」中刷新模型列表并选择模型。"
            )
        api_key = self._credentials.resolve(
            profile.credential_ref(),
            profile.credential.source,
            profile.credential.env_var,
        )
        if not api_key:
            env_hint = (
                f"环境变量 {profile.credential.env_var} 未设置或为空。"
                "若刚刚在 Windows 系统设置中添加变量，请重启应用后再试。"
                if profile.credential.source == "env"
                else ""
            )
            raise LlmError(
                f"未配置 {provider_label} 的 API Key。请在「设置 → LLM」中填写并保存，"
                f"或把凭据来源切换为环境变量。{env_hint}"
            )

        source = Path(task.source_path)
        if not source.is_file():
            raise LlmError(f"输入 Markdown 文件不存在：{source}")
        input_text = files.read_text_file(source).strip()
        if not input_text:
            raise LlmError("输入 Markdown 内容为空，无法校正。")

        prompt = self._prompt_loader(settings.prompt.use_custom).strip()
        if not prompt:
            raise LlmError("校正提示词为空，请在设置中填写或恢复默认值。")

        self.db.update_task(task.id, model=profile.model, provider=profile.provider)
        control.raise_if_cancelled()
        run = self.db.start_run(
            task_id=task.id,
            provider=profile.provider,
            model=profile.model,
            prompt=prompt,
            params_json=json.dumps(profile.params, ensure_ascii=False),
            input_path=str(source),
            input_fingerprint=task.fingerprint,
        )
        client = self._make_client(profile, api_key)
        self._write_history(task.id, run, "input.md", input_text, raw=True)

        stream_path = self._history_dir / task.id / f"{run.run_number:03d}_stream.md"
        stream_path.parent.mkdir(parents=True, exist_ok=True)
        received = 0
        last_update = 0.0
        started_at = time.monotonic()
        result: LlmResult | None = None

        try:
            control.update(status=TaskStatus.RUNNING, stage="准备请求", progress=0.02)
            self._write_history(
                task.id,
                run,
                "request.json",
                {
                    "provider": profile.provider,
                    "model": profile.model,
                    "api_base": profile.resolved_api_base(),
                    "params": profile.params,
                    "system_prompt": prompt,
                    "user_text": input_text,
                    "user_text_length": len(input_text),
                },
            )

            with stream_path.open("w", encoding="utf-8") as stream_file:

                def on_delta(chunk: str) -> None:
                    nonlocal received, last_update
                    stream_file.write(chunk)
                    stream_file.flush()
                    received += len(chunk)
                    now = time.monotonic()
                    if now - last_update >= UPDATE_INTERVAL_SECONDS:
                        last_update = now
                        expected = max(len(input_text) * 1.2, 1)
                        control.update(
                            stage=f"生成中（已接收 {received} 字）",
                            progress=min(0.9, 0.05 + received / expected),
                        )
                    if control.cancel_requested:
                        raise LlmCancelled()

                control.update(stage="调用模型", progress=0.04)
                try:
                    result = client.complete(
                        system_prompt=prompt,
                        user_text=input_text,
                        on_delta=on_delta,
                        should_cancel=lambda: control.cancel_requested,
                    )
                except LlmCancelled:
                    raise TaskCancelled() from None
        except TaskCancelled:
            self._finish_run(run.id, TaskStatus.FAILED, stream_path, error="用户取消，已保留部分生成内容")
            control.event(
                f"已停止本地接收（已接收 {received} 字，服务端是否停止生成无法确认）",
                level="warning",
                run_id=run.id,
            )
            raise
        except Exception as exc:
            message = self._redact(settings, str(exc)) or exc.__class__.__name__
            self._finish_run(run.id, TaskStatus.FAILED, stream_path, error=message)
            raise
        finally:
            self._write_history(
                task.id,
                run,
                "meta.json",
                {
                    "provider": profile.provider,
                    "model": profile.model,
                    "web_search": result.search_active if result else None,
                    "received_chars": received,
                    "elapsed_seconds": round(time.monotonic() - started_at, 2),
                    "annotations": result.annotations if result else [],
                    "params": result.params if result else profile.params,
                },
            )

        assert result is not None
        if not result.search_active:
            control.event(
                "本次未启用联网搜索（该供应商/模型不支持搜索工具）", level="warning", run_id=run.id
            )
        text = clean_model_output(result.text)
        if not text:
            self._finish_run(run.id, TaskStatus.FAILED, stream_path, error="模型返回内容为空")
            raise LlmError("模型返回内容为空，未写入正式输出文件。")

        output = files.correction_output_path(settings.correction_output_path(), source)
        files.write_text_file(output, text + "\n")

        self.db.update_run(
            run.id,
            status=TaskStatus.COMPLETED.value,
            params_json=json.dumps(result.params, ensure_ascii=False),
            output_path=str(output),
            usage_json=usage_json(result.usage),
            stream_history_path=str(stream_path),
            finished_at=utc_now(),
        )
        self.db.update_task(
            task.id,
            status=TaskStatus.COMPLETED.value,
            stage="已完成",
            progress=1.0,
            output_path=str(output),
            error=None,
            finished_at=utc_now(),
        )
        self.db.add_event(task.id, f"校正完成，已保存 {output.name}", run_id=run.id)
        control.update(
            status=TaskStatus.COMPLETED,
            stage="已完成",
            progress=1.0,
            output_path=str(output),
            finished_at=utc_now(),
        )
        log.info("校正完成 task=%s output=%s", task.id, output)

    # -- 辅助 -------------------------------------------------------------
    def _make_client(self, profile: LlmProfile, api_key: str) -> LlmClient:
        if self._client_factory is not None:
            return self._client_factory(profile, api_key)
        info = provider_info(profile.provider)
        if info is None:
            raise LlmError(f"未知服务商：{profile.provider}")
        return LlmClient(
            provider=info,
            model=profile.model,
            api_key=api_key,
            api_base=profile.client_api_base(),
            params=profile.params,
        )

    def _resolve_profile(self, task: TaskRecord, settings: AppSettings) -> LlmProfile:
        if task.provider and task.model:
            for profile in settings.llm.profiles:
                if profile.provider == task.provider and profile.model == task.model:
                    return profile
            info = provider_info(task.provider)
            if info is not None:
                return LlmProfile(
                    id=f"task-{task.provider}",
                    name=info.label,
                    provider=task.provider,
                    model=task.model,
                )
        return settings.active_profile()

    def _redact(self, settings: AppSettings, text: str) -> str:
        secrets = self._credentials.collect_secrets(settings.credential_refs())
        return redact(text, secrets)

    def _finish_run(self, run_id: str, status: TaskStatus, stream_path: Path, *, error: str = "") -> None:
        fields: dict[str, object] = {
            "status": status.value,
            "finished_at": utc_now(),
            "stream_history_path": str(stream_path),
        }
        if error:
            fields["error"] = error
        self.db.update_run(run_id, **fields)

    def _write_history(self, task_id: str, run: RunRecord, name: str, payload, *, raw: bool = False) -> None:
        directory = self._history_dir / task_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{run.run_number:03d}_{name}"
        try:
            if raw:
                target.write_text(str(payload), encoding="utf-8")
            else:
                target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("写入校正历史记录失败 %s: %s", target, exc)
