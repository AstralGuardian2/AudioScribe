"""文本校正任务页。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..models import TaskKind, TaskStatus
from ..providers.catalog import provider_info
from ..services.task_manager import AddResult
from ..settings import LlmProfile
from .context import AppContext
from .qt_util import AsyncCallManager, NoWheelComboBox, show_error, show_info, show_status_message
from .status_filter import StatusFilterBar
from .task_actions import (
    confirm_duplicates,
    merge_add_results,
    open_output_directory,
    open_source_directory,
    remove_tasks,
    report_add_result,
    rerun_tasks,
    retry_failed_tasks,
)
from .task_details import TaskDetailsDialog
from .task_table import Column, TaskTable, progress_text

MARKDOWN_FILTER = "Markdown 文件 (*.md *.markdown);;所有文件 (*.*)"


class CorrectionTab(QWidget):
    model_changed = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._calls = AsyncCallManager(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("校正模型："))
        self.model_combo = NoWheelComboBox()
        self.model_combo.setMinimumWidth(320)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        model_row.addWidget(self.model_combo)
        self.provider_hint = QLabel("")
        self.provider_hint.setWordWrap(True)
        self.provider_hint.setStyleSheet("color: #475467;")
        model_row.addWidget(self.provider_hint, 1)
        layout.addLayout(model_row)

        buttons = QHBoxLayout()
        self.add_button = self._button("添加 Markdown…", self.add_files, buttons)
        self.start_button = self._button("开始执行", self._start_selected, buttons)
        self.start_all_button = self._button("全部开始", self.start_all, buttons)
        self.details_button = self._button("查看详情", self.show_details, buttons)
        self.retry_button = self._button("重试失败", self._retry_selected, buttons)
        self.rerun_button = self._button("重新执行", self._rerun_selected, buttons)
        self.remove_button = self._button("删除任务", self._delete_selected, buttons)
        self.source_button = self._button("源文件目录", self._open_source, buttons)
        self.output_button = self._button("输出目录", self._open_output, buttons)
        self.refresh_button = self._button("刷新", self.refresh, buttons)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.filter_bar = StatusFilterBar()
        self.filter_bar.changed.connect(self.refresh)
        layout.addWidget(self.filter_bar)

        self.table = TaskTable(
            [
                Column("文件名", 200, lambda task: task.file_name),
                Column("状态", 90, lambda task: task.status.label),
                Column("模型", 180, lambda task: task.model or "—"),
                Column("进度 / 阶段", 220, progress_text),
                Column("输出文件", 230, lambda task: Path(task.output_path).name if task.output_path else "—"),
                Column("源文件路径", 340, lambda task: task.source_path),
            ]
        )
        self.table.files_dropped.connect(self.add_paths)
        self.table.cell_activated.connect(self._on_cell_double_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.table, 1)

        self.reload_models()
        self.refresh()

    @staticmethod
    def _button(text: str, slot, layout: QHBoxLayout) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    # -- 模型 -------------------------------------------------------------
    def reload_models(self) -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        settings = self.ctx.settings
        for profile in settings.llm.profiles:
            self.model_combo.addItem(profile.display_name(), profile.id)
            info = provider_info(profile.provider)
            if info:
                self.model_combo.setItemData(
                    self.model_combo.count() - 1, info.note or info.search_mode, Qt.ItemDataRole.ToolTipRole
                )
        index = self.model_combo.findData(settings.llm.active_profile_id)
        self.model_combo.setCurrentIndex(index if index >= 0 else 0)
        self.model_combo.blockSignals(False)
        self.update_provider_hint()

    def current_profile(self) -> LlmProfile:
        profile = self.ctx.settings.profile_by_id(str(self.model_combo.currentData()))
        return profile or self.ctx.settings.active_profile()

    def _on_model_changed(self) -> None:
        profile = self.ctx.settings.profile_by_id(str(self.model_combo.currentData()))
        if profile is not None:
            self.ctx.settings.llm.active_profile_id = profile.id
            self.model_changed.emit()
        self.update_provider_hint()

    def update_provider_hint(self) -> None:
        profile = self.current_profile()
        info = provider_info(profile.provider)
        self.provider_hint.setText(info.note if info and info.note else "")

    # -- 数据 -------------------------------------------------------------
    def refresh(self) -> None:
        tasks = self.ctx.db.list_tasks(TaskKind.CORRECTION, include_removed=True)
        self.filter_bar.set_counts(tasks)
        self.table.refresh(self.filter_bar.apply(tasks))

    def selected_ids(self) -> list[str]:
        return self.table.selected_task_ids()

    # -- 添加 -------------------------------------------------------------
    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "添加 Markdown 文件", "", MARKDOWN_FILTER)
        if paths:
            self.add_paths([Path(path) for path in paths])

    def add_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        manager = self.ctx.manager
        if manager is None:
            return
        profile = self.current_profile()
        self.add_button.setEnabled(False)
        show_status_message(self, f"正在添加并校验 {len(paths)} 个文件…")
        self._calls.run(
            lambda: manager.add_correction_tasks(
                paths, model=profile.model, provider=profile.provider
            ),
            self._handle_add_result,
            self._add_failed,
        )

    def _handle_add_result(self, result: object) -> None:
        add_result: AddResult = result  # type: ignore[assignment]
        if add_result.needs_confirmation:
            confirmed = confirm_duplicates(self, add_result.needs_confirmation, TaskKind.CORRECTION)
            if confirmed:
                manager = self.ctx.manager
                profile = self.current_profile()
                show_status_message(self, f"正在添加 {len(confirmed)} 个已确认的重复任务…")
                self._calls.run(
                    lambda: manager.add_correction_tasks(  # type: ignore[union-attr]
                        confirmed,
                        model=profile.model,
                        provider=profile.provider,
                        confirm_started=True,
                    ),
                    lambda second: self._finish_second_add(add_result, second),  # type: ignore[arg-type]
                    self._add_failed,
                )
                return
        self._finish_add(add_result)

    def _finish_second_add(self, first: AddResult, second: object) -> None:
        self._finish_add(merge_add_results(first, second))  # type: ignore[arg-type]

    def _finish_add(self, result: AddResult) -> None:
        self.add_button.setEnabled(True)
        report_add_result(self, result)
        self.refresh()

    def _add_failed(self, message: str) -> None:
        self.add_button.setEnabled(True)
        show_error(self, "添加 Markdown 失败", message)

    # -- 操作 -------------------------------------------------------------
    def start_all(self) -> None:
        profile = self.current_profile()
        count = self.ctx.manager.start_all_pending(  # type: ignore[union-attr]
            TaskKind.CORRECTION, model=profile.model, provider=profile.provider
        )
        show_status_message(self, f"已开始 {count} 个等待中的校正任务", 6000)
        self.refresh()

    def _start_selected(self) -> None:
        pending = [
            task.id
            for task in (self.ctx.db.get_task(task_id) for task_id in self.selected_ids())
            if task is not None and task.status is TaskStatus.PENDING
        ]
        if not pending:
            show_info(self, "开始校正", "选中的任务都不是「等待中」状态。")
            return
        profile = self.current_profile()
        count = self.ctx.manager.request_start(  # type: ignore[union-attr]
            pending, model=profile.model, provider=profile.provider
        )
        show_status_message(self, f"已开始 {count} 个校正任务", 6000)
        self.refresh()

    def _retry_selected(self) -> None:
        retry_failed_tasks(self, self.ctx, self.selected_ids())
        self.refresh()

    def _rerun_selected(self) -> None:
        rerun_tasks(self, self.ctx, self.selected_ids(), TaskKind.CORRECTION)
        self.refresh()

    def _delete_selected(self) -> None:
        remove_tasks(self, self.ctx, self.selected_ids(), TaskKind.CORRECTION)
        self.refresh()

    def _open_source(self) -> None:
        open_source_directory(self, self.ctx, self.table.current_task_id())

    def _open_output(self) -> None:
        open_output_directory(
            self,
            self.ctx,
            self.table.current_task_id(),
            self.ctx.settings.correction_output_path(),
        )

    def show_details(self) -> None:
        task_id = self.table.current_task_id()
        if task_id is None:
            show_info(self, "查看详情", "请先选择一个任务。")
            return
        self._open_details(task_id)

    def _open_details(self, task_id: str) -> None:
        TaskDetailsDialog(self.ctx.db, task_id, self).exec()

    def _on_cell_double_clicked(self, task_id: str, column: int) -> None:
        if column == 4:
            open_output_directory(
                self, self.ctx, task_id, self.ctx.settings.correction_output_path()
            )
        else:
            self._open_details(task_id)

    # -- 右键菜单 ---------------------------------------------------------
    def _context_menu(self, _point) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        tasks = [task for task in (self.ctx.db.get_task(task_id) for task_id in ids) if task]
        pending = any(task.status is TaskStatus.PENDING for task in tasks)
        failed = any(task.status is TaskStatus.FAILED for task in tasks)
        running = any(
            task.status in (TaskStatus.UPLOADING, TaskStatus.SUBMITTED, TaskStatus.RUNNING)
            for task in tasks
        )
        menu = QMenu(self)
        start_action = menu.addAction("开始执行")
        start_action.setEnabled(pending and not running)
        start_action.triggered.connect(self._start_selected)
        retry_action = menu.addAction("重试失败任务")
        retry_action.setEnabled(failed)
        retry_action.triggered.connect(self._retry_selected)
        rerun_action = menu.addAction("重新执行")
        rerun_action.setEnabled(not running and any(task.status is not TaskStatus.REMOVED for task in tasks))
        rerun_action.triggered.connect(self._rerun_selected)
        menu.addSeparator()
        detail_action = menu.addAction("查看详情")
        detail_action.setEnabled(len(ids) == 1)
        detail_action.triggered.connect(self.show_details)
        delete_action = menu.addAction("删除任务")
        delete_action.triggered.connect(self._delete_selected)
        menu.addSeparator()
        source_action = menu.addAction("打开源文件目录")
        source_action.setEnabled(len(ids) == 1)
        source_action.triggered.connect(self._open_source)
        output_action = menu.addAction("打开输出目录")
        output_action.triggered.connect(self._open_output)
        menu.exec(self.table.viewport().mapToGlobal(_point))
