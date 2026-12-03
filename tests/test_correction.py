"""LLM 调用与文本校正执行流程测试（Mock LiteLLM，不产生真实费用）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus
from audio_scribe.providers.catalog import provider_info
from audio_scribe.providers.llm import (
    LlmCancelled,
    LlmClient,
    LlmError,
    LlmResult,
    build_reasoning_params,
    build_search_params,
)
from audio_scribe.services.correction_service import CorrectionTaskRunner, clean_model_output
from audio_scribe.services.task_manager import TaskCancelled, TaskControl
from audio_scribe.settings import AppSettings


def make_chunk(content: str | None = None, usage: object | None = None):
    delta = SimpleNamespace(content=content, annotations=None)
    choice = SimpleNamespace(delta=delta)
    return SimpleNamespace(choices=[choice] if content is not None else [], usage=usage)


class FakeUsage:
    prompt_tokens = 100
    completion_tokens = 200
    total_tokens = 300
    prompt_tokens_details = SimpleNamespace(web_search_requests=2, reasoning_tokens=0)


class FakeSearchError(Exception):
    status_code = 400

    def __init__(self) -> None:
        super().__init__("unsupported tool: web search is not available")


def test_build_search_params_per_provider() -> None:
    gemini = build_search_params(provider_info("gemini"))
    assert gemini == {"web_search_options": {}}
    anthropic = build_search_params(provider_info("anthropic"))
    assert anthropic["web_search_options"] == {"search_context_size": "high"}
    deepseek = build_search_params(provider_info("deepseek"))
    assert deepseek["extra_body"]["tools"][0]["type"] == "deepseek_web_search"
    zai = build_search_params(provider_info("zai"))
    assert zai["extra_body"]["tools"][0]["web_search"]["search_engine"] == "search-prime"
    bigmodel = build_search_params(provider_info("bigmodel"))
    assert bigmodel["extra_body"]["tools"][0]["web_search"]["search_engine"] == "search_pro"
    dashscope = build_search_params(provider_info("dashscope"))
    assert dashscope["extra_body"]["enable_search"] is True
    assert dashscope["extra_body"]["search_options"]["search_strategy"] == "max"
    volcengine = build_search_params(provider_info("volcengine"))
    assert volcengine["extra_body"]["web_search_options"] == {}
    assert build_search_params(provider_info("moonshot")) == {}
    assert build_search_params(provider_info("custom")) == {}


def test_build_reasoning_params() -> None:
    openai = provider_info("openai")
    assert build_reasoning_params(openai, "high") == {"reasoning_effort": "high"}
    assert build_reasoning_params(provider_info("anthropic"), "medium") == {
        "reasoning_effort": "medium"
    }
    assert build_reasoning_params(provider_info("dashscope"), "low") == {
        "reasoning_effort": "low",
        "extra_body": {"enable_thinking": True},
    }
    assert build_reasoning_params(provider_info("zai"), "high") == {
        "extra_body": {"reasoning_effort": "max"}
    }
    assert build_reasoning_params(provider_info("moonshot"), "high") == {
        "reasoning_effort": "max"
    }
    assert build_reasoning_params(provider_info("custom"), "high") == {}
    assert build_reasoning_params(openai, "default") == {}


def test_streaming_collects_text_usage_and_search() -> None:
    calls: dict = {}

    def fake_completion(**kwargs):
        calls.update(kwargs)
        return iter([make_chunk("校正后"), make_chunk("的正文。"), make_chunk(None, usage=FakeUsage())])

    info = provider_info("gemini")
    client = LlmClient(provider=info, model="gemini-3.8-flash", api_key="key", completion_fn=fake_completion)
    deltas: list[str] = []
    result = client.complete(system_prompt="提示词", user_text="原文", on_delta=deltas.append)

    assert result.text == "校正后的正文。"
    assert result.usage["total_tokens"] == 300
    assert result.usage["web_search_requests"] == 2
    assert result.search_active is True
    assert deltas == ["校正后", "的正文。"]
    assert calls["model"] == "gemini/gemini-3.8-flash"
    assert calls["stream"] is True
    assert calls["web_search_options"] == {}
    assert calls["messages"][0]["role"] == "system"


def test_search_error_is_returned_without_fallback() -> None:
    calls: list[dict] = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        raise FakeSearchError()

    info = provider_info("gemini")
    client = LlmClient(provider=info, model="m", api_key="k", completion_fn=fake_completion)
    with pytest.raises(LlmError) as exc_info:
        client.complete(system_prompt="p", user_text="u")
    assert len(calls) == 1
    assert "HTTP 400" in str(exc_info.value)


def test_cancel_during_stream() -> None:
    closed = {"value": False}

    class Stream:
        def __iter__(self):
            yield make_chunk("第一段")
            yield make_chunk("第二段")

        def close(self):
            closed["value"] = True

    info = provider_info("deepseek")
    client = LlmClient(provider=info, model="deepseek-flash", api_key="k",
                       completion_fn=lambda **kw: Stream())
    with pytest.raises(LlmCancelled):
        client.complete(system_prompt="p", user_text="u", should_cancel=lambda: True)
    assert closed["value"] is True


def test_error_mapping_and_retryable() -> None:
    class FakeRateLimit(Exception):
        status_code = 429

    def fake_completion(**kwargs):
        raise FakeRateLimit("rate limited")

    client = LlmClient(provider=provider_info("zai"), model="glm-5.3", api_key="k",
                       completion_fn=fake_completion)
    with pytest.raises(LlmError) as exc_info:
        client.complete(system_prompt="p", user_text="u")
    assert exc_info.value.retryable is True
    assert "限流" in str(exc_info.value)


def test_empty_response_is_error() -> None:
    client = LlmClient(provider=provider_info("gemini"), model="m", api_key="k",
                       completion_fn=lambda **kw: iter([make_chunk(None)]))
    with pytest.raises(LlmError, match="没有返回任何文本"):
        client.complete(system_prompt="p", user_text="u")


def test_missing_key_is_rejected() -> None:
    with pytest.raises(LlmError, match="API Key"):
        LlmClient(provider=provider_info("gemini"), model="m", api_key="  ")


def test_custom_params_are_sent() -> None:
    calls: dict = {}

    def fake_completion(**kwargs):
        calls.update(kwargs)
        return iter([make_chunk("ok")])

    info = provider_info("openai")
    client = LlmClient(
        provider=info,
        model="gpt-6.2-sol",
        api_key="k",
        params={"temperature": 0.3, "top_p": 0.9, "reasoning": "high", "extra": {"top_k": 5}},
        completion_fn=fake_completion,
    )
    client.complete(system_prompt="p", user_text="u")
    assert calls["temperature"] == 0.3
    assert calls["top_p"] == 0.9
    assert calls["reasoning_effort"] == "high"
    assert calls["extra_body"]["top_k"] == 5


def test_xai_penalties_are_dropped() -> None:
    calls: dict = {}

    def fake_completion(**kwargs):
        calls.update(kwargs)
        return iter([make_chunk("ok")])

    info = provider_info("xai")
    client = LlmClient(
        provider=info,
        model="grok-4.7",
        api_key="k",
        params={"temperature": 0.5, "frequency_penalty": 0.5, "presence_penalty": 0.5, "stop": "x"},
        completion_fn=fake_completion,
    )
    client.complete(system_prompt="p", user_text="u")
    assert "frequency_penalty" not in calls
    assert "presence_penalty" not in calls
    assert "stop" not in calls
    assert calls["temperature"] == 0.5


def test_default_api_base_is_not_forwarded() -> None:
    calls: dict = {}

    def fake_completion(**kwargs):
        calls.update(kwargs)
        return iter([make_chunk("ok")])

    info = provider_info("gemini")
    client = LlmClient(
        provider=info,
        model="gemini-3.5-flash-lite",
        api_key="k",
        api_base="https://generativelanguage.googleapis.com",
        completion_fn=fake_completion,
    )
    client.complete(system_prompt="p", user_text="u")
    assert "api_base" not in calls

    client = LlmClient(
        provider=info,
        model="gemini-3.5-flash-lite",
        api_key="k",
        api_base="https://proxy.example.com",
        completion_fn=fake_completion,
    )
    client.complete(system_prompt="p", user_text="u")
    assert calls["api_base"] == "https://proxy.example.com"


def test_retired_model_error_includes_recommendation() -> None:
    class RetiredModel(Exception):
        status_code = 404

    message = (
        "This model models/gemini-2.5-flash-lite is no longer available to new users. "
        "Please update your code to use models/gemini-3.5-flash-lite for the latest features."
    )

    def fake_completion(**kwargs):
        raise RetiredModel(message)

    client = LlmClient(
        provider=provider_info("gemini"),
        model="gemini-2.5-flash-lite",
        api_key="k",
        completion_fn=fake_completion,
    )
    with pytest.raises(LlmError) as exc_info:
        client.complete(system_prompt="p", user_text="u")
    text = str(exc_info.value)
    assert "已下线" in text
    assert "推荐 gemini-3.5-flash-lite" in text


def test_network_disconnect_has_actionable_hint() -> None:
    class Disconnect(Exception):
        pass

    def fake_completion(**kwargs):
        raise Disconnect("Server disconnected without sending a response.")

    client = LlmClient(
        provider=provider_info("gemini"),
        model="gemini-4-neon",
        api_key="k",
        completion_fn=fake_completion,
    )
    with pytest.raises(LlmError) as exc_info:
        client.complete(system_prompt="p", user_text="u")
    assert "连接中断" in str(exc_info.value)


def test_clean_model_output_strips_single_fence() -> None:
    assert clean_model_output("```markdown\n正文内容\n```") == "正文内容"
    assert clean_model_output("普通正文") == "普通正文"
    doubled = "```\na\n```\n```\nb\n```"
    assert clean_model_output(doubled) == doubled


# -- 校正执行流程 ---------------------------------------------------------


class FakeCredentialStore:
    def __init__(self, key: str = "sk-test") -> None:
        self.key = key

    def resolve(self, ref: str, source: str, env_var: str = "") -> str | None:
        return self.key

    def collect_secrets(self, refs) -> list[str]:
        return [self.key] if self.key else []


class FakeLlmClient:
    def __init__(self, *, chunks: list[str] | None = None, error: Exception | None = None,
                 cancelled: bool = False, search_active: bool = True) -> None:
        self.chunks = chunks if chunks is not None else ["校正后", "的正文。"]
        self.error = error
        self.cancelled = cancelled
        self.search_active = search_active

    def complete(self, *, system_prompt: str, user_text: str, on_delta=None,
                 should_cancel=None) -> LlmResult:
        if self.cancelled:
            if on_delta:
                on_delta("部分内容")
            raise LlmCancelled()
        for chunk in self.chunks:
            if on_delta:
                on_delta(chunk)
        if self.error:
            raise self.error
        return LlmResult(
            text="".join(self.chunks),
            model="gemini/gemini-3.8-flash",
            provider="gemini",
            usage={"total_tokens": 321},
            search_active=self.search_active,
            params={"web_search": self.search_active},
        )


def make_control(db: Database, task_id: str) -> TaskControl:
    return TaskControl(
        task_id=task_id,
        db=db,
        cancel_event=threading.Event(),
        notify=lambda: None,
        remove_requested=threading.Event(),
    )


@pytest.fixture()
def correction_task(db: Database, markdown_file: Path):
    return db.create_task(
        kind=TaskKind.CORRECTION,
        source_path=str(markdown_file),
        file_name=markdown_file.name,
        fingerprint="fp",
        file_size=markdown_file.stat().st_size,
    )


def make_runner(db: Database, settings: AppSettings, tmp_path: Path, client: FakeLlmClient,
                key: str = "sk-test") -> CorrectionTaskRunner:
    return CorrectionTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(key),
        client_factory=lambda profile, api_key: client,
        history_dir=tmp_path / "history",
        prompt_loader=lambda use_custom: "自定义校正提示词",
    )


def test_runner_writes_fixed_output(db: Database, correction_task, settings: AppSettings,
                                    tmp_path: Path) -> None:
    settings.llm.profiles[0].params = {"temperature": 0.2, "reasoning": "default"}
    runner = make_runner(db, settings, tmp_path, FakeLlmClient())
    runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))

    record = db.get_task(correction_task.id)
    assert record is not None
    assert record.status is TaskStatus.COMPLETED
    assert record.model == settings.llm.profiles[0].model
    output = Path(record.output_path or "")
    assert output.name == "lecture_01_stt_fixed.md"
    assert output.read_text(encoding="utf-8") == "校正后的正文。\n"

    run = db.list_runs(correction_task.id)[0]
    assert run.status == TaskStatus.COMPLETED.value
    assert run.prompt == "自定义校正提示词"
    assert json.loads(run.usage_json)["total_tokens"] == 321
    assert json.loads(run.params_json)["web_search"] is True
    for name in ("001_input.md", "001_stream.md", "001_request.json", "001_meta.json"):
        assert (tmp_path / "history" / correction_task.id / name).exists()


def test_runner_respects_numbered_input(db: Database, settings: AppSettings, tmp_path: Path) -> None:
    source = tmp_path / "lecture_stt_raw (2).md"
    source.write_text("正文", encoding="utf-8")
    task = db.create_task(
        kind=TaskKind.CORRECTION,
        source_path=str(source),
        file_name=source.name,
        fingerprint="fp",
        file_size=source.stat().st_size,
    )
    runner = make_runner(db, settings, tmp_path, FakeLlmClient())
    runner.run(db.get_task(task.id), make_control(db, task.id))
    output = Path(db.get_task(task.id).output_path or "")
    assert output.name == "lecture_stt_fixed (2).md"


def test_runner_marks_failure_without_output(db: Database, correction_task, settings: AppSettings,
                                             tmp_path: Path) -> None:
    runner = make_runner(
        db, settings, tmp_path, FakeLlmClient(chunks=["部分"], error=LlmError("模型调用失败"))
    )
    with pytest.raises(LlmError):
        runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))
    run = db.list_runs(correction_task.id)[0]
    assert run.status == TaskStatus.FAILED.value
    assert "模型调用失败" in run.error
    assert not list((tmp_path / "result").rglob("*.md"))
    stream = tmp_path / "history" / correction_task.id / "001_stream.md"
    assert stream.read_text(encoding="utf-8") == "部分"


def test_runner_cancel_keeps_partial(db: Database, correction_task, settings: AppSettings,
                                     tmp_path: Path) -> None:
    runner = make_runner(db, settings, tmp_path, FakeLlmClient(cancelled=True))
    with pytest.raises(TaskCancelled):
        runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))
    run = db.list_runs(correction_task.id)[0]
    assert run.status == TaskStatus.FAILED.value
    assert not list((tmp_path / "result").rglob("*.md"))
    assert (
        tmp_path / "history" / correction_task.id / "001_stream.md"
    ).read_text(encoding="utf-8") == "部分内容"


def test_runner_requires_api_key(db: Database, correction_task, settings: AppSettings,
                                 tmp_path: Path) -> None:
    runner = make_runner(db, settings, tmp_path, FakeLlmClient(), key="")
    with pytest.raises(LlmError, match="API Key"):
        runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))


def test_runner_uses_task_model_override(db: Database, correction_task, settings: AppSettings,
                                         tmp_path: Path) -> None:
    db.update_task(correction_task.id, provider="deepseek", model="deepseek-flash")
    used: dict = {}

    def factory(profile, api_key):
        used["provider"] = profile.provider
        used["model"] = profile.model
        return FakeLlmClient()

    runner = CorrectionTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(),
        client_factory=factory,
        history_dir=tmp_path / "history",
        prompt_loader=lambda use_custom: "p",
    )
    runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))
    assert used == {"provider": "deepseek", "model": "deepseek-flash"}


def test_runner_logs_search_fallback(db: Database, correction_task, settings: AppSettings,
                                     tmp_path: Path) -> None:
    runner = make_runner(db, settings, tmp_path, FakeLlmClient(search_active=False))
    runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))
    events = [event.message for event in db.list_events(correction_task.id)]
    assert any("未启用联网搜索" in message for message in events)


def test_runner_avoids_overwriting_existing_output(db: Database, correction_task,
                                                   settings: AppSettings, tmp_path: Path) -> None:
    result_dir = settings.correction_output_path()
    result_dir.mkdir(parents=True, exist_ok=True)
    (result_dir / "lecture_01_stt_fixed.md").write_text("旧内容", encoding="utf-8")
    runner = make_runner(db, settings, tmp_path, FakeLlmClient())
    runner.run(db.get_task(correction_task.id), make_control(db, correction_task.id))
    record = db.get_task(correction_task.id)
    assert Path(record.output_path).name == "lecture_01_stt_fixed (1).md"
    assert (result_dir / "lecture_01_stt_fixed.md").read_text(encoding="utf-8") == "旧内容"
