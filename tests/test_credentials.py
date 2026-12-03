"""凭据存储测试：显式来源（凭据管理器 / 环境变量）、掩码与脱敏。"""

from __future__ import annotations

import pytest

from audio_scribe.credentials import (
    DEFAULT_ENV_VARS,
    SOURCE_ENV,
    SOURCE_NONE,
    SOURCE_STORE,
    CredentialStore,
    mask_secret,
    redact,
)

keyring = pytest.importorskip("keyring")


@pytest.fixture()
def fake_keyring(monkeypatch):
    store: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, username: store.get((service, username)))
    monkeypatch.setattr(
        keyring, "set_password", lambda service, username, value: store.__setitem__((service, username), value)
    )
    monkeypatch.setattr(
        keyring, "delete_password", lambda service, username: store.pop((service, username), None)
    )
    return store


def test_store_mode_set_get_delete(fake_keyring) -> None:
    store = CredentialStore()
    assert store.resolve("asr:bailian_bj", SOURCE_STORE) is None
    store.set_secret("asr:bailian_bj", "  sk-1234567890abcdef  ")
    assert store.resolve("asr:bailian_bj", SOURCE_STORE) == "sk-1234567890abcdef"
    info = store.describe("asr:bailian_bj", SOURCE_STORE)
    assert info.present is True
    assert "1234567890abcdef" not in info.hint
    store.delete("asr:bailian_bj")
    assert store.resolve("asr:bailian_bj", SOURCE_STORE) is None


def test_env_mode_reads_at_call_time(monkeypatch, fake_keyring) -> None:
    monkeypatch.setenv("MY_GEMINI_KEY", "env-secret-value")
    store = CredentialStore()
    assert store.resolve("llm:abc", SOURCE_ENV, "MY_GEMINI_KEY") == "env-secret-value"
    info = store.describe("llm:abc", SOURCE_ENV, "MY_GEMINI_KEY")
    assert info.present is True
    assert "MY_GEMINI_KEY" in info.detail
    assert "env-secret-value" not in info.hint


def test_env_mode_missing_variable(fake_keyring) -> None:
    store = CredentialStore()
    assert store.resolve("llm:abc", SOURCE_ENV, "NOT_SET_XYZ") is None
    info = store.describe("llm:abc", SOURCE_ENV, "NOT_SET_XYZ")
    assert info.present is False
    assert info.source == SOURCE_ENV


def test_no_implicit_env_fallback_in_store_mode(monkeypatch, fake_keyring) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    store = CredentialStore()
    assert store.resolve("llm:gemini", SOURCE_STORE) is None
    assert store.describe("llm:gemini", SOURCE_STORE).source == SOURCE_NONE


def test_keyring_takes_precedence_in_store_mode(monkeypatch, fake_keyring) -> None:
    monkeypatch.setenv("DASHSCOPE_API_KEY", "env-key")
    fake_keyring[("AudioScribe", "asr:bailian_bj")] = "saved-key"
    store = CredentialStore()
    assert store.resolve("asr:bailian_bj", SOURCE_STORE) == "saved-key"


def test_keyring_errors_do_not_raise(monkeypatch) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("no backend")

    monkeypatch.setattr(keyring, "get_password", broken)
    assert CredentialStore().resolve("asr:bailian_bj", SOURCE_STORE) is None
    CredentialStore().delete("asr:bailian_bj")  # 不抛异常


def test_default_env_vars_cover_providers() -> None:
    for provider in ("gemini", "openai", "anthropic", "xai", "deepseek", "moonshot", "volcengine", "dashscope", "bigmodel", "zai"):
        assert DEFAULT_ENV_VARS[provider]


def test_mask_secret() -> None:
    assert mask_secret(None) == "—"
    assert mask_secret("short") == "*****"
    masked = mask_secret("sk-1234567890abcdef")
    assert "1234567890" not in masked
    assert masked.startswith("sk-1") and masked.endswith("cdef")


def test_redact_removes_given_secrets() -> None:
    text = "请求失败，key=sk-very-secret-value，请检查"
    cleaned = redact(text, ["sk-very-secret-value"])
    assert "sk-very-secret-value" not in cleaned
    assert "失败" in cleaned


def test_collect_secrets(fake_keyring, monkeypatch) -> None:
    fake_keyring[("AudioScribe", "llm:a")] = "store-secret-1234"
    monkeypatch.setenv("ENV_KEY_ABC", "env-secret-5678")
    store = CredentialStore()
    secrets = store.collect_secrets(
        [("llm:a", SOURCE_STORE, ""), ("llm:b", SOURCE_ENV, "ENV_KEY_ABC")]
    )
    assert "store-secret-1234" in secrets
    assert "env-secret-5678" in secrets
