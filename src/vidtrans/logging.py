"""Logging helpers with structured JSONL output and secret redaction."""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import sys
import threading
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar, Token
from datetime import UTC, date, datetime
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

_LOGGER_NAME = "vidtrans"
_LOG_FIELDS_ATTR = "_vidtrans_fields"
_STDOUT_MARKER = "_vidtrans_stdout_handler"
_FILE_MARKER = "_vidtrans_file_handler"
_DEFAULT_LOG_NAME = "app.jsonl"
_DEFAULT_MAX_BYTES = 10 * 1024 * 1024
_DEFAULT_BACKUP_COUNT = 5
_RESERVED_JSON_KEYS = frozenset(
    {"ts", "level", "logger", "event", "message", "request_id", "task_id"}
)
_LOG_RECORD_ATTRS = frozenset(
    {
        *vars(logging.LogRecord("", logging.INFO, "", 0, "", (), None)).keys(),
        "message",
        "asctime",
        "exc_info",
        "exc_text",
        "stack_info",
        "event",
        "request_id",
        "task_id",
        _LOG_FIELDS_ATTR,
    }
)

# Names of credentials that may appear as ``key=value`` / ``"key": "value"``.
_SECRET_KEY_NAMES = (
    r"(?:api[_-]?key|apikey|x-api-key|token|access[_-]?token|refresh[_-]?token|"
    r"password|passwd|pwd|secret|client[_-]?secret|secret[_-]?key|access[_-]?key|"
    r"authorization|proxy-authorization|cookie|session)"
)
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^\s/@:]+):([^\s/@]+)@")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/=-]+)")
_SECRET_ASSIGNMENT = re.compile(
    rf"""(?ix)
    (?P<prefix>["']?{_SECRET_KEY_NAMES}["']?\s*[:=]\s*)
    (?P<value>
        "(?:[^"\\]|\\.)*"
        | '(?:[^'\\]|\\.)*'
        | (?:bearer|basic)\s+\S+
        | [^\s,;}}]+
    )
    """
)
_API_KEY_LIKE = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{6,}\b")
# Presigned download URLs carry credentials in query parameters; scrub the
# values even if a third-party library logs the full URL.
_URL_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:sig|signature|jwt|token|access_token|api[_-]?key|key|se|skoid|"
    r"sktid|skt|ske|sks|skv|x-amz-signature|x-amz-credential|"
    r"x-amz-security-token|x-goog-signature|authorization)=)[^&\s\"'<>]+"
)
# Settings use ``••••`` to mask stored secrets; never echo a masked secret either.
_MASKED_SECRET = re.compile(r"•{2,}")

_REDACTION_LOCK = threading.Lock()
_REDACTION_SECRETS: set[str] = set()
_CONFIGURE_LOCK = threading.Lock()

_REQUEST_ID: ContextVar[str | None] = ContextVar("vidtrans_request_id", default=None)
_TASK_ID: ContextVar[str | None] = ContextVar("vidtrans_task_id", default=None)


def _safe_str(value: Any) -> str:
    """Convert any value to text without ever raising."""

    try:
        return str(value)
    except Exception:  # noqa: BLE001 - logging must never fail on bad __str__
        return "<unserializable>"


def _snapshot_secrets() -> list[str]:
    with _REDACTION_LOCK:
        return list(_REDACTION_SECRETS)


def set_redaction_secrets(secrets: Iterable[str]) -> None:
    """Replace the process-wide set of known secret values.

    Args:
        secrets: Secret strings (API keys, cookies, tokens) to scrub. Empty or
            non-string values are ignored.

    Side effects:
        Replaces the global registry used by :func:`redact_text`, the JSON
        formatters and :class:`TaskLogger`.
    """

    clean = {secret for secret in secrets if isinstance(secret, str) and secret}
    with _REDACTION_LOCK:
        _REDACTION_SECRETS.clear()
        _REDACTION_SECRETS.update(clean)


def register_redaction_secrets(secrets: Iterable[str]) -> None:
    """Add secret values to the process-wide redaction registry.

    Args:
        secrets: Additional secret strings to scrub from logs and messages.

    Side effects:
        Extends the global registry; existing registered secrets stay active.
    """

    clean = {secret for secret in secrets if isinstance(secret, str) and secret}
    with _REDACTION_LOCK:
        _REDACTION_SECRETS.update(clean)


