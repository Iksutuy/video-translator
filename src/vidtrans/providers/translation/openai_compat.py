"""OpenAI-compatible chat-completions translator."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from vidtrans.domain.errors import TranslationError
from vidtrans.domain.transcript import Cue
from vidtrans.infra.retry import call_with_retry
from vidtrans.providers.translation.base import TranslationRequest
from vidtrans.providers.translation.prompts import (
    build_messages,
    chunk_cues,
    parse_translation_payload,
)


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


class OpenAiCompatibleTranslator:
    """Chat Completions translator with strict JSON validation and retries."""

    def __init__(
        self,
        client: Any,
        *,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        max_chars: int = 2000,
        temperature: float = 0.0,
    ) -> None:
        self.client = client
        self.attempts = attempts
        self._sleep = sleep
        self.max_chars = max_chars
        self.temperature = temperature

    def _one_call(self, messages: list[dict[str, str]], request: TranslationRequest) -> str:
        kwargs: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if request.json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        def do_call() -> Any:
            try:
                return self.client.chat.completions.create(**kwargs)
            except Exception as exc:  # noqa: BLE001
                # Some compatible endpoints reject response_format; retry without it once.
                if request.json_mode and _status_code(exc) == 400:
                    fallback = dict(kwargs)
                    fallback.pop("response_format", None)
                    return self.client.chat.completions.create(**fallback)
                raise

        response = call_with_retry(
            do_call,
            attempts=self.attempts,
            base_delay=1.0,
            is_retryable=_is_retryable,
            sleep=self._sleep,
        )
        try:
            content = response.choices[0].message.content
        except Exception:  # noqa: BLE001
            content = None
        if not content:
            raise TranslationError("翻译服务返回了空内容")
        return str(content)

    def _translate_batch(
        self,
        cues: Sequence[Cue],
        request: TranslationRequest,
        *,
        previous_source: str | None,
        previous_translation: str | None,
    ) -> list[str]:
        expected_ids = [cue.index for cue in cues]
        last_error: Exception | None = None
        retry_note: str | None = None
        for _ in range(self.attempts):
            messages = build_messages(
                cues,
                request,
                previous_source=previous_source,
                previous_translation=previous_translation,
                retry_note=retry_note,
            )
            try:
                raw = self._one_call(messages, request)
                mapping = parse_translation_payload(raw, expected_ids)
                return [mapping[cue.index] for cue in cues]
            except TranslationError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                retry_note = f"Previous output was invalid: {exc}. Return valid JSON only."
        raise TranslationError("翻译响应格式校验失败", detail=str(last_error))

    def translate(
        self,
        cues: Sequence[Cue],
        request: TranslationRequest,
        on_progress: Callable[[float], None],
    ) -> list[str]:
        batches = chunk_cues(cues, request.max_chars or self.max_chars)
        results: list[str] = []
        previous_source: str | None = None
        previous_translation: str | None = None
        for index, batch in enumerate(batches):
            texts = self._translate_batch(
                batch,
                request,
                previous_source=previous_source,
                previous_translation=previous_translation,
            )
            results.extend(texts)
            previous_source = " ".join(cue.text for cue in batch[-2:])
            previous_translation = " ".join(texts[-2:])
            on_progress((index + 1) / len(batches))
        return results
