"""Cloud TTS orchestration with caching and per-cue timing metadata."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vidtrans.domain.errors import TaskCancelled, TtsError
from vidtrans.domain.transcript import Cue
from vidtrans.providers.tts.base import TtsProvider, TtsRequest


@dataclass(frozen=True, slots=True)
class TtsClip:
    """One synthesized subtitle unit."""

    text: str
    start_ms: int
    end_ms: int
    audio_path: str
    duration_ms: int
    tempo: float = 1.0


@dataclass(slots=True)
class TtsResult:
    """Synthesized clips plus non-fatal timing warnings."""

    clips: list[TtsClip] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def tts_cache_key(request: TtsRequest, provider_model: str, text: str) -> str:
    """Stable cache key for one synthesized cue."""

    payload = {
        "model": provider_model,
        "voice": request.voice,
        "speed": request.speed,
        "language": request.language or "",
        "format": request.response_format,
        "text": text,
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


class TtsService:
    """Synthesize translated cues with a cloud provider and persistent cache."""

    def __init__(
        self,
        provider: TtsProvider,
        *,
        provider_model: str,
        cache_dir: Path,
        cache: Any | None,
        duration_probe: Callable[[Path], int],
    ) -> None:
        self._provider = provider
        self._provider_model = provider_model
        self._cache_dir = cache_dir
        self._cache = cache
        self._duration_probe = duration_probe

    def synthesize_cues(
        self,
        cues: Sequence[Cue],
        request: TtsRequest,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
        video_duration_ms: int | None = None,
    ) -> TtsResult:
        """Synthesize each cue and calculate safe tempo / overlap warnings."""

        if video_duration_ms is not None and video_duration_ms > request.max_duration_s * 1000:
            raise TtsError(
                f"视频超过配音时长上限（{request.max_duration_s // 60} 分钟），请关闭配音或提高上限"
            )
        if not cues:
            on_progress(1.0)
            return TtsResult()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        result = TtsResult(warnings=list(getattr(self._provider, "warnings", [])))
        for index, cue in enumerate(cues):
            if is_cancelled():
                raise TaskCancelled("TTS 已取消")
            text = " ".join(cue.text.replace("\n", " ").split())
            if not text:
                raise TtsError("TTS 字幕文本为空")
            key = tts_cache_key(request, self._provider_model, text)
            path: Path | None = None
            duration_ms = 0
            if self._cache is not None:
                cached = self._cache.get_tts(key)
                if cached:
                    cached_path, cached_duration = cached
                    if Path(cached_path).exists():
                        path = Path(cached_path)
                        duration_ms = int(cached_duration)
            if path is None:
                audio = self._provider.synthesize(
                    text, request.voice, request.speed, request.language
                )
                if not audio:
                    raise TtsError("TTS 返回空音频")
                suffix = request.response_format or "mp3"
                path = self._cache_dir / f"{key}.{suffix}"
                temp = path.with_suffix(path.suffix + ".part")
                temp.write_bytes(audio)
                temp.replace(path)
                duration_ms = int(self._duration_probe(path))
                if duration_ms <= 0:
                    raise TtsError("无法读取 TTS 音频时长")
                if self._cache is not None:
                    self._cache.put_tts(key, str(path), duration_ms)

            slot = max(1, cue.end_ms - cue.start_ms)
            tempo = 1.0
            if duration_ms > slot:
                tempo = min(request.max_tempo, duration_ms / slot)
            effective = duration_ms / tempo if tempo > 0 else duration_ms
            if effective > slot + request.overlap_warn_ms:
                result.warnings.append(
                    f"cue {cue.index}: TTS 音频 {duration_ms}ms 超过时隙 {slot}ms，"
                    f"已加速 {tempo:.2f}x，仍可能重叠"
                )
            result.clips.append(
                TtsClip(
                    text=text,
                    start_ms=cue.start_ms,
                    end_ms=cue.end_ms,
                    audio_path=str(path),
                    duration_ms=duration_ms,
                    tempo=tempo,
                )
            )
            on_progress((index + 1) / len(cues))
        return result