def _collect_secrets(secrets: Iterable[str]) -> list[str]:
    """Return all known secrets plus explicit ones, longest first."""

    combined = set(_snapshot_secrets())
    combined.update(secret for secret in secrets if isinstance(secret, str) and secret)
    return sorted(combined, key=len, reverse=True)


def _redact_assignment(match: re.Match[str]) -> str:
    """Replace the value part of a credential assignment while keeping its shape."""

    prefix = match.group("prefix")
    value = match.group("value")
    if value[:1] in {'"', "'"}:
        quote = value[0]
        return f"{prefix}{quote}[REDACTED]{quote}"
    if value.lower().startswith(("bearer ", "basic ")):
        scheme = value.split(None, 1)[0]
        return f"{prefix}{scheme} [REDACTED]"
    return f"{prefix}[REDACTED]"


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace known secret values and common credential patterns.

    Args:
        text: Input text such as a log message, field value or error detail.
        secrets: Additional secret values supplied by the caller. The global
            registry is always applied as well.

    Returns:
        Text with registered/known secrets, URL credentials, Bearer/Basic
        tokens, API-key-like tokens and credential assignments (including
        already masked values such as ``api_key=••••``) replaced by
        ``[REDACTED]``.
    """

    result = text if isinstance(text, str) else _safe_str(text)
    for secret in _collect_secrets(secrets):
        result = result.replace(secret, "[REDACTED]")
    result = _MASKED_SECRET.sub("[REDACTED]", result)
    result = _URL_USERINFO.sub(r"\1***@", result)
    result = _URL_QUERY_SECRET.sub(r"\1[REDACTED]", result)
    result = _BEARER.sub(r"\1 [REDACTED]", result)
    result = _SECRET_ASSIGNMENT.sub(_redact_assignment, result)
    result = _API_KEY_LIKE.sub("[REDACTED]", result)
    return result


def _sanitize_value(
    value: Any,
    secrets: Sequence[str],
    *,
    depth: int = 0,
    seen: frozenset[int] = frozenset(),
) -> Any:
    """Convert a field value to a JSON-safe, redacted representation."""

    try:
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            return redact_text(value, secrets)
        if isinstance(value, (bytes, bytearray, memoryview)):
            return redact_text(bytes(value).decode("utf-8", errors="replace"), secrets)
        if isinstance(value, Enum):
            return _sanitize_value(value.value, secrets, depth=depth, seen=seen)
        if isinstance(value, Path):
            return redact_text(str(value), secrets)
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, UUID):
            return str(value)
        if depth >= 5:
            return redact_text(_safe_str(value), secrets)
        if isinstance(value, Mapping):
            if id(value) in seen:
                return "<recursive>"
            next_seen = seen | {id(value)}
            return {
                redact_text(_safe_str(key), secrets): _sanitize_value(
                    item, secrets, depth=depth + 1, seen=next_seen
                )
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple, set, frozenset)):
            if id(value) in seen:
                return "<recursive>"
            next_seen = seen | {id(value)}
            return [
                _sanitize_value(item, secrets, depth=depth + 1, seen=next_seen)
                for item in value
            ]
        return redact_text(_safe_str(value), secrets)
    except Exception:  # noqa: BLE001 - sanitisation must never fail logging
        return "<unserializable>"


def _iso_utc(timestamp: float) -> str:
    """Format a POSIX timestamp as a UTC ISO-8601 string with milliseconds."""

    return (
        datetime.fromtimestamp(timestamp, tz=UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _coerce_level(level: str | int) -> int:
    """Map a level name or number to a logging level, defaulting to INFO."""

    if isinstance(level, int):
        return level
    value = getattr(logging, str(level).upper(), None)
    return value if isinstance(value, int) else logging.INFO


def set_request_id(value: str | None) -> Token[str | None]:
    """Bind the current request id for structured logs.

    Args:
        value: Request id to bind, or ``None`` to clear it.

    Returns:
        A contextvars token that can be passed to :func:`reset_request_id`.
    """

    return _REQUEST_ID.set(None if value is None else str(value))


def get_request_id() -> str | None:
    """Return the request id bound to the current context, if any."""

    return _REQUEST_ID.get()


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the request id that was active before :func:`set_request_id`."""

    _REQUEST_ID.reset(token)


