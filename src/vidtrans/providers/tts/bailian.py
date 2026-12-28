"""Native Aliyun Bailian (DashScope) Qwen-Audio TTS provider."""

from __future__ import annotations

import base64
import binascii
import math
import time
from collections.abc import Callable
from typing import Any

import httpx

from vidtrans.domain.errors import TtsError
from vidtrans.infra.retry import call_with_retry
from vidtrans.logging import redact_text

DEFAULT_SAMPLE_RATE = 24000
DEFAULT_TIMEOUT_S = 120.0
MIN_RATE = 0.5
MAX_RATE = 2.0
_ENDPOINT_PATH = "/api/v1/services/audio/tts/SpeechSynthesizer"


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
    """Clamp speech speed to DashScope's supported ``rate`` range."""

    try:
        value = float(speed)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return max(MIN_RATE, min(MAX_RATE, value))


def _http_error_detail(response: httpx.Response, api_key: str) -> str:
    """Summarise an HTTP error response without leaking credentials."""

    message = ""
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("code") or "").strip()
        elif isinstance(error, str):
            message = error.strip()
        if not message:
            message = str(data.get("message") or data.get("code") or "").strip()
    if not message:
        message = response.text.strip()[:500]
    if not message:
        message = f"HTTP {response.status_code}"
    safe = redact_text(message, (api_key,))
    return f"HTTP {response.status_code}: {safe[:500]}"


def _api_error_text(data: dict[str, Any]) -> str:
    """Extract a human-readable error message from a DashScope JSON body."""

    parts: list[str] = []
    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or "").strip()
        code = str(error.get("code") or "").strip()
        parts.extend(part for part in (message, code) if part)
    elif isinstance(error, str) and error.strip():
        parts.append(error.strip())
    if not parts:
        message = str(data.get("message") or "").strip()
        code_value = data.get("code")
        code = "" if code_value in (None, "") else str(code_value).strip()
        if message:
            parts.append(message)
        if code and code.lower() not in {"0", "200", "ok", "success"}:
            parts.append(code)
    return " ".join(parts)


def _decode_audio_data(value: str) -> bytes:
    """Decode raw base64 or a ``data:`` URI into audio bytes."""

    payload = value.strip()
    if payload.startswith("data:"):
        _, _, payload = payload.partition(",")
        payload = payload.strip()
    if not payload:
        raise TtsError("百炼 TTS 返回空音频")
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise TtsError("百炼 TTS 返回的音频数据无法解码") from exc


class BailianTtsProvider:
    """Synthesize speech via Bailian's native non-streaming ``SpeechSynthesizer``.

    The endpoint is workspace-scoped, so ``base_url`` must already be resolved
    by the provider factory. The response carries either a downloadable audio
    URL or inline base64 ``data``; both are returned as raw bytes.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        response_format: str = "mp3",
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        client: httpx.Client | None = None,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.response_format = response_format or "mp3"
        self.sample_rate = sample_rate
        self.url = f"{self.base_url}{_ENDPOINT_PATH}"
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

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        """POST one synthesis request with retries for transient failures."""

        client = self._http_client()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        def do_call() -> httpx.Response:
            response = client.post(self.url, headers=headers, json=payload)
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
            raise TtsError("百炼 TTS 请求失败", detail=detail) from exc
        except httpx.HTTPError as exc:
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            raise TtsError("百炼 TTS 请求失败", detail=detail) from exc

    def _download(self, url: str) -> bytes:
        """Download synthesized audio from the URL returned by Bailian."""

        client = self._http_client()
        scheme = httpx.URL(url).scheme.lower()
        if scheme not in {"http", "https"}:
            raise TtsError("百炼 TTS 返回了不支持的音频地址")

        def do_call() -> httpx.Response:
            response = client.get(url, follow_redirects=True)
            response.raise_for_status()
            if "text/html" in response.headers.get("content-type", "").lower():
                raise TtsError("百炼 TTS 音频下载返回了网页而不是音频")
            return response

        try:
            response = call_with_retry(
                do_call,
                attempts=self.attempts,
                base_delay=1.0,
                is_retryable=_is_retryable,
                sleep=self._sleep,
            )
        except httpx.HTTPStatusError as exc:
            detail = _http_error_detail(exc.response, self.api_key)
            raise TtsError("百炼 TTS 音频下载失败", detail=detail) from exc
        except httpx.HTTPError as exc:
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            raise TtsError("百炼 TTS 音频下载失败", detail=detail) from exc
        if not response.content:
            raise TtsError("百炼 TTS 返回空音频")
        return response.content

    def _extract_audio(self, audio: Any) -> bytes:
        """Resolve ``output.audio`` (inline base64 or URL) into raw audio bytes."""

        if isinstance(audio, str):
            value = audio.strip()
            if value.startswith("data:"):
                return _decode_audio_data(value)
            if value.startswith(("http://", "https://")):
                return self._download(value)
            if value:
                return _decode_audio_data(value)
            raise TtsError("百炼 TTS 响应缺少音频数据")
        if not isinstance(audio, dict):
            raise TtsError("百炼 TTS 响应缺少音频数据")
        data = str(audio.get("data") or "").strip()
        url = str(audio.get("url") or "").strip()
        if data:
            return _decode_audio_data(data)
        if url:
            if url.startswith("data:"):
                return _decode_audio_data(url)
            if not url.startswith(("http://", "https://")):
                raise TtsError("百炼 TTS 返回的音频链接无效")
            return self._download(url)
        raise TtsError("百炼 TTS 响应缺少音频数据")

    def _emit_error(self, exc: TtsError) -> None:
        """Log a failed synthesis attempt with metadata only."""

        _emit_event(
            "provider.tts.error",
            level="error",
            message=exc.message,
            error_type=type(exc).__name__,
            provider="bailian",
            protocol="bailian_tts",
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
            provider="bailian",
            protocol="bailian_tts",
            model=self.model,
            text_length=len(text),
        )
        try:
            payload = {
                "model": self.model,
                "input": {
                    "text": text,
                    "voice": voice,
                    "format": self.response_format,
                    "sample_rate": self.sample_rate,
                    "rate": _clamp_rate(speed),
                },
            }
            response = self._post(payload)
            try:
                data = response.json()
            except ValueError as exc:
                raise TtsError("百炼 TTS 返回格式无法解析", detail=redact_text(response.text, (self.api_key,))[:500]) from exc
            if not isinstance(data, dict):
                raise TtsError("百炼 TTS 返回格式无法解析")
            output = data.get("output")
            audio = output.get("audio") if isinstance(output, dict) else None
            if audio is None:
                message = _api_error_text(data)
                if message:
                    detail = redact_text(message, (self.api_key,))[:500]
                    raise TtsError("百炼 TTS 请求失败", detail=detail)
                raise TtsError("百炼 TTS 响应缺少音频数据")
            audio_bytes = self._extract_audio(audio)
            if not audio_bytes:
                raise TtsError("百炼 TTS 返回空音频")
            _emit_event(
                "provider.tts.end",
                provider="bailian",
                protocol="bailian_tts",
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
            error = TtsError("百炼 TTS 请求失败", detail=detail)
            self._emit_error(error)
            raise error from exc
