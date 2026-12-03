"""GUI 冒烟测试：在 offscreen 模式下构建主窗口、筛选与添加任务。"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QItemSelectionModel

from audio_scribe.credentials import CredentialStore
from audio_scribe.database import Database
from audio_scribe.gui.context import AppContext
from audio_scribe.gui.main_window import GuiBridge, MainWindow
from audio_scribe.gui.rename_dialog import RenameDialog
from audio_scribe.gui.settings_tab import SettingsTab
from audio_scribe.models import TaskKind
from audio_scribe.services.renamer import MODE_ADD
from audio_scribe.services.task_manager import TaskManager
from audio_scribe.settings import AppSettings


class _NoopRunner:
    def run(self, task, control) -> None:  # pragma: no cover - 不执行任务
        return None


def test_main_window_builds(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    settings.output.asr_dir = str(tmp_path / "result" / "stt_raw")
    settings.output.correction_dir = str(tmp_path / "result" / "stt_fixed")
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    manager = TaskManager(
        db,
        settings_provider=lambda: ctx.settings,
        asr_runner=_NoopRunner(),
        correction_runner=_NoopRunner(),
        listener=GuiBridge(),
        poll_interval=0.05,
    )
    ctx.manager = manager

    audio = tmp_path / "lecture.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 32)
    manager.add_asr_tasks([audio])
    markdown = tmp_path / "lecture_stt_raw.md"
    markdown.write_text("正文", encoding="utf-8")
    manager.add_correction_tasks([markdown])

    window = MainWindow(ctx, GuiBridge())
    qtbot.addWidget(window)
    window.show()
    qtbot.wait(50)

    assert "AudioScribe" in window.windowTitle()
    assert window.tabs.count() == 3
    assert window.width() == 960 and window.height() == 600
    assert window.rename_button.text() == "批量重命名"
    assert window.transcribe_tab.start_button.text() == "开始执行"
    assert window.transcribe_tab.refresh_button.text() == "刷新"
    assert window.transcribe_tab.table.rowCount() == 1
    assert window.correction_tab.table.rowCount() == 1
    assert window.correction_tab.model_combo.count() == len(settings.llm.profiles)
    assert window.settings_tab.profile_list.count() == len(settings.llm.profiles)
    assert window._auto_refresh_timer.isActive()
    assert window.settings_tab.llm_extra_edit.isVisible() is False
    assert window.settings_tab.llm_params_check.isChecked() is False
    assert db.list_tasks(TaskKind.ASR)

    # 双击单元格时发出 (task_id, column)，由页面决定打开详情还是输出目录
    from audio_scribe.gui.task_table import Column, TaskTable

    record = db.list_tasks(TaskKind.ASR)[0]
    probe = TaskTable([Column("文件名", 100, lambda task: task.file_name)])
    probe.refresh([record])
    activated: list[tuple[str, int]] = []
    probe.cell_activated.connect(lambda task_id, column: activated.append((task_id, column)))
    probe.cellDoubleClicked.emit(0, 4)
    assert activated == [(record.id, 4)]

    # 筛选：待处理
    window.transcribe_tab.filter_bar._select("pending")
    window.transcribe_tab.refresh()
    assert window.transcribe_tab.table.rowCount() == 1
    window.transcribe_tab.filter_bar._select("failed")
    window.transcribe_tab.refresh()
    assert window.transcribe_tab.table.rowCount() == 0

    # 通过界面添加文件走后台线程，不应阻塞
    extra = tmp_path / "lecture_02.mp3"
    extra.write_bytes(b"ID3" + b"\x01" * 32)
    window.transcribe_tab.filter_bar._select("all")
    window.transcribe_tab.add_paths([extra])
    qtbot.waitUntil(lambda: window.transcribe_tab.table.rowCount() == 2, timeout=5000)

    # 自动刷新（每秒）不能清掉多选
    table = window.transcribe_tab.table
    selection = table.selectionModel()
    selection.select(
        table.model().index(0, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    selection.select(
        table.model().index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert len(table.selected_task_ids()) == 2
    window.transcribe_tab.refresh()
    assert len(table.selected_task_ids()) == 2

    window.close()
    manager.shutdown(wait=False)
    db.close()


def test_settings_tab_saves_to_context_path(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    tab = SettingsTab(ctx)
    qtbot.addWidget(tab)
    tab.show()
    qtbot.wait(30)

    tab.asr_dir_edit.setText(str(tmp_path / "out_raw"))
    tab.correction_dir_edit.setText(str(tmp_path / "out_fixed"))
    tab.log_retention_spin.setValue(7)
    tab.rename_depth_spin.setValue(30)
    tab.save_all()

    assert (tmp_path / "settings.json").exists()
    assert ctx.settings.output.asr_dir == str(tmp_path / "out_raw")
    assert ctx.settings.logging.retention_days == 7
    assert ctx.settings.rename.undo_depth == 30
    tab.close()
    db.close()


def test_apply_profile_persists_settings(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    tab = SettingsTab(ctx)
    qtbot.addWidget(tab)
    tab.show()
    qtbot.wait(30)

    tab.llm_model_combo.setCurrentText("gemini-3.5-flash-lite")
    assert tab._apply_profile_editor() is True
    assert (tmp_path / "settings.json").exists()
    assert ctx.settings.llm.profiles[0].model == "gemini-3.5-flash-lite"
    tab.close()
    db.close()


def test_rename_dialog_preview(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "a.mp3").write_bytes(b"x")
    (folder / "b.md").write_text("x", encoding="utf-8")

    dialog = RenameDialog(ctx)
    qtbot.addWidget(dialog)
    dialog._folder = folder
    dialog._load_files()
    assert dialog.files_table.rowCount() == 2

    dialog.prefix_row.mode_combo.setCurrentIndex(
        dialog.prefix_row.mode_combo.findData(MODE_ADD)
    )
    dialog.prefix_row.value_edit.setText("2026_")
    dialog._preview()
    assert dialog._plan is not None and dialog._plan.ok
    assert dialog.apply_button.isEnabled()
    assert dialog.preview_table.rowCount() == 2
    dialog.close()
    db.close()
