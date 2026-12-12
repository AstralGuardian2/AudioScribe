"""ASR 参数（Qwen-Audio-ASR-Filetrans）定义、校验与请求构造测试。"""

from __future__ import annotations

import json

import pytest

from audio_scribe.providers.asr_params import (
    DEFAULT_LANGUAGE_HINTS,
    LANGUAGES,
    MAX_CONTEXT_CHARS,
    MAX_LANGUAGE_HINTS,
    MAX_SUPER_WORDS,
    AsrParamError,
    AsrParams,
    SpecialWordFilter,
)

MODEL = "qwen-audio-3.1-asr-flash-filetrans"


def test_language_list_matches_official_document() -> None:
    codes = [code for code, _label in LANGUAGES]
    assert codes[:4] == ["zh", "en", "ja", "ko"]
    assert len(codes) == len(set(codes))
    assert {"zh", "en", "ja", "ko", "vi", "th", "id", "ms", "tl", "hi"} <= set(codes)
    assert "yue" not in codes  # 粤语不是该接口支持的语言代码


def test_defaults_use_official_defaults_and_omit_optional_params() -> None:
    params = AsrParams()
    assert params.language_hints == list(DEFAULT_LANGUAGE_HINTS) == ["zh", "en"]

    parameters = params.build_parameters()
    # 只发送语言与“关闭系统预置敏感词”开关；其余可选项一律省略
    assert parameters == {
        "language_hints": ["zh", "en"],
        "special_word_filter": '{"system_reserved_filter":false}',
    }
    for key in (
        "channel_id",
        "diarization_enabled",
        "speaker_count",
        "keep_dialect",
        "vocabulary",
        "vocabulary_id",
    ):
        assert key not in parameters

    payload = params.build_request_payload(MODEL, "oss://bucket/audio.mp3")
    assert payload == {
        "model": MODEL,
        "input": {"file_urls": ["oss://bucket/audio.mp3"]},
        "parameters": parameters,
    }
    assert "context" not in payload["input"]


def test_auto_language_omits_language_hints() -> None:
    params = AsrParams(language_hints=[])
    assert "language_hints" not in params.build_parameters()


def test_full_advanced_parameters_and_context() -> None:
    params = AsrParams(
        language_hints=["zh", "en", "ja"],
        diarization_enabled=True,
        speaker_count=3,
        vocabulary={"祺元": 5, "洛柯": 50},
        vocabulary_id="vocab-123",
        keep_dialect=True,
        channel_id=[0, 1],
        context="课程背景：量子力学；专有名词：璇枢系统。",
        special_word_filter=SpecialWordFilter(
            system_reserved_filter=True,
            filter_with_signed=["测试"],
            filter_with_empty=["嗯", "那个"],
        ),
    )
    parameters = params.build_parameters()
    assert parameters["channel_id"] == [0, 1]
    assert parameters["language_hints"] == ["zh", "en", "ja"]
    assert parameters["diarization_enabled"] is True
    assert parameters["speaker_count"] == 3
    assert parameters["keep_dialect"] is True
    assert parameters["vocabulary_id"] == "vocab-123"
    assert parameters["vocabulary"] == {"祺元": 5, "洛柯": 50}

    # special_word_filter 是 API 要求的 JSON 字符串，而不是嵌套对象
    assert isinstance(parameters["special_word_filter"], str)
    filter_value = json.loads(parameters["special_word_filter"])
    assert filter_value == {
        "system_reserved_filter": True,
        "filter_with_signed": {"word_list": ["测试"]},
        "filter_with_empty": {"word_list": ["嗯", "那个"]},
    }

    payload = params.build_request_payload(MODEL, "oss://bucket/audio.mp3")
    assert payload["input"] == {
        "file_urls": ["oss://bucket/audio.mp3"],
        "context": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "课程背景：量子力学；专有名词：璇枢系统。",
                    }
                ],
            }
        ],
    }
    # 整个请求体必须是合法 JSON，且 JSON 字符串被正确转义
    encoded = json.dumps(payload, ensure_ascii=False)
    assert json.loads(encoded)["parameters"]["special_word_filter"] == parameters["special_word_filter"]


def test_special_word_filter_default_disables_system_filter() -> None:
    """官方“不传该参数”会启用预置词表；默认必须显式关闭。"""
    params = AsrParams()
    assert params.special_word_filter.system_reserved_filter is False
    value = json.loads(params.build_parameters()["special_word_filter"])
    assert value == {"system_reserved_filter": False}


def test_special_word_filter_escapes_quotes_and_backslashes() -> None:
    words = ['带"引号"的词', "带\\反斜杠", "普通词"]
    params = AsrParams(
        special_word_filter=SpecialWordFilter(filter_with_signed=words)
    )
    raw = params.build_parameters()["special_word_filter"]
    assert isinstance(raw, str)
    assert json.loads(raw)["filter_with_signed"]["word_list"] == words
    # 作为 JSON 字符串，再整体序列化后仍能还原
    assert json.loads(json.dumps(raw)) == raw


