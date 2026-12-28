"""Worker loop and heartbeat tests."""

from __future__ import annotations

import threading
import time

from tests.fakes import FakeBackend
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.queue import TaskQueue
from vidtrans.infra.repository import SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.services.settings_service import SettingsService
from vidtrans.worker import HeartbeatThread, WorkerLoop


def make_services(session_factory, settings):
    repo = TaskRepository(session_factory)
    queue = TaskQueue(repo, stale_after_s=180)
    settings_service = SettingsService(
        SettingsRepository(session_factory, SecretStore(settings.resolve_secret_key())),
        settings,
    )
    return repo, queue, settings_service


def test_worker_run_once(session_factory, settings) -> None:
    repo, queue, settings_service = make_services(session_factory, settings)
    worker = WorkerLoop(
        settings=settings,
        repository=repo,
        queue=queue,
        backend=FakeBackend(),
        settings_service=settings_service,
        poll_interval_s=0.01,
    )
    assert worker.run_once() is None
    repo.create_task("https://youtu.be/x", "youtube", TaskOptions())
    final = worker.run_once()
    assert final and final.status.value == "succeeded"


def test_heartbeat_thread_renews_lease(session_factory, settings) -> None:
    repo, queue, _ = make_services(session_factory, settings)
    task = repo.create_task("https://youtu.be/x", "youtube", TaskOptions())
    claimed = queue.claim("worker-1")
    assert claimed
    initial = repo.require_task(task.id).heartbeat_at
    heartbeat = HeartbeatThread(repo, task.id, "worker-1", 0.03)
    heartbeat.start()
    try:
        # macOS runners can schedule the first heartbeat noticeably later than
        # the 0.1s minimum interval; poll until the lease visibly advances.
        renewed = None
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            renewed = repo.require_task(task.id).heartbeat_at
            if renewed and initial and renewed > initial:
                break
            time.sleep(0.02)
    finally:
        heartbeat.stop()
    assert renewed and initial and renewed >= initial
    assert renewed > initial


def test_worker_stops_polling(session_factory, settings) -> None:
    repo, queue, settings_service = make_services(session_factory, settings)
    worker = WorkerLoop(
        settings=settings,
        repository=repo,
        queue=queue,
        backend=FakeBackend(),
        settings_service=settings_service,
        poll_interval_s=0.01,
    )
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, args=(stop,), daemon=True)
    thread.start()
    time.sleep(0.1)
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_embedded_worker_stops_on_app_shutdown(session_factory, settings) -> None:
    from fastapi.testclient import TestClient

    from vidtrans.api.app import create_app
    from vidtrans.worker import maybe_start_embedded_worker

    app = create_app(settings, providers=FakeBackend())
    maybe_start_embedded_worker(app, settings)
    stop = app.state.worker_stop
    thread = app.state.worker_thread
    assert thread.is_alive()
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert not stop.is_set()
    assert stop.is_set()
    thread.join(timeout=3)
    assert not thread.is_alive()
