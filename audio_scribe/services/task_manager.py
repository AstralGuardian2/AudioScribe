"""任务调度：两个独立队列、并发限制、取消、重试、重新执行与启动恢复。

GUI 只调用本类的方法；具体如何调用云端 API 由注入的 runner 负责。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from ..credentials import redact
from ..database import Database
from ..logging_setup import get_logger
from ..models import TaskKind, TaskRecord, TaskStatus, utc_now
from ..providers.catalog import ASR_MODEL_ID
from ..settings import AppSettings
from .files import (
    ValidationError,
    sha256_file,
    validate_audio_file,
    validate_markdown_file,
)

log = get_logger("task_manager")

MAX_PARALLEL_WORKERS = 16  # 两个队列各自最多 8 并发


class TaskCancelled(Exception):
    """用户主动取消，runner 应尽快停止并保留已有结果。"""


class TaskListener(Protocol):
    def on_tasks_changed(self) -> None: ...

    def on_notification(self, message: str, level: str = "info") -> None: ...


class TaskRunner(Protocol):
    def run(self, task: TaskRecord, control: "TaskControl") -> None: ...


@dataclass
class DuplicateCandidate:
    """同一路径的历史任务已开始过，需要用户确认是否继续添加。"""

    path: Path
    existing: TaskRecord


@dataclass
class AddResult:
    added: list[TaskRecord] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    needs_confirmation: list[DuplicateCandidate] = field(default_factory=list)


class TaskControl:
    """交给 runner 的控制对象：写状态、发事件、检查取消。"""

    def __init__(
        self,
        *,
        task_id: str,
        db: Database,
        cancel_event: threading.Event,
        notify: Callable[[], None],
        remove_requested: threading.Event,
    ) -> None:
        self.task_id = task_id
        self._db = db
        self._cancel_event = cancel_event
        self._notify = notify
        self._remove_requested = remove_requested

    def update(
        self,
        *,
        status: TaskStatus | None = None,
        stage: str | None = None,
        progress: float | None = None,
        **fields,
    ) -> None:
        changes: dict[str, object] = dict(fields)
        if status is not None:
            changes["status"] = status.value
        if stage is not None:
            changes["stage"] = stage
        if progress is not None:
            changes["progress"] = max(0.0, min(1.0, progress))
        self._db.update_task(self.task_id, **changes)
        self._notify()

    def event(self, message: str, *, level: str = "info", run_id: str | None = None) -> None:
        self._db.add_event(self.task_id, message, level=level, run_id=run_id)

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_event.is_set()

    @property
    def removed(self) -> bool:
        return self._remove_requested.is_set()

    def raise_if_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise TaskCancelled()


class TaskManager:
    def __init__(
        self,
        db: Database,
        *,
        settings_provider: Callable[[], AppSettings],
        asr_runner: TaskRunner,
        correction_runner: TaskRunner,
        listener: TaskListener | None = None,
        secret_collector: Callable[[], list[str]] | None = None,
        poll_interval: float = 0.3,
    ) -> None:
        self.db = db
        self._settings_provider = settings_provider
        self._runners: dict[TaskKind, TaskRunner] = {
            TaskKind.ASR: asr_runner,
            TaskKind.CORRECTION: correction_runner,
        }
        self._listener = listener
        self._secret_collector = secret_collector
        self._poll_interval = poll_interval

        self._executor: ThreadPoolExecutor | None = None
        self._scheduler: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._add_lock = threading.Lock()
        self._running: dict[str, TaskKind] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._remove_flags: dict[str, threading.Event] = {}

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> None:
        if self._executor is not None:
            return
        self._stop.clear()
        self._executor = ThreadPoolExecutor(
            max_workers=MAX_PARALLEL_WORKERS, thread_name_prefix="task-worker"
        )
        self._scheduler = threading.Thread(
            target=self._scheduler_loop, name="task-scheduler", daemon=True
        )
        self._scheduler.start()
        log.info("任务调度已启动")
        self._notify()

    def shutdown(self, wait: bool = False) -> None:
        self._stop.set()
        if self._scheduler is not None:
            self._scheduler.join(timeout=2)
            self._scheduler = None
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
        executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)
        log.info("任务调度已停止")

    # -- 查询 -------------------------------------------------------------
    def settings(self) -> AppSettings:
        return self._settings_provider()

    def concurrency_limit(self, kind: TaskKind) -> int:
        settings = self._settings_provider()
        return (
            settings.asr.max_concurrency
            if kind is TaskKind.ASR
            else settings.llm.max_concurrency
        )

    def running_count(self, kind: TaskKind) -> int:
        with self._lock:
            return sum(1 for task_kind in self._running.values() if task_kind is kind)

    # -- 添加任务 ---------------------------------------------------------
    @staticmethod
    def _duplicate_state(task: TaskRecord) -> str:
        if task.attempts > 0 or task.status not in (TaskStatus.PENDING, TaskStatus.REMOVED):
            return "started"
        return "not_started"

    def add_asr_tasks(self, paths: list[Path], *, confirm_started: bool = False) -> AddResult:
        result = AddResult()
        for raw_path in paths:
            try:
                path = validate_audio_file(raw_path)
                fingerprint = sha256_file(path)
                with self._add_lock:
                    duplicates = self.db.find_same_path(TaskKind.ASR, str(path))
                    blocking = [
                        task for task in duplicates if self._duplicate_state(task) == "not_started"
                    ]
                    if blocking:
                        result.skipped.append(
                            (path, f"已存在未开始的同名任务（{blocking[0].status.label}），不能重复添加")
                        )
                        continue
                    if duplicates and not confirm_started:
                        result.needs_confirmation.append(
                            DuplicateCandidate(path=path, existing=duplicates[0])
                        )
                        continue
                    task = self.db.create_task(
                        kind=TaskKind.ASR,
                        source_path=str(path),
                        file_name=path.name,
                        fingerprint=fingerprint,
                        file_size=path.stat().st_size,
                        model=ASR_MODEL_ID,
                    )
                self.db.add_event(task.id, "添加音频任务")
                result.added.append(task)
            except ValidationError as exc:
                result.skipped.append((Path(raw_path), str(exc)))
            except OSError as exc:
                result.skipped.append((Path(raw_path), f"读取文件失败：{exc}"))
        self._notify()
        return result

    def add_correction_tasks(
        self,
        paths: list[Path],
        *,
        model: str | None = None,
        provider: str | None = None,
        quiet: bool = False,
        confirm_started: bool = False,
    ) -> AddResult:
        result = AddResult()
        for raw_path in paths:
            try:
                path = validate_markdown_file(raw_path)
                fingerprint = sha256_file(path)
                with self._add_lock:
                    duplicates = self.db.find_same_path(TaskKind.CORRECTION, str(path))
                    blocking = [
                        task for task in duplicates if self._duplicate_state(task) == "not_started"
                    ]
                    if blocking:
                        result.skipped.append(
                            (path, f"已存在未开始的同名任务（{blocking[0].status.label}），不能重复添加")
                        )
                        continue
                    if duplicates and not confirm_started:
                        result.needs_confirmation.append(
                            DuplicateCandidate(path=path, existing=duplicates[0])
                        )
                        continue
                    task = self.db.create_task(
                        kind=TaskKind.CORRECTION,
                        source_path=str(path),
                        file_name=path.name,
                        fingerprint=fingerprint,
                        file_size=path.stat().st_size,
                        model=model,
                        provider=provider,
                    )
                self.db.add_event(task.id, "添加校正任务")
                result.added.append(task)
            except ValidationError as exc:
                result.skipped.append((Path(raw_path), str(exc)))
            except OSError as exc:
                result.skipped.append((Path(raw_path), f"读取文件失败：{exc}"))
        if not quiet:
            self._notify()
        return result

    def enqueue_transcription_result(self, markdown_path: Path) -> TaskRecord | None:
        """ASR 完成后把生成的 Markdown 自动加入校正队列，但不自动开始。"""
        profile = self._settings_provider().active_profile()
        result = self.add_correction_tasks(
            [markdown_path],
            model=profile.model,
            provider=profile.provider,
            quiet=True,
        )
        if result.added:
            self.db.add_event(result.added[0].id, "由转写完成自动加入校正队列", level="info")
            self._notify()
            return result.added[0]
        return None

    # -- 启动 / 取消 / 重试 / 重跑 ---------------------------------------
    def request_start(
        self,
        task_ids: list[str],
        *,
        model: str | None = None,
        provider: str | None = None,
    ) -> int:
        queued = 0
        for task_id in task_ids:
            task = self.db.get_task(task_id)
            if task is None or task.status is not TaskStatus.PENDING:
                continue
            fields: dict[str, object] = {"queued": 1}
            if task.kind is TaskKind.CORRECTION and model:
                fields["model"] = model
                fields["provider"] = provider
            if task.kind is TaskKind.ASR and task.cloud_task_id:
                fields["stage"] = "等待恢复云端任务查询"
            self.db.update_task(task_id, **fields)
            queued += 1
        if queued:
            self._notify()
        return queued

    def start_all_pending(
        self,
        kind: TaskKind,
        *,
        model: str | None = None,
        provider: str | None = None,
    ) -> int:
        pending = [
            task for task in self.db.list_tasks(kind) if task.status is TaskStatus.PENDING
        ]
        return self.request_start(
            [task.id for task in pending], model=model, provider=provider
        )

    def retry_failed(self, task_id: str) -> None:
        """重试失败任务；ASR 已有云端 task_id 时优先恢复查询。"""
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("任务不存在")
        if task.status is not TaskStatus.FAILED:
            raise ValueError("只有失败的任务可以重试")
        resume_cloud = task.kind is TaskKind.ASR and bool(task.cloud_task_id)
        stage = "等待恢复云端任务查询" if resume_cloud else "等待重新执行"
        self.db.update_task(
            task_id,
            status=TaskStatus.PENDING.value,
            stage=stage,
            progress=0.0,
            error=None,
            queued=1,
            finished_at=None,
        )
        note = "重试失败任务：恢复云端查询（不重复提交）" if resume_cloud else "重试失败任务"
        self.db.add_event(task_id, note)
        self._notify()

    def rerun_task(
        self,
        task_id: str,
        *,
        model: str | None = None,
        provider: str | None = None,
    ) -> None:
        """重新执行：强制发起一次全新请求（ASR 重新提交、LLM 重新调用）。"""
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError("任务不存在")
        if task.status is TaskStatus.REMOVED:
            raise ValueError("已移除的任务不能重新执行")
        if task.status in (TaskStatus.UPLOADING, TaskStatus.SUBMITTED, TaskStatus.RUNNING):
            raise ValueError("任务正在执行，不能重新执行")
        fields: dict[str, object] = {
            "status": TaskStatus.PENDING.value,
            "stage": "等待重新执行",
            "progress": 0.0,
            "error": None,
            "queued": 1,
            "cloud_task_id": None,
            "finished_at": None,
        }
        if task.kind is TaskKind.CORRECTION and model:
            fields["model"] = model
            fields["provider"] = provider
        self.db.update_task(task_id, **fields)
        self.db.add_event(task_id, "重新执行任务（将发起全新请求）")
        self._notify()

    def remove_task(self, task_id: str) -> bool:
        """删除任务：保留任务与执行记录，只把状态标记为已移除。

        正在执行的任务只发送取消信号，由工作线程在安全点结束；调用方负责二次确认。
        返回 True 表示立即移除，False 表示已请求取消、稍后移除。
        """
        task = self.db.get_task(task_id)
        if task is None:
            return False
        with self._lock:
            running = task_id in self._running
            if running:
                self._remove_flags.setdefault(task_id, threading.Event()).set()
                self._cancel_events.setdefault(task_id, threading.Event()).set()
        if running:
            self.db.update_task(task_id, stage="正在取消…")
            self.db.add_event(task_id, "用户请求移除正在执行的任务", level="warning")
            self._notify()
            return False
        self.db.mark_removed(task_id, stage="已移除")
        self.db.update_task(task_id, queued=0)
        self.db.add_event(task_id, "移除任务（保留执行记录与原始文件）", level="warning")
        self._notify()
        return True

    # -- 调度 -------------------------------------------------------------
    def _scheduler_loop(self) -> None:
        while not self._stop.wait(self._poll_interval):
            try:
                for kind in (TaskKind.ASR, TaskKind.CORRECTION):
                    self._dispatch(kind)
            except Exception:  # 调度线程不能因单次异常退出
                log.exception("任务调度循环出现异常")

    def _dispatch(self, kind: TaskKind) -> None:
        limit = self.concurrency_limit(kind)
        with self._lock:
            running = self.running_count(kind)
        while running < limit:
            task = self._next_queued(kind)
            if task is None:
                return
            with self._lock:
                if task.id in self._running:
                    return
                cancel_event = threading.Event()
                remove_flag = threading.Event()
                self._running[task.id] = kind
                self._cancel_events[task.id] = cancel_event
                self._remove_flags[task.id] = remove_flag
            executor = self._executor
            if executor is None:
                with self._lock:
                    self._running.pop(task.id, None)
                return
            executor.submit(self._execute, task.id, kind, cancel_event, remove_flag)
            running += 1

    def _next_queued(self, kind: TaskKind) -> TaskRecord | None:
        with self._lock:
            running_ids = set(self._running)
        for task in self.db.list_tasks(kind):
            if task.status is not TaskStatus.PENDING or not task.queued:
                continue
            if task.id in running_ids:
                continue
            return task
        return None

    def _execute(
        self,
        task_id: str,
        kind: TaskKind,
        cancel_event: threading.Event,
        remove_flag: threading.Event,
    ) -> None:
        task = self.db.get_task(task_id)
        runner = self._runners[kind]
        try:
            if task is None:
                return
            self.db.update_task(
                task_id,
                status=TaskStatus.RUNNING.value,
                stage="开始执行",
                progress=0.0,
                queued=0,
                error=None,
                attempts=task.attempts + 1,
                started_at=utc_now(),
                finished_at=None,
            )
            task = self.db.get_task(task_id)
            assert task is not None
            control = TaskControl(
                task_id=task_id,
                db=self.db,
                cancel_event=cancel_event,
                notify=self._notify,
                remove_requested=remove_flag,
            )
            self.db.add_event(task_id, f"开始执行（第 {task.attempts} 次）", run_id=None)
            self._notify()
            runner.run(task, control)
        except TaskCancelled:
            self._finish_cancelled(task_id, removed=remove_flag.is_set())
        except Exception as exc:  # noqa: BLE001 - 任务失败必须记录而不是崩溃
            log.exception("任务执行失败: %s", task_id)
            secrets = self._secret_collector() if self._secret_collector else []
            message = redact(str(exc), secrets) or exc.__class__.__name__
            self.db.add_event(task_id, f"任务失败：{message}", level="error")
            self.db.update_task(
                task_id,
                status=TaskStatus.FAILED.value,
                stage="失败",
                error=message,
                queued=0,
                finished_at=utc_now(),
            )
            self._unfinished_run(task_id, message)
        finally:
            with self._lock:
                self._running.pop(task_id, None)
                self._cancel_events.pop(task_id, None)
                self._remove_flags.pop(task_id, None)
            self._notify()

    def _finish_cancelled(self, task_id: str, *, removed: bool) -> None:
        if removed:
            self.db.update_task(
                task_id,
                status=TaskStatus.REMOVED.value,
                stage="已移除",
                queued=0,
                finished_at=utc_now(),
            )
            message = "任务已取消并移除"
        else:
            self.db.update_task(
                task_id,
                status=TaskStatus.FAILED.value,
                stage="已取消",
                error="任务已取消",
                queued=0,
                finished_at=utc_now(),
            )
            message = "任务已取消"
        self.db.add_event(task_id, message, level="warning")
        self._unfinished_run(task_id, message)

    def _unfinished_run(self, task_id: str, message: str) -> None:
        run = self.db.latest_run(task_id)
        if run is not None and run.status == TaskStatus.RUNNING.value:
            self.db.update_run(
                run.id,
                status=TaskStatus.FAILED.value,
                error=message,
                finished_at=utc_now(),
            )

    # -- 通知 -------------------------------------------------------------
    def _notify(self) -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            listener.on_tasks_changed()
        except Exception:  # GUI 已关闭时忽略
            log.debug("通知界面失败", exc_info=True)

    def notify_message(self, message: str, level: str = "info") -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            listener.on_notification(message, level)
        except Exception:
            log.debug("通知界面失败", exc_info=True)
