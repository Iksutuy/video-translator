"""Logging helpers with secret redaction."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(api[_-]?key|token|password|secret|authorization)\s*[:=]\s*([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace known secret values and common secret patterns."""

    result = text
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        result = result.replace(secret, "[REDACTED]")
    result = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=[REDACTED]", result)
    result = _BEARER.sub("Bearer [REDACTED]", result)
    return result


def configure_logging(level: str = "INFO") -> None:
    """Configure process-wide logging to stdout."""

    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=False,
    )


class TaskLogger:
    """Append-only task log with redaction; safe for concurrent writes."""

    def __init__(self, path: Path, secrets: Iterable[str] = ()) -> None:
        self.path = path
        self._secrets = tuple(s for s in secrets if s)
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, message: str, *, level: str = "INFO") -> None:
        """Write one redacted line to the task log."""

        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        line = f"{stamp} {level} {redact_text(message, self._secrets)}\n"
        with self._lock, self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)

    def info(self, message: str) -> None:
        self.log(message, level="INFO")

    def warning(self, message: str) -> None:
        self.log(message, level="WARNING")

    def error(self, message: str) -> None:
        self.log(message, level="ERROR")

    def tail(self, max_chars: int = 20000) -> str:
        """Return the tail of the log, bounded in characters."""

        if not self.path.exists():
            return ""
        text = self.path.read_text(encoding="utf-8", errors="replace")
        return text[-max_chars:]
