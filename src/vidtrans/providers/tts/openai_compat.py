"""OpenAI-compatible text-to-speech provider."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from vidtrans.domain.errors import TtsError
from vidtrans.infra.retry import call_with_retry


def _status_code(exc: BaseException) -> int | None:
    value = getattr(exc, "status_code", None)
    if value is None:
        value = getattr(getattr(exc, "response", None), "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _is_retryable(exc: BaseException) -> bool:
    code = _status_code(exc)
    if code in {408, 409, 425, 429} or (code is not None and code >= 500):
        return True
    name = type(exc).__name__.lower()
    return any(token in name for token in ("ratelimit", "timeout", "connection"))


def _response_bytes(response: Any) -> bytes:
    if isinstance(response, bytes):
        return response
    content = getattr(response, "content", None)
    if isinstance(content, bytes):
        return content
    read = getattr(response, "read", None)
    if callable(read):
        value = read()
        if isinstance(value, bytes):
            return value
    if isinstance(response, bytearray):
        return bytes(response)
    return b""


class OpenAiCompatibleTtsProvider:
    """Call ``client.audio.speech.create`` and return raw audio bytes."""

    def __init__(
        self,
        client: Any,
        model: str,
        *,
        response_format: str = "mp3",
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.model = model
        self.response_format = response_format
        self.attempts = attempts
        self._sleep = sleep
        self.warnings: list[str] = []

    def synthesize(self, text: str, voice: str, speed: float, language: str | None) -> bytes:
        if not text.strip():
            raise TtsError("TTS 文本为空")
        if not voice:
            raise TtsError("未配置 TTS 音色")

        def do_call() -> Any:
            return self.client.audio.speech.create(
                model=self.model,
                voice=voice,
                input=text,
                speed=speed,
                response_format=self.response_format,
            )

        try:
            response = call_with_retry(
                do_call,
                attempts=self.attempts,
                base_delay=1.0,
                is_retryable=_is_retryable,
                sleep=self._sleep,
            )
        except Exception as exc:  # noqa: BLE001
            raise TtsError("云 TTS 请求失败", detail=str(exc)[-1000:]) from exc
        audio = _response_bytes(response)
        if not audio:
            raise TtsError("云 TTS 返回空音频")
        return audio
