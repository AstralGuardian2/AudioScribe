"""手动验证真实 API 连通性（会产生真实请求，可能产生少量费用）。

这是唯一的“真实 API”入口，pytest 全部使用 Mock，不会调用收费接口。

用法（在项目根目录执行）：

    .venv\\Scripts\\python.exe -m audio_scribe.manual_check
    .venv\\Scripts\\python.exe -m audio_scribe.manual_check --skip-llm
    .venv\\Scripts\\python.exe -m audio_scribe.manual_check --llm anthropic
    .venv\\Scripts\\python.exe -m audio_scribe.manual_check --transcribe tests\\fixtures\\sample-speech-1m.mp3
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import paths, prompts
from .database import Database
from .logging_setup import setup_logging
from .providers.asr import DashScopeAsrClient, extract_text
from .providers.catalog import provider_info
from .providers.llm import LlmClient
from .services.model_refresh import fetch_models
from .settings import AppSettings


def check_asr(settings: AppSettings) -> bool:
    asr = settings.asr
    credentials = _credentials()
    print("\n== ASR（Qwen-Audio-ASR-Filetrans）==")
    print(f"服务商：{asr.provider}  地址：{asr.resolved_base_url()}")
    print(f"模型：{asr.model}")
    key = credentials.resolve(asr.credential_ref(), asr.credential.source, asr.credential.env_var)
    if not key:
        print("跳过：未配置 DashScope API Key")
        return False
    print(f"凭据：{credentials.describe(asr.credential_ref(), asr.credential.source, asr.credential.env_var).detail}")
    client = DashScopeAsrClient(key, base_url=asr.resolved_base_url())
    try:
        print("连接测试：", client.check_connection())
        return True
    except Exception as exc:  # noqa: BLE001
        print("连接测试失败：", exc)
        return False
    finally:
        client.close()


def transcribe_file(settings: AppSettings, path: Path) -> None:
    asr = settings.asr
    credentials = _credentials()
    key = credentials.resolve(asr.credential_ref(), asr.credential.source, asr.credential.env_var)
    if not key:
        print("无法转写：未配置 DashScope API Key")
        return
    print(f"\n== 完整转写测试：{path} ==")
    print(f"模型：{asr.model}")
    print(f"识别参数开关：{'启用' if asr.params_enabled else '关闭（使用模型默认参数）'}")
    params = asr.effective_params()
    print("参数：", params.build_parameters())
    client = DashScopeAsrClient(key, base_url=asr.resolved_base_url())
    try:
        print("1/4 上传音频…")
        file_url = client.upload_audio(path)
        print("2/4 提交任务…")
        task_id = client.submit(file_url, params=params)
        print(f"    task_id = {task_id}")
        print("3/4 等待结果（轮询间隔 3 秒）…")
        state = client.wait(task_id)
        print(
            "    云端状态 =", state.status,
            "用量 =", state.usage,
        )
        print("4/4 下载结果…")
        payload = client.download_transcript(state.transcription_url)
        text = extract_text(payload)
        print("\n----- 转写正文（前 500 字）-----")
        print(text[:500])
        print("----- 结束 -----")
        print(f"总字数：{len(text)}")
    except Exception as exc:  # noqa: BLE001
        print("转写失败：", exc)
    finally:
        client.close()


def check_llm(settings: AppSettings, provider_filter: str | None) -> None:
    print("\n== LLM 校正模型 ==")
    credentials = _credentials()
    for profile in settings.llm.profiles:
        if provider_filter and profile.provider != provider_filter:
            continue
        info = provider_info(profile.provider)
        if info is None:
            continue
        key = credentials.resolve(
            profile.credential_ref(), profile.credential.source, profile.credential.env_var
        )
        label = f"{profile.display_name()}（{profile.provider}/{profile.model}）"
        if not key:
            print(f"跳过 {label}：未配置 API Key")
            continue
        print(f"检查 {label} …")
        client = LlmClient(
            provider=info,
            model=profile.model,
            api_key=key,
            api_base=profile.client_api_base(),
            params=profile.params,
            timeout=60,
            num_retries=0,
        )
        try:
            result = client.check_connection()
            print(f"  ✓ 连接成功（{result['model']}，用量 {result['usage']}）")
        except Exception as exc:  # noqa: BLE001
            print(f"  ✗ {exc}")
    # 顺带打印一次模型列表（不消耗生成 token）
    if settings.llm.profiles:
        profile = settings.llm.profiles[0]
        key = credentials.resolve(
            profile.credential_ref(), profile.credential.source, profile.credential.env_var
        )
        if key:
            try:
                result = fetch_models(profile, key)
                print(f"\n模型列表（{profile.provider}）：{result.source} · {result.message}")
            except Exception as exc:  # noqa: BLE001
                print(f"\n模型列表获取失败：{exc}")


def _credentials():
    from .credentials import CredentialStore

    return CredentialStore()


def main() -> int:
    parser = argparse.ArgumentParser(description="AudioScribe 真实 API 连通性检查")
    parser.add_argument("--skip-asr", action="store_true", help="跳过 ASR 检查")
    parser.add_argument("--skip-llm", action="store_true", help="跳过 LLM 检查")
    parser.add_argument("--llm", help="只检查指定服务商 id")
    parser.add_argument("--transcribe", type=Path, help="上传并转写指定音频文件")
    args = parser.parse_args()

    paths.ensure_directories()
    setup_logging()
    prompts.ensure_default_prompt()
    settings = AppSettings.load()
    # 初始化数据库不是必须的，但确保 cache 目录可用（不影响检查）
    try:
        Database(paths.DB_PATH).close()
    except Exception:  # noqa: BLE001
        pass
    if not args.skip_asr:
        ok = check_asr(settings)
        if ok and args.transcribe:
            transcribe_file(settings, args.transcribe.resolve())
    if not args.skip_llm:
        check_llm(settings, args.llm)
    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
