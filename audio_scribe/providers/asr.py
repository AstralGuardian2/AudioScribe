"""阿里云百炼 Qwen-Audio-ASR-Filetrans 录音文件识别客户端。

实现依据 2026-12 官方文档（见 docs/research/qwen-audio-asr-filetrans.md）：
1. GET  /api/v1/uploads?action=getPolicy&model=qwen-audio-3.1-asr-flash-filetrans 取临时 OSS 上传凭证
2. POST {upload_host} 以 multipart/form-data 上传音频，得到 oss:// URL
3. POST /api/v1/services/audio/asr/transcription 提交异步任务（X-DashScope-Async: enable）
   请求体为 input.file_urls（数组）、input.context（可选）、parameters（必须，允许 {}）
4. GET  /api/v1/tasks/{task_id} 轮询状态；结果在 output.results[].transcription_url
5. POST /api/v1/tasks/{task_id}/cancel 取消（仅 PENDING 可取消）

本文件只负责 HTTP 调用与响应解析；参数定义/校验/请求体构造见 asr_params.py。
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..logging_setup import get_logger
from .asr_params import MODEL_ID, AsrParams

log = get_logger("asr")

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/api/v1"

DEFAULT_POLL_INTERVAL = 3.0
MAX_TASK_SECONDS = 12 * 3600
UPLOAD_CHUNK_SIZE = 1024 * 1024

STATUS_PENDING = "PENDING"
STATUS_RUNNING = "RUNNING"
STATUS_SUCCEEDED = "SUCCEEDED"
STATUS_FAILED = "FAILED"
STATUS_UNKNOWN = "UNKNOWN"

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
RETRYABLE_CODES = {"Throttling", "Throttling.RateQuota", "Throttling.AllocationQuota", "InternalError"}


class AsrError(Exception):
    """提交/查询失败。retryable 表示可以稍后重试。"""

    def __init__(self, message: str, *, code: str = "", retryable: bool = False, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.http_status = http_status


class AsrTaskExpired(AsrError):
    """云端任务不存在或结果已过期，只能重新转写。"""


class AsrCancelled(Exception):
    """本地取消信号触发。"""


@dataclass
class AsrTaskState:
    task_id: str
    status: str
    code: str = ""
    message: str = ""
    transcription_url: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict | None = None

    @property
    def finished(self) -> bool:
        return self.status in (STATUS_SUCCEEDED, STATUS_FAILED, STATUS_UNKNOWN)

    @property
    def usage_seconds(self) -> float | None:
        """兼容旧展示：优先取官方 ``usage.duration``（秒）。"""
        value = self.usage.get("duration", self.usage.get("seconds"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None


def _raise_for_response(response: httpx.Response, *, action: str) -> dict:
    """把 DashScope 错误响应转换成可读的 AsrError。"""
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        payload = {}
    code = str(payload.get("code") or payload.get("error", {}).get("code") or "") if isinstance(payload, dict) else ""
    message = str(payload.get("message") or payload.get("error", {}).get("message") or "") if isinstance(payload, dict) else ""
    text = message or response.text[:300] or response.reason_phrase
    retryable = response.status_code in RETRYABLE_STATUS or code in RETRYABLE_CODES
    raise AsrError(
        f"{action}失败（HTTP {response.status_code}）：{text}" + (f" [{code}]" if code else ""),
        code=code,
        retryable=retryable,
        http_status=response.status_code,
    )


def extract_text(payload: dict) -> str:
    """从结果 JSON 中取出完整正文；多音轨按顺序拼接。"""
    transcripts = payload.get("transcripts") if isinstance(payload, dict) else None
    if not isinstance(transcripts, list):
        return ""
    parts: list[str] = []
    for transcript in transcripts:
        if not isinstance(transcript, dict):
            continue
        text = str(transcript.get("text") or "").strip()
        if text:
            parts.append(text)
            continue
        sentences = transcript.get("sentences")
        if isinstance(sentences, list):
            sentence_text = "".join(str(sentence.get("text") or "") for sentence in sentences if isinstance(sentence, dict))
            if sentence_text.strip():
                parts.append(sentence_text.strip())
    return "\n\n".join(parts)


class DashScopeAsrClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        http_client: httpx.Client | None = None,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        request_timeout: float = 60.0,
        upload_timeout: float = 1800.0,
    ) -> None:
        if not api_key.strip():
            raise AsrError("未配置 DashScope API Key，请在设置中填写。")
        self.api_key = api_key.strip()
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.poll_interval = poll_interval
        self.request_timeout = request_timeout
        self.upload_timeout = upload_timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=request_timeout, follow_redirects=True)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> DashScopeAsrClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- 连通性 -----------------------------------------------------------
    def check_connection(self) -> str:
        """用免费的「获取上传凭证」接口验证 API Key 与地址是否可用。"""
        policy = self._get_upload_policy()
        max_size = policy.get("max_file_size_mb", "?")
        return f"连接成功（允许上传 {max_size} MB，凭证有效期 {policy.get('expire_in_seconds', '?')} 秒）"

    # -- 上传 -------------------------------------------------------------
    def upload_audio(self, audio_path: Path, *, on_stage: Callable[[str], None] | None = None) -> str:
        policy = self._get_upload_policy()
        self._check_upload_size(audio_path, policy)
        if on_stage:
            on_stage("上传音频到百炼临时存储")
        key = self._build_object_key(policy, audio_path)
        upload_host = str(policy.get("upload_host") or "").rstrip("/")
        if not upload_host:
            raise AsrError("获取上传凭证失败：响应缺少 upload_host")

        form_fields = {
            "OSSAccessKeyId": str(policy.get("oss_access_key_id") or ""),
            "Signature": str(policy.get("signature") or ""),
            "policy": str(policy.get("policy") or ""),
            "x-oss-object-acl": str(policy.get("x_oss_object_acl") or "private"),
            "x-oss-forbid-overwrite": str(policy.get("x_oss_forbid_overwrite") or "true"),
            "key": key,
            "success_action_status": "200",
        }
        try:
            with audio_path.open("rb") as handle:
                files = {"file": (audio_path.name, handle, "application/octet-stream")}
                response = self._client.post(
                    upload_host,
                    data=form_fields,
                    files=files,
                    timeout=httpx.Timeout(self.upload_timeout, connect=30.0),
                )
        except httpx.HTTPError as exc:
            raise AsrError(f"上传音频失败：{exc}", retryable=True) from exc

        if response.status_code != 200:
            self._raise_upload_error(response)
        return f"oss://{key}"

    def _get_upload_policy(self) -> dict:
        url = f"{self.base_url}/uploads"
        params = {"action": "getPolicy", "model": MODEL_ID}
        try:
            response = self._client.get(url, params=params, headers=self._auth_headers(), timeout=self.request_timeout)
        except httpx.HTTPError as exc:
            raise AsrError(f"获取上传凭证失败：{exc}", retryable=True) from exc
        if response.status_code != 200:
            _raise_for_response(response, action="获取上传凭证")
        payload = response.json()
        policy = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(policy, dict) or not policy.get("upload_host"):
            raise AsrError("获取上传凭证失败：响应格式异常")
        return policy

    @staticmethod
    def _check_upload_size(audio_path: Path, policy: dict) -> None:
        size = audio_path.stat().st_size
        if size > 1024 * 1024 * 1024:
            raise AsrError("音频文件超过 1GB，无法通过百炼临时存储上传。")
        max_mb = policy.get("max_file_size_mb")
        try:
            limit = float(max_mb) * 1024 * 1024
        except (TypeError, ValueError):
            return
        if limit and size > limit:
            raise AsrError(f"音频文件超过该模型允许的上传大小（{max_mb} MB）。")

    @staticmethod
    def _build_object_key(policy: dict, audio_path: Path) -> str:
        upload_dir = str(policy.get("upload_dir") or "").strip("/")
        safe_name = "".join(ch for ch in audio_path.name if ch not in '\\/:*?"<>|')
        key_name = f"{uuid.uuid4().hex[:12]}_{safe_name}"
        return f"{upload_dir}/{key_name}" if upload_dir else key_name

    @staticmethod
    def _raise_upload_error(response: httpx.Response) -> None:
        body = response.text[:500]
        code = ""
        message = body
        if "<Code>" in body:
            try:
                import xml.etree.ElementTree as ElementTree

                root = ElementTree.fromstring(body)
                code = root.findtext("Code") or ""
                message = root.findtext("Message") or body
            except ElementTree.ParseError:
                pass
        raise AsrError(f"上传音频到临时存储失败（HTTP {response.status_code}）：{message}", code=code)

    # -- 提交 / 查询 / 下载 ----------------------------------------------
    def submit(self, file_url: str, *, params: AsrParams) -> str:
        """提交异步任务。请求体由 AsrParams 统一构造（file_urls 数组）。"""
        payload = params.build_request_payload(MODEL_ID, file_url)
        headers = {**self._auth_headers(), "X-DashScope-Async": "enable"}
        if file_url.startswith("oss://"):
            headers["X-DashScope-OssResourceResolve"] = "enable"
        response = self._request_with_retry(
            "POST", f"{self.base_url}/services/audio/asr/transcription", headers=headers, json=payload
        )
        body = response.json()
        task_id = str((body.get("output") or {}).get("task_id") or "") if isinstance(body, dict) else ""
        if not task_id:
            raise AsrError(f"提交转写任务失败：响应中没有 task_id（{str(body)[:200]}）")
        log.info("ASR 任务已提交 task_id=%s model=%s", task_id, MODEL_ID)
        return task_id

    def fetch(self, task_id: str) -> AsrTaskState:
        response = self._request_with_retry(
            "GET", f"{self.base_url}/tasks/{task_id}", headers=self._auth_headers()
        )
        body = response.json() if response.content else {}
        output = body.get("output") if isinstance(body, dict) else None
        output = output if isinstance(output, dict) else {}
        status = str(output.get("task_status") or STATUS_UNKNOWN)
        code = str(output.get("code") or "")
        message = str(output.get("message") or "")
        usage = body.get("usage") if isinstance(body, dict) else None
        usage = dict(usage) if isinstance(usage, dict) else {}

        # 新模型：结果在 output.results[]（每个子任务一个），单文件上传时取第一个成功项。
        transcription_url = str(output.get("transcription_url") or "")
        results = output.get("results")
        if isinstance(results, list):
            subtasks = [item for item in results if isinstance(item, dict)]
            succeeded = [
                item
                for item in subtasks
                if str(item.get("subtask_status") or "") == STATUS_SUCCEEDED
            ]
            failed = [
                item
                for item in subtasks
                if str(item.get("subtask_status") or "") == STATUS_FAILED
            ]
            url = next(
                (
                    str(item.get("transcription_url") or "")
                    for item in succeeded
                    if item.get("transcription_url")
                ),
                "",
            )
            if url:
                transcription_url = url
            if status == STATUS_SUCCEEDED and not succeeded and failed:
                status = STATUS_FAILED
                code = str(failed[0].get("code") or code)
                message = str(failed[0].get("message") or message)

        # 兼容旧版响应：output.result.transcription_url
        legacy = output.get("result") if isinstance(output.get("result"), dict) else {}
        if not transcription_url:
            transcription_url = str(legacy.get("transcription_url") or "")

        return AsrTaskState(
            task_id=task_id,
            status=status,
            code=code,
            message=message,
            transcription_url=transcription_url,
            usage=usage,
            raw=body if isinstance(body, dict) else {},
        )

    def wait(
        self,
        task_id: str,
        *,
        should_cancel: Callable[[], bool] | None = None,
        on_status: Callable[[AsrTaskState], None] | None = None,
        timeout: float = MAX_TASK_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> AsrTaskState:
        """轮询到 SUCCEEDED；FAILED/UNKNOWN 抛异常；取消抛 AsrCancelled。"""
        deadline = time.monotonic() + timeout
        consecutive_errors = 0
        while time.monotonic() < deadline:
            if should_cancel and should_cancel():
                raise AsrCancelled()
            try:
                state = self.fetch(task_id)
            except AsrError as exc:
                if not exc.retryable:
                    raise
                consecutive_errors += 1
                if consecutive_errors > 20:
                    raise
                log.warning("查询 ASR 任务失败（第 %s 次），稍后重试: %s", consecutive_errors, exc)
                self._sleep_cancellable(self.poll_interval * 2, should_cancel, sleep)
                continue
            consecutive_errors = 0
            if on_status:
                on_status(state)
            if state.status == STATUS_SUCCEEDED:
                return state
            if state.status == STATUS_FAILED:
                detail = f"{state.code or 'FAILED'} {state.message}".strip()
                raise AsrError(f"云端转写失败：{detail}", code=state.code)
            if state.status == STATUS_UNKNOWN:
                raise AsrTaskExpired(
                    "云端任务不存在或已过期，无法恢复结果，需要重新转写。",
                    code=state.code or STATUS_UNKNOWN,
                )
            self._sleep_cancellable(self.poll_interval, should_cancel, sleep)
        raise AsrError("等待云端转写超时（超过 12 小时）。", retryable=True)

    def download_transcript(self, transcription_url: str) -> dict:
        if not transcription_url:
            raise AsrError("云端结果中没有 transcription_url")
        try:
            response = self._client.get(transcription_url, timeout=httpx.Timeout(120.0, connect=30.0))
        except httpx.HTTPError as exc:
            raise AsrError(f"下载转写结果失败：{exc}", retryable=True) from exc
        if response.status_code != 200:
            _raise_for_response(response, action="下载转写结果")
        try:
            return response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise AsrError("下载的转写结果不是合法 JSON") from exc

    def cancel(self, task_id: str) -> bool:
        """尝试取消云端任务；仅 PENDING 可取消，失败返回 False 而不是抛异常。"""
        try:
            response = self._client.post(
                f"{self.base_url}/tasks/{task_id}/cancel",
                headers=self._auth_headers(),
                timeout=self.request_timeout,
            )
        except httpx.HTTPError as exc:
            log.warning("取消云端任务请求失败: %s", exc)
            return False
        if response.status_code == 200:
            log.info("已取消云端 ASR 任务 %s", task_id)
            return True
        log.warning("云端任务无法取消（HTTP %s）: %s", response.status_code, response.text[:200])
        return False

    # -- 内部 -------------------------------------------------------------
    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _request_with_retry(self, method: str, url: str, *, retries: int = 3, **kwargs) -> httpx.Response:
        delay = 2.0
        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                response = self._client.request(method, url, timeout=self.request_timeout, **kwargs)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == retries:
                    break
                time.sleep(delay)
                delay *= 2
                continue
            if response.status_code == 200:
                return response
            error = None
            try:
                _raise_for_response(response, action="请求百炼接口")
            except AsrError as exc:
                error = exc
            assert error is not None
            if not error.retryable or attempt == retries:
                raise error
            log.warning("百炼接口暂时失败（第 %s 次），%.0f 秒后重试: %s", attempt, delay, error)
            time.sleep(delay)
            delay *= 2
        raise AsrError(f"请求百炼接口失败：{last_error}", retryable=True)

    @staticmethod
    def _sleep_cancellable(seconds: float, should_cancel: Callable[[], bool] | None,
                           sleep: Callable[[float], None]) -> None:
        remaining = seconds
        while remaining > 0:
            if should_cancel and should_cancel():
                raise AsrCancelled()
            step = min(0.5, remaining)
            sleep(step)
            remaining -= step
