"""ASR provider protocol and result helpers."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from vidtrans.domain.transcript import Segment


class AsrProvider(Protocol):
    """Anything that turns an audio file into timed segments."""

    warnings: list[str]

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]: ...


def segment_from_mapping(item: object, *, offset_ms: int = 0) -> Segment | None:
    """Normalise dict/object ASR segments returned by different SDKs."""

    if isinstance(item, dict):
        text = str(item.get("text") or "").strip()
        start = item.get("start")
        end = item.get("end")
        raw_words = item.get("words") or []
    else:
        text = str(getattr(item, "text", "") or "").strip()
        start = getattr(item, "start", None)
        end = getattr(item, "end", None)
        raw_words = getattr(item, "words", None) or []
    if not text or start is None or end is None:
        return None
    try:
        start_ms = int(round(float(start) * 1000)) + offset_ms
        end_ms = int(round(float(end) * 1000)) + offset_ms
    except (TypeError, ValueError):
        return None
    if end_ms < start_ms:
        return None

    from vidtrans.domain.transcript import Word

    words = []
    for raw_word in raw_words:
        if isinstance(raw_word, dict):
            w_text = str(raw_word.get("word") or raw_word.get("text") or "").strip()
            w_start = raw_word.get("start")
            w_end = raw_word.get("end")
        else:
            w_text = str(getattr(raw_word, "word", "") or "").strip()
            w_start = getattr(raw_word, "start", None)
            w_end = getattr(raw_word, "end", None)
        if not w_text or w_start is None or w_end is None:
            continue
        ws = int(round(float(w_start) * 1000)) + offset_ms
        we = int(round(float(w_end) * 1000)) + offset_ms
        if we >= ws:
            words.append(Word(w_text, ws, we))
    return Segment(start_ms, end_ms, text, tuple(words))
