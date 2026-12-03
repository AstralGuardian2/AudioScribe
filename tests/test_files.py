"""输出命名、冲突处理、编号衔接与文件校验测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from audio_scribe.services import files


def test_split_numbered_stem() -> None:
    assert files.split_numbered_stem("lecture_01") == ("lecture_01", None)
    assert files.split_numbered_stem("lecture_01 (1)") == ("lecture_01", 1)
    assert files.split_numbered_stem("lecture_01 (12)") == ("lecture_01", 12)
    assert files.split_numbered_stem("lecture (a)") == ("lecture (a)", None)


def test_asr_output_name_from_audio(tmp_path: Path) -> None:
    source = tmp_path / "lecture_01.mp3"
    source.write_bytes(b"x")
    output = files.asr_output_path(tmp_path / "result", source)
    assert output.name == "lecture_01_stt_raw.md"


def test_correction_output_name_with_and_without_number(tmp_path: Path) -> None:
    assert files.correction_output_name(Path("lecture_01_stt_raw.md")) == "lecture_01_stt_fixed.md"
    assert files.correction_output_name(Path("lecture_01_stt_raw (1).md")) == "lecture_01_stt_fixed (1).md"
    assert files.correction_output_name(Path("lecture_01_stt_raw (12).md")) == "lecture_01_stt_fixed (12).md"
    assert files.correction_output_name(Path("lecture_01.md")) == "lecture_01_stt_fixed.md"
    assert files.correction_output_name(Path("lecture_01 (3).md")) == "lecture_01_stt_fixed (3).md"


def test_correction_output_keeps_number_or_increments(tmp_path: Path) -> None:
    directory = tmp_path / "result"
    directory.mkdir()
    source = directory / "lecture_stt_raw (2).md"
    source.write_text("x", encoding="utf-8")
    assert files.correction_output_path(directory, source).name == "lecture_stt_fixed (2).md"

    (directory / "lecture_stt_fixed (2).md").write_text("old", encoding="utf-8")
    assert files.correction_output_path(directory, source).name == "lecture_stt_fixed (3).md"


def test_correction_without_number_collision_appends_one(tmp_path: Path) -> None:
    directory = tmp_path / "result"
    directory.mkdir()
    source = Path("lecture_stt_raw.md")
    (directory / "lecture_stt_fixed.md").write_text("old", encoding="utf-8")
    assert files.correction_output_path(directory, source).name == "lecture_stt_fixed (1).md"


def test_no_silent_overwrite(tmp_path: Path) -> None:
    directory = tmp_path / "result"
    directory.mkdir()
    (directory / "a_stt_raw.md").write_text("first", encoding="utf-8")
    target = files.unique_output_path(directory, "a_stt_raw.md")
    assert target.name == "a_stt_raw (1).md"
    target.write_text("second", encoding="utf-8")
    assert files.unique_output_path(directory, "a_stt_raw.md").name == "a_stt_raw (2).md"


def test_validate_audio_file(tmp_path: Path) -> None:
    good = tmp_path / "good.WAV"
    good.write_bytes(b"RIFF")
    assert files.validate_audio_file(good) == good.resolve()

    with pytest.raises(files.ValidationError, match="不支持的音频格式"):
        files.validate_audio_file(tmp_path / "notes.txt")

    empty = tmp_path / "empty.mp3"
    empty.touch()
    with pytest.raises(files.ValidationError, match="文件为空"):
        files.validate_audio_file(empty)

    with pytest.raises(files.ValidationError, match="文件不存在"):
        files.validate_audio_file(tmp_path / "missing.mp3")


def test_validate_markdown_file(tmp_path: Path) -> None:
    good = tmp_path / "a.md"
    good.write_text("内容", encoding="utf-8")
    assert files.validate_markdown_file(good) == good.resolve()
    with pytest.raises(files.ValidationError):
        files.validate_markdown_file(tmp_path / "a.mp3")


def test_fingerprint_changes_with_content(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    path.write_bytes(b"abc")
    first = files.sha256_file(path)
    path.write_bytes(b"abcd")
    assert files.sha256_file(path) != first


def test_write_then_read_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "out" / "a.md"
    files.write_text_file(target, "正文\n")
    assert target.read_text(encoding="utf-8") == "正文\n"
    assert not list((tmp_path / "out").glob("*.part"))


def test_read_text_file_supports_gbk(tmp_path: Path) -> None:
    path = tmp_path / "gbk.md"
    path.write_bytes("中文内容".encode("gb18030"))
    assert files.read_text_file(path) == "中文内容"


def test_human_size() -> None:
    assert files.human_size(500) == "500 B"
    assert "KB" in files.human_size(2048)
