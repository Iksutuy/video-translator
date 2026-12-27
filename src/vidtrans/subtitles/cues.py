"""Parse and write SubRip (SRT) and WebVTT subtitle files.

The parser is intentionally tolerant of real-world caption files: it strips a
UTF-8 BOM, normalises line endings, removes inline markup/entities, skips
WebVTT ``NOTE``/``STYLE``/``REGION`` blocks and renumbers cues contiguously
from 1.  All timestamps are converted to integer milliseconds.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence

from vidtrans.domain.transcript import Cue

_BOM = "\ufeff"

# Inline markup allowed by SRT and WebVTT: <i>, </i>, <b>, <u>, <c.foo>,
# <v Speaker>, <font ...>, plus WebVTT timestamp tags such as <00:00:01.000>.
# Restricting the tag names keeps literal comparisons like "a < b" intact.
_TAG_RE = re.compile(
    r"</?(?:i|b|u|s|c|v|ruby|rt|lang|font|br)(?:\.[^>\s]*)?(?:\s+[^>]*)?>"
    r"|<(?:\d{1,3}:)?\d{2}:\d{2}[.,]\d{3}>",
    re.IGNORECASE,
)

_SRT_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})[,.](\d{3})$")
_VTT_TIME_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{3})$")


def _normalize_newlines(text: str) -> str:
    """Strip a leading BOM and normalise CRLF/CR newlines to LF."""

    if text.startswith(_BOM):
        text = text[len(_BOM) :]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _split_blocks(lines: Sequence[str]) -> list[list[str]]:
    """Group non-blank lines into blocks separated by blank lines."""

    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip() == "":
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _clean_cue_text(lines: Sequence[str]) -> str:
    """Strip inline tags, decode entities and normalise whitespace per line."""

    cleaned: list[str] = []
    for raw in lines:
        without_tags = _TAG_RE.sub("", raw)
        unescaped = html.unescape(without_tags)
        normalized = " ".join(unescaped.split())
        if normalized:
            cleaned.append(normalized)
    return "\n".join(cleaned)


def _parse_srt_timestamp(value: str) -> int:
    """Parse an SRT timestamp (``HH:MM:SS,mmm``) into milliseconds."""

    match = _SRT_TIME_RE.match(value.strip())
    if match is None:
        raise ValueError(f"invalid SRT timestamp: {value!r}")
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"invalid SRT timestamp: {value!r}")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _parse_vtt_timestamp(value: str) -> int:
    """Parse a WebVTT timestamp (``[HH:]MM:SS.mmm``) into milliseconds."""

    match = _VTT_TIME_RE.match(value.strip())
    if match is None:
        raise ValueError(f"invalid WebVTT timestamp: {value!r}")
    raw_hours, minutes_text, seconds_text, millis_text = match.groups()
    hours = int(raw_hours) if raw_hours is not None else 0
    minutes = int(minutes_text)
    seconds = int(seconds_text)
    millis = int(millis_text)
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"invalid WebVTT timestamp: {value!r}")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _parse_srt_timing_line(line: str) -> tuple[int, int]:
    """Parse an SRT timing line, ignoring optional positioning coordinates."""

    if "-->" not in line:
        raise ValueError(f"invalid SRT timing line: {line!r}")
    left, right = line.split("-->", 1)
    end_token = right.split()[0] if right.split() else ""
    return _parse_srt_timestamp(left), _parse_srt_timestamp(end_token)


def _parse_vtt_timing_line(line: str) -> tuple[int, int]:
    """Parse a WebVTT timing line, ignoring cue settings after the end time."""

    if "-->" not in line:
        raise ValueError(f"invalid WebVTT timing line: {line!r}")
    left, right = line.split("-->", 1)
    end_token = right.split()[0] if right.split() else ""
    return _parse_vtt_timestamp(left), _parse_vtt_timestamp(end_token)


def parse_srt(text: str) -> list[Cue]:
    """Parse SubRip text into cues with contiguous 1-based indices.

    Handles BOM, CRLF/CR input, multi-line cue text, inline HTML tags and
    entities.  Blocks without a timing line or without visible text are
    skipped; malformed timing lines raise :class:`ValueError`.
    """

    normalized = _normalize_newlines(text)
    if not normalized.strip():
        return []

    cues: list[Cue] = []
    for block in _split_blocks(normalized.split("\n")):
        timing_index = next(
            (i for i, line in enumerate(block) if "-->" in line), None
        )
        if timing_index is None:
            continue
        start_ms, end_ms = _parse_srt_timing_line(block[timing_index])
        cue_text = _clean_cue_text(block[timing_index + 1 :])
        if not cue_text:
            continue
        cues.append(Cue(len(cues) + 1, start_ms, end_ms, cue_text))
    return cues


def parse_vtt(text: str) -> list[Cue]:
    """Parse WebVTT text into cues with contiguous 1-based indices.

    The ``WEBVTT`` header is required for non-empty input.  ``NOTE``,
    ``STYLE`` and ``REGION`` blocks are ignored, as are cue identifiers and
    cue settings; inline tags and entities are cleaned from cue text.
    """

    normalized = _normalize_newlines(text)
    if not normalized.strip():
        return []

    lines = normalized.split("\n")
    header_index = next((i for i, line in enumerate(lines) if line.strip()), None)
    if header_index is None:
        return []
    header = lines[header_index].strip()
    if not (header == "WEBVTT" or header.startswith(("WEBVTT ", "WEBVTT\t"))):
        raise ValueError("invalid WebVTT: missing WEBVTT header")

    cues: list[Cue] = []
    for block in _split_blocks(lines[header_index + 1 :]):
        first_token = block[0].split(None, 1)[0]
        if first_token in {"NOTE", "STYLE", "REGION"}:
            continue
        timing_index = next(
            (i for i, line in enumerate(block) if "-->" in line), None
        )
        if timing_index is None:
            continue
        start_ms, end_ms = _parse_vtt_timing_line(block[timing_index])
        cue_text = _clean_cue_text(block[timing_index + 1 :])
        if not cue_text:
            continue
        cues.append(Cue(len(cues) + 1, start_ms, end_ms, cue_text))
    return cues


def _format_timestamp(start_ms: int, separator: str) -> str:
    """Format milliseconds as ``HH:MM:SS<sep>mmm`` (hours never wrap)."""

    total = max(0, int(start_ms))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{millis:03d}"


def _cue_text_lines(text: str) -> str:
    """Normalise cue text for serialisation, dropping blank lines."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in normalized.split("\n")]
    return "\n".join(line for line in lines if line)


def write_srt(cues: Sequence[Cue]) -> str:
    """Serialise cues to SRT text with contiguous 1-based indices.

    Empty cues are skipped.  Returns an empty string when nothing is written.
    """

    blocks: list[str] = []
    for cue in cues:
        cue_text = _cue_text_lines(cue.text)
        if not cue_text:
            continue
        number = len(blocks) + 1
        start = _format_timestamp(cue.start_ms, ",")
        end = _format_timestamp(cue.end_ms, ",")
        blocks.append(f"{number}\n{start} --> {end}\n{cue_text}")
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def write_vtt(cues: Sequence[Cue]) -> str:
    """Serialise cues to WebVTT text.

    Empty cues are skipped.  The output always starts with ``WEBVTT`` so an
    empty cue list yields ``"WEBVTT\n"``.
    """

    blocks: list[str] = []
    for cue in cues:
        cue_text = _cue_text_lines(cue.text)
        if not cue_text:
            continue
        start = _format_timestamp(cue.start_ms, ".")
        end = _format_timestamp(cue.end_ms, ".")
        blocks.append(f"{start} --> {end}\n{cue_text}")
    if not blocks:
        return "WEBVTT\n"
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"
