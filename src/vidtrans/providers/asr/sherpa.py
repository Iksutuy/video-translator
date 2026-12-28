"""Local sherpa-onnx ASR provider for X-ASR, SenseVoice and Qwen3-ASR models.

All models run on CPU through ``sherpa_onnx.OfflineRecognizer``.  Audio is
decoded with ffmpeg into 16 kHz mono WAV chunks (one chunk per fixed interval)
because offline recognizers expect 16 kHz mono float32 samples.  The pipeline
always passes the MP3 produced by ``extract_audio``; the shared ``chunk_audio``
helper stream-copies into MP3 segments (``-c copy``), so direct WAV inputs are
not supported without changing that helper.

X-ASR returns token timestamps, which are detokenized and grouped into
punctuation/gap based cues; SenseVoice and Qwen3-ASR do not expose reliable
word/sentence timestamps, so each fixed chunk becomes one segment and a warning
explains the approximation.
"""

from __future__ import annotations

import math
import tempfile
import threading
import wave
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from vidtrans.domain.errors import AsrError, AsrUnavailableError, TaskCancelled
from vidtrans.domain.transcript import Segment
from vidtrans.logging import redact_text
from vidtrans.media.audio import AudioChunk, chunk_audio, extract_audio

SAMPLE_RATE = 16000
DEFAULT_NUM_THREADS = 2
MAX_NUM_THREADS = 64
DEFAULT_CHUNK_SECONDS = 20
_QWEN3_MAX_NEW_TOKENS = 256
_X_ASR_GAP_MS = 1000
_X_ASR_MAX_CUE_CHARS = 24
_SUPPORTED_KINDS = frozenset(
    {"sherpa_x_asr", "sherpa_sense_voice", "sherpa_qwen3_asr"}
)
_CUE_BREAK_PUNCTUATION = frozenset("。！？!?；;，,、：:.…")
_CLOSING_PUNCTUATION_CHARS = "”’」』）)]】》\"'"
_CLOSING_PUNCTUATION = frozenset(_CLOSING_PUNCTUATION_CHARS)
_OPENING_PUNCTUATION = frozenset("（(【[《〈「『“‘")
_PUNCTUATION_CHARS = (
    _CUE_BREAK_PUNCTUATION
    | _CLOSING_PUNCTUATION
    | _OPENING_PUNCTUATION
    | frozenset("—–-~～·/\\")
)
_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x3040, 0x30FF),
    (0xAC00, 0xD7AF),
)
_SENSE_VOICE_LANGUAGES = frozenset({"auto", "zh", "en", "ja", "ko", "yue"})
_APPROX_TIMESTAMP_WARNING = (
    "Sherpa 离线模型（SenseVoice/Qwen3）不返回可靠的词/句级时间戳，"
    "VTT 时间轴按固定分片近似生成。"
)
_X_ASR_TIMESTAMP_WARNING = (
    "X-ASR 使用 token 时间戳生成字幕时间轴；若缺少 token 时间戳则按固定分片近似生成。"
)


