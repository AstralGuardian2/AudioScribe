"""任务详情对话框：概览、执行历史与事件日志。"""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..database import Database
from ..models import RunRecord, TaskStatus, format_local_time
from ..services import files
from .qt_util import open_path, show_warning

_ROLE_LABELS = {"info": "信息", "warning": "警告", "error": "错误"}


class TaskDetailsDialog(QDialog):
    def __init__(self, db: Database, task_id: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.task = db.get_task(task_id)
        self.setWindowTitle(f"任务详情 — {self.task.file_name if self.task else task_id}")
        self.resize(900, 620)
        self._runs: list[RunRecord] = []

        tabs = QTabWidget(self)
        tabs.addTab(self._build_overview(), "概览")
        tabs.addTab(self._build_runs(), "执行记录")
        tabs.addTab(self._build_events(), "事件日志")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        self.output_button = QPushButton("打开输出文件", self)
        self.output_button.clicked.connect(self._open_output)
        self.output_button.setEnabled(bool(self.task and self.task.output_path))
        buttons.addButton(self.output_button, QDialogButtonBox.ButtonRole.ActionRole)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)
        self._load_runs()
        self._load_events()

    # -- 页面 -------------------------------------------------------------
    def _build_overview(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        task = self.task
        if task is None:
            form.addRow(QLabel("任务不存在或已被删除"))
            return page

        def add(label: str, value: str | None) -> None:
            widget = QLabel(value if value else "—")
            widget.setWordWrap(True)
            widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(f"{label}：", widget)

        add("任务类型", task.kind.label)
        add("文件名", task.file_name)
        add("源文件", task.source_path)
        add("文件大小", files.human_size(task.file_size))
        add("状态", f"{task.status.label}（{task.stage or '—'}）")
        add("进度", f"{int(round(task.progress * 100))}%")
        add("服务商 / 模型", f"{task.provider or '—'} / {task.model or '—'}")
        add("输出文件", task.output_path or "—")
        add("云端任务 ID", task.cloud_task_id or "—")
        add("创建时间", format_local_time(task.created_at))
        add("开始时间", format_local_time(task.started_at))
        add("结束时间", format_local_time(task.finished_at))
        add("执行次数", str(task.attempts))
        add("错误信息", task.error or "—")
        if task.status is TaskStatus.COMPLETED and task.output_path and not Path(task.output_path).exists():
            form.addRow(QLabel("⚠ 输出文件已不存在，可能被手动移动或删除。"))
        return page

    def _build_runs(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        splitter = QSplitter(Qt.Orientation.Vertical, page)

        self.runs_table = QTableWidget(0, 8, splitter)
        self.runs_table.setHorizontalHeaderLabels(
            ["序号", "开始时间", "状态", "服务商", "模型", "Token 用量", "输出文件", "错误"]
        )
        self.runs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.runs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.runs_table.verticalHeader().setVisible(False)
        self.runs_table.horizontalHeader().setStretchLastSection(True)
        for index, width in enumerate((50, 150, 70, 90, 160, 160, 220, 200)):
            self.runs_table.setColumnWidth(index, width)
        self.runs_table.itemSelectionChanged.connect(self._show_run_detail)

        self.run_detail = QPlainTextEdit(splitter)
        self.run_detail.setReadOnly(True)
        self.run_detail.setPlaceholderText("选择一条执行记录查看提示词快照与错误信息。")

        splitter.addWidget(self.runs_table)
        splitter.addWidget(self.run_detail)
        splitter.setSizes([380, 180])
        layout.addWidget(splitter)
        return page

    def _build_events(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        self.events_table = QTableWidget(0, 3, page)
        self.events_table.setHorizontalHeaderLabels(["时间", "级别", "事件"])
        self.events_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.events_table.verticalHeader().setVisible(False)
        self.events_table.horizontalHeader().setStretchLastSection(True)
        self.events_table.setColumnWidth(0, 160)
        self.events_table.setColumnWidth(1, 60)
        layout.addWidget(self.events_table)
        return page

    # -- 数据 -------------------------------------------------------------
    def _load_runs(self) -> None:
        if self.task is None:
            return
        self._runs = self.db.list_runs(self.task.id)
        self.runs_table.setRowCount(len(self._runs))
        for row, run in enumerate(self._runs):
            values = [
                str(run.run_number),
                format_local_time(run.started_at),
                run.status,
                run.provider or "—",
                run.model or "—",
                _format_usage(run.usage_json),
                Path(run.output_path).name if run.output_path else "—",
                run.error or "",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 7:
                    item.setToolTip(run.error)
                self.runs_table.setItem(row, column, item)
        if self._runs:
            self.runs_table.selectRow(len(self._runs) - 1)

    def _show_run_detail(self) -> None:
        rows = {index.row() for index in self.runs_table.selectionModel().selectedRows()}
        if not rows:
            return
        row = sorted(rows)[0]
        if row >= len(self._runs):
            return
        run = self._runs[row]
        parts = [
            f"第 {run.run_number} 次执行 · {run.status}",
            f"服务商：{run.provider or '—'}    模型：{run.model or '—'}",
            f"输入：{run.input_path or '—'}",
            f"输出：{run.output_path or '—'}",
        ]
        if run.stream_history_path:
            parts.append(f"部分输出：{run.stream_history_path}")
        if run.error:
            parts.append(f"错误：{run.error}")
        if run.params_json:
            parts.append("\n===== 参数快照 =====\n")
            parts.append(_pretty_json(run.params_json))
        parts.append("\n===== 提示词快照 =====\n")
        parts.append(run.prompt or "（本次执行没有提示词快照，例如 ASR 任务）")
        self.run_detail.setPlainText("\n".join(parts))

    def _load_events(self) -> None:
        if self.task is None:
            return
        events = self.db.list_events(self.task.id)
        self.events_table.setRowCount(len(events))
        for row, event in enumerate(events):
            self.events_table.setItem(row, 0, QTableWidgetItem(format_local_time(event.created_at)))
            self.events_table.setItem(row, 1, QTableWidgetItem(_ROLE_LABELS.get(event.level, event.level)))
            self.events_table.setItem(row, 2, QTableWidgetItem(event.message))
        self.events_table.scrollToBottom()

    def _open_output(self) -> None:
        if self.task is None or not self.task.output_path:
            return
        if not open_path(Path(self.task.output_path)):
            show_warning(self, "无法打开", "输出文件所在位置不存在。")


def _format_usage(raw: str) -> str:
    if not raw:
        return "—"
    try:
        usage = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw
    parts = []
    if "total_tokens" in usage:
        parts.append(f"总计 {usage['total_tokens']}")
    if "prompt_tokens" in usage:
        parts.append(f"输入 {usage['prompt_tokens']}")
    if "completion_tokens" in usage:
        parts.append(f"输出 {usage['completion_tokens']}")
    if "input_tokens" in usage:
        parts.append(f"输入 {usage['input_tokens']}")
    if "output_tokens" in usage:
        parts.append(f"输出 {usage['output_tokens']}")
    if "web_search_requests" in usage:
        parts.append(f"搜索 {usage['web_search_requests']}")
    if "duration" in usage:
        parts.append(f"音频 {usage['duration']} 秒")
    if "seconds" in usage:
        parts.append(f"音频 {usage['seconds']} 秒")
    return " · ".join(parts) if parts else "—"


def _pretty_json(raw: str) -> str:
    try:
        return json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
    except (json.JSONDecodeError, TypeError):
        return raw
