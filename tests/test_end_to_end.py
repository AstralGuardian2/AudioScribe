"""端到端流程测试：真实 TaskManager + runner + 数据库，只有外部 API 是假的。"""

from __future__ import annotations

from pathlib import Path

from conftest import wait_until

from audio_scribe.database import Database
from audio_scribe.models import TaskKind, TaskStatus
from audio_scribe.providers.asr import AsrTaskState
from audio_scribe.providers.llm import LlmResult
from audio_scribe.services.asr_service import AsrTaskRunner
from audio_scribe.services.correction_service import CorrectionTaskRunner
from audio_scribe.services.task_manager import TaskManager
from audio_scribe.settings import AppSettings


class FakeCredentialStore:
    def resolve(self, ref: str, source: str, env_var: str = "") -> str | None:
        return "sk-test"

    def collect_secrets(self, refs) -> list[str]:
        return []


class FakeAsrClient:
    def __init__(self) -> None:
        self.upload_calls = 0
        self.submit_calls = 0

    def upload_audio(self, path: Path, *, on_stage=None) -> str:
        self.upload_calls += 1
        return "oss://bucket/audio.mp3"

    def submit(self, file_url: str, *, params=None) -> str:
        self.submit_calls += 1
        return "cloud-task-1"

    def wait(self, task_id: str, *, should_cancel=None, on_status=None, **kwargs) -> AsrTaskState:
        state = AsrTaskState(
            task_id=task_id,
            status="SUCCEEDED",
            transcription_url="https://result/r.json",
            usage={"duration": 60.0},
        )
        if on_status:
            on_status(state)
        return state

    def download_transcript(self, url: str) -> dict:
        return {"transcripts": [{"channel_id": 0, "text": "这是课程录音的原始转写。"}]}

    def cancel(self, task_id: str) -> bool:
        return False

    def close(self) -> None:
        pass


class FakeLlmClient:
    def complete(self, *, system_prompt: str, user_text: str, on_delta=None,
                 should_cancel=None) -> LlmResult:
        for chunk in ("这是课程录音的", "校正后正文。"):
            if on_delta:
                on_delta(chunk)
        return LlmResult(
            text="这是课程录音的校正后正文。",
            usage={"total_tokens": 88},
            search_active=True,
            params={"web_search": True},
        )


def test_full_asr_to_correction_pipeline(
    db: Database, settings: AppSettings, tmp_path: Path
) -> None:
    asr_fake = FakeAsrClient()
    holder: dict[str, TaskManager] = {}
    asr_runner = AsrTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(),
        enqueue_correction=lambda path: holder["manager"].enqueue_transcription_result(path),
        client_factory=lambda key, cfg: asr_fake,
        history_dir=tmp_path / "history" / "asr",
    )
    correction_runner = CorrectionTaskRunner(
        db,
        settings_provider=lambda: settings,
        credentials=FakeCredentialStore(),
        client_factory=lambda profile, key: FakeLlmClient(),
        history_dir=tmp_path / "history" / "correction",
        prompt_loader=lambda use_custom: "测试用校正提示词",
    )
    manager = TaskManager(
        db,
        settings_provider=lambda: settings,
        asr_runner=asr_runner,
        correction_runner=correction_runner,
        poll_interval=0.02,
    )
    holder["manager"] = manager
    manager.start()
    try:
        audio = tmp_path / "lecture.mp3"
        audio.write_bytes(b"ID3" + b"\x00" * 128)
        task = manager.add_asr_tasks([audio]).added[0]
        manager.request_start([task.id])

        wait_until(lambda: db.get_task(task.id).status is TaskStatus.COMPLETED, timeout=10)
        assert asr_fake.upload_calls == 1 and asr_fake.submit_calls == 1

        asr_record = db.get_task(task.id)
        raw = Path(asr_record.output_path or "")
        assert raw.name == "lecture_stt_raw.md"
        assert raw.read_text(encoding="utf-8") == "这是课程录音的原始转写。\n"

        wait_until(lambda: len(db.list_tasks(TaskKind.CORRECTION)) == 1, timeout=10)
        correction = db.list_tasks(TaskKind.CORRECTION)[0]
        assert correction.status is TaskStatus.PENDING
        assert correction.queued is False
        assert correction.model == settings.active_profile().model
        assert correction.provider == settings.active_profile().provider

        manager.request_start(
            [correction.id], model=correction.model, provider=correction.provider
        )
        wait_until(
            lambda: db.get_task(correction.id).status is TaskStatus.COMPLETED, timeout=10
        )
        fixed = Path(db.get_task(correction.id).output_path or "")
        assert fixed.name == "lecture_stt_fixed.md"
        assert fixed.read_text(encoding="utf-8") == "这是课程录音的校正后正文。\n"
        assert Path(db.get_task(correction.id).source_path) == raw

        history = tmp_path / "history"
        assert (history / "asr" / task.id / "001_result.json").exists()
        assert (history / "correction" / correction.id / "001_stream.md").exists()
    finally:
        manager.shutdown(wait=True)


def test_restart_resumes_asr_query_without_resubmitting(
    db: Database, settings: AppSettings, tmp_path: Path
) -> None:
    asr_fake = FakeAsrClient()
    manager = TaskManager(
        db,
        settings_provider=lambda: settings,
        asr_runner=AsrTaskRunner(
            db,
            settings_provider=lambda: settings,
            credentials=FakeCredentialStore(),
            client_factory=lambda key, cfg: asr_fake,
            history_dir=tmp_path / "history",
        ),
        correction_runner=CorrectionTaskRunner(
            db,
            settings_provider=lambda: settings,
            credentials=FakeCredentialStore(),
            client_factory=lambda profile, key: FakeLlmClient(),
            history_dir=tmp_path / "history",
        ),
        poll_interval=0.02,
    )
    audio = tmp_path / "lecture.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 128)
    task = db.create_task(
        kind=TaskKind.ASR,
        source_path=str(audio.resolve()),
        file_name=audio.name,
        fingerprint="fp",
        file_size=audio.stat().st_size,
    )
    db.update_task(
        task.id,
        status=TaskStatus.PENDING.value,
        stage="应用重启，恢复云端任务查询",
        cloud_task_id="cloud-task-1",
        queued=1,
    )
    manager.start()
    try:
        wait_until(lambda: db.get_task(task.id).status is TaskStatus.COMPLETED, timeout=10)
        assert asr_fake.upload_calls == 0
        assert asr_fake.submit_calls == 0
        assert db.get_task(task.id).cloud_task_id == "cloud-task-1"
    finally:
        manager.shutdown(wait=True)
