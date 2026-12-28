"""Native Aliyun Bailian (DashScope) Qwen-Audio speech-to-text provider."""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.domain.transcript import Segment, Word
from vidtrans.infra.retry import call_with_retry
from vidtrans.logging import redact_text
from vidtrans.media.audio import AudioChunk, chunk_audio

DEFAULT_CHUNK_SECONDS = 900
MAX_AUDIO_BYTES = 24 * 1024 * 1024
DEFAULT_TIMEOUT_S = 120.0
_ENDPOINT_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
_AUDIO_FORMATS: dict[str, tuple[str, str]] = {
    ".aac": ("aac", "audio/aac"),
    ".amr": ("amr", "audio/amr"),
    ".flac": ("flac", "audio/flac"),
    ".m4a": ("m4a", "audio/mp4"),
    ".mp3": ("mp3", "audio/mpeg"),
    ".mp4": ("mp4", "audio/mp4"),
    ".mpeg": ("mpeg", "audio/mpeg"),
    ".ogg": ("ogg", "audio/ogg"),
    ".opus": ("opus", "audio/opus"),
    ".wav": ("wav", "audio/wav"),
    ".webm": ("webm", "audio/webm"),
}


def _emit_event(event: str, *, level: str = "info", message: str = "", **fields: Any) -> None:
    """Best-effort structured log event; no-op when the logging helper is absent."""

    try:
        from vidtrans.logging import log_event
    except ImportError:
        return
    try:
        log_event(event, level=level, message=message, **fields)
    except Exception:  # noqa: BLE001 - logging must never break transcription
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


def _audio_format(path: Path) -> tuple[str, str]:
    """Return the Bailian ``format`` value and MIME type for an audio file."""

    return _AUDIO_FORMATS.get(path.suffix.lower(), ("mp3", "audio/mpeg"))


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


def _to_ms(value: Any) -> int | None:
    """Convert a millisecond timestamp from the API payload to ``int``."""

    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _word_from_mapping(item: Any, offset_ms: int) -> Word | None:
    """Build a :class:`Word` from one Bailian word entry, offsetting its times."""

    if not isinstance(item, dict):
        return None
    text = str(item.get("text") or item.get("word") or "").strip()
    start = _to_ms(item.get("begin_time", item.get("start")))
    end = _to_ms(item.get("end_time", item.get("end")))
    if not text or start is None or end is None or end < start:
        return None
    abs_start = max(0, start + offset_ms)
    abs_end = max(abs_start, end + offset_ms)
    return Word(text, abs_start, abs_end)


def _segment_from_sentence(item: dict[str, Any], offset_ms: int) -> Segment | None:
    """Build a :class:`Segment` from one Bailian sentence entry."""

    raw_words = item.get("words")
    if not isinstance(raw_words, list):
        raw_words = []
    words = [
        word
        for raw_word in raw_words
        if (word := _word_from_mapping(raw_word, offset_ms)) is not None
    ]
    text = str(item.get("text") or "").strip()
    if not text and words:
        text = "".join(word.text for word in words).strip()
    if not text:
        return None
    begin = _to_ms(item.get("begin_time", item.get("start")))
    end = _to_ms(item.get("end_time", item.get("end")))
    if begin is None and words:
        begin = words[0].start_ms - offset_ms
    if end is None and words:
        end = words[-1].end_ms - offset_ms
    if begin is None or end is None or end < begin:
        return None
    start_ms = max(0, begin + offset_ms)
    end_ms = max(start_ms, end + offset_ms)
    return Segment(start_ms, end_ms, text, tuple(words))


def _segments_from_output(output: dict[str, Any], offset_ms: int) -> list[Segment]:
    """Parse ``output.sentence`` / ``output.sentences`` into offset segments."""

    raw_sentences = output.get("sentences")
    sentences: list[Any] = []
    if isinstance(raw_sentences, list) and raw_sentences:
        sentences = raw_sentences
    else:
        raw_sentence = output.get("sentence")
        if isinstance(raw_sentence, dict):
            sentences = [raw_sentence]
        elif isinstance(raw_sentence, list):
            sentences = raw_sentence
    segments: list[Segment] = []
    for item in sentences:
        if isinstance(item, dict):
            segment = _segment_from_sentence(item, offset_ms)
            if segment is not None:
                segments.append(segment)
    return segments


