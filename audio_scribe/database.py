"""SQLite 持久化：任务、执行记录、事件与重命名批次。

只使用标准库 sqlite3；数据库允许用户随时删除，删除后重新初始化即可，
不影响 result 目录中的正式输出文件。
"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from pathlib import Path

from .logging_setup import get_logger
from .models import RunRecord, TaskEvent, TaskKind, TaskRecord, TaskStatus, utc_now

log = get_logger("database")

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id                 TEXT PRIMARY KEY,
    kind               TEXT NOT NULL CHECK (kind IN ('asr', 'correction')),
    source_path        TEXT NOT NULL,
    file_name          TEXT NOT NULL,
    fingerprint        TEXT NOT NULL,
    file_size          INTEGER NOT NULL,
    status             TEXT NOT NULL,
    stage              TEXT NOT NULL DEFAULT '',
    progress           REAL NOT NULL DEFAULT 0,
    output_path        TEXT,
    model              TEXT,
    provider           TEXT,
    cloud_task_id      TEXT,
    error              TEXT,
    attempts           INTEGER NOT NULL DEFAULT 0,
    queued             INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    started_at         TEXT,
    finished_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_kind_status ON tasks (kind, status, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_path ON tasks (kind, source_path COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS runs (
    id                  TEXT PRIMARY KEY,
    task_id             TEXT NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    run_number          INTEGER NOT NULL,
    status              TEXT NOT NULL,
    provider            TEXT NOT NULL DEFAULT '',
    model               TEXT NOT NULL DEFAULT '',
    prompt              TEXT NOT NULL DEFAULT '',
    params_json         TEXT NOT NULL DEFAULT '',
    input_path          TEXT NOT NULL DEFAULT '',
    input_fingerprint   TEXT NOT NULL DEFAULT '',
    input_snapshot_path TEXT NOT NULL DEFAULT '',
    stream_history_path TEXT NOT NULL DEFAULT '',
    output_path         TEXT NOT NULL DEFAULT '',
    cloud_task_id       TEXT NOT NULL DEFAULT '',
    usage_json          TEXT NOT NULL DEFAULT '',
    error               TEXT NOT NULL DEFAULT '',
    started_at          TEXT NOT NULL,
    finished_at         TEXT,
    UNIQUE (task_id, run_number)
);
CREATE INDEX IF NOT EXISTS idx_runs_task ON runs (task_id, run_number);

CREATE TABLE IF NOT EXISTS task_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    run_id     TEXT,
    level      TEXT NOT NULL DEFAULT 'info',
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events (task_id, id);

CREATE TABLE IF NOT EXISTS rename_batches (
    id               TEXT PRIMARY KEY,
    created_at       TEXT NOT NULL,
    state_changed_at TEXT NOT NULL,
    label            TEXT NOT NULL DEFAULT '',
    state            TEXT NOT NULL DEFAULT 'active',
    entries_json     TEXT NOT NULL
);
"""

_TASK_UPDATE_FIELDS = {
    "status",
    "stage",
    "progress",
    "output_path",
    "model",
    "provider",
    "cloud_task_id",
    "error",
    "attempts",
    "queued",
    "started_at",
    "finished_at",
}

_RUN_UPDATE_FIELDS = {
    "status",
    "provider",
    "model",
    "prompt",
    "params_json",
    "input_path",
    "input_fingerprint",
    "input_snapshot_path",
    "stream_history_path",
    "output_path",
    "cloud_task_id",
    "usage_json",
    "error",
    "finished_at",
}


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


