"""任务状态筛选条。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QWidget

from ..models import TaskRecord, TaskStatus

FILTER_ALL = "all"
FILTER_PENDING = "pending"
FILTER_RUNNING = "running"
FILTER_COMPLETED = "completed"
FILTER_FAILED = "failed"
FILTER_REMOVED = "removed"

RUNNING_STATUSES = {
    TaskStatus.UPLOADING,
    TaskStatus.SUBMITTED,
    TaskStatus.RUNNING,
}


class StatusFilterBar(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("显示："))
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for key, label in (
            (FILTER_ALL, "全部"),
            (FILTER_PENDING, "待处理"),
            (FILTER_RUNNING, "进行中"),
            (FILTER_COMPLETED, "已完成"),
            (FILTER_FAILED, "失败"),
            (FILTER_REMOVED, "已移除"),
        ):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setStyleSheet(
                "QPushButton { color: #344054; background: #f2f4f7; "
                "border: 1px solid #d0d5dd; border-radius: 9px; padding: 3px 10px; } "
                "QPushButton:hover { background: #eaecf0; } "
                "QPushButton:checked { color: #101828; background: #d1e9ff; "
                "border-color: #84caff; }"
            )
            self._group.addButton(button)
            self._buttons[key] = button
            button.clicked.connect(lambda _checked=False, key=key: self._select(key))
            layout.addWidget(button)
        self._buttons[FILTER_ALL].setChecked(True)
        self._current = FILTER_ALL
        layout.addStretch(1)

    def _select(self, key: str) -> None:
        if key == self._current:
            return
        self._current = key
        self.changed.emit()

    @property
    def current(self) -> str:
        return self._current

    def set_counts(self, tasks: list[TaskRecord]) -> None:
        def count(predicate) -> int:
            return sum(1 for task in tasks if predicate(task))

        counts = {
            FILTER_ALL: count(lambda task: task.status is not TaskStatus.REMOVED),
            FILTER_PENDING: count(lambda task: task.status is TaskStatus.PENDING),
            FILTER_RUNNING: count(lambda task: task.status in RUNNING_STATUSES),
            FILTER_COMPLETED: count(lambda task: task.status is TaskStatus.COMPLETED),
            FILTER_FAILED: count(lambda task: task.status is TaskStatus.FAILED),
            FILTER_REMOVED: count(lambda task: task.status is TaskStatus.REMOVED),
        }
        labels = {
            FILTER_ALL: "全部",
            FILTER_PENDING: "待处理",
            FILTER_RUNNING: "进行中",
            FILTER_COMPLETED: "已完成",
            FILTER_FAILED: "失败",
            FILTER_REMOVED: "已移除",
        }
        for key, button in self._buttons.items():
            button.setText(f"{labels[key]} ({counts.get(key, 0)})")

    def apply(self, tasks: list[TaskRecord]) -> list[TaskRecord]:
        if self._current == FILTER_ALL:
            return [task for task in tasks if task.status is not TaskStatus.REMOVED]
        if self._current == FILTER_PENDING:
            return [task for task in tasks if task.status is TaskStatus.PENDING]
        if self._current == FILTER_RUNNING:
            return [task for task in tasks if task.status in RUNNING_STATUSES]
        if self._current == FILTER_COMPLETED:
            return [task for task in tasks if task.status is TaskStatus.COMPLETED]
        if self._current == FILTER_FAILED:
            return [task for task in tasks if task.status is TaskStatus.FAILED]
        if self._current == FILTER_REMOVED:
            return [task for task in tasks if task.status is TaskStatus.REMOVED]
        return []
