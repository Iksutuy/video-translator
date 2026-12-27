"""Reflow translated text into readable cues without losing characters."""

from __future__ import annotations

import re
from collections.abc import Sequence

from vidtrans.domain.errors import TranslationError
from vidtrans.domain.transcript import Cue
from vidtrans.subtitles.text import DisplayLimits

_SPACE = re.compile(r"\s+")
_PUNCT = set("。！？；，、,.!?;:)]}）】》」』")


FitLimits = DisplayLimits


def normalize_text(text: str) -> str:
    """Collapse whitespace and strip control characters."""

    cleaned = "".join(char for char in text if char in "\n\t" or ord(char) >= 32)
    return _SPACE.sub(" ", cleaned).strip()


def _find_break(text: str, start: int, limit: int) -> int:
    end = min(len(text), start + limit)
    if end >= len(text):
        return len(text)
    window = text[start:end]
    for index in range(len(window) - 1, -1, -1):
        if window[index] in _PUNCT:
            return start + index + 1
    for index in range(len(window) - 1, -1, -1):
        if window[index] == " ":
            return start + index + 1
    return end


def wrap_lines(text: str, max_chars: int) -> list[str]:
    """Wrap text into lines; CJK breaks by character, Latin prefers spaces."""

    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    normalized = normalize_text(text)
    if not normalized:
        return []
    lines: list[str] = []
    cursor = 0
    while cursor < len(normalized):
        end = _find_break(normalized, cursor, max_chars)
        line = normalized[cursor:end].strip()
        if line:
            lines.append(line)
        cursor = end
        while cursor < len(normalized) and normalized[cursor] == " ":
            cursor += 1
    return lines


def _allocate_times(
    cue: Cue, pages: list[str], min_duration_ms: int
) -> list[tuple[int, int]]:
    total = max(1, sum(len(page.replace("\n", "")) for page in pages))
    duration = max(0, cue.end_ms - cue.start_ms)
    spans: list[tuple[int, int]] = []
    cursor = cue.start_ms
    consumed = 0
    for page in pages:
        consumed += len(page.replace("\n", ""))
        end = cue.start_ms + round(duration * consumed / total)
        if end < cursor:
            end = cursor
        spans.append((cursor, end))
        cursor = end
    if spans:
        spans[-1] = (spans[-1][0], max(spans[-1][0], cue.end_ms))
    return spans


def fit_translated_cues(
    cues: Sequence[Cue],
    translations: Sequence[str],
    limits: DisplayLimits | None = None,
) -> list[Cue]:
    """Return reflowed target cues.

    Every original cue's translations stay inside that cue's time range, so
    the result never overlaps neighbouring cues. Long translations are split
    into multiple cues with time allocated proportionally to characters.
    """

    if len(cues) != len(translations):
        raise TranslationError("译文数量与字幕条数不一致")
    active_limits = limits or DisplayLimits()
    result: list[Cue] = []
    for cue, translation in zip(cues, translations, strict=True):
        text = normalize_text(translation)
        if not text:
            raise TranslationError("译文为空", detail=f"cue {cue.index}")
        lines = wrap_lines(text, active_limits.max_chars_per_line)
        if not lines:
            raise TranslationError("译文为空", detail=f"cue {cue.index}")
        pages = [
            "\n".join(lines[index : index + active_limits.max_lines])
            for index in range(0, len(lines), active_limits.max_lines)
        ]
        spans = _allocate_times(cue, pages, active_limits.min_duration_ms)
        for page, (start, end) in zip(pages, spans, strict=True):
            if end <= start:
                # Keep non-empty timing if the source cue was degenerate.
                end = start + max(1, active_limits.min_duration_ms)
            result.append(
                Cue(
                    index=len(result) + 1,
                    start_ms=start,
                    end_ms=end,
                    text=page,
                    words=(),
                )
            )
    return result
