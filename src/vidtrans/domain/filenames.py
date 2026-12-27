"""Cross-platform filename sanitisation.

Windows is the strictest target: reserved device names, trailing dots and
spaces, control characters, path separators and case-insensitive collisions
must all be avoided. The same function is used for local and remote names.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE = re.compile(r"\s+")


def sanitize_filename(name: str, *, fallback: str = "video", max_len: int = 160) -> str:
    """Return a filesystem-safe file name (not a path)."""

    value = unicodedata.normalize("NFC", name or "")
    value = _ILLEGAL.sub("_", value)
    value = _WHITESPACE.sub(" ", value).strip()
    value = value.rstrip(" .")
    if not value:
        value = fallback
    stem = value.split(".", 1)[0].strip().upper()
    if stem in _WINDOWS_RESERVED:
        value = f"_{value}"
    while len(value) > max_len:
        value = value[:-1].rstrip(" .")
    value = value.strip()
    if not value:
        return fallback
    return value


def sanitize_remote_dir(remote_dir: str) -> str:
    """Normalise a relative remote directory and reject traversal."""

    raw = (remote_dir or "").replace("\\", "/").strip()
    if not raw:
        return ""
    parts: list[str] = []
    for part in raw.split("/"):
        part = part.strip()
        if not part or part == ".":
            continue
        if part == "..":
            raise ValueError("remote path must not contain '..'")
        if any(ord(char) < 32 or ord(char) == 127 for char in part):
            raise ValueError("remote path must not contain control characters")
        parts.append(sanitize_filename(part, fallback="folder", max_len=120))
    return str(PurePosixPath(*parts)) if parts else ""


def unique_name_in_dir(directory, filename: str) -> str:
    """Avoid case-insensitive collisions by suffixing a counter."""

    used = {path.name.casefold() for path in directory.iterdir()} if directory.exists() else set()
    candidate = filename
    stem, dot, suffix = filename.rpartition(".")
    if not dot:
        stem, suffix = filename, ""
    counter = 2
    while candidate.casefold() in used:
        candidate = f"{stem}-{counter}{('.' + suffix) if suffix else ''}"
        counter += 1
    return candidate
