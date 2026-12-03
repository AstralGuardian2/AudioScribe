"""文件相关工具：校验、指纹、输出命名与安全写入。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

ASR_SUFFIX = "_stt_raw"
FIXED_SUFFIX = "_stt_fixed"

# 与百炼文件转写接口支持的音频格式保持一致；具体限制见 README。
AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
    ".flac",
    ".ogg",
    ".opus",
    ".wma",
    ".amr",
    ".mp4",
    ".mkv",
    ".m4v",
    ".webm",
}

MARKDOWN_EXTENSIONS = {".md", ".markdown"}

# 上限 2GB，与百炼临时 OSS 上传限制一致；真正的大小限制以接口校验为准。
MAX_AUDIO_BYTES = 2 * 1024 * 1024 * 1024

_NUMBERED_STEM = re.compile(r"^(?P<base>.+?)(?: \((?P<index>\d+)\))?$")


class ValidationError(ValueError):
    """用户可见的文件校验错误。"""


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_audio_file(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ValidationError(f"不支持的音频格式：{resolved.suffix or '无扩展名'}")
    if not resolved.is_file():
        raise ValidationError(f"文件不存在：{path}")
    size = resolved.stat().st_size
    if size == 0:
        raise ValidationError(f"文件为空：{resolved.name}")
    if size > MAX_AUDIO_BYTES:
        raise ValidationError(f"文件超过 2GB：{resolved.name}")
    return resolved


def validate_markdown_file(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.suffix.lower() not in MARKDOWN_EXTENSIONS:
        raise ValidationError(f"不是 Markdown 文件：{resolved.suffix or '无扩展名'}")
    if not resolved.is_file():
        raise ValidationError(f"文件不存在：{path}")
    if resolved.stat().st_size == 0:
        raise ValidationError(f"文件为空：{resolved.name}")
    return resolved


def split_numbered_stem(stem: str) -> tuple[str, int | None]:
    """拆分结尾的 `` (n)`` 编号，返回 (基础名, 编号)。"""
    match = _NUMBERED_STEM.match(stem)
    if not match:
        return stem, None
    index = match.group("index")
    return match.group("base"), int(index) if index and index.isdigit() else None


def unique_output_path(directory: Path, file_name: str) -> Path:
    """同名文件不覆盖，自动追加 (1)、(2)……"""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / file_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    index = 1
    while True:
        candidate = directory / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def asr_output_path(directory: Path, source: Path) -> Path:
    return unique_output_path(directory, f"{source.stem}{ASR_SUFFIX}.md")


def correction_output_base(source: Path) -> tuple[str, int | None]:
    """校正输出基础名与需要保留的编号（如果有）。"""
    base, index = split_numbered_stem(source.stem)
    if base.endswith(ASR_SUFFIX):
        fixed_base = f"{base[: -len(ASR_SUFFIX)]}{FIXED_SUFFIX}"
    elif base.endswith(FIXED_SUFFIX):
        fixed_base = f"{base}_corrected"
    else:
        fixed_base = f"{base}{FIXED_SUFFIX}"
    return fixed_base, index


def correction_output_name(source: Path) -> str:
    fixed_base, index = correction_output_base(source)
    numbered = f" ({index})" if index is not None else ""
    return f"{fixed_base}{numbered}.md"


def correction_output_path(directory: Path, source: Path) -> Path:
    """校正输出路径。

    输入末尾带 `` (n)`` 时保留编号（lecture_stt_raw (1).md → lecture_stt_fixed (1).md）；
    编号已被占用时递增到下一个可用编号，绝不覆盖。
    """
    directory.mkdir(parents=True, exist_ok=True)
    fixed_base, index = correction_output_base(source)
    if index is not None:
        candidate = directory / f"{fixed_base} ({index}).md"
        if not candidate.exists():
            return candidate
        index += 1
    else:
        candidate = directory / f"{fixed_base}.md"
        if not candidate.exists():
            return candidate
        index = 1
    while True:
        candidate = directory / f"{fixed_base} ({index}).md"
        if not candidate.exists():
            return candidate
        index += 1


def write_text_file(path: Path, content: str) -> None:
    """先写临时文件再替换，避免中断留下半个输出文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"
