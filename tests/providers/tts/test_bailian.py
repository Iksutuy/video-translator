"""Tests for the native Bailian (DashScope) Qwen-Audio TTS provider."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from vidtrans.domain.errors import TtsError
from vidtrans.providers.tts.bailian import BailianTtsProvider

BASE_URL = "https://ws-123.cn-beijing.maas.aliyuncs.com"
MODEL = "qwen-audio-3.1-tts-flash"
VOICE = "longanhuan_v3.1"
ENDPOINT = f"{BASE_URL}/api/v1/services/audio/tts/SpeechSynthesizer"


def make_provider(handler: Any, **kwargs: Any) -> BailianTtsProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return BailianTtsProvider(
        api_key="sk-test",
        base_url=BASE_URL,
        model=MODEL,
        client=client,
        sleep=lambda _: None,
        **kwargs,
    )


def test_synthesize_downloads_audio_url_and_clamps_speed() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST":
            assert str(request.url) == ENDPOINT
            assert request.headers["authorization"] == "Bearer sk-test"
            assert request.headers["content-type"] == "application/json"
            return httpx.Response(
                200,
                json={
                    "output": {
                        "audio": {"data": "", "url": "https://audio.example.com/out.mp3"},
                        "finish_reason": "stop",
                    }
                },
            )
        assert request.method == "GET"
        assert str(request.url) == "https://audio.example.com/out.mp3"
        return httpx.Response(200, content=b"MP3BYTES")

    provider = make_provider(handler)
    audio = provider.synthesize("你好", VOICE, 3.0, "zh")

    assert audio == b"MP3BYTES"
    assert [request.method for request in requests] == ["POST", "GET"]
    body = json.loads(requests[0].content)
    assert body == {
        "model": MODEL,
        "input": {
            "text": "你好",
            "voice": VOICE,
            "format": "mp3",
            "sample_rate": 24000,
            "rate": 2.0,
        },
    }


def test_synthesize_accepts_base64_audio_data() -> None:
    encoded = base64.b64encode(b"AUDIO-BYTES").decode("ascii")
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(200, json={"output": {"audio": {"data": encoded, "url": ""}}})

    provider = make_provider(handler)
    assert provider.synthesize("你好", VOICE, 1.0, None) == b"AUDIO-BYTES"
    assert calls["count"] == 1


def test_synthesize_accepts_data_uri_audio_data() -> None:
    encoded = base64.b64encode(b"DATA-URI").decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"output": {"audio": {"data": f"data:audio/mpeg;base64,{encoded}"}}},
        )

    provider = make_provider(handler)
    assert provider.synthesize("你好", VOICE, 1.0, None) == b"DATA-URI"


def test_rate_is_clamped_to_supported_range() -> None:
    rates: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        rates.append(body["input"]["rate"])
        return httpx.Response(
            200,
            json={"output": {"audio": {"data": base64.b64encode(b"x").decode()}}},
        )

    provider = make_provider(handler)
    provider.synthesize("a", VOICE, 0.1, None)
    provider.synthesize("b", VOICE, 9.0, None)
    assert rates == [0.5, 2.0]


def test_missing_audio_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"finish_reason": "stop"}})

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "音频" in excinfo.value.message


def test_invalid_base64_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"audio": {"data": "!!!not-base64!!!"}}})

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "解码" in excinfo.value.message


def test_invalid_audio_url_scheme_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"audio": {"url": "file:///etc/passwd"}}})

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "链接" in excinfo.value.message


def test_http_error_raises_tts_error_and_redacts_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "bad key sk-test"})

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    detail = excinfo.value.detail or ""
    assert "401" in detail
    assert "bad key" in detail
    assert "sk-test" not in detail


def test_api_error_payload_raises_tts_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": "InvalidParameter", "message": "voice not found"})

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "voice not found" in (excinfo.value.detail or "")


def test_audio_download_failure_raises_clear_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"output": {"audio": {"url": "https://audio.example.com/out.mp3"}}},
            )
        return httpx.Response(404, text="missing")

    provider = make_provider(handler)
    with pytest.raises(TtsError) as excinfo:
        provider.synthesize("你好", VOICE, 1.0, None)
    assert "下载" in excinfo.value.message


def test_empty_text_or_voice_fails() -> None:
    provider = make_provider(lambda request: httpx.Response(200, json={}))
    with pytest.raises(TtsError):
        provider.synthesize("   ", VOICE, 1.0, None)
    with pytest.raises(TtsError):
        provider.synthesize("你好", "", 1.0, None)


def test_retries_transient_http_errors() -> None:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429, json={"message": "slow down"})
        return httpx.Response(
            200, json={"output": {"audio": {"data": base64.b64encode(b"ok").decode()}}}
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
    encoded = base64.b64encode(b"SECRET-AUDIO").decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"output": {"audio": {"data": encoded}}})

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
    assert end_record["provider"] == "bailian"
