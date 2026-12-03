"""任务列表控件：按列定义渲染任务、支持拖放文件。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem

from ..models import TaskRecord, TaskStatus

STATUS_COLORS = {
    TaskStatus.FAILED: QColor("#b42318"),
    TaskStatus.COMPLETED: QColor("#067647"),
    TaskStatus.RUNNING: QColor("#175cd3"),
    TaskStatus.UPLOADING: QColor("#175cd3"),
    TaskStatus.SUBMITTED: QColor("#175cd3"),
    TaskStatus.REMOVED: QColor("#667085"),
}


@dataclass(frozen=True)
class Column:
    title: str
    width: int
    value: Callable[[TaskRecord], str]


def progress_text(task: TaskRecord) -> str:
    percent = int(round(task.progress * 100))
    stage = task.stage or ""
    if task.status is TaskStatus.COMPLETED:
        return "100% · 已完成"
    return f"{percent}% · {stage}" if stage else f"{percent}%"


class TaskTable(QTableWidget):
    files_dropped = Signal(list)
    cell_activated = Signal(str, int)

    def __init__(self, columns: list[Column], parent=None) -> None:
        super().__init__(0, len(columns), parent)
        self._columns = columns
        self._task_ids: list[str] = []
        self.setHorizontalHeaderLabels([column.title for column in columns])
        for index, column in enumerate(columns):
            self.setColumnWidth(index, column.width)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.setShowGrid(False)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.cellDoubleClicked.connect(self._emit_cell_activated)
        header = self.horizontalHeader()
        header.setStretchLastSection(True)

    # -- 数据 -------------------------------------------------------------
    def refresh(self, tasks: list[TaskRecord]) -> None:
        selected = set(self.selected_task_ids())
        scroll = self.verticalScrollBar().value()
        self.setUpdatesEnabled(False)
        try:
            self.setRowCount(len(tasks))
            for row, task in enumerate(tasks):
                for column_index, column in enumerate(self._columns):
                    item = QTableWidgetItem(column.value(task))
                    item.setData(Qt.ItemDataRole.UserRole, task.id)
                    if column_index == 0:
                        item.setToolTip(task.source_path)
                    color = STATUS_COLORS.get(task.status)
                    if color is not None:
                        item.setForeground(color)
                    self.setItem(row, column_index, item)
                if task.error:
                    self.item(row, 0).setToolTip(f"{task.source_path}\n{task.error}")
            self._task_ids = [task.id for task in tasks]
            # 自动刷新可能每秒发生一次，必须保留多选状态
            selection = self.selectionModel()
            selection.clearSelection()
            for row, task in enumerate(tasks):
                if task.id in selected:
                    index = self.model().index(row, 0)
                    selection.select(
                        index,
                        QItemSelectionModel.SelectionFlag.Select
                        | QItemSelectionModel.SelectionFlag.Rows,
                    )
        finally:
            self.setUpdatesEnabled(True)
            self.verticalScrollBar().setValue(scroll)

    def selected_task_ids(self) -> list[str]:
        rows = sorted({index.row() for index in self.selectionModel().selectedRows()})
        return [self._task_ids[row] for row in rows if 0 <= row < len(self._task_ids)]

    def current_task_id(self) -> str | None:
        row = self.currentRow()
        if 0 <= row < len(self._task_ids):
            return self._task_ids[row]
        return None

    # -- 拖放 -------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        paths: list[Path] = []
        for url in event.mimeData().urls():
            if url.isLocalFile():
                paths.append(Path(url.toLocalFile()))
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            super().dropEvent(event)

    def _emit_cell_activated(self, row: int, column: int) -> None:
        if 0 <= row < len(self._task_ids):
            self.cell_activated.emit(self._task_ids[row], column)
