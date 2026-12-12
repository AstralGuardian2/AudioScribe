"""界面统一配色与样式。

参考 ASR 参数设置的视觉语言：浅灰页面、白色卡片、细边框、中性文字色，
成功/警告/错误分别用绿/橙/红，主操作使用蓝色强调。集中在这里，避免各页面
继续散落不同的十六进制颜色。
"""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

TEXT = "#101828"
TEXT_SECONDARY = "#475467"
TEXT_MUTED = "#667085"
TEXT_DISABLED = "#98a2b3"
BORDER = "#d0d5dd"
BORDER_LIGHT = "#eaecf0"
SURFACE = "#ffffff"
BACKGROUND = "#f2f4f7"
PRIMARY = "#175cd3"
PRIMARY_HOVER = "#1249a8"
PRIMARY_SOFT = "#eff8ff"
PRIMARY_BORDER = "#84caff"
SUCCESS = "#067647"
WARNING = "#b54708"
ERROR = "#b42318"

APP_STYLESHEET = f"""
QMainWindow, QDialog {{
    background-color: {BACKGROUND};
}}
QWidget {{
    color: {TEXT};
}}
QTabWidget::pane {{
    border: 1px solid {BORDER_LIGHT};
    border-radius: 10px;
    background: {SURFACE};
    top: -1px;
}}
QTabBar::tab {{
    background: #e9edf3;
    color: {TEXT_SECONDARY};
    padding: 8px 22px;
    margin-right: 3px;
    border: 1px solid {BORDER_LIGHT};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}}
QTabBar::tab:selected {{
    background: {SURFACE};
    color: {TEXT};
    border-color: {BORDER};
}}
QTabBar::tab:hover:!selected {{
    background: #f2f4f7;
    color: {TEXT};
}}
QGroupBox {{
    background: {SURFACE};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 10px 8px 10px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: #344054;
}}
QLabel#sectionTitle {{
    color: {TEXT};
    font-size: 15px;
    font-weight: 600;
}}
QLabel#muted {{
    color: {TEXT_SECONDARY};
}}
QPushButton {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 5px 12px;
    color: #344054;
}}
QPushButton:hover {{
    background: #f9fafb;
    border-color: #98a2b3;
}}
QPushButton:pressed {{
    background: {BACKGROUND};
}}
QPushButton:checked {{
    background: {PRIMARY_SOFT};
    border-color: {PRIMARY_BORDER};
    color: {PRIMARY};
}}
QPushButton:disabled {{
    color: {TEXT_DISABLED};
    background: #f9fafb;
    border-color: {BORDER_LIGHT};
}}
QPushButton[accent="true"] {{
    background: {PRIMARY};
    border-color: {PRIMARY};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton[accent="true"]:hover {{
    background: {PRIMARY_HOVER};
    border-color: {PRIMARY_HOVER};
}}
QPushButton[accent="true"]:disabled {{
    background: #b2ccff;
    border-color: #b2ccff;
    color: #ffffff;
}}
QToolButton {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 2px 4px;
    color: #344054;
}}
QToolButton:hover {{
    background: #f2f4f7;
}}
QToolButton:pressed {{
    background: #eaecf0;
}}
QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: #b2ddff;
    selection-color: {TEXT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {PRIMARY_BORDER};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    background: #f9fafb;
    color: {TEXT_MUTED};
    border-color: {BORDER_LIGHT};
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QListWidget {{
    background: {SURFACE};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 6px;
    padding: 2px;
}}
QListWidget::item {{
    padding: 4px 6px;
    border-radius: 4px;
}}
QListWidget::item:selected {{
    background: {PRIMARY_SOFT};
    color: {PRIMARY};
}}
QTableWidget, QTableView {{
    background: {SURFACE};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    gridline-color: {BORDER_LIGHT};
    selection-background-color: {PRIMARY_SOFT};
    selection-color: {TEXT};
    alternate-background-color: #fcfcfd;
}}
QHeaderView::section {{
    background: #f9fafb;
    color: {TEXT_SECONDARY};
    padding: 6px;
    border: none;
    border-bottom: 1px solid {BORDER_LIGHT};
    font-weight: 600;
}}
QTableCornerButton::section {{
    background: #f9fafb;
    border: none;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 5px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #98a2b3;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER};
    border-radius: 5px;
    min-width: 24px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
QSplitter::handle {{
    background: {BORDER_LIGHT};
}}
QSplitter::handle:hover {{
    background: {BORDER};
}}
QSplitter::handle:vertical {{
    height: 6px;
}}
QMenu {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 24px 6px 12px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background: {PRIMARY_SOFT};
    color: {PRIMARY};
}}
QStatusBar {{
    background: {SURFACE};
    border-top: 1px solid {BORDER_LIGHT};
    color: {TEXT_SECONDARY};
}}
QToolTip {{
    background: {TEXT};
    color: #ffffff;
    border: none;
    padding: 6px;
}}
QCheckBox {{
    spacing: 6px;
}}
QCheckBox:disabled {{
    color: {TEXT_DISABLED};
}}
"""


def apply_theme(app: QApplication) -> None:
    """应用全局配色；重复调用是安全的。"""
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)
