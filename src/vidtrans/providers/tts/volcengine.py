"""Volcengine streaming text-to-speech provider."""

from __future__ import annotations

import base64
import binascii
import json
import math
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from vidtrans.domain.errors import TtsError
from vidtrans.infra.retry import call_with_retry
from vidtrans.logging import redact_text

DEFAULT_TIMEOUT_S = 120.0
MIN_RATE = 0.5
MAX_RATE = 2.0
_STREAM_PATH = "/text-to-speech/{voice_id}/streaming"


def _emit_event(event: str, *, level: str = "info", message: str = "", **fields: Any) -> None:
    """Best-effort structured log event; no-op when the logging helper is absent."""

    try:
        from vidtrans.logging import log_event
    except ImportError:
        return
    try:
        log_event(event, level=level, message=message, **fields)
    except Exception:  # noqa: BLE001 - logging must never break synthesis
        return


def _status_code(exc: BaseException) -> int | None:
    """Read an HTTP status code from an exception or its response, if present."""

    value = getattr(exc, "status_code", None)
    if value is None:
        value = getattr(getattr(exc, "response", None), "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _is_retryable(exc: BaseException) -> bool:
    """Return whether a failed request is worth retrying."""

    code = _status_code(exc)
    if code in {408, 409, 425, 429} or (code is not None and code >= 500):
        return True
    return isinstance(exc, httpx.TransportError)


def _clamp_rate(speed: float) -> float:
    """Clamp speech speed to the TTS ``voice_settings.speed`` range."""

    try:
        value = float(speed)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return max(MIN_RATE, min(MAX_RATE, value))


def _stream_url(base_url: str, voice: str) -> str:
    """Build the streaming TTS URL for one voice id."""

    base = base_url.rstrip("/")
    prefix = base if base.endswith("/api/v3") else f"{base}/api/v3"
    voice_path = quote(voice, safe="")
    return f"{prefix}{_STREAM_PATH.format(voice_id=voice_path)}"


def _error_from_event(event: dict[str, Any]) -> str:
    """Build a readable message from an error/final event payload."""

    error = event.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or "").strip()
        code = str(error.get("code") or error.get("type") or "").strip()
        parts = [part for part in (message, code) if part]
        return " ".join(parts) if parts else "未知错误"
    if isinstance(error, str) and error.strip():
        return error.strip()
    message = str(event.get("message") or "").strip()
    code = str(event.get("code") or "").strip()
    parts = [part for part in (message, code) if part]
    return " ".join(parts) if parts else "未知错误"


def _http_error_detail(response: httpx.Response, api_key: str) -> str:
    """Summarise an HTTP error body (often a JSON error event) with secrets redacted."""

    message = ""
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        message = _error_from_event(data)
        if message == "未知错误":
            message = str(data.get("message") or "").strip()
    if not message:
        message = response.text.strip()[:500]
    if not message:
        message = f"HTTP {response.status_code}"
    safe = redact_text(message, (api_key,))
    return f"HTTP {response.status_code}: {safe[:500]}"


