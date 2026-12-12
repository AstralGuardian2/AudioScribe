"""GUI 通用工具：后台线程调用、消息框、打开路径、无滚轮数字输入。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QListWidget,
    QMessageBox,
    QSpinBox,
    QToolButton,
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


class CollapsibleListBox(QWidget):
    """列表 + 底部收缩条。

    点击底部边界在展开/收起之间切换；收起后的总高度可设置为与右侧按钮等高。
    列表本身仍保留，作为 ``profile_list`` 供业务代码访问。
    """

    HANDLE_HEIGHT = 6

    def __init__(
        self,
        list_widget: QListWidget,
        parent: QWidget | None = None,
        *,
        expanded_height: int = 96,
    ) -> None:
        super().__init__(parent)
        self.list = list_widget
        self._expanded_height = expanded_height
        self._collapsed_height = 32
        self._collapsed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(list_widget, 1)

        self.handle = QToolButton(self)
        self.handle.setFixedHeight(self.HANDLE_HEIGHT)
        self.handle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.handle.setStyleSheet(
            "QToolButton { border: none; background: #eaecf0; border-radius: 3px; } "
            "QToolButton:hover { background: #d0d5dd; }"
        )
        self.handle.clicked.connect(lambda _checked=False: self.toggle())
        layout.addWidget(self.handle)
        self._apply()

    def set_collapsed_height(self, height: int) -> None:
        """收起时整个控件的高度（通常设为右侧按钮的高度）。"""
        self._collapsed_height = max(self.HANDLE_HEIGHT + 8, int(height))
        self._apply()

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self._apply()

    def is_collapsed(self) -> bool:
        return self._collapsed

    def _apply(self) -> None:
        if self._collapsed:
            list_height = max(8, self._collapsed_height - self.HANDLE_HEIGHT)
            total_height = self._collapsed_height
            self.handle.setToolTip("点击展开配置列表")
        else:
            list_height = self._expanded_height
            total_height = self._expanded_height + self.HANDLE_HEIGHT
            self.handle.setToolTip("点击收缩配置列表")
        self.list.setFixedHeight(list_height)
        self.setFixedHeight(total_height)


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
