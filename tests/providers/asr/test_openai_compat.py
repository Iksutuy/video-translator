"""Cloud ASR provider tests with fake OpenAI client."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.domain.errors import AsrError
from vidtrans.media.audio import AudioChunk
from vidtrans.providers.asr.openai_compat import OpenAiCompatibleAsrProvider


class FakeTranscriptions:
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
        self.audio = type("Audio", (), {"transcriptions": FakeTranscriptions(responses)})()


def test_parses_verbose_json(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    client = FakeClient(
        [
            {
                "text": "hello",
                "segments": [
                    {"start": 0.0, "end": 1.0, "text": "hello"},
                    {"start": 1.0, "end": 2.5, "text": "world"},
                ],
            }
        ]
    )
    provider = OpenAiCompatibleAsrProvider(client, "whisper-1")
    segments = provider.transcribe(audio, "en", lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["hello", "world"]
    assert segments[1].end_ms == 2500
    assert client.audio.transcriptions.calls[0]["response_format"] == "verbose_json"
    assert client.audio.transcriptions.calls[0]["language"] == "en"


def test_no_segments_fails(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    client = FakeClient([{"text": "only text"}])
    provider = OpenAiCompatibleAsrProvider(client, "whisper-1")
    with pytest.raises(AsrError):
        provider.transcribe(audio, None, lambda _: None, lambda: False)


def test_retries_429(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")

    class RateLimit(Exception):
        status_code = 429

    client = FakeClient([RateLimit("slow down"), {"segments": [{"start": 0, "end": 1, "text": "ok"}]}])
    provider = OpenAiCompatibleAsrProvider(client, "whisper-1", sleep=lambda _: None)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert segments[0].text == "ok"
    assert len(client.audio.transcriptions.calls) == 2


def test_chunks_long_audio(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x" * 20)
    chunk_files = []
    for index in range(2):
        path = tmp_path / f"c{index}.mp3"
        path.write_bytes(b"x")
        chunk_files.append(AudioChunk(path, index * 10_000))

    def fake_chunker(*args, **kwargs):
        return chunk_files

    client = FakeClient(
        [
            {"segments": [{"start": 0, "end": 1, "text": "one"}]},
            {"segments": [{"start": 0, "end": 1, "text": "two"}]},
        ]
    )
    provider = OpenAiCompatibleAsrProvider(
        client, "whisper-1", ffmpeg_path="ffmpeg", max_bytes=10, chunker=fake_chunker
    )
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["one", "two"]
    assert segments[1].start_ms == 10_000
