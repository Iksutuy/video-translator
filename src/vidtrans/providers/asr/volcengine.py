"""Volcengine Ark Responses API speech-to-text provider."""

from __future__ import annotations

import base64
import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from vidtrans.domain.errors import AsrError, TaskCancelled
from vidtrans.domain.transcript import Segment
from vidtrans.infra.retry import call_with_retry
from vidtrans.logging import redact_text
from vidtrans.media.audio import AudioChunk, chunk_audio

DEFAULT_CHUNK_SECONDS = 900
MAX_AUDIO_BYTES = 24 * 1024 * 1024
DEFAULT_TIMEOUT_S = 120.0
TRANSCRIBE_PROMPT = "请识别这段音频的内容，只输出转写文本。"
APPROXIMATE_TIMESTAMP_WARNING = "火山 Ark ASR 不返回时间戳，已按音频分片生成近似时间轴"
_AUDIO_MIME_BY_SUFFIX: dict[str, str] = {
    ".aac": "audio/aac",
    ".amr": "audio/amr",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".mpeg": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
}
# MPEG Layer III tables used to estimate chunk durations without a probe call.
_MP3_BITRATES_KBPS: dict[int, tuple[int, ...]] = {
    1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0),
    2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0),
}
_MP3_SAMPLE_RATES: dict[int, tuple[int, int, int]] = {
    1: (44100, 48000, 32000),
    2: (22050, 24000, 16000),
    25: (11025, 12000, 8000),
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


def _responses_url(base_url: str) -> str:
    """Build the Ark Responses endpoint from a configured base URL."""

    base = base_url.rstrip("/")
    if base.endswith("/api/v3"):
        return f"{base}/responses"
    return f"{base}/api/v3/responses"


def _mime_for(path: Path) -> str:
    """Return the MIME type used in the audio data URI for a chunk."""

    return _AUDIO_MIME_BY_SUFFIX.get(path.suffix.lower(), "audio/mpeg")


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
            message = str(data.get("message") or "").strip()
    if not message:
        message = response.text.strip()[:500]
    if not message:
        message = f"HTTP {response.status_code}"
    safe = redact_text(message, (api_key,))
    return f"HTTP {response.status_code}: {safe[:500]}"


def _error_text(data: dict[str, Any]) -> str:
    """Extract an error message from an Ark Responses JSON payload."""

    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or "").strip()
        code = str(error.get("code") or error.get("type") or "").strip()
        parts = [part for part in (message, code) if part]
        return " ".join(parts) if parts else "未知错误"
    if isinstance(error, str) and error.strip():
        return error.strip()
    return ""


def _extract_output_text(data: dict[str, Any]) -> str:
    """Collect assistant text from ``output[].content[].text`` or ``output_text``."""

    parts: list[str] = []
    output = data.get("output")
    if isinstance(output, dict):
        output = [output]
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if isinstance(content, str):
                text = content.strip()
                if text:
                    parts.append(text)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") not in (None, "output_text", "text"):
                        continue
                    block_text = block.get("text")
                    if isinstance(block_text, str) and block_text.strip():
                        parts.append(block_text.strip())
            else:
                item_text = item.get("text")
                if isinstance(item_text, str) and item_text.strip():
                    parts.append(item_text.strip())
    if not parts:
        output_text = data.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            parts.append(output_text.strip())
    return "\n".join(parts).strip()


def _estimate_mp3_duration_ms(path: Path) -> int | None:
    """Estimate MP3 duration by scanning Layer III frame headers."""

    try:
        data = path.read_bytes()
    except OSError:
        return None
    offset = 0
    if len(data) >= 10 and data[:3] == b"ID3":
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        offset = 10 + size
    total_ms = 0.0
    frames = 0
    length = len(data)
    while offset + 4 <= length:
        if data[offset] != 0xFF or (data[offset + 1] & 0xE0) != 0xE0:
            offset += 1
            continue
        header = (data[offset + 1] << 16) | (data[offset + 2] << 8) | data[offset + 3]
        version_bits = (header >> 19) & 0x03
        layer_bits = (header >> 17) & 0x03
        bitrate_index = (header >> 12) & 0x0F
        sample_index = (header >> 10) & 0x03
        padding = (header >> 9) & 0x01
        if version_bits == 1 or layer_bits != 1 or sample_index == 3:
            offset += 1
            continue
        version = {3: 1, 2: 2, 0: 25}[version_bits]
        bitrates = _MP3_BITRATES_KBPS[1 if version == 1 else 2]
        sample_rates = _MP3_SAMPLE_RATES[version]
        if bitrate_index in (0, 15):
            offset += 1
            continue
        bitrate_kbps = bitrates[bitrate_index]
        sample_rate = sample_rates[sample_index]
        samples_per_frame = 1152 if version == 1 else 576
        frame_length = (144 if version == 1 else 72) * bitrate_kbps * 1000 // sample_rate + padding
        if frame_length <= 4:
            offset += 1
            continue
        total_ms += samples_per_frame * 1000.0 / sample_rate
        frames += 1
        offset += frame_length
    if frames == 0:
        return None
    return int(round(total_ms))


