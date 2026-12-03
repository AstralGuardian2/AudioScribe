"""任务队列、并发限制、去重、取消、重试与重新执行测试。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from conftest import wait_until

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus
from audio_scribe.services.task_manager import TaskCancelled, TaskManager
from audio_scribe.settings import AppSettings


class RecordingRunner:
    """记录并发数；可选失败、等待取消。"""

    def __init__(self, *, duration: float = 0.05) -> None:
        self.duration = duration
        self.fail = False
        self.wait_for_cancel = False
        self.active = 0
        self.max_active = 0
        self.executed: list[str] = []
        self._lock = threading.Lock()

    def run(self, task, control) -> None:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.executed.append(task.id)
            if self.wait_for_cancel:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if control.cancel_requested:
                        raise TaskCancelled()
                    time.sleep(0.01)
                raise AssertionError("未收到取消信号")
            time.sleep(self.duration)
            if self.fail:
                raise RuntimeError("模拟失败")
            control.update(status=TaskStatus.COMPLETED, stage="已完成", progress=1.0)
        finally:
            with self._lock:
                self.active -= 1


@pytest.fixture()
def runners() -> tuple[RecordingRunner, RecordingRunner]:
    return RecordingRunner(), RecordingRunner()


@pytest.fixture()
def manager(db: Database, settings: AppSettings, runners) -> TaskManager:
    asr_runner, correction_runner = runners
    instance = TaskManager(
        db,
        settings_provider=lambda: settings,
        asr_runner=asr_runner,
        correction_runner=correction_runner,
        poll_interval=0.01,
    )
    instance.start()
    yield instance
    instance.shutdown(wait=True)


def make_audio_files(tmp_path: Path, count: int) -> list[Path]:
    folder = tmp_path / "audio"
    folder.mkdir(exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"lecture_{index}.mp3"
        path.write_bytes(b"ID3" + bytes([index]) * 64)
        paths.append(path)
    return paths


def test_same_path_pending_task_blocks_duplicate(manager: TaskManager, tmp_path: Path) -> None:
    path = make_audio_files(tmp_path, 1)[0]
    first = manager.add_asr_tasks([path])
    assert len(first.added) == 1
    second = manager.add_asr_tasks([path])
    assert second.added == []
    assert len(second.skipped) == 1
    assert "未开始的同名任务" in second.skipped[0][1]


def test_started_task_requires_confirmation(manager: TaskManager, db: Database, tmp_path: Path) -> None:
    path = make_audio_files(tmp_path, 1)[0]
    task = manager.add_asr_tasks([path]).added[0]
    db.update_task(task.id, attempts=1)
    result = manager.add_asr_tasks([path])
    assert result.added == []
    assert len(result.needs_confirmation) == 1
    assert result.needs_confirmation[0].existing.id == task.id

    confirmed = manager.add_asr_tasks([path], confirm_started=True)
    assert len(confirmed.added) == 1
    assert len(db.find_same_path(TaskKind.ASR, str(path.resolve()))) == 2


def test_same_filename_different_paths_allowed(manager: TaskManager, tmp_path: Path) -> None:
    folder_a = tmp_path / "a"
    folder_b = tmp_path / "b"
    folder_a.mkdir()
    folder_b.mkdir()
    first = folder_a / "lecture.mp3"
    second = folder_b / "lecture.mp3"
    first.write_bytes(b"ID3-a")
    second.write_bytes(b"ID3-b")
    result = manager.add_asr_tasks([first, second])
    assert len(result.added) == 2


def test_content_change_does_not_bypass_confirmation(manager: TaskManager, db: Database,
                                                      tmp_path: Path) -> None:
    path = make_audio_files(tmp_path, 1)[0]
    task = manager.add_asr_tasks([path]).added[0]
    db.update_task(task.id, attempts=1)
    path.write_bytes(b"ID3-changed")
    result = manager.add_asr_tasks([path])
    assert result.added == []
    assert len(result.needs_confirmation) == 1


def test_invalid_file_is_reported(manager: TaskManager, tmp_path: Path) -> None:
    text_file = tmp_path / "notes.txt"
    text_file.write_text("hello", encoding="utf-8")
    result = manager.add_asr_tasks([text_file])
    assert result.added == []
    assert "不支持的音频格式" in result.skipped[0][1]


def test_concurrency_limit(manager: TaskManager, db: Database, settings: AppSettings,
                           runners, tmp_path: Path) -> None:
    asr_runner, _ = runners
    asr_runner.duration = 0.08
    settings.asr.max_concurrency = 2
    tasks = manager.add_asr_tasks(make_audio_files(tmp_path, 5)).added
    manager.start_all_pending(TaskKind.ASR)
    wait_until(lambda: all(db.get_task(task.id).status is TaskStatus.COMPLETED for task in tasks))
    assert len(asr_runner.executed) == 5
    assert asr_runner.max_active <= 2


def test_failure_and_retry(manager: TaskManager, db: Database, runners, tmp_path: Path) -> None:
    asr_runner, _ = runners
    asr_runner.fail = True
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    manager.request_start([task.id])
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.FAILED)
    failed = db.get_task(task.id)
    assert failed is not None and "模拟失败" in (failed.error or "")

    asr_runner.fail = False
    manager.retry_failed(task.id)
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.COMPLETED)
    assert db.get_task(task.id).attempts == 2


def test_retry_rejects_pending_task(manager: TaskManager, tmp_path: Path) -> None:
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    with pytest.raises(ValueError):
        manager.retry_failed(task.id)


def test_retry_failed_asr_with_cloud_id_resumes(db: Database, settings: AppSettings,
                                                runners, tmp_path: Path) -> None:
    asr_runner, correction_runner = runners
    manager = TaskManager(
        db,
        settings_provider=lambda: settings,
        asr_runner=asr_runner,
        correction_runner=correction_runner,
        poll_interval=0.01,
    )
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    db.update_task(
        task.id,
        status=TaskStatus.FAILED.value,
        cloud_task_id="cloud-keep",
        error="云端查询中断",
    )
    manager.retry_failed(task.id)
    record = db.get_task(task.id)
    assert record is not None
    assert record.status is TaskStatus.PENDING
    assert record.queued is True
    assert record.cloud_task_id == "cloud-keep"
    assert "恢复云端任务查询" in (record.stage or "")


def test_rerun_completed_task(manager: TaskManager, db: Database, runners, tmp_path: Path) -> None:
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    manager.request_start([task.id])
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.COMPLETED)
    manager.rerun_task(task.id)
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.COMPLETED)
    assert db.get_task(task.id).attempts == 2


def test_rerun_rejects_running_task(manager: TaskManager, db: Database, runners,
                                    tmp_path: Path) -> None:
    asr_runner, _ = runners
    asr_runner.wait_for_cancel = True
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    manager.request_start([task.id])
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.RUNNING)
    with pytest.raises(ValueError):
        manager.rerun_task(task.id)
    manager.remove_task(task.id)
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.REMOVED)


def test_remove_pending_task_immediately(manager: TaskManager, db: Database, tmp_path: Path) -> None:
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    assert manager.remove_task(task.id) is True
    removed = db.get_task(task.id)
    assert removed is not None and removed.status is TaskStatus.REMOVED
    assert task.id not in [item.id for item in db.list_tasks(TaskKind.ASR)]


def test_remove_running_task_requests_cancel(manager: TaskManager, db: Database,
                                             runners, tmp_path: Path) -> None:
    asr_runner, _ = runners
    asr_runner.wait_for_cancel = True
    task = manager.add_asr_tasks(make_audio_files(tmp_path, 1)).added[0]
    manager.request_start([task.id])
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.RUNNING)
    assert manager.remove_task(task.id) is False
    wait_until(lambda: db.get_task(task.id).status is TaskStatus.REMOVED)


def test_automatic_correction_queue_does_not_autostart(manager: TaskManager, db: Database,
                                                       settings: AppSettings, tmp_path: Path) -> None:
    markdown = tmp_path / "lecture_01_stt_raw.md"
    markdown.write_text("正文", encoding="utf-8")
    task = manager.enqueue_transcription_result(markdown)
    assert task is not None
    record = db.get_task(task.id)
    assert record is not None
    assert record.kind is TaskKind.CORRECTION
    assert record.status is TaskStatus.PENDING
    assert record.queued is False
    assert record.model == settings.active_profile().model


def test_start_correction_records_model(manager: TaskManager, db: Database, tmp_path: Path) -> None:
    markdown = tmp_path / "a_stt_raw.md"
    markdown.write_text("正文", encoding="utf-8")
    task = manager.add_correction_tasks([markdown]).added[0]
    manager.request_start([task.id], model="claude-sonnet-5", provider="anthropic")
    record = db.get_task(task.id)
    assert record is not None
    assert record.model == "claude-sonnet-5"
    assert record.provider == "anthropic"
    assert record.queued is True
