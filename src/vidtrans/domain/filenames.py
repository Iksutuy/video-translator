"""Cross-platform filename sanitisation.

Windows is the strictest target: reserved device names, trailing dots and
spaces, control characters, path separators and case-insensitive collisions
must all be avoided. The same function is used for local and remote names.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
# Characters that are illegal or unsafe in a file name on at least one target
# platform: `<>:"/\|?*`, C0 controls, DEL and C1 controls.
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]')
_WHITESPACE = re.compile(r"\s+")
_FALLBACK_NAME = "video"


def _is_control(char: str) -> bool:
    """Return True for C0, DEL and C1 control characters."""
    code = ord(char)
    return code < 0x20 or 0x7F <= code <= 0x9F


def _is_windows_reserved(value: str) -> bool:
    """Return True when the first dot-delimited segment is a Windows device name."""
    stem = value.split(".", 1)[0].strip().upper()
    return stem in _WINDOWS_RESERVED


def _clean(value: str) -> str:
    """Normalise Unicode and replace illegal characters, trailing dots/spaces."""
    cleaned = unicodedata.normalize("NFC", value or "")
    cleaned = _ILLEGAL.sub("_", cleaned)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    return cleaned.rstrip(" .")


def _truncate(value: str, max_len: int) -> str:
    """Shorten value to max_len characters, preserving a trailing extension when possible."""
    if len(value) <= max_len:
        return value
    stem, dot, suffix = value.rpartition(".")
    if dot and stem:
        room = max_len - len(suffix) - 1
        if room >= 1:
            trimmed = stem[:room].rstrip(" .")
            if trimmed:
                return f"{trimmed}.{suffix}"
    return value[:max_len].rstrip(" .")


def _fit(value: str, max_len: int) -> str:
    """Fit a cleaned name within max_len and escape Windows reserved device names."""
    fitted = _truncate(value, max_len)
    if _is_windows_reserved(fitted):
        trimmed = _truncate(value, max_len - 1) if max_len > 1 else ""
        if trimmed:
            fitted = f"_{trimmed}"
    return fitted


def sanitize_filename(name: str, *, fallback: str = "video", max_len: int = 160) -> str:
    """Return a filesystem-safe file name (never a path).

    Handles Windows reserved device names (with or without extension), trailing
    dots/spaces, control and illegal characters, Unicode NFC normalisation,
    length limits with extension preservation, and empty-name fallback. The
    fallback itself is sanitised and bounded by max_len.
    """
    if max_len < 1:
        raise ValueError("max_len must be positive")
    value = _clean(name)
    if not value:
        value = _clean(fallback)
    if not value:
        value = _FALLBACK_NAME
    fitted = _fit(value, max_len)
    if not fitted:
        fitted = _fit(_FALLBACK_NAME, max_len)
    return fitted


def sanitize_remote_dir(remote_dir: str) -> str:
    """Normalise a relative remote directory to POSIX form and reject traversal.

    Backslashes are treated as separators, empty and ``.`` segments are dropped,
    each segment is sanitised as a safe file name, and control characters or
    ``..`` segments raise ``ValueError``. An empty directory returns ``""``.
    """
    raw = (remote_dir or "").replace("\\", "/")
    if any(_is_control(char) for char in raw):
        raise ValueError("remote path must not contain control characters")
    raw = raw.strip()
    if not raw:
        return ""
    parts: list[str] = []
    for part in raw.split("/"):
        part = part.strip()
        if not part or part == ".":
            continue
        if part == "..":
            raise ValueError("remote path must not contain '..'")
        parts.append(sanitize_filename(part, fallback="folder", max_len=120))
    return "/".join(parts)


def unique_name_in_dir(directory: Path | str, filename: str) -> str:
    """Avoid case-insensitive collisions by suffixing a counter."""
    folder = Path(directory)
    used = {path.name.casefold() for path in folder.iterdir()} if folder.exists() else set()
    candidate = filename
    stem, dot, suffix = filename.rpartition(".")
    if not dot or not stem:
        stem, suffix = filename, ""
    counter = 2
    while candidate.casefold() in used:
        candidate = f"{stem}-{counter}{('.' + suffix) if suffix else ''}"
        counter += 1
    return candidate