def set_task_id(value: str | None) -> Token[str | None]:
    """Bind the current task id for structured logs.

    Args:
        value: Task id to bind, or ``None`` to clear it.

    Returns:
        A contextvars token that can be passed to :func:`reset_task_id`.
    """

    return _TASK_ID.set(None if value is None else str(value))


def get_task_id() -> str | None:
    """Return the task id bound to the current context, if any."""

    return _TASK_ID.get()


def reset_task_id(token: Token[str | None]) -> None:
    """Restore the task id that was active before :func:`set_task_id`."""

    _TASK_ID.reset(token)


def log_event(
    event: str,
    *,
    level: str = "info",
    message: str = "",
    **fields: Any,
) -> None:
    """Emit one structured log event; safe to call from anywhere.

    Args:
        event: Stable dotted event name, e.g. ``"http.request"`` or
            ``"provider.asr.start"``.
        level: Logging level name (case-insensitive) or numeric level.
        message: Human-readable summary. Defaults to the event name.
        **fields: Extra JSON fields stored at the top level of the record;
            values are sanitised, converted to JSON-safe types and redacted.
            ``request_id``/``task_id`` may be passed explicitly to override
            the context values.

    Side effects:
        Writes through the standard logging tree to the configured handlers
        (stdout and, when configured, the rotating JSONL file). Never raises.
    """

    try:
        record_fields = dict(fields)
        explicit_request_id = record_fields.pop("request_id", None)
        explicit_task_id = record_fields.pop("task_id", None)
        request_id = (
            explicit_request_id if explicit_request_id is not None else get_request_id()
        )
        task_id = explicit_task_id if explicit_task_id is not None else get_task_id()
        secrets = _snapshot_secrets()
        sanitized = {
            str(key): _sanitize_value(value, secrets)
            for key, value in record_fields.items()
        }
        text = str(message) if message else str(event)
        logging.getLogger(_LOGGER_NAME).log(
            _coerce_level(level),
            "%s",
            redact_text(text, secrets),
            extra={
                "event": str(event),
                "request_id": request_id,
                "task_id": task_id,
                _LOG_FIELDS_ATTR: sanitized,
            },
        )
    except Exception:  # noqa: BLE001 - logging must never break callers
        return None


@contextmanager
def operation(event: str, *, message: str = "", level: str = "info", **fields: Any) -> Iterator[None]:
    """Log start/end/error events with duration for a block of work.

    Args:
        event: Base event name; emits ``<event>.start``, ``<event>.end`` and,
            when the block raises, ``<event>.error`` before re-raising.
        message: Optional summary used for the start/end events.
        level: Level used for start/end events (errors always use ``error``).
        **fields: Extra fields attached to every emitted event.

    Yields:
        Nothing; the wrapped block's exception propagates unchanged.
    """

    started = time.perf_counter()
    base_fields = dict(fields)
    log_event(
        f"{event}.start",
        level=level,
        message=message or f"{event} started",
        **base_fields,
    )
    try:
        yield
    except BaseException as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        log_event(
            f"{event}.error",
            level="error",
            message=f"{event} failed: {type(exc).__name__}",
            **{
                **base_fields,
                "duration_ms": duration_ms,
                "error_type": type(exc).__name__,
                "error": _safe_str(exc),
            },
        )
        raise
    else:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        log_event(
            f"{event}.end",
            level=level,
            message=message or f"{event} finished",
            **{**base_fields, "duration_ms": duration_ms},
        )