class VolcengineTtsProvider:
    """Synthesize speech via Volcengine's streaming text-to-speech endpoint.

    The endpoint returns JSONL/SSE-style events; ``audio`` events carry base64
    MP3 chunks which are decoded and concatenated. ``final`` and ``error``
    events are inspected before returning bytes.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        response_format: str = "mp3",
        client: httpx.Client | None = None,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.response_format = response_format or "mp3"
        self.attempts = attempts
        self._sleep = sleep
        self._timeout = timeout
        self._client = client
        self._owns_client = client is None
        self.warnings: list[str] = []

    def close(self) -> None:
        """Close the HTTP client when this provider owns it."""

        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def _http_client(self) -> httpx.Client:
        """Return the injected client or lazily create an owned one."""

        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
            self._owns_client = True
        return self._client

    def url_for(self, voice: str) -> str:
        """Return the streaming endpoint URL for ``voice``."""

        return _stream_url(self.base_url, voice)

    def _post(self, voice: str, payload: dict[str, Any]) -> httpx.Response:
        """POST one synthesis request with retries for transient failures."""

        client = self._http_client()
        headers = {
            "X-Api-Key": self.api_key,
            "Content-Type": "application/json",
            "X-Request-Id": uuid.uuid4().hex,
        }
        url = self.url_for(voice)

        def do_call() -> httpx.Response:
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response

        try:
            return call_with_retry(
                do_call,
                attempts=self.attempts,
                base_delay=1.0,
                is_retryable=_is_retryable,
                sleep=self._sleep,
            )
        except httpx.HTTPStatusError as exc:
            detail = _http_error_detail(exc.response, self.api_key)
            raise TtsError("火山 TTS 请求失败", detail=detail) from exc
        except httpx.HTTPError as exc:
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            raise TtsError("火山 TTS 请求失败", detail=detail) from exc

    def _handle_event(self, event: dict[str, Any], audio_chunks: list[bytes]) -> None:
        """Validate one streamed event and append any decoded audio bytes."""

        event_name = str(event.get("event") or event.get("type") or "").strip().lower()
        if event.get("error") or event_name in {"error", "failed", "failure"}:
            raise TtsError("火山 TTS 返回错误", detail=redact_text(_error_from_event(event), (self.api_key,)))
        if event_name == "final":
            status = str(event.get("status") or "").strip().lower()
            if status in {"error", "failed", "failure", "cancelled", "canceled"}:
                raise TtsError("火山 TTS 返回错误", detail=redact_text(_error_from_event(event), (self.api_key,)))
        audio = event.get("audio")
        if isinstance(audio, str) and audio.strip():
            try:
                decoded = base64.b64decode(audio.strip(), validate=True)
            except (binascii.Error, ValueError) as exc:
                raise TtsError("火山 TTS 返回的音频数据无法解码") from exc
            if decoded:
                audio_chunks.append(decoded)

    def _parse_stream(self, body: str) -> bytes:
        """Parse JSONL/SSE-style events and concatenate their audio chunks."""

        audio_chunks: list[bytes] = []
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("event:"):
                continue
            if line.startswith("data:"):
                line = line[5:].strip()
                if not line or line == "[DONE]":
                    continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                self._handle_event(event, audio_chunks)
        if not audio_chunks:
            raise TtsError("火山 TTS 未返回音频数据")
        return b"".join(audio_chunks)

    def _emit_error(self, exc: TtsError) -> None:
        """Log a failed synthesis attempt with metadata only."""

        _emit_event(
            "provider.tts.error",
            level="error",
            message=exc.message,
            error_type=type(exc).__name__,
            provider="volcengine",
            protocol="volcengine_tts",
            model=self.model,
        )

    def synthesize(self, text: str, voice: str, speed: float, language: str | None) -> bytes:
        """Synthesize ``text`` with the requested voice and return MP3 bytes."""

        if not text.strip():
            raise TtsError("TTS 文本为空")
        if not voice:
            raise TtsError("未配置 TTS 音色")
        started = time.monotonic()
        _emit_event(
            "provider.tts.start",
            provider="volcengine",
            protocol="volcengine_tts",
            model=self.model,
            text_length=len(text),
        )
        try:
            payload = {
                "text": text,
                "model_id": self.model,
                "output_format": {"format": self.response_format},
                "voice_settings": {"speed": _clamp_rate(speed)},
            }
            response = self._post(voice, payload)
            audio_bytes = self._parse_stream(response.text)
            _emit_event(
                "provider.tts.end",
                provider="volcengine",
                protocol="volcengine_tts",
                model=self.model,
                duration_ms=int((time.monotonic() - started) * 1000),
                bytes=len(audio_bytes),
            )
            return audio_bytes
        except TtsError as exc:
            self._emit_error(exc)
            raise
        except Exception as exc:  # noqa: BLE001 - wrap unexpected failures clearly
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            error = TtsError("火山 TTS 请求失败", detail=detail)
            self._emit_error(error)
            raise error from exc
