"""Turn ASR segments into display-ready cues and reflow long cues.

Word-level timestamps are used when present; otherwise timing is distributed
proportionally to character count (never fabricated without timestamps).
Cues are split at sentence punctuation, pauses, maximum duration and maximum
display width, then normalised so they never overlap or move backwards and
respect the minimum display duration.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from vidtrans.domain.transcript import Cue, Segment, Word
from vidtrans.subtitles.text import (
    DisplayLimits,
    TextAtom,
    join_atoms,
    text_atoms,
    tokens_to_atoms,
    wrap_atoms,
)

_STRONG_END = frozenset(".!?。！？…")
_CLAUSE_END = frozenset(".!?。！？…,，、;；:：")
_TRAILING_CLOSERS = "\"'”’)]}）】》」』"


@dataclass(frozen=True, slots=True)
class _TimedAtom:
    """A text atom carrying its display interval and source word (if any)."""

    atom: TextAtom
    start_ms: int
    end_ms: int
    source_word: Word | None = None


def _strip_trailing_closers(text: str) -> str:
    """Remove closing quotes/brackets so sentence punctuation is visible."""

    stripped = text.rstrip()
    while stripped and stripped[-1] in _TRAILING_CLOSERS:
        stripped = stripped[:-1]
    return stripped


def _ends_with_strong_punct(text: str) -> bool:
    """Return whether *text* ends a sentence (ignoring trailing quotes)."""

    stripped = _strip_trailing_closers(text)
    return bool(stripped) and stripped[-1] in _STRONG_END


def _ends_with_clause_punct(text: str) -> bool:
    """Return whether *text* ends a clause/sentence and is a good break point."""

    stripped = _strip_trailing_closers(text)
    return bool(stripped) and stripped[-1] in _CLAUSE_END


def _fits_atoms(atoms: Sequence[TextAtom], limits: DisplayLimits) -> bool:
    """Return whether *atoms* wrap within the line count and width limits."""

    if not atoms:
        return True
    lines = wrap_atoms(atoms, limits.max_chars_per_line, limits.max_lines)
    if len(lines) > limits.max_lines:
        return False
    return all(len(line) <= limits.max_chars_per_line for line in lines)


def _normalize_words(words: Sequence[Word], segment: Segment) -> list[Word]:
    """Strip word text, clamp timings to the segment and keep starts ordered."""

    normalized: list[Word] = []
    previous_start = segment.start_ms
    for raw in words:
        text = " ".join(raw.text.split())
        if not text:
            continue
        start = min(max(raw.start_ms, segment.start_ms), segment.end_ms)
        end = min(max(raw.end_ms, segment.start_ms), segment.end_ms)
        start = max(start, previous_start)
        end = max(end, start)
        normalized.append(Word(text, start, end))
        previous_start = start
    return normalized


def _find_word_span(text: str, word_text: str, cursor: int) -> tuple[int, int] | None:
    """Find the next occurrence of *word_text* in *text* at or after *cursor*."""

    index = text.find(word_text, cursor)
    if index < 0:
        lowered = text.lower()
        if len(lowered) == len(text):
            index = lowered.find(word_text.lower(), cursor)
    if index < 0:
        return None
    return index, index + len(word_text)


def _map_words_to_text_atoms(
    segment: Segment, words: Sequence[Word], limits: DisplayLimits
) -> list[_TimedAtom] | None:
    """Build text atoms from ``segment.text`` timed by the word timestamps.

    Word timings are aligned to occurrences of each word inside the segment
    text, so punctuation present only in ``segment.text`` is preserved and
    still splits cues.  Returns ``None`` when the word list cannot be aligned
    with the text (the caller then falls back to the word texts themselves).
    """

    normalized_text = " ".join(segment.text.split())
    if not normalized_text:
        return None
    cleaned = _normalize_words(words, segment)
    if not cleaned:
        return None

    spans: list[tuple[int, int, Word]] = []
    cursor = 0
    for word in cleaned:
        span = _find_word_span(normalized_text, word.text, cursor)
        if span is None:
            return None
        spans.append((span[0], span[1], word))
        cursor = span[1]

    atoms = text_atoms(normalized_text, limits.max_chars_per_line)
    if not atoms or join_atoms(atoms) != normalized_text:
        return None

    atom_ranges: list[tuple[int, int]] = []
    position = 0
    for index, atom in enumerate(atoms):
        if index and atom.space_before:
            position += 1
        start = position
        end = start + len(atom.text)
        atom_ranges.append((start, end))
        position = end

    atom_words: list[int | None] = []
    for atom_start, atom_end in atom_ranges:
        matches = [
            word_index
            for word_index, (span_start, span_end, _) in enumerate(spans)
            if span_start < atom_end and span_end > atom_start
        ]
        if len(matches) > 1:
            return None
        atom_words.append(matches[0] if matches else None)

    timings: list[tuple[int, int] | None] = [None] * len(atoms)
    sources: list[Word | None] = [None] * len(atoms)
    word_atoms: dict[int, list[int]] = {}
    for atom_index, word_index in enumerate(atom_words):
        if word_index is not None:
            word_atoms.setdefault(word_index, []).append(atom_index)

    for word_index, (_, _, word) in enumerate(spans):
        indices = word_atoms.get(word_index)
        if not indices:
            continue
        total_weight = sum(len(atoms[index].text) for index in indices)
        if total_weight <= 0:
            continue
        duration = word.end_ms - word.start_ms
        cumulative = 0
        for order, atom_index in enumerate(indices):
            if order == 0:
                sources[atom_index] = word
            start = word.start_ms + (duration * cumulative) // total_weight
            cumulative += len(atoms[atom_index].text)
            end = word.start_ms + (duration * cumulative) // total_weight
            timings[atom_index] = (start, end)

    last_word_end = segment.start_ms
    has_previous_word = False
    for atom_index, timing in enumerate(timings):
        if timing is not None:
            last_word_end = timing[1]
            has_previous_word = True
            continue
        next_start = last_word_end
        for later_index in range(atom_index + 1, len(timings)):
            later = timings[later_index]
            if later is not None:
                next_start = later[0]
                break
        boundary = last_word_end if has_previous_word else next_start
        timings[atom_index] = (boundary, boundary)

    mapped: list[_TimedAtom] = []
    for index, atom in enumerate(atoms):
        timing = timings[index]
        if timing is None:
            timing = (segment.start_ms, segment.start_ms)
        mapped.append(_TimedAtom(atom, timing[0], timing[1], sources[index]))
    return mapped


def _word_timed_atoms(
    segment: Segment, words: Sequence[Word], max_chars: int
) -> list[_TimedAtom]:
    """Build timed atoms from word timestamps, splitting overlong words."""

    cleaned = _normalize_words(words, segment)
    if not cleaned:
        return []
    atoms = tokens_to_atoms([word.text for word in cleaned], max_chars)
    timed: list[_TimedAtom] = []
    cursor = 0
    for word in cleaned:
        piece_count = max(1, (len(word.text) + max_chars - 1) // max_chars)
        word_atoms = atoms[cursor : cursor + piece_count]
        cursor += piece_count
        total_weight = sum(len(atom.text) for atom in word_atoms)
        if total_weight <= 0:
            continue
        duration = word.end_ms - word.start_ms
        cumulative = 0
        for index, atom in enumerate(word_atoms):
            start = word.start_ms + (duration * cumulative) // total_weight
            cumulative += len(atom.text)
            end = word.start_ms + (duration * cumulative) // total_weight
            source_word = word if index == 0 else None
            timed.append(_TimedAtom(atom, start, end, source_word))
    return timed


def _text_timed_atoms(
    text: str, segment: Segment, limits: DisplayLimits
) -> list[_TimedAtom]:
    """Distribute segment time over text atoms proportionally to length."""

    atoms = text_atoms(text, limits.max_chars_per_line)
    if not atoms:
        return []
    weights = [
        len(atom.text) + (1 if atom.space_before else 0) for atom in atoms
    ]
    total_weight = sum(weights)
    duration = segment.end_ms - segment.start_ms
    timed: list[_TimedAtom] = []
    cumulative = 0
    for atom, weight in zip(atoms, weights, strict=True):
        start = segment.start_ms + (duration * cumulative) // total_weight
        cumulative += weight
        end = segment.start_ms + (duration * cumulative) // total_weight
        timed.append(_TimedAtom(atom, start, end))
    return timed


def _segment_timed_atoms(segment: Segment, limits: DisplayLimits) -> list[_TimedAtom]:
    """Return timed atoms for one segment, preferring word timestamps."""

    if segment.words:
        mapped = _map_words_to_text_atoms(segment, segment.words, limits)
        if mapped:
            return mapped
        timed = _word_timed_atoms(segment, segment.words, limits.max_chars_per_line)
        if timed:
            return timed
    return _text_timed_atoms(segment.text, segment, limits)


def _chunk_timed_atoms(
    timed: Sequence[_TimedAtom], limits: DisplayLimits
) -> list[list[_TimedAtom]]:
    """Group timed atoms into cue chunks respecting all display limits."""

    chunks: list[list[_TimedAtom]] = []
    current: list[_TimedAtom] = []
    current_atoms: list[TextAtom] = []
    current_end = 0

    for item in timed:
        if current:
            would_end = max(current_end, item.end_ms)
            should_break = (
                _ends_with_strong_punct(current[-1].atom.text)
                or item.start_ms - current_end > limits.pause_threshold_ms
                or would_end - current[0].start_ms > limits.max_duration_ms
                or not _fits_atoms([*current_atoms, item.atom], limits)
            )
            if should_break:
                chunks.append(current)
                current = []
                current_atoms = []
            else:
                current.append(item)
                current_atoms.append(item.atom)
                current_end = would_end
                continue
        current.append(item)
        current_atoms.append(item.atom)
        current_end = item.end_ms
    if current:
        chunks.append(current)
    return chunks


def _normalize_piece_timings(
    pieces: Sequence[tuple[int, int, str, tuple[Word, ...]]], limits: DisplayLimits
) -> list[tuple[int, int, str, tuple[Word, ...]]]:
    """Enforce non-overlap, non-retreat, max and min duration on pieces."""

    normalized: list[tuple[int, int, str, tuple[Word, ...]]] = []
    previous_end: int | None = None
    for start_ms, end_ms, text, words in pieces:
        start = max(0, start_ms)
        end = max(end_ms, start)
        if previous_end is not None and start < previous_end:
            shift = previous_end - start
            start += shift
            end += shift
        if end - start > limits.max_duration_ms:
            end = start + limits.max_duration_ms
        if end - start < limits.min_duration_ms:
            end = start + limits.min_duration_ms
        normalized.append((start, end, text, words))
        previous_end = end
    return normalized


def segments_to_cues(
    segments: Sequence[Segment], limits: DisplayLimits
) -> list[Cue]:
    """Convert ASR segments into display-ready cues numbered from 1.

    Segments are processed in start-time order.  Empty segments are skipped,
    word timings drive chunk boundaries when available, and cues are shifted
    forward (never overlapped or reversed) to satisfy the timing limits.
    """

    ordered = sorted(segments, key=lambda segment: (segment.start_ms, segment.end_ms))
    pieces: list[tuple[int, int, str, tuple[Word, ...]]] = []
    for segment in ordered:
        timed = _segment_timed_atoms(segment, limits)
        if not timed:
            continue
        for chunk in _chunk_timed_atoms(timed, limits):
            text = join_atoms([item.atom for item in chunk])
            if not text.strip():
                continue
            words = tuple(
                item.source_word
                for item in chunk
                if item.source_word is not None
            )
            start_ms = chunk[0].start_ms
            end_ms = max(item.end_ms for item in chunk)
            pieces.append((start_ms, end_ms, text, words))

    normalized = _normalize_piece_timings(pieces, limits)
    return [
        Cue(index, start_ms, end_ms, text, words)
        for index, (start_ms, end_ms, text, words) in enumerate(normalized, start=1)
    ]


def _clause_split_atoms(atoms: Sequence[TextAtom]) -> list[tuple[list[TextAtom], bool]]:
    """Split atoms into clauses, marking clauses ending a sentence."""

    clauses: list[tuple[list[TextAtom], bool]] = []
    current: list[TextAtom] = []
    for atom in atoms:
        current.append(atom)
        if _ends_with_clause_punct(atom.text):
            clauses.append((current, _ends_with_strong_punct(atom.text)))
            current = []
    if current:
        clauses.append((current, False))
    return clauses


def _split_atoms_by_fit(
    atoms: Sequence[TextAtom], limits: DisplayLimits
) -> list[list[TextAtom]]:
    """Greedily split atoms into chunks that each fit the display limits."""

    chunks: list[list[TextAtom]] = []
    current: list[TextAtom] = []
    for atom in atoms:
        if current and not _fits_atoms([*current, atom], limits):
            chunks.append(current)
            current = [atom]
        else:
            current.append(atom)
    if current:
        chunks.append(current)
    return chunks


def _split_atoms_into_chunks(
    atoms: Sequence[TextAtom], limits: DisplayLimits
) -> list[list[TextAtom]]:
    """Pack atoms into chunks, preferring punctuation and sentence breaks."""

    chunks: list[list[TextAtom]] = []
    current: list[TextAtom] = []
    for clause, strong in _clause_split_atoms(atoms):
        if current and _fits_atoms([*current, *clause], limits):
            current.extend(clause)
            if strong:
                chunks.append(current)
                current = []
            continue
        if current:
            chunks.append(current)
            current = []
        if _fits_atoms(clause, limits):
            if strong:
                chunks.append(clause)
            else:
                current = list(clause)
            continue
        subchunks = _split_atoms_by_fit(clause, limits)
        for index, subchunk in enumerate(subchunks):
            is_last = index == len(subchunks) - 1
            if strong and is_last:
                chunks.append(subchunk)
            elif is_last:
                current = subchunk
            else:
                chunks.append(subchunk)
    if current:
        chunks.append(current)
    return chunks


def _chunk_weight(chunk: Sequence[TextAtom]) -> int:
    """Display weight of a chunk (its rendered character count)."""

    return len(join_atoms(chunk))


def _split_for_duration(
    chunks: list[list[TextAtom]], target_parts: int
) -> list[list[TextAtom]]:
    """Split the heaviest splittable chunks until *target_parts* is reached."""

    while len(chunks) < target_parts:
        candidates = [
            (index, _chunk_weight(chunk))
            for index, chunk in enumerate(chunks)
            if len(chunk) > 1
        ]
        if not candidates:
            break
        index, _ = max(candidates, key=lambda item: (item[1], -item[0]))
        chunk = chunks[index]
        weights = [
            len(atom.text) + (1 if atom.space_before else 0) for atom in chunk
        ]
        total = sum(weights)
        cumulative = 0
        split_index = 1
        for position, weight in enumerate(weights[:-1], start=1):
            cumulative += weight
            if cumulative * 2 >= total:
                split_index = position
                break
        chunks[index : index + 1] = [chunk[:split_index], chunk[split_index:]]
    return chunks


def _partition_words(
    words: Sequence[Word],
    pieces: Sequence[tuple[int, int, str, tuple[Word, ...]]],
) -> list[tuple[Word, ...]]:
    """Assign each word to the piece with which it overlaps the most."""

    buckets: list[list[Word]] = [[] for _ in pieces]
    for word in words:
        best_index = 0
        best_overlap = -1
        for index, (start_ms, end_ms, _, _) in enumerate(pieces):
            overlap = min(end_ms, word.end_ms) - max(start_ms, word.start_ms)
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        if best_overlap <= 0:
            midpoint = (word.start_ms + word.end_ms) // 2
            best_index = min(
                range(len(pieces)),
                key=lambda index: abs(
                    (pieces[index][0] + pieces[index][1]) // 2 - midpoint
                ),
            )
        buckets[best_index].append(word)
    return [tuple(bucket) for bucket in buckets]


def split_cue_for_display(cue: Cue, limits: DisplayLimits) -> list[Cue]:
    """Reflow one cue into one or more cues that fit *limits*.

    Text is wrapped/ split at punctuation and word boundaries, timing is
    reallocated proportionally to character count, and the resulting pieces
    are non-overlapping, never moving backwards, and respect the min/max
    duration limits (the last piece may extend past the original cue end to
    satisfy the minimum duration).  Pieces are numbered from 1.
    """

    atoms = text_atoms(cue.text, limits.max_chars_per_line)
    if not atoms:
        return []

    chunks = _split_atoms_into_chunks(atoms, limits)
    duration = cue.end_ms - cue.start_ms
    target_parts = 1
    if duration > limits.max_duration_ms:
        target_parts = (duration + limits.max_duration_ms - 1) // limits.max_duration_ms
    chunks = _split_for_duration(chunks, target_parts)

    weights = [max(1, _chunk_weight(chunk)) for chunk in chunks]
    total_weight = sum(weights)
    pieces: list[tuple[int, int, str, tuple[Word, ...]]] = []
    cumulative = 0
    for chunk, weight in zip(chunks, weights, strict=True):
        start_ms = cue.start_ms + (duration * cumulative) // total_weight
        cumulative += weight
        end_ms = cue.start_ms + (duration * cumulative) // total_weight
        pieces.append((start_ms, end_ms, join_atoms(chunk), ()))

    normalized = _normalize_piece_timings(pieces, limits)
    if len(normalized) == 1:
        word_groups = [tuple(cue.words)]
    else:
        word_groups = _partition_words(cue.words, normalized)
    return [
        Cue(index, start_ms, end_ms, text, words)
        for index, ((start_ms, end_ms, text, _), words) in enumerate(
            zip(normalized, word_groups, strict=True), start=1
        )
    ]
