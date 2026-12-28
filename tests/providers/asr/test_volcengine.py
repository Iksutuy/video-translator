"""Tests for the Volcengine Ark Responses ASR provider."""

from __future__ import annotations

import base64
import json
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.media.audio import AudioChunk
from vidtrans.providers.asr.volcengine import VolcengineAsrProvider

BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
MODEL = "doubao-seed-2-1-lite-260915"
PROMPT = "请识别这段音频的内容，只输出转写文本。"


class FakeChunker:
    """Return pre-built chunks and record the chunker invocation arguments."""

    def __init__(self, chunks: list[AudioChunk]) -> None:
        self.chunks = chunks
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        input_path: Path,
        output_dir: Path,
        ffmpeg_path: str,
        *,
        chunk_seconds: int = 600,
        runner: Any = None,
        is_cancelled: Any = None,
    ) -> list[AudioChunk]:
        self.calls.append(
            {
                "input_path": input_path,
                "output_dir": output_dir,
                "ffmpeg_path": ffmpeg_path,
                "chunk_seconds": chunk_seconds,
            }
        )
        return list(self.chunks)


def mp3_frames(count: int, *, bitrate_kbps: int = 24) -> bytes:
    """Build synthetic MPEG2 Layer III 16 kHz frames (576 samples = 36 ms each)."""

    frame_length = 72 * bitrate_kbps * 1000 // 16000
    header = bytes([0xFF, 0xF3, 0x38, 0x00])
    return (header + b"\x00" * (frame_length - 4)) * count


def make_chunks(
    tmp_path: Path,
    offsets_ms: list[int],
    payloads: list[bytes],
    *,
    suffix: str = ".mp3",
) -> list[AudioChunk]:
    chunks: list[AudioChunk] = []
    for index, offset in enumerate(offsets_ms):
        path = tmp_path / f"chunk_{index:03d}{suffix}"
        path.write_bytes(payloads[index])
        chunks.append(AudioChunk(path, offset))
    return chunks


def make_provider(
    tmp_path: Path,
    handler: Any,
    *,
    chunks: list[AudioChunk] | None = None,
    chunk_seconds: int = 36,
    ffmpeg_path: str | None = "/fake/ffmpeg",
) -> tuple[VolcengineAsrProvider, Path, FakeChunker]:
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"original-audio")
    built = chunks if chunks is not None else make_chunks(tmp_path, [0], [mp3_frames(1)])
    chunker = FakeChunker(built)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = VolcengineAsrProvider(
        api_key="sk-test",
        base_url=BASE_URL,
        model=MODEL,
        client=client,
        ffmpeg_path=ffmpeg_path,
        chunk_seconds=chunk_seconds,
        chunker=chunker,
        sleep=lambda _: None,
    )
    return provider, audio, chunker


def test_transcribe_splits_chunks_and_approximates_timestamps(tmp_path: Path) -> None:
    chunks = make_chunks(
        tmp_path,
        [0, 36_000],
        [mp3_frames(2), mp3_frames(1)],
    )
    requests: list[dict[str, Any]] = []
    responses = [
        {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "第一段"}],
                }
            ],
            "output_text": "第一段",
        },
        {"output_text": "第二段"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v3/responses"
        assert request.headers["authorization"] == "Bearer sk-test"
        assert request.headers["content-type"] == "application/json"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=responses[len(requests) - 1])

    provider, audio, chunker = make_provider(tmp_path, handler, chunks=chunks)
    progress: list[float] = []
    segments = provider.transcribe(audio, "zh", progress.append, lambda: False)

    assert [segment.text for segment in segments] == ["第一段", "第二段"]
    # First chunk ends where the next chunk starts; the last chunk uses its
    # estimated MP3 duration (one 36 ms frame).
    assert (segments[0].start_ms, segments[0].end_ms) == (0, 36_000)
    assert (segments[1].start_ms, segments[1].end_ms) == (36_000, 36_036)
    assert progress == [0.5, 1.0]
    assert any("近似" in warning and "时间戳" in warning for warning in provider.warnings)

    assert len(chunker.calls) == 1
    assert chunker.calls[0]["chunk_seconds"] == 36
    assert len(requests) == 2
    first = requests[0]
    assert first["model"] == MODEL
    assert first["input"][0]["role"] == "user"
    content = first["input"][0]["content"]
    assert content[0]["type"] == "input_audio"
    data_uri = content[0]["audio_url"]
    assert data_uri.startswith("data:audio/mpeg;base64,")
    assert base64.b64decode(data_uri.split(",", 1)[1]) == mp3_frames(2)
    assert content[1] == {"type": "input_text", "text": PROMPT}


