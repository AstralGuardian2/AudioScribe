"""设置读写与提示词管理测试。"""

from __future__ import annotations

import json
from pathlib import Path

from audio_scribe import paths, prompts
from audio_scribe.credentials import SOURCE_ENV
from audio_scribe.providers.catalog import ASR_MODEL_ID, PROVIDERS
from audio_scribe.settings import AppSettings

EXPECTED_PROFILES = [provider for provider in PROVIDERS if not provider.requires_api_base]


def test_default_settings() -> None:
    settings = AppSettings.default()
    assert len(settings.llm.profiles) == len(EXPECTED_PROFILES)
    assert settings.llm.active_profile_id == settings.llm.profiles[0].id
    assert all(profile.model == "" for profile in settings.llm.profiles)
    assert settings.asr.provider == "bailian_bj"
    assert settings.asr.model == ASR_MODEL_ID
    assert settings.asr.max_concurrency == 2
    assert settings.llm.max_concurrency == 2
    assert settings.output.asr_path() == paths.DEFAULT_ASR_OUTPUT_DIR
    assert settings.output.correction_path() == paths.DEFAULT_CORRECTION_OUTPUT_DIR
    assert settings.logging.retention_days == 14
    assert settings.rename.undo_depth == 20
    assert settings.prompt.use_custom is True
    assert not hasattr(settings, "web_search")


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings.default()
    settings.asr.provider = "bailian_sg"
    settings.asr.base_url_override = True
    settings.asr.base_url = "https://example.invalid/api/v1"
    settings.asr.credential.source = SOURCE_ENV
    settings.asr.credential.env_var = "MY_DASHSCOPE_KEY"
    settings.asr.max_concurrency = 4
    settings.asr.params["language"] = "zh"
    settings.llm.max_concurrency = 3
    settings.output.asr_dir = str(tmp_path / "out_asr")
    settings.output.correction_dir = str(tmp_path / "out_fixed")
    settings.logging.retention_days = 7
    settings.rename.undo_depth = 50
    settings.prompt.use_custom = False
    profile = settings.llm.profiles[0]
    profile.model = "gemini-3.1-pro-preview"
    profile.params["temperature"] = 0.4
    profile.credential.source = SOURCE_ENV
    profile.credential.env_var = "MY_GEMINI_KEY"
    settings.save(path)

    loaded = AppSettings.load(path)
    assert loaded.asr.provider == "bailian_sg"
    assert loaded.asr.base_url_override is True
    assert loaded.asr.credential.env_var == "MY_DASHSCOPE_KEY"
    assert loaded.asr.max_concurrency == 4
    assert loaded.asr.params["language"] == "zh"
    assert loaded.llm.max_concurrency == 3
    assert loaded.output.asr_dir == str(tmp_path / "out_asr")
    assert loaded.logging.retention_days == 7
    assert loaded.rename.undo_depth == 50
    assert loaded.prompt.use_custom is False
    assert loaded.llm.profiles[0].params["temperature"] == 0.4
    assert loaded.llm.profiles[0].credential.source == SOURCE_ENV


def test_missing_file_creates_defaults(tmp_path: Path) -> None:
    path = tmp_path / "userconfig" / "settings.json"
    loaded = AppSettings.load(path)
    assert path.exists()
    assert loaded.llm.profiles


def test_corrupt_file_falls_back_and_backs_up(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{ not valid json", encoding="utf-8")
    loaded = AppSettings.load(path)
    assert loaded.llm.profiles
    assert (tmp_path / "settings.json.corrupt").exists()


def test_values_are_clamped(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "asr": {"max_concurrency": 99},
                "llm": {"max_concurrency": 0},
                "logging": {"retention_days": 9999},
                "rename": {"undo_depth": 0},
            }
        ),
        encoding="utf-8",
    )
    loaded = AppSettings.load(path)
    assert loaded.asr.max_concurrency == 8
    assert loaded.llm.max_concurrency == 1
    assert loaded.logging.retention_days == 365
    assert loaded.rename.undo_depth == 1


