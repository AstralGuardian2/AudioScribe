"""SQLite 任务、执行记录、恢复与重命名批次测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus


def test_create_and_get_task(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path="E:/audio/a.mp3",
        file_name="a.mp3",
        fingerprint="fp1",
        file_size=100,
    )
    assert task.status is TaskStatus.PENDING
    assert task.queued is False
    fetched = db.get_task(task.id)
    assert fetched is not None and fetched.file_name == "a.mp3"
    assert db.list_tasks(TaskKind.ASR)[0].id == task.id


def test_update_task_and_status_labels(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.CORRECTION,
        source_path="E:/md/a_stt_raw.md",
        file_name="a_stt_raw.md",
        fingerprint="fp",
        file_size=10,
    )
    db.update_task(task.id, status=TaskStatus.RUNNING.value, progress=0.5, stage="处理中")
    updated = db.get_task(task.id)
    assert updated is not None
    assert updated.status is TaskStatus.RUNNING
    assert updated.status.label == "处理中"
    assert updated.progress == 0.5


def test_same_path_lookup_is_case_insensitive(db: Database) -> None:
    db.create_task(
        kind=TaskKind.ASR,
        source_path="E:/audio/a.mp3",
        file_name="a.mp3",
        fingerprint="fp1",
        file_size=100,
    )
    assert db.find_same_path(TaskKind.ASR, "E:/AUDIO/A.MP3")
    assert db.find_same_path(TaskKind.ASR, "E:/audio/other.mp3") == []
    removed = db.find_same_path(TaskKind.ASR, "E:/audio/a.mp3")[0]
    db.mark_removed(removed.id)
    assert db.find_same_path(TaskKind.ASR, "E:/audio/a.mp3") == []


def test_runs_store_params_and_are_append_only(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.CORRECTION,
        source_path="E:/md/a.md",
        file_name="a.md",
        fingerprint="fp",
        file_size=10,
    )
    first = db.start_run(
        task_id=task.id,
        provider="gemini",
        model="gemini-3.8-flash",
        prompt="p1",
        params_json=json.dumps({"temperature": 0.3}),
    )
    db.update_run(first.id, status="completed", output_path="out.md")
    second = db.start_run(task_id=task.id, provider="gemini", model="gemini-3.8-flash", prompt="p2")
    runs = db.list_runs(task.id)
    assert [run.run_number for run in runs] == [1, 2]
    assert json.loads(runs[0].params_json)["temperature"] == 0.3
    assert runs[0].output_path == "out.md"
    assert db.latest_run(task.id).id == second.id


def test_events_are_ordered_and_limited(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path="E:/audio/a.mp3",
        file_name="a.mp3",
        fingerprint="fp",
        file_size=10,
    )
    for index in range(5):
        db.add_event(task.id, f"event-{index}")
    events = db.list_events(task.id)
    assert [event.message for event in events] == [f"event-{index}" for index in range(5)]
    assert len(db.list_events(task.id, limit=2)) == 2


def test_reset_interrupted(db: Database) -> None:
    submitted = db.create_task(
        kind=TaskKind.ASR, source_path="E:/a/1.mp3", file_name="1.mp3", fingerprint="f1", file_size=1
    )
    db.update_task(submitted.id, status=TaskStatus.SUBMITTED.value, cloud_task_id="cloud-1")
    unknown = db.create_task(
        kind=TaskKind.ASR, source_path="E:/a/2.mp3", file_name="2.mp3", fingerprint="f2", file_size=1
    )
    db.update_task(unknown.id, status=TaskStatus.UPLOADING.value)
    correction = db.create_task(
        kind=TaskKind.CORRECTION, source_path="E:/a/3.md", file_name="3.md", fingerprint="f3", file_size=1
    )
    db.update_task(correction.id, status=TaskStatus.RUNNING.value)

    resumed, failed_asr, failed_correction = db.reset_interrupted()
    assert (resumed, failed_asr, failed_correction) == (1, 1, 1)

    resumed_task = db.get_task(submitted.id)
    assert resumed_task is not None
    assert resumed_task.status is TaskStatus.PENDING
    assert resumed_task.queued is True
    assert resumed_task.cloud_task_id == "cloud-1"

    unknown_task = db.get_task(unknown.id)
    assert unknown_task is not None
    assert unknown_task.status is TaskStatus.FAILED
    assert unknown_task.queued is False
    assert "手动重试" in (unknown_task.error or "")

    correction_task = db.get_task(correction.id)
    assert correction_task is not None
    assert correction_task.status is TaskStatus.FAILED
    assert "部分输出" in (correction_task.error or "")


def test_reset_interrupted_closes_open_runs(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.CORRECTION, source_path="E:/a/3.md", file_name="3.md", fingerprint="f3", file_size=1
    )
    db.update_task(task.id, status=TaskStatus.RUNNING.value)
    run = db.start_run(task_id=task.id, provider="gemini", model="m")
    db.reset_interrupted()
    reloaded = db.list_runs(task.id)[0]
    assert reloaded.id == run.id
    assert reloaded.status == TaskStatus.FAILED.value
    assert reloaded.finished_at


def test_count_by_status_excludes_removed(db: Database) -> None:
    for index in range(3):
        task = db.create_task(
            kind=TaskKind.ASR,
            source_path=f"E:/a/{index}.mp3",
            file_name=f"{index}.mp3",
            fingerprint=f"f{index}",
            file_size=1,
        )
        if index == 0:
            db.mark_removed(task.id)
    counts = db.count_by_status(TaskKind.ASR)
    assert counts[TaskStatus.PENDING] == 2
    assert TaskStatus.REMOVED not in counts


def test_sync_paths_after_rename(db: Database) -> None:
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path="E:/a/old.mp3",
        file_name="old.mp3",
        fingerprint="f",
        file_size=1,
    )
    db.update_task(task.id, output_path="E:/out/old_stt_raw.md")
    run = db.start_run(task_id=task.id, input_path="E:/a/old.mp3")
    db.update_run(run.id, output_path="E:/out/old_stt_raw.md")
    db.sync_paths_after_rename(
        {"E:/a/old.mp3": "E:/a/new.mp3", "E:/out/old_stt_raw.md": "E:/out/new_stt_raw.md"}
    )
    updated = db.get_task(task.id)
    assert updated is not None
    assert updated.source_path == "E:/a/new.mp3"
    assert updated.file_name == "new.mp3"
    assert updated.output_path == "E:/out/new_stt_raw.md"
    run = db.list_runs(task.id)[0]
    assert run.input_path == "E:/a/new.mp3"
    assert run.output_path == "E:/out/new_stt_raw.md"


def test_rename_batch_history_and_prune(db: Database) -> None:
    first = db.add_rename_batch(label="a", entries_json="[]")
    second = db.add_rename_batch(label="b", entries_json="[]")
    assert db.latest_rename_batch("active")["id"] == second
    db.set_rename_batch_state(second, "undone")
    assert db.latest_rename_batch("active")["id"] == first
    assert db.latest_rename_batch("undone")["id"] == second
    # 新批次会清空重做栈
    db.add_rename_batch(label="c", entries_json="[]")
    assert db.latest_rename_batch("undone") is None

    for index in range(5):
        db.add_rename_batch(label=f"batch-{index}", entries_json="[]")
    db.prune_rename_batches(2)
    assert len(db.list_rename_batches()) <= 2


def test_old_schema_is_backed_up_and_rebuilt(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY)")
    conn.execute("PRAGMA user_version=1")
    conn.commit()
    conn.close()

    database = Database(db_path)
    try:
        assert database.list_tasks(TaskKind.ASR) == []
    finally:
        database.close()
    backups = list(tmp_path.glob("app.db.v1.bak*"))
    assert backups


def test_database_can_be_recreated_after_cache_deleted(tmp_path: Path) -> None:
    db_path = tmp_path / "cache" / "app.db"
    first = Database(db_path)
    first.create_task(
        kind=TaskKind.ASR, source_path="E:/a.mp3", file_name="a.mp3", fingerprint="f", file_size=1
    )
    first.close()
    assert db_path.exists()

    db_path.unlink()
    second = Database(db_path)
    assert second.list_tasks(TaskKind.ASR) == []
    second.close()
