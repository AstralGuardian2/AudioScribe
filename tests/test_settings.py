"""设置读写与提示词管理测试。"""

from __future__ import annotations

import json
from pathlib import Path

from audio_scribe import paths, prompts
from audio_scribe.credentials import SOURCE_ENV
from audio_scribe.providers.asr_params import AsrParams, SpecialWordFilter
from audio_scribe.providers.catalog import ASR_MODEL_ID, PROVIDERS
from audio_scribe.settings import AppSettings

EXPECTED_PROFILES = [provider for provider in PROVIDERS if not provider.requires_api_base]


def test_default_settings() -> None:
    settings = AppSettings.default()
    assert len(settings.llm.profiles) == len(EXPECTED_PROFILES)
    assert settings.llm.active_profile_id == settings.llm.profiles[0].id
    assert all(profile.model == "" for profile in settings.llm.profiles)
    assert settings.asr.provider == "bailian_bj"
    assert settings.asr.model == ASR_MODEL_ID == "qwen-audio-3.1-asr-flash-filetrans"
    assert isinstance(settings.asr.params, AsrParams)
    assert settings.asr.params.language_hints == ["zh", "en"]
    assert settings.asr.params_enabled is False
    assert settings.ui.asr_language_expanded is True
    assert settings.ui.asr_vocabulary_expanded is True
    assert settings.ui.asr_advanced_expanded is False
    assert settings.ui.asr_params_expanded is True
    assert settings.ui.llm_params_expanded is False
    assert settings.ui.llm_config_collapsed is False
    assert settings.ui.rename_files_height == 260
    assert settings.ui.rename_preview_height == 240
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
    settings.asr.params_enabled = True
    settings.asr.params = AsrParams(
        language_hints=["ja"],
        diarization_enabled=True,
        speaker_count=3,
        vocabulary={"热词": 5, "超级词": 50},
        vocabulary_id="vocab-1",
        keep_dialect=True,
        channel_id=[0, 1],
        context="课程背景",
        special_word_filter=SpecialWordFilter(
            system_reserved_filter=True,
            filter_with_signed=["测试"],
            filter_with_empty=["嗯"],
        ),
    )
    settings.ui.asr_language_expanded = False
    settings.ui.asr_vocabulary_expanded = False
    settings.ui.asr_advanced_expanded = True
    settings.ui.llm_config_collapsed = True
    settings.ui.llm_config_expanded_height = 220
    settings.ui.rename_files_height = 330
    settings.ui.rename_preview_height = 200
    settings.ui.active_tab = 2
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
    assert loaded.asr.params == settings.asr.params
    assert loaded.asr.params.language_hints == ["ja"]
    assert loaded.asr.params.diarization_enabled is True
    assert loaded.asr.params.vocabulary == {"热词": 5, "超级词": 50}
    assert loaded.asr.params_enabled is True
    assert loaded.ui.asr_language_expanded is False
    assert loaded.ui.asr_vocabulary_expanded is False
    assert loaded.ui.asr_advanced_expanded is True
    assert loaded.ui.llm_config_collapsed is True
    assert loaded.ui.llm_config_expanded_height == 220
    assert loaded.ui.rename_files_height == 330
    assert loaded.ui.rename_preview_height == 200
    assert loaded.ui.active_tab == 2
    assert loaded.llm.max_concurrency == 3
    assert loaded.output.asr_dir == str(tmp_path / "out_asr")
    assert loaded.logging.retention_days == 7
    assert loaded.rename.undo_depth == 50
    assert loaded.prompt.use_custom is False
    assert loaded.llm.profiles[0].params["temperature"] == 0.4
    assert loaded.llm.profiles[0].credential.source == SOURCE_ENV


def test_asr_effective_params_respects_switch() -> None:
    settings = AppSettings.default()
    custom = AsrParams(language_hints=["ja"], diarization_enabled=True)
    settings.asr.params = custom
    settings.asr.params_enabled = False
    assert settings.asr.effective_params() == AsrParams()
    settings.asr.params_enabled = True
    assert settings.asr.effective_params() == custom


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


def test_legacy_qwen3_asr_params_fall_back_to_new_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "asr": {
                    "provider": "bailian_bj",
                    "model": "qwen3-asr-flash-filetrans",
                    "params": {
                        "channel_id": [0],
                        "language": "zh",
                        "enable_itn": True,
                        "enable_words": False,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = AppSettings.load(path)
    # 模型固定为新模型；旧模型专属参数被忽略，回退到新模型的官方默认值
    assert loaded.asr.model == ASR_MODEL_ID
    assert loaded.asr.params == AsrParams()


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