class Database:
    """线程安全的轻量 DAO。GUI 线程与工作线程共用同一连接，所有操作加锁。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = self._connect()
        self._reset_incompatible_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _reset_incompatible_schema(self) -> None:
        """第一版不提供旧数据库迁移；cache 可删除，直接重置即可。"""
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        has_tables = self._conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        if has_tables and version != SCHEMA_VERSION:
            self._conn.close()
            backup = self.path.with_suffix(self.path.suffix + f".v{version}.bak")
            try:
                for suffix in ("", "-wal", "-shm"):
                    source = Path(str(self.path) + suffix)
                    if source.exists():
                        target = Path(str(backup) + suffix)
                        if target.exists():
                            target.unlink()
                        os.replace(source, target)
                log.warning("旧数据库 schema v%s 不兼容，已备份到 %s 并重建", version, backup)
            except OSError as exc:
                log.warning("备份旧数据库失败，将直接重建: %s", exc)
                try:
                    self.path.unlink(missing_ok=True)
                except OSError:
                    pass
            self._conn = self._connect()

        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- 任务 -------------------------------------------------------------
    def create_task(
        self,
        *,
        kind: TaskKind,
        source_path: str,
        file_name: str,
        fingerprint: str,
        file_size: int,
        model: str | None = None,
        provider: str | None = None,
    ) -> TaskRecord:
        now = utc_now()
        task_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO tasks (id, kind, source_path, file_name, fingerprint, file_size,
                                   status, stage, progress, model, provider, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    kind.value,
                    source_path,
                    file_name,
                    fingerprint,
                    file_size,
                    TaskStatus.PENDING.value,
                    "等待执行",
                    0.0,
                    model,
                    provider,
                    now,
                    now,
                ),
            )
        return self.get_task(task_id)

    def update_task(self, task_id: str, **fields) -> None:
        unknown = set(fields) - _TASK_UPDATE_FIELDS
        if unknown:
            raise ValueError(f"不可更新的任务字段: {sorted(unknown)}")
        if not fields:
            return
        fields["updated_at"] = utc_now()
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [task_id]
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", values)

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return TaskRecord.from_row(row) if row else None

    def list_tasks(
        self, kind: TaskKind | None = None, *, include_removed: bool = False
    ) -> list[TaskRecord]:
        clauses, params = [], []
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind.value)
        if not include_removed:
            clauses.append("status <> ?")
            params.append(TaskStatus.REMOVED.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM tasks {where} ORDER BY created_at ASC, rowid ASC", params
            ).fetchall()
        return [TaskRecord.from_row(row) for row in rows]

    def list_tasks_by_status(
        self, kind: TaskKind, statuses: list[TaskStatus]
    ) -> list[TaskRecord]:
        if not statuses:
            return []
        placeholders = ", ".join("?" for _ in statuses)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM tasks WHERE kind = ? AND status IN ({placeholders}) "
                "ORDER BY created_at ASC",
                [kind.value, *[status.value for status in statuses]],
            ).fetchall()
        return [TaskRecord.from_row(row) for row in rows]

    def find_same_path(
        self, kind: TaskKind, source_path: str, *, exclude_task_id: str | None = None
    ) -> list[TaskRecord]:
        """同一类型、同一绝对路径的历史任务（不含已移除）。"""
        target = _norm(source_path)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE kind = ? AND status <> ? AND id <> ? "
                "ORDER BY created_at DESC",
                (kind.value, TaskStatus.REMOVED.value, exclude_task_id or ""),
            ).fetchall()
        return [record for row in rows if (record := TaskRecord.from_row(row)) and _norm(record.source_path) == target]

    def mark_removed(self, task_id: str, *, stage: str = "已移除") -> None:
        self.update_task(
            task_id, status=TaskStatus.REMOVED.value, stage=stage, finished_at=utc_now()
        )

    def sync_paths_after_rename(self, mapping: dict[str, str]) -> None:
        """批量重命名后同步任务与执行记录中的路径。"""
        if not mapping:
            return
        now = utc_now()
        with self._lock, self._conn:
            for old, new in mapping.items():
                self._conn.execute(
                    "UPDATE tasks SET source_path = ?, file_name = ?, updated_at = ? "
                    "WHERE source_path = ? COLLATE NOCASE",
                    (new, Path(new).name, now, old),
                )
                self._conn.execute(
                    "UPDATE tasks SET output_path = ?, updated_at = ? "
                    "WHERE output_path = ? COLLATE NOCASE",
                    (new, now, old),
                )
                self._conn.execute(
                    "UPDATE runs SET input_path = ? WHERE input_path = ? COLLATE NOCASE",
                    (new, old),
                )
                self._conn.execute(
                    "UPDATE runs SET output_path = ? WHERE output_path = ? COLLATE NOCASE",
                    (new, old),
                )

    # -- 执行记录 ---------------------------------------------------------
    def start_run(
        self,
        *,
        task_id: str,
        provider: str = "",
        model: str = "",
        prompt: str = "",
        params_json: str = "",
        input_path: str = "",
        input_fingerprint: str = "",
    ) -> RunRecord:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(run_number), 0) + 1 AS next FROM runs WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            run_number = int(row["next"])
            run_id = uuid.uuid4().hex
            started_at = utc_now()
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs (id, task_id, run_number, status, provider, model, prompt,
                                      params_json, input_path, input_fingerprint, started_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        task_id,
                        run_number,
                        TaskStatus.RUNNING.value,
                        provider,
                        model,
                        prompt,
                        params_json,
                        input_path,
                        input_fingerprint,
                        started_at,
                    ),
                )
        return self.get_run(run_id)

    def update_run(self, run_id: str, **fields) -> None:
        unknown = set(fields) - _RUN_UPDATE_FIELDS
        if unknown:
            raise ValueError(f"不可更新的执行字段: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [run_id]
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE runs SET {assignments} WHERE id = ?", values)

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return RunRecord.from_row(row) if row else None

    def list_runs(self, task_id: str) -> list[RunRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs WHERE task_id = ? ORDER BY run_number ASC", (task_id,)
            ).fetchall()
        return [RunRecord.from_row(row) for row in rows]

    def list_all_runs(self) -> list[RunRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM runs ORDER BY started_at ASC").fetchall()
        return [RunRecord.from_row(row) for row in rows]

    def latest_run(self, task_id: str) -> RunRecord | None:
        runs = self.list_runs(task_id)
        return runs[-1] if runs else None

    # -- 事件 -------------------------------------------------------------
    def add_event(
        self, task_id: str, message: str, *, level: str = "info", run_id: str | None = None
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO task_events (task_id, run_id, level, message, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, run_id, level, message, utc_now()),
            )

    def list_events(self, task_id: str, limit: int = 200) -> list[TaskEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY id DESC LIMIT ?",
                (task_id, limit),
            ).fetchall()
        return [TaskEvent.from_row(row) for row in reversed(rows)]

    # -- 恢复 -------------------------------------------------------------
    def reset_interrupted(self) -> tuple[int, int, int]:
        """应用启动时处理上次异常退出遗留的中间状态。

        ASR 已拿到 cloud_task_id 的任务回到等待队列并自动恢复查询，不重复提交；
        没有 cloud_task_id 的中途任务无法确认云端是否受理，标记失败；
        LLM 任务无法续传，标记失败并保留已接收内容。
        """
        now = utc_now()
        in_flight = [
            status.value
            for status in (TaskStatus.UPLOADING, TaskStatus.SUBMITTED, TaskStatus.RUNNING)
        ]
        placeholders = ", ".join("?" for _ in in_flight)
        unknown_error = (
            "应用重启时该任务的云端提交状态未知。为避免重复计费，程序不会自动重新提交，"
            "请确认云端任务后手动重试。"
        )
        correction_error = (
            "应用退出导致任务中断，已保留已接收的部分输出。可手动重新执行。"
        )
        with self._lock, self._conn:
            resumed = self._conn.execute(
                f"""
                UPDATE tasks SET status = ?, stage = '应用重启，恢复云端任务查询', progress = 0,
                                 queued = 1, updated_at = ?
                WHERE kind = ? AND status IN ({placeholders}) AND COALESCE(cloud_task_id, '') <> ''
                """,
                (TaskStatus.PENDING.value, now, TaskKind.ASR.value, *in_flight),
            ).rowcount
            failed_asr = self._conn.execute(
                f"""
                UPDATE tasks SET status = ?, stage = '应用重启：提交状态未知，任务失败',
                                 queued = 0, updated_at = ?, finished_at = ?, error = ?
                WHERE kind = ? AND status IN ({placeholders}) AND COALESCE(cloud_task_id, '') = ''
                """,
                (
                    TaskStatus.FAILED.value,
                    now,
                    now,
                    unknown_error,
                    TaskKind.ASR.value,
                    *in_flight,
                ),
            ).rowcount
            failed_correction = self._conn.execute(
                f"""
                UPDATE tasks SET status = ?, stage = '应用重启导致中断',
                                 queued = 0, updated_at = ?, finished_at = ?, error = ?
                WHERE kind = ? AND status IN ({placeholders})
                """,
                (
                    TaskStatus.FAILED.value,
                    now,
                    now,
                    correction_error,
                    TaskKind.CORRECTION.value,
                    *in_flight,
                ),
            ).rowcount
            self._conn.execute(
                "UPDATE runs SET status = ?, error = ?, finished_at = ? WHERE status = ?",
                (
                    TaskStatus.FAILED.value,
                    "应用退出导致执行中断",
                    now,
                    TaskStatus.RUNNING.value,
                ),
            )
        return resumed, failed_asr, failed_correction

    def count_by_status(self, kind: TaskKind) -> dict[TaskStatus, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS total FROM tasks WHERE kind = ? AND status <> ? "
                "GROUP BY status",
                (kind.value, TaskStatus.REMOVED.value),
            ).fetchall()
        return {TaskStatus(row["status"]): int(row["total"]) for row in rows}

    # -- 重命名批次 -------------------------------------------------------
    def add_rename_batch(self, *, label: str, entries_json: str) -> str:
        batch_id = uuid.uuid4().hex
        now = utc_now()
        with self._lock, self._conn:
            # 新操作会清空重做栈
            self._conn.execute("DELETE FROM rename_batches WHERE state = 'undone'")
            self._conn.execute(
                "INSERT INTO rename_batches "
                "(id, created_at, state_changed_at, label, state, entries_json) "
                "VALUES (?, ?, ?, ?, 'active', ?)",
                (batch_id, now, now, label, entries_json),
            )
        return batch_id

    def list_rename_batches(self, limit: int = 50) -> list[sqlite3.Row]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM rename_batches ORDER BY state_changed_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return rows

    def latest_rename_batch(self, state: str) -> sqlite3.Row | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM rename_batches WHERE state = ? "
                "ORDER BY state_changed_at DESC, rowid DESC LIMIT 1",
                (state,),
            ).fetchone()
        return row

    def set_rename_batch_state(self, batch_id: str, state: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE rename_batches SET state = ?, state_changed_at = ? WHERE id = ?",
                (state, utc_now(), batch_id),
            )

    def prune_rename_batches(self, keep: int) -> None:
        keep = max(1, keep)
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM rename_batches WHERE id NOT IN "
                "(SELECT id FROM rename_batches ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                (keep,),
            )
