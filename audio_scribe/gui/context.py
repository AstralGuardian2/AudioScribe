"""GUI 共享上下文。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..credentials import CredentialStore
from ..database import Database
from ..services.task_manager import TaskManager
from ..settings import AppSettings


@dataclass
class AppContext:
    settings: AppSettings
    db: Database
    credentials: CredentialStore
    settings_path: Path = paths.SETTINGS_PATH
    manager: TaskManager | None = None

    def save_settings(self) -> None:
        self.settings.save(self.settings_path)
