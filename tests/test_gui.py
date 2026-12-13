"""GUI 冒烟测试：在 offscreen 模式下构建主窗口、筛选与添加任务。"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QItemSelectionModel, Qt

from audio_scribe.credentials import CredentialStore
from audio_scribe.database import Database
from audio_scribe.gui.context import AppContext
from audio_scribe.gui.main_window import GuiBridge, MainWindow
from audio_scribe.gui.rename_tab import RenameTab
from audio_scribe.gui.settings_tab import SettingsTab
from audio_scribe.models import TaskKind
from audio_scribe.providers.asr_params import AsrParams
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
    assert window.tabs.count() == 4
    assert [window.tabs.tabText(index) for index in range(4)] == [
        "语音转文字",
        "文本校正",
        "批量重命名",
        "设置",
    ]
    assert window.tabs.widget(2) is window.rename_tab
    assert window.tabs.widget(3) is window.settings_tab
    assert window.width() == 960 and window.height() == 600
    assert window.transcribe_tab.start_button.text() == "开始执行"
    assert window.transcribe_tab.refresh_button.text() == "刷新"
    assert window.transcribe_tab.table.rowCount() == 1
    assert window.correction_tab.table.rowCount() == 1
    assert window.correction_tab.model_combo.count() == len(settings.llm.profiles)
    assert window.rename_tab.files_table.rowCount() == 0
    assert window.settings_tab.profile_list.count() == len(settings.llm.profiles)
    assert window.settings_tab.asr_params_check.isChecked() is False
    assert window.settings_tab.asr_params_panel.isHidden() is False
    assert window.settings_tab.asr_params_panel.advanced_toggle.isChecked() is False
    assert hasattr(window.rename_tab, "files_handle")
    assert hasattr(window.rename_tab, "preview_bottom_handle")
    assert window.rename_tab.scroll.widgetResizable() is True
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


def test_asr_params_panel_language_limit_and_auto(qtbot) -> None:
    from audio_scribe.gui.asr_params_panel import AsrParamsPanel
    from audio_scribe.providers.asr_params import AsrParams

    panel = AsrParamsPanel(AsrParams())
    qtbot.addWidget(panel)
    panel.show()
    qtbot.wait(20)

    assert panel._language_buttons["zh"].isChecked()
    assert panel._language_buttons["en"].isChecked()
    panel._language_buttons["ja"].setChecked(True)
    panel._language_buttons["ko"].setChecked(True)
    assert panel.current_params().language_hints == ["zh", "en", "ja", "ko"]

    # 第 5 种语言被拒绝，并给出明确提示
    panel._language_buttons["fr"].setChecked(True)
    assert panel._language_buttons["fr"].isChecked() is False
    assert "最多选择 4 种语言" in panel.language_hint.text()
    assert panel.current_params().language_hints == ["zh", "en", "ja", "ko"]

    # 自动识别：不向 API 传递 language_hints
    panel.auto_language_check.setChecked(True)
    assert panel.current_params().language_hints == []
    assert panel._language_buttons["zh"].isEnabled() is False
    assert panel.language_selection_label.text() == "当前：自动识别"

    # 语言区块可收缩，收缩后仍显示当前选择
    panel.language_toggle.setChecked(False)
    assert panel.language_body.isVisible() is False
    assert "自动识别" in panel.language_selection_label.text()
    panel.language_toggle.setChecked(True)
    assert panel.language_body.isVisible() is True

    # 取消自动识别后恢复之前的选择
    panel.auto_language_check.setChecked(False)
    assert panel.current_params().language_hints == ["zh", "en", "ja", "ko"]
    assert "中文 zh" in panel.language_selection_label.text()
    panel.close()


def test_asr_params_panel_restore_defaults(qtbot, monkeypatch) -> None:
    from audio_scribe.gui import asr_params_panel
    from audio_scribe.gui.asr_params_panel import AsrParamsPanel
    from audio_scribe.providers.asr_params import AsrParams, SpecialWordFilter

    panel = AsrParamsPanel(
        AsrParams(
            language_hints=["ja"],
            diarization_enabled=True,
            speaker_count=3,
            vocabulary={"热词": 5},
            context="旧上下文",
        )
    )
    qtbot.addWidget(panel)
    panel.show()
    qtbot.wait(20)
    emitted: list[AsrParams] = []
    panel.params_changed.connect(emitted.append)
    monkeypatch.setattr(asr_params_panel, "confirm", lambda *args, **kwargs: True)

    panel.reset_button.click()
    assert panel.current_params() == AsrParams()
    assert emitted and emitted[-1] == AsrParams()
    assert panel.current_params().special_word_filter == SpecialWordFilter()
    panel.close()


def test_llm_config_box_collapse_and_drag(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    ctx = AppContext(
        settings=AppSettings.default(),
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    tab = SettingsTab(ctx)
    qtbot.addWidget(tab)
    tab.show()
    qtbot.wait(30)

    box = tab.profile_box
    assert box.is_collapsed() is False
    assert box.expanded_height() == 120
    assert box.list.height() == 120
    qtbot.mouseClick(box.bar, Qt.MouseButton.LeftButton)
    qtbot.wait(20)
    assert box.is_collapsed() is True
    assert box.list.height() == box._first_row_height()
    qtbot.mouseClick(box.bar, Qt.MouseButton.LeftButton)
    qtbot.wait(20)
    assert box.is_collapsed() is False
    assert box.list.height() == 120
    box._resize_by(40)
    assert box.expanded_height() == 160
    tab.close()
    db.close()


def test_rename_select_all_header_states(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    ctx = AppContext(
        settings=AppSettings.default(),
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    folder = tmp_path / "files"
    folder.mkdir()
    for name in ("a.mp3", "b.mp3", "c.mp3"):
        (folder / name).write_bytes(b"x")
    tab = RenameTab(ctx)
    qtbot.addWidget(tab)
    tab.show()
    tab._folder = folder
    tab._load_files()
    qtbot.wait(20)

    assert tab.select_all_check.checkState() == Qt.CheckState.Checked
    tab.files_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert tab.select_all_check.checkState() == Qt.CheckState.PartiallyChecked
    tab._toggle_all_selection()
    assert tab.select_all_check.checkState() == Qt.CheckState.Checked
    assert all(
        tab.files_table.item(row, 0).checkState() == Qt.CheckState.Checked
        for row in range(3)
    )
    tab._toggle_all_selection()
    assert tab.select_all_check.checkState() == Qt.CheckState.Unchecked
    assert all(
        tab.files_table.item(row, 0).checkState() == Qt.CheckState.Unchecked
        for row in range(3)
    )
    assert tab.select_all_check.geometry().x() > 0
    tab.close()
    db.close()


def test_ui_state_saved_on_close_and_restored(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    window = MainWindow(ctx, GuiBridge())
    qtbot.addWidget(window)
    window.show()
    window.tabs.setCurrentWidget(window.settings_tab)
    qtbot.wait(30)

    panel = window.settings_tab.asr_params_panel
    window.settings_tab.asr_params_check.setChecked(True)
    panel.set_section_expanded(language=False, vocabulary=False, advanced=True)
    window.settings_tab.profile_box.set_expanded_height(200)
    window.settings_tab.profile_box.set_collapsed(True)
    window.rename_tab.set_table_heights(330, 200)
    window.tabs.setCurrentWidget(window.rename_tab)
    qtbot.wait(30)
    window.close()
    db.close()

    loaded = AppSettings.load(tmp_path / "settings.json")
    assert loaded.asr.params_enabled is True
    assert loaded.ui.asr_language_expanded is False
    assert loaded.ui.asr_vocabulary_expanded is False
    assert loaded.ui.asr_advanced_expanded is True
    assert loaded.ui.llm_config_collapsed is True
    assert loaded.ui.llm_config_expanded_height == 200
    assert loaded.ui.rename_files_height == 330
    assert loaded.ui.rename_preview_height == 200
    assert loaded.ui.active_tab == 2
    assert loaded.ui.window_geometry

    db2 = Database(tmp_path / "app2.db")
    ctx2 = AppContext(
        settings=loaded,
        db=db2,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    window2 = MainWindow(ctx2, GuiBridge())
    qtbot.addWidget(window2)
    window2.show()
    qtbot.wait(40)
    assert window2.tabs.currentIndex() == 2
    restored = window2.settings_tab.asr_params_panel
    assert window2.settings_tab.asr_params_check.isChecked() is True
    assert restored.language_toggle.isChecked() is False
    assert restored.vocabulary_toggle.isChecked() is False
    assert restored.advanced_toggle.isChecked() is True
    assert window2.settings_tab.profile_box.is_collapsed() is True
    assert window2.settings_tab.profile_box.expanded_height() == 200
    assert window2.rename_tab.files_table.height() == 330
    assert window2.rename_tab.preview_table.height() == 200
    window2.close()
    db2.close()


def test_rename_tab_preview(qtbot, tmp_path: Path) -> None:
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

    tab = RenameTab(ctx)
    qtbot.addWidget(tab)
    tab.show()
    qtbot.wait(20)
    assert tab.scroll.widgetResizable() is True
    assert hasattr(tab, "files_handle")
    assert hasattr(tab, "preview_handle")
    assert hasattr(tab, "preview_bottom_handle")
    assert tab.files_table.height() == 260
    assert tab.preview_table.height() == 240
    tab.set_table_heights(300, 180)
    assert tab.files_table.height() == 300
    assert tab.preview_table.height() == 180
    tab.persist_layout()
    saved = AppSettings.load(tmp_path / "settings.json")
    assert saved.ui.rename_files_height == 300
    assert saved.ui.rename_preview_height == 180

    tab._folder = folder
    tab._load_files()
    assert tab.files_table.rowCount() == 2

    tab.prefix_row.mode_combo.setCurrentIndex(
        tab.prefix_row.mode_combo.findData(MODE_ADD)
    )
    tab.prefix_row.value_edit.setText("2026_")
    tab._preview()
    assert tab._plan is not None and tab._plan.ok
    assert tab.apply_button.isEnabled()
    assert tab.preview_table.rowCount() == 2
    tab.close()
    db.close()


def test_asr_params_in_settings_edit_persist_and_restart(qtbot, tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    settings = AppSettings.default()
    ctx = AppContext(
        settings=settings,
        db=db,
        credentials=CredentialStore(),
        settings_path=tmp_path / "settings.json",
    )
    window = MainWindow(ctx, GuiBridge())
    qtbot.addWidget(window)
    window.show()
    window.tabs.setCurrentWidget(window.settings_tab)
    qtbot.wait(50)

    panel = window.settings_tab.asr_params_panel
    assert panel.isVisible() is True
    window.settings_tab.asr_params_check.setChecked(True)
    qtbot.wait(20)
    assert panel.isVisible() is True
    assert panel.advanced_toggle.isChecked() is False
    assert panel.advanced_body.isVisible() is False
    panel.advanced_toggle.click()
    qtbot.wait(20)
    assert panel.advanced_body.isVisible() is True

    # 默认语言是中文 + 英文；再选日语（不超过 4 种）
    assert panel._language_buttons["zh"].isChecked()
    assert panel._language_buttons["en"].isChecked()
    panel._language_buttons["ja"].setChecked(True)
    assert panel.language_hint.text().startswith("已选 3/4")
    assert "日语 ja" in panel.language_selection_label.text()
    assert panel.auto_language_check.text() == "自动识别"

    panel.diarization_check.setChecked(True)
    panel.speaker_count_combo.setCurrentIndex(panel.speaker_count_combo.findData(3))
    panel.channel_check.setChecked(True)
    panel.channel_edit.setText("0, 1")
    panel.keep_dialect_check.setChecked(True)
    panel.vocabulary_id_edit.setText("vocab-1")
    panel.context_edit.setPlainText("课程背景：量子力学")
    panel.signed_words_edit.setPlainText("测试\n坏词")
    panel.empty_words_edit.setPlainText("嗯")
    panel.add_vocabulary_button.click()
    panel.vocabulary_table.item(0, 0).setText("璇枢")

    qtbot.wait(700)  # 自动保存有 400ms 防抖

    params = ctx.settings.asr.params
    assert params.language_hints == ["zh", "en", "ja"]
    assert params.diarization_enabled is True
    assert params.speaker_count == 3
    assert params.channel_id == [0, 1]
    assert params.keep_dialect is True
    assert params.vocabulary_id == "vocab-1"
    assert params.vocabulary == {"璇枢": 5}
    assert params.context == "课程背景：量子力学"
    assert params.special_word_filter.filter_with_signed == ["测试", "坏词"]
    assert params.special_word_filter.filter_with_empty == ["嗯"]

    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    saved_params = saved["asr"]["params"]
    assert saved["asr"]["params_enabled"] is True
    assert saved_params["language_hints"] == ["zh", "en", "ja"]
    assert saved_params["channel_id"] == [0, 1]
    assert saved_params["diarization_enabled"] is True
    assert saved_params["speaker_count"] == 3
    assert saved_params["vocabulary"] == {"璇枢": 5}
    assert saved_params["special_word_filter"]["system_reserved_filter"] is False

    # 切换到其他标签页再回来，界面设置仍然保留
    window.tabs.setCurrentWidget(window.transcribe_tab)
    qtbot.wait(20)
    window.tabs.setCurrentWidget(window.settings_tab)
    qtbot.wait(20)
    assert panel._language_buttons["ja"].isChecked()
    assert panel.speaker_count_combo.currentData() == 3
    assert panel.channel_edit.text() == "0, 1"
    assert panel.vocabulary_table.item(0, 0).text() == "璇枢"

    # 模拟重启：从 settings.json 重新加载
    restarted = AppSettings.load(tmp_path / "settings.json")
    assert restarted.asr.params == ctx.settings.asr.params
    assert restarted.asr.provider == "bailian_bj"

    # 参数保存后，即使设置页不显示也仍然用于后续转写
    window.tabs.setCurrentWidget(window.transcribe_tab)
    assert ctx.settings.asr.params.language_hints == ["zh", "en", "ja"]
    assert ctx.settings.asr.effective_params() == ctx.settings.asr.params

    # 关闭启用开关：参数保留，但实际转写回退到模型默认参数；面板显示状态独立
    window.tabs.setCurrentWidget(window.settings_tab)
    window.settings_tab.asr_params_check.setChecked(False)
    qtbot.wait(20)
    assert panel.isVisible() is True
    assert ctx.settings.asr.params_enabled is False
    assert ctx.settings.asr.effective_params() == AsrParams()
    assert ctx.settings.asr.params.language_hints == ["zh", "en", "ja"]

    # 折叠参数内容但保持启用：仍然提交参数
    window.settings_tab.asr_params_check.setChecked(True)
    window.settings_tab.asr_params_toggle.setChecked(False)
    qtbot.wait(20)
    assert panel.isVisible() is False
    assert ctx.settings.asr.params_enabled is True
    assert ctx.settings.asr.effective_params() == ctx.settings.asr.params

    window.close()
    db.close()
