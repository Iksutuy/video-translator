"""Audio extraction and chunking for ASR/TTS."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.infra.process import ProcessRunner

_CHUNK_FILE_PATTERN = "chunk_%05d.mp3"
_CHUNK_FILE_RE = re.compile(r"^chunk_(\d+)\.mp3$")


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """One audio chunk and its offset inside the source audio."""

    path: Path
    offset_ms: int


def _run_ffmpeg(
    args: list[str],
    *,
    runner: ProcessRunner,
    is_cancelled: Callable[[], bool] | None = None,
    timeout_s: float | None = None,
) -> None:
    result = runner.run(
        args,
        timeout_s=timeout_s,
        is_cancelled=is_cancelled,
    )
    if result.cancelled:
        raise TaskCancelled("音频处理已取消")
    if result.timed_out:
        raise AsrError("音频处理超时")
    if not result.ok:
        raise AsrError("ffmpeg 音频处理失败", detail=(result.stderr or "")[-1000:])


def extract_audio(
    input_path: Path,
    output_path: Path,
    ffmpeg_path: str,
    *,
    codec: str = "mp3",
    runner: ProcessRunner | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Extract 16 kHz mono audio (MP3 48 kbps or WAV)."""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    codec_args = (
        ["-c:a", "libmp3lame", "-b:a", "48k"] if codec == "mp3" else ["-c:a", "pcm_s16le"]
    )
    args = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        *codec_args,
        str(output_path),
    ]
    _run_ffmpeg(args, runner=runner or ProcessRunner(), is_cancelled=is_cancelled)
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise AsrError("音频抽取失败：输出为空")
    return output_path


def chunk_audio(
    input_path: Path,
    output_dir: Path,
    ffmpeg_path: str,
    *,
    chunk_seconds: int = 600,
    runner: ProcessRunner | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[AudioChunk]:
    """Split an MP3/audio file at fixed intervals using the segment muxer."""

    if chunk_seconds <= 0:
        raise ValueError("chunk_seconds must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)
    pattern = output_dir / _CHUNK_FILE_PATTERN
    args = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-c",
        "copy",
        str(pattern),
    ]
    _run_ffmpeg(args, runner=runner or ProcessRunner(), is_cancelled=is_cancelled)
    matched: list[tuple[int, Path]] = []
    for path in output_dir.glob("chunk_*.mp3"):
        match = _CHUNK_FILE_RE.match(path.name)
        if match is None or not path.is_file():
            continue
        matched.append((int(match.group(1)), path))
    if not matched:
        raise AsrError("音频切片失败：没有生成分片")
    matched.sort(key=lambda item: (item[0], item[1].name))
    return [
        AudioChunk(path=path, offset_ms=index * chunk_seconds * 1000)
        for index, path in matched
    ]