def test_speaker_count_and_diarization_semantics() -> None:
    # 未开启说话人分离时不发送 diarization / speaker_count
    parameters = AsrParams(speaker_count=3).build_parameters()
    assert "diarization_enabled" not in parameters
    assert "speaker_count" not in parameters

    parameters = AsrParams(diarization_enabled=True).build_parameters()
    assert parameters["diarization_enabled"] is True
    assert "speaker_count" not in parameters  # 自动由模型判断


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"language_hints": ["zh", "en", "ja", "ko", "fr"]}, "最多"),
        ({"language_hints": ["xx"]}, "不支持的语言代码"),
        ({"language_hints": ["zh", "zh"]}, "重复"),
        ({"diarization_enabled": True, "speaker_count": 1}, "2 到 100"),
        ({"diarization_enabled": True, "speaker_count": 101}, "2 到 100"),
        ({"vocabulary": {"热词": 6}}, "1～5"),
        ({"vocabulary": {"热词": 0}}, "1～5"),
        ({"channel_id": [-1]}, "大于等于 0"),
        ({"channel_id": []}, "至少"),
        ({"context": "字" * (MAX_CONTEXT_CHARS + 1)}, "400"),
        (
            {
                "vocabulary": {
                    f"超热词{index}": 50 for index in range(MAX_SUPER_WORDS + 1)
                }
            },
            "超级热词",
        ),
        ({"vocabulary_id": 123}, "字符串"),
        ({"context": 123}, "字符串"),
        ({"diarization_enabled": "yes"}, "布尔值"),
    ],
)
def test_validation_rejects_invalid_parameters(kwargs: dict, message: str) -> None:
    with pytest.raises(AsrParamError, match=message):
        AsrParams(**kwargs).validate()


def test_validation_accepts_max_limits() -> None:
    params = AsrParams(
        language_hints=["zh", "en", "ja", "ko"],
        diarization_enabled=True,
        speaker_count=100,
        channel_id=[0, 1, 2],
        context="字" * MAX_CONTEXT_CHARS,
        vocabulary={"超热词": 50},
    )
    params.validate()

    # language_hints 最多 4 个；官方规定超出时只取前 4 个，这里由 from_dict 清洗
    loaded = AsrParams.from_dict({"language_hints": ["zh", "en", "ja", "ko", "fr"]})
    assert loaded.language_hints == ["zh", "en", "ja", "ko"]
    assert len(loaded.language_hints) == MAX_LANGUAGE_HINTS


def test_persisted_roundtrip() -> None:
    params = AsrParams(
        language_hints=["ja"],
        diarization_enabled=True,
        speaker_count=2,
        vocabulary={"热词": 5, "超级": 50},
        vocabulary_id="vid",
        keep_dialect=True,
        channel_id=[0],
        context="上下文",
        special_word_filter=SpecialWordFilter(
            system_reserved_filter=True,
            filter_with_signed=["甲"],
            filter_with_empty=["乙"],
        ),
    )
    data = params.to_dict()
    assert data["special_word_filter"] == {
        "system_reserved_filter": True,
        "filter_with_signed": {"word_list": ["甲"]},
        "filter_with_empty": {"word_list": ["乙"]},
    }
    loaded = AsrParams.from_dict(data)
    assert loaded == params


def test_from_dict_ignores_legacy_qwen3_params_and_sanitizes() -> None:
    loaded = AsrParams.from_dict(
        {
            # 旧 qwen3-asr-flash-filetrans 参数，新模型不支持，应直接忽略
            "language": "zh",
            "enable_itn": False,
            "enable_words": True,
            "extra": {"x": 1},
            "channel_id": [0, -1, 2, 2],
            "speaker_count": 500,
            "vocabulary": {"好词": 5, "坏权重": 99, "": 3},
            "context": "字" * (MAX_CONTEXT_CHARS + 20),
            "special_word_filter": '{"filter_with_signed":{"word_list":["测试"]}}',
        }
    )
    assert loaded.language_hints == ["zh", "en"]  # 旧 language 不迁移，使用新默认
    assert loaded.channel_id == [0, 2]
    assert loaded.speaker_count is None
    assert loaded.vocabulary == {"好词": 5}
    assert len(loaded.context) == MAX_CONTEXT_CHARS
    assert loaded.special_word_filter.filter_with_signed == ["测试"]
    assert loaded.special_word_filter.system_reserved_filter is False

    # 显式空数组表示“自动识别”，不能被错误恢复成默认中英
    assert AsrParams.from_dict({"language_hints": []}).language_hints == []


def test_request_snapshot_contains_parameters_and_context() -> None:
    params = AsrParams(context="课程背景")
    snapshot = params.request_snapshot()
    assert snapshot["parameters"] == params.build_parameters()
    assert snapshot["context"][0]["content"][0]["text"] == "课程背景"
    assert "context" not in AsrParams().request_snapshot()
