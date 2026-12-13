"""设置页：ASR、LLM、输出目录、校正提示词、日志与工具。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import paths, prompts
from ..credentials import SOURCE_ENV, SOURCE_STORE
from ..logging_setup import prune_logs
from ..providers.asr import DashScopeAsrClient
from ..providers.asr_params import AsrParams
from ..providers.catalog import (
    ASR_MODEL_ID,
    ASR_PROVIDERS,
    PROVIDERS,
    asr_provider_info,
    provider_info,
)
from ..providers.llm import LlmClient
from ..services.model_refresh import fetch_models, model_choices
from ..settings import (
    MAX_CONCURRENCY,
    MAX_RETENTION_DAYS,
    MAX_UNDO_DEPTH,
    MIN_CONCURRENCY,
    MIN_UNDO_DEPTH,
    LlmProfile,
    UiSettings,
)
from .asr_params_panel import AsrParamsPanel
from .context import AppContext
from .qt_util import (
    AsyncCallManager,
    CollapsibleListBox,
    NoWheelComboBox,
    NoWheelSpinBox,
    ToggleRow,
    show_error,
    show_status_message,
    show_warning,
)


def _password_row(parent: QWidget) -> tuple[QHBoxLayout, QLineEdit, QToolButton]:
    layout = QHBoxLayout()
    edit = QLineEdit(parent)
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setPlaceholderText("留空表示不修改已保存的 Key")
    layout.addWidget(edit, 1)
    eye = QToolButton(parent)
    eye.setText("显示")
    eye.setCheckable(True)
    eye.toggled.connect(
        lambda checked: (
            eye.setText("隐藏" if checked else "显示"),
            edit.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password),
        )
    )
    layout.addWidget(eye)
    return layout, edit, eye


class SettingsTab(QWidget):
    settings_saved = Signal()

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._loading = False
        self._calls = AsyncCallManager(self)
        self._prompt_timer = QTimer(self)
        self._prompt_timer.setSingleShot(True)
        self._prompt_timer.setInterval(800)
        self._prompt_timer.timeout.connect(self._save_prompt_silently)
        self._current_profile_id: str | None = None

        self.asr_params_panel = AsrParamsPanel(ctx.settings.asr.params)
        self.asr_params_panel.params_changed.connect(self._on_asr_params_changed)
        self.asr_params_panel.layout_changed.connect(self._persist_ui_layout)

        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.addWidget(self._build_asr_group())
        outer.addWidget(self._build_llm_group())
        outer.addWidget(self._build_output_group())
        outer.addWidget(self._build_prompt_group())
        outer.addWidget(self._build_tools_group())
        outer.addStretch(1)

        save_row = QHBoxLayout()
        self.save_hint = QLabel("ASR 识别参数自动保存；其他设置修改后点击右侧按钮保存。")
        self.save_hint.setStyleSheet("color: #475467;")
        save_row.addWidget(self.save_hint, 1)
        self.save_button = QPushButton("保存设置")
        self.save_button.setProperty("accent", True)
        self.save_button.clicked.connect(self.save_all)
        save_row.addWidget(self.save_button)
        outer.addLayout(save_row)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        self.reload()

    # ==================================================================
    # 构建界面
    # ==================================================================
    @staticmethod
    def _wrap(layout) -> QWidget:
        widget = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(layout)
        return widget

    def _add_pair(self, grid: QGridLayout, row: int, col: int, label: str, widget: QWidget) -> None:
        grid.addWidget(QLabel(label), row, col)
        grid.addWidget(widget, row, col + 1)

    def _build_asr_group(self) -> QGroupBox:
        group = QGroupBox("ASR 设置")
        outer = QVBoxLayout(group)
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        self.asr_provider_combo = NoWheelComboBox()
        for info in ASR_PROVIDERS:
            self.asr_provider_combo.addItem(info.label, info.id)
        self.asr_provider_combo.currentIndexChanged.connect(self._on_asr_provider_changed)
        self._add_pair(grid, 0, 0, "服务商：", self.asr_provider_combo)
        self.asr_model_edit = QLineEdit(ASR_MODEL_ID)
        self.asr_model_edit.setReadOnly(True)
        self.asr_model_edit.setToolTip("模型由程序固定；识别参数在下方「启用 ASR 识别参数」中调整。")
        self._add_pair(grid, 0, 2, "模型：", self.asr_model_edit)

        base_row = QHBoxLayout()
        self.asr_base_edit = QLineEdit()
        self.asr_base_edit.setReadOnly(True)
        base_row.addWidget(self.asr_base_edit, 1)
        self.asr_base_override_check = QCheckBox("覆盖 Base URL")
        self.asr_base_override_check.toggled.connect(self._on_asr_base_override)
        base_row.addWidget(self.asr_base_override_check)
        grid.addWidget(QLabel("API 地址："), 1, 0)
        grid.addWidget(self._wrap(base_row), 1, 1, 1, 3)

        self.asr_source_combo = NoWheelComboBox()
        self.asr_source_combo.addItem("直接输入（凭据管理器）", SOURCE_STORE)
        self.asr_source_combo.addItem("使用环境变量", SOURCE_ENV)
        self.asr_source_combo.currentIndexChanged.connect(self._on_asr_source_changed)
        self._add_pair(grid, 2, 0, "凭据来源：", self.asr_source_combo)
        self.asr_cred_status = QLabel("")
        self.asr_cred_status.setWordWrap(True)
        self._add_pair(grid, 2, 2, "凭据状态：", self.asr_cred_status)

        key_layout, self.asr_key_edit, self.asr_key_eye = _password_row(self)
        self.asr_key_delete_button = QPushButton("删除已保存 Key")
        self.asr_key_delete_button.clicked.connect(self._delete_asr_key)
        key_layout.addWidget(self.asr_key_delete_button)
        self.asr_key_container = self._wrap(key_layout)
        self.asr_key_label = QLabel("API Key：")
        grid.addWidget(self.asr_key_label, 3, 0)
        grid.addWidget(self.asr_key_container, 3, 1, 1, 3)

        self.asr_env_label = QLabel("环境变量名：")
        self.asr_env_edit = QLineEdit()
        self.asr_env_edit.setPlaceholderText("环境变量名，例如 DASHSCOPE_API_KEY")
        grid.addWidget(self.asr_env_label, 4, 0)
        grid.addWidget(self.asr_env_edit, 4, 1, 1, 3)

        self.asr_spin = NoWheelSpinBox()
        self.asr_spin.setRange(MIN_CONCURRENCY, MAX_CONCURRENCY)
        self._add_pair(grid, 5, 0, "最大并发数：", self.asr_spin)
        test_row = QHBoxLayout()
        self.asr_test_button = QPushButton("测试 API 连通性")
        self.asr_test_button.clicked.connect(self._test_asr)
        test_row.addWidget(self.asr_test_button)
        self.asr_test_label = QLabel("")
        self.asr_test_label.setWordWrap(True)
        test_row.addWidget(self.asr_test_label, 1)
        grid.addWidget(QLabel("连通性："), 5, 2)
        grid.addWidget(self._wrap(test_row), 5, 3)

        params_hint = QLabel(
            "识别参数（语种、说话人分离、即时热词、上下文等）在下方配置，"
            "关闭启用开关时使用模型默认参数。"
        )
        params_hint.setWordWrap(True)
        params_hint.setStyleSheet("color: #475467;")
        grid.addWidget(params_hint, 6, 0, 1, 4)

        hint = QLabel(
            "北京地域如需业务空间专属域名，勾选“覆盖 Base URL”后填写 "
            "https://<业务空间ID>.cn-beijing.maas.aliyuncs.com/api/v1。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475467;")
        grid.addWidget(hint, 7, 0, 1, 4)
        outer.addWidget(grid_widget)

        line = QFrame(group)
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #eaecf0;")
        outer.addWidget(line)

        params_row = ToggleRow(group)
        params_row_layout = QHBoxLayout(params_row)
        params_row_layout.setContentsMargins(0, 0, 0, 0)
        self.asr_params_toggle = QToolButton(params_row)
        self.asr_params_toggle.setCheckable(True)
        self.asr_params_toggle.setChecked(self.ctx.settings.ui.asr_params_expanded)
        self.asr_params_toggle.setArrowType(
            Qt.ArrowType.DownArrow
            if self.ctx.settings.ui.asr_params_expanded
            else Qt.ArrowType.RightArrow
        )
        self.asr_params_toggle.setAutoRaise(True)
        self.asr_params_toggle.toggled.connect(self._update_asr_params_visible)
        params_row.clicked.connect(self.asr_params_toggle.toggle)
        params_row_layout.addWidget(self.asr_params_toggle)
        self.asr_params_check = QCheckBox("启用 ASR 识别参数", group)
        self.asr_params_check.setToolTip(
            "关闭时使用模型默认参数；下方设置会保留，但不会提交给 API。"
        )
        self.asr_params_check.toggled.connect(self._on_asr_params_enabled)
        params_row_layout.addWidget(self.asr_params_check)
        params_row_layout.addStretch(1)
        outer.addWidget(params_row)

        self.asr_params_panel.setVisible(self.ctx.settings.ui.asr_params_expanded)
        outer.addWidget(self.asr_params_panel)
        return group

    def _build_llm_group(self) -> QGroupBox:
        group = QGroupBox("LLM 设置")
        outer = QVBoxLayout(group)

        active_row = QHBoxLayout()
        active_row.addWidget(QLabel("当前使用模型："))
        self.active_combo = NoWheelComboBox()
        self.active_combo.setMinimumWidth(320)
        self.active_combo.currentIndexChanged.connect(self._on_active_changed)
        active_row.addWidget(self.active_combo)
        hint = QLabel("新加入校正队列的任务默认使用此模型。")
        hint.setStyleSheet("color: #475467;")
        active_row.addWidget(hint, 1)
        outer.addLayout(active_row)

        list_row = QHBoxLayout()
        self.profile_list = QListWidget()
        self.profile_box = CollapsibleListBox(
            self.profile_list,
            expanded_height=self.ctx.settings.ui.llm_config_expanded_height,
        )
        self.profile_box.layout_changed.connect(self._persist_ui_layout)
        self.profile_list.currentItemChanged.connect(self._on_profile_selected)
        list_row.addWidget(self.profile_box, 1)
        list_buttons = QVBoxLayout()
        self.llm_add_button = QPushButton("新增配置")
        self.llm_add_button.clicked.connect(self._add_profile)
        list_buttons.addWidget(self.llm_add_button)
        self.llm_delete_button = QPushButton("删除配置")
        self.llm_delete_button.clicked.connect(self._delete_profile)
        list_buttons.addWidget(self.llm_delete_button)
        list_buttons.addStretch(1)
        list_row.addLayout(list_buttons)
        outer.addLayout(list_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        self.llm_name_edit = QLineEdit()
        self._add_pair(grid, 0, 0, "配置名称：", self.llm_name_edit)
        self.llm_provider_combo = NoWheelComboBox()
        for info in PROVIDERS:
            self.llm_provider_combo.addItem(
                f"{info.label}（{info.default_api_base or '需填写地址'}）", info.id
            )
        self.llm_provider_combo.currentIndexChanged.connect(self._on_llm_provider_changed)
        self._add_pair(grid, 0, 2, "服务商：", self.llm_provider_combo)

        base_row = QHBoxLayout()
        self.llm_base_edit = QLineEdit()
        self.llm_base_edit.setReadOnly(True)
        base_row.addWidget(self.llm_base_edit, 1)
        self.llm_base_override_check = QCheckBox("覆盖 Base URL")
        self.llm_base_override_check.toggled.connect(self._on_llm_base_override)
        base_row.addWidget(self.llm_base_override_check)
        grid.addWidget(QLabel("API 地址："), 1, 0)
        grid.addWidget(self._wrap(base_row), 1, 1, 1, 3)

        self.llm_source_combo = NoWheelComboBox()
        self.llm_source_combo.addItem("直接输入（凭据管理器）", SOURCE_STORE)
        self.llm_source_combo.addItem("使用环境变量", SOURCE_ENV)
        self.llm_source_combo.currentIndexChanged.connect(self._on_llm_source_changed)
        self._add_pair(grid, 2, 0, "凭据来源：", self.llm_source_combo)
        self.llm_cred_status = QLabel("")
        self.llm_cred_status.setWordWrap(True)
        self._add_pair(grid, 2, 2, "凭据状态：", self.llm_cred_status)

        key_layout, self.llm_key_edit, self.llm_key_eye = _password_row(self)
        self.llm_key_delete_button = QPushButton("删除已保存 Key")
        self.llm_key_delete_button.clicked.connect(self._delete_llm_key)
        key_layout.addWidget(self.llm_key_delete_button)
        self.llm_key_container = self._wrap(key_layout)
        self.llm_key_label = QLabel("API Key：")
        grid.addWidget(self.llm_key_label, 3, 0)
        grid.addWidget(self.llm_key_container, 3, 1, 1, 3)

        self.llm_env_label = QLabel("环境变量名：")
        self.llm_env_edit = QLineEdit()
        self.llm_env_edit.setPlaceholderText("环境变量名，例如 OPENAI_API_KEY")
        grid.addWidget(self.llm_env_label, 4, 0)
        grid.addWidget(self.llm_env_edit, 4, 1, 1, 3)

        model_row = QHBoxLayout()
        self.llm_model_combo = NoWheelComboBox()
        self.llm_model_combo.setEditable(True)
        self.llm_model_combo.setMinimumWidth(300)
        if self.llm_model_combo.lineEdit() is not None:
            self.llm_model_combo.lineEdit().setPlaceholderText(
                "点击刷新模型列表，或手动输入 Model ID"
            )
        model_row.addWidget(self.llm_model_combo, 1)
        self.llm_refresh_button = QToolButton()
        self.llm_refresh_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload)
        )
        self.llm_refresh_button.setToolTip("刷新可用模型")
        self.llm_refresh_button.setAutoRaise(True)
        self.llm_refresh_button.clicked.connect(self._refresh_models)
        model_row.addWidget(self.llm_refresh_button)
        grid.addWidget(QLabel("Model ID："), 5, 0)
        grid.addWidget(self._wrap(model_row), 5, 1, 1, 3)
        self.llm_model_status = QLabel("")
        self.llm_model_status.setWordWrap(True)
        grid.addWidget(QLabel("模型列表："), 6, 0)
        grid.addWidget(self.llm_model_status, 6, 1, 1, 3)

        params_row = ToggleRow()
        params_row_layout = QHBoxLayout(params_row)
        params_row_layout.setContentsMargins(0, 0, 0, 0)
        self.llm_params_toggle = QToolButton(params_row)
        self.llm_params_toggle.setCheckable(True)
        self.llm_params_toggle.setChecked(self.ctx.settings.ui.llm_params_expanded)
        self.llm_params_toggle.setArrowType(
            Qt.ArrowType.DownArrow
            if self.ctx.settings.ui.llm_params_expanded
            else Qt.ArrowType.RightArrow
        )
        self.llm_params_toggle.setAutoRaise(True)
        self.llm_params_toggle.toggled.connect(self._update_llm_params_visible)
        params_row.clicked.connect(self.llm_params_toggle.toggle)
        params_row_layout.addWidget(self.llm_params_toggle)
        self.llm_params_check = QCheckBox("启用模型参数（默认不发送任何参数）")
        params_row_layout.addWidget(self.llm_params_check)
        params_row_layout.addStretch(1)
        grid.addWidget(params_row, 7, 0, 1, 4)

        self.llm_params_panel = QWidget()
        params_grid = QGridLayout(self.llm_params_panel)
        params_grid.setContentsMargins(0, 0, 0, 0)
        params_grid.setHorizontalSpacing(12)
        params_grid.setVerticalSpacing(4)
        for column in range(0, 8, 2):
            params_grid.setColumnStretch(column + 1, 1)

        self.llm_temperature_edit = QLineEdit()
        self.llm_temperature_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 0, 0, "temperature：", self.llm_temperature_edit)
        self.llm_top_p_edit = QLineEdit()
        self.llm_top_p_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 0, 2, "top_p：", self.llm_top_p_edit)
        self.llm_max_tokens_edit = QLineEdit()
        self.llm_max_tokens_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 0, 4, "max_tokens：", self.llm_max_tokens_edit)
        self.llm_seed_edit = QLineEdit()
        self.llm_seed_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 0, 6, "seed：", self.llm_seed_edit)

        self.llm_freq_edit = QLineEdit()
        self.llm_freq_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 1, 0, "frequency_penalty：", self.llm_freq_edit)
        self.llm_pres_edit = QLineEdit()
        self.llm_pres_edit.setPlaceholderText("默认不发送")
        self._add_pair(params_grid, 1, 2, "presence_penalty：", self.llm_pres_edit)
        self.llm_stop_edit = QLineEdit()
        self.llm_stop_edit.setPlaceholderText("多个用逗号分隔")
        self._add_pair(params_grid, 1, 4, "stop：", self.llm_stop_edit)
        self.llm_reasoning_combo = NoWheelComboBox()
        for value, label in (
            ("default", "默认（不发送）"),
            ("low", "低"),
            ("medium", "中"),
            ("high", "高"),
        ):
            self.llm_reasoning_combo.addItem(label, value)
        self._add_pair(params_grid, 1, 6, "推理强度：", self.llm_reasoning_combo)

        self.llm_custom_label = QLabel("自定义参数 JSON：")
        self.llm_extra_edit = QPlainTextEdit()
        self.llm_extra_edit.setMaximumHeight(64)
        self.llm_extra_edit.setPlaceholderText('例如 {"top_k": 20}；留空表示不发送')
        params_grid.addWidget(self.llm_custom_label, 2, 0)
        params_grid.addWidget(self.llm_extra_edit, 2, 1, 1, 7)
        grid.addWidget(self.llm_params_panel, 8, 0, 1, 4)
        self.llm_params_panel.setVisible(self.ctx.settings.ui.llm_params_expanded)

        self.llm_spin = NoWheelSpinBox()
        self.llm_spin.setRange(MIN_CONCURRENCY, MAX_CONCURRENCY)
        self._add_pair(grid, 9, 0, "最大并发数：", self.llm_spin)

        test_row = QHBoxLayout()
        self.llm_test_button = QPushButton("测试 API 连通性")
        self.llm_test_button.clicked.connect(self._test_llm)
        test_row.addWidget(self.llm_test_button)
        self.llm_test_label = QLabel("")
        self.llm_test_label.setWordWrap(True)
        test_row.addWidget(self.llm_test_label, 1)
        grid.addWidget(QLabel("连通性："), 10, 0)
        grid.addWidget(self._wrap(test_row), 10, 1, 1, 3)

        apply_button = QPushButton("应用此配置")
        apply_button.clicked.connect(self._apply_profile_editor)
        grid.addWidget(apply_button, 11, 0, 1, 4, alignment=Qt.AlignmentFlag.AlignRight)

        hint = QLabel(
            "联网搜索始终启用：模型按需使用服务商原生搜索工具；不支持搜索的模型会在执行历史中标记。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475467;")
        grid.addWidget(hint, 12, 0, 1, 4)
        outer.addLayout(grid)
        return group

    def _build_output_group(self) -> QGroupBox:
        group = QGroupBox("输出目录")
        form = QFormLayout(group)
        self.asr_dir_edit = QLineEdit()
        self.asr_dir_edit.setPlaceholderText(str(paths.DEFAULT_ASR_OUTPUT_DIR))
        self.correction_dir_edit = QLineEdit()
        self.correction_dir_edit.setPlaceholderText(str(paths.DEFAULT_CORRECTION_OUTPUT_DIR))
        for label, edit in (
            ("原始转写输出目录：", self.asr_dir_edit),
            ("校正结果输出目录：", self.correction_dir_edit),
        ):
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            browse = QPushButton("浏览…")
            browse.clicked.connect(lambda _checked=False, target=edit: self._browse_dir(target))
            row.addWidget(browse)
            form.addRow(label, row)
        hint = QLabel("留空表示使用 result/stt_raw 与 result/stt_fixed；两个目录可独立修改。")
        hint.setStyleSheet("color: #475467;")
        form.addRow(hint)
        return group

    def _build_prompt_group(self) -> QGroupBox:
        group = QGroupBox("校正提示词（全局）")
        layout = QVBoxLayout(group)
        self.prompt_custom_check = QCheckBox("启用自定义提示词（关闭时使用内置默认值）")
        self.prompt_custom_check.toggled.connect(self._on_prompt_toggle)
        layout.addWidget(self.prompt_custom_check)
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setMinimumHeight(220)
        self.prompt_edit.textChanged.connect(self._on_prompt_changed)
        layout.addWidget(self.prompt_edit)
        buttons = QHBoxLayout()
        self.prompt_save_button = QPushButton("保存提示词")
        self.prompt_save_button.clicked.connect(self._save_prompt_now)
        buttons.addWidget(self.prompt_save_button)
        reset_button = QPushButton("恢复默认值")
        reset_button.clicked.connect(self._reset_prompt)
        buttons.addWidget(reset_button)
        self.prompt_status = QLabel("")
        self.prompt_status.setStyleSheet("color: #475467;")
        buttons.addWidget(self.prompt_status, 1)
        layout.addLayout(buttons)
        hint = QLabel(f"自定义提示词保存在 {paths.PROMPT_PATH}；修改后自动保存。")
        hint.setStyleSheet("color: #475467;")
        layout.addWidget(hint)
        return group

    def _build_tools_group(self) -> QGroupBox:
        group = QGroupBox("日志与工具")
        form = QFormLayout(group)
        self.log_retention_spin = NoWheelSpinBox()
        self.log_retention_spin.setRange(0, MAX_RETENTION_DAYS)
        self.log_retention_spin.setSuffix(" 天")
        self.log_retention_spin.setSpecialValueText("永久保留")
        form.addRow("日志保留天数：", self.log_retention_spin)
        self.rename_depth_spin = NoWheelSpinBox()
        self.rename_depth_spin.setRange(MIN_UNDO_DEPTH, MAX_UNDO_DEPTH)
        self.rename_depth_spin.setSuffix(" 步")
        form.addRow("批量重命名撤销深度：", self.rename_depth_spin)
        buttons = QHBoxLayout()
        open_logs = QPushButton("打开日志目录")
        open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.LOGS_DIR))))
        buttons.addWidget(open_logs)
        buttons.addStretch(1)
        form.addRow("", buttons)
        hint = QLabel("日志按 2MB 轮转，并按保留天数清理；0 天表示不自动删除。")
        hint.setStyleSheet("color: #475467;")
        form.addRow(hint)
        return group

    # ==================================================================
    # ASR 交互
    # ==================================================================
    def _update_llm_params_visible(self, checked: bool) -> None:
        self.llm_params_panel.setVisible(checked)
        self.llm_params_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        if not self._loading:
            self._persist_ui_layout()

    def _on_asr_params_changed(self, params: AsrParams) -> None:
        self.ctx.settings.asr.params = params
        try:
            self.ctx.save_settings()
        except OSError as exc:
            self.asr_params_panel.mark_save_error(str(exc))
            show_error(self, "保存参数失败", f"无法写入配置文件：\n{exc}")
            return
        self.asr_params_panel.mark_saved()

    def _on_asr_params_enabled(self, checked: bool) -> None:
        if self._loading:
            return
        self.ctx.settings.asr.params_enabled = checked
        try:
            self.ctx.save_settings()
        except OSError as exc:
            show_error(self, "保存设置失败", f"无法写入配置文件：\n{exc}")

    def _update_asr_params_visible(self, checked: bool) -> None:
        self.asr_params_panel.setVisible(checked)
        self.asr_params_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        if not self._loading:
            self._persist_ui_layout()

    def flush_params(self) -> None:
        """保存参数面板中尚未落盘的防抖修改。"""
        self.asr_params_panel.flush()

    def apply_ui_state(self, ui: UiSettings) -> None:
        self._loading = True
        try:
            self.llm_params_toggle.setChecked(ui.llm_params_expanded)
            self.asr_params_toggle.setChecked(ui.asr_params_expanded)
            self.asr_params_panel.set_section_expanded(
                language=ui.asr_language_expanded,
                vocabulary=ui.asr_vocabulary_expanded,
                advanced=ui.asr_advanced_expanded,
            )
            self.profile_box.set_expanded_height(ui.llm_config_expanded_height)
            self.profile_box.set_collapsed(ui.llm_config_collapsed, save=False)
        finally:
            self._loading = False

    def capture_ui_state(self, ui: UiSettings) -> None:
        states = self.asr_params_panel.section_expanded()
        ui.asr_language_expanded = states["language"]
        ui.asr_vocabulary_expanded = states["vocabulary"]
        ui.asr_advanced_expanded = states["advanced"]
        ui.asr_params_expanded = self.asr_params_toggle.isChecked()
        ui.llm_params_expanded = self.llm_params_toggle.isChecked()
        ui.llm_config_collapsed = self.profile_box.is_collapsed()
        ui.llm_config_expanded_height = self.profile_box.expanded_height()

    def _persist_ui_layout(self) -> None:
        if self._loading:
            return
        self.capture_ui_state(self.ctx.settings.ui)
        try:
            self.ctx.save_settings()
        except OSError:
            pass

    def _on_asr_provider_changed(self) -> None:
        info = asr_provider_info(str(self.asr_provider_combo.currentData()))
        default = info.base_url if info else ""
        if not self.asr_base_override_check.isChecked():
            self.asr_base_edit.setText(default)
        if not self._loading:
            self._refresh_asr_status()
            self.asr_test_label.clear()

    def _on_asr_base_override(self, checked: bool) -> None:
        self.asr_base_edit.setReadOnly(not checked)
        if checked:
            self.asr_base_edit.setFocus()
        else:
            info = asr_provider_info(str(self.asr_provider_combo.currentData()))
            self.asr_base_edit.setText(info.base_url if info else "")

    def _on_asr_source_changed(self) -> None:
        source = str(self.asr_source_combo.currentData())
        is_env = source == SOURCE_ENV
        self.asr_env_label.setVisible(is_env)
        self.asr_env_edit.setVisible(is_env)
        self.asr_key_label.setVisible(not is_env)
        self.asr_key_container.setVisible(not is_env)
        if is_env and not self.asr_env_edit.text().strip():
            from ..credentials import DEFAULT_ENV_VARS

            self.asr_env_edit.setText(DEFAULT_ENV_VARS.get("bailian", "DASHSCOPE_API_KEY"))
        self._refresh_asr_status()

    def _asr_source(self) -> tuple[str, str]:
        return str(self.asr_source_combo.currentData()), self.asr_env_edit.text().strip()

    def _refresh_asr_status(self) -> None:
        provider = str(self.asr_provider_combo.currentData())
        source, env_var = self._asr_source()
        ref = f"asr:{provider}"
        info = self.ctx.credentials.describe(ref, source, env_var)
        self.asr_cred_status.setText(_credential_text(info))

    def _delete_asr_key(self) -> None:
        provider = str(self.asr_provider_combo.currentData())
        ref = f"asr:{provider}"
        if not self.ctx.credentials.has_secret(ref):
            show_warning(self, "删除 Key", "当前配置没有保存到凭据管理器的 Key。")
            return
        if not _confirm(self, "删除 Key", "确定要从系统凭据管理器删除该 ASR Key 吗？"):
            return
        self.ctx.credentials.delete(ref)
        self._refresh_asr_status()

    def _test_asr(self) -> None:
        source, env_var = self._asr_source()
        provider = str(self.asr_provider_combo.currentData())
        ref = f"asr:{provider}"
        typed_key = self.asr_key_edit.text().strip()
        base_url = self.asr_base_edit.text().strip()
        if not base_url and asr_provider_info(provider):
            base_url = asr_provider_info(provider).base_url

        def task() -> str:
            key = self.ctx.credentials.resolve(ref, source, env_var)
            if source == SOURCE_STORE and typed_key:
                key = typed_key
            if not key:
                raise RuntimeError("请先填写 API Key、保存 Key 或设置环境变量。")
            client = DashScopeAsrClient(key, base_url=base_url)
            try:
                return client.check_connection()
            finally:
                client.close()

        self.asr_test_button.setEnabled(False)
        self._set_label(self.asr_test_label, "测试中…", "muted")

        def ok(result: object) -> None:
            self.asr_test_button.setEnabled(True)
            self._set_label(self.asr_test_label, f"✓ {result}", "ok")

        def failed(message: str) -> None:
            self.asr_test_button.setEnabled(True)
            self._set_label(self.asr_test_label, f"✗ {message}", "error")

        self._calls.run(task, ok, failed)

    # ==================================================================
    # LLM 交互
    # ==================================================================
    def _current_profile(self) -> LlmProfile | None:
        if self._current_profile_id is None:
            return None
        return self.ctx.settings.profile_by_id(self._current_profile_id)

    def _on_llm_provider_changed(self) -> None:
        info = provider_info(str(self.llm_provider_combo.currentData()))
        default = info.default_api_base if info else ""
        requires_base = bool(info and info.requires_api_base)
        self.llm_base_override_check.setEnabled(not requires_base)
        if requires_base:
            self.llm_base_override_check.setChecked(True)
        if not self.llm_base_override_check.isChecked():
            self.llm_base_edit.setText(default)
        self.llm_base_edit.setReadOnly(not requires_base and not self.llm_base_override_check.isChecked())
        self._fill_model_choices()
        reasoning_enabled = bool(info and info.reasoning_mode != "none")
        self.llm_reasoning_combo.setEnabled(reasoning_enabled)
        if not self._loading:
            self._refresh_llm_status()
            self.llm_test_label.clear()

    def _on_llm_base_override(self, checked: bool) -> None:
        info = provider_info(str(self.llm_provider_combo.currentData()))
        readonly = not checked and not (info and info.requires_api_base)
        self.llm_base_edit.setReadOnly(readonly)
        if checked:
            self.llm_base_edit.setFocus()
        elif not (info and info.requires_api_base):
            self.llm_base_edit.setText(info.default_api_base if info else "")

    def _on_llm_source_changed(self) -> None:
        source = str(self.llm_source_combo.currentData())
        is_env = source == SOURCE_ENV
        self.llm_env_label.setVisible(is_env)
        self.llm_env_edit.setVisible(is_env)
        self.llm_key_label.setVisible(not is_env)
        self.llm_key_container.setVisible(not is_env)
        if is_env and not self.llm_env_edit.text().strip():
            info = provider_info(str(self.llm_provider_combo.currentData()))
            if info:
                from ..credentials import DEFAULT_ENV_VARS

                self.llm_env_edit.setText(DEFAULT_ENV_VARS.get(info.id, ""))
        self._refresh_llm_status()

    def _llm_source(self) -> tuple[str, str]:
        return str(self.llm_source_combo.currentData()), self.llm_env_edit.text().strip()

    def _refresh_llm_status(self) -> None:
        profile = self._current_profile()
        if profile is None:
            self.llm_cred_status.setText("—")
            return
        source, env_var = self._llm_source()
        info = self.ctx.credentials.describe(profile.credential_ref(), source, env_var)
        self.llm_cred_status.setText(_credential_text(info))

    def _fill_model_choices(self) -> None:
        profile = self._current_profile()
        current = self.llm_model_combo.currentText().strip()
        if profile is not None:
            choices = model_choices(profile)
        else:
            info = provider_info(str(self.llm_provider_combo.currentData()))
            choices = list(info.models) if info else []
        self.llm_model_combo.blockSignals(True)
        self.llm_model_combo.clear()
        self.llm_model_combo.addItems(choices)
        if current:
            self.llm_model_combo.setCurrentText(current)
        self.llm_model_combo.blockSignals(False)

    def _delete_llm_key(self) -> None:
        profile = self._current_profile()
        if profile is None:
            return
        if not self.ctx.credentials.has_secret(profile.credential_ref()):
            show_warning(self, "删除 Key", "当前配置没有保存到凭据管理器的 Key。")
            return
        if not _confirm(self, "删除 Key", "确定要从系统凭据管理器删除该配置的 Key 吗？"):
            return
        self.ctx.credentials.delete(profile.credential_ref())
        self._refresh_llm_status()

    def _refresh_models(self) -> None:
        profile = self._editor_profile()

        def task():
            source, env_var = self._llm_source()
            typed_key = self.llm_key_edit.text().strip()
            key = self.ctx.credentials.resolve(profile.credential_ref(), source, env_var)
            if source == SOURCE_STORE and typed_key:
                key = typed_key
            if not key:
                raise RuntimeError("请先填写 API Key、保存 Key 或设置环境变量。")
            return fetch_models(profile, key)

        self.llm_refresh_button.setEnabled(False)
        self.llm_model_status.setText("正在获取模型列表…")

        def ok(result: object) -> None:
            self.llm_refresh_button.setEnabled(True)
            model_result = result
            current = self.llm_model_combo.currentText().strip()
            self.llm_model_combo.blockSignals(True)
            self.llm_model_combo.clear()
            self.llm_model_combo.addItems(model_result.models)
            if current:
                self.llm_model_combo.setCurrentText(current)
            self.llm_model_combo.blockSignals(False)
            self.llm_model_status.setText(model_result.message)
            self.llm_model_status.setStyleSheet(
                "color: #475467;" if model_result.source == "provider" else "color: #b54708;"
            )

        def failed(message: str) -> None:
            self.llm_refresh_button.setEnabled(True)
            self.llm_model_status.setText(f"获取失败：{message}")
            self.llm_model_status.setStyleSheet("color: #b42318;")

        self._calls.run(task, ok, failed)

    def _test_llm(self) -> None:
        profile = self._editor_profile()

        def task() -> str:
            info = provider_info(profile.provider)
            if info is None:
                raise RuntimeError("请选择服务商。")
            if not profile.model.strip():
                raise RuntimeError("请填写 Model ID。")
            source, env_var = self._llm_source()
            typed_key = self.llm_key_edit.text().strip()
            key = self.ctx.credentials.resolve(profile.credential_ref(), source, env_var)
            if source == SOURCE_STORE and typed_key:
                key = typed_key
            if not key:
                raise RuntimeError("请先填写 API Key、保存 Key 或设置环境变量。")
            client = LlmClient(
                provider=info,
                model=profile.model,
                api_key=key,
                api_base=profile.client_api_base(),
                params=profile.params,
                timeout=60,
                num_retries=0,
            )
            result = client.check_connection()
            return str(result["model"])

        self.llm_test_button.setEnabled(False)
        self._set_label(self.llm_test_label, "测试中…", "muted")

        def ok(result: object) -> None:
            self.llm_test_button.setEnabled(True)
            self._set_label(self.llm_test_label, f"✓ 连接成功（{result}）", "ok")

        def failed(message: str) -> None:
            self.llm_test_button.setEnabled(True)
            self._set_label(self.llm_test_label, f"✗ {message}", "error")

        self._calls.run(task, ok, failed)

    def _editor_profile(self) -> LlmProfile:
        """把编辑器内容转成临时 LlmProfile（用于测试/刷新，不写入设置）。"""
        existing = self._current_profile()
        provider = str(self.llm_provider_combo.currentData())
        info = provider_info(provider)
        base_override = self.llm_base_override_check.isChecked() or bool(
            info and info.requires_api_base
        )
        source, env_var = self._llm_source()
        from ..settings import CredentialConfig

        return LlmProfile(
            id=existing.id if existing else "preview",
            name=self.llm_name_edit.text().strip(),
            provider=provider,
            model=self.llm_model_combo.currentText().strip(),
            base_url_override=base_override,
            api_base=self.llm_base_edit.text().strip(),
            credential=CredentialConfig(source=source, env_var=env_var),
            params=self._collect_llm_params(),
        )

    def _apply_profile_editor(self, *, quiet: bool = False, persist: bool = True) -> bool:
        profile = self._current_profile()
        if profile is None:
            return False
        provider = str(self.llm_provider_combo.currentData())
        info = provider_info(provider)
        model = self.llm_model_combo.currentText().strip()
        base_override = self.llm_base_override_check.isChecked() or bool(
            info and info.requires_api_base
        )
        api_base = self.llm_base_edit.text().strip()
        if info and info.requires_api_base and not api_base:
            show_warning(self, "保存配置", "自定义供应商必须填写 API 地址。")
            return False
        params = self._collect_llm_params()
        if params is None:
            return False
        source, env_var = self._llm_source()
        profile.name = self.llm_name_edit.text().strip() or (info.label if info else provider)
        profile.provider = provider
        profile.model = model
        profile.base_url_override = base_override
        profile.api_base = api_base
        profile.credential.source = source
        profile.credential.env_var = env_var
        profile.params = params
        if self._save_entered_key(profile.credential_ref(), source, self.llm_key_edit):
            self.llm_key_edit.clear()
        self._refresh_llm_status()
        self._refresh_profile_list(select_id=profile.id)
        self._refresh_active_combo()
        if persist:
            try:
                self.ctx.save_settings()
            except OSError as exc:
                show_error(self, "保存失败", f"无法写入配置文件：\n{exc}")
                return False
            self.settings_saved.emit()
            if not quiet:
                self.save_hint.setText("配置已保存到 userconfig。")
        elif not quiet:
            self.save_hint.setText("配置已应用，点击“保存设置”写入 userconfig。")
        return True

    def _collect_llm_params(self) -> dict | None:
        if not self.llm_params_check.isChecked():
            return {}
        params: dict = {}
        try:
            number = _optional_float(self.llm_temperature_edit.text(), "temperature", 0.0, 2.0)
            if number is not None:
                params["temperature"] = number
            number = _optional_float(self.llm_top_p_edit.text(), "top_p", 0.0, 1.0)
            if number is not None:
                params["top_p"] = number
            number = _optional_float(self.llm_freq_edit.text(), "frequency_penalty", -2.0, 2.0)
            if number is not None:
                params["frequency_penalty"] = number
            number = _optional_float(self.llm_pres_edit.text(), "presence_penalty", -2.0, 2.0)
            if number is not None:
                params["presence_penalty"] = number
            integer = _optional_int(self.llm_max_tokens_edit.text(), "max_tokens", 1, 10_000_000)
            if integer is not None:
                params["max_tokens"] = integer
            integer = _optional_int(self.llm_seed_edit.text(), "seed", 0, 2**31 - 1)
            if integer is not None:
                params["seed"] = integer
            stop = self.llm_stop_edit.text().strip()
            if stop:
                params["stop"] = stop
            reasoning = str(self.llm_reasoning_combo.currentData())
            if reasoning != "default":
                params["reasoning"] = reasoning
            extra = _parse_json_object(self.llm_extra_edit.toPlainText(), "自定义参数", self)
            if extra is None:
                return None
            if extra:
                params["extra"] = extra
        except ValueError as exc:
            show_warning(self, "参数错误", str(exc))
            return None
        return params

    # ==================================================================
    # 配置列表
    # ==================================================================
    def _refresh_active_combo(self) -> None:
        self.active_combo.blockSignals(True)
        self.active_combo.clear()
        for profile in self.ctx.settings.llm.profiles:
            self.active_combo.addItem(profile.display_name(), profile.id)
        index = self.active_combo.findData(self.ctx.settings.llm.active_profile_id)
        self.active_combo.setCurrentIndex(index if index >= 0 else 0)
        self.active_combo.blockSignals(False)

    def _refresh_profile_list(self, select_id: str | None = None) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for profile in self.ctx.settings.llm.profiles:
            item = QListWidgetItem(profile.display_name())
            item.setData(Qt.ItemDataRole.UserRole, profile.id)
            self.profile_list.addItem(item)
        self.profile_list.blockSignals(False)
        target = select_id or self._current_profile_id or self.ctx.settings.llm.active_profile_id
        for row in range(self.profile_list.count()):
            item = self.profile_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == target:
                self.profile_list.setCurrentRow(row)
                return
        if self.profile_list.count():
            self.profile_list.setCurrentRow(0)

    def _on_profile_selected(self, *_args) -> None:
        item = self.profile_list.currentItem()
        if item is None:
            return
        profile_id = item.data(Qt.ItemDataRole.UserRole)
        self._current_profile_id = profile_id
        profile = self.ctx.settings.profile_by_id(profile_id)
        if profile is None:
            return
        self._loading = True
        self.llm_name_edit.setText(profile.name)
        index = self.llm_provider_combo.findData(profile.provider)
        self.llm_provider_combo.setCurrentIndex(index if index >= 0 else 0)
        info = provider_info(profile.provider)
        self.llm_base_override_check.setChecked(profile.base_url_override)
        self.llm_base_edit.setText(profile.api_base or (info.default_api_base if info else ""))
        self.llm_base_edit.setReadOnly(
            not profile.base_url_override and not (info and info.requires_api_base)
        )
        self.llm_source_combo.setCurrentIndex(
            self.llm_source_combo.findData(profile.credential.source)
        )
        self.llm_env_edit.setText(profile.credential.env_var)
        self._fill_model_choices()
        self.llm_model_combo.setCurrentText(profile.model)
        self._load_llm_params(profile.params)
        self._on_llm_source_changed()
        self.llm_key_edit.clear()
        self._loading = False
        self._refresh_llm_status()

    def _load_llm_params(self, params: dict) -> None:
        self.llm_temperature_edit.setText(_format_number(params.get("temperature")))
        self.llm_top_p_edit.setText(_format_number(params.get("top_p")))
        self.llm_max_tokens_edit.setText(_format_number(params.get("max_tokens")))
        self.llm_seed_edit.setText(_format_number(params.get("seed")))
        self.llm_freq_edit.setText(_format_number(params.get("frequency_penalty")))
        self.llm_pres_edit.setText(_format_number(params.get("presence_penalty")))
        stop = params.get("stop")
        if isinstance(stop, list):
            stop = ", ".join(str(item) for item in stop)
        self.llm_stop_edit.setText(str(stop) if stop else "")
        index = self.llm_reasoning_combo.findData(str(params.get("reasoning", "default")))
        self.llm_reasoning_combo.setCurrentIndex(index if index >= 0 else 0)
        extra = params.get("extra")
        self.llm_extra_edit.setPlainText(
            json.dumps(extra, ensure_ascii=False, indent=2) if isinstance(extra, dict) and extra else ""
        )
        enabled = bool(
            {
                key: value
                for key, value in params.items()
                if not (key == "reasoning" and value == "default")
            }
        )
        self.llm_params_check.setChecked(enabled)

    def _on_active_changed(self) -> None:
        if self._loading:
            return
        profile_id = str(self.active_combo.currentData() or "")
        if profile_id:
            self.ctx.settings.llm.active_profile_id = profile_id

    def sync_active_profile(self) -> None:
        """校正页切换模型后，同步本页的“当前使用模型”。"""
        self._loading = True
        self._refresh_active_combo()
        self._loading = False

    def _add_profile(self) -> None:
        info = PROVIDERS[0]
        profile = LlmProfile(
            id=uuid.uuid4().hex[:8],
            name="新配置",
            provider=info.id,
            model="",
        )
        self.ctx.settings.llm.profiles.append(profile)
        self._refresh_profile_list(select_id=profile.id)
        self._refresh_active_combo()
        self.save_hint.setText("已新增配置，点击“保存设置”写入文件。")

    def _delete_profile(self) -> None:
        profile = self._current_profile()
        if profile is None:
            return
        if len(self.ctx.settings.llm.profiles) <= 1:
            show_warning(self, "删除配置", "至少需要保留一个模型配置。")
            return
        if not _confirm(self, "删除配置", f"确定要删除「{profile.display_name()}」吗？"):
            return
        self.ctx.settings.llm.profiles = [
            item for item in self.ctx.settings.llm.profiles if item.id != profile.id
        ]
        if self.ctx.settings.llm.active_profile_id == profile.id:
            self.ctx.settings.llm.active_profile_id = self.ctx.settings.llm.profiles[0].id
        self._current_profile_id = none_id = self.ctx.settings.llm.active_profile_id
        self._refresh_profile_list(select_id=none_id)
        self._refresh_active_combo()
        self.save_hint.setText("已删除配置，点击“保存设置”写入文件。")

    # ==================================================================
    # 提示词
    # ==================================================================
    def _on_prompt_toggle(self, checked: bool) -> None:
        self._loading = True
        if checked:
            self.prompt_edit.setReadOnly(False)
            self.prompt_edit.setStyleSheet("")
            self.prompt_edit.setPlainText(prompts.load_prompt())
            self.prompt_save_button.setEnabled(True)
        else:
            self.prompt_edit.setReadOnly(True)
            self.prompt_edit.setStyleSheet("background: #f2f4f7; color: #475467;")
            self.prompt_edit.setPlainText(prompts.DEFAULT_CORRECTION_PROMPT)
            self.prompt_save_button.setEnabled(False)
        self.prompt_status.setText("")
        self._loading = False

    def _on_prompt_changed(self) -> None:
        if self._loading or not self.prompt_custom_check.isChecked():
            return
        self.prompt_status.setText("编辑中…")
        self._prompt_timer.start()

    def _save_prompt_now(self) -> None:
        if not self.prompt_custom_check.isChecked():
            return
        self._prompt_timer.stop()
        content = self.prompt_edit.toPlainText()
        if not content.strip():
            show_warning(self, "保存提示词", "提示词不能为空。")
            return
        try:
            prompts.save_prompt(content)
        except OSError as exc:
            show_error(self, "保存失败", f"无法写入提示词文件：\n{exc}")
            return
        self._mark_prompt_saved("已保存")

    def _save_prompt_silently(self) -> None:
        if self._loading or not self.prompt_custom_check.isChecked():
            return
        content = self.prompt_edit.toPlainText()
        if not content.strip():
            self.prompt_status.setText("提示词为空，未保存")
            return
        try:
            prompts.save_prompt(content)
        except OSError:
            self.prompt_status.setText("自动保存失败")
            return
        self._mark_prompt_saved("已自动保存")

    def _mark_prompt_saved(self, prefix: str) -> None:
        self.prompt_status.setText(f"{prefix} {datetime.now().strftime('%H:%M:%S')}")

    def _reset_prompt(self) -> None:
        if not _confirm(self, "恢复默认提示词", "确定要恢复为默认校正提示词吗？当前修改会被覆盖。"):
            return
        content = prompts.reset_prompt()
        self._loading = True
        self.prompt_edit.setPlainText(content)
        self._loading = False
        self._mark_prompt_saved("已恢复默认并保存")

    def flush_pending_prompt(self) -> None:
        if self._prompt_timer.isActive():
            self._prompt_timer.stop()
            self._save_prompt_silently()

    # ==================================================================
    # 保存 / 加载
    # ==================================================================
    def reload(self) -> None:
        self._loading = True
        settings = self.ctx.settings

        index = self.asr_provider_combo.findData(settings.asr.provider)
        self.asr_provider_combo.setCurrentIndex(index if index >= 0 else 0)
        self.asr_base_override_check.setChecked(settings.asr.base_url_override)
        info = asr_provider_info(settings.asr.provider)
        self.asr_base_edit.setText(
            settings.asr.base_url if settings.asr.base_url_override else (info.base_url if info else "")
        )
        self.asr_base_edit.setReadOnly(not settings.asr.base_url_override)
        self.asr_source_combo.setCurrentIndex(
            self.asr_source_combo.findData(settings.asr.credential.source)
        )
        self.asr_env_edit.setText(settings.asr.credential.env_var)
        self.asr_spin.setValue(settings.asr.max_concurrency)
        self.asr_params_check.setChecked(settings.asr.params_enabled)
        self.asr_params_panel.set_params(settings.asr.params)
        self._on_asr_source_changed()

        self.llm_spin.setValue(settings.llm.max_concurrency)
        self._refresh_active_combo()
        self._refresh_profile_list()
        if self.profile_list.count():
            self._on_profile_selected()

        self.asr_dir_edit.setText(settings.output.asr_dir)
        self.correction_dir_edit.setText(settings.output.correction_dir)

        self.prompt_custom_check.setChecked(settings.prompt.use_custom)
        self._on_prompt_toggle(settings.prompt.use_custom)

        self.log_retention_spin.setValue(settings.logging.retention_days)
        self.rename_depth_spin.setValue(settings.rename.undo_depth)
        self._loading = False

    def save_all(self) -> None:
        self.asr_params_panel.flush()
        if not self._apply_profile_editor(quiet=True, persist=False):
            return
        settings = self.ctx.settings
        asr = settings.asr
        asr.provider = str(self.asr_provider_combo.currentData())
        asr.base_url_override = self.asr_base_override_check.isChecked()
        asr.base_url = self.asr_base_edit.text().strip() if asr.base_url_override else ""
        asr.credential.source, asr.credential.env_var = self._asr_source()
        asr.max_concurrency = self.asr_spin.value()
        # 识别参数（asr.params）由设置页内嵌的「ASR 识别参数」维护并即时保存，这里不覆盖。
        if self._save_entered_key(asr.credential_ref(), asr.credential.source, self.asr_key_edit):
            self.asr_key_edit.clear()

        settings.llm.max_concurrency = self.llm_spin.value()
        settings.llm.active_profile_id = str(self.active_combo.currentData() or settings.llm.active_profile_id)
        settings.output.asr_dir = self.asr_dir_edit.text().strip()
        settings.output.correction_dir = self.correction_dir_edit.text().strip()
        settings.prompt.use_custom = self.prompt_custom_check.isChecked()
        if settings.prompt.use_custom:
            self.flush_pending_prompt()
        settings.logging.retention_days = self.log_retention_spin.value()
        settings.rename.undo_depth = self.rename_depth_spin.value()

        for line_edit, label in (
            (self.asr_dir_edit, "原始转写输出目录"),
            (self.correction_dir_edit, "校正结果输出目录"),
        ):
            value = line_edit.text().strip()
            if value:
                try:
                    paths.resolve_directory(value, paths.RESULT_DIR).mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    show_error(self, "目录不可用", f"{label}无法创建或访问：\n{exc}")
                    return
        try:
            self.ctx.save_settings()
        except OSError as exc:
            show_error(self, "保存失败", f"无法写入配置文件：\n{exc}")
            return
        prune_logs(settings.logging.retention_days)
        self._refresh_asr_status()
        self._refresh_llm_status()
        self._refresh_profile_list()
        self._refresh_active_combo()
        self.save_hint.setText(f"已保存到 {paths.SETTINGS_PATH}")
        self.settings_saved.emit()
        show_status_message(self, "设置已保存", 6000)

    def _save_entered_key(self, ref: str, source: str, key_edit: QLineEdit) -> bool:
        if source != SOURCE_STORE:
            return False
        secret = key_edit.text().strip()
        if not secret:
            return False
        try:
            self.ctx.credentials.set_secret(ref, secret)
        except Exception as exc:  # noqa: BLE001 - keyring 后端差异
            show_error(self, "保存密钥失败", f"无法写入系统凭据管理器：\n{exc}")
            return False
        return True

    def _browse_dir(self, line_edit: QLineEdit) -> None:
        start = line_edit.text().strip() or str(paths.RESULT_DIR)
        directory = QFileDialog.getExistingDirectory(self, "选择输出目录", start)
        if directory:
            line_edit.setText(directory)

    @staticmethod
    def _set_label(label: QLabel, text: str, kind: str) -> None:
        colors = {"ok": "#067647", "error": "#b42318", "muted": "#475467"}
        label.setText(text)
        label.setStyleSheet(f"color: {colors.get(kind, '#475467')};")


def _credential_text(info) -> str:
    if not info.present:
        return f"未配置（{info.detail}）" if info.source == SOURCE_ENV else "未配置"
    return f"已配置（{info.detail} · {info.hint}）"


def _optional_float(text: str, name: str, minimum: float, maximum: float) -> float | None:
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _optional_int(text: str, name: str, minimum: int, maximum: int) -> int | None:
    text = text.strip()
    if not text:
        return None
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(f"{name} 必须是整数") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _parse_json_object(text: str, name: str, parent: QWidget | None = None) -> dict | None:
    text = text.strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        show_warning(parent, "参数错误", f"{name} 不是合法 JSON：{exc}")
        return None
    if not isinstance(value, dict):
        show_warning(parent, "参数错误", f"{name} 必须是 JSON 对象")
        return None
    return value


def _format_number(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _confirm(parent: QWidget, title: str, message: str) -> bool:
    answer = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes
