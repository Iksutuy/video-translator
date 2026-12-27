"""Caption text cleaning, display limits, CJK detection and line wrapping.

The module owns the readability limits from the design document (about 18 CJK
characters or 42 Latin characters per line, at most 2 lines, cues of at most
7 seconds, a minimum display duration of 1.2 seconds and a 0.6 second pause
threshold) and the pure helpers that other subtitle modules share.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from vidtrans.domain.languages import is_cjk_language
from vidtrans.domain.transcript import Cue

CJK_CHARS_PER_LINE = 18
LATIN_CHARS_PER_LINE = 42
MAX_LINES = 2
MAX_CUE_DURATION_MS = 7000
MIN_CUE_DURATION_MS = 1200
PAUSE_THRESHOLD_MS = 600

# CJK ideographs, kana and Hangul syllables (used for text/language detection).
_CJK_LETTER_RANGES: tuple[tuple[int, int], ...] = (
    (0x3040, 0x30FF),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)

# CJK punctuation and full-width forms count as CJK-like for spacing, but do
# not make a string "CJK text" on their own.
_CJK_LIKE_RANGES: tuple[tuple[int, int], ...] = (
    *_CJK_LETTER_RANGES,
    (0x3000, 0x303F),
    (0xFF00, 0xFFEF),
)

_OPENING_PUNCT = frozenset("([{（「『【《〈“‘")
_ATTACHED_PUNCT = frozenset(",.;:!?)]}%，。、；：！？）】》」』】〉”’…")


@dataclass(frozen=True, slots=True)
class DisplayLimits:
    """Readability limits for one subtitle language."""

    max_chars_per_line: int = LATIN_CHARS_PER_LINE
    max_lines: int = MAX_LINES
    max_duration_ms: int = MAX_CUE_DURATION_MS
    min_duration_ms: int = MIN_CUE_DURATION_MS
    pause_threshold_ms: int = PAUSE_THRESHOLD_MS

    def __post_init__(self) -> None:
        if self.max_chars_per_line < 1:
            raise ValueError("max_chars_per_line must be >= 1")
        if self.max_lines < 1:
            raise ValueError("max_lines must be >= 1")
        if self.max_duration_ms < 1:
            raise ValueError("max_duration_ms must be >= 1")
        if self.min_duration_ms < 0:
            raise ValueError("min_duration_ms must be >= 0")
        if self.min_duration_ms > self.max_duration_ms:
            raise ValueError("min_duration_ms must be <= max_duration_ms")
        if self.pause_threshold_ms < 0:
            raise ValueError("pause_threshold_ms must be >= 0")


@dataclass(frozen=True, slots=True)
class TextAtom:
    """An unbreakable piece of caption text with its leading-space flag."""

    text: str
    space_before: bool = False


def _is_cjk_letter(char: str) -> bool:
    """Return whether one character is a CJK ideograph, kana or Hangul."""

    codepoint = ord(char)
    return any(low <= codepoint <= high for low, high in _CJK_LETTER_RANGES)


def _is_cjk_like(char: str) -> bool:
    """Return whether one character is CJK text or CJK/full-width punctuation."""

    codepoint = ord(char)
    return any(low <= codepoint <= high for low, high in _CJK_LIKE_RANGES)


def is_cjk_text(text: str) -> bool:
    """Return whether *text* contains any CJK ideograph, kana or Hangul."""

    return any(_is_cjk_letter(char) for char in text)


def _cjk_language_code(code: str | None) -> bool:
    """Return whether a language code (base or regional) is CJK."""

    if not code:
        return False
    normalized = code.strip()
    if not normalized:
        return False
    if is_cjk_language(normalized):
        return True
    base = normalized.replace("_", "-").split("-", 1)[0].lower()
    return base in {"zh", "ja", "ko"}


def limits_for_language(code: str | None) -> DisplayLimits:
    """Return display limits for a language code.

    Chinese, Japanese and Korean use the narrower CJK line width; every other
    or unknown language uses the Latin width.
    """

    if _cjk_language_code(code):
        return DisplayLimits(max_chars_per_line=CJK_CHARS_PER_LINE)
    return DisplayLimits(max_chars_per_line=LATIN_CHARS_PER_LINE)


def _tokenize_entries(text: str) -> list[tuple[str, bool]]:
    """Split whitespace-normalised text into ``(token, space_before)`` pairs.

    Latin words stay whole, CJK characters are separate tokens, closing
    punctuation attaches to the preceding token and opening punctuation
    attaches to the following token.  Original single spaces between tokens
    are preserved through ``space_before`` while runs of whitespace collapse.
    """

    normalized = " ".join(text.split())
    entries: list[tuple[str, bool]] = []
    buffer = ""
    buffer_space = False
    has_buffer = False
    prefix = ""
    prefix_space = False
    pending_space = False

    def flush_buffer() -> None:
        nonlocal buffer, has_buffer
        if has_buffer:
            entries.append((buffer, buffer_space))
            buffer = ""
            has_buffer = False

    for char in normalized:
        if char == " ":
            flush_buffer()
            pending_space = True
            continue
        if char in _OPENING_PUNCT:
            flush_buffer()
            if not prefix:
                prefix_space = pending_space
            prefix += char
            pending_space = False
            continue
        if _is_cjk_letter(char):
            flush_buffer()
            token_space = prefix_space if prefix else pending_space
            entries.append((prefix + char, token_space))
            prefix = ""
            prefix_space = False
            pending_space = False
            continue
        if _is_closing_punct(char):
            if has_buffer:
                buffer += char
            elif prefix:
                prefix += char
            elif entries:
                last_text, last_space = entries[-1]
                entries[-1] = (last_text + char, last_space)
                pending_space = False
            else:
                prefix = char
                prefix_space = pending_space
                pending_space = False
            continue
        if not has_buffer:
            if prefix:
                buffer = prefix
                buffer_space = prefix_space
                prefix = ""
                prefix_space = False
            else:
                buffer = ""
                buffer_space = pending_space
                pending_space = False
            has_buffer = True
        buffer += char

    flush_buffer()
    if prefix:
        entries.append((prefix, prefix_space))
    if entries:
        first_text, _ = entries[0]
        entries[0] = (first_text, False)
    return entries


def _is_closing_punct(char: str) -> bool:
    """Return whether *char* is punctuation that attaches to the left token."""

    return char in _ATTACHED_PUNCT or 0x3000 <= ord(char) <= 0x303F


def _needs_space(previous: str, upcoming: str) -> bool:
    """Decide whether two word tokens need a separating space when joined."""

    if not previous or not upcoming:
        return False
    if upcoming[0] in _ATTACHED_PUNCT:
        return False
    if previous[-1] in _OPENING_PUNCT:
        return False
    return not (_is_cjk_like(previous[-1]) and _is_cjk_like(upcoming[0]))


def _entries_to_atoms(
    entries: Sequence[tuple[str, bool]], max_chars: int
) -> list[TextAtom]:
    """Convert tokens into atoms, hard-splitting tokens longer than a line."""

    atoms: list[TextAtom] = []
    for text, space_before in entries:
        if not text:
            continue
        if len(text) <= max_chars:
            atoms.append(TextAtom(text, space_before))
            continue
        first = True
        for offset in range(0, len(text), max_chars):
            piece = text[offset : offset + max_chars]
            atoms.append(TextAtom(piece, space_before if first else False))
            first = False
    return atoms


def text_atoms(text: str, max_chars: int = LATIN_CHARS_PER_LINE) -> list[TextAtom]:
    """Tokenise *text* into breakable atoms, hard-splitting overlong words."""

    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    return _entries_to_atoms(_tokenize_entries(text), max_chars)


def tokens_to_atoms(tokens: Sequence[str], max_chars: int) -> list[TextAtom]:
    """Build atoms from pre-tokenised word strings (for example ASR words).

    Spacing between word tokens is inferred: CJK neighbours and attached
    punctuation join without a space, Latin words are separated by one.
    """

    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    entries: list[tuple[str, bool]] = []
    previous = ""
    for raw in tokens:
        token = " ".join(raw.split())
        if not token:
            continue
        entries.append((token, _needs_space(previous, token) if previous else False))
        previous = token
    return _entries_to_atoms(entries, max_chars)


def join_atoms(atoms: Sequence[TextAtom]) -> str:
    """Render atoms back to text using their ``space_before`` flags."""

    parts: list[str] = []
    for atom in atoms:
        if not atom.text:
            continue
        if parts and atom.space_before:
            parts.append(" ")
        parts.append(atom.text)
    return "".join(parts)


def wrap_atoms(
    atoms: Sequence[TextAtom], max_chars: int, max_lines: int
) -> list[str]:
    """Greedy-wrap atoms into at most *max_lines* lines of *max_chars*.

    Words are never split between lines unless a single atom is longer than a
    whole line.  When the text needs more than *max_lines* lines the remaining
    atoms are appended to the last line instead of being dropped; every
    returned line is non-empty.
    """

    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if max_lines < 1:
        raise ValueError("max_lines must be >= 1")

    lines: list[list[TextAtom]] = [[]]
    for atom in atoms:
        if not atom.text:
            continue
        current = lines[-1]
        if current:
            candidate_width = len(join_atoms([*current, atom]))
            if candidate_width > max_chars:
                if len(lines) < max_lines:
                    lines.append([atom])
                else:
                    current.append(atom)
                continue
        current.append(atom)
    return [join_atoms(line) for line in lines if line]


def wrap_text(text: str, max_chars: int, max_lines: int) -> list[str]:
    """Wrap *text* into at most *max_lines* lines of *max_chars* characters.

    CJK text may break between characters; Latin text breaks at whitespace so
    words stay intact.  Returns an empty list for empty/whitespace-only input.
    """

    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if max_lines < 1:
        raise ValueError("max_lines must be >= 1")
    atoms = text_atoms(text, max_chars)
    if not atoms:
        return []
    return wrap_atoms(atoms, max_chars, max_lines)


def _caption_lines(text: str) -> list[str]:
    """Normalise a cue's text into non-empty, consecutive-deduped lines."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw in normalized.split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        if lines and lines[-1] == line:
            continue
        lines.append(line)
    return lines


