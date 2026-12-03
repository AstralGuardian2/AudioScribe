"""日志保留天数清理测试。"""

from __future__ import annotations

import os
import time
from pathlib import Path

from audio_scribe import logging_setup


def test_prune_logs_removes_old_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(logging_setup.paths, "LOGS_DIR", tmp_path)
    old = tmp_path / "app.log.1"
    old.write_text("old", encoding="utf-8")
    recent = tmp_path / "app.log"
    recent.write_text("recent", encoding="utf-8")
    stale = time.time() - 10 * 86400
    os.utime(old, (stale, stale))

    removed = logging_setup.prune_logs(7)
    assert removed == 1
    assert not old.exists()
    assert recent.exists()


def test_prune_logs_zero_keeps_everything(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(logging_setup.paths, "LOGS_DIR", tmp_path)
    old = tmp_path / "app.log.1"
    old.write_text("old", encoding="utf-8")
    stale = time.time() - 100 * 86400
    os.utime(old, (stale, stale))
    assert logging_setup.prune_logs(0) == 0
    assert old.exists()