def _normalize_num_threads(num_threads: int | None) -> int:
    """Clamp thread count to ``1..MAX_NUM_THREADS``; non-positive means default."""
    try:
        value = int(num_threads or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return DEFAULT_NUM_THREADS
    return min(value, MAX_NUM_THREADS)


def _sense_voice_language(language: str | None) -> str:
    """Map app language codes (``zh-CN``, ``en_US``...) to SenseVoice tokens."""
    if not language:
        return "auto"
    normalized = str(language).strip().lower().replace("_", "-")
    if not normalized:
        return "auto"
    if normalized in _SENSE_VOICE_LANGUAGES:
        return normalized
    if normalized.startswith("zh-yue") or normalized.startswith("yue"):
        return "yue"
    base = normalized.split("-", 1)[0]
    if base in _SENSE_VOICE_LANGUAGES:
        return base
    return "auto"


def _find_file(base: Path, patterns: Sequence[str]) -> Path | None:
    """Return the first sorted regular file matching one of ``patterns``."""
    for pattern in patterns:
        for match in sorted(base.glob(pattern)):
            if match.is_file():
                return match
    return None


def _find_dir(base: Path, patterns: Sequence[str]) -> Path | None:
    """Return the first sorted directory matching one of ``patterns``."""
    for pattern in patterns:
        for match in sorted(base.glob(pattern)):
            if match.is_dir():
                return match
    return None


def _read_wav(path: Path, fallback_duration_ms: int) -> tuple[np.ndarray, int]:
    """Read a 16 kHz mono int16 WAV into float32 samples and duration in ms.

    Args:
        path: WAV file produced by ffmpeg at 16 kHz mono.
        fallback_duration_ms: Duration used when the WAV contains no frames.

    Returns:
        ``(samples, duration_ms)`` where ``samples`` is a float32 array in
        ``[-1, 1]`` and ``duration_ms`` comes from frame count / 16000.
    """
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (OSError, wave.Error) as exc:
        raise AsrError(
            "本地 ASR 音频解码失败",
            detail=redact_text(str(exc))[-1000:],
        ) from exc
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    duration_ms = (
        int(round(frames * 1000 / SAMPLE_RATE)) if frames > 0 else fallback_duration_ms
    )
    return samples, duration_ms


def _is_cjk_char(char: str) -> bool:
    """Return whether ``char`` is a CJK ideograph, kana or Hangul character."""
    code = ord(char)
    return any(start <= code <= end for start, end in _CJK_RANGES)


def _contains_cjk(text: str) -> bool:
    """Return whether ``text`` contains any CJK ideograph, kana or Hangul."""
    return any(_is_cjk_char(char) for char in text)


def _is_ascii_word_char(char: str) -> bool:
    """Return whether ``char`` is an ASCII letter, digit or underscore."""
    return char.isascii() and (char.isalnum() or char == "_")


def _is_punctuation_only(text: str) -> bool:
    """Return whether ``text`` consists solely of punctuation marks."""
    return bool(text) and all(char in _PUNCTUATION_CHARS for char in text)


def _ends_with_cue_punctuation(text: str) -> bool:
    """Return whether text ends with punctuation that should break a cue."""
    stripped = text.strip().rstrip(_CLOSING_PUNCTUATION_CHARS)
    return bool(stripped) and stripped[-1] in _CUE_BREAK_PUNCTUATION


def _build_token_cues(
    result: Any, *, offset_ms: int, duration_ms: int
) -> list[Segment] | None:
    """Detokenize X-ASR tokens and build punctuation/gap based cues.

    Raw sherpa X-ASR tokens are BPE-like (``' 昨'``, ``' 天'``, ``'M'``,
    ``'on'``, ``' ,'``, ``' today'``).  CJK tokens are appended without spaces,
    ASCII tokens insert a space only when they had leading whitespace (so BPE
    continuations append directly), and punctuation attaches directly.  Cues
    break after break-punctuation or a pause gap, and stay within
    ``_X_ASR_MAX_CUE_CHARS``; punctuation-only cues are never emitted.  Cue end
    times use the next token's start, or the chunk end for the last cue.

    Args:
        result: Recognizer result exposing ``tokens`` (strings) and
            ``timestamps`` (token start seconds, relative to the chunk).
        offset_ms: Start offset of the chunk in the source audio.
        duration_ms: Duration of the chunk used to clamp timestamps.

    Returns:
        Cue segments (possibly empty when only punctuation was returned), or
        ``None`` when tokens/timestamps are missing/invalid so the caller can
        fall back to fixed-chunk timing.
    """
    tokens = getattr(result, "tokens", None)
    timestamps = getattr(result, "timestamps", None)
    try:
        raw_tokens = [str(item) for item in tokens] if tokens is not None else []
        raw_timestamps = (
            [float(item) for item in timestamps] if timestamps is not None else []
        )
    except (TypeError, ValueError):
        return None
    if not raw_tokens or len(raw_tokens) != len(raw_timestamps):
        return None
    if any(not math.isfinite(value) for value in raw_timestamps):
        return None

    chunk_end = offset_ms + max(0, duration_ms)
    texts: list[str] = []
    starts: list[int] = []
    leading_spaces: list[bool] = []
    pending_space = False
    for raw_token, raw_timestamp in zip(raw_tokens, raw_timestamps, strict=False):
        if not raw_token.strip():
            pending_space = bool(texts)
            continue
        start = offset_ms + int(round(raw_timestamp * 1000))
        start = max(offset_ms, min(chunk_end, start))
        if starts and start < starts[-1]:
            start = starts[-1]
        texts.append(raw_token)
        starts.append(start)
        leading_spaces.append(pending_space or raw_token[:1].isspace())
        pending_space = False
    if not texts:
        return None

    segments: list[Segment] = []
    current_text = ""
    current_indices: list[int] = []
    current_has_content = False
    leading_punctuation = ""
    break_pending = False

    def emit_cue() -> None:
        """Append the current cue, ending at the next token or chunk end."""
        nonlocal current_text, current_indices, current_has_content
        nonlocal leading_punctuation, break_pending
        if current_has_content and current_text:
            first_index = current_indices[0]
            last_index = current_indices[-1]
            end_ms = (
                starts[last_index + 1] if last_index + 1 < len(starts) else chunk_end
            )
            segments.append(
                Segment(
                    starts[first_index],
                    max(starts[first_index], end_ms),
                    current_text,
                    (),
                )
            )
        current_text = ""
        current_indices = []
        current_has_content = False
        leading_punctuation = ""
        break_pending = False

    for index, raw_token in enumerate(texts):
        stripped = raw_token.strip()
        punct_only = _is_punctuation_only(stripped)
        if current_has_content and not punct_only:
            last_index = current_indices[-1]
            gap_break = starts[index] - starts[last_index] >= _X_ASR_GAP_MS
            if break_pending or gap_break:
                emit_cue()
        if punct_only:
            current_indices.append(index)
            if current_has_content:
                # Attach punctuation to the preceding text; never emit alone.
                current_text += stripped
                break_pending = _ends_with_cue_punctuation(current_text)
            else:
                # Leading punctuation waits for the next content token.
                leading_punctuation += stripped
            continue
        is_cjk = _contains_cjk(stripped)
        if not current_has_content:
            current_text = leading_punctuation + stripped
            leading_punctuation = ""
            current_indices.append(index)
            current_has_content = True
            break_pending = _ends_with_cue_punctuation(current_text)
            continue
        prev_char = current_text[-1] if current_text else ""
        if is_cjk:
            needs_space = leading_spaces[index] and _is_ascii_word_char(prev_char)
        else:
            needs_space = leading_spaces[index] and bool(current_text)
        addition = (" " if needs_space else "") + stripped
        if len(current_text) + len(addition) > _X_ASR_MAX_CUE_CHARS:
            emit_cue()
            current_text = stripped
            current_indices.append(index)
            current_has_content = True
            break_pending = _ends_with_cue_punctuation(current_text)
            continue
        current_text += addition
        current_indices.append(index)
        break_pending = _ends_with_cue_punctuation(current_text)
    emit_cue()
    return segments


class SherpaAsrProvider:
    """Lazy-loading sherpa-onnx provider with ffmpeg audio preparation."""

    def __init__(
        self,
        model_name: str,
        model_path: str | Path,
        kind: str,
        ffmpeg_path: str | None = None,
        num_threads: int | None = None,
        chunk_seconds: int = DEFAULT_CHUNK_SECONDS,
        warnings: list[str] | None = None,
        *,
        chunker: Callable[..., list[AudioChunk]] = chunk_audio,
        extractor: Callable[..., Path] = extract_audio,
    ) -> None:
        """Configure the provider; heavy work happens lazily on first use.

        Args:
            model_name: Catalog model id used in messages.
            model_path: Installed model directory containing ONNX/tokenizer files.
            kind: One of ``sherpa_x_asr``, ``sherpa_sense_voice`` or
                ``sherpa_qwen3_asr``.
            ffmpeg_path: ffmpeg executable used to chunk and decode audio.
            num_threads: Requested CPU threads; non-positive uses the default
                (2) and values above 64 are clamped.
            chunk_seconds: Fixed audio chunk size used for approximation.
            warnings: Optional initial warnings (for example CPU fallback notes).
            chunker: Injectable chunker (defaults to :func:`chunk_audio`).
            extractor: Injectable WAV extractor (defaults to :func:`extract_audio`).
        """
        self.model_name = model_name
        self.model_path = Path(model_path)
        self.kind = kind
        self.ffmpeg_path = ffmpeg_path
        self.num_threads = _normalize_num_threads(num_threads)
        try:
            parsed_chunk_seconds = int(chunk_seconds)
        except (TypeError, ValueError):
            parsed_chunk_seconds = 0
        self.chunk_seconds = (
            parsed_chunk_seconds if parsed_chunk_seconds > 0 else DEFAULT_CHUNK_SECONDS
        )
        self.warnings: list[str] = list(warnings or [])
        self._chunker = chunker
        self._extractor = extractor
        self._recognizers: dict[str, Any] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _import_sherpa_onnx() -> Any:
        """Import ``sherpa_onnx`` lazily and raise a clear error when missing."""
        try:
            import sherpa_onnx
        except Exception as exc:  # noqa: BLE001
            raise AsrUnavailableError(
                "未安装 sherpa-onnx，请重新安装本地 ASR 依赖或运行 uv sync"
            ) from exc
        return sherpa_onnx

    def _require_file(self, base: Path, label: str, patterns: Sequence[str]) -> Path:
        """Return a required model file or raise a clear unavailable error."""
        found = _find_file(base, patterns)
        if found is None:
            raise AsrUnavailableError(f"本地模型 {self.model_name} 文件不完整，缺少: {label}")
        return found

    def _require_dir(self, base: Path, label: str, patterns: Sequence[str]) -> Path:
        """Return a required model directory or raise a clear unavailable error."""
        found = _find_dir(base, patterns)
        if found is None:
            raise AsrUnavailableError(f"本地模型 {self.model_name} 缺少 {label} 目录")
        return found

    def _create_recognizer(self, sherpa: Any, language: str | None) -> Any:
        """Construct the correct ``OfflineRecognizer`` for ``self.kind``."""
        if self.kind not in _SUPPORTED_KINDS:
            raise AsrUnavailableError(f"未知的本地 ASR 模型类型: {self.kind}")
        base = self.model_path
        if not base.is_dir():
            raise AsrUnavailableError(f"本地模型目录不存在: {base}")
        try:
            if self.kind == "sherpa_x_asr":
                tokens = self._require_file(base, "tokens.txt", ("tokens.txt",))
                encoder = self._require_file(
                    base, "encoder*.onnx", ("encoder*.int8.onnx", "encoder*.onnx")
                )
                decoder = self._require_file(base, "decoder*.onnx", ("decoder*.onnx",))
                joiner = self._require_file(
                    base, "joiner*.onnx", ("joiner*.int8.onnx", "joiner*.onnx")
                )
                return sherpa.OfflineRecognizer.from_transducer(
                    tokens=str(tokens),
                    encoder=str(encoder),
                    decoder=str(decoder),
                    joiner=str(joiner),
                    num_threads=self.num_threads,
                    sample_rate=SAMPLE_RATE,
                    provider="cpu",
                )
            if self.kind == "sherpa_sense_voice":
                model = self._require_file(
                    base, "model.int8.onnx / model.onnx", ("model.int8.onnx", "model.onnx")
                )
                tokens = self._require_file(base, "tokens.txt", ("tokens.txt",))
                return sherpa.OfflineRecognizer.from_sense_voice(
                    model=str(model),
                    tokens=str(tokens),
                    num_threads=self.num_threads,
                    use_itn=True,
                    language=_sense_voice_language(language),
                    provider="cpu",
                )
            conv_frontend = self._require_file(
                base,
                "conv_frontend.onnx",
                ("conv_frontend.onnx", "conv_frontend*.onnx"),
            )
            encoder = self._require_file(
                base, "encoder.int8.onnx / encoder.onnx", ("encoder.int8.onnx", "encoder*.onnx")
            )
            decoder = self._require_file(
                base, "decoder.int8.onnx / decoder.onnx", ("decoder.int8.onnx", "decoder*.onnx")
            )
            tokenizer = self._require_dir(base, "tokenizer", ("tokenizer", "tokenizer*"))
            return sherpa.OfflineRecognizer.from_qwen3_asr(
                conv_frontend=str(conv_frontend),
                encoder=str(encoder),
                decoder=str(decoder),
                tokenizer=str(tokenizer),
                num_threads=self.num_threads,
                sample_rate=SAMPLE_RATE,
                feature_dim=128,
                provider="cpu",
                max_new_tokens=_QWEN3_MAX_NEW_TOKENS,
            )
        except (AsrError, AsrUnavailableError, TaskCancelled):
            raise
        except Exception as exc:  # noqa: BLE001
            raise AsrError(
                "sherpa-onnx 识别器初始化失败",
                detail=redact_text(str(exc))[-1000:],
            ) from exc

    def _recognizer_cache_key(self, language: str | None) -> str:
        """Return the recognizer cache key for one requested language.

        SenseVoice bakes ``language`` into its recognizer configuration, so each
        mapped language needs its own recognizer.  X-ASR and Qwen3-ASR ignore
        the language argument at construction time and always reuse one.
        """
        if self.kind == "sherpa_sense_voice":
            return _sense_voice_language(language)
        return ""

    def _get_recognizer(self, language: str | None = None) -> Any:
        """Return the cached recognizer for ``language``, creating it once."""
        key = self._recognizer_cache_key(language)
        recognizer = self._recognizers.get(key)
        if recognizer is not None:
            return recognizer
        with self._lock:
            recognizer = self._recognizers.get(key)
            if recognizer is None:
                sherpa = self._import_sherpa_onnx()
                recognizer = self._create_recognizer(sherpa, language)
                self._recognizers[key] = recognizer
        return recognizer

    def _ensure_timing_warning(self) -> None:
        """Append the model-family timing caveat once."""
        warning = (
            _X_ASR_TIMESTAMP_WARNING
            if self.kind == "sherpa_x_asr"
            else _APPROX_TIMESTAMP_WARNING
        )
        if warning not in self.warnings:
            self.warnings.append(warning)

    def _decode_chunk(
        self,
        recognizer: Any,
        chunk: AudioChunk,
        samples: np.ndarray,
        duration_ms: int,
    ) -> list[Segment]:
        """Decode one 16 kHz chunk and convert the result to timed segments."""
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        result = stream.result
        text = str(getattr(result, "text", "") or "").strip()
        if self.kind == "sherpa_x_asr":
            token_segments = _build_token_cues(
                result, offset_ms=chunk.offset_ms, duration_ms=duration_ms
            )
            if token_segments is not None:
                return token_segments
        if not text:
            return []
        return [Segment(chunk.offset_ms, chunk.offset_ms + duration_ms, text, ())]

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]:
        """Chunk audio with ffmpeg, decode 16 kHz WAV chunks, and return segments.

        ``audio_path`` should be the MP3 produced by pipeline ``extract_audio``;
        the shared ``chunk_audio`` helper stream-copies into MP3 segments and
        does not support direct WAV input.

        Raises:
            TaskCancelled: Cancellation was requested before/during processing.
            AsrUnavailableError: sherpa-onnx or model files are missing.
            AsrError: ffmpeg is missing or audio processing/decoding failed.
        """
        if is_cancelled():
            raise TaskCancelled("ASR 已取消")
        self._ensure_timing_warning()
        # Import before touching audio so a missing dependency is reported
        # immediately even when ffmpeg/model configuration is also incomplete.
        self._import_sherpa_onnx()
        if not self.ffmpeg_path:
            raise AsrError("本地 Sherpa ASR 需要 ffmpeg，请先在 设置 → 运行环境 安装 ffmpeg")
        recognizer = self._get_recognizer(language)

        segments: list[Segment] = []
        with tempfile.TemporaryDirectory(prefix="vidtrans-sherpa-") as tmp:
            work_dir = Path(tmp)
            chunks_dir = work_dir / "chunks"
            wav_dir = work_dir / "wav"
            wav_dir.mkdir(parents=True, exist_ok=True)
            try:
                chunks = self._chunker(
                    audio_path,
                    chunks_dir,
                    self.ffmpeg_path,
                    chunk_seconds=self.chunk_seconds,
                    is_cancelled=is_cancelled,
                )
            except (AsrError, TaskCancelled):
                raise
            except Exception as exc:  # noqa: BLE001
                raise AsrError(
                    "本地 ASR 音频切片失败",
                    detail=redact_text(str(exc))[-1000:],
                ) from exc
            if not chunks:
                raise AsrError("本地 ASR 音频切片失败：没有生成分片")
            total = len(chunks)
            for index, chunk in enumerate(chunks):
                if is_cancelled():
                    raise TaskCancelled("ASR 已取消")
                wav_path = wav_dir / f"chunk_{index:03d}.wav"
                try:
                    extracted = self._extractor(
                        chunk.path,
                        wav_path,
                        self.ffmpeg_path,
                        codec="wav",
                        is_cancelled=is_cancelled,
                    )
                except (AsrError, TaskCancelled):
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise AsrError(
                        "本地 ASR 音频解码失败",
                        detail=redact_text(str(exc))[-1000:],
                    ) from exc
                if is_cancelled():
                    raise TaskCancelled("ASR 已取消")
                try:
                    samples, duration_ms = _read_wav(
                        Path(extracted), self.chunk_seconds * 1000
                    )
                    chunk_segments = self._decode_chunk(
                        recognizer, chunk, samples, duration_ms
                    )
                except (AsrError, TaskCancelled):
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise AsrError(
                        "本地 ASR 识别失败",
                        detail=redact_text(str(exc))[-1000:],
                    ) from exc
                segments.extend(chunk_segments)
                on_progress((index + 1) / total)
        if not segments:
            raise AsrError("本地 ASR 没有识别到语音")
        return segments
