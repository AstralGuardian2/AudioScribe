"""用户设置的读写与校验。

设置保存在 ``userconfig/settings.json``，只包含非敏感配置；API Key 通过
credentials 模块保存在系统凭据管理器或环境变量中。文件缺失、损坏或字段非法时
回退到默认值，保证程序始终可以启动。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths
from .credentials import DEFAULT_ENV_VARS, SOURCE_ENV, SOURCE_STORE
from .logging_setup import get_logger
from .providers.asr_params import AsrParams
from .providers.catalog import (
    ASR_DEFAULT_PROVIDER,
    ASR_MODEL_ID,
    PROVIDERS,
    asr_provider_info,
    provider_info,
)

log = get_logger("settings")

SETTINGS_VERSION = 5
# 从该版本起 params 使用 Qwen-Audio-ASR-Filetrans 结构；更早版本的 ASR 参数不迁移。
ASR_PARAMS_SETTINGS_VERSION = 3
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 8
MIN_RETENTION_DAYS = 0
MAX_RETENTION_DAYS = 365
MIN_UNDO_DEPTH = 1
MAX_UNDO_DEPTH = 100
DEFAULT_RETENTION_DAYS = 14
DEFAULT_UNDO_DEPTH = 20

DEFAULT_LLM_PARAMS: dict[str, Any] = {}


def asr_credential_ref(provider_id: str) -> str:
    return f"asr:{provider_id}"


def llm_credential_ref(profile_id: str) -> str:
    return f"llm:{profile_id}"


@dataclass
class CredentialConfig:
    source: str = SOURCE_STORE
    env_var: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "env_var": self.env_var}

    @classmethod
    def from_dict(cls, data: Any, provider: str) -> "CredentialConfig":
        data = data if isinstance(data, dict) else {}
        source = str(data.get("source", SOURCE_STORE)).strip()
        if source not in (SOURCE_STORE, SOURCE_ENV):
            source = SOURCE_STORE
        env_var = str(data.get("env_var", "") or "").strip()
        if source == SOURCE_ENV and not env_var:
            env_var = DEFAULT_ENV_VARS.get(provider, "")
        return cls(source=source, env_var=env_var)


@dataclass
class AsrSettings:
    provider: str = ASR_DEFAULT_PROVIDER
    base_url_override: bool = False
    base_url: str = ""
    credential: CredentialConfig = field(default_factory=CredentialConfig)
    model: str = ASR_MODEL_ID
    params: AsrParams = field(default_factory=AsrParams)
    params_enabled: bool = False
    max_concurrency: int = 2

    def resolved_base_url(self) -> str:
        info = asr_provider_info(self.provider)
        default = info.base_url if info else ""
        if self.base_url_override and self.base_url.strip():
            return self.base_url.strip()
        return default

    def credential_ref(self) -> str:
        return asr_credential_ref(self.provider)

    def effective_params(self) -> AsrParams:
        """实际提交给 API 的参数：开关关闭时不应用下方保存的识别参数。"""
        return self.params if self.params_enabled else AsrParams()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "base_url_override": self.base_url_override,
            "base_url": self.base_url,
            "credential": self.credential.to_dict(),
            "model": self.model,
            "params": self.params.to_dict(),
            "params_enabled": self.params_enabled,
            "max_concurrency": self.max_concurrency,
        }

    @classmethod
    def from_dict(cls, data: Any, *, version: int | None = None) -> "AsrSettings":
        data = data if isinstance(data, dict) else {}
        provider = str(data.get("provider", ASR_DEFAULT_PROVIDER)).strip()
        if asr_provider_info(provider) is None:
            provider = ASR_DEFAULT_PROVIDER
        # 旧版（qwen3-asr-flash-filetrans）的 params 字段与新模型不兼容，整体回退默认值。
        params_version = SETTINGS_VERSION if version is None else version
        params = (
            AsrParams()
            if params_version < ASR_PARAMS_SETTINGS_VERSION
            else AsrParams.from_dict(data.get("params"))
        )
        return cls(
            provider=provider,
            base_url_override=bool(data.get("base_url_override", False)),
            base_url=str(data.get("base_url", "") or "").strip(),
            credential=CredentialConfig.from_dict(data.get("credential"), provider),
            # 模型由程序固定，旧配置里的历史模型名不再沿用
            model=ASR_MODEL_ID,
            params=params,
            params_enabled=bool(data.get("params_enabled", False)),
            max_concurrency=_clamp(data.get("max_concurrency"), 2, MIN_CONCURRENCY, MAX_CONCURRENCY),
        )


@dataclass
class LlmProfile:
    id: str
    name: str
    provider: str
    model: str
    base_url_override: bool = False
    api_base: str = ""
    credential: CredentialConfig = field(default_factory=CredentialConfig)
    params: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_LLM_PARAMS))

    @property
    def info(self):
        return provider_info(self.provider)

    def resolved_api_base(self) -> str:
        info = self.info
        default = info.default_api_base if info else ""
        if self.base_url_override and self.api_base.strip():
            return self.api_base.strip()
        return default

    def client_api_base(self) -> str:
        """传给 LiteLLM 的 api_base。

        只有显式覆盖或自定义接口才传入；否则留空让 LiteLLM 使用它自己的默认地址。
        例如 Gemini 在显式传入默认域名时会走错版本/路由，导致 404。
        """
        info = self.info
        if self.base_url_override or (info and info.requires_api_base):
            return self.api_base.strip()
        return ""

    def credential_ref(self) -> str:
        return llm_credential_ref(self.id)

    def display_name(self) -> str:
        info = self.info
        provider_label = info.label if info else self.provider
        label = self.name.strip() or provider_label
        return f"{label} · {self.model}" if self.model else label

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "provider": self.provider,
            "model": self.model,
            "base_url_override": self.base_url_override,
            "api_base": self.api_base,
            "credential": self.credential.to_dict(),
            "params": self.params,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "LlmProfile":
        data = data if isinstance(data, dict) else {}
        provider = str(data.get("provider", "")).strip()
        info = provider_info(provider)
        model = str(data.get("model", "")).strip()
        raw_params = data.get("params") if isinstance(data.get("params"), dict) else {}
        params = {
            key: value
            for key, value in raw_params.items()
            if not (key == "reasoning" and value == "default")
        }
        return cls(
            id=str(data.get("id", "")).strip(),
            name=str(data.get("name", "")).strip() or (info.label if info else provider),
            provider=provider,
            model=model,
            base_url_override=bool(data.get("base_url_override", False)),
            api_base=str(data.get("api_base", "") or "").strip(),
            credential=CredentialConfig.from_dict(data.get("credential"), provider),
            params={**DEFAULT_LLM_PARAMS, **params},
        )


@dataclass
class LlmSettings:
    max_concurrency: int = 2
    active_profile_id: str = ""
    profiles: list[LlmProfile] = field(default_factory=list)

    def active_profile(self) -> LlmProfile:
        for profile in self.profiles:
            if profile.id == self.active_profile_id:
                return profile
        return self.profiles[0]

    def profile_by_id(self, profile_id: str | None) -> LlmProfile | None:
        return next((profile for profile in self.profiles if profile.id == profile_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_concurrency": self.max_concurrency,
            "active_profile_id": self.active_profile_id,
            "profiles": [profile.to_dict() for profile in self.profiles],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "LlmSettings":
        data = data if isinstance(data, dict) else {}
        profiles = _parse_profiles(data.get("profiles"))
        active_id = str(data.get("active_profile_id", "")).strip()
        if not any(profile.id == active_id for profile in profiles):
            active_id = profiles[0].id
        return cls(
            max_concurrency=_clamp(
                data.get("max_concurrency"), 2, MIN_CONCURRENCY, MAX_CONCURRENCY
            ),
            active_profile_id=active_id,
            profiles=profiles,
        )


@dataclass
class OutputSettings:
    asr_dir: str = ""
    correction_dir: str = ""

    def asr_path(self) -> Path:
        return paths.resolve_directory(self.asr_dir, paths.DEFAULT_ASR_OUTPUT_DIR)

    def correction_path(self) -> Path:
        return paths.resolve_directory(
            self.correction_dir, paths.DEFAULT_CORRECTION_OUTPUT_DIR
        )

    def to_dict(self) -> dict[str, str]:
        return {"asr_dir": self.asr_dir, "correction_dir": self.correction_dir}

    @classmethod
    def from_dict(cls, data: Any) -> "OutputSettings":
        data = data if isinstance(data, dict) else {}
        return cls(
            asr_dir=str(data.get("asr_dir", "") or "").strip(),
            correction_dir=str(data.get("correction_dir", "") or "").strip(),
        )


@dataclass
class PromptSettings:
    use_custom: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {"use_custom": self.use_custom}

    @classmethod
    def from_dict(cls, data: Any) -> "PromptSettings":
        data = data if isinstance(data, dict) else {}
        return cls(use_custom=bool(data.get("use_custom", True)))


@dataclass
class LoggingSettings:
    retention_days: int = DEFAULT_RETENTION_DAYS

    def to_dict(self) -> dict[str, int]:
        return {"retention_days": self.retention_days}

    @classmethod
    def from_dict(cls, data: Any) -> "LoggingSettings":
        data = data if isinstance(data, dict) else {}
        return cls(
            retention_days=_clamp(
                data.get("retention_days"),
                DEFAULT_RETENTION_DAYS,
                MIN_RETENTION_DAYS,
                MAX_RETENTION_DAYS,
            )
        )


@dataclass
class RenameSettings:
    undo_depth: int = DEFAULT_UNDO_DEPTH

    def to_dict(self) -> dict[str, int]:
        return {"undo_depth": self.undo_depth}

    @classmethod
    def from_dict(cls, data: Any) -> "RenameSettings":
        data = data if isinstance(data, dict) else {}
        return cls(
            undo_depth=_clamp(
                data.get("undo_depth"),
                DEFAULT_UNDO_DEPTH,
                MIN_UNDO_DEPTH,
                MAX_UNDO_DEPTH,
            )
        )


UI_MIN_TABLE_HEIGHT = 80
UI_MAX_TABLE_HEIGHT = 1000
DEFAULT_RENAME_FILES_HEIGHT = 260
DEFAULT_RENAME_PREVIEW_HEIGHT = 240


@dataclass
class UiSettings:
    """界面布局状态：每次变化保存，启动时恢复。"""

    window_geometry: str = ""
    active_tab: int = 0
    asr_language_expanded: bool = True
    asr_vocabulary_expanded: bool = True
    asr_advanced_expanded: bool = False
    asr_params_expanded: bool = True
    llm_params_expanded: bool = False
    llm_config_collapsed: bool = False
    llm_config_expanded_height: int = 120
    asr_config_collapsed: bool = False
    asr_config_expanded_height: int = 120
    rename_files_height: int = DEFAULT_RENAME_FILES_HEIGHT
    rename_preview_height: int = DEFAULT_RENAME_PREVIEW_HEIGHT

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_geometry": self.window_geometry,
            "active_tab": self.active_tab,
            "asr_language_expanded": self.asr_language_expanded,
            "asr_vocabulary_expanded": self.asr_vocabulary_expanded,
            "asr_advanced_expanded": self.asr_advanced_expanded,
            "asr_params_expanded": self.asr_params_expanded,
            "llm_params_expanded": self.llm_params_expanded,
            "llm_config_collapsed": self.llm_config_collapsed,
            "llm_config_expanded_height": self.llm_config_expanded_height,
            "asr_config_collapsed": self.asr_config_collapsed,
            "asr_config_expanded_height": self.asr_config_expanded_height,
            "rename_files_height": self.rename_files_height,
            "rename_preview_height": self.rename_preview_height,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "UiSettings":
        data = data if isinstance(data, dict) else {}
        return cls(
            window_geometry=str(data.get("window_geometry") or "")[:20000],
            active_tab=_clamp(data.get("active_tab"), 0, 0, 3),
            asr_language_expanded=bool(data.get("asr_language_expanded", True)),
            asr_vocabulary_expanded=bool(data.get("asr_vocabulary_expanded", True)),
            asr_advanced_expanded=bool(data.get("asr_advanced_expanded", False)),
            asr_params_expanded=bool(data.get("asr_params_expanded", True)),
            llm_params_expanded=bool(data.get("llm_params_expanded", False)),
            llm_config_collapsed=bool(data.get("llm_config_collapsed", False)),
            llm_config_expanded_height=_clamp(
                data.get("llm_config_expanded_height"), 120, 80, 400
            ),
            asr_config_collapsed=bool(data.get("asr_config_collapsed", False)),
            asr_config_expanded_height=_clamp(
                data.get("asr_config_expanded_height"), 120, 80, 400
            ),
            rename_files_height=_clamp(
                data.get("rename_files_height"),
                DEFAULT_RENAME_FILES_HEIGHT,
                UI_MIN_TABLE_HEIGHT,
                UI_MAX_TABLE_HEIGHT,
            ),
            rename_preview_height=_clamp(
                data.get("rename_preview_height"),
                DEFAULT_RENAME_PREVIEW_HEIGHT,
                UI_MIN_TABLE_HEIGHT,
                UI_MAX_TABLE_HEIGHT,
            ),
        )


@dataclass
class AppSettings:
    asr: AsrSettings = field(default_factory=AsrSettings)
    llm: LlmSettings = field(default_factory=LlmSettings)
    output: OutputSettings = field(default_factory=OutputSettings)
    prompt: PromptSettings = field(default_factory=PromptSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)
    rename: RenameSettings = field(default_factory=RenameSettings)
    ui: UiSettings = field(default_factory=UiSettings)

    # -- 派生值 -----------------------------------------------------------
    def active_profile(self) -> LlmProfile:
        return self.llm.active_profile()

    def profile_by_id(self, profile_id: str | None) -> LlmProfile | None:
        return self.llm.profile_by_id(profile_id)

    def asr_output_path(self) -> Path:
        return self.output.asr_path()

    def correction_output_path(self) -> Path:
        return self.output.correction_path()

    def credential_refs(self) -> list[tuple[str, str, str]]:
        """(ref, source, env_var) 列表，用于脱敏与状态展示。"""
        refs = [
            (
                self.asr.credential_ref(),
                self.asr.credential.source,
                self.asr.credential.env_var,
            )
        ]
        for profile in self.llm.profiles:
            refs.append(
                (
                    profile.credential_ref(),
                    profile.credential.source,
                    profile.credential.env_var,
                )
            )
        return refs

    # -- 序列化 -----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": SETTINGS_VERSION,
            "asr": self.asr.to_dict(),
            "llm": self.llm.to_dict(),
            "output": self.output.to_dict(),
            "prompt": self.prompt.to_dict(),
            "logging": self.logging.to_dict(),
            "rename": self.rename.to_dict(),
            "ui": self.ui.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AppSettings":
        data = data if isinstance(data, dict) else {}
        try:
            version = int(data.get("version", SETTINGS_VERSION))
        except (TypeError, ValueError):
            version = SETTINGS_VERSION
        return cls(
            asr=AsrSettings.from_dict(data.get("asr"), version=version),
            llm=LlmSettings.from_dict(data.get("llm")),
            output=OutputSettings.from_dict(data.get("output")),
            prompt=PromptSettings.from_dict(data.get("prompt")),
            logging=LoggingSettings.from_dict(data.get("logging")),
            rename=RenameSettings.from_dict(data.get("rename")),
            ui=UiSettings.from_dict(data.get("ui")),
        )

    @classmethod
    def default(cls) -> "AppSettings":
        llm = LlmSettings(profiles=default_profiles())
        llm.active_profile_id = llm.profiles[0].id if llm.profiles else ""
        return cls(llm=llm)

    # -- 读写 -------------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None) -> "AppSettings":
        target = path or paths.SETTINGS_PATH
        if not target.exists():
            settings = cls.default()
            try:
                settings.save(target)
            except OSError as exc:
                log.warning("无法写入默认设置文件 %s: %s", target, exc)
            return settings
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            loaded = cls.from_dict(data)
            if not loaded.llm.profiles:
                loaded.llm = cls.default().llm
            return loaded
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            log.error("读取设置文件失败，将使用默认设置: %s", exc)
            _backup_corrupt_file(target)
            settings = cls.default()
            try:
                settings.save(target)
            except OSError as save_exc:
                log.warning("无法写入默认设置文件 %s: %s", target, save_exc)
            return settings

    def save(self, path: Path | None = None) -> None:
        target = path or paths.SETTINGS_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(payload + "\n", encoding="utf-8")
        os.replace(temporary, target)


def default_profiles() -> list[LlmProfile]:
    profiles: list[LlmProfile] = []
    for info in PROVIDERS:
        if info.requires_api_base:
            continue
        profiles.append(
            LlmProfile(
                id=info.id,
                name=info.label,
                provider=info.id,
                model="",
                params=dict(DEFAULT_LLM_PARAMS),
            )
        )
    return profiles


def _parse_profiles(raw: Any) -> list[LlmProfile]:
    profiles: list[LlmProfile] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            profile = LlmProfile.from_dict(item)
            if not profile.id or provider_info(profile.provider) is None:
                continue
            if any(existing.id == profile.id for existing in profiles):
                continue
            profiles.append(profile)
    if not profiles:
        return default_profiles()
    return profiles


def _clamp(value: Any, fallback: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(minimum, min(maximum, number))


def _backup_corrupt_file(target: Path) -> None:
    backup = target.with_suffix(target.suffix + ".corrupt")
    try:
        os.replace(target, backup)
        log.warning("损坏的设置文件已备份到 %s", backup)
    except OSError:
        return