class BailianAsrProvider:
    """Transcribe audio through Bailian's native Qwen-Audio ASR endpoint.

    The endpoint is workspace-scoped, so ``base_url`` must already be resolved
    by the provider factory (for example
    ``https://{workspace_id}.cn-beijing.maas.aliyuncs.com``). Audio is split by
    the shared ffmpeg chunker; the API's millisecond sentence/word timings are
    offset by each chunk's start. ``api_key`` is only ever sent in the
    ``Authorization`` header and is redacted from error details.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        client: httpx.Client | None = None,
        ffmpeg_path: str | None = None,
        chunk_seconds: int = DEFAULT_CHUNK_SECONDS,
        max_bytes: int = MAX_AUDIO_BYTES,
        chunker: Callable[..., list[AudioChunk]] = chunk_audio,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.url = f"{self.base_url}{_ENDPOINT_PATH}"
        self.ffmpeg_path = ffmpeg_path
        self.chunk_seconds = chunk_seconds
        self.max_bytes = max_bytes
        self._chunker = chunker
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

    def _chunks(self, audio_path: Path, is_cancelled: Callable[[], bool]) -> list[AudioChunk]:
        """Return audio chunks, always slicing through ffmpeg when available."""

        if not self.ffmpeg_path:
            if audio_path.stat().st_size > self.max_bytes:
                raise AsrError("音频超过大小限制但找不到 ffmpeg，无法切片")
            return [AudioChunk(audio_path, 0)]
        chunks_dir = audio_path.parent / f".{audio_path.stem}_bailian_chunks"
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

    def _audio_payload(self, path: Path) -> tuple[str, str]:
        """Read an audio chunk and return its base64 data URI plus format name."""

        audio_format, mime = _audio_format(path)
        try:
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError as exc:
            raise AsrError("读取音频分片失败", detail=str(exc)[-500:]) from exc
        return f"data:{mime};base64,{encoded}", audio_format

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        """POST one JSON payload with retries for transient failures."""

        client = self._http_client()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "X-DashScope-SSE": "disable",
        }

        def do_call() -> httpx.Response:
            response = client.post(self.url, headers=headers, json=payload)
            response.raise_for_status()
            return response

        return call_with_retry(
            do_call,
            attempts=self.attempts,
            base_delay=1.0,
            is_retryable=_is_retryable,
            sleep=self._sleep,
        )

    def _transcribe_chunk(self, chunk: AudioChunk) -> list[Segment]:
        """Send one chunk to Bailian and parse its offset segments."""

        data_uri, audio_format = self._audio_payload(chunk.path)
        payload = {
            "model": self.model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "input_audio", "input_audio": {"data": data_uri}}],
                    }
                ]
            },
            "parameters": {"format": audio_format},
        }
        try:
            response = self._post(payload)
        except httpx.HTTPStatusError as exc:
            detail = _http_error_detail(exc.response, self.api_key)
            raise AsrError("百炼 ASR 请求失败", detail=detail) from exc
        except httpx.HTTPError as exc:
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            raise AsrError("百炼 ASR 请求失败", detail=detail) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise AsrError("百炼 ASR 返回格式无法解析", detail=redact_text(response.text, (self.api_key,))[:500]) from exc
        if not isinstance(data, dict):
            raise AsrError("百炼 ASR 返回格式无法解析")
        output = data.get("output")
        if not isinstance(output, dict):
            message = _api_error_text(data)
            if message:
                detail = redact_text(message, (self.api_key,))[:500]
                raise AsrError("百炼 ASR 请求失败", detail=detail)
            raise AsrError("百炼 ASR 返回缺少 output")
        segments = _segments_from_output(output, chunk.offset_ms)
        if segments:
            return segments
        text = str(output.get("text") or "").strip()
        if text:
            raise AsrError("百炼 ASR 只返回文本，没有时间戳，无法生成 VTT")
        message = _api_error_text(data)
        if message:
            detail = redact_text(message, (self.api_key,))[:500]
            raise AsrError("百炼 ASR 请求失败", detail=detail)
        return []

    def _emit_error(self, exc: AsrError) -> None:
        """Log a failed transcription attempt with metadata only."""

        _emit_event(
            "provider.asr.error",
            level="error",
            message=exc.message,
            error_type=type(exc).__name__,
            provider="bailian",
            protocol="bailian_asr",
            model=self.model,
        )

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]:
        """Transcribe an audio file into timed segments via Bailian ASR."""

        if is_cancelled():
            raise TaskCancelled("ASR 已取消")
        started = time.monotonic()
        _emit_event(
            "provider.asr.start",
            provider="bailian",
            protocol="bailian_asr",
            model=self.model,
        )
        try:
            chunks = self._chunks(audio_path, is_cancelled)
            result: list[Segment] = []
            for index, chunk in enumerate(chunks):
                if is_cancelled():
                    raise TaskCancelled("ASR 已取消")
                result.extend(self._transcribe_chunk(chunk))
                on_progress((index + 1) / len(chunks))
            if not result:
                raise AsrError("百炼 ASR 没有返回识别结果")
            _emit_event(
                "provider.asr.end",
                provider="bailian",
                protocol="bailian_asr",
                model=self.model,
                duration_ms=int((time.monotonic() - started) * 1000),
                segment_count=len(result),
                chunk_count=len(chunks),
            )
            return result
        except TaskCancelled:
            raise
        except AsrError as exc:
            self._emit_error(exc)
            raise
        except Exception as exc:  # noqa: BLE001 - wrap unexpected failures clearly
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            error = AsrError("百炼 ASR 请求失败", detail=detail)
            self._emit_error(error)
            raise error from exc
