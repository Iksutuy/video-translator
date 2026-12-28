"""Hard-subtitle fontsdir forwarding and real-ffmpeg managed font rendering."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from vidtrans.config import Settings
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.media import render as render_module
from vidtrans.media.render import (
    ENCODER_PROFILES,
    EncoderChoice,
    RenderResult,
    build_hard_subtitle_command,
    render_hard,
)
from vidtrans.subtitles.ass import build_ass

FONT_CANDIDATES = (
    Path(os.environ.get("VIDTRANS_TEST_FONT", "")),
    Path("/root/Projects/.tmp-font/NotoSansCJKsc-Regular.otf"),
)


def _ffmpeg_tools() -> tuple[str, str] | None:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    return (ffmpeg, ffprobe) if ffmpeg and ffprobe else None


def test_hard_command_includes_fontsdir_only_for_existing_dirs(
    tmp_path: Path,
) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    fonts_dir = tmp_path / "fonts"
    fonts_dir.mkdir()

    base = build_hard_subtitle_command(
        workdir,
        tmp_path / "input.mp4",
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
    )
    assert base[base.index("-vf") + 1] == "ass=subs.ass"

    with_fonts = build_hard_subtitle_command(
        workdir,
        tmp_path / "input.mp4",
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
        fonts_dir=fonts_dir,
    )
    assert with_fonts[with_fonts.index("-vf") + 1] == (
        "ass=subs.ass:fontsdir="
        + render_module._escape_filter_value(fonts_dir.as_posix())
    )

    missing = build_hard_subtitle_command(
        workdir,
        tmp_path / "input.mp4",
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
        fonts_dir=tmp_path / "missing-fonts",
    )
    assert missing[missing.index("-vf") + 1] == "ass=subs.ass"

    drive_fonts = tmp_path / "drive-fonts"
    drive_fonts.mkdir(parents=True)
    drive_cmd = build_hard_subtitle_command(
        workdir,
        tmp_path / "input.mp4",
        "subs.ass",
        "output.part.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=21,
        fonts_dir=drive_fonts,
    )
    assert drive_cmd[drive_cmd.index("-vf") + 1] == (
        "ass=subs.ass:fontsdir="
        + render_module._escape_filter_value(drive_fonts.as_posix())
    )


def test_escape_filter_value_applies_both_ffmpeg_levels() -> None:
    assert render_module._escape_filter_value("C:/fonts") == (
        "C" + "\\" * 3 + ":/fonts"
    )
    assert render_module._escape_filter_value("a,b;c") == r"a\,b\;c"
    assert render_module._escape_filter_value("plain/subs.ass") == "plain/subs.ass"


def test_render_hard_forwards_fonts_dir_and_keeps_ass_relative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fonts_dir = tmp_path / "data" / "fonts"
    fonts_dir.mkdir(parents=True)
    captured: dict[str, object] = {}

    def fake_probe(path: Path, settings: Settings, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(
            width=320, height=240, duration_ms=2000, has_audio=True, has_video=True
        )

    def fake_run_render(command: list[str], **kwargs: object) -> None:
        captured["command"] = command
        captured["workdir"] = kwargs["workdir"]

    monkeypatch.setattr(render_module, "probe_media", fake_probe)
    monkeypatch.setattr(render_module, "_run_render", fake_run_render)

    result = render_hard(
        tmp_path / "input.mp4",
        tmp_path / "out" / "output.mp4",
        [Cue(1, 0, 1000, "你好")],
        encoder=EncoderChoice("libx264"),
        preset="fast",
        crf=23,
        font_name="Noto Sans CJK SC",
        ffprobe_path="ffprobe",
        fonts_dir=fonts_dir,
    )

    command = captured["command"]
    assert isinstance(command, list)
    vf = command[command.index("-vf") + 1]
    assert vf == (
        "ass=subs.ass:fontsdir="
        + render_module._escape_filter_value(fonts_dir.as_posix())
    )
    assert captured["workdir"] == tmp_path / "out"
    assert result.mode == "hard"


def test_runtime_backend_passes_managed_fonts_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.cli as cli_module
    import vidtrans.pipeline.runtime as runtime_module
    from vidtrans.cli import FontMatch

    captured: dict[str, object] = {}

    def fake_render_hard(*args: object, **kwargs: object) -> RenderResult:
        captured.update(kwargs)
        return RenderResult(
            output_path=str(args[1]),
            mode="hard",
            duration_ms=1500,
            encoder="libx264",
            warnings=(),
        )

    monkeypatch.setattr(
        cli_module,
        "resolve_subtitle_font",
        lambda _settings, **_kwargs: FontMatch(
            family="Noto Sans CJK SC", path=str(tmp_path / "font.otf")
        ),
    )
    monkeypatch.setattr(runtime_module, "render_hard", fake_render_hard)
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ffmpeg_bin="/fake/bin/ffmpeg",
        ffprobe_bin="/fake/bin/ffprobe",
    )
    backend = runtime_module.RuntimeBackend(settings, object(), None)  # type: ignore[arg-type]
    backend._encoder = lambda _options: EncoderChoice("libx264")  # type: ignore[method-assign]

    result = backend.render_hard(
        tmp_path / "input.mp4",
        tmp_path / "output.mp4",
        [Cue(1, 0, 1000, "你好")],
        TaskOptions(),
        None,
        lambda _progress: None,
        lambda: False,
    )

    assert captured["fonts_dir"] == settings.data_path / "fonts"
    assert captured["font_name"] == "Noto Sans CJK SC"
    assert result.mode == "hard"


def test_runtime_backend_uses_resolved_fallback_font(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.cli as cli_module
    import vidtrans.pipeline.runtime as runtime_module
    from vidtrans.cli import FontMatch

    captured: dict[str, object] = {}

    def fake_render_hard(*args: object, **kwargs: object) -> RenderResult:
        captured.update(kwargs)
        return RenderResult(
            output_path=str(args[1]),
            mode="hard",
            duration_ms=1200,
            encoder="libx264",
            warnings=(),
        )

    monkeypatch.setattr(
        cli_module,
        "resolve_subtitle_font",
        lambda _settings, **_kwargs: FontMatch(
            family="WenQuanYi Zen Hei", path="/opt/wqy-zenhei.ttc"
        ),
    )
    monkeypatch.setattr(runtime_module, "render_hard", fake_render_hard)
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        ffmpeg_bin="/fake/bin/ffmpeg",
        ffprobe_bin="/fake/bin/ffprobe",
        ass_font="Noto Sans CJK SC",
    )
    backend = runtime_module.RuntimeBackend(settings, object(), None)  # type: ignore[arg-type]
    backend._encoder = lambda _options: EncoderChoice("libx264")  # type: ignore[method-assign]

    backend.render_hard(
        tmp_path / "input.mp4",
        tmp_path / "output.mp4",
        [Cue(1, 0, 1000, "你好")],
        TaskOptions(),
        None,
        lambda _progress: None,
        lambda: False,
    )

    assert captured["font_name"] == "WenQuanYi Zen Hei"
    assert captured["fonts_dir"] == settings.data_path / "fonts"


@pytest.mark.integration
def test_render_hard_real_ffmpeg_with_managed_font(tmp_path: Path) -> None:
    tools = _ffmpeg_tools()
    if not tools:
        pytest.skip("ffmpeg/ffprobe not installed")
    font_source = next((path for path in FONT_CANDIDATES if path.is_file()), None)
    if font_source is None:
        pytest.skip("managed test font not available")
    ffmpeg, ffprobe = tools
    fonts_dir = tmp_path / "data" / "fonts"
    fonts_dir.mkdir(parents=True)
    shutil.copy2(font_source, fonts_dir / "NotoSansCJKsc-Regular.otf")
    source = tmp_path / "input.mp4"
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
    output = tmp_path / "out" / "hard.mp4"

    result = render_hard(
        source,
        output,
        [Cue(1, 0, 2000, "你好，世界")],
        encoder=EncoderChoice("libx264"),
        preset="fast",
        crf=28,
        font_name="Noto Sans CJK SC",
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
        fonts_dir=fonts_dir,
    )

    assert result.mode == "hard"
    assert output.exists()
    assert output.stat().st_size > 0


def _make_color_video(ffmpeg: str, destination: Path) -> None:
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
            str(destination),
        ],
        check=True,
    )


@pytest.mark.integration
@pytest.mark.parametrize("directory", ["C:", "C:,;'[] fonts"])
def test_render_hard_real_ffmpeg_with_special_fonts_dir(
    tmp_path: Path, directory: str
) -> None:
    if os.name == "nt" and ":" in directory:
        pytest.skip("colon directory names are not portable to Windows")
    tools = _ffmpeg_tools()
    if not tools:
        pytest.skip("ffmpeg/ffprobe not installed")
    font_source = next((path for path in FONT_CANDIDATES if path.is_file()), None)
    if font_source is None:
        pytest.skip("managed test font not available")
    ffmpeg, ffprobe = tools
    fonts_dir = tmp_path / directory / "fonts"
    fonts_dir.mkdir(parents=True)
    font_path = fonts_dir / "NotoSansCJKsc-Regular.otf"
    shutil.copy2(font_source, font_path)
    source = tmp_path / "input.mp4"
    _make_color_video(ffmpeg, source)
    cues = [Cue(1, 0, 2000, "你好，世界")]

    # End-to-end render through render_hard with the escaped fontsdir.
    output = tmp_path / "out" / "hard.mp4"
    result = render_hard(
        source,
        output,
        cues,
        encoder=EncoderChoice("libx264"),
        preset="fast",
        crf=28,
        font_name="Noto Sans CJK SC",
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
        fonts_dir=fonts_dir,
    )
    assert result.mode == "hard"
    assert output.exists() and output.stat().st_size > 0

    # Diagnostic run with verbose logging proves libass loaded the managed
    # font file from the escaped fontsdir rather than silently falling back.
    workdir = tmp_path / "diag"
    workdir.mkdir()
    ass_text = build_ass(
        cues, 320, 240, preset="standard", font_name="Noto Sans CJK SC"
    )
    (workdir / "subs.ass").write_text(ass_text, encoding="utf-8")
    command = build_hard_subtitle_command(
        workdir,
        source,
        "subs.ass",
        "diag.mp4",
        encoder=ENCODER_PROFILES["libx264"],
        preset="fast",
        crf=28,
        ffmpeg_path=ffmpeg,
        fonts_dir=fonts_dir,
    )
    verbose = [
        "verbose" if part == "error" else part for part in command
    ]
    proc = subprocess.run(
        verbose, cwd=workdir, capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "Loading font file" in proc.stderr
    assert str(font_path) in proc.stderr
    assert "fontselect: (Noto Sans CJK SC" in proc.stderr
