"""TTS service cache and timing tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.domain.errors import TaskCancelled, TtsError
from vidtrans.domain.transcript import Cue
from vidtrans.providers.tts.base import TtsRequest
from vidtrans.services.tts_service import TtsService


class FakeProvider:
    def __init__(self, audio: bytes = b"audio") -> None:
        self.audio = audio
        self.calls = 0
        self.warnings: list[str] = []

    def synthesize(self, text, voice, speed, language):
        self.calls += 1
        return self.audio


class FakeCache:
    def __init__(self) -> None:
        self.data = {}

    def get_tts(self, key):
        return self.data.get(key)

    def put_tts(self, key, path, duration_ms):
        self.data[key] = (path, duration_ms)


def make_service(tmp_path: Path, provider=None, cache=None, duration=1000):
    return TtsService(
        provider or FakeProvider(),
        provider_model="tts-1",
        cache_dir=tmp_path / "cache",
        cache=cache or FakeCache(),
        duration_probe=lambda _path: duration,
    )


def test_synthesize_and_cache(tmp_path: Path) -> None:
    cache = FakeCache()
    provider = FakeProvider()
    service = make_service(tmp_path, provider, cache, duration=1000)
    cues = [Cue(1, 0, 1000, "你好"), Cue(2, 2000, 3000, "世界")]
    request = TtsRequest(voice="alloy")
    result = service.synthesize_cues(cues, request, lambda _: None, lambda: False)
    assert len(result.clips) == 2
    assert provider.calls == 2
    assert Path(result.clips[0].audio_path).exists()
    service.synthesize_cues(cues, request, lambda _: None, lambda: False)
    assert provider.calls == 2


def test_tempo_and_overlap_warning(tmp_path: Path) -> None:
    service = make_service(tmp_path, duration=4000)
    cues = [Cue(1, 0, 1000, "很长的字幕")]
    request = TtsRequest(voice="alloy", max_tempo=1.5, overlap_warn_ms=100)
    result = service.synthesize_cues(cues, request, lambda _: None, lambda: False)
    assert result.clips[0].tempo == 1.5
    assert result.warnings


def test_cancel(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    with pytest.raises(TaskCancelled):
        service.synthesize_cues(
            [Cue(1, 0, 1000, "你好")], TtsRequest(voice="alloy"), lambda _: None, lambda: True
        )


def test_video_too_long(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    with pytest.raises(TtsError):
        service.synthesize_cues(
            [Cue(1, 0, 1000, "你好")],
            TtsRequest(voice="alloy", max_duration_s=1),
            lambda _: None,
            lambda: False,
            video_duration_ms=2000,
        )