def test_unknown_provider_profile_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "llm": {
                    "profiles": [
                        {"id": "bad", "provider": "openai-compat", "model": "x"},
                        {"id": "ok", "provider": "deepseek", "model": "deepseek-flash"},
                    ],
                    "active_profile_id": "bad",
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = AppSettings.load(path)
    assert [profile.id for profile in loaded.llm.profiles] == ["ok"]
    assert loaded.llm.active_profile_id == "ok"


def test_custom_provider_profile_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "llm": {
                    "profiles": [
                        {
                            "id": "local",
                            "provider": "custom",
                            "model": "local-model",
                            "base_url_override": True,
                            "api_base": "http://127.0.0.1:8000/v1",
                        }
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = AppSettings.load(path)
    assert loaded.llm.profiles[0].provider == "custom"
    assert loaded.llm.profiles[0].resolved_api_base() == "http://127.0.0.1:8000/v1"


def test_active_profile_falls_back_to_first() -> None:
    loaded = AppSettings.from_dict(
        {
            "llm": {
                "profiles": [{"id": "glm-1", "provider": "zai", "model": "glm-5.3"}],
                "active_profile_id": "missing",
            }
        }
    )
    assert loaded.llm.active_profile().id == "glm-1"


def test_output_dir_resolution(tmp_path: Path) -> None:
    settings = AppSettings.default()
    assert settings.asr_output_path() == paths.DEFAULT_ASR_OUTPUT_DIR
    settings.output.asr_dir = str(tmp_path / "out")
    assert settings.asr_output_path() == (tmp_path / "out").resolve()


def test_client_api_base_only_when_overridden() -> None:
    profile = AppSettings.default().llm.profile_by_id("gemini")
    assert profile is not None
    # 默认地址不能显式传给 LiteLLM（Gemini 会走错路由导致 404）
    assert profile.resolved_api_base() == "https://generativelanguage.googleapis.com"
    assert profile.client_api_base() == ""

    profile.base_url_override = True
    profile.api_base = "https://proxy.example.com"
    assert profile.client_api_base() == "https://proxy.example.com"


def test_custom_provider_client_api_base_is_required() -> None:
    from audio_scribe.settings import LlmProfile

    profile = LlmProfile(
        id="local",
        name="本地",
        provider="custom",
        model="local-model",
        base_url_override=True,
        api_base="http://127.0.0.1:8000/v1",
    )
    assert profile.client_api_base() == "http://127.0.0.1:8000/v1"


def test_gemini_flash_lite_is_available() -> None:
    from audio_scribe.providers.catalog import provider_info

    models = provider_info("gemini").models
    assert "gemini-3.5-flash-lite" in models
    assert "gemini-flash-lite-latest" in models
    # 2.5 Flash Lite 已对新用户下线，不再作为内置候选
    assert "gemini-2.5-flash-lite" not in models


def test_settings_never_store_api_keys(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings.default()
    settings.asr.credential.env_var = "MY_KEY_NAME"
    settings.save(path)
    text = path.read_text(encoding="utf-8")
    assert "sk-" not in text
    assert "api_key" not in text.lower()
    assert "secret" not in text.lower()


def test_credential_refs_cover_asr_and_profiles() -> None:
    settings = AppSettings.default()
    refs = settings.credential_refs()
    assert refs[0][0] == "asr:bailian_bj"
    assert len(refs) == 1 + len(settings.llm.profiles)


def test_prompt_read_write_and_effective(tmp_path: Path) -> None:
    path = tmp_path / "correction_prompt.md"
    assert prompts.load_prompt(path).startswith("根据原文进行校对")
    prompts.save_prompt("自定义提示词", path)
    assert prompts.load_prompt(path) == "自定义提示词"
    assert prompts.effective_prompt(True, path) == "自定义提示词"
    assert prompts.effective_prompt(False, path) == prompts.DEFAULT_CORRECTION_PROMPT
    assert prompts.reset_prompt(path) == prompts.DEFAULT_CORRECTION_PROMPT
