"""日志配置：按大小轮转、按保留天数清理，且绝不写入 API Key。"""

from __future__ import annotations

import logging
import time
from logging.handlers import RotatingFileHandler

from . import paths

_LOGGER_NAME = "audio_scribe"
_configured = False


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    global _configured
    logger = logging.getLogger(_LOGGER_NAME)
    if _configured:
        return logger

    paths.ensure_directories()
    logger.setLevel(level)
    logger.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        paths.LOG_PATH,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    _configured = True
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    base = logging.getLogger(_LOGGER_NAME)
    return base if not name else base.getChild(name)


def prune_logs(retention_days: int) -> int:
    """删除超过保留天数的日志文件；0 表示永久保留。返回删除数量。"""
    if retention_days <= 0:
        return 0
    cutoff = time.time() - retention_days * 86400
    removed = 0
    paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    for log_file in paths.LOGS_DIR.glob("app.log*"):
        try:
            if log_file.stat().st_mtime < cutoff:
                log_file.unlink()
                removed += 1
        except OSError:
            # 文件被占用或无权限时跳过，不中断启动
            continue
    if removed:
        get_logger("logging").info("已清理 %s 个超过 %s 天的日志文件", removed, retention_days)
    return removed
