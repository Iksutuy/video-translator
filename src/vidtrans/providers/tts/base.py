"""Cloud TTS provider contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TtsRequest:
    """Trusted TTS settings for one task."""

    voice: str
    speed: float = 1.0
    language: str | None = None
    mix_original_volume: float = 0.15
    max_tempo: float = 1.5
    overlap_warn_ms: int = 200
    max_duration_s: int = 7200
    response_format: str = "mp3"


class TtsProvider(Protocol):
    """Synthesise one text unit into audio bytes."""

    warnings: list[str]

    def synthesize(self, text: str, voice: str, speed: float, language: str | None) -> bytes: ...
