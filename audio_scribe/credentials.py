"""API Key 存储与解析。

用户在每个配置里显式选择凭据来源：
- ``store``：直接输入的值，保存在 Windows 凭据管理器（keyring），配置文件只保存引用；
- ``env``：只保存环境变量名，调用时实时读取，绝不把变量值写入配置或日志。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable

SERVICE_NAME = "AudioScribe"

SOURCE_STORE = "store"
SOURCE_ENV = "env"
SOURCE_NONE = "none"

SOURCE_LABELS = {
    SOURCE_STORE: "系统凭据管理器",
    SOURCE_ENV: "环境变量",
    SOURCE_NONE: "未配置",
}

# 新建配置时“环境变量”模式的默认变量名。
DEFAULT_ENV_VARS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "xai": "XAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
    "volcengine": "VOLCENGINE_API_KEY",
    "dashscope": "DASHSCOPE_API_KEY",
    "bigmodel": "BIGMODEL_API_KEY",
    "zai": "ZAI_API_KEY",
    "custom": "CUSTOM_API_KEY",
    "bailian": "DASHSCOPE_API_KEY",
}


@dataclass(frozen=True)
class CredentialInfo:
    ref: str
    present: bool
    source: str  # store / env / none
    hint: str  # 掩码；不含完整密钥
    detail: str  # 给用户看的来源说明


class CredentialStore:
    """keyring 的最小封装；任何 keyring 异常都不应抛出不透明错误。"""

    def __init__(self, service: str = SERVICE_NAME) -> None:
        self.service = service

    @staticmethod
    def _keyring():  # 延迟导入，便于测试替换
        import keyring

        return keyring

    def resolve(self, ref: str, source: str, env_var: str = "") -> str | None:
        """按显式来源解析密钥；环境变量模式实时读取。"""
        if source == SOURCE_ENV:
            name = (env_var or "").strip()
            if not name:
                return None
            value = os.environ.get(name, "").strip()
            return value or None
        return self._from_keyring(ref)

    def set_secret(self, ref: str, secret: str) -> None:
        secret = secret.strip()
        if not secret:
            raise ValueError("API Key 不能为空")
        self._keyring().set_password(self.service, ref, secret)

    def delete(self, ref: str) -> None:
        try:
            self._keyring().delete_password(self.service, ref)
        except Exception:  # 不存在或后端不支持时忽略
            return

    def has_secret(self, ref: str) -> bool:
        return self._from_keyring(ref) is not None

    def describe(self, ref: str, source: str, env_var: str = "") -> CredentialInfo:
        if source == SOURCE_ENV:
            name = (env_var or "").strip()
            value = self.resolve(ref, source, env_var)
            if not name:
                return CredentialInfo(ref, False, SOURCE_ENV, "—", "未填写环境变量名")
            detail = f"环境变量 {name}"
            if not value:
                detail += "（当前系统未设置或为空）"
            return CredentialInfo(ref, bool(value), SOURCE_ENV, mask_secret(value), detail)
        secret = self.resolve(ref, SOURCE_STORE)
        if secret:
            return CredentialInfo(ref, True, SOURCE_STORE, mask_secret(secret), "系统凭据管理器")
        return CredentialInfo(ref, False, SOURCE_NONE, "—", "未保存")

    def collect_secrets(self, refs: Iterable[tuple[str, str, str]]) -> list[str]:
        """refs: (ref, source, env_var)。用于日志脱敏。"""
        secrets: list[str] = []
        for ref, source, env_var in refs:
            value = self.resolve(ref, source, env_var)
            if value and len(value) >= 8:
                secrets.append(value)
        return secrets

    def _from_keyring(self, ref: str) -> str | None:
        try:
            value = self._keyring().get_password(self.service, ref)
        except Exception:
            return None
        value = (value or "").strip()
        return value or None


def mask_secret(secret: str | None) -> str:
    if not secret:
        return "—"
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}{'*' * 8}{secret[-4:]}"


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """用已知密钥抹掉文本中的敏感内容，供错误信息/日志兜底。"""
    cleaned = text
    for secret in secrets:
        if secret and len(secret) >= 8:
            cleaned = cleaned.replace(secret, mask_secret(secret))
    return cleaned
