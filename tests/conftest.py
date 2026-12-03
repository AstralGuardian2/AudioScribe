"""pytest 公共夹具：全部使用临时目录，不触碰真实的 userconfig/cache/result。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Callable

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from audio_scribe.database import Database  # noqa: E402
from audio_scribe.models import TaskKind, TaskRecord  # noqa: E402
from audio_scribe.settings import AppSettings  # noqa: E402


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture()
def settings(tmp_path: Path) -> AppSettings:
    config = AppSettings.default()
    config.output.asr_dir = str(tmp_path / "result" / "stt_raw")
    config.output.correction_dir = str(tmp_path / "result" / "stt_fixed")
    # 初始化不再预置模型；测试里给默认配置一个模型，便于跑执行流程
    config.llm.profiles[0].model = "gemini-3.8-flash"
    return config


@pytest.fixture()
def audio_file(tmp_path: Path) -> Path:
    path = tmp_path / "lecture_01.mp3"
    path.write_bytes(b"ID3" + b"\x00" * 2048)
    return path


@pytest.fixture()
def markdown_file(tmp_path: Path) -> Path:
    path = tmp_path / "lecture_01_stt_raw.md"
    path.write_text("# 转写正文\n\n这是测试内容。\n", encoding="utf-8")
    return path


def make_asr_task(db: Database, audio: Path, *, path: str | None = None) -> TaskRecord:
    return db.create_task(
        kind=TaskKind.ASR,
        source_path=path or str(audio),
        file_name=Path(path or audio).name,
        fingerprint="fingerprint-" + audio.name,
        file_size=1024,
    )


def wait_until(predicate: Callable[[], bool], timeout: float = 5.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("等待条件超时")