def _rolling_overlap(previous: list[str], current: list[str]) -> int:
    """Length of the longest current prefix that repeats a previous suffix."""

    for size in range(min(len(previous), len(current)), 0, -1):
        if previous[-size:] == current[:size]:
            return size
    return 0


def clean_caption_cues(cues: Sequence[Cue]) -> list[Cue]:
    """Clean auto-generated (rolling) captions into displayable cues.

    Removes rolling duplicate lines from consecutive cues, merges identical
    consecutive cues into one longer display interval, drops empty cues,
    trims overlaps, sorts by start time and renumbers cues from 1.
    """

    ordered = sorted(cues, key=lambda cue: (cue.start_ms, cue.end_ms))
    kept: list[Cue] = []
    previous_lines: list[str] = []

    for cue in ordered:
        lines = _caption_lines(cue.text)
        if not lines:
            continue

        overlap = _rolling_overlap(previous_lines, lines)
        remaining = lines[overlap:]
        if remaining:
            pass
        elif kept and cue.start_ms <= kept[-1].end_ms:
            # Exact repeat of the rolling caption: extend the previous cue.
            previous = kept[-1]
            if cue.end_ms > previous.end_ms:
                kept[-1] = replace(previous, end_ms=cue.end_ms)
            continue
        else:
            # Repeated text after a gap may be real speech; keep it.
            remaining = lines

        start_ms = cue.start_ms
        end_ms = cue.end_ms
        if kept:
            previous = kept[-1]
            if start_ms < previous.end_ms:
                if start_ms > previous.start_ms:
                    kept[-1] = replace(previous, end_ms=start_ms)
                else:
                    if end_ms <= previous.end_ms:
                        continue
                    start_ms = previous.end_ms
        if end_ms < start_ms:
            continue

        kept.append(
            Cue(len(kept) + 1, start_ms, end_ms, "\n".join(remaining), cue.words)
        )
        previous_lines = remaining

    return [
        Cue(index, cue.start_ms, cue.end_ms, cue.text, cue.words)
        for index, cue in enumerate(kept, start=1)
    ]
