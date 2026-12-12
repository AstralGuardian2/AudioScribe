"""主窗口：语音转文字 / 文本校正 / 批量重命名 / 设置 四个标签页。"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QTabWidget

from ..logging_setup import get_logger
from ..models import TaskKind, TaskStatus
from .context import AppContext
from .correction_tab import CorrectionTab
from .rename_tab import RenameTab
from .settings_tab import SettingsTab
from .transcribe_tab import TranscribeTab

log = get_logger("gui")


class GuiBridge(QObject):
    """TaskManager 回调 -> Qt 信号（可跨线程安全发射）。"""

    tasks_changed = Signal()
    notification = Signal(str, str)

    def on_tasks_changed(self) -> None:
        self.tasks_changed.emit()

    def on_notification(self, message: str, level: str = "info") -> None:
        self.notification.emit(message, level)


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext, bridge: GuiBridge) -> None:
        super().__init__()
        self.ctx = ctx
        self.bridge = bridge
        self.setWindowTitle("AudioScribe — 本地语音转写、文本校正与批量重命名")
        self.resize(960, 600)

        self.tabs = QTabWidget()
        self.transcribe_tab = TranscribeTab(ctx)
        self.correction_tab = CorrectionTab(ctx)
        self.rename_tab = RenameTab(ctx)
        self.settings_tab = SettingsTab(ctx)
        self.tabs.addTab(self.transcribe_tab, "语音转文字")
        self.tabs.addTab(self.correction_tab, "文本校正")
        self.tabs.addTab(self.rename_tab, "批量重命名")
        self.tabs.addTab(self.settings_tab, "设置")
        self.setCentralWidget(self.tabs)
        self._restore_ui_state()

        self.count_label = QLabel("")
        self.statusBar().addPermanentWidget(self.count_label)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self.refresh_all)

        bridge.tasks_changed.connect(self._schedule_refresh)
        bridge.notification.connect(self._show_notification)
        self.settings_tab.settings_saved.connect(self._on_settings_saved)
        self.correction_tab.model_changed.connect(self.settings_tab.sync_active_profile)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # 定时兜底刷新，保证上传/轮询/流式进度无需点击其他控件也会更新
        self._auto_refresh_timer = QTimer(self)
        self._auto_refresh_timer.setInterval(1000)
        self._auto_refresh_timer.timeout.connect(self.refresh_all)
        self._auto_refresh_timer.start()
        self.refresh_all()

    # -- 刷新 -------------------------------------------------------------
    def _restore_ui_state(self) -> None:
        ui = self.ctx.settings.ui
        self.settings_tab.apply_ui_state(ui)
        self.rename_tab.apply_ui_state(ui)
        if ui.window_geometry:
            geometry = QByteArray.fromBase64(ui.window_geometry.encode("ascii"))
            if not geometry.isEmpty():
                self.restoreGeometry(geometry)
        self.tabs.setCurrentIndex(
            max(0, min(self.tabs.count() - 1, ui.active_tab))
        )

    def _capture_ui_state(self) -> None:
        ui = self.ctx.settings.ui
        self.settings_tab.capture_ui_state(ui)
        self.rename_tab.capture_ui_state(ui)
        ui.active_tab = self.tabs.currentIndex()
        ui.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        try:
            self.ctx.save_settings()
        except OSError as exc:
            log.warning("保存界面状态失败: %s", exc)

    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.transcribe_tab:
            # 从设置页切回时，先把防抖中的 ASR 参数落盘，保证下一次提交使用最新配置。
            self.settings_tab.flush_params()
        self.refresh_all()
        if self.tabs.widget(index) is self.rename_tab:
            self.rename_tab.refresh_history()

    def _schedule_refresh(self) -> None:
        self._refresh_timer.start()

    def refresh_all(self) -> None:
        self.transcribe_tab.refresh()
        self.correction_tab.refresh()
        self._update_counts()

    def _update_counts(self) -> None:
        parts = []
        for kind in (TaskKind.ASR, TaskKind.CORRECTION):
            counts = self.ctx.db.count_by_status(kind)
            active = sum(
                counts.get(status, 0)
                for status in (
                    TaskStatus.PENDING,
                    TaskStatus.UPLOADING,
                    TaskStatus.SUBMITTED,
                    TaskStatus.RUNNING,
                )
            )
            done = counts.get(TaskStatus.COMPLETED, 0)
            failed = counts.get(TaskStatus.FAILED, 0)
            label = "转写" if kind is TaskKind.ASR else "校正"
            parts.append(f"{label}：活动 {active} · 完成 {done} · 失败 {failed}")
        self.count_label.setText("    ".join(parts))

    def _on_settings_saved(self) -> None:
        self.correction_tab.reload_models()
        self._update_counts()

    def _show_notification(self, message: str, level: str = "info") -> None:
        self.statusBar().showMessage(message, 10000)

    def show_startup_message(self, text: str) -> None:
        if text:
            self.statusBar().showMessage(text, 15000)

    # -- 退出 -------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        manager = self.ctx.manager
        running = 0
        if manager is not None:
            running = manager.running_count(TaskKind.ASR) + manager.running_count(
                TaskKind.CORRECTION
            )
        if running:
            answer = QMessageBox.question(
                self,
                "退出 AudioScribe",
                f"还有 {running} 个任务正在执行。\n\n"
                "退出会中断本地任务：已提交的 ASR 任务会在下次启动时凭 task_id 恢复查询；"
                "LLM 任务会标记为失败并保留已接收内容，可在下次启动后手动重试。\n\n确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if manager is not None:
            manager.shutdown(wait=False)
        self.settings_tab.flush_params()
        self.settings_tab.flush_pending_prompt()
        self._capture_ui_state()
        self._auto_refresh_timer.stop()
        self._refresh_timer.stop()
        event.accept()
