"""模型列表刷新：解析、过滤、缓存与失败回退。"""

from __future__ import annotations

from pathlib import Path

import pytest

from audio_scribe.services import model_refresh
from audio_scribe.settings import AppSettings


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


@pytest.fixture()
def isolated_cache(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(model_refresh.paths, "USERCONFIG_DIR", tmp_path)
    monkeypatch.setattr(model_refresh.paths, "MODELS_CACHE_PATH", tmp_path / "models_cache.json")
    return tmp_path


def profile_for(provider: str):
    return AppSettings.default().llm.profile_by_id(provider) or AppSettings.default().llm.profiles[0]


def test_openai_list_filters_non_chat(isolated_cache, monkeypatch) -> None:
    captured = {}

    def fake_get(url, headers=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        return FakeResponse(
            {
                "data": [
                    {"id": "gpt-5.1"},
                    {"id": "text-embedding-3-large"},
                    {"id": "gpt-4o-audio-preview"},
                ]
            }
        )

    monkeypatch.setattr(model_refresh.httpx, "get", fake_get)
    profile = profile_for("openai")
    result = model_refresh.fetch_models(profile, "sk-key")
    assert result.source == "provider"
    assert result.models == ["gpt-5.1"]
    assert captured["url"].endswith("/models")
    assert captured["headers"]["Authorization"] == "Bearer sk-key"
    assert model_refresh.load_cached_models("openai") == ["gpt-5.1"]


def test_gemini_list_strips_prefix_and_filters_methods(isolated_cache, monkeypatch) -> None:
    def fake_get(url, headers=None, timeout=None):
        assert headers["x-goog-api-key"] == "key"
        return FakeResponse(
            {
                "models": [
                    {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-embedding", "supportedGenerationMethods": ["embedContent"]},
                ]
            }
        )

    monkeypatch.setattr(model_refresh.httpx, "get", fake_get)
    result = model_refresh.fetch_models(profile_for("gemini"), "key")
    assert result.models == ["gemini-3.8-flash"]


def test_anthropic_list(isolated_cache, monkeypatch) -> None:
    def fake_get(url, headers=None, timeout=None):
        assert headers["x-api-key"] == "key"
        assert "anthropic-version" in headers
        return FakeResponse({"data": [{"id": "claude-sonnet-5"}]})

    monkeypatch.setattr(model_refresh.httpx, "get", fake_get)
    result = model_refresh.fetch_models(profile_for("anthropic"), "key")
    assert result.models == ["claude-sonnet-5"]


def test_failure_falls_back_to_builtin(isolated_cache, monkeypatch) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(model_refresh.httpx, "get", broken)
    profile = profile_for("deepseek")
    result = model_refresh.fetch_models(profile, "key")
    assert result.source == "builtin"
    assert result.models == list(profile.info.models)
    assert "获取失败" in result.message


def test_builtin_only_provider_returns_builtin(isolated_cache, monkeypatch) -> None:
    from audio_scribe.settings import LlmProfile

    profile = LlmProfile(
        id="local",
        name="本地",
        provider="custom",
        model="",
        base_url_override=False,
        api_base="",
    )
    result = model_refresh.fetch_models(profile, "key")
    assert result.source == "builtin"


def test_cache_and_choices(isolated_cache) -> None:
    profile = profile_for("openai")
    assert profile.model == ""
    assert model_refresh.model_choices(profile) == []
    model_refresh.save_cached_models("openai", ["gpt-5.1", "gpt-5"])
    assert model_refresh.load_cached_models("openai") == ["gpt-5.1", "gpt-5"]
    choices = model_refresh.model_choices(profile)
    assert choices == ["gpt-5.1", "gpt-5"]


def test_retired_gemini_model_is_filtered(isolated_cache, monkeypatch) -> None:
    def fake_get(url, headers=None, timeout=None):
        return FakeResponse(
            {
                "models": [
                    {
                        "name": "models/gemini-2.5-flash-lite",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/gemini-3.5-flash-lite",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                ]
            }
        )

    monkeypatch.setattr(model_refresh.httpx, "get", fake_get)
    result = model_refresh.fetch_models(profile_for("gemini"), "key")
    assert result.models == ["gemini-3.5-flash-lite"]
    model_refresh.save_cached_models("gemini", ["gemini-2.5-flash-lite", "gemini-3.5-flash-lite"])
    choices = model_refresh.model_choices(profile_for("gemini"))
    assert "gemini-2.5-flash-lite" not in choices
    assert "gemini-3.5-flash-lite" in choices
