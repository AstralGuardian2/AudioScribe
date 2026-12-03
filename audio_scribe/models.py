"""领域模型：任务状态、任务、执行记录。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum


class TaskKind(str, Enum):
    ASR = "asr"
    CORRECTION = "correction"

    @property
    def label(self) -> str:
        return "语音转文字" if self is TaskKind.ASR else "文本校正"


class TaskStatus(str, Enum):
    PENDING = "pending"
    UPLOADING = "uploading"
    SUBMITTED = "submitted"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REMOVED = "removed"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self]

    @property
    def is_terminal(self) -> bool:
        return self in TERMINAL_STATUSES

    @property
    def is_active(self) -> bool:
        return self in ACTIVE_STATUSES


ACTIVE_STATUSES = frozenset(
    {
        TaskStatus.PENDING,
        TaskStatus.UPLOADING,
        TaskStatus.SUBMITTED,
        TaskStatus.RUNNING,
    }
)
TERMINAL_STATUSES = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.REMOVED}
)
IN_FLIGHT_STATUSES = frozenset(
    {TaskStatus.UPLOADING, TaskStatus.SUBMITTED, TaskStatus.RUNNING}
)

_STATUS_LABELS = {
    TaskStatus.PENDING: "等待中",
    TaskStatus.UPLOADING: "上传中",
    TaskStatus.SUBMITTED: "已提交（云端排队）",
    TaskStatus.RUNNING: "处理中",
    TaskStatus.COMPLETED: "已完成",
    TaskStatus.FAILED: "失败",
    TaskStatus.REMOVED: "已移除",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def format_local_time(iso_text: str | None) -> str:
    if not iso_text:
        return ""
    try:
        moment = datetime.fromisoformat(iso_text)
    except ValueError:
        return iso_text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class TaskRecord:
    id: str
    kind: TaskKind
    source_path: str
    file_name: str
    fingerprint: str
    file_size: int
    status: TaskStatus
    stage: str = ""
    progress: float = 0.0
    output_path: str | None = None
    model: str | None = None
    provider: str | None = None
    cloud_task_id: str | None = None
    error: str | None = None
    attempts: int = 0
    queued: bool = False
    created_at: str = ""
    updated_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "TaskRecord":
        return cls(
            id=row["id"],
            kind=TaskKind(row["kind"]),
            source_path=row["source_path"],
            file_name=row["file_name"],
            fingerprint=row["fingerprint"],
            file_size=row["file_size"],
            status=TaskStatus(row["status"]),
            stage=row["stage"] or "",
            progress=row["progress"],
            output_path=row["output_path"],
            model=row["model"],
            provider=row["provider"],
            cloud_task_id=row["cloud_task_id"],
            error=row["error"],
            attempts=row["attempts"],
            queued=bool(row["queued"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )


@dataclass
class RunRecord:
    id: str
    task_id: str
    run_number: int
    status: str
    provider: str = ""
    model: str = ""
    prompt: str = ""
    params_json: str = ""
    input_path: str = ""
    input_fingerprint: str = ""
    input_snapshot_path: str = ""
    stream_history_path: str = ""
    output_path: str = ""
    cloud_task_id: str = ""
    usage_json: str = ""
    error: str = ""
    started_at: str = ""
    finished_at: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "RunRecord":
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            run_number=row["run_number"],
            status=row["status"],
            provider=row["provider"] or "",
            model=row["model"] or "",
            prompt=row["prompt"] or "",
            params_json=row["params_json"] or "",
            input_path=row["input_path"] or "",
            input_fingerprint=row["input_fingerprint"] or "",
            input_snapshot_path=row["input_snapshot_path"] or "",
            stream_history_path=row["stream_history_path"] or "",
            output_path=row["output_path"] or "",
            cloud_task_id=row["cloud_task_id"] or "",
            usage_json=row["usage_json"] or "",
            error=row["error"] or "",
            started_at=row["started_at"] or "",
            finished_at=row["finished_at"],
        )


@dataclass
class TaskEvent:
    id: int
    task_id: str
    run_id: str | None
    level: str
    message: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "TaskEvent":
        return cls(
            id=row["id"],
            task_id=row["task_id"],
            run_id=row["run_id"],
            level=row["level"],
            message=row["message"],
            created_at=row["created_at"],
        )
