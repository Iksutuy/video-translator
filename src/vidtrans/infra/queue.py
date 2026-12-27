"""Thin queue facade over the task repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from vidtrans.domain.models import TaskRecord
from vidtrans.infra.repository import TaskRepository


class TaskQueue:
    """Queue operations used by workers.

    SQLite's single-writer semantics plus the repository's atomic UPDATE ...
    RETURNING statement ensure a queued task is claimed once.
    """

    def __init__(self, repository: TaskRepository, *, stale_after_s: float = 180.0) -> None:
        self._repository = repository
        self._stale_after_s = stale_after_s

    def claim(self, worker_id: str) -> TaskRecord | None:
        """Claim the oldest queued task."""

        return self._repository.claim_next(worker_id)

    def heartbeat(self, task_id: str, worker_id: str) -> bool:
        """Refresh the task lease."""

        return self._repository.heartbeat(task_id, worker_id)

    def requeue_stale(self, now: datetime | None = None) -> int:
        """Requeue tasks whose worker stopped renewing its lease."""

        current = now or datetime.now(UTC)
        cutoff = current - timedelta(seconds=self._stale_after_s)
        return self._repository.requeue_stale(cutoff)