def _estimate_duration_ms(path: Path) -> int | None:
    """Estimate an audio chunk's duration for WAV and MP3 files, else ``None``."""

    suffix = path.suffix.lower()
    try:
        if suffix == ".wav":
            with wave.open(str(path), "rb") as handle:
                rate = handle.getframerate()
                frames = handle.getnframes()
            if rate > 0 and frames > 0:
                return int(round(frames * 1000 / rate))
            return None
        if suffix == ".mp3":
            return _estimate_mp3_duration_ms(path)
    except (OSError, wave.Error, EOFError, ValueError):
        return None
    return None


class VolcengineAsrProvider:
    """Transcribe audio via Volcengine Ark Responses with approximate timing.

    Ark's Responses API returns plain text without timestamps, so audio is
    sliced with the shared ffmpeg chunker and each chunk produces one segment
    spanning the chunk's offset and estimated duration. A warning is added to
    ``warnings`` whenever that approximation is used.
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
        self.url = _responses_url(self.base_url)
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
        """Return audio chunks, slicing through ffmpeg whenever available."""

        if not self.ffmpeg_path:
            if audio_path.stat().st_size > self.max_bytes:
                raise AsrError("音频超过大小限制但找不到 ffmpeg，无法切片")
            return [AudioChunk(audio_path, 0)]
        chunks_dir = audio_path.parent / f".{audio_path.stem}_ark_chunks"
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

    def _chunk_duration_ms(self, chunks: list[AudioChunk], index: int) -> int:
        """Approximate a chunk's duration from neighbouring offsets or its file."""

        chunk = chunks[index]
        if index + 1 < len(chunks):
            return max(0, chunks[index + 1].offset_ms - chunk.offset_ms)
        estimated = _estimate_duration_ms(chunk.path)
        if estimated is not None:
            return max(0, estimated)
        return max(0, self.chunk_seconds * 1000)

    def _audio_data_uri(self, path: Path) -> str:
        """Read an audio chunk and return its base64 data URI."""

        try:
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError as exc:
            raise AsrError("读取音频分片失败", detail=str(exc)[-500:]) from exc
        return f"data:{_mime_for(path)};base64,{encoded}"

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        """POST one Responses request with retries for transient failures."""

        client = self._http_client()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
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

    def _transcribe_chunk(self, chunk: AudioChunk) -> str:
        """Send one chunk to Ark Responses and return its transcript text."""

        payload = {
            "model": self.model,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_audio", "audio_url": self._audio_data_uri(chunk.path)},
                        {"type": "input_text", "text": TRANSCRIBE_PROMPT},
                    ],
                }
            ],
        }
        try:
            response = self._post(payload)
        except httpx.HTTPStatusError as exc:
            detail = _http_error_detail(exc.response, self.api_key)
            raise AsrError("火山 ASR 请求失败", detail=detail) from exc
        except httpx.HTTPError as exc:
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            raise AsrError("火山 ASR 请求失败", detail=detail) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise AsrError("火山 ASR 返回格式无法解析", detail=redact_text(response.text, (self.api_key,))[:500]) from exc
        if not isinstance(data, dict):
            raise AsrError("火山 ASR 返回格式无法解析")
        error = _error_text(data)
        if error:
            detail = redact_text(error, (self.api_key,))[:500]
            raise AsrError("火山 ASR 请求失败", detail=detail)
        return _extract_output_text(data)

    def _emit_error(self, exc: AsrError) -> None:
        """Log a failed transcription attempt with metadata only."""

        _emit_event(
            "provider.asr.error",
            level="error",
            message=exc.message,
            error_type=type(exc).__name__,
            provider="volcengine",
            protocol="volcengine_ark",
            model=self.model,
        )

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]:
        """Transcribe an audio file into approximate timed segments."""

        if is_cancelled():
            raise TaskCancelled("ASR 已取消")
        started = time.monotonic()
        _emit_event(
            "provider.asr.start",
            provider="volcengine",
            protocol="volcengine_ark",
            model=self.model,
        )
        try:
            chunks = self._chunks(audio_path, is_cancelled)
            if APPROXIMATE_TIMESTAMP_WARNING not in self.warnings:
                self.warnings.append(APPROXIMATE_TIMESTAMP_WARNING)
            segments: list[Segment] = []
            for index, chunk in enumerate(chunks):
                if is_cancelled():
                    raise TaskCancelled("ASR 已取消")
                text = self._transcribe_chunk(chunk)
                if text:
                    start_ms = chunk.offset_ms
                    end_ms = start_ms + self._chunk_duration_ms(chunks, index)
                    segments.append(Segment(start_ms, end_ms, text))
                on_progress((index + 1) / len(chunks))
            if not segments:
                raise AsrError("火山 ASR 没有返回识别结果")
            _emit_event(
                "provider.asr.end",
                provider="volcengine",
                protocol="volcengine_ark",
                model=self.model,
                duration_ms=int((time.monotonic() - started) * 1000),
                segment_count=len(segments),
                chunk_count=len(chunks),
            )
            return segments
        except TaskCancelled:
            raise
        except AsrError as exc:
            self._emit_error(exc)
            raise
        except Exception as exc:  # noqa: BLE001 - wrap unexpected failures clearly
            detail = redact_text(str(exc), (self.api_key,))[-1000:]
            error = AsrError("火山 ASR 请求失败", detail=detail)
            self._emit_error(error)
            raise error from exc
