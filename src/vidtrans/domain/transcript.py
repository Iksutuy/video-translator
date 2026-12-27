"""Shared transcript/subtitle data model.

This module is the single owner of Word / Segment / Cue. Parser, ASR,
translation and pipeline modules all import these types from here.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def _validate_span(start_ms: int, end_ms: int) -> None:
    if start_ms < 0 or end_ms < 0:
        raise ValueError("timestamps must be non-negative")
    if end_ms < start_ms:
        raise ValueError("end_ms must be >= start_ms")


@dataclass(frozen=True, slots=True)
class Word:
    """A word (or CJK character/word token) with timing."""

    text: str
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        _validate_span(self.start_ms, self.end_ms)


@dataclass(frozen=True, slots=True)
class Segment:
    """An ASR segment; optionally carries word timings."""

    start_ms: int
    end_ms: int
    text: str
    words: tuple[Word, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        _validate_span(self.start_ms, self.end_ms)


@dataclass(frozen=True, slots=True)
class Cue:
    """A subtitle cue displayed at a point in time."""

    index: int
    start_ms: int
    end_ms: int
    text: str
    words: tuple[Word, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.index < 1:
            raise ValueError("cue index must be >= 1")
        _validate_span(self.start_ms, self.end_ms)

    def with_text(self, text: str) -> Cue:
        """Return a copy with new text and the same timing."""

        return Cue(self.index, self.start_ms, self.end_ms, text, self.words)


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    """Result of the source-subtitle stage."""

    cues: tuple[Cue, ...]
    source_kind: str
    language: str | None
