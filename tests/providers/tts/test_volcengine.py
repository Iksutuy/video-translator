"""Tests for the Volcengine streaming text-to-speech provider."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from vidtrans.domain.errors import TtsError
from vidtrans.providers.tts.volcengine import VolcengineTtsProvider

BASE_URL = "https://voice.cn-beijing.volces.com"
MODEL = "doubao-seed-tts-3.0"
VOICE = "multi_female_tuanzi_v3_uranus_bigtts"
ENDPOINT = f"{BASE_URL}/api/v3/text-to-speech/{VOICE}/streaming"


def make_provider(handler: Any, **kwargs: Any) -> VolcengineTtsProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return VolcengineTtsProvider(
        api_key="sk-test",
        base_url=BASE_URL,
        model=MODEL,
        client=client,
        sleep=lambda _: None,
        **kwargs,
    )


def jsonl(*events: dict[str, Any]) -> str:
    return "\n".join(json.dumps(event) for event in events)


def test_synthesize_collects_jsonl_audio_events() -> None:
    chunks = [b"audio-1-", b"audio-2"]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert str(request.url) == ENDPOINT
        assert request.headers["x-api-key"] == "sk-test"
        assert request.headers["content-type"] == "application/json"
        assert request.headers.get("x-request-id")
        body = json.loads(request.content)
        assert body == {
            "text": "你好",
            "model_id": MODEL,
            "output_format": {"format": "mp3"},
            "voice_settings": {"speed": 1.5},
        }
        return httpx.Response(
            200,
            text=jsonl(
                {"event": "ready", "session_id": "s-1"},
                {"event": "audio", "audio": base64.b64encode(chunks[0]).decode()},
                {"event": "audio", "audio": base64.b64encode(chunks[1]).decode()},
                {"event": "final", "is_final": True, "reason": "TTS_STREAM_FINAL_REASON_CLOSED"},
            ),
        )

    provider = make_provider(handler)
    assert provider.synthesize("你好", VOICE, 1.5, "zh") == b"audio-1-audio-2"
    assert len(requests) == 1


def test_synthesize_accepts_sse_style_data_lines() -> None:
    encoded = base64.b64encode(b"SSE-AUDIO").decode()
    body = "\n".join(
        [
            "event: ready",
            "data: " + json.dumps({"event": "ready", "session_id": "s"}),
            "",
            "event: audio",
            "data: " + json.dumps({"event": "audio", "audio": encoded}),
            "",
            "data: [DONE]",
            "",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    provider = make_provider(handler)
    assert provider.synthesize("你好", VOICE, 1.0, None) == b"SSE-AUDIO"


def test_error_event_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=jsonl(
                {
                    "event": "error",
                    "error": {
                        "type": "validation_error",
                        "code": "InvalidVoice",
                        "message": "bad voice",
                    },
                }
            ),
        )

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    detail = excinfo.value.detail or ""
    assert "bad voice" in detail
    assert "InvalidVoice" in detail


def test_final_event_with_failure_status_raises_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=jsonl({"event": "final", "status": "failed", "message": "stream aborted"}),
        )

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "stream aborted" in (excinfo.value.detail or "")


def test_no_audio_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=jsonl({"event": "ready"}, {"event": "final", "is_final": True}),
        )

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "音频" in excinfo.value.message


def test_invalid_base64_audio_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=jsonl({"event": "audio", "audio": "@@@not-base64"}))

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "解码" in excinfo.value.message


def test_http_error_with_error_event_raises_and_redacts_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "event": "error",
                "error": {"code": "InvalidApiKey", "message": "bad key sk-test"},
            },
        )

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    detail = excinfo.value.detail or ""
    assert "400" in detail
    assert "bad key" in detail
    assert "sk-test" not in detail


def test_speed_is_clamped_to_supported_range() -> None:
    speeds: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        speeds.append(body["voice_settings"]["speed"])
        return httpx.Response(
            200,
            text=jsonl({"event": "audio", "audio": base64.b64encode(b"x").decode()}),
        )

    provider = make_provider(handler)
    provider.synthesize("a", VOICE, 0.01, None)
    provider.synthesize("b", VOICE, 5.0, None)
    assert speeds == [0.5, 2.0]


def test_url_for_encodes_voice_and_accepts_api_v3_base() -> None:
    provider = make_provider(lambda request: httpx.Response(200, text=""))
    assert provider.url_for(VOICE) == ENDPOINT
    assert provider.url_for("voice id/with space") == (
        f"{BASE_URL}/api/v3/text-to-speech/voice%20id%2Fwith%20space/streaming"
    )

    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    with_v3 = VolcengineTtsProvider(
        api_key="sk-test",
        base_url=f"{BASE_URL}/api/v3",
        model=MODEL,
        client=client,
    )
    assert with_v3.url_for(VOICE) == ENDPOINT


def test_empty_text_or_voice_fails() -> None:
    provider = make_provider(lambda request: httpx.Response(200, text=""))
    with pytest.raises(TtsError):
        provider.synthesize("   ", VOICE, 1.0, None)
    with pytest.raises(TtsError):
        provider.synthesize("你好", "", 1.0, None)


def test_retries_transient_http_errors() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(500, text="busy")
        return httpx.Response(
            200,
            text=jsonl({"event": "audio", "audio": base64.b64encode(b"ok").decode()}),
        )

    provider = make_provider(handler)
    assert provider.synthesize("你好", VOICE, 1.0, None) == b"ok"
    assert calls["count"] == 2


def test_logs_provider_events_without_text_audio_or_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    def fake_log_event(event: str, **kwargs: Any) -> None:
        events.append((event, kwargs))

    monkeypatch.setattr("vidtrans.logging.log_event", fake_log_event, raising=False)
    encoded = base64.b64encode(b"SECRET-AUDIO").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=jsonl({"event": "audio", "audio": encoded}))

    provider = make_provider(handler)
    provider.synthesize("机密文本", VOICE, 1.0, None)

    names = [name for name, _ in events]
    assert "provider.tts.start" in names
    assert "provider.tts.end" in names
    blob = repr(events)
    assert "sk-test" not in blob
    assert "机密文本" not in blob
    assert encoded not in blob
    end_record = dict(events)["provider.tts.end"]
    assert end_record["bytes"] == len(b"SECRET-AUDIO")
    assert end_record["provider"] == "volcengine"
