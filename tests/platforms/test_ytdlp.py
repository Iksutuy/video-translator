"""yt-dlp wrapper tests with a fake process runner (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.fakes import FakeRunner
from vidtrans.domain.errors import (
    BotCheckError,
    DownloadError,
    LoginRequiredError,
    TaskCancelled,
    ValidationError,
)
from vidtrans.domain.models import VideoInfo
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.process import ProcessResult
from vidtrans.platforms.urls import validate_source_url
from vidtrans.platforms.ytdlp import (
    SubtitleChoice,
    YtDlpDownloader,
    choose_caption,
    classify_download_error,
    parse_download_progress,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "ytdlp" / "youtube_info.json"


def make_downloader(result: ProcessResult) -> tuple[YtDlpDownloader, FakeRunner]:
    runner = FakeRunner(result)
    downloader = YtDlpDownloader(
        runner=runner, resolve_url=lambda raw: validate_source_url(raw).canonical_url
    )
    return downloader, runner


def test_probe_parses_metadata() -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    downloader, runner = make_downloader(ProcessResult(0, stdout=json.dumps(data)))
    info = downloader.probe("https://youtu.be/dQw4w9WgXcQ")
    assert info.title == "Example video"
    assert info.duration_s == 212.0
    assert info.source_language == "en"
    assert "en" in info.manual_subtitles
    assert info.max_height == 1080
    args, kwargs = runner.calls[0]
    # Source checkouts may resolve either the yt-dlp console script (CI's uv
    # environment) or the module fallback; both are valid invocations.
    assert Path(args[0]).name in {"yt-dlp", "yt-dlp.exe"} or args[1:3] == ["-m", "yt_dlp"]
    assert "-J" in args
    assert "--no-playlist" in args
    assert kwargs["capture_stdout"] is True


def test_probe_error_classification() -> None:
    downloader, _ = make_downloader(ProcessResult(1, stderr="Sign in to confirm you're not a bot"))
    with pytest.raises(BotCheckError):
        downloader.probe("https://www.youtube.com/watch?v=dQw4w9WgXcQ")


def test_choose_caption_prefers_manual_and_language() -> None:
    info = VideoInfo(
        platform="youtube",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="x",
        duration_s=1,
        thumbnail_url=None,
        source_language="en",
        manual_subtitles={"en": [], "fr": []},
        automatic_captions={"en-orig": [], "fr": []},
    )
    assert choose_caption(info, None, "auto") == SubtitleChoice("manual", "en")
    assert choose_caption(info, "fr", "captions") == SubtitleChoice("manual", "fr")
    assert choose_caption(info, None, "asr") is None


def test_choose_caption_falls_back_to_auto() -> None:
    info = VideoInfo(
        platform="youtube",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="x",
        duration_s=1,
        thumbnail_url=None,
        source_language="en",
        manual_subtitles={},
        automatic_captions={"en-orig": [], "fr": []},
    )
    assert choose_caption(info, "en", "auto") == SubtitleChoice("auto", "en-orig")
    assert choose_caption(info, "fr", "auto") == SubtitleChoice("auto", "fr")
    assert choose_caption(info, "de", "auto") is None


def test_download_command_and_outputs(tmp_path: Path) -> None:
    target = tmp_path / "work"
    target.mkdir()
    video = target / "id.mkv"
    video.write_bytes(b"video")
    (target / "id.en.vtt").write_text("WEBVTT\n", encoding="utf-8")
    stdout = f"download:50/100\n{video}\n"
    downloader, runner = make_downloader(ProcessResult(0, stdout=stdout))
    progress: list[float] = []
    result = downloader.download(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        TaskOptions(max_height=720),
        target,
        SubtitleChoice("manual", "en"),
        None,
        progress.append,
        lambda: False,
    )
    assert result.video_path == str(video)
    assert result.subtitle_kind == "manual"
    assert progress == [0.5]
    args, _ = runner.calls[0]
    assert "720" in args[args.index("-f") + 1]
    assert "--write-subs" in args
    assert "--write-auto-subs" not in args
    assert "--cookies" not in args
    assert args[0] != "yt-dlp"


def test_download_auto_subtitle_and_cookie(tmp_path: Path) -> None:
    target = tmp_path / "work"
    target.mkdir()
    (target / "id.mkv").write_bytes(b"video")
    downloader, runner = make_downloader(ProcessResult(0, stdout=""))
    downloader.download(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        TaskOptions(),
        target,
        SubtitleChoice("auto", "en"),
        tmp_path / "cookies.txt",
        lambda _: None,
        lambda: False,
    )
    args, _ = runner.calls[0]
    assert "--write-auto-subs" in args
    assert "--cookies" in args


def test_download_cancelled() -> None:
    downloader, _ = make_downloader(ProcessResult(-1, cancelled=True))
    with pytest.raises(TaskCancelled):
        downloader.download(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            TaskOptions(),
            Path("."),
            None,
            None,
            lambda _: None,
            lambda: False,
        )


def test_download_without_video_raises(tmp_path: Path) -> None:
    downloader, _ = make_downloader(ProcessResult(0, stdout=""))
    with pytest.raises(DownloadError):
        downloader.download(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            TaskOptions(),
            tmp_path,
            None,
            None,
            lambda _: None,
            lambda: False,
        )


@pytest.mark.parametrize(
    ("text", "exc"),
    [
        ("Sign in to confirm you're not a bot", BotCheckError),
        ("Login required: cookies needed", LoginRequiredError),
        ("Requested format is not available", DownloadError),
        ("Unsupported URL: x", ValidationError),
        ("Connection timed out", DownloadError),
    ],
)
def test_error_classification(text: str, exc: type[Exception]) -> None:
    with pytest.raises(exc):
        raise classify_download_error(text)


def test_progress_parser() -> None:
    assert parse_download_progress("download:25/100") == 0.25
    assert parse_download_progress("[download] 12.5% of 10MiB") == 0.125
    assert parse_download_progress("nothing") is None
    assert parse_download_progress("download:1/0") is None


def _runtime_settings(tmp_path: Path) -> Any:
    from vidtrans.config import Settings

    return Settings(data_dir=tmp_path / "data", secret_key="test")


def test_probe_prefers_managed_standalone_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vidtrans.runtime.state import InstalledVersion, RuntimeState, save_state

    monkeypatch.delenv("VIDTRANS_YTDLP", raising=False)
    monkeypatch.delenv("VIDTRANS_BUNDLED_DIR", raising=False)
    from vidtrans.runtime import catalog, resolver

    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    settings = _runtime_settings(tmp_path)
    binary = (
        settings.data_path
        / "runtimes"
        / "yt-dlp"
        / "2026.12.12"
        / catalog.binary_name("yt-dlp", catalog.platform_key())
    )
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"binary")
    state = RuntimeState()
    tool = state.for_tool("yt-dlp")
    tool.active = "2026.12.12"
    tool.installed["2026.12.12"] = InstalledVersion("2026.12.12", "now", 6)
    save_state(settings.data_path, state)

    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    runner = FakeRunner(ProcessResult(0, stdout=json.dumps(data)))
    downloader = YtDlpDownloader(
        runner=runner,
        resolve_url=lambda raw: validate_source_url(raw).canonical_url,
        settings=settings,
    )
    downloader.probe("https://youtu.be/dQw4w9WgXcQ")
    args, _kwargs = runner.calls[0]
    assert args[0] == str(binary)
    assert args[1:3] == ["--no-color", "--no-playlist"]


def test_probe_uses_explicit_ytdlp_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_ytdlp = tmp_path / "yt-dlp"
    custom_ytdlp.write_text("fake")
    monkeypatch.setenv("VIDTRANS_YTDLP", str(custom_ytdlp))
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    runner = FakeRunner(ProcessResult(0, stdout=json.dumps(data)))
    downloader = YtDlpDownloader(
        runner=runner,
        resolve_url=lambda raw: validate_source_url(raw).canonical_url,
        settings=_runtime_settings(tmp_path),
    )
    downloader.probe("https://youtu.be/dQw4w9WgXcQ")
    args, _kwargs = runner.calls[0]
    assert args[0] == str(custom_ytdlp)


def test_probe_uses_hidden_cli_when_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.delenv("VIDTRANS_YTDLP", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    from vidtrans.runtime import resolver

    monkeypatch.setattr(resolver.shutil, "which", lambda _name: None)
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    runner = FakeRunner(ProcessResult(0, stdout=json.dumps(data)))
    downloader = YtDlpDownloader(
        runner=runner,
        resolve_url=lambda raw: validate_source_url(raw).canonical_url,
        settings=_runtime_settings(tmp_path),
    )
    downloader.probe("https://youtu.be/dQw4w9WgXcQ")
    args, _kwargs = runner.calls[0]
    assert args[0] == sys.executable
    assert args[1] == "_ytdlp"
