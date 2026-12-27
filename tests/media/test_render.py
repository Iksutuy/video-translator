"""Render command and ffmpeg integration tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from vidtrans.domain.transcript import Cue
from vidtrans.infra.device import DeviceCapabilities
from vidtrans.media.render import (
    ENCODER_PROFILES,
    EncoderChoice,
    build_hard_subtitle_command,
    build_soft_subtitle_command,
    parse_ffmpeg_progress,
    render_hard,
    render_soft,
    select_encoder,
)


def test_select_encoder_falls_back() -> None:
    assert select_encoder("auto", DeviceCapabilities(True, ("h264_nvenc",))).name == "h264_nvenc"
    assert select_encoder("auto", DeviceCapabilities(False, ())).name == "libx264"
    choice = select_encoder("h264_nvenc", DeviceCapabilities(False, ()))
    assert choice.name == "libx264" and choice.warnings


def test_encoder_profiles() -> None:
    assert "-crf" in ENCODER_PROFILES["libx264"].quality_args("fast", 21)
    nvenc = ENCODER_PROFILES["h264_nvenc"].quality_args("fast", 21)
    assert "-crf" not in nvenc and "-cq" in nvenc
    assert ENCODER_PROFILES["h264_videotoolbox"].quality_args("fast", 21) == ["-q:v", "58"]


def test_hard_command_uses_relative_ass_and_maps() -> None:
    workdir = Path("/tmp/work dir")
    base = build_hard_subtitle_command(
        workdir,
        Path("/tmp/input video.mkv"),
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
    )
    assert "ass=subs.ass" in base[base.index("-vf") + 1]
    assert "ass=/tmp" not in " ".join(base)
    assert base[base.index("-map") + 1] == "0:v:0"
    assert "0:a:0?" in base
    with_audio = build_hard_subtitle_command(
        workdir,
        Path("/tmp/input.mkv"),
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
        audio_override=Path("/tmp/dub.wav"),
    )
    assert with_audio.count("-i") == 2
    assert "1:a:0" in with_audio


def test_soft_command() -> None:
    command = build_soft_subtitle_command(
        Path("."), Path("/tmp/in.mkv"), "subs.srt", "output.part.mp4"
    )
    assert "-c:v" in command and command[command.index("-c:v") + 1] == "copy"
    assert "mov_text" in command
    assert "subs.srt" in command


def test_progress_parser() -> None:
    assert parse_ffmpeg_progress("out_time_us=5000000", 10000) == 0.5
    assert parse_ffmpeg_progress("foo=1", 10000) is None


def _ffmpeg_and_probe() -> tuple[str, str] | None:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    return (ffmpeg, ffprobe) if ffmpeg and ffprobe else None


@pytest.mark.integration
def test_render_hard_and_soft_real_ffmpeg(tmp_path: Path) -> None:
    tools = _ffmpeg_and_probe()
    if not tools:
        pytest.skip("ffmpeg/ffprobe not installed")
    ffmpeg, ffprobe = tools
    source = tmp_path / "with space" / "input.mp4"
    source.parent.mkdir()
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x240:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )
    cues = [Cue(1, 0, 2000, "你好，世界")]

    hard_out = tmp_path / "out dir" / "hard.mp4"
    result = render_hard(
        source,
        hard_out,
        cues,
        encoder=EncoderChoice("libx264"),
        preset="fast",
        crf=28,
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
    )
    assert result.mode == "hard"
    assert hard_out.exists()

    soft_out = tmp_path / "out dir" / "soft.mp4"
    soft = render_soft(
        source,
        soft_out,
        cues,
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
    )
    assert soft.mode == "soft"
    assert soft_out.exists()
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(soft_out)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert '"codec_type": "subtitle"' in probe.stdout


@pytest.mark.integration
def test_render_no_audio_and_cancel(tmp_path: Path) -> None:
    tools = _ffmpeg_and_probe()
    if not tools:
        pytest.skip("ffmpeg/ffprobe not installed")
    ffmpeg, ffprobe = tools
    source = tmp_path / "silent.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:d=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )
    out = tmp_path / "out.mp4"
    render_hard(
        source,
        out,
        [Cue(1, 0, 1000, "test")],
        encoder=EncoderChoice("libx264"),
        preset="fast",
        crf=30,
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
    )
    assert out.exists()

    from vidtrans.domain.errors import TaskCancelled

    cancelled_out = tmp_path / "cancelled.mp4"
    with pytest.raises(TaskCancelled):
        render_hard(
            source,
            cancelled_out,
            [Cue(1, 0, 1000, "test")],
            encoder=EncoderChoice("libx264"),
            preset="fast",
            crf=30,
            ffmpeg_path=ffmpeg,
            ffprobe_path=ffprobe,
            is_cancelled=lambda: True,
        )
    assert not cancelled_out.exists()