class JsonLogFormatter(logging.Formatter):
    """Format each log record as one redacted JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Return one JSON line with standard fields and redacted extras."""

        try:
            payload: dict[str, Any] = {
                "ts": _iso_utc(record.created),
                "level": record.levelname,
                "logger": record.name,
                "event": str(getattr(record, "event", "") or ""),
                "message": redact_text(record.getMessage()),
                "request_id": getattr(record, "request_id", None) or get_request_id(),
                "task_id": getattr(record, "task_id", None) or get_task_id(),
            }
            fields = getattr(record, _LOG_FIELDS_ATTR, None)
            if isinstance(fields, Mapping):
                for key, value in fields.items():
                    if str(key) not in _RESERVED_JSON_KEYS:
                        payload[str(key)] = _sanitize_value(value, _snapshot_secrets())
            for key, value in record.__dict__.items():
                if key in _LOG_RECORD_ATTRS or key.startswith("_"):
                    continue
                payload[key] = _sanitize_value(value, _snapshot_secrets())
            if record.exc_info:
                payload["exception"] = redact_text(self.formatException(record.exc_info))
            if record.stack_info:
                payload["stack"] = redact_text(self.formatStack(record.stack_info))
            return json.dumps(payload, ensure_ascii=False, default=_safe_str)
        except Exception:  # noqa: BLE001 - a formatter failure must not break logging
            fallback = {
                "ts": _iso_utc(record.created),
                "level": record.levelname,
                "logger": record.name,
                "event": str(getattr(record, "event", "") or ""),
                "message": redact_text(_safe_str(getattr(record, "msg", ""))),
                "request_id": getattr(record, "request_id", None) or get_request_id(),
                "task_id": getattr(record, "task_id", None) or get_task_id(),
            }
            return json.dumps(fallback, ensure_ascii=False, default=_safe_str)


class _RedactingFormatter(logging.Formatter):
    """Human-readable formatter that still scrubs secrets from stdout logs."""

    def format(self, record: logging.LogRecord) -> str:
        """Format the record and redact any known secrets."""

        try:
            text = super().format(record)
        except Exception:  # noqa: BLE001 - formatting must not break logging
            text = f"{record.levelname} {record.name}: {_safe_str(getattr(record, 'msg', ''))}"
        return redact_text(text)


def _remove_managed_handlers(root: logging.Logger) -> None:
    """Remove and close handlers installed by a previous configure_logging call."""

    for handler in list(root.handlers):
        if getattr(handler, _STDOUT_MARKER, False) or getattr(handler, _FILE_MARKER, False):
            root.removeHandler(handler)
            with suppress(Exception):
                handler.close()


def configure_logging(
    level: str = "INFO",
    *,
    data_dir: Path | str | None = None,
    log_name: str = _DEFAULT_LOG_NAME,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    backup_count: int = _DEFAULT_BACKUP_COUNT,
) -> None:
    """Configure process-wide logging to stdout and an optional rotating JSONL file.

    Args:
        level: Log level name (case-insensitive) or numeric level.
        data_dir: Application data directory. When provided, logs are written to
            ``<data_dir>/logs/<log_name>`` through a ``RotatingFileHandler``.
        log_name: File name inside the logs directory (default ``app.jsonl``).
        max_bytes: Maximum size of one JSONL file before rotation.
        backup_count: Number of rotated files to keep (``app.jsonl.1`` ...).

    Side effects:
        Replaces previously installed vidtrans stdout/file handlers so repeated
        calls are idempotent. Other handlers (e.g. test capture handlers) are
        left untouched. File-handler setup failures fall back to stdout only.
    """

    numeric = _coerce_level(level)
    with _CONFIGURE_LOCK:
        root = logging.getLogger()
        _remove_managed_handlers(root)
        root.setLevel(numeric)
        # httpx logs full request URLs at INFO, including presigned asset URLs;
        # our own structured events cover provider/download operations instead.
        for noisy in ("httpx", "httpcore", "httpx2"):
            logging.getLogger(noisy).setLevel(max(numeric, logging.WARNING))

        stdout_handler = logging.StreamHandler(sys.stdout)
        stdout_handler.setLevel(numeric)
        stdout_handler.setFormatter(
            _RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        setattr(stdout_handler, _STDOUT_MARKER, True)
        root.addHandler(stdout_handler)

        if data_dir is None:
            return
        safe_name = Path(str(log_name)).name or _DEFAULT_LOG_NAME
        try:
            logs_dir = Path(data_dir).expanduser() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_path = logs_dir / safe_name
            file_handler = logging.handlers.RotatingFileHandler(
                log_path,
                maxBytes=max(0, int(max_bytes)),
                backupCount=max(0, int(backup_count)),
                encoding="utf-8",
            )
            file_handler.setLevel(numeric)
            file_handler.setFormatter(JsonLogFormatter())
            setattr(file_handler, _FILE_MARKER, True)
            root.addHandler(file_handler)
        except OSError:
            # Logging must not prevent the application from starting.
            return None
    return None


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
