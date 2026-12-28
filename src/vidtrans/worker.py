"""Background worker loop, heartbeat lease and embedded-worker startup."""

from __future__ import annotations

import logging
import signal
import socket
import threading
import time
import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vidtrans.config import Settings
from vidtrans.domain.models import TaskRecord
from vidtrans.infra.db import engine_from_settings, make_session_factory
from vidtrans.infra.migrate import run_migrations
from vidtrans.infra.queue import TaskQueue
from vidtrans.infra.repository import CacheRepository, SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.logging import configure_logging, log_event, set_redaction_secrets
from vidtrans.pipeline.context import PipelineBackend
from vidtrans.pipeline.orchestrator import run_task
from vidtrans.pipeline.runtime import RuntimeBackend
from vidtrans.services.settings_service import SettingsService

LOG = logging.getLogger(__name__)


class HeartbeatThread:
    """Renew a task lease independently of blocking stage work."""

    def __init__(self, repository: TaskRepository, task_id: str, worker_id: str, interval_s: float) -> None:
        self._repository = repository
        self._task_id = task_id
        self._worker_id = worker_id
        self._interval = max(0.1, interval_s)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="task-heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                if not self._repository.heartbeat(self._task_id, self._worker_id):
                    return
            except Exception as exc:  # noqa: BLE001 - keep the heartbeat loop alive
                LOG.exception("heartbeat failed for task %s", self._task_id)
                log_event(
                    "worker.heartbeat.error",
                    level="error",
                    message=f"heartbeat failed for task {self._task_id}",
                    task_id=self._task_id,
                    worker_id=self._worker_id,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


class WorkerLoop:
    """Claim queued tasks one at a time and run the pipeline."""

    def __init__(
        self,
        *,
        settings: Settings,
        repository: TaskRepository,
        queue: TaskQueue,
        backend: PipelineBackend,
        settings_service: SettingsService,
        worker_id: str | None = None,
        poll_interval_s: float | None = None,
        heartbeat_interval_s: float | None = None,
        stale_after_s: float | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.queue = queue
        self.backend = backend
        self.settings_service = settings_service
        self.worker_id = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:12]}"
        self.poll_interval_s = poll_interval_s or settings.worker_poll_interval_s
        self.heartbeat_interval_s = heartbeat_interval_s or settings.heartbeat_interval_s
        self.stale_after_s = stale_after_s or settings.stale_after_s
        self._last_stale_check = 0.0

    def _sweep_stale(self) -> int:
        cutoff = datetime.now(UTC) - timedelta(seconds=self.stale_after_s)
        count = self.repository.requeue_stale(cutoff)
        if count:
            LOG.warning("requeued %s stale task(s)", count)
            log_event(
                "worker.stale_requeued",
                level="warning",
                message=f"requeued {count} stale task(s)",
                worker_id=self.worker_id,
                count=count,
            )
        return count

    def run_once(self) -> TaskRecord | None:
        """Claim and run one task; return the final task record if any."""

        task = self.queue.claim(self.worker_id)
        if task is None:
            return None
        LOG.info("worker %s claimed task %s", self.worker_id, task.id)
        log_event(
            "worker.task.claimed",
            message=f"worker {self.worker_id} claimed task {task.id}",
            task_id=task.id,
            worker_id=self.worker_id,
        )
        heartbeat = HeartbeatThread(
            self.repository, task.id, self.worker_id, self.heartbeat_interval_s
        )
        heartbeat.start()
        try:
            return run_task(
                task,
                backend=self.backend,
                settings=self.settings,
                repository=self.repository,
                settings_service=self.settings_service,
            )
        finally:
            heartbeat.stop()

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        """Poll until stop_event is set, logging start/stop and loop errors."""

        stop = stop_event or threading.Event()
        log_event(
            "worker.start",
            message=f"worker {self.worker_id} started",
            worker_id=self.worker_id,
            poll_interval_s=self.poll_interval_s,
        )
        try:
            self._sweep_stale()
            while not stop.is_set():
                now = time.monotonic()
                if now - self._last_stale_check >= 30:
                    self._last_stale_check = now
                    self._sweep_stale()
                try:
                    result = self.run_once()
                except Exception as exc:  # noqa: BLE001 - never kill the worker loop
                    LOG.exception("worker loop error")
                    log_event(
                        "worker.error",
                        level="error",
                        message=f"worker loop error: {type(exc).__name__}",
                        worker_id=self.worker_id,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    result = None
                if result is None:
                    stop.wait(self.poll_interval_s)
        finally:
            log_event(
                "worker.stop",
                message=f"worker {self.worker_id} stopped",
                worker_id=self.worker_id,
            )


def build_runtime(settings: Settings) -> tuple[sessionmaker[Session], TaskRepository, TaskQueue, SettingsService, RuntimeBackend]:
    """Create shared repositories and the real provider backend."""

    settings.ensure_dirs()
    run_migrations(settings)
    engine = engine_from_settings(settings)
    session_factory = make_session_factory(engine)
    repository = TaskRepository(session_factory)
    queue = TaskQueue(repository, stale_after_s=settings.stale_after_s)
    secret_store = SecretStore.from_settings(settings)
    settings_repo = SettingsRepository(session_factory, secret_store)
    settings_service = SettingsService(settings_repo, settings)
    cache = CacheRepository(session_factory)
    backend = RuntimeBackend(settings, settings_service, cache)
    return session_factory, repository, queue, settings_service, backend


def _register_service_secrets(settings_service: SettingsService) -> None:
    """Best-effort registration of configured provider/cookie secrets for redaction."""

    try:
        set_redaction_secrets(settings_service.secret_values())
    except Exception:  # noqa: BLE001 - missing/broken settings must not stop the worker
        return None


def maybe_start_embedded_worker(app: Any, settings: Settings) -> None:
    """Start a daemon worker thread with the FastAPI app (vidtrans serve)."""

    _, repository, queue, settings_service, backend = build_runtime(settings)
    _register_service_secrets(settings_service)
    worker = WorkerLoop(
        settings=settings,
        repository=repository,
        queue=queue,
        backend=backend,
        settings_service=settings_service,
    )
    stop_event = threading.Event()
    thread = threading.Thread(
        target=worker.run_forever, args=(stop_event,), name="vidtrans-worker", daemon=True
    )
    thread.start()
    app.state.worker = worker
    app.state.worker_thread = thread
    app.state.worker_stop = stop_event

    async def _shutdown() -> None:
        stop_event.set()
        thread.join(timeout=5)

    app.router.on_shutdown.append(_shutdown)


def run_worker_forever(settings: Settings) -> None:
    """Run a standalone worker process until interrupted."""

    configure_logging(settings.log_level, data_dir=settings.data_dir)
    _, repository, queue, settings_service, backend = build_runtime(settings)
    _register_service_secrets(settings_service)
    worker = WorkerLoop(
        settings=settings,
        repository=repository,
        queue=queue,
        backend=backend,
        settings_service=settings_service,
    )
    stop_event = threading.Event()

    def _stop(_signum: int, _frame: Any) -> None:
        stop_event.set()

    for name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, name):
            with suppress(ValueError, OSError):
                signal.signal(getattr(signal, name), _stop)
    try:
        worker.run_forever(stop_event)
    except KeyboardInterrupt:
        stop_event.set()
