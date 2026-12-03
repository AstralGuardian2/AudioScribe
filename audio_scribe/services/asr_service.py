"""ASR 任务执行流程：上传、提交、轮询、下载、保存 Markdown、自动加入校正队列。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from .. import paths
from ..credentials import CredentialStore, redact
from ..database import Database
from ..logging_setup import get_logger
from ..models import RunRecord, TaskRecord, TaskStatus, utc_now
from ..providers import asr as asr_provider
from ..providers.asr import AsrCancelled, AsrError, DashScopeAsrClient
from ..settings import AppSettings
from . import files
from .task_manager import TaskCancelled, TaskControl

log = get_logger("asr_service")


def build_asr_parameters(settings: AppSettings) -> dict[str, Any]:
    params = settings.asr.params
    result: dict[str, Any] = {}
    channel = params.get("channel_id")
    if isinstance(channel, list) and channel and all(isinstance(item, int) for item in channel):
        result["channel_id"] = channel
    language = params.get("language")
    if isinstance(language, str) and language.strip():
        result["language"] = language.strip()
    result["enable_itn"] = bool(params.get("enable_itn", True))
    result["enable_words"] = bool(params.get("enable_words", False))
    extra = params.get("extra")
    if isinstance(extra, dict):
        result.update(extra)
    return result


class AsrTaskRunner:
    def __init__(
        self,
        db: Database,
        *,
        settings_provider: Callable[[], AppSettings],
        credentials: CredentialStore | None = None,
        enqueue_correction: Callable[[Path], TaskRecord | None] | None = None,
        client_factory: Callable[[str, AppSettings], DashScopeAsrClient] | None = None,
        poll_interval: float = asr_provider.DEFAULT_POLL_INTERVAL,
        history_dir: Path | None = None,
    ) -> None:
        self.db = db
        self._settings_provider = settings_provider
        self._credentials = credentials or CredentialStore()
        self._enqueue_correction = enqueue_correction
        self._client_factory = client_factory
        self._poll_interval = poll_interval
        self._history_dir = history_dir or paths.ASR_HISTORY_DIR

    # -- 主流程 -----------------------------------------------------------
    def run(self, task: TaskRecord, control: TaskControl) -> None:
        settings = self._settings_provider()
        asr = settings.asr
        api_key = self._credentials.resolve(
            asr.credential_ref(), asr.credential.source, asr.credential.env_var
        )
        if not api_key:
            raise AsrError(self._missing_key_message(settings))

        client = self._make_client(api_key, settings)
        parameters = build_asr_parameters(settings)
        run = self.db.start_run(
            task_id=task.id,
            provider=asr.provider,
            model=asr.model,
            params_json=json.dumps(parameters, ensure_ascii=False),
            input_path=task.source_path,
            input_fingerprint=task.fingerprint,
        )
        try:
            self._execute(task, control, client, run, settings, parameters)
        except TaskCancelled:
            self._close_run(run.id, TaskStatus.FAILED, "用户取消")
            raise
        except AsrCancelled:
            self._close_run(run.id, TaskStatus.FAILED, "用户取消")
            raise TaskCancelled() from None
        except Exception as exc:
            message = self._redact(settings, str(exc)) or exc.__class__.__name__
            self._close_run(run.id, TaskStatus.FAILED, message)
            raise
        finally:
            client.close()

    def _execute(
        self,
        task: TaskRecord,
        control: TaskControl,
        client: DashScopeAsrClient,
        run: RunRecord,
        settings: AppSettings,
        parameters: dict[str, Any],
    ) -> None:
        source = Path(task.source_path)
        if not source.is_file():
            raise AsrError(f"原始音频文件不存在：{source}")
        control.raise_if_cancelled()

        cloud_task_id = (task.cloud_task_id or "").strip()
        if cloud_task_id:
            control.update(
                status=TaskStatus.SUBMITTED,
                stage="恢复云端任务查询",
                progress=0.3,
            )
            control.event("应用重启后恢复云端任务查询，不重复提交", run_id=run.id)
        else:
            control.update(status=TaskStatus.UPLOADING, stage="上传音频到百炼临时存储", progress=0.05)
            file_url = client.upload_audio(
                source, on_stage=lambda stage: control.update(stage=stage, progress=0.12)
            )
            control.raise_if_cancelled()

            control.update(stage="提交转写任务", progress=0.2)
            cloud_task_id = client.submit(file_url, parameters=parameters)
            self.db.update_task(task.id, cloud_task_id=cloud_task_id)
            self.db.update_run(run.id, cloud_task_id=cloud_task_id)
            self._write_history(
                task.id,
                run,
                "request.json",
                {
                    "model": settings.asr.model,
                    "provider": settings.asr.provider,
                    "file": str(source),
                    "file_size": task.file_size,
                    "file_url": file_url,
                    "task_id": cloud_task_id,
                    "parameters": parameters,
                    "submitted_at": utc_now(),
                },
            )
            control.update(status=TaskStatus.SUBMITTED, stage="已提交，等待云端处理", progress=0.28)
            control.event(f"云端任务已提交：{cloud_task_id}", run_id=run.id)

        progress = 0.3

        def on_status(state: asr_provider.AsrTaskState) -> None:
            nonlocal progress
            progress = min(0.9, progress + 0.03)
            label = {
                asr_provider.STATUS_PENDING: "云端排队中",
                asr_provider.STATUS_RUNNING: "云端转写中",
            }.get(state.status, f"云端状态：{state.status}")
            control.update(status=TaskStatus.RUNNING, stage=label, progress=progress)

        try:
            state = client.wait(
                cloud_task_id,
                should_cancel=lambda: control.cancel_requested,
                on_status=on_status,
            )
        except AsrCancelled:
            cancelled = client.cancel(cloud_task_id)
            if cancelled:
                control.event("已请求取消云端转写任务（云端排队任务已取消）", level="warning", run_id=run.id)
            else:
                control.event(
                    "云端任务无法取消，可能仍在处理并产生费用", level="warning", run_id=run.id
                )
            raise TaskCancelled() from None

        control.update(status=TaskStatus.RUNNING, stage="下载转写结果", progress=0.94)
        payload = client.download_transcript(state.transcription_url)
        text = asr_provider.extract_text(payload).strip()
        self._write_history(task.id, run, "result.json", payload)

        if not text:
            raise AsrError("云端返回的转写结果为空，请检查音频内容或稍后重试。")

        output = files.asr_output_path(settings.asr_output_path(), source)
        files.write_text_file(output, text + "\n")

        usage = {"seconds": state.usage_seconds} if state.usage_seconds is not None else {}
        self.db.update_run(
            run.id,
            status=TaskStatus.COMPLETED.value,
            output_path=str(output),
            usage_json=json.dumps(usage, ensure_ascii=False) if usage else "",
            finished_at=utc_now(),
        )
        control.update(
            status=TaskStatus.COMPLETED,
            stage="已完成",
            progress=1.0,
            output_path=str(output),
            error=None,
            finished_at=utc_now(),
        )
        control.event(f"转写完成，已保存 {output.name}", run_id=run.id)
        log.info("ASR 完成 task=%s output=%s", task.id, output)

        if self._enqueue_correction is not None:
            try:
                correction_task = self._enqueue_correction(output)
                if correction_task is not None:
                    control.event("已自动加入校正队列（尚未开始）", run_id=run.id)
            except Exception:  # 自动入队失败不应让转写结果作废
                log.exception("自动加入校正队列失败: %s", output)
                control.event("已生成转写结果，但自动加入校正队列失败", level="warning", run_id=run.id)

    # -- 辅助 -------------------------------------------------------------
    def _make_client(self, api_key: str, settings: AppSettings) -> DashScopeAsrClient:
        if self._client_factory is not None:
            return self._client_factory(api_key, settings)
        return DashScopeAsrClient(
            api_key,
            base_url=settings.asr.resolved_base_url(),
            poll_interval=self._poll_interval,
        )

    def _missing_key_message(self, settings: AppSettings) -> str:
        asr = settings.asr
        if asr.credential.source == "env":
            name = asr.credential.env_var or "环境变量"
            return (
                f"环境变量 {name} 未设置或为空。请在设置中填写 DashScope API Key 或修改环境变量名。"
                "若刚刚在 Windows 系统设置中添加变量，请重启应用（必要时重启 Explorer）后再试。"
            )
        return (
            "未配置 DashScope API Key。请在「设置 → ASR」中填写并保存，"
            "或把凭据来源切换为环境变量。"
        )

    def _redact(self, settings: AppSettings, text: str) -> str:
        secrets = self._credentials.collect_secrets(settings.credential_refs())
        return redact(text, secrets)

    def _close_run(self, run_id: str, status: TaskStatus, error: str = "") -> None:
        fields: dict[str, object] = {"status": status.value, "finished_at": utc_now()}
        if error:
            fields["error"] = error
        self.db.update_run(run_id, **fields)

    def _write_history(self, task_id: str, run: RunRecord, name: str, payload: dict) -> None:
        directory = self._history_dir / task_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{run.run_number:03d}_{name}"
        try:
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("写入 ASR 历史记录失败 %s: %s", target, exc)
