"""GUI 通用工具：后台线程调用、消息框、打开路径、无滚轮数字输入。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class NoWheelComboBox(QComboBox):
    """禁用滚轮切换选项，避免表单滚动时误改配置。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        event.ignore()


class NoWheelSpinBox(QSpinBox):
    """禁用滚轮修改，只能用键盘/上下箭头输入，Enter 或失焦提交。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setKeyboardTracking(False)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        event.ignore()


class NoWheelDoubleSpinBox(QDoubleSpinBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setKeyboardTracking(False)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class _CollapseBar(QWidget):
    """深色突出的底部拖拽条：单击切换，按住移动调整高度。"""

    clicked = Signal()
    height_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("collapseBar")
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip("单击展开/收起，按住拖动调整高度")
        self.setStyleSheet(
            "QWidget#collapseBar { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #f2f4f7, stop:0.45 #d6dbe2, stop:1 #c2c9d2); "
            "border: 1px solid #98a2b3; border-radius: 5px; } "
            "QWidget#collapseBar:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 #eef1f4, stop:1 #cbd2da); }"
        )
        grip = QLabel("• • •", self)
        grip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grip.setStyleSheet("color: #475467; font-weight: bold; background: transparent;")
        grip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(grip)
        self._press_y = 0.0
        self._moved = False

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_y = event.globalPosition().y()
            self._moved = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        delta = event.globalPosition().y() - self._press_y
        if abs(delta) < 4 and not self._moved:
            return
        self._moved = True
        self.height_changed.emit(int(delta))
        self._press_y = event.globalPosition().y()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._moved:
            self.clicked.emit()
        self._moved = False
        super().mouseReleaseEvent(event)


class CollapsibleListBox(QWidget):
    """列表 + 底部深色拖拽条。

    单击拖拽条切换展开/收起；按住拖动调整展开高度。
    收起时只显示第一条配置，上边界不变。
    """

    layout_changed = Signal()

    def __init__(
        self,
        list_widget: QListWidget,
        parent: QWidget | None = None,
        *,
        expanded_height: int = 120,
    ) -> None:
        super().__init__(parent)
        self.list = list_widget
        self._expanded_height = max(80, min(400, expanded_height))
        self._collapsed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(list_widget)

        self.bar = _CollapseBar(self)
        self.bar.clicked.connect(self.toggle)
        self.bar.height_changed.connect(self._resize_by)
        layout.addWidget(self.bar)
        self._apply()

    def set_expanded_height(self, height: int) -> None:
        self._expanded_height = max(80, min(400, int(height)))
        if not self._collapsed:
            self._apply()

    def expanded_height(self) -> int:
        return self._expanded_height

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, *, save: bool = True) -> None:
        if self._collapsed == bool(collapsed):
            return
        if not self._collapsed:
            self._expanded_height = max(80, min(400, self.list.height()))
        self._collapsed = bool(collapsed)
        self._apply()
        if save:
            self.layout_changed.emit()

    def is_collapsed(self) -> bool:
        return self._collapsed

    def _resize_by(self, delta: int) -> None:
        if self._collapsed:
            return
        self.set_expanded_height(self._expanded_height + delta)
        self.layout_changed.emit()

    def _first_row_height(self) -> int:
        if self.list.count():
            height = self.list.sizeHintForRow(0)
            if height > 0:
                return height
        return 24

    def _apply(self) -> None:
        if self._collapsed:
            self.list.setFixedHeight(self._first_row_height())
            self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        else:
            self.list.setFixedHeight(self._expanded_height)
            self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)


class ToggleRow(QWidget):
    """点击空白/文字区域触发 clicked；子控件（复选框）自行处理点击。"""

    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class AsyncCall(QThread):
    """在后台线程执行一个函数，结果通过信号回到 GUI 线程。"""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function: Callable[[], object], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._function = function

    def run(self) -> None:  # noqa: D401 - Qt 入口
        try:
            result = self._function()
        except Exception as exc:  # noqa: BLE001 - 后台异常统一回到界面显示
            self.failed.emit(str(exc) or exc.__class__.__name__)
        else:
            self.succeeded.emit(result)


class AsyncCallManager:
    """持有正在运行的线程，避免对象被回收。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        self._parent = parent
        self._threads: list[AsyncCall] = []

    def run(
        self,
        function: Callable[[], object],
        on_success: Callable[[object], None],
        on_error: Callable[[str], None],
    ) -> None:
        thread = AsyncCall(function, self._parent)
        thread.succeeded.connect(on_success)
        thread.failed.connect(on_error)
        thread.finished.connect(lambda: self._cleanup(thread))
        self._threads.append(thread)
        thread.start()

    def _cleanup(self, thread: AsyncCall) -> None:
        if thread in self._threads:
            self._threads.remove(thread)
        thread.deleteLater()


def show_status_message(widget: QWidget | None, message: str, timeout: int = 6000) -> None:
    """在所在主窗口状态栏显示消息；独立弹窗没有状态栏时静默忽略。"""
    window = widget.window() if widget is not None else None
    status_bar = getattr(window, "statusBar", None)
    if callable(status_bar):
        status_bar().showMessage(message, timeout)


def show_error(parent: QWidget | None, title: str, message: str) -> None:
    QMessageBox.critical(parent, title, message)


def show_info(parent: QWidget | None, title: str, message: str) -> None:
    QMessageBox.information(parent, title, message)


def show_warning(parent: QWidget | None, title: str, message: str) -> None:
    QMessageBox.warning(parent, title, message)


def confirm(parent: QWidget | None, title: str, message: str) -> bool:
    answer = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def open_path(path: Path) -> bool:
    target = path if path.exists() else path.parent
    if not target.exists():
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
