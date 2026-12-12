"""Qwen-Audio-ASR-Filetrans 参数定义、默认值、校验与请求构造。

官方文档（2026-12 核实）：
https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api

本模块是 ASR 参数的唯一来源，职责分层：

- ``AsrParams``：统一的数据结构，GUI 只编辑它，不直接拼 API JSON；
- ``to_dict`` / ``from_dict``：``userconfig/settings.json`` 的持久化格式；
- ``build_parameters`` / ``build_request_payload``：只输出实际要提交的可选参数，
  未启用的参数按官方要求省略，不发送 ``null``；
- ``validate``：提交前的参数校验，错误信息可直接展示给用户。

注意本模型（Filetrans）使用 ``diarization_enabled``，不是同步 API 的
``speaker_diarization_enabled``；``language_hints`` 也是数组而不是旧模型的 ``language``。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

MODEL_ID = "qwen-audio-3.1-asr-flash-filetrans"

# 官方支持的语言代码（顺序与文档一致）
LANGUAGES: tuple[tuple[str, str], ...] = (
    ("zh", "中文"),
    ("en", "英文"),
    ("ja", "日语"),
    ("ko", "韩语"),
    ("vi", "越南语"),
    ("th", "泰语"),
    ("id", "印尼语"),
    ("ms", "马来语"),
    ("tl", "菲律宾语"),
    ("hi", "印地语"),
    ("ar", "阿拉伯语"),
    ("fr", "法语"),
    ("de", "德语"),
    ("es", "西班牙语"),
    ("pt", "葡萄牙语"),
    ("ru", "俄语"),
    ("it", "意大利语"),
    ("nl", "荷兰语"),
    ("sv", "瑞典语"),
    ("da", "丹麦语"),
    ("fi", "芬兰语"),
    ("no", "挪威语"),
    ("el", "希腊语"),
    ("pl", "波兰语"),
    ("cs", "捷克语"),
    ("hu", "匈牙利语"),
    ("ro", "罗马尼亚语"),
    ("bg", "保加利亚语"),
    ("hr", "克罗地亚语"),
    ("sk", "斯洛伐克语"),
)
LANGUAGE_CODES: dict[str, str] = dict(LANGUAGES)
MAX_LANGUAGE_HINTS = 4
DEFAULT_LANGUAGE_HINTS: tuple[str, ...] = ("zh", "en")

# 常用语言组合的快速选择
LANGUAGE_PRESETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("中文", ("zh",)),
    ("英文", ("en",)),
    ("中英", ("zh", "en")),
    ("中英日", ("zh", "en", "ja")),
)

VOCABULARY_WEIGHTS: tuple[int, ...] = (1, 2, 3, 4, 5, 50)
SUPER_WEIGHT = 50
MAX_SUPER_WORDS = 50
MAX_VOCABULARY_WORDS = 2000

SPEAKER_COUNT_MIN = 2
SPEAKER_COUNT_MAX = 100

# 官方限制：每轮 user/assistant 的 text 总长度不超过 400 字符
MAX_CONTEXT_CHARS = 400


class AsrParamError(ValueError):
    """ASR 参数不合法；消息可直接展示给用户。"""


def language_label(code: str) -> str:
    return LANGUAGE_CODES.get(code, code)


def _clean_word_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    words: list[str] = []
    for item in raw:
        word = str(item or "").strip()
        if word and word not in words:
            words.append(word)
    return words


def _clean_language_hints(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    hints: list[str] = []
    for item in raw:
        code = str(item or "").strip()
        if code in LANGUAGE_CODES and code not in hints:
            hints.append(code)
        if len(hints) >= MAX_LANGUAGE_HINTS:
            break
    return hints


def _clean_channel_id(raw: Any) -> list[int] | None:
    if not isinstance(raw, list):
        return None
    channels: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            continue
        try:
            index = int(item)
        except (TypeError, ValueError):
            continue
        if index >= 0 and index not in channels:
            channels.append(index)
    return channels or None


def _clean_vocabulary(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    vocabulary: dict[str, int] = {}
    super_words = 0
    for key, value in raw.items():
        word = str(key or "").strip()
        if not word:
            continue
        if isinstance(value, bool):
            continue
        try:
            weight = int(value)
        except (TypeError, ValueError):
            continue
        if weight not in VOCABULARY_WEIGHTS:
            continue
        if weight == SUPER_WEIGHT:
            if super_words >= MAX_SUPER_WORDS:
                continue
            super_words += 1
        if len(vocabulary) >= MAX_VOCABULARY_WORDS:
            break
        vocabulary[word] = weight
    return vocabulary


@dataclass
class SpecialWordFilter:
    """``special_word_filter`` 参数（提交时序列化为 JSON 字符串）。

    官方行为：**不传该参数时**会启用百炼内置敏感词表并把匹配词替换为等长 ``*``。
    因此本程序默认发送 ``{"system_reserved_filter": false}`` 显式关闭系统词表，
    避免正常讲话内容被意外屏蔽；自定义词表始终在关闭系统词表后继续生效。
    """

    system_reserved_filter: bool = False
    filter_with_signed: list[str] = field(default_factory=list)
    filter_with_empty: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"system_reserved_filter": self.system_reserved_filter}
        if self.filter_with_signed:
            data["filter_with_signed"] = {"word_list": list(self.filter_with_signed)}
        if self.filter_with_empty:
            data["filter_with_empty"] = {"word_list": list(self.filter_with_empty)}
        return data

    def to_json(self) -> str:
        """API 要求的 JSON 字符串值（httpx 会再次转义为普通的 JSON string）。"""
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    def validate(self) -> None:
        for label, words in (
            ("替换词", self.filter_with_signed),
            ("删除词", self.filter_with_empty),
        ):
            if not isinstance(words, list):
                raise AsrParamError(f"敏感词过滤的{label}列表必须是字符串数组。")
            if any(not str(word or "").strip() for word in words):
                raise AsrParamError(f"敏感词过滤的{label}不能为空。")

    @classmethod
    def from_dict(cls, data: Any) -> SpecialWordFilter:
        if isinstance(data, str) and data.strip():
            try:
                data = json.loads(data)
            except (json.JSONDecodeError, ValueError):
                data = {}
        data = data if isinstance(data, dict) else {}
        signed = data.get("filter_with_signed")
        empty = data.get("filter_with_empty")
        if isinstance(signed, dict):
            signed = signed.get("word_list")
        if isinstance(empty, dict):
            empty = empty.get("word_list")
        return cls(
            system_reserved_filter=bool(data.get("system_reserved_filter", False)),
            filter_with_signed=_clean_word_list(signed),
            filter_with_empty=_clean_word_list(empty),
        )


@dataclass
class AsrParams:
    """一次转写请求的全部可选参数；默认值 = 官方默认行为。"""

    language_hints: list[str] = field(default_factory=lambda: list(DEFAULT_LANGUAGE_HINTS))
    diarization_enabled: bool = False
    speaker_count: int | None = None
    vocabulary: dict[str, int] = field(default_factory=dict)
    vocabulary_id: str = ""
    keep_dialect: bool = False
    channel_id: list[int] | None = None
    context: str = ""
    special_word_filter: SpecialWordFilter = field(default_factory=SpecialWordFilter)

    # -- 持久化 -----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "language_hints": list(self.language_hints),
            "diarization_enabled": self.diarization_enabled,
            "speaker_count": self.speaker_count,
            "vocabulary": dict(self.vocabulary),
            "vocabulary_id": self.vocabulary_id,
            "keep_dialect": self.keep_dialect,
            "channel_id": list(self.channel_id) if self.channel_id else None,
            "context": self.context,
            "special_word_filter": self.special_word_filter.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> AsrParams:
        """从配置读取并做宽容清洗；缺失/非法字段回退到官方默认值。"""
        data = data if isinstance(data, dict) else {}
        if "language_hints" in data:
            language_hints = _clean_language_hints(data.get("language_hints"))
        else:
            language_hints = list(DEFAULT_LANGUAGE_HINTS)

        speaker_count = data.get("speaker_count")
        if isinstance(speaker_count, bool):
            speaker_count = None
        else:
            try:
                speaker_count = int(speaker_count) if speaker_count is not None else None
            except (TypeError, ValueError):
                speaker_count = None
        if speaker_count is not None and not SPEAKER_COUNT_MIN <= speaker_count <= SPEAKER_COUNT_MAX:
            speaker_count = None

        context = str(data.get("context") or "").strip()
        if len(context) > MAX_CONTEXT_CHARS:
            context = context[:MAX_CONTEXT_CHARS]

        return cls(
            language_hints=language_hints,
            diarization_enabled=bool(data.get("diarization_enabled", False)),
            speaker_count=speaker_count,
            vocabulary=_clean_vocabulary(data.get("vocabulary")),
            vocabulary_id=str(data.get("vocabulary_id") or "").strip(),
            keep_dialect=bool(data.get("keep_dialect", False)),
            channel_id=_clean_channel_id(data.get("channel_id")),
            context=context,
            special_word_filter=SpecialWordFilter.from_dict(data.get("special_word_filter")),
        )

    # -- 校验 -------------------------------------------------------------
    def validate(self) -> None:
        if not isinstance(self.diarization_enabled, bool):
            raise AsrParamError("diarization_enabled 必须是布尔值。")
        if not isinstance(self.keep_dialect, bool):
            raise AsrParamError("keep_dialect 必须是布尔值。")
        if not isinstance(self.vocabulary_id, str):
            raise AsrParamError("vocabulary_id 必须是字符串。")
        if not isinstance(self.context, str):
            raise AsrParamError("context 必须是字符串。")
        if not isinstance(self.special_word_filter, SpecialWordFilter):
            raise AsrParamError("special_word_filter 参数结构不正确。")

        if not isinstance(self.language_hints, list):
            raise AsrParamError("language_hints 必须是语言代码数组。")
        if len(self.language_hints) > MAX_LANGUAGE_HINTS:
            raise AsrParamError(f"language_hints 最多只能选择 {MAX_LANGUAGE_HINTS} 种语言。")
        if len(set(self.language_hints)) != len(self.language_hints):
            raise AsrParamError("language_hints 中存在重复的语言代码。")
        unknown = [code for code in self.language_hints if code not in LANGUAGE_CODES]
        if unknown:
            raise AsrParamError(f"不支持的语言代码：{', '.join(unknown)}。")

        if self.speaker_count is not None:
            if isinstance(self.speaker_count, bool) or not isinstance(self.speaker_count, int):
                raise AsrParamError("speaker_count 必须是整数。")
            if not SPEAKER_COUNT_MIN <= self.speaker_count <= SPEAKER_COUNT_MAX:
                raise AsrParamError(
                    f"speaker_count 必须在 {SPEAKER_COUNT_MIN} 到 {SPEAKER_COUNT_MAX} 之间。"
                )

        if not isinstance(self.vocabulary, dict):
            raise AsrParamError("vocabulary 必须是“热词 → 权重”的对象。")
        if len(self.vocabulary) > MAX_VOCABULARY_WORDS:
            raise AsrParamError(f"即时热词最多 {MAX_VOCABULARY_WORDS} 个。")
        super_words = 0
        for word, weight in self.vocabulary.items():
            if not str(word or "").strip():
                raise AsrParamError("即时热词不能为空。")
            if weight not in VOCABULARY_WEIGHTS:
                raise AsrParamError(
                    f"热词「{word}」的权重必须是 1～5，或超级热词 50。"
                )
            if weight == SUPER_WEIGHT:
                super_words += 1
        if super_words > MAX_SUPER_WORDS:
            raise AsrParamError(f"超级热词（权重 50）最多 {MAX_SUPER_WORDS} 个。")

        if self.channel_id is not None:
            if not isinstance(self.channel_id, list) or not self.channel_id:
                raise AsrParamError("channel_id 必须是至少包含一个音轨索引的数组。")
            for index in self.channel_id:
                if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                    raise AsrParamError("channel_id 的每个音轨索引必须是大于等于 0 的整数。")

        if len(self.context) > MAX_CONTEXT_CHARS:
            raise AsrParamError(f"上下文 context 最多 {MAX_CONTEXT_CHARS} 个字符。")

        self.special_word_filter.validate()

    # -- API 请求构造 -----------------------------------------------------
    def build_parameters(self) -> dict[str, Any]:
        """按官方文档构造 ``parameters``；未启用的可选参数一律省略。"""
        self.validate()
        parameters: dict[str, Any] = {}
        if self.channel_id:
            parameters["channel_id"] = list(self.channel_id)
        if self.language_hints:
            parameters["language_hints"] = list(self.language_hints)
        if self.diarization_enabled:
            parameters["diarization_enabled"] = True
            if self.speaker_count is not None:
                parameters["speaker_count"] = self.speaker_count
        if self.keep_dialect:
            parameters["keep_dialect"] = True
        if self.vocabulary_id.strip():
            parameters["vocabulary_id"] = self.vocabulary_id.strip()
        if self.vocabulary:
            parameters["vocabulary"] = dict(self.vocabulary)
        # 注意：这里必须始终发送，哪怕只有 system_reserved_filter=false。
        # 官方默认（不传该参数）会启用内置敏感词表，与“默认关闭”的产品要求相反。
        parameters["special_word_filter"] = self.special_word_filter.to_json()
        return parameters

    def build_context(self) -> list[dict[str, Any]] | None:
        """上下文增强：单条 user/input_text 消息，空文本时省略。"""
        text = self.context.strip()
        if not text:
            return None
        return [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            }
        ]

    def build_request_payload(self, model: str, file_url: str) -> dict[str, Any]:
        """完整的提交请求体；``file_urls`` 是数组（与旧模型的 ``file_url`` 不同）。"""
        file_url = (file_url or "").strip()
        if not file_url:
            raise AsrParamError("音频文件 URL 为空，无法提交转写任务。")
        payload_input: dict[str, Any] = {"file_urls": [file_url]}
        context = self.build_context()
        if context is not None:
            payload_input["context"] = context
        return {
            "model": model,
            "input": payload_input,
            "parameters": self.build_parameters(),
        }

    def request_snapshot(self) -> dict[str, Any]:
        """执行记录里保存的请求参数快照（parameters + 可选 context）。"""
        snapshot: dict[str, Any] = {"parameters": self.build_parameters()}
        context = self.build_context()
        if context is not None:
            snapshot["context"] = context
        return snapshot
