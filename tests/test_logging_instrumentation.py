"""Instrumentation tests for task routes, orchestrator and worker events."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeBackend
from vidtrans.api.app import create_app
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.queue import TaskQueue
from vidtrans.infra.repository import SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.logging import (
    configure_logging,
    get_task_id,
    register_redaction_secrets,
    set_redaction_secrets,
    set_request_id,
    set_task_id,
)
from vidtrans.pipeline.orchestrator import run_task
from vidtrans.services.settings_service import SettingsService
from vidtrans.worker import WorkerLoop

YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.fixture(autouse=True)
def _reset_logging_state() -> Iterator[None]:
    set_redaction_secrets([])
    set_request_id(None)
    set_task_id(None)
    yield
    set_redaction_secrets([])
    set_request_id(None)
    set_task_id(None)
    configure_logging("INFO", data_dir=None)


def _read_events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _make_services(session_factory, settings):
    repo = TaskRepository(session_factory)
    queue = TaskQueue(repo, stale_after_s=180)
    settings_service = SettingsService(
        SettingsRepository(session_factory, SecretStore(settings.resolve_secret_key())),
        settings,
    )
    return repo, queue, settings_service


def test_task_routes_log_create_cancel_retry_without_url(settings) -> None:
    app = create_app(settings, providers=FakeBackend())
    configure_logging("DEBUG", data_dir=settings.data_dir)
    client = TestClient(app)

    created = client.post("/api/v1/tasks", json={"url": YOUTUBE})
    assert created.status_code == 201
    task_id = created.json()["id"]
    assert client.post(f"/api/v1/tasks/{task_id}/cancel").status_code == 200
    assert client.post(f"/api/v1/tasks/{task_id}/retry").status_code == 200

    events = _read_events(settings.logs_dir / "app.jsonl")
    by_event = {
        str(event["event"]): event
        for event in events
        if str(event["event"]).startswith("task.")
    }
    assert by_event["task.created"]["task_id"] == task_id
    assert by_event["task.created"]["platform"] == "youtube"
    assert by_event["task.cancel_requested"]["task_id"] == task_id
    assert by_event["task.retried"]["task_id"] == task_id
    assert by_event["task.retried"]["status"] == "queued"
    raw = (settings.logs_dir / "app.jsonl").read_text(encoding="utf-8")
    assert YOUTUBE not in raw


def test_orchestrator_logs_task_and_stage_events(session_factory, settings) -> None:
    configure_logging("DEBUG", data_dir=settings.data_dir)
    repo = TaskRepository(session_factory)
    repo.create_task("https://youtu.be/x", "youtube", TaskOptions())
    task = repo.claim_next("worker-1")
    assert task is not None

    result = run_task(task, backend=FakeBackend(captions=True), settings=settings, repository=repo)
    assert result.status.value == "succeeded"
    assert get_task_id() is None

    events = _read_events(settings.logs_dir / "app.jsonl")
    task_events = [
        event for event in events if str(event["event"]).startswith(("task.", "stage."))
    ]
    assert task_events
    assert task_events[0]["event"] == "task.start"
    assert task_events[0]["task_id"] == task.id
    starts = [event for event in task_events if event["event"] == "stage.start"]
    ends = [event for event in task_events if event["event"] == "stage.end"]
    assert {event["stage"] for event in starts} >= {
        "prepare",
        "download",
        "source",
        "translate",
        "render",
        "upload",
    }
    assert {event["stage"] for event in ends} == {event["stage"] for event in starts}
    for event in ends:
        assert event["status"] == "succeeded"
        assert event["duration_ms"] >= 0
        assert event["task_id"] == task.id
    final = [event for event in task_events if event["event"] == "task.end"][-1]
    assert final["status"] == "succeeded"
    assert final["duration_ms"] >= 0
    assert all(event["task_id"] == task.id for event in task_events)


def test_orchestrator_logs_stage_error_and_failed_task_end(session_factory, settings) -> None:
    configure_logging("DEBUG", data_dir=settings.data_dir)
    repo = TaskRepository(session_factory)
    repo.create_task("https://youtu.be/x", "youtube", TaskOptions())
    task = repo.claim_next("worker-1")
    assert task is not None
    backend = FakeBackend(captions=True)
    backend.fail_render = True

    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status.value == "failed"

    events = _read_events(settings.logs_dir / "app.jsonl")
    errors = [event for event in events if event["event"] == "stage.error"]
    assert len(errors) == 1
    error = errors[0]
    assert error["level"] == "ERROR"
    assert error["stage"] == "render"
    assert error["error_code"] == "render_error"
    assert error["error_type"] == "RenderError"
    assert error["duration_ms"] >= 0
    assert error["task_id"] == task.id
    task_ends = [event for event in events if event["event"] == "task.end"]
    assert task_ends
    assert task_ends[-1]["status"] == "failed"
    assert task_ends[-1]["duration_ms"] >= 0


def test_worker_logs_start_stop_claimed_and_errors(session_factory, settings) -> None:
    configure_logging("DEBUG", data_dir=settings.data_dir)
    register_redaction_secrets(["sk-worker-secret-123456"])
    repo, queue, settings_service = _make_services(session_factory, settings)
    worker = WorkerLoop(
        settings=settings,
        repository=repo,
        queue=queue,
        backend=FakeBackend(),
        settings_service=settings_service,
        poll_interval_s=0.01,
    )

    repo.create_task("https://youtu.be/x", "youtube", TaskOptions())
    final = worker.run_once()
    assert final is not None
    assert final.status.value == "succeeded"
    stop = threading.Event()
    stop.set()
    worker.run_forever(stop)

    events = _read_events(settings.logs_dir / "app.jsonl")
    claimed = [event for event in events if event["event"] == "worker.task.claimed"]
    assert len(claimed) == 1
    assert claimed[0]["task_id"] == final.id
    assert claimed[0]["worker_id"] == worker.worker_id
    assert any(
        event["event"] == "worker.start" and event["worker_id"] == worker.worker_id
        for event in events
    )
    assert any(
        event["event"] == "worker.stop" and event["worker_id"] == worker.worker_id
        for event in events
    )


def test_worker_loop_error_is_logged_and_redacted(session_factory, settings) -> None:
    configure_logging("DEBUG", data_dir=settings.data_dir)
    register_redaction_secrets(["sk-worker-secret-123456"])
    repo, _queue, settings_service = _make_services(session_factory, settings)
    stop = threading.Event()

    class _ExplodingQueue:
        def claim(self, worker_id: str):
            stop.set()
            raise RuntimeError("claim failed sk-worker-secret-123456")

    worker = WorkerLoop(
        settings=settings,
        repository=repo,
        queue=_ExplodingQueue(),  # type: ignore[arg-type]
        backend=FakeBackend(),
        settings_service=settings_service,
        poll_interval_s=0.001,
    )
    worker.run_forever(stop)

    events = _read_events(settings.logs_dir / "app.jsonl")
    errors = [event for event in events if event["event"] == "worker.error"]
    assert len(errors) == 1
    assert errors[0]["level"] == "ERROR"
    assert errors[0]["error_type"] == "RuntimeError"
    assert "sk-worker-secret-123456" not in str(errors[0].get("message", ""))
    raw = (settings.logs_dir / "app.jsonl").read_text(encoding="utf-8")
    assert "sk-worker-secret-123456" not in raw
    assert any(event["event"] == "worker.stop" for event in events)
