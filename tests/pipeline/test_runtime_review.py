"""Regression tests for RuntimeBackend mix-mode audio and TTS progress."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.media.dub import DubResult
from vidtrans.media.probe import MediaInfo
from vidtrans.services.tts_service import TtsResult


class _TtsSettingsService:
    def __init__(self) -> None:
        self.config = {
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
            "model": "tts-1",
            "voice": "alloy",
            "default_voice": "alloy",
            "response_format": "mp3",
        }

    def get_provider(self, name: str):
        if name != "tts_cloud":
            raise KeyError(name)
        return dict(self.config)


def test_synthesize_dub_mix_passes_no_original_audio_for_silent_video(
    tmp_path: Path, settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.pipeline.runtime as runtime_module

    # synthesize_dub only needs ffmpeg to be configured; the assembly itself
    # is faked below, so this test must not depend on a PATH install.
    settings.ffmpeg_bin = "/fake/bin/ffmpeg"
    captured: dict[str, object] = {}

    class FakeTtsService:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def synthesize_cues(
            self, cues, request, on_progress, is_cancelled, video_duration_ms=None
        ):
            on_progress(0.5)
            on_progress(1.0)
            return TtsResult()

    def fake_build_dub_track(
        clips,
        video_duration_ms,
        mode,
        original_audio,
        output_path,
        *,
        on_progress=None,
        mix_volume=0.15,
        **kwargs,
    ):
        captured["original_audio"] = original_audio
        captured["mode"] = mode
        captured["mix_volume"] = mix_volume
        if on_progress is not None:
            on_progress(0.5)
            on_progress(1.0)
        return DubResult(
            output_path=str(output_path),
            duration_ms=video_duration_ms,
            chunks=1,
        )

    monkeypatch.setattr(runtime_module, "TtsService", FakeTtsService)
    monkeypatch.setattr(runtime_module, "build_dub_track", fake_build_dub_track)

    backend = runtime_module.RuntimeBackend(
        settings,
        _TtsSettingsService(),  # type: ignore[arg-type]
        client_factory=lambda **kwargs: SimpleNamespace(),
    )
    original = tmp_path / "video.mkv"
    original.write_bytes(b"video")
    events: list[float] = []

    backend.probe_media = lambda path: MediaInfo(
        width=1, height=1, duration_ms=1000, has_video=True, has_audio=False
    )  # type: ignore[method-assign]
    backend.synthesize_dub(
        [Cue(1, 0, 500, "hi")],
        TaskOptions(dubbing_mode="mix"),
        1000,
        original,
        tmp_path / "dub.wav",
        events.append,
        lambda: False,
    )

    assert captured["original_audio"] is None
    assert captured["mode"] == "mix"
    assert events == sorted(events)
    assert events[0] == pytest.approx(0.425)
    assert events[-1] == pytest.approx(1.0)

    captured.clear()
    events.clear()
    backend.probe_media = lambda path: MediaInfo(
        width=1, height=1, duration_ms=1000, has_video=True, has_audio=True
    )  # type: ignore[method-assign]
    backend.synthesize_dub(
        [Cue(1, 0, 500, "hi")],
        TaskOptions(dubbing_mode="mix"),
        1000,
        original,
        tmp_path / "dub.wav",
        events.append,
        lambda: False,
    )
    assert captured["original_audio"] == original


def test_runtime_check_ready_rejects_missing_media_tools(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from vidtrans.domain.errors import ConfigError
    from vidtrans.pipeline.runtime import RuntimeBackend

    settings.ffmpeg_bin = "/definitely/missing/ffmpeg"
    settings.ffprobe_bin = "/definitely/missing/ffprobe"
    backend = RuntimeBackend(settings, _TtsSettingsService(), None)
    with pytest.raises(ConfigError, match="ffmpeg"):
        backend.check_ready()
