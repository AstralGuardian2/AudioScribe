"""ASR 参数设置面板（内嵌在设置页）。

职责仅限界面与交互：把 ``AsrParams`` 数据结构映射到控件，修改后发出 ``params_changed``，
由设置页负责持久化。这里不拼接 API JSON，也不直接调用云端接口；面板本身不做上下滚动，
由设置页统一滚动。
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRegularExpression, Qt, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..providers.asr_params import (
    LANGUAGE_PRESETS,
    LANGUAGES,
    MAX_CONTEXT_CHARS,
    MAX_LANGUAGE_HINTS,
    MAX_SUPER_WORDS,
    SPEAKER_COUNT_MAX,
    SPEAKER_COUNT_MIN,
    SUPER_WEIGHT,
    VOCABULARY_WEIGHTS,
    AsrParamError,
    AsrParams,
    SpecialWordFilter,
)
from .qt_util import NoWheelComboBox, confirm

HELP_STYLE = (
    "QToolButton { border: 1px solid #98a2b3; border-radius: 8px; color: #475467; "
    "font-weight: bold; padding: 0px; }"
)


def _help_button(tip: str, parent: QWidget | None = None) -> QToolButton:
    button = QToolButton(parent)
    button.setText("?")
    button.setToolTip(tip)
    button.setFixedSize(18, 18)
    button.setStyleSheet(HELP_STYLE)
    button.setCursor(Qt.CursorShape.WhatsThisCursor)
    return button


def _label_with_help(text: str, tip: str, parent: QWidget | None = None) -> QWidget:
    """参数名 + 右侧小问号；悬停问号显示官方解释。"""
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(QLabel(text, row))
    layout.addWidget(_help_button(tip, row))
    layout.addStretch(1)
    return row


def _section_toggle(text: str, parent: QWidget | None = None) -> QToolButton:
    button = QToolButton(parent)
    button.setText(text)
    button.setCheckable(True)
    button.setChecked(True)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setArrowType(Qt.ArrowType.DownArrow)
    button.setAutoRaise(True)
    return button


def _split_words(edit: QPlainTextEdit) -> list[str]:
    words: list[str] = []
    for line in edit.toPlainText().splitlines():
        word = line.strip()
        if word and word not in words:
            words.append(word)
    return words


class AsrParamsPanel(QWidget):
    """基础参数 + 可折叠高级参数。所有修改自动保存（由上层持久化）。"""

    params_changed = Signal(object)  # AsrParams
    layout_changed = Signal()

    def __init__(self, params: AsrParams, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._loading = True
        self._updating_vocabulary = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._commit)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)

        header = QHBoxLayout()
        hint = QLabel(
            "修改后自动保存；关闭上方「启用 ASR 识别参数」时，转写使用模型默认参数。",
            self,
        )
        hint.setStyleSheet("color: #475467;")
        hint.setWordWrap(True)
        header.addWidget(hint, 1)
        self.status_label = QLabel("", self)
        self.status_label.setStyleSheet("color: #067647;")
        header.addWidget(self.status_label)
        self.reset_button = QPushButton("恢复默认参数", self)
        self.reset_button.setToolTip("恢复为官方默认行为（语言中文+英文，其余参数不传递）。")
        self.reset_button.clicked.connect(self._reset)
        header.addWidget(self.reset_button)
        root_layout.addLayout(header)

        root_layout.addWidget(self._build_basic_group(self))
        root_layout.addWidget(self._build_advanced_group(self))

        self.set_params(params)
        self._loading = False

    # ==================================================================
    # 构建界面
    # ==================================================================
    def _build_basic_group(self, parent: QWidget) -> QGroupBox:
        group = QGroupBox("基础参数", parent)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)

        language_header_row = QHBoxLayout()
        self.language_toggle = _section_toggle("识别语言 language_hints", group)
        self.language_toggle.toggled.connect(self._on_language_section_toggled)
        language_header_row.addWidget(self.language_toggle)
        language_header_row.addWidget(
            _help_button(
                "指定待识别语言代码，最多 4 种；不设置时由模型自动识别。\n"
                "选择「自动识别」时不会向 API 传递 language_hints。默认选择中文 + 英文。\n"
                "语言代码与官方文档一致。",
                group,
            )
        )
        self.language_selection_label = QLabel("", group)
        self.language_selection_label.setStyleSheet("color: #475467;")
        language_header_row.addWidget(self.language_selection_label)
        language_header_row.addStretch(1)
        layout.addLayout(language_header_row)

        self.language_body = QWidget(group)
        language_layout = QVBoxLayout(self.language_body)
        language_layout.setContentsMargins(12, 0, 0, 0)
        language_layout.setSpacing(6)

        self.auto_language_check = QCheckBox("自动识别", self.language_body)
        self.auto_language_check.setToolTip("不向 API 传递 language_hints，由模型自动识别语种。")
        self.auto_language_check.toggled.connect(self._on_auto_language_toggled)
        language_layout.addWidget(self.auto_language_check)

        presets_row = QHBoxLayout()
        presets_row.addWidget(QLabel("快速选择：", self.language_body))
        self._preset_buttons: list[QPushButton] = []
        for label, codes in LANGUAGE_PRESETS:
            button = QPushButton(label, self.language_body)
            button.setToolTip(" + ".join(f"{name} {code}" for code, name in LANGUAGES if code in codes))
            button.clicked.connect(lambda _checked=False, value=codes: self._apply_preset(value))
            presets_row.addWidget(button)
            self._preset_buttons.append(button)
        presets_row.addStretch(1)
        language_layout.addLayout(presets_row)

        self.language_container = QWidget(self.language_body)
        grid = QGridLayout(self.language_container)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self._language_buttons: dict[str, QPushButton] = {}
        for index, (code, label) in enumerate(LANGUAGES):
            button = QPushButton(f"{label} {code}", self.language_container)
            button.setCheckable(True)
            button.setToolTip(f"语言代码：{code}")
            button.toggled.connect(
                lambda checked, value=code: self._on_language_toggled(value, checked)
            )
            grid.addWidget(button, index // 6, index % 6)
            self._language_buttons[code] = button
        language_layout.addWidget(self.language_container)
        self.language_hint = QLabel("", self.language_body)
        self.language_hint.setWordWrap(True)
        self.language_hint.setStyleSheet("color: #475467;")
        language_layout.addWidget(self.language_hint)
        layout.addWidget(self.language_body)

        diarization_label = _label_with_help(
            "说话人分离 diarization_enabled",
            "Filetrans 使用 diarization_enabled（不是同步 API 的 speaker_diarization_enabled）。\n"
            "开启后模型区分不同说话人，并在句级结果中返回 speaker_id。\n"
            "注意：仅支持单声道音频；建议音频时长不超过 2 小时，以降低失败或超时风险。",
            group,
        )
        layout.addWidget(diarization_label)
        self.diarization_check = QCheckBox("启用说话人分离", group)
        self.diarization_check.toggled.connect(self._on_diarization_toggled)
        layout.addWidget(self.diarization_check)
        self.diarization_hint = QLabel(
            "仅支持单声道音频，建议时长不超过 2 小时；开启后可设置预估说话人数。",
            group,
        )
        self.diarization_hint.setWordWrap(True)
        self.diarization_hint.setStyleSheet("color: #b54708;")
        layout.addWidget(self.diarization_hint)

        vocabulary_header_row = QHBoxLayout()
        self.vocabulary_toggle = _section_toggle("即时热词 vocabulary", group)
        self.vocabulary_toggle.toggled.connect(self._on_vocabulary_section_toggled)
        vocabulary_header_row.addWidget(self.vocabulary_toggle)
        vocabulary_header_row.addWidget(
            _help_button(
                "即时热词只对当前请求生效，无需预先创建词表。\n"
                "权重 1–5：数值越大，模型越倾向于输出该词。\n"
                "权重 50：超级热词，可显著提高召回率，最多 50 个。\n"
                "与预编译热词表 vocabulary_id 同时使用时系统会合并两类热词，合并上限 2000 个。\n"
                "热词配置会随参数保存，下次启动自动复用。",
                group,
            )
        )
        self.vocabulary_selection_label = QLabel("", group)
        self.vocabulary_selection_label.setStyleSheet("color: #475467;")
        vocabulary_header_row.addWidget(self.vocabulary_selection_label)
        vocabulary_header_row.addStretch(1)
        layout.addLayout(vocabulary_header_row)

        self.vocabulary_body = QWidget(group)
        vocabulary_layout = QVBoxLayout(self.vocabulary_body)
        vocabulary_layout.setContentsMargins(12, 0, 0, 0)
        vocabulary_layout.setSpacing(6)

        self.vocabulary_table = QTableWidget(0, 3, self.vocabulary_body)
        self.vocabulary_table.setHorizontalHeaderLabels(["热词", "权重", "操作"])
        self.vocabulary_table.verticalHeader().setVisible(False)
        self.vocabulary_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.vocabulary_table.setColumnWidth(1, 150)
        self.vocabulary_table.setColumnWidth(2, 70)
        self.vocabulary_table.horizontalHeader().setStretchLastSection(False)
        self.vocabulary_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.vocabulary_table.setMaximumHeight(150)
        self.vocabulary_table.itemChanged.connect(self._on_vocabulary_item_changed)
        vocabulary_layout.addWidget(self.vocabulary_table)

        vocabulary_row = QHBoxLayout()
        self.add_vocabulary_button = QPushButton("添加热词", self.vocabulary_body)
        self.add_vocabulary_button.clicked.connect(lambda: self._add_vocabulary_row("", 5))
        vocabulary_row.addWidget(self.add_vocabulary_button)
        vocabulary_row.addStretch(1)
        vocabulary_layout.addLayout(vocabulary_row)
        self.vocabulary_hint = QLabel(
            "权重 1–5 越大越倾向输出该词；50 为超级热词（最多 50 个）。"
            "热词自动保存，可长期复用。",
            self.vocabulary_body,
        )
        self.vocabulary_hint.setWordWrap(True)
        self.vocabulary_hint.setStyleSheet("color: #475467;")
        vocabulary_layout.addWidget(self.vocabulary_hint)
        layout.addWidget(self.vocabulary_body)
        return group

    def _build_advanced_group(self, parent: QWidget) -> QGroupBox:
        group = QGroupBox(parent)
        self.advanced_group = group
        group_layout = QVBoxLayout(group)
        group_layout.setContentsMargins(8, 6, 8, 8)
        group_layout.setSpacing(6)

        self.advanced_toggle = _section_toggle("高级参数", group)
        self.advanced_toggle.setChecked(False)
        self.advanced_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_toggle.toggled.connect(self._on_advanced_toggled)
        group_layout.addWidget(self.advanced_toggle)

        self.advanced_body = QWidget(group)
        form = QFormLayout(self.advanced_body)
        form.setContentsMargins(12, 4, 0, 0)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.keep_dialect_check = QCheckBox("保留方言表达（keep_dialect）", self.advanced_body)
        self.keep_dialect_check.toggled.connect(self._schedule)
        form.addRow(
            _label_with_help(
                "保留方言 keep_dialect",
                "仅 qwen-audio-3.1-asr-flash-filetrans 支持。\n"
                "开启时保留方言表达；关闭时按模型默认行为把方言转写为普通话，"
                "并且不会向 API 传递该参数。",
                self.advanced_body,
            ),
            self.keep_dialect_check,
        )

        channel_row = QHBoxLayout()
        self.channel_check = QCheckBox("指定音轨", self.advanced_body)
        self.channel_check.toggled.connect(self._on_channel_toggled)
        self.channel_edit = QLineEdit(self.advanced_body)
        self.channel_edit.setPlaceholderText("例如 0,1（逗号分隔，从 0 开始）")
        self.channel_edit.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"[0-9, ]*"), self.channel_edit)
        )
        self.channel_edit.setEnabled(False)
        self.channel_edit.textChanged.connect(self._schedule)
        self.channel_edit.editingFinished.connect(self._normalize_channel_text)
        channel_row.addWidget(self.channel_check)
        channel_row.addWidget(self.channel_edit, 1)
        form.addRow(
            _label_with_help(
                "音轨 channel_id",
                "指定要识别的音轨索引，从 0 开始；例如 0,1 表示前两个音轨（各音轨独立计费）。\n"
                "默认不传递该参数，模型按默认值 [0] 处理。",
                self.advanced_body,
            ),
            self._wrap_layout(channel_row),
        )

        self.vocabulary_id_edit = QLineEdit(self.advanced_body)
        self.vocabulary_id_edit.setPlaceholderText("预编译热词表 ID，留空则不传递")
        self.vocabulary_id_edit.textChanged.connect(self._schedule)
        form.addRow(
            _label_with_help(
                "预编译热词表 vocabulary_id",
                "需先在百炼控制台/接口创建热词表，识别时传入 ID 即可复用。\n"
                "为空时不传递该参数。可与即时热词 vocabulary 同时使用，系统会合并两类热词。",
                self.advanced_body,
            ),
            self.vocabulary_id_edit,
        )

        self.context_edit = QPlainTextEdit(self.advanced_body)
        self.context_edit.setPlaceholderText(
            "课程背景、专有名词、相关语义信息…（最多 400 字符，作为一条 user 消息传入）"
        )
        self.context_edit.setMaximumHeight(80)
        self.context_edit.textChanged.connect(self._on_context_changed)
        context_row = QVBoxLayout()
        context_row.setContentsMargins(0, 0, 0, 0)
        context_row.addWidget(self.context_edit)
        self.context_counter = QLabel(f"0/{MAX_CONTEXT_CHARS}", self.advanced_body)
        self.context_counter.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.context_counter.setStyleSheet("color: #475467;")
        context_row.addWidget(self.context_counter)
        form.addRow(
            _label_with_help(
                "上下文增强 context",
                "可填写课程背景、专有名词和语义信息，提高专有词汇识别准确率。\n"
                "官方限制：单条消息文本不超过 400 字符；为空时不传递。\n"
                "本程序按一条 user/input_text 消息构造 context。",
                self.advanced_body,
            ),
            self._wrap_layout(context_row),
        )

        filter_help = (
            "配置需要替换或移除的敏感词。\n"
            "官方行为：不传该参数时使用百炼预置敏感词表，并把匹配词替换为等长 *。\n"
            "本程序默认关闭系统预置词表（发送 system_reserved_filter=false），"
            "避免正常讲话内容被意外屏蔽；自定义替换/删除规则仍然生效。\n"
            "替换列表：命中词替换为等长 *；删除列表：命中词从结果中移除。"
        )
        filter_box = QGroupBox("敏感词过滤 special_word_filter", self.advanced_body)
        filter_layout = QVBoxLayout(filter_box)
        filter_layout.setContentsMargins(8, 6, 8, 6)
        self.system_filter_check = QCheckBox("同时使用系统预置敏感词表（默认关闭）", filter_box)
        self.system_filter_check.toggled.connect(self._schedule)
        filter_layout.addWidget(self.system_filter_check)

        lists_row = QHBoxLayout()
        signed_box = QVBoxLayout()
        signed_box.addWidget(QLabel("替换为等长 *（每行一个）", filter_box))
        self.signed_words_edit = QPlainTextEdit(filter_box)
        self.signed_words_edit.setPlaceholderText("例如：测试")
        self.signed_words_edit.setMaximumHeight(64)
        self.signed_words_edit.textChanged.connect(self._schedule)
        signed_box.addWidget(self.signed_words_edit)
        lists_row.addLayout(signed_box, 1)
        empty_box = QVBoxLayout()
        empty_box.addWidget(QLabel("从结果中删除（每行一个）", filter_box))
        self.empty_words_edit = QPlainTextEdit(filter_box)
        self.empty_words_edit.setPlaceholderText("例如：嗯、那个")
        self.empty_words_edit.setMaximumHeight(64)
        self.empty_words_edit.textChanged.connect(self._schedule)
        empty_box.addWidget(self.empty_words_edit)
        lists_row.addLayout(empty_box, 1)
        filter_layout.addLayout(lists_row)
        form.addRow(_label_with_help("敏感词过滤", filter_help, self.advanced_body), filter_box)

        self.speaker_row = QWidget(self.advanced_body)
        speaker_row = QHBoxLayout(self.speaker_row)
        speaker_row.setContentsMargins(0, 0, 0, 0)
        self.speaker_count_combo = NoWheelComboBox(self.speaker_row)
        self.speaker_count_combo.addItem("自动（由模型判断，不传递）", None)
        for count in range(SPEAKER_COUNT_MIN, SPEAKER_COUNT_MAX + 1):
            self.speaker_count_combo.addItem(str(count), count)
        self.speaker_count_combo.currentIndexChanged.connect(self._schedule)
        speaker_row.addWidget(self.speaker_count_combo)
        speaker_row.addWidget(
            QLabel(f"取值 {SPEAKER_COUNT_MIN}–{SPEAKER_COUNT_MAX}，仅作参考", self.speaker_row)
        )
        speaker_row.addStretch(1)
        self.speaker_label = _label_with_help(
            "预估说话人数 speaker_count",
            "仅在启用说话人分离（diarization_enabled=true）时生效。\n"
            f"可设置 {SPEAKER_COUNT_MIN}–{SPEAKER_COUNT_MAX}；默认不设置，由模型自动判断，"
            "该值仅作参考，实际人数可能不同。",
            self.advanced_body,
        )
        form.addRow(self.speaker_label, self.speaker_row)

        group_layout.addWidget(self.advanced_body)
        self.advanced_body.setVisible(False)
        return group

    @staticmethod
    def _wrap_layout(layout) -> QWidget:
        widget = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(layout)
        return widget

    # ==================================================================
    # 读取 / 写入配置
    # ==================================================================
    def set_params(self, params: AsrParams) -> None:
        self._loading = True
        try:
            self.auto_language_check.setChecked(not params.language_hints)
            for code, button in self._language_buttons.items():
                button.setChecked(code in params.language_hints)
            self.diarization_check.setChecked(params.diarization_enabled)
            index = self.speaker_count_combo.findData(params.speaker_count)
            self.speaker_count_combo.setCurrentIndex(max(index, 0))
            self.keep_dialect_check.setChecked(params.keep_dialect)
            self.channel_check.setChecked(params.channel_id is not None)
            self.channel_edit.setText(
                ", ".join(str(index) for index in params.channel_id)
                if params.channel_id
                else ""
            )
            self.vocabulary_id_edit.setText(params.vocabulary_id)
            self.context_edit.setPlainText(params.context)
            self.system_filter_check.setChecked(params.special_word_filter.system_reserved_filter)
            self.signed_words_edit.setPlainText("\n".join(params.special_word_filter.filter_with_signed))
            self.empty_words_edit.setPlainText("\n".join(params.special_word_filter.filter_with_empty))
            self._load_vocabulary(params.vocabulary)
        finally:
            self._loading = False
        self._update_language_state()
        self._update_speaker_visibility()
        self._update_vocabulary_summary()
        self.status_label.setText("")

    def current_params(self) -> AsrParams:
        context = self.context_edit.toPlainText().strip()
        return AsrParams(
            language_hints=[] if self.auto_language_check.isChecked() else self._selected_languages(),
            diarization_enabled=self.diarization_check.isChecked(),
            speaker_count=self.speaker_count_combo.currentData(),
            vocabulary=self._vocabulary(),
            vocabulary_id=self.vocabulary_id_edit.text().strip(),
            keep_dialect=self.keep_dialect_check.isChecked(),
            channel_id=self._channel_id(),
            context=context,
            special_word_filter=SpecialWordFilter(
                system_reserved_filter=self.system_filter_check.isChecked(),
                filter_with_signed=_split_words(self.signed_words_edit),
                filter_with_empty=_split_words(self.empty_words_edit),
            ),
        )

    def flush(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._commit()

    def mark_saved(self) -> None:
        self.status_label.setStyleSheet("color: #067647;")
        self.status_label.setText(f"已保存 {datetime.now().strftime('%H:%M:%S')}")

    def mark_save_error(self, message: str) -> None:
        self.status_label.setStyleSheet("color: #b42318;")
        self.status_label.setText(f"保存失败：{message}")

    # ==================================================================
    # 交互
    # ==================================================================
    def _schedule(self, *_args) -> None:
        if self._loading:
            return
        self._save_timer.start()

    def _commit(self) -> None:
        if self._loading:
            return
        self._save_timer.stop()
        try:
            params = self.current_params()
            params.validate()
        except AsrParamError as exc:
            self.mark_save_error(str(exc))
            return
        self.params_changed.emit(params)

    def _reset(self) -> None:
        if not confirm(
            self,
            "恢复默认参数",
            "确定恢复为默认 ASR 参数吗？\n"
            "默认：语言中文 + 英文；不传 channel_id / speaker_count / vocabulary_id / context；"
            "关闭系统预置敏感词过滤。",
        ):
            return
        self.set_params(AsrParams())
        self._commit()

    def _on_advanced_toggled(self, checked: bool) -> None:
        self.advanced_body.setVisible(checked)
        self.advanced_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self.layout_changed.emit()

    def _on_language_section_toggled(self, checked: bool) -> None:
        self.language_body.setVisible(checked)
        self.language_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self.layout_changed.emit()

    def _on_vocabulary_section_toggled(self, checked: bool) -> None:
        self.vocabulary_body.setVisible(checked)
        self.vocabulary_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self.layout_changed.emit()

    # -- UI 布局状态（退出时保存，启动时恢复） ---------------------------
    def set_section_expanded(
        self,
        *,
        language: bool,
        vocabulary: bool,
        advanced: bool,
    ) -> None:
        self.language_toggle.setChecked(bool(language))
        self.vocabulary_toggle.setChecked(bool(vocabulary))
        self.advanced_toggle.setChecked(bool(advanced))

    def section_expanded(self) -> dict[str, bool]:
        return {
            "language": self.language_toggle.isChecked(),
            "vocabulary": self.vocabulary_toggle.isChecked(),
            "advanced": self.advanced_toggle.isChecked(),
        }

    def _on_auto_language_toggled(self, _checked: bool) -> None:
        self._update_language_state()
        self._schedule()

    def _on_language_toggled(self, code: str, checked: bool) -> None:
        if self._loading:
            return
        if checked and len(self._selected_languages()) > MAX_LANGUAGE_HINTS:
            button = self._language_buttons[code]
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            self.language_hint.setText(
                f"最多选择 {MAX_LANGUAGE_HINTS} 种语言，已忽略「{dict(LANGUAGES)[code]} {code}」。"
            )
            self.language_hint.setStyleSheet("color: #b42318;")
            return
        self._update_language_state()
        self._schedule()

    def _apply_preset(self, codes: tuple[str, ...]) -> None:
        self._loading = True
        try:
            self.auto_language_check.setChecked(False)
            for code, button in self._language_buttons.items():
                button.setChecked(code in codes)
        finally:
            self._loading = False
        self._update_language_state()
        self._schedule()

    def _selected_languages(self) -> list[str]:
        return [
            code
            for code, button in self._language_buttons.items()
            if button.isChecked()
        ]

    def _update_language_state(self) -> None:
        auto = self.auto_language_check.isChecked()
        self.language_container.setEnabled(not auto)
        for button in self._preset_buttons:
            button.setEnabled(not auto)
        selected_codes = [] if auto else self._selected_languages()
        selected = len(selected_codes)
        if auto:
            current = "自动识别"
            self.language_hint.setText("不向 API 传递 language_hints，由模型自动识别语种。")
            self.language_hint.setStyleSheet("color: #475467;")
        elif selected == 0:
            current = "未选择（按自动识别处理）"
            self.language_hint.setText("未选择语言：等同于自动识别，不会传递 language_hints。")
            self.language_hint.setStyleSheet("color: #b54708;")
        else:
            current = "、".join(
                f"{dict(LANGUAGES)[code]} {code}" for code in selected_codes
            )
            self.language_hint.setText(
                f"已选 {selected}/{MAX_LANGUAGE_HINTS} 种语言，将作为 language_hints 传递。"
            )
            self.language_hint.setStyleSheet("color: #475467;")
        self.language_selection_label.setText(f"当前：{current}")

    def _on_diarization_toggled(self, _checked: bool) -> None:
        self._update_speaker_visibility()
        self._schedule()

    def _update_speaker_visibility(self) -> None:
        self.speaker_label.setVisible(self.diarization_check.isChecked())
        self.speaker_row.setVisible(self.diarization_check.isChecked())

    def _on_channel_toggled(self, checked: bool) -> None:
        self.channel_edit.setEnabled(checked)
        if not checked:
            self.channel_edit.clear()
        self._schedule()

    def _normalize_channel_text(self) -> None:
        channels = self._parse_channel_text()
        if channels is not None:
            self.channel_edit.setText(", ".join(str(index) for index in channels))

    def _parse_channel_text(self) -> list[int] | None:
        text = self.channel_edit.text().strip()
        if not text:
            return None
        values: list[int] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                index = int(part)
            except ValueError:
                return None
            if index < 0 or index in values:
                continue
            values.append(index)
        return values or None

    def _channel_id(self) -> list[int] | None:
        if not self.channel_check.isChecked():
            return None
        return self._parse_channel_text()

    def _on_context_changed(self) -> None:
        text = self.context_edit.toPlainText()
        if len(text) > MAX_CONTEXT_CHARS:
            text = text[:MAX_CONTEXT_CHARS]
            self.context_edit.blockSignals(True)
            self.context_edit.setPlainText(text)
            cursor = self.context_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.context_edit.setTextCursor(cursor)
            self.context_edit.blockSignals(False)
        self.context_counter.setText(f"{len(text)}/{MAX_CONTEXT_CHARS}")
        self._schedule()

    # -- 热词表 -----------------------------------------------------------
    def _load_vocabulary(self, vocabulary: dict[str, int]) -> None:
        self._updating_vocabulary = True
        try:
            self.vocabulary_table.setRowCount(0)
            for word, weight in vocabulary.items():
                self._add_vocabulary_row(word, weight, schedule=False)
        finally:
            self._updating_vocabulary = False
        self._update_vocabulary_summary()

    def _update_vocabulary_summary(self) -> None:
        vocabulary = self._vocabulary()
        count = len(vocabulary)
        super_count = sum(1 for weight in vocabulary.values() if weight == SUPER_WEIGHT)
        if not count:
            text = "当前：未添加热词"
        else:
            text = f"当前：{count} 个热词"
            if super_count:
                text += f"（其中超级热词 {super_count} 个）"
        self.vocabulary_selection_label.setText(text)

    def _add_vocabulary_row(self, word: str, weight: int, *, schedule: bool = True) -> None:
        self._updating_vocabulary = True
        try:
            row = self.vocabulary_table.rowCount()
            self.vocabulary_table.insertRow(row)
            self.vocabulary_table.setItem(row, 0, QTableWidgetItem(word))
            weight_combo = NoWheelComboBox(self.vocabulary_table)
            for value in VOCABULARY_WEIGHTS:
                label = f"{value}（超级热词）" if value == SUPER_WEIGHT else str(value)
                weight_combo.addItem(label, value)
            index = weight_combo.findData(weight)
            weight_combo.setCurrentIndex(index if index >= 0 else weight_combo.findData(5))
            weight_combo.currentIndexChanged.connect(
                lambda _index, combo=weight_combo: self._on_vocabulary_weight_changed(combo)
            )
            self.vocabulary_table.setCellWidget(row, 1, weight_combo)
            remove_button = QPushButton("删除", self.vocabulary_table)
            remove_button.clicked.connect(
                lambda _checked=False, button=remove_button: self._remove_vocabulary_row(button)
            )
            self.vocabulary_table.setCellWidget(row, 2, remove_button)
        finally:
            self._updating_vocabulary = False
        self._update_vocabulary_summary()
        if schedule:
            self._schedule()

    def _remove_vocabulary_row(self, button: QPushButton) -> None:
        for row in range(self.vocabulary_table.rowCount()):
            if self.vocabulary_table.cellWidget(row, 2) is button:
                self.vocabulary_table.removeRow(row)
                break
        self._update_vocabulary_summary()
        self._schedule()

    def _on_vocabulary_item_changed(self, _item: QTableWidgetItem) -> None:
        if self._updating_vocabulary or self._loading:
            return
        self._update_vocabulary_summary()
        self._schedule()

    def _on_vocabulary_weight_changed(self, combo: QComboBox) -> None:
        if self._updating_vocabulary or self._loading:
            return
        if combo.currentData() == SUPER_WEIGHT:
            super_count = sum(
                1
                for row in range(self.vocabulary_table.rowCount())
                if self._row_weight(row) == SUPER_WEIGHT
            )
            if super_count > MAX_SUPER_WORDS:
                combo.blockSignals(True)
                combo.setCurrentIndex(combo.findData(5))
                combo.blockSignals(False)
                self.vocabulary_hint.setText(
                    f"超级热词（权重 50）最多 {MAX_SUPER_WORDS} 个，已改回权重 5。"
                )
                self.vocabulary_hint.setStyleSheet("color: #b42318;")
                self._update_vocabulary_summary()
                return
        self._update_vocabulary_summary()
        self._schedule()

    def _row_weight(self, row: int) -> int:
        combo = self.vocabulary_table.cellWidget(row, 1)
        if isinstance(combo, QComboBox):
            value = combo.currentData()
            if isinstance(value, int):
                return value
        return 0

    def _vocabulary(self) -> dict[str, int]:
        vocabulary: dict[str, int] = {}
        for row in range(self.vocabulary_table.rowCount()):
            item = self.vocabulary_table.item(row, 0)
            word = item.text().strip() if item is not None else ""
            if not word:
                continue
            weight = self._row_weight(row)
            if weight:
                vocabulary[word] = weight
        return vocabulary
