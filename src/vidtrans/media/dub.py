"""Build a timeline-preserving dub track from synthesized clips."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from vidtrans.domain.errors import TaskCancelled, TtsError
from vidtrans.infra.process import ProcessRunner
from vidtrans.services.tts_service import TtsClip


@dataclass(frozen=True, slots=True)
class DubChunk:
    """A contiguous window of the final dub timeline."""

    start_ms: int
    end_ms: int
    clips: tuple[TtsClip, ...]


def _concat_list_entry(path: Path) -> str:
    """Format one FFmpeg concat-demuxer entry safely on every platform.

    FFmpeg's concat demuxer treats backslashes as escape characters, so Windows
    paths must use forward slashes. Single quotes are escaped using the
    demuxer's quoting convention.
    """

    posix = str(path).replace("\\", "/")
    escaped = posix.replace("'", "'\\''")
    return f"file '{escaped}'"


@dataclass(slots=True)
class DubResult:
    """Result of assembling a dub track."""

    output_path: str
    duration_ms: int
    chunks: int
    warnings: list[str] = field(default_factory=list)
    clips: list[TtsClip] = field(default_factory=list)


def plan_dub_chunks(
    clips: Sequence[TtsClip],
    video_duration_ms: int,
    *,
    max_chunk_s: float = 600.0,
    max_clips: int = 64,
) -> list[DubChunk]:
    """Split clips at cue boundaries into contiguous time windows.

    Windows always cover ``[0, video_duration_ms)`` with no gaps, and no cue
    is split across a boundary. The previous window is padded with silence
    up to the next cue's start by the builder.
    """

    if video_duration_ms <= 0:
        raise ValueError("video_duration_ms must be positive")
    ordered = sorted(clips, key=lambda clip: (clip.start_ms, clip.end_ms))
    chunks: list[DubChunk] = []
    current: list[TtsClip] = []
    window_start = 0
    for clip in ordered:
        if window_start > video_duration_ms:
            break
        should_cut = (
            bool(current)
            and (
                len(current) >= max_clips
                or (clip.end_ms - window_start) > max_chunk_s * 1000
            )
            and clip.start_ms > window_start
        )
        if should_cut:
            boundary = min(max(clip.start_ms, window_start), video_duration_ms)
            chunks.append(DubChunk(window_start, boundary, tuple(current)))
            window_start = boundary
            current = []
        current.append(clip)
    if current:
        chunks.append(DubChunk(window_start, video_duration_ms, tuple(current)))
    elif not chunks:
        chunks.append(DubChunk(0, video_duration_ms, ()))
    else:
        last = chunks[-1]
        if last.end_ms < video_duration_ms:
            chunks[-1] = DubChunk(last.start_ms, video_duration_ms, last.clips)
    return chunks


def _chunk_command(
    chunk: DubChunk,
    *,
    mode: str,
    original_audio: Path | None,
    mix_volume: float,
    ffmpeg_path: str,
    graph_path: Path,
    output_path: Path,
) -> list[str]:
    start_s = chunk.start_ms / 1000.0
    duration_s = max(0.001, (chunk.end_ms - chunk.start_ms) / 1000.0)
    use_original = mode == "mix" and original_audio is not None
    command: list[str] = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1"]
    input_index = 0
    original_index: int | None = None
    if use_original:
        command.extend(["-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}", "-i", str(original_audio)])
        original_index = input_index
        input_index += 1
    clip_indexes: list[int] = []
    for clip in chunk.clips:
        command.extend(["-i", clip.audio_path])
        clip_indexes.append(input_index)
        input_index += 1

    lines: list[str] = [f"anullsrc=r=48000:cl=stereo:d={duration_s:.3f}[base]"]
    mix_inputs = ["[base]"]
    if original_index is not None:
        lines.append(
            f"[{original_index}:a]volume={mix_volume:.3f},"
            f"aformat=sample_rates=48000:channel_layouts=stereo[orig]"
        )
        mix_inputs.append("[orig]")
    for index, (clip, input_idx) in enumerate(zip(chunk.clips, clip_indexes, strict=True)):
        filters = ["aformat=sample_rates=48000:channel_layouts=stereo"]
        if clip.tempo > 1.001:
            filters.append(f"atempo={clip.tempo:.4f}")
        delay = max(0, clip.start_ms - chunk.start_ms)
        filters.append(f"adelay={delay}|{delay}")
        lines.append(f"[{input_idx}:a]{','.join(filters)}[vc{index}]")
        mix_inputs.append(f"[vc{index}]")
    if len(mix_inputs) == 1:
        lines.append("[base]anull[out]")
    else:
        lines.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,"
            f"atrim=duration={duration_s:.3f}[out]"
        )
    graph_path.write_text(";\n".join(lines) + "\n", encoding="utf-8")
    command.extend(
        [
            "-filter_complex_script",
            str(graph_path),
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-t",
            f"{duration_s:.3f}",
            str(output_path),
        ]
    )
    return command


def build_dub_track(
    clips: Sequence[TtsClip],
    video_duration_ms: int,
    mode: str,
    original_audio: Path | None,
    output_path: Path,
    *,
    mix_volume: float = 0.15,
    ffmpeg_path: str,
    runner: ProcessRunner | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[float], None] | None = None,
    max_chunk_s: float = 600.0,
    max_clips: int = 64,
) -> DubResult:
    """Build a WAV dub track chunk by chunk and concatenate it.

    Each chunk is padded to its exact window, so silence between clips and
    cumulative drift are preserved. The final output is trimmed to the video
    duration.
    """

    if mode not in {"replace", "mix"}:
        raise ValueError("mode must be replace or mix")
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    chunks = plan_dub_chunks(
        clips, video_duration_ms, max_chunk_s=max_chunk_s, max_clips=max_clips
    )
    active_runner = runner or ProcessRunner()
    warnings: list[str] = []
    if mode == "mix" and original_audio is None:
        warnings.append("原视频没有音轨，mix 模式按 replace 处理")
    workdir = Path(tempfile.mkdtemp(prefix="vidtrans-dub-", dir=str(output_path.parent)))
    try:
        chunk_paths: list[Path] = []
        for index, chunk in enumerate(chunks):
            if is_cancelled is not None and is_cancelled():
                raise TaskCancelled("配音合成已取消")
            graph_path = workdir / f"chunk_{index:04d}.txt"
            chunk_output = workdir / f"chunk_{index:04d}.wav"
            command = _chunk_command(
                chunk,
                mode=mode,
                original_audio=original_audio,
                mix_volume=mix_volume,
                ffmpeg_path=ffmpeg_path,
                graph_path=graph_path,
                output_path=chunk_output,
            )
            result = active_runner.run(
                command,
                timeout_s=None,
                is_cancelled=is_cancelled,
                capture_stdout=True,
            )
            if result.cancelled:
                raise TaskCancelled("配音合成已取消")
            if not result.ok or not chunk_output.exists():
                raise TtsError("配音轨分块合成失败", detail=(result.stderr or "")[-1000:])
            chunk_paths.append(chunk_output)
            if on_progress is not None:
                on_progress((index + 1) / (len(chunks) + 1))

        if len(chunk_paths) == 1:
            shutil.copyfile(chunk_paths[0], output_path)
        else:
            concat_file = workdir / "concat.txt"
            lines = [_concat_list_entry(path) for path in chunk_paths]
            concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            result = active_runner.run(
                [
                    ffmpeg_path,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_file),
                    "-c",
                    "copy",
                    "-t",
                    f"{video_duration_ms / 1000.0:.3f}",
                    str(output_path),
                ],
                timeout_s=None,
                is_cancelled=is_cancelled,
                capture_stdout=True,
            )
            if result.cancelled:
                raise TaskCancelled("配音合成已取消")
            if not result.ok or not output_path.exists():
                raise TtsError("配音轨拼接失败", detail=(result.stderr or "")[-1000:])
        if on_progress is not None:
            on_progress(1.0)
        return DubResult(
            output_path=str(output_path),
            duration_ms=video_duration_ms,
            chunks=len(chunks),
            warnings=warnings,
            clips=list(clips),
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
