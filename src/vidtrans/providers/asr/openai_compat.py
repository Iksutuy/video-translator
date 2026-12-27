"""OpenAI-compatible audio transcription provider (cloud-first ASR/VTT)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.domain.transcript import Segment
from vidtrans.infra.retry import call_with_retry
from vidtrans.media.audio import AudioChunk, chunk_audio
from vidtrans.providers.asr.base import segment_from_mapping


def _status_code(exc: BaseException) -> int | None:
    value = getattr(exc, "status_code", None)
    if value is None:
        response = getattr(exc, "response", None)
        value = getattr(response, "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _is_retryable(exc: BaseException) -> bool:
    code = _status_code(exc)
    if code in {408, 409, 425, 429} or (code is not None and code >= 500):
        return True
    name = type(exc).__name__.lower()
    return any(token in name for token in ("ratelimit", "timeout", "connection", "apierror"))


class OpenAiCompatibleAsrProvider:
    """Transcribe audio through a client compatible with OpenAI's API."""

    def __init__(
        self,
        client: Any,
        model: str,
        *,
        ffmpeg_path: str | None = None,
        chunk_seconds: int = 900,
        max_bytes: int = 24 * 1024 * 1024,
        chunker: Callable[..., list[AudioChunk]] = chunk_audio,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.model = model
        self.ffmpeg_path = ffmpeg_path
        self.chunk_seconds = chunk_seconds
        self.max_bytes = max_bytes
        self._chunker = chunker
        self.attempts = attempts
        self._sleep = sleep
        self.warnings: list[str] = []

    def _chunks(self, audio_path: Path, is_cancelled: Callable[[], bool]) -> list[AudioChunk]:
        if audio_path.stat().st_size <= self.max_bytes:
            return [AudioChunk(audio_path, 0)]
        if not self.ffmpeg_path:
            raise AsrError("音频超过大小限制但找不到 ffmpeg，无法切片")
        chunks_dir = audio_path.parent / f".{audio_path.stem}_chunks"
        chunks = self._chunker(
            audio_path,
            chunks_dir,
            self.ffmpeg_path,
            chunk_seconds=self.chunk_seconds,
            is_cancelled=is_cancelled,
        )
        if not chunks:
            raise AsrError("音频切片失败")
        return chunks

    def _call(self, chunk: AudioChunk, language: str | None) -> Any:
        def do_call() -> Any:
            with chunk.path.open("rb") as handle:
                kwargs: dict[str, Any] = {
                    "model": self.model,
                    "file": handle,
                    "response_format": "verbose_json",
                }
                if language:
                    kwargs["language"] = language
                return self.client.audio.transcriptions.create(**kwargs)

        return call_with_retry(
            do_call,
            attempts=self.attempts,
            base_delay=1.0,
            is_retryable=_is_retryable,
            sleep=self._sleep,
        )

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]:
        if is_cancelled():
            raise TaskCancelled("ASR 已取消")
        chunks = self._chunks(audio_path, is_cancelled)
        result: list[Segment] = []
        for index, chunk in enumerate(chunks):
            if is_cancelled():
                raise TaskCancelled("ASR 已取消")
            try:
                response = self._call(chunk, language)
            except TaskCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                raise AsrError("云 ASR 请求失败", detail=str(exc)[-1000:]) from exc
            if isinstance(response, dict):
                raw_segments = response.get("segments")
                raw_text = response.get("text")
            else:
                raw_segments = getattr(response, "segments", None)
                raw_text = getattr(response, "text", None)
            if not raw_segments:
                if raw_text:
                    raise AsrError("云 ASR 只返回文本，没有时间戳，无法生成 VTT")
                raise AsrError("云 ASR 没有返回识别结果")
            for item in raw_segments:
                segment = segment_from_mapping(item, offset_ms=chunk.offset_ms)
                if segment:
                    result.append(segment)
            on_progress((index + 1) / len(chunks))
        if not result:
            raise AsrError("云 ASR 没有返回有效分段")
        return result
