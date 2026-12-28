"""Tests for structured JSONL logging, redaction and context helpers."""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vidtrans.logging import (
    TaskLogger,
    configure_logging,
    get_request_id,
    get_task_id,
    log_event,
    operation,
    redact_text,
    register_redaction_secrets,
    set_redaction_secrets,
    set_request_id,
    set_task_id,
)


@pytest.fixture(autouse=True)
def _reset_logging_state() -> Iterator[None]:
    """Keep the global redaction registry and handlers isolated per test."""

    set_redaction_secrets([])
    set_request_id(None)
    set_task_id(None)
    yield
    set_redaction_secrets([])
    set_request_id(None)
    set_task_id(None)
    configure_logging("INFO", data_dir=None)


def _configure(tmp_path: Path, **kwargs: object) -> Path:
    data_dir = tmp_path / "data"
    configure_logging("DEBUG", data_dir=data_dir, **kwargs)
    log_name = str(kwargs.get("log_name", "app.jsonl"))
    return data_dir / "logs" / log_name


def _read_events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_configure_logging_attaches_rotating_jsonl_and_stdout(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    root = logging.getLogger()
    file_handlers = [
        handler
        for handler in root.handlers
        if isinstance(handler, logging.handlers.RotatingFileHandler)
        and Path(handler.baseFilename) == log_path.resolve()
    ]
    assert len(file_handlers) == 1
    handler = file_handlers[0]
    assert handler.maxBytes == 10 * 1024 * 1024
    assert handler.backupCount == 5
    stdout_handlers = [
        item
        for item in root.handlers
        if isinstance(item, logging.StreamHandler)
        and not isinstance(item, logging.FileHandler)
        and getattr(item, "stream", None) is sys.stdout
    ]
    assert len(stdout_handlers) == 1


def test_configure_logging_is_backward_compatible_and_removes_file_handler(
    tmp_path: Path,
) -> None:
    log_path = _configure(tmp_path)
    configure_logging("INFO")
    root = logging.getLogger()
    assert not [
        handler
        for handler in root.handlers
        if isinstance(handler, logging.handlers.RotatingFileHandler)
        and Path(handler.baseFilename) == log_path.resolve()
    ]
    before = log_path.read_text(encoding="utf-8")
    log_event("after-reconfigure", message="stdout only")
    assert log_path.read_text(encoding="utf-8") == before


def test_configure_logging_avoids_duplicate_handlers(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    configure_logging("DEBUG", data_dir=data_dir)
    configure_logging("DEBUG", data_dir=data_dir)
    log_path = data_dir / "logs" / "app.jsonl"
    root = logging.getLogger()
    file_handlers = [
        handler
        for handler in root.handlers
        if isinstance(handler, logging.handlers.RotatingFileHandler)
        and Path(handler.baseFilename) == log_path.resolve()
    ]
    assert len(file_handlers) == 1
    stdout_handlers = [
        item
        for item in root.handlers
        if isinstance(item, logging.StreamHandler)
        and not isinstance(item, logging.FileHandler)
        and getattr(item, "stream", None) is sys.stdout
    ]
    assert len(stdout_handlers) == 1

    log_event("once", message="only once")
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_configure_logging_rotates_bounded_files(tmp_path: Path) -> None:
    log_path = _configure(tmp_path, max_bytes=250, backup_count=2)
    for index in range(24):
        log_event("rotate", message="x" * 100, index=index)
    logs_dir = log_path.parent
    assert log_path.exists()
    assert (logs_dir / "app.jsonl.1").exists()
    assert not (logs_dir / "app.jsonl.3").exists()
    for path in (log_path, logs_dir / "app.jsonl.1"):
        lines = path.read_text(encoding="utf-8").splitlines()
        assert lines
        for line in lines:
            event = json.loads(line)
            assert event["event"] == "rotate"
            assert "index" in event


def test_json_formatter_fields_and_utc_timestamp(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    set_request_id("req-abc")
    set_task_id("task-xyz")
    log_event(
        "demo.event",
        message="hello",
        count=3,
        ok=True,
        nested={"a": [1, "x"]},
        nothing=None,
    )
    events = _read_events(log_path)
    assert len(events) == 1
    event = events[0]
    assert {"ts", "level", "logger", "event", "message", "request_id", "task_id"} <= set(event)
    assert event["level"] == "INFO"
    assert event["logger"] == "vidtrans"
    assert event["event"] == "demo.event"
    assert event["message"] == "hello"
    assert event["request_id"] == "req-abc"
    assert event["task_id"] == "task-xyz"
    assert event["count"] == 3
    assert event["ok"] is True
    assert event["nested"] == {"a": [1, "x"]}
    assert event["nothing"] is None
    stamp = datetime.fromisoformat(str(event["ts"]).replace("Z", "+00:00"))
    assert stamp.tzinfo is not None
    assert stamp.utcoffset() == timedelta(0)
    assert abs((datetime.now(UTC) - stamp).total_seconds()) < 60


def test_plain_logger_records_are_json_lines_with_extras(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    logger = logging.getLogger("vidtrans.test")
    logger.setLevel(logging.DEBUG)
    logger.info("plain message", extra={"custom": "value"})
    events = _read_events(log_path)
    assert len(events) == 1
    event = events[0]
    assert event["event"] == ""
    assert event["message"] == "plain message"
    assert event["logger"] == "vidtrans.test"
    assert event["custom"] == "value"
    assert event["request_id"] is None
    assert event["task_id"] is None


def test_log_event_redacts_registered_secrets_and_structured_fields(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    register_redaction_secrets(["topsecret-value", "second-secret"])
    log_event(
        "secure.event",
        message="token=topsecret-value",
        api_key="second-secret",
        nested={"note": "contains topsecret-value"},
        items=[{"x": "second-secret"}, 5],
    )
    raw = log_path.read_text(encoding="utf-8")
    assert "topsecret-value" not in raw
    assert "second-secret" not in raw
    event = _read_events(log_path)[0]
    assert event["api_key"] == "[REDACTED]"
    assert event["nested"] == {"note": "contains [REDACTED]"}
    assert event["items"] == [{"x": "[REDACTED]"}, 5]

    set_redaction_secrets(["replacement-secret"])
    log_event("one", message="replacement-secret")
    log_event("two", message="topsecret-value")
    events = _read_events(log_path)
    assert events[-2]["message"] == "[REDACTED]"
    assert events[-1]["message"] == "topsecret-value"


def test_redact_text_patterns_bearer_url_credentials_and_masked_values() -> None:
    raw = (
        '{"api_key": "sk-raw-key-123456", '
        '"authorization": "Bearer abc.def.ghi", '
        '"url": "https://alice:pw@host.example/x", '
        '"note": "token=abc"}'
    )
    redacted = redact_text(raw)
    assert "sk-raw-key-123456" not in redacted
    assert "abc.def.ghi" not in redacted
    assert "alice:pw" not in redacted
    assert "token=abc" not in redacted
    assert "[REDACTED]" in redacted
    assert redact_text("api_key=••••") == "api_key=[REDACTED]"
    assert "••••" not in redact_text("secret=••••")
    assert redact_text("masked=••••") == "masked=[REDACTED]"
    assert redact_text("••••") == "[REDACTED]"
    assert redact_text("password=hunter2", ["hunter2"]) == "password=[REDACTED]"
    assert redact_text("Bearer token-value") == "Bearer [REDACTED]"
    signed = "https://cdn.example/x?sp=r&sig=secret-sig&jwt=secret.jwt&foo=keep"
    redacted_url = redact_text(signed)
    assert "secret-sig" not in redacted_url
    assert "secret.jwt" not in redacted_url
    assert "foo=keep" in redacted_url
    assert redacted_url.count("[REDACTED]") == 2


def test_traceback_fields_are_redacted(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    register_redaction_secrets(["sk-exc-secret-123456"])
    logger = logging.getLogger("vidtrans.test")
    try:
        raise RuntimeError("failure with sk-exc-secret-123456")
    except RuntimeError:
        logger.exception("boom")
    events = _read_events(log_path)
    assert len(events) == 1
    event = events[0]
    assert "exception" in event
    assert "RuntimeError" in str(event["exception"])
    assert "Traceback" in str(event["exception"])
    raw = log_path.read_text(encoding="utf-8")
    assert "sk-exc-secret-123456" not in raw
    assert "[REDACTED]" in raw


def test_task_logger_uses_global_registry_and_keeps_tail(tmp_path: Path) -> None:
    register_redaction_secrets(["task-secret-value"])
    task_logger = TaskLogger(tmp_path / "task.log", ["explicit-secret"])
    task_logger.info("leak task-secret-value and explicit-secret")
    text = task_logger.tail()
    assert "task-secret-value" not in text
    assert "explicit-secret" not in text
    assert "[REDACTED]" in text
    assert task_logger.path.exists()
    assert task_logger.tail(max_chars=5) == text[-5:]


def test_log_event_never_raises_on_bad_values(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)

    class BadStr:
        def __str__(self) -> str:
            raise RuntimeError("cannot stringify")

    recursive: dict[str, object] = {}
    recursive["self"] = recursive
    log_event(
        "weird.event",
        level="not-a-real-level",
        message="still works",
        bad=BadStr(),
        recursive=recursive,
        raw_bytes=b"bytes-value",
    )
    events = _read_events(log_path)
    assert len(events) == 1
    event = events[0]
    assert event["event"] == "weird.event"
    assert event["level"] == "INFO"
    assert event["recursive"] == {"self": "<recursive>"}
    assert isinstance(event["bad"], str)


def test_context_helpers_and_operation_context_manager(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    register_redaction_secrets(["sk-op-secret-123456"])
    assert get_request_id() is None
    assert get_task_id() is None
    set_request_id("req-op")
    set_task_id("task-op")
    assert get_request_id() == "req-op"
    assert get_task_id() == "task-op"

    with operation("job.process", job_id="job-1"):
        pass

    with pytest.raises(ValueError), operation("job.fail", job_id="job-2"):
        raise ValueError("bad sk-op-secret-123456")

    events = _read_events(log_path)
    assert [event["event"] for event in events] == [
        "job.process.start",
        "job.process.end",
        "job.fail.start",
        "job.fail.error",
    ]
    for event in events:
        assert event["request_id"] == "req-op"
        assert event["task_id"] == "task-op"
        assert event["job_id"] in {"job-1", "job-2"}
    assert events[1]["duration_ms"] >= 0
    assert events[3]["level"] == "ERROR"
    assert events[3]["error_type"] == "ValueError"
    assert events[3]["duration_ms"] >= 0
    raw = log_path.read_text(encoding="utf-8")
    assert "sk-op-secret-123456" not in raw


def test_concurrent_log_event_writes_valid_json_lines(tmp_path: Path) -> None:
    log_path = _configure(tmp_path)
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def worker(index: int) -> None:
        try:
            barrier.wait()
            for item in range(20):
                log_event("concurrent", message="x", worker=index, item=item)
        except BaseException as exc:  # noqa: BLE001 - surface thread failures
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    events = _read_events(log_path)
    assert len(events) == 120
    assert all(event["event"] == "concurrent" for event in events)
