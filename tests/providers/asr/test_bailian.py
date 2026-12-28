"""Tests for the native Bailian (DashScope) Qwen-Audio ASR provider."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.media.audio import AudioChunk
from vidtrans.providers.asr.bailian import BailianAsrProvider

BASE_URL = "https://ws-123.cn-beijing.maas.aliyuncs.com"
MODEL = "qwen-audio-3.1-asr-flash"


class FakeChunker:
    """Return pre-built chunks and record how the provider invoked the chunker."""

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


def make_chunks(
    tmp_path: Path, offsets_ms: list[int], payloads: list[bytes] | None = None
) -> list[AudioChunk]:
    chunks: list[AudioChunk] = []
    for index, offset in enumerate(offsets_ms):
        path = tmp_path / f"chunk_{index:03d}.mp3"
        path.write_bytes(payloads[index] if payloads is not None else b"chunk")
        chunks.append(AudioChunk(path, offset))
    return chunks


def make_provider(
    tmp_path: Path,
    handler: Any,
    *,
    chunks: list[AudioChunk] | None = None,
    chunk_seconds: int = 900,
    ffmpeg_path: str | None = "/fake/ffmpeg",
) -> tuple[BailianAsrProvider, Path, FakeChunker]:
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"original-audio")
    built = chunks if chunks is not None else make_chunks(tmp_path, [0])
    chunker = FakeChunker(built)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BailianAsrProvider(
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


def test_transcribe_parses_sentences_and_offsets_timestamps(tmp_path: Path) -> None:
    payloads = [b"first", b"second"]
    chunks = make_chunks(tmp_path, [0, 900_000], payloads)
    requests: list[dict[str, Any]] = []
    responses = [
        {
            "output": {
                "sentence": {
                    "sentence_id": 1,
                    "begin_time": 120,
                    "end_time": 6228,
                    "text": "你好世界",
                    "words": [
                        {"begin_time": 120, "end_time": 600, "text": "你好", "punctuation": ""},
                        {"begin_time": 600, "end_time": 6228, "text": "世界", "punctuation": "。"},
                    ],
                }
            }
        },
        {
            "output": {
                "sentences": [
                    {
                        "sentence_id": 2,
                        "begin_time": 0,
                        "end_time": 1500,
                        "text": "再见",
                        "words": [{"begin_time": 0, "end_time": 1500, "text": "再见"}],
                    }
                ]
            }
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v1/services/aigc/multimodal-generation/generation"
        assert request.headers["authorization"] == "Bearer sk-test"
        assert request.headers["content-type"] == "application/json"
        assert request.headers["x-dashscope-sse"] == "disable"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=responses[len(requests) - 1])

    provider, audio, chunker = make_provider(tmp_path, handler, chunks=chunks)
    progress: list[float] = []
    segments = provider.transcribe(audio, "zh", progress.append, lambda: False)

    assert [segment.text for segment in segments] == ["你好世界", "再见"]
    assert (segments[0].start_ms, segments[0].end_ms) == (120, 6228)
    assert [(word.text, word.start_ms, word.end_ms) for word in segments[0].words] == [
        ("你好", 120, 600),
        ("世界", 600, 6228),
    ]
    assert (segments[1].start_ms, segments[1].end_ms) == (900_000, 901_500)
    assert (segments[1].words[0].start_ms, segments[1].words[0].end_ms) == (900_000, 901_500)
    assert progress == [0.5, 1.0]

    assert len(chunker.calls) == 1
    assert chunker.calls[0]["ffmpeg_path"] == "/fake/ffmpeg"
    assert chunker.calls[0]["chunk_seconds"] == 900

    assert len(requests) == 2
    first = requests[0]
    assert first["model"] == MODEL
    assert first["parameters"]["format"] == "mp3"
    content = first["input"]["messages"][0]["content"][0]
    assert content["type"] == "input_audio"
    data_uri = content["input_audio"]["data"]
    assert data_uri.startswith("data:audio/mpeg;base64,")
    assert base64.b64decode(data_uri.split(",", 1)[1]) == b"first"


def test_prefers_sentences_list_when_both_present(tmp_path: Path) -> None:
    chunks = make_chunks(tmp_path, [0])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": {
                    "sentence": {"begin_time": 0, "end_time": 10, "text": "重复"},
                    "sentences": [
                        {"begin_time": 0, "end_time": 100, "text": "第一句"},
                        {"begin_time": 100, "end_time": 200, "text": "第二句"},
                    ],
                }
            },
        )

    provider, audio, _ = make_provider(tmp_path, handler, chunks=chunks)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["第一句", "第二句"]


def test_sentence_without_end_time_derives_timing_from_words(tmp_path: Path) -> None:
    chunks = make_chunks(tmp_path, [0])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": {
                    "sentence": {
                        "begin_time": None,
                        "end_time": None,
                        "text": "词级对齐",
                        "words": [
                            {"begin_time": 50, "end_time": 250, "text": "词级"},
                            {"begin_time": 250, "end_time": 500, "text": "对齐"},
                        ],
                    }
                }
            },
        )

    provider, audio, _ = make_provider(tmp_path, handler, chunks=chunks)
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert len(segments) == 1
    assert (segments[0].start_ms, segments[0].end_ms) == (50, 500)
    assert segments[0].text == "词级对齐"


def test_text_only_response_raises_clear_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"text": "hello"}})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert "时间戳" in excinfo.value.message


def test_api_error_payload_raises_clear_error_and_redacts_key(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "InvalidApiKey", "message": "invalid key sk-test"})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    detail = excinfo.value.detail or ""
    assert "invalid key" in detail
    assert "InvalidApiKey" in detail
    assert "sk-test" not in detail


def test_http_error_raises_asr_error_with_redacted_detail(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "unauthorized sk-test"})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    detail = excinfo.value.detail or ""
    assert "401" in detail
    assert "unauthorized" in detail
    assert "sk-test" not in detail


def test_invalid_json_raises_clear_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert "解析" in excinfo.value.message


def test_empty_output_raises_clear_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {}})

    provider, audio, _ = make_provider(tmp_path, handler)
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert "识别结果" in excinfo.value.message


def test_retries_transient_http_errors(tmp_path: Path) -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(500, json={"message": "server error"})
        return httpx.Response(
            200,
            json={"output": {"sentence": {"begin_time": 0, "end_time": 100, "text": "ok"}}},
        )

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


def test_without_ffmpeg_sends_single_original_file(tmp_path: Path) -> None:
    requests: list[dict[str, Any]] = []
    raw = b"raw-audio-bytes"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"output": {"sentence": {"begin_time": 0, "end_time": 100, "text": "ok"}}},
        )

    audio = tmp_path / "audio.mp3"
    audio.write_bytes(raw)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BailianAsrProvider(
        api_key="sk-test",
        base_url=BASE_URL,
        model=MODEL,
        client=client,
        ffmpeg_path=None,
        sleep=lambda _: None,
    )
    segments = provider.transcribe(audio, None, lambda _: None, lambda: False)
    assert [segment.text for segment in segments] == ["ok"]
    data = requests[0]["input"]["messages"][0]["content"][0]["input_audio"]["data"]
    assert base64.b64decode(data.split(",", 1)[1]) == raw


def test_logs_provider_events_without_text_or_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    def fake_log_event(event: str, **kwargs: Any) -> None:
        events.append((event, kwargs))

    monkeypatch.setattr("vidtrans.logging.log_event", fake_log_event, raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": {
                    "sentence": {
                        "begin_time": 0,
                        "end_time": 100,
                        "text": "机密转写文本",
                        "words": [{"begin_time": 0, "end_time": 100, "text": "机密转写文本"}],
                    }
                }
            },
        )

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
    assert end_record["provider"] == "bailian"
