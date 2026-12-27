"""Cloud TTS provider tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from vidtrans.domain.errors import TtsError
from vidtrans.providers.tts.openai_compat import OpenAiCompatibleTtsProvider


class FakeSpeech:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClient:
    def __init__(self, responses) -> None:
        self.audio = SimpleNamespace(speech=FakeSpeech(responses))


def test_synthesize_returns_bytes() -> None:
    client = FakeClient([SimpleNamespace(content=b"mp3")])
    provider = OpenAiCompatibleTtsProvider(client, "tts-1")
    assert provider.synthesize("hello", "alloy", 1.0, "en") == b"mp3"
    assert client.audio.speech.calls[0]["voice"] == "alloy"


def test_empty_audio_fails() -> None:
    client = FakeClient([SimpleNamespace(content=b"")])
    provider = OpenAiCompatibleTtsProvider(client, "tts-1")
    with pytest.raises(TtsError):
        provider.synthesize("hello", "alloy", 1.0, "en")


def test_retry_429() -> None:
    class RateLimit(Exception):
        status_code = 429

    client = FakeClient([RateLimit("slow"), SimpleNamespace(content=b"mp3")])
    provider = OpenAiCompatibleTtsProvider(client, "tts-1", sleep=lambda _: None)
    assert provider.synthesize("hello", "alloy", 1.0, "en") == b"mp3"
    assert len(client.audio.speech.calls) == 2


def test_empty_voice_fails() -> None:
    provider = OpenAiCompatibleTtsProvider(FakeClient([]), "tts-1")
    with pytest.raises(TtsError):
        provider.synthesize("hello", "", 1.0, "en")