def test_skips_empty_chunk_text(tmp_path: Path) -> None:
    chunks = make_chunks(tmp_path, [0, 36_000], [mp3_frames(1), mp3_frames(1)])
    responses = [
        {"output": [{"content": [{"type": "output_text", "text": "   "}]}]},
        {"output_text": "有内容"},
    ]
    count = {"value": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        response = responses[count["value"]]
        count["value"] += 1
        return httpx.Response(200, json=response)

    provider, audio, _ = make_provider(tmp_path, handler, chunks=chunks)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert len(segments) == 1
    assert segments[0].text == "有内容"
    assert segments[0].start_ms == 36_000


def test_all_empty_text_raises_clear_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": [{"content": []}], "output_text": ""})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert "识别结果" in excinfo.value.message


def test_ignores_non_output_text_content_blocks(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": [
                    {
                        "content": [
                            {"type": "reasoning_text", "text": "不要输出"},
                            {"type": "output_text", "text": "只要这个"},
                        ]
                    }
                ]
            },
        )

    provider, audio, _ = make_provider(tmp_path, handler)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["只要这个"]


def test_unknown_chunk_duration_falls_back_to_chunk_seconds(tmp_path: Path) -> None:
    chunks = make_chunks(tmp_path, [0, 60_000], [b"x", b"not-mp3"])
    count = {"value": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        count["value"] += 1
        return httpx.Response(200, json={"output_text": f"段{count['value']}"})

    provider, audio, _ = make_provider(tmp_path, handler, chunks=chunks, chunk_seconds=60)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert (segments[0].start_ms, segments[0].end_ms) == (0, 60_000)
    assert (segments[1].start_ms, segments[1].end_ms) == (60_000, 120_000)


def test_wav_chunk_duration_estimated_from_header(tmp_path: Path) -> None:
    wav_path = tmp_path / "chunk_000.wav"
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 8000)  # 0.5 s
    chunks = [AudioChunk(wav_path, 0)]
    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"output_text": "wav 文本"})

    provider, audio, _ = make_provider(tmp_path, handler, chunks=chunks, chunk_seconds=900)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert (segments[0].start_ms, segments[0].end_ms) == (0, 500)
    data_uri = requests[0]["input"][0]["content"][0]["audio_url"]
    assert data_uri.startswith("data:audio/wav;base64,")


def test_api_error_payload_raises_clear_error_and_redacts_key(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": {
                    "message": "invalid key sk-test",
                    "code": "AuthenticationError",
                    "type": "invalid_request_error",
                }
            },
        )

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    detail = excinfo.value.detail or ""
    assert "invalid key" in detail
    assert "sk-test" not in detail


def test_http_error_raises_asr_error_with_redacted_detail(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "unauthorized sk-test"}})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    detail = excinfo.value.detail or ""
    assert "401" in detail
    assert "unauthorized" in detail
    assert "sk-test" not in detail


def test_retries_transient_http_errors(tmp_path: Path) -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, json={"message": "busy"})
        return httpx.Response(200, json={"output_text": "ok"})

    provider, audio, _ = make_provider(tmp_path, handler)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["ok"]
    assert calls["count"] == 2


def test_cancelled_before_start_raises_task_cancelled(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not be called")

    provider, audio, chunker = make_provider(tmp_path, handler)
    with pytest.raises(TaskCancelled):
        provider.transcribe(audio, None, lambda _: None, lambda: True)
    assert chunker.calls == []


def test_logs_provider_events_without_text_or_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    def fake_log_event(event: str, **kwargs: Any) -> None:
        events.append((event, kwargs))

    monkeypatch.setattr("vidtrans.logging.log_event", fake_log_event, raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output_text": "机密转写文本"})

    provider, audio, _ = make_provider(tmp_path, handler)
    provider.transcribe(audio, None, lambda _: None, lambda: False)

    names = [name for name, _ in events]
    assert "provider.asr.start" in names
    assert "provider.asr.end" in names
    blob = repr(events)
    assert "sk-test" not in blob
    assert "机密转写文本" not in blob
    assert "base64" not in blob
    end_record = dict(events)["provider.asr.end"]
    assert end_record["segment_count"] == 1
    assert end_record["provider"] == "volcengine"
    assert end_record["chunk_count"] == 1
