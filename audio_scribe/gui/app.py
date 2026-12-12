"""GUI 启动：构建上下文、任务管理器与主窗口。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .. import paths, prompts
from ..credentials import CredentialStore
from ..database import Database
from ..logging_setup import get_logger, prune_logs, setup_logging
from ..services.asr_service import AsrTaskRunner
from ..services.correction_service import CorrectionTaskRunner
from ..services.task_manager import TaskManager
from ..settings import AppSettings
from .context import AppContext
from .main_window import GuiBridge, MainWindow
from .theme import apply_theme

log = get_logger("gui")


def create_application(argv: list[str] | None = None) -> tuple[QApplication, MainWindow, str]:
    """创建 QApplication、任务管理器与主窗口，并启动调度。"""
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("AudioScribe")
    app.setApplicationDisplayName("AudioScribe")
    app.setOrganizationName("AudioScribe")
    font = app.font()
    font.setFamily("Microsoft YaHei UI")
    app.setFont(font)
    apply_theme(app)

    paths.ensure_directories()
    prompts.ensure_default_prompt()
    setup_logging()
    settings = AppSettings.load()
    prune_logs(settings.logging.retention_days)
    db = Database(paths.DB_PATH)
    resumed, failed_asr, failed_correction = db.reset_interrupted()
    log.info(
        "启动恢复：ASR 恢复查询 %s，ASR 失败 %s，LLM 失败 %s",
        resumed,
        failed_asr,
        failed_correction,
    )

    ctx = AppContext(settings=settings, db=db, credentials=CredentialStore())
    bridge = GuiBridge()

    asr_runner = AsrTaskRunner(
        db,
        settings_provider=lambda: ctx.settings,
        enqueue_correction=lambda path: ctx.manager.enqueue_transcription_result(path),
    )
    correction_runner = CorrectionTaskRunner(
        db,
        settings_provider=lambda: ctx.settings,
    )
    manager = TaskManager(
        db,
        settings_provider=lambda: ctx.settings,
        asr_runner=asr_runner,
        correction_runner=correction_runner,
        listener=bridge,
        secret_collector=lambda: ctx.credentials.collect_secrets(
            ctx.settings.credential_refs()
        ),
    )
    ctx.manager = manager

    window = MainWindow(ctx, bridge)
    manager.start()

    messages = []
    if resumed:
        messages.append(f"已恢复 {resumed} 个 ASR 任务，继续查询云端结果（不会重复提交）")
    if failed_asr:
        messages.append(f"{failed_asr} 个 ASR 任务提交状态未知，已标记失败，请确认后手动重试")
    if failed_correction:
        messages.append(f"{failed_correction} 个校正任务因上次退出中断，已标记失败，可手动重试")
    return app, window, "；".join(messages)


def run_application() -> int:
    app, window, message = create_application()
    window.show()
    window.show_startup_message(message)
    return app.exec()
