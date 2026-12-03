"""ASR 客户端与执行流程测试（全部使用 mock，不调用真实收费接口）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

from audio_scribe.database import Database
from audio_scribe.models import TaskStatus
from audio_scribe.providers import asr
from audio_scribe.providers.asr import AsrError, AsrTaskExpired, AsrTaskState, DashScopeAsrClient
from audio_scribe.services.asr_service import AsrTaskRunner, build_asr_parameters
from audio_scribe.services.task_manager import TaskCancelled, TaskControl
from audio_scribe.settings import AppSettings

UPLOAD_HOST = "https://upload.example.com"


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


def test_build_asr_parameters() -> None:
    settings = AppSettings.default()
    settings.asr.params.update(
        {"channel_id": [0, 1], "language": "zh", "enable_itn": False, "enable_words": True}
    )
    assert build_asr_parameters(settings) == {
        "channel_id": [0, 1],
        "language": "zh",
        "enable_itn": False,
        "enable_words": True,
    }
    settings.asr.params["language"] = ""
    settings.asr.params["extra"] = {"special_word_filter": "{}"}
    parameters = build_asr_parameters(settings)
    assert "language" not in parameters
    assert parameters["special_word_filter"] == "{}"


def test_upload_audio_success(tmp_path: Path) -> None:
    audio = tmp_path / "lecture.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 100)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/uploads"):
            assert request.url.params["action"] == "getPolicy"
            assert request.url.params["model"] == asr.MODEL_ID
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


def test_submit_uses_single_file_url_and_headers() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = request.headers
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"output": {"task_id": "task-1", "task_status": "PENDING"}})

    client = make_client(handler)
    parameters = {"channel_id": [0], "language": "zh", "enable_itn": True, "enable_words": False}
    task_id = client.submit("oss://bucket/audio.mp3", parameters=parameters)
    assert task_id == "task-1"
    body = captured["body"]
    assert body["model"] == "qwen3-asr-flash-filetrans"
    assert body["input"] == {"file_url": "oss://bucket/audio.mp3"}
    assert body["parameters"] == parameters
    assert captured["headers"]["X-DashScope-Async"] == "enable"
    assert captured["headers"]["X-DashScope-OssResourceResolve"] == "enable"


def test_wait_polls_until_success() -> None:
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
                    "result": {"transcription_url": "https://result.example.com/r.json"},
                },
                "usage": {"seconds": 12.5},
            },
        )

    client = make_client(handler)
    state = client.wait("task-1", on_status=lambda s: statuses.append(s.status), sleep=lambda _: None)
    assert state.status == asr.STATUS_SUCCEEDED
    assert state.usage_seconds == 12.5
    assert statuses == ["PENDING", "RUNNING", "SUCCEEDED"]


def test_wait_errors() -> None:
    def failed_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"output": {"task_status": "FAILED", "code": "DECODE_ERROR", "message": "decode failed"}},
        )

    with pytest.raises(AsrError, match="DECODE_ERROR"):
        make_client(failed_handler).wait("task-1", sleep=lambda _: None)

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
        return httpx.Response(200, json={"transcripts": [{"text": "你好。"}]})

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
        client.submit("oss://bucket/a.mp3")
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
        self.submit_parameters: dict | None = None
        self.cancelled = cancelled
        self.cancel_result = cancel_result
        self.cancel_calls = 0
        self.wait_error = wait_error

    def upload_audio(self, path: Path, *, on_stage=None) -> str:
        self.upload_calls += 1
        return "oss://bucket/key.mp3"

    def submit(self, file_url: str, *, parameters: dict | None = None) -> str:
        self.submit_calls += 1
        self.submit_parameters = parameters
        return "cloud-1"

    def wait(self, task_id: str, *, should_cancel=None, on_status=None, **kwargs) -> AsrTaskState:
        state = AsrTaskState(
            task_id=task_id,
            status="SUCCEEDED",
            transcription_url="https://result/r.json",
            usage_seconds=60.0,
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


from audio_scribe.models import TaskKind  # noqa: E402


def make_runner(db, settings, tmp_path, fake, key="sk-test"):
    return AsrTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(key),
        enqueue_correction=lambda path: None,
        client_factory=lambda api_key, cfg: fake,
        history_dir=tmp_path / "history",
    )


def test_runner_saves_markdown(db: Database, settings: AppSettings, asr_task, tmp_path: Path) -> None:
    settings.asr.params.update({"language": "zh", "enable_itn": False})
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
    assert fake.submit_parameters["language"] == "zh"
    assert fake.submit_parameters["enable_itn"] is False

    run = db.list_runs(asr_task.id)[0]
    assert run.status == TaskStatus.COMPLETED.value
    assert json.loads(run.params_json)["language"] == "zh"
    assert json.loads(run.usage_json)["seconds"] == 60.0
    assert (tmp_path / "history" / asr_task.id / "001_request.json").exists()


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
