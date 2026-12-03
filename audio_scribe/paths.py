"""项目内所有路径的唯一来源。

以包所在目录的上一级作为项目根目录，因此程序行为不依赖终端当前工作目录。
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent

USERCONFIG_DIR = PROJECT_ROOT / "userconfig"
RESULT_DIR = PROJECT_ROOT / "result"
CACHE_DIR = PROJECT_ROOT / "cache"
LOGS_DIR = PROJECT_ROOT / "logs"
DOCS_DIR = PROJECT_ROOT / "docs"

SETTINGS_PATH = USERCONFIG_DIR / "settings.json"
PROMPT_PATH = USERCONFIG_DIR / "correction_prompt.md"
MODELS_CACHE_PATH = USERCONFIG_DIR / "models_cache.json"

DB_PATH = CACHE_DIR / "app.db"
HISTORY_DIR = CACHE_DIR / "history"
ASR_HISTORY_DIR = HISTORY_DIR / "asr"
CORRECTION_HISTORY_DIR = HISTORY_DIR / "correction"
TEMP_DIR = CACHE_DIR / "temp"
LOG_PATH = LOGS_DIR / "app.log"

# 默认输出：原始转写与校正结果分目录存放
DEFAULT_ASR_OUTPUT_DIR = RESULT_DIR / "stt_raw"
DEFAULT_CORRECTION_OUTPUT_DIR = RESULT_DIR / "stt_fixed"

REQUIRED_DIRS = (
    USERCONFIG_DIR,
    RESULT_DIR,
    DEFAULT_ASR_OUTPUT_DIR,
    DEFAULT_CORRECTION_OUTPUT_DIR,
    CACHE_DIR,
    LOGS_DIR,
    HISTORY_DIR,
    TEMP_DIR,
)


def ensure_directories() -> None:
    """首次启动或用户删除 cache 后重建运行目录。"""
    for directory in REQUIRED_DIRS:
        directory.mkdir(parents=True, exist_ok=True)
    for directory in (ASR_HISTORY_DIR, CORRECTION_HISTORY_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def resolve_directory(raw: str | Path | None, fallback: Path) -> Path:
    """把设置中的目录解析为绝对路径；空值或相对路径按项目根目录解释。"""
    if raw is None or str(raw).strip() == "":
        return fallback
    path = Path(str(raw).strip()).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()
