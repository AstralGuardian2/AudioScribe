"""批量重命名标签页：新增 / 替换 / 删除前后缀，预览、冲突校验与撤销重做。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..services import files
from ..services.renamer import (
    MODE_ADD,
    MODE_NONE,
    MODE_REMOVE,
    MODE_REPLACE,
    RenameError,
    RenamePlan,
    RenameRules,
    build_plan,
    execute_plan,
    redo_last,
    undo_last,
)
from ..settings import UiSettings
from .context import AppContext
from .qt_util import NoWheelComboBox, confirm, show_error, show_info, show_status_message, show_warning

MIN_TABLE_HEIGHT = 80
MAX_TABLE_HEIGHT = 1000

_MODE_ITEMS = (
    (MODE_NONE, "不修改"),
    (MODE_ADD, "新增"),
    (MODE_REPLACE, "替换"),
    (MODE_REMOVE, "删除"),
)


class _RuleRow(QWidget):
    """一组“模式 + 值 + 原值”的前缀/后缀编辑控件。"""

    def __init__(self, title: str, *, is_prefix: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.is_prefix = is_prefix
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(title))
        self.mode_combo = NoWheelComboBox()
        for mode, label in _MODE_ITEMS:
            self.mode_combo.addItem(label, mode)
        layout.addWidget(self.mode_combo)
        self.old_label = QLabel("原值：")
        self.old_edit = QLineEdit()
        self.old_edit.setPlaceholderText("要替换/删除的旧前缀" if is_prefix else "要替换/删除的旧后缀")
        layout.addWidget(self.old_label)
        layout.addWidget(self.old_edit, 1)
        self.value_label = QLabel("新值：")
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("新增或替换后的值")
        layout.addWidget(self.value_label)
        layout.addWidget(self.value_edit, 1)
        self.mode_combo.currentIndexChanged.connect(self._update_state)
        self._update_state()

    def _update_state(self) -> None:
        mode = self.mode_combo.currentData()
        self.old_label.setVisible(mode in (MODE_REPLACE, MODE_REMOVE))
        self.old_edit.setVisible(mode in (MODE_REPLACE, MODE_REMOVE))
        self.value_label.setVisible(mode in (MODE_ADD, MODE_REPLACE))
        self.value_edit.setVisible(mode in (MODE_ADD, MODE_REPLACE))

    def value(self) -> tuple[str, str, str]:
        return (
            str(self.mode_combo.currentData()),
            self.value_edit.text().strip(),
            self.old_edit.text().strip(),
        )


class _ResizeHandle(QWidget):
    """列表高度拖动手柄；只响应拖动，不响应单击。"""

    def __init__(self, tab: RenameTab, mode: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tab = tab
        self._mode = mode
        self._start_y = 0.0
        self._start_files = 0
        self._start_preview = 0
        self._dragging = False
        self.setFixedHeight(8)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip(
            {
                "files_bottom": "拖动调整上方列表高度",
                "preview_top": "拖动调整下方列表高度（页面总高不变）",
                "preview_bottom": "拖动调整下方列表和页面高度",
            }[mode]
        )
        self.setStyleSheet(
            "QWidget { background: #d0d5dd; border-top: 1px solid #98a2b3; "
            "border-bottom: 1px solid #f2f4f7; border-radius: 3px; } "
            "QWidget:hover { background: #b8c1cc; }"
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start_y = event.globalPosition().y()
            self._start_files = self._tab.files_table.height()
            self._start_preview = self._tab.preview_table.height()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging:
            return
        delta = int(event.globalPosition().y() - self._start_y)
        if self._mode == "files_bottom":
            self._tab.set_table_heights(self._start_files + delta, self._start_preview)
        elif self._mode == "preview_bottom":
            self._tab.set_table_heights(self._start_files, self._start_preview + delta)
        else:
            total = self._start_files + self._start_preview
            preview = max(
                MIN_TABLE_HEIGHT,
                min(MAX_TABLE_HEIGHT, self._start_preview - delta),
            )
            preview = min(preview, total - MIN_TABLE_HEIGHT)
            files = total - preview
            if MIN_TABLE_HEIGHT <= files <= MAX_TABLE_HEIGHT:
                self._tab.set_table_heights(files, preview)

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False
        self._tab.persist_layout()
        super().mouseReleaseEvent(event)


class RenameTab(QWidget):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._folder: Path | None = None
        self._plan: RenamePlan | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        self.scroll.setWidget(container)
        outer.addWidget(self.scroll)

        hint = QLabel(
            "选择文件夹（不递归子目录）→ 选择文件 → 设置前缀/后缀规则 → 预览并执行。"
            "点击「选择」列表头右侧的全选框可全选/全不选；拖动列表与规则之间的手柄可调整高度。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475467;")
        layout.addWidget(hint)

        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("文件夹："))
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("选择一个文件夹（不包含子文件夹）")
        folder_row.addWidget(self.folder_edit, 1)
        browse = QPushButton("选择文件夹…")
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse)
        layout.addLayout(folder_row)

        self.files_table = QTableWidget(0, 3)
        self.files_table.setHorizontalHeaderLabels(["选择", "文件名", "大小"])
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.files_table.setColumnWidth(0, 100)
        self.files_table.setColumnWidth(1, 420)
        self.files_table.horizontalHeader().setStretchLastSection(True)
        self.files_table.setFixedHeight(260)
        layout.addWidget(self.files_table)
        self.files_handle = _ResizeHandle(self, "files_bottom")
        layout.addWidget(self.files_handle)
        self.files_table.itemChanged.connect(self._on_file_item_changed)

        self.select_all_check = QCheckBox(self.files_table.horizontalHeader())
        self.select_all_check.setTristate(True)
        self.select_all_check.setToolTip("全选 / 全不选")
        self.select_all_check.setStyleSheet("QCheckBox { spacing: 0; }")
        self.select_all_check.clicked.connect(self._toggle_all_selection)
        self.select_all_check.raise_()
        header = self.files_table.horizontalHeader()
        header.sectionResized.connect(lambda *_: self._position_select_all())
        header.geometriesChanged.connect(self._position_select_all)
        self.files_table.horizontalScrollBar().valueChanged.connect(
            lambda *_: self._position_select_all()
        )

        rules = QGroupBox("重命名规则")
        rules_layout = QVBoxLayout(rules)
        self.prefix_row = _RuleRow("前缀：", is_prefix=True)
        self.suffix_row = _RuleRow("后缀（扩展名前）：", is_prefix=False)
        rules_layout.addWidget(self.prefix_row)
        rules_layout.addWidget(self.suffix_row)
        hint = QLabel("替换/删除只对匹配的文件生效；未匹配的文件保持原名。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475467;")
        rules_layout.addWidget(hint)
        rules.setFixedHeight(rules.sizeHint().height())
        layout.addWidget(rules)

        self.preview_handle = _ResizeHandle(self, "preview_top")
        layout.addWidget(self.preview_handle)
        self.preview_table = QTableWidget(0, 2)
        self.preview_table.setHorizontalHeaderLabels(["原名", "新名"])
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.preview_table.horizontalHeader().setStretchLastSection(True)
        self.preview_table.setFixedHeight(240)
        layout.addWidget(self.preview_table)
        self.preview_bottom_handle = _ResizeHandle(self, "preview_bottom")
        layout.addWidget(self.preview_bottom_handle)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("预览")
        self.preview_button.clicked.connect(self._preview)
        buttons.addWidget(self.preview_button)
        self.apply_button = QPushButton("执行重命名")
        self.apply_button.setProperty("accent", True)
        self.apply_button.clicked.connect(self._apply)
        self.apply_button.setEnabled(False)
        buttons.addWidget(self.apply_button)
        buttons.addStretch(1)
        self.undo_button = QPushButton("撤销上次")
        self.undo_button.clicked.connect(self._undo)
        buttons.addWidget(self.undo_button)
        self.redo_button = QPushButton("重做")
        self.redo_button.clicked.connect(self._redo)
        buttons.addWidget(self.redo_button)
        layout.addLayout(buttons)
        layout.addStretch(1)
        self.refresh_history()
        QTimer.singleShot(0, self._position_select_all)

    # -- 文件列表 ---------------------------------------------------------
    def _choose_folder(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择要重命名的文件夹")
        if not directory:
            return
        self._folder = Path(directory).resolve()
        self.folder_edit.setText(str(self._folder))
        self._load_files()
        self._clear_preview()

    def _load_files(self) -> None:
        self.files_table.blockSignals(True)
        try:
            self.files_table.setRowCount(0)
            entries: list[Path] = []
            if self._folder is not None:
                try:
                    entries = sorted(
                        (path for path in self._folder.iterdir() if path.is_file()),
                        key=lambda path: path.name.lower(),
                    )
                except OSError as exc:
                    show_error(self, "读取文件夹失败", str(exc))
            self.files_table.setRowCount(len(entries))
            for row, path in enumerate(entries):
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check.setCheckState(Qt.CheckState.Checked)
                self.files_table.setItem(row, 0, check)
                name_item = QTableWidgetItem(path.name)
                name_item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.files_table.setItem(row, 1, name_item)
                self.files_table.setItem(
                    row, 2, QTableWidgetItem(files.human_size(path.stat().st_size))
                )
        finally:
            self.files_table.blockSignals(False)
        self._update_select_all_state()
        QTimer.singleShot(0, self._position_select_all)

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.files_table.blockSignals(True)
        try:
            for row in range(self.files_table.rowCount()):
                item = self.files_table.item(row, 0)
                if item is not None:
                    item.setCheckState(state)
        finally:
            self.files_table.blockSignals(False)
        self._update_select_all_state()

    def _toggle_all_selection(self) -> None:
        total = self.files_table.rowCount()
        checked = sum(
            1
            for row in range(total)
            if self.files_table.item(row, 0) is not None
            and self.files_table.item(row, 0).checkState() == Qt.CheckState.Checked
        )
        self._set_all_checked(not (total > 0 and checked == total))

    def _on_file_item_changed(self, _item: QTableWidgetItem) -> None:
        self._update_select_all_state()

    def _update_select_all_state(self) -> None:
        total = self.files_table.rowCount()
        checked = sum(
            1
            for row in range(total)
            if self.files_table.item(row, 0) is not None
            and self.files_table.item(row, 0).checkState() == Qt.CheckState.Checked
        )
        if total == 0 or checked == 0:
            state = Qt.CheckState.Unchecked
        elif checked == total:
            state = Qt.CheckState.Checked
        else:
            state = Qt.CheckState.PartiallyChecked
        self.select_all_check.blockSignals(True)
        self.select_all_check.setCheckState(state)
        self.select_all_check.blockSignals(False)

    def _position_select_all(self) -> None:
        header = self.files_table.horizontalHeader()
        x = header.sectionViewportPosition(0) + header.sectionSize(0) - 22
        self.select_all_check.setGeometry(max(2, x), max(2, (header.height() - 16) // 2), 16, 16)
        self.select_all_check.raise_()

    def _selected_paths(self) -> list[Path]:
        paths: list[Path] = []
        for row in range(self.files_table.rowCount()):
            check = self.files_table.item(row, 0)
            name_item = self.files_table.item(row, 1)
            if check is None or name_item is None:
                continue
            if check.checkState() == Qt.CheckState.Checked:
                raw = name_item.data(Qt.ItemDataRole.UserRole)
                if raw:
                    paths.append(Path(raw))
        return paths

    # -- 规则与预览 -------------------------------------------------------
    def _rules(self) -> RenameRules:
        prefix_mode, prefix_value, prefix_old = self.prefix_row.value()
        suffix_mode, suffix_value, suffix_old = self.suffix_row.value()
        return RenameRules(
            prefix_mode=prefix_mode,
            prefix_value=prefix_value,
            prefix_old=prefix_old,
            suffix_mode=suffix_mode,
            suffix_value=suffix_value,
            suffix_old=suffix_old,
        )

    def _clear_preview(self) -> None:
        self.preview_table.setRowCount(0)
        self.status_label.setText("")
        self.apply_button.setEnabled(False)
        self._plan = None

    def _preview(self) -> None:
        if self._folder is None:
            show_warning(self, "预览", "请先选择文件夹。")
            return
        paths = self._selected_paths()
        if not paths:
            show_warning(self, "预览", "请至少选择一个文件。")
            return
        try:
            plan = build_plan(self.ctx.db, self._folder, paths, self._rules())
        except RenameError as exc:
            show_error(self, "规则错误", str(exc))
            return
        self._plan = plan
        self.preview_table.setRowCount(len(plan.entries))
        for row, entry in enumerate(plan.entries):
            self.preview_table.setItem(row, 0, QTableWidgetItem(entry.old.name))
            self.preview_table.setItem(row, 1, QTableWidgetItem(entry.new.name))
        messages: list[str] = []
        if plan.errors:
            messages.append("错误：\n" + "\n".join(f"• {item}" for item in plan.errors[:10]))
        if plan.warnings:
            messages.append("提示：\n" + "\n".join(f"• {item}" for item in plan.warnings[:10]))
        if not messages:
            messages.append(f"可以重命名 {len(plan.entries)} 个文件。")
        self.status_label.setText("\n".join(messages))
        self.status_label.setStyleSheet("color: #b42318;" if plan.errors else "color: #475467;")
        self.apply_button.setEnabled(plan.ok)

    def _apply(self) -> None:
        plan = self._plan
        if plan is None or not plan.ok:
            return
        if not confirm(self, "执行重命名", f"将重命名 {len(plan.entries)} 个文件，确定继续吗？"):
            return
        try:
            result = execute_plan(
                self.ctx.db, plan, undo_depth=self.ctx.settings.rename.undo_depth
            )
        except (RenameError, OSError) as exc:
            show_error(self, "重命名失败", str(exc))
            self._load_files()
            self._clear_preview()
            return
        self._load_files()
        self._clear_preview()
        self.refresh_history()
        show_info(self, "重命名完成", f"已重命名 {result.count} 个文件。")
        show_status_message(self, f"已重命名 {result.count} 个文件", 6000)

    def _undo(self) -> None:
        if not confirm(self, "撤销重命名", "确定撤销上一次批量重命名吗？"):
            return
        try:
            result = undo_last(self.ctx.db)
        except (RenameError, OSError) as exc:
            show_error(self, "撤销失败", str(exc))
            return
        self._load_files()
        self.refresh_history()
        show_info(self, "已撤销", f"已恢复 {result.count} 个文件的原名。")

    def _redo(self) -> None:
        try:
            result = redo_last(self.ctx.db)
        except (RenameError, OSError) as exc:
            show_error(self, "重做失败", str(exc))
            return
        self._load_files()
        self.refresh_history()
        show_info(self, "已重做", f"已重新重命名 {result.count} 个文件。")

    def refresh_history(self) -> None:
        self.undo_button.setEnabled(self.ctx.db.latest_rename_batch("active") is not None)
        self.redo_button.setEnabled(self.ctx.db.latest_rename_batch("undone") is not None)

    # -- 布局状态 ---------------------------------------------------------
    def set_table_heights(self, files_height: int, preview_height: int) -> None:
        self.files_table.setFixedHeight(
            max(MIN_TABLE_HEIGHT, min(MAX_TABLE_HEIGHT, int(files_height)))
        )
        self.preview_table.setFixedHeight(
            max(MIN_TABLE_HEIGHT, min(MAX_TABLE_HEIGHT, int(preview_height)))
        )

    def persist_layout(self) -> None:
        """拖动结束后立即保存当前列表高度。"""
        self.ctx.settings.ui.rename_files_height = self.files_table.height()
        self.ctx.settings.ui.rename_preview_height = self.preview_table.height()
        try:
            self.ctx.save_settings()
        except OSError:
            pass

    def apply_ui_state(self, ui: UiSettings) -> None:
        self.set_table_heights(ui.rename_files_height, ui.rename_preview_height)

    def capture_ui_state(self, ui: UiSettings) -> None:
        ui.rename_files_height = self.files_table.height()
        ui.rename_preview_height = self.preview_table.height()
