"""Faster-whisper provider tests with a fake model."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from vidtrans.domain.errors import AsrUnavailableError, TaskCancelled
from vidtrans.providers.asr.faster_whisper import FasterWhisperProvider


class FakeModel:
    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, path, **kwargs):
        self.calls += 1
        segments = [
            SimpleNamespace(
                start=0.0,
                end=1.5,
                text="hello world",
                words=[
                    SimpleNamespace(word="hello", start=0.0, end=0.6),
                    SimpleNamespace(word="world", start=0.7, end=1.4),
                ],
            ),
            SimpleNamespace(start=2.0, end=3.0, text=" next ", words=[]),
        ]
        return iter(segments), SimpleNamespace(duration=3.0)


def test_maps_segments_and_words(tmp_path: Path) -> None:
    model = FakeModel()
    factory_calls = []

    def factory(name, **kwargs):
        factory_calls.append((name, kwargs))
        return model

    provider = FasterWhisperProvider(
        "small", "cpu", "int8", model_factory=factory, cuda_detector=lambda: False
    )
    progress: list[float] = []
    segments = provider.transcribe(tmp_path / "a.mp3", "en", progress.append, lambda: False)
    assert len(segments) == 2
    assert segments[0].words[0].text == "hello"
    assert segments[1].text == "next"
    assert progress[-1] == 1.0
    assert len(factory_calls) == 1
    assert factory_calls[0][1]["device"] == "cpu"


def test_auto_uses_cuda_when_available(tmp_path: Path) -> None:
    calls = []

    def factory(name, **kwargs):
        calls.append(kwargs)
        return FakeModel()

    provider = FasterWhisperProvider("small", "auto", "auto", model_factory=factory, cuda_detector=lambda: True)
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert calls[0]["device"] == "cuda"
    assert calls[0]["compute_type"] == "float16"


def test_auto_cuda_load_falls_back_to_cpu(tmp_path: Path) -> None:
    calls = []

    def factory(name, **kwargs):
        calls.append(kwargs)
        if kwargs["device"] == "cuda":
            raise RuntimeError("CUDA missing")
        return FakeModel()

    provider = FasterWhisperProvider("small", "auto", "auto", model_factory=factory, cuda_detector=lambda: True)
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert calls[-1]["device"] == "cpu"
    assert provider.warnings


def test_explicit_gpu_without_cuda_fails(tmp_path: Path) -> None:
    provider = FasterWhisperProvider("small", "cuda", "float16", cuda_detector=lambda: False)
    with pytest.raises(AsrUnavailableError):
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)


def test_cancel_between_segments(tmp_path: Path) -> None:
    provider = FasterWhisperProvider("small", "cpu", "int8", model_factory=lambda *a, **k: FakeModel(), cuda_detector=lambda: False)
    state = {"calls": 0}

    def cancelled() -> bool:
        state["calls"] += 1
        return state["calls"] > 1

    with pytest.raises(TaskCancelled):
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, cancelled)
