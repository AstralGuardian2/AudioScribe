"""ASR 客户端与执行流程测试（全部使用 mock，不调用真实收费接口）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus
from audio_scribe.providers import asr
from audio_scribe.providers.asr import AsrError, AsrTaskExpired, AsrTaskState, DashScopeAsrClient
from audio_scribe.providers.asr_params import AsrParams, SpecialWordFilter
from audio_scribe.services.asr_service import AsrTaskRunner
from audio_scribe.services.task_manager import TaskCancelled, TaskControl
from audio_scribe.settings import AppSettings

UPLOAD_HOST = "https://upload.example.com"
MODEL = "qwen-audio-3.1-asr-flash-filetrans"


def make_client(handler, **kwargs) -> DashScopeAsrClient:
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    return DashScopeAsrClient("sk-test", http_client=http_client, poll_interval=0, **kwargs)


def test_extract_text_joins_channels() -> None:
    payload = {
        "transcripts": [
            {"channel_id": 0, "text": "第一段。"},
            {"channel_id": 1, "sentences": [{"text": "第二段"}, {"text": "。"}]},
        ]
    }
    assert asr.extract_text(payload) == "第一段。\n\n第二段。"


def test_submit_uses_file_urls_array_and_new_model() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = request.headers
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"output": {"task_id": "task-1", "task_status": "PENDING"}})

    client = make_client(handler)
    task_id = client.submit("oss://bucket/audio.mp3", params=AsrParams())
    assert task_id == "task-1"
    body = captured["body"]
    assert body["model"] == MODEL == asr.MODEL_ID
    assert body["input"] == {"file_urls": ["oss://bucket/audio.mp3"]}
    assert body["parameters"]["language_hints"] == ["zh", "en"]
    assert json.loads(body["parameters"]["special_word_filter"]) == {
        "system_reserved_filter": False
    }
    assert captured["headers"]["X-DashScope-Async"] == "enable"
    assert captured["headers"]["X-DashScope-OssResourceResolve"] == "enable"


def test_submit_advanced_payload_and_context() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"output": {"task_id": "task-2"}})

    params = AsrParams(
        language_hints=["ja"],
        diarization_enabled=True,
        speaker_count=2,
        vocabulary={"璇枢": 50},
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
    make_client(handler).submit("https://example.com/a.mp3", params=params)
    body = captured["body"]
    assert body["input"]["file_urls"] == ["https://example.com/a.mp3"]
    assert body["input"]["context"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "课程背景"}]}
    ]
    parameters = body["parameters"]
    assert parameters["channel_id"] == [0, 1]
    assert parameters["language_hints"] == ["ja"]
    assert parameters["diarization_enabled"] is True
    assert parameters["speaker_count"] == 2
    assert parameters["keep_dialect"] is True
    assert parameters["vocabulary_id"] == "vocab-1"
    assert parameters["vocabulary"] == {"璇枢": 50}
    assert json.loads(parameters["special_word_filter"])["system_reserved_filter"] is True


def test_upload_audio_success(tmp_path: Path) -> None:
    audio = tmp_path / "lecture.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 100)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/uploads"):
            assert request.url.params["action"] == "getPolicy"
            assert request.url.params["model"] == asr.MODEL_ID == MODEL
            return httpx.Response(
                200,
                json={
                    "data": {
                        "policy": "policy-value",
                        "signature": "sig",
                        "upload_dir": "dashscope-instant/u1",
                        "upload_host": UPLOAD_HOST,
                        "expire_in_seconds": 300,
                        "max_file_size_mb": 100,
                        "oss_access_key_id": "LTA-test",
                        "x_oss_object_acl": "private",
                        "x_oss_forbid_overwrite": "true",
                    }
                },
            )
        if str(request.url) == UPLOAD_HOST:
            body = request.content
            for field in (b"OSSAccessKeyId", b"Signature", b"policy", b"key", b"success_action_status"):
                assert field in body
            return httpx.Response(200)
        return httpx.Response(404)

    client = make_client(handler)
    url = client.upload_audio(audio)
    assert url.startswith("oss://dashscope-instant/u1/")
    assert url.endswith("lecture.mp3")
    assert len(requests) == 2


def test_wait_polls_until_success_and_parses_results() -> None:
    calls = {"count": 0}
    statuses: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(200, json={"output": {"task_status": "PENDING"}})
        if calls["count"] == 2:
            return httpx.Response(200, json={"output": {"task_status": "RUNNING"}})
        return httpx.Response(
            200,
            json={
                "output": {
                    "task_status": "SUCCEEDED",
                    "results": [
                        {
                            "subtask_status": "SUCCEEDED",
                            "transcription_url": "https://result.example.com/r.json",
                        }
                    ],
                },
                "usage": {
                    "duration": 12,
                    "total_tokens": 94,
                    "output_tokens": 16,
                    "input_tokens": 78,
                },
            },
        )

    client = make_client(handler)
    state = client.wait("task-1", on_status=lambda s: statuses.append(s.status), sleep=lambda _: None)
    assert state.status == asr.STATUS_SUCCEEDED
    assert state.transcription_url == "https://result.example.com/r.json"
    assert state.usage == {
        "duration": 12,
        "total_tokens": 94,
        "output_tokens": 16,
        "input_tokens": 78,
    }
    assert state.usage_seconds == 12.0
    assert statuses == ["PENDING", "RUNNING", "SUCCEEDED"]


def test_wait_errors() -> None:
    def failed_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"output": {"task_status": "FAILED", "code": "DECODE_ERROR", "message": "decode failed"}},
        )

    with pytest.raises(AsrError, match="DECODE_ERROR"):
        make_client(failed_handler).wait("task-1", sleep=lambda _: None)

    def failed_subtask_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": {
                    "task_status": "SUCCEEDED",
                    "results": [
                        {
                            "subtask_status": "FAILED",
                            "code": "FILE_403_FORBIDDEN",
                            "message": "file forbidden",
                        }
                    ],
                }
            },
        )

    with pytest.raises(AsrError, match="FILE_403_FORBIDDEN"):
        make_client(failed_subtask_handler).wait("task-1", sleep=lambda _: None)

    def unknown_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"task_status": "UNKNOWN"}})

    with pytest.raises(AsrTaskExpired, match="重新转写"):
        make_client(unknown_handler).wait("task-1", sleep=lambda _: None)


def test_wait_honours_cancel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"task_status": "RUNNING"}})

    with pytest.raises(asr.AsrCancelled):
        make_client(handler).wait("task-1", should_cancel=lambda: True, sleep=lambda _: None)


def test_download_transcript() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "result.example.com"
        return httpx.Response(
            200,
            json={
                "file_url": "https://example.com/a.mp3",
                "properties": {"channels": [0]},
                "transcripts": [
                    {
                        "channel_id": 0,
                        "text": "你好。",
                        "sentences": [{"sentence_id": 1, "text": "你好。", "speaker_id": 0}],
                    }
                ],
            },
        )

    client = make_client(handler)
    payload = client.download_transcript("https://result.example.com/r.json")
    assert asr.extract_text(payload) == "你好。"


def test_cancel_result() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/cancel"):
            return httpx.Response(400, json={"code": "UnsupportedOperation", "message": "not pending"})
        return httpx.Response(200, json={"request_id": "x"})

    client = make_client(handler)
    assert client.cancel("task-1") is False


def test_retryable_error_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asr.time, "sleep", lambda _seconds: None)
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(429, json={"code": "Throttling", "message": "slow down"})

    client = make_client(handler)
    with pytest.raises(AsrError) as exc_info:
        client.submit("oss://bucket/a.mp3", params=AsrParams())
    assert "429" in str(exc_info.value)
    assert attempts["count"] == 3


class FakeCredentialStore:
    def __init__(self, key: str = "sk-test") -> None:
        self.key = key

    def resolve(self, ref: str, source: str, env_var: str = "") -> str | None:
        return self.key

    def collect_secrets(self, refs) -> list[str]:
        return [self.key] if self.key else []


class FakeAsrClient:
    def __init__(self, *, cancelled: bool = False, cancel_result: bool = True,
                 wait_error: Exception | None = None) -> None:
        self.upload_calls = 0
        self.submit_calls = 0
        self.submit_params: AsrParams | None = None
        self.cancelled = cancelled
        self.cancel_result = cancel_result
        self.cancel_calls = 0
        self.wait_error = wait_error

    def upload_audio(self, path: Path, *, on_stage=None) -> str:
        self.upload_calls += 1
        return "oss://bucket/key.mp3"

    def submit(self, file_url: str, *, params: AsrParams) -> str:
        self.submit_calls += 1
        self.submit_params = params
        return "cloud-1"

    def wait(self, task_id: str, *, should_cancel=None, on_status=None, **kwargs) -> AsrTaskState:
        state = AsrTaskState(
            task_id=task_id,
            status="SUCCEEDED",
            transcription_url="https://result/r.json",
            usage={"duration": 60.0, "total_tokens": 94, "input_tokens": 78, "output_tokens": 16},
        )
        if on_status:
            on_status(state)
        if self.cancelled:
            raise asr.AsrCancelled()
        if self.wait_error:
            raise self.wait_error
        return state

    def download_transcript(self, url: str) -> dict:
        return {"transcripts": [{"channel_id": 0, "text": "这是测试转写正文。"}]}

    def cancel(self, task_id: str) -> bool:
        self.cancel_calls += 1
        return self.cancel_result

    def close(self) -> None:
        pass


def make_control(db: Database, task_id: str) -> TaskControl:
    return TaskControl(
        task_id=task_id,
        db=db,
        cancel_event=threading.Event(),
        notify=lambda: None,
        remove_requested=threading.Event(),
    )


@pytest.fixture()
def asr_task(db: Database, audio_file: Path):
    return db.create_task(
        kind=TaskKind.ASR,
        source_path=str(audio_file),
        file_name=audio_file.name,
        fingerprint="fp",
        file_size=audio_file.stat().st_size,
    )


def make_runner(db, settings, tmp_path, fake, key="sk-test"):
    return AsrTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(key),
        enqueue_correction=lambda path: None,
        client_factory=lambda api_key, cfg: fake,
        history_dir=tmp_path / "history",
    )


def test_runner_saves_markdown_and_parameters(db: Database, settings: AppSettings,
                                              asr_task, tmp_path: Path) -> None:
    settings.asr.params_enabled = True
    settings.asr.params = AsrParams(
        language_hints=["ja"],
        channel_id=[0, 1],
        context="课程背景",
        vocabulary={"测试热词": 5},
    )
    fake = FakeAsrClient()
    runner = make_runner(db, settings, tmp_path, fake)
    runner.run(asr_task, make_control(db, asr_task.id))

    task = db.get_task(asr_task.id)
    assert task is not None
    assert task.status is TaskStatus.COMPLETED
    assert task.cloud_task_id == "cloud-1"
    output = Path(task.output_path or "")
    assert output.name == "lecture_01_stt_raw.md"
    assert output.read_text(encoding="utf-8") == "这是测试转写正文。\n"

    assert fake.submit_params is not None
    assert fake.submit_params.language_hints == ["ja"]
    assert fake.submit_params.channel_id == [0, 1]
    assert fake.submit_params.vocabulary == {"测试热词": 5}

    run = db.list_runs(asr_task.id)[0]
    assert run.status == TaskStatus.COMPLETED.value
    snapshot = json.loads(run.params_json)
    assert snapshot["parameters"]["language_hints"] == ["ja"]
    assert snapshot["parameters"]["channel_id"] == [0, 1]
    assert snapshot["context"][0]["content"][0]["text"] == "课程背景"
    assert json.loads(run.usage_json)["total_tokens"] == 94
    request_history = json.loads(
        (tmp_path / "history" / asr_task.id / "001_request.json").read_text(encoding="utf-8")
    )
    assert request_history["model"] == MODEL
    assert request_history["request"]["input"]["file_urls"] == ["oss://bucket/key.mp3"]
    assert request_history["request"]["parameters"]["vocabulary"] == {"测试热词": 5}
    assert (tmp_path / "history" / asr_task.id / "001_result.json").exists()


def test_runner_uses_default_parameters(db: Database, settings: AppSettings,
                                        asr_task, tmp_path: Path) -> None:
    fake = FakeAsrClient()
    runner = make_runner(db, settings, tmp_path, fake)
    runner.run(asr_task, make_control(db, asr_task.id))
    assert fake.submit_params == AsrParams()


def test_runner_ignores_saved_params_when_switch_is_off(
    db: Database, settings: AppSettings, asr_task, tmp_path: Path
) -> None:
    settings.asr.params = AsrParams(
        language_hints=["ja"],
        diarization_enabled=True,
        vocabulary={"测试热词": 5},
    )
    settings.asr.params_enabled = False
    fake = FakeAsrClient()
    runner = make_runner(db, settings, tmp_path, fake)
    runner.run(asr_task, make_control(db, asr_task.id))
    assert fake.submit_params == AsrParams()
    assert fake.submit_params.language_hints == ["zh", "en"]


def test_runner_resumes_existing_cloud_task(db: Database, settings: AppSettings,
                                            asr_task, tmp_path: Path) -> None:
    db.update_task(asr_task.id, cloud_task_id="cloud-1")
    fake = FakeAsrClient()
    runner = make_runner(db, settings, tmp_path, fake)
    runner.run(db.get_task(asr_task.id), make_control(db, asr_task.id))
    assert fake.upload_calls == 0
    assert fake.submit_calls == 0
    assert db.get_task(asr_task.id).status is TaskStatus.COMPLETED


def test_runner_marks_run_failed(db: Database, settings: AppSettings, asr_task,
                                 tmp_path: Path) -> None:
    fake = FakeAsrClient(wait_error=AsrError("云端转写失败：DECODE_ERROR"))
    runner = make_runner(db, settings, tmp_path, fake)
    with pytest.raises(AsrError):
        runner.run(asr_task, make_control(db, asr_task.id))
    run = db.list_runs(asr_task.id)[0]
    assert run.status == TaskStatus.FAILED.value
    assert "DECODE_ERROR" in run.error
    assert not list((tmp_path / "result").rglob("*.md"))


def test_runner_cancels_and_keeps_history(db: Database, settings: AppSettings, asr_task,
                                          tmp_path: Path) -> None:
    fake = FakeAsrClient(cancelled=True, cancel_result=False)
    runner = make_runner(db, settings, tmp_path, fake)
    with pytest.raises(TaskCancelled):
        runner.run(asr_task, make_control(db, asr_task.id))
    assert fake.cancel_calls == 1
    run = db.list_runs(asr_task.id)[0]
    assert run.status == TaskStatus.FAILED.value
    events = [event.message for event in db.list_events(asr_task.id)]
    assert any("无法取消" in message for message in events)


def test_runner_requires_api_key(db: Database, settings: AppSettings, asr_task,
                                 tmp_path: Path) -> None:
    runner = make_runner(db, settings, tmp_path, FakeAsrClient(), key="")
    with pytest.raises(AsrError, match="API Key"):
        runner.run(asr_task, make_control(db, asr_task.id))
