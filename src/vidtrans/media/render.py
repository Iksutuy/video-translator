"""Hard/soft subtitle rendering with CPU or optional hardware encoders."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from vidtrans.domain.errors import RenderError, TaskCancelled
from vidtrans.domain.transcript import Cue
from vidtrans.infra.device import DeviceCapabilities
from vidtrans.infra.process import ProcessRunner
from vidtrans.media.probe import probe_media
from vidtrans.subtitles.ass import build_ass
from vidtrans.subtitles.cues import write_srt

_SUPPORTED_ENCODERS = ("libx264", "h264_nvenc", "h264_videotoolbox")
_OUT_TIME = re.compile(r"out_time_us=(\d+)")


@dataclass(frozen=True, slots=True)
class EncoderProfile:
    """Encoder-specific quality arguments."""

    name: str
    pix_fmt: str = "yuv420p"

    def quality_args(self, preset: str, crf: int) -> list[str]:
        if self.name == "libx264":
            return ["-preset", preset, "-crf", str(crf)]
        if self.name == "h264_nvenc":
            return [
                "-preset",
                "p4" if preset == "medium" else "p2",
                "-rc",
                "vbr",
                "-cq",
                str(crf),
                "-b:v",
                "0",
            ]
        if self.name == "h264_videotoolbox":
            quality = max(1, min(100, 100 - 2 * crf))
            return ["-q:v", str(quality)]
        raise ValueError(f"unsupported encoder: {self.name}")


ENCODER_PROFILES = {name: EncoderProfile(name) for name in _SUPPORTED_ENCODERS}


@dataclass(frozen=True, slots=True)
class EncoderChoice:
    name: str
    warnings: tuple[str, ...] = ()


def select_encoder(requested: str, capabilities: DeviceCapabilities | Iterable[str] | None) -> EncoderChoice:
    """Choose an encoder; hardware failure falls back to libx264 with a warning."""

    available = (
        set(capabilities.hardware_encoders)
        if isinstance(capabilities, DeviceCapabilities)
        else set(capabilities or ())
    )
    if requested == "auto":
        for candidate in ("h264_nvenc", "h264_videotoolbox"):
            if candidate in available:
                return EncoderChoice(candidate)
        return EncoderChoice("libx264")
    if requested == "libx264":
        return EncoderChoice("libx264")
    if requested in _SUPPORTED_ENCODERS:
        if requested in available:
            return EncoderChoice(requested)
        return EncoderChoice(
            "libx264", (f"请求的硬件编码器 {requested} 不可用，已回退 libx264",)
        )
    return EncoderChoice("libx264", (f"未知编码器 {requested}，已使用 libx264",))


def parse_ffmpeg_progress(line: str, duration_ms: int) -> float | None:
    """Parse ``-progress pipe:1`` output_time_us into 0..1."""

    match = _OUT_TIME.search(line)
    if not match or duration_ms <= 0:
        return None
    return max(0.0, min(1.0, int(match.group(1)) / (duration_ms * 1000.0)))


_FILTER_OPTION_SPECIALS = re.compile(r"([\\':])")
_FILTERGRAPH_SPECIALS = re.compile(r"([\\':,;\[\]])")


def _escape_filter_option(value: str) -> str:
    """First-level ffmpeg escaping for one filter option value.

    Escapes the escaping characters (backslash, single quote) and the option
    separator ``:`` as described in ffmpeg-filters "Notes on filtergraph
    escaping".
    """

    return _FILTER_OPTION_SPECIALS.sub(r"\\\1", value)


def _escape_filtergraph(value: str) -> str:
    """Second-level ffmpeg escaping for embedding text in a filtergraph.

    In addition to the escaping characters and ``:``, the filtergraph special
    characters ``,;[]`` are escaped so the value cannot terminate the filter,
    the filterchain or a label.
    """

    return _FILTERGRAPH_SPECIALS.sub(r"\\\1", value)


def _escape_filter_value(value: str) -> str:
    """Apply both ffmpeg escaping levels to a literal filter option value."""

    return _escape_filtergraph(_escape_filter_option(value))


def _ass_filter_value(ass_name: str, fonts_dir: Path | str | None) -> str:
    """Build the ``ass`` filter value, adding ``fontsdir`` when the dir exists.

    Both the ASS filename and the fonts directory are escaped for ffmpeg's
    two-level filter syntax (option level, then filtergraph level), so Windows
    drive paths (``C:/...``) and directories containing ``, ; ' [ ] :`` survive
    the filtergraph and option parsers intact.  On Windows backslashes are
    normalized to forward slashes before escaping.
    """

    value = f"ass={_escape_filter_value(ass_name)}"
    if fonts_dir is None:
        return value
    fonts_path = Path(fonts_dir)
    if not fonts_path.is_dir():
        return value
    raw = str(fonts_path)
    if os.name == "nt":
        raw = raw.replace("\\", "/")
    return f"{value}:fontsdir={_escape_filter_value(raw)}"


def build_hard_subtitle_command(
    workdir: Path,
    input_path: Path,
    ass_name: str,
    output_name: str,
    *,
    encoder: EncoderProfile,
    preset: str,
    crf: int,
    audio_override: Path | None = None,
    has_audio: bool = True,
    ffmpeg_path: str = "ffmpeg",
    fonts_dir: Path | str | None = None,
) -> list[str]:
    """Build a hard-subtitle command; ASS uses a relative name inside workdir.

    ``fonts_dir`` (the managed ``<data>/fonts`` directory) is passed to the
    libass-backed ``ass`` filter as ``fontsdir=...`` when the directory exists;
    the ASS filename itself stays relative to ``workdir``.
    """

    command = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-i",
        str(input_path),
    ]
    if audio_override is not None:
        command.extend(["-i", str(audio_override)])
    command.extend(["-map", "0:v:0"])
    command.extend(["-map", "1:a:0"] if audio_override is not None else ["-map", "0:a:0?"])
    command.extend(
        [
            "-vf",
            _ass_filter_value(ass_name, fonts_dir),
            "-c:v",
            encoder.name,
            *encoder.quality_args(preset, crf),
            "-pix_fmt",
            encoder.pix_fmt,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            output_name,
        ]
    )
    return command


def build_soft_subtitle_command(
    workdir: Path,
    input_path: Path,
    srt_name: str,
    output_name: str,
    *,
    audio_override: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
) -> list[str]:
    """Build a video-copy remux command with a soft subtitle track."""

    command = [ffmpeg_path, "-y", "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "pipe:1", "-i", str(input_path), "-i", srt_name]
    if audio_override is not None:
        command.extend(["-i", str(audio_override)])
    command.extend(["-map", "0:v:0"])
    command.extend(["-map", "2:a:0"] if audio_override is not None else ["-map", "0:a:0?"])
    command.extend(
        [
            "-map",
            "1:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-c:s",
            "mov_text",
            "-metadata:s:s:0",
            "language=chi",
            "-movflags",
            "+faststart",
            output_name,
        ]
    )
    return command


@dataclass(frozen=True, slots=True)
class RenderResult:
    """Output of a render operation."""

    output_path: str
    mode: str
    duration_ms: int
    encoder: str
    warnings: tuple[str, ...] = ()


def _run_render(
    command: list[str],
    *,
    workdir: Path,
    temp_output: Path,
    output_path: Path,
    duration_ms: int,
    runner: ProcessRunner,
    is_cancelled: Callable[[], bool] | None,
    on_progress: Callable[[float], None] | None,
) -> None:
    def on_line(line: str) -> None:
        if on_progress is None:
            return
        progress = parse_ffmpeg_progress(line, duration_ms)
        if progress is not None:
            on_progress(progress)

    try:
        result = runner.run(
            command,
            timeout_s=None,
            is_cancelled=is_cancelled,
            on_stdout_line=on_line,
            capture_stdout=True,
            cwd=workdir,
        )
        if result.cancelled:
            raise TaskCancelled("压制已取消")
        if result.timed_out:
            raise RenderError("压制超时")
        if not result.ok:
            raise RenderError("ffmpeg 压制失败", detail=(result.stderr or result.stdout)[-1500:])
        if not temp_output.exists() or temp_output.stat().st_size == 0:
            raise RenderError("ffmpeg 没有生成有效输出")
        try:
            temp_output.replace(output_path)
        except OSError as exc:
            raise RenderError("无法写入最终输出文件", detail=str(exc)) from exc
    finally:
        if temp_output.exists():
            with suppress(OSError):
                temp_output.unlink()


def render_hard(
    input_path: Path,
    output_path: Path,
    cues: Sequence[Cue],
    *,
    encoder: EncoderChoice,
    preset: str,
    crf: int,
    style_preset: str = "standard",
    font_name: str | None = None,
    width: int | None = None,
    height: int | None = None,
    audio_override: Path | None = None,
    has_audio: bool = True,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str | None = None,
    fonts_dir: Path | str | None = None,
    runner: ProcessRunner | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> RenderResult:
    """Burn ASS subtitles into the video using a relative ASS path.

    ``fonts_dir`` is forwarded to the ``ass`` filter's ``fontsdir`` option so
    the managed font under ``<data>/fonts`` resolves during subtitle rendering.
    """

    workdir = output_path.parent
    workdir.mkdir(parents=True, exist_ok=True)
    if width is None or height is None:
        if not ffprobe_path:
            raise RenderError("缺少 ffprobe，无法读取视频尺寸")
        from vidtrans.config import Settings

        # probe_media needs a Settings object only for ffprobe lookup.
        probe_settings = Settings(data_dir=workdir, ffprobe_bin=ffprobe_path)
        info = probe_media(input_path, probe_settings, runner=runner)
        width, height, duration_ms, has_audio = info.width, info.height, info.duration_ms, info.has_audio
    else:
        from vidtrans.config import Settings

        if not ffprobe_path:
            raise RenderError("缺少 ffprobe，无法读取视频时长")
        duration_settings = Settings(data_dir=workdir, ffprobe_bin=ffprobe_path)
        info = probe_media(input_path, duration_settings, runner=runner)
        duration_ms = info.duration_ms
    if not width or not height:
        raise RenderError("无法读取视频尺寸")
    ass_text = build_ass(cues, width, height, preset=style_preset, font_name=font_name)
    (workdir / "subs.ass").write_text(ass_text, encoding="utf-8")
    temp_output = workdir / "output.part.mp4"
    command = build_hard_subtitle_command(
        workdir,
        input_path,
        "subs.ass",
        temp_output.name,
        encoder=ENCODER_PROFILES[encoder.name],
        preset=preset,
        crf=crf,
        audio_override=audio_override,
        has_audio=has_audio,
        ffmpeg_path=ffmpeg_path,
        fonts_dir=fonts_dir,
    )
    _run_render(
        command,
        workdir=workdir,
        temp_output=temp_output,
        output_path=output_path,
        duration_ms=duration_ms,
        runner=runner or ProcessRunner(),
        is_cancelled=is_cancelled,
        on_progress=on_progress,
    )
    if ffprobe_path:
        settings = Settings(data_dir=workdir, ffprobe_bin=ffprobe_path)
        final_info = probe_media(output_path, settings, runner=runner)
        if not final_info.has_video or final_info.duration_ms <= 0:
            raise RenderError("输出视频校验失败")
    return RenderResult(
        output_path=str(output_path),
        mode="hard",
        duration_ms=duration_ms,
        encoder=encoder.name,
        warnings=encoder.warnings,
    )


def render_soft(
    input_path: Path,
    output_path: Path,
    cues: Sequence[Cue],
    *,
    audio_override: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str | None = None,
    runner: ProcessRunner | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> RenderResult:
    """Remux a soft subtitle track without re-encoding video."""

    workdir = output_path.parent
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "subs.srt").write_text(write_srt(cues), encoding="utf-8")
    temp_output = workdir / "output.part.mp4"
    command = build_soft_subtitle_command(
        workdir,
        input_path,
        "subs.srt",
        temp_output.name,
        audio_override=audio_override,
        ffmpeg_path=ffmpeg_path,
    )
    from vidtrans.config import Settings

    if not ffprobe_path:
        raise RenderError("缺少 ffprobe，无法读取视频时长")
    settings = Settings(data_dir=workdir, ffprobe_bin=ffprobe_path)
    info = probe_media(input_path, settings, runner=runner)
    _run_render(
        command,
        workdir=workdir,
        temp_output=temp_output,
        output_path=output_path,
        duration_ms=info.duration_ms,
        runner=runner or ProcessRunner(),
        is_cancelled=is_cancelled,
        on_progress=on_progress,
    )
    return RenderResult(output_path=str(output_path), mode="soft", duration_ms=info.duration_ms, encoder="copy")
