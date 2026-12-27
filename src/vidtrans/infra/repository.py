"""Task persistence, settings storage and queue operations."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from vidtrans.domain.errors import NotFoundError
from vidtrans.domain.models import (
    STAGE_ORDER,
    STAGE_WEIGHTS,
    StageName,
    StageRecord,
    StageStatus,
    TaskRecord,
    TaskStatus,
)
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.orm import SettingRow, TaskRow, TaskStageRow, TranslationCacheRow, TtsCacheRow
from vidtrans.infra.secrets import SecretStore


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _task_record(row: TaskRow) -> TaskRecord:
    try:
        options = TaskOptions.model_validate_json(row.options_json)
    except Exception:  # noqa: BLE001 - legacy/corrupt rows should still be visible
        options = TaskOptions()
    return TaskRecord(
        id=row.id,
        source_url=row.source_url,
        platform=row.platform,
        title=row.title,
        duration_s=row.duration_s,
        thumbnail_path=row.thumbnail_path,
        options=options,
        status=TaskStatus(row.status),
        current_stage=row.current_stage,
        progress=row.progress,
        error_code=row.error_code,
        error_message=row.error_message,
        cancel_requested=row.cancel_requested,
        worker_id=row.worker_id,
        heartbeat_at=_utc(row.heartbeat_at),
        attempt=row.attempt,
        artifacts=_loads(row.artifacts_json, {}),
        result=_loads(row.result_json, {}),
        created_at=_utc(row.created_at) or row.created_at,
        started_at=_utc(row.started_at),
        finished_at=_utc(row.finished_at),
    )


def _stage_record(row: TaskStageRow) -> StageRecord:
    return StageRecord(
        task_id=row.task_id,
        name=row.name,
        status=StageStatus(row.status),
        progress=row.progress,
        message=row.message,
        started_at=_utc(row.started_at),
        finished_at=_utc(row.finished_at),
    )


class TaskRepository:
    """Data access for tasks and stages."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    def _overall_progress(self, rows: list[TaskStageRow]) -> float:
        active = [row for row in rows if row.status != StageStatus.SKIPPED.value]
        total = sum(STAGE_WEIGHTS.get(StageName(row.name), 0.0) for row in active)
        if total <= 0:
            return 0.0
        weighted = sum(
            STAGE_WEIGHTS.get(StageName(row.name), 0.0) * max(0.0, min(1.0, row.progress))
            for row in active
        )
        return round(weighted / total, 4)

    def create_task(
        self,
        source_url: str,
        platform: str,
        options: TaskOptions,
        *,
        title: str | None = None,
        duration_s: float | None = None,
        thumbnail_path: str | None = None,
    ) -> TaskRecord:
        now = self._clock()
        task_id = str(uuid.uuid4())
        with self._session_factory() as session, session.begin():
            row = TaskRow(
                id=task_id,
                source_url=source_url,
                platform=platform,
                title=title,
                duration_s=duration_s,
                thumbnail_path=thumbnail_path,
                options_json=options.model_dump_json(),
                status=TaskStatus.QUEUED.value,
                progress=0.0,
                artifacts_json="{}",
                result_json="{}",
                created_at=now,
            )
            session.add(row)
            for stage in STAGE_ORDER:
                session.add(
                    TaskStageRow(
                        task_id=task_id,
                        name=stage.value,
                        status=StageStatus.PENDING.value,
                        progress=0.0,
                        message="",
                    )
                )
            session.flush()
            return _task_record(row)

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._session_factory() as session:
            row = session.get(TaskRow, task_id)
            return _task_record(row) if row else None

    def require_task(self, task_id: str) -> TaskRecord:
        task = self.get_task(task_id)
        if task is None:
            raise NotFoundError(f"task not found: {task_id}")
        return task

    def list_tasks(
        self, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[TaskRecord]:
        with self._session_factory() as session:
            stmt = select(TaskRow).order_by(TaskRow.created_at.desc())
            if status:
                stmt = stmt.where(TaskRow.status == status)
            stmt = stmt.limit(max(1, min(limit, 200))).offset(max(0, offset))
            return [_task_record(row) for row in session.scalars(stmt)]

    def count_tasks(self, *, status: str | None = None) -> int:
        """Count tasks, optionally filtered by status."""

        with self._session_factory() as session:
            stmt = select(func.count()).select_from(TaskRow)
            if status:
                stmt = stmt.where(TaskRow.status == status)
            return int(session.scalar(stmt) or 0)

    def update_task_metadata(
        self,
        task_id: str,
        *,
        title: str | None = None,
        duration_s: float | None = None,
        thumbnail_path: str | None = None,
    ) -> TaskRecord:
        """Fill display metadata discovered during probing/downloading."""

        with self._session_factory() as session, session.begin():
            row = session.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError(f"task not found: {task_id}")
            if title:
                row.title = title
            if duration_s is not None:
                row.duration_s = duration_s
            if thumbnail_path:
                row.thumbnail_path = thumbnail_path
            session.flush()
            return _task_record(row)

    def get_stages(self, task_id: str) -> list[StageRecord]:
        with self._session_factory() as session:
            rows = list(
                session.scalars(select(TaskStageRow).where(TaskStageRow.task_id == task_id))
            )
        order = {stage.value: index for index, stage in enumerate(STAGE_ORDER)}
        rows.sort(key=lambda row: order.get(row.name, 999))
        return [_stage_record(row) for row in rows]

    def claim_next(self, worker_id: str) -> TaskRecord | None:
        now = self._clock()
        statement = text(
            """
            UPDATE tasks
               SET status = :running,
                   worker_id = :worker_id,
                   heartbeat_at = :now,
                   started_at = COALESCE(started_at, :now),
                   error_code = NULL,
                   error_message = NULL,
                   attempt = attempt + 1
             WHERE id = (
                   SELECT id FROM tasks
                    WHERE status = :queued
                    ORDER BY created_at ASC
                    LIMIT 1
             )
            RETURNING id
            """
        )
        with self._session_factory() as session, session.begin():
            result = session.execute(
                statement,
                {
                    "running": TaskStatus.RUNNING.value,
                    "queued": TaskStatus.QUEUED.value,
                    "worker_id": worker_id,
                    "now": now,
                },
            ).first()
            if result is None:
                return None
            row = session.get(TaskRow, result[0])
            return _task_record(row) if row else None

    def heartbeat(self, task_id: str, worker_id: str) -> bool:
        now = self._clock()
        with self._session_factory() as session, session.begin():
            row = session.get(TaskRow, task_id)
            if row is None or row.worker_id != worker_id or row.status != TaskStatus.RUNNING.value:
                return False
            row.heartbeat_at = now
            return True

    def update_stage(
        self,
        task_id: str,
        stage: str,
        status: StageStatus,
        progress: float | None = None,
        message: str = "",
    ) -> None:
        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            stage_row = session.get(TaskStageRow, (task_id, stage))
            if stage_row is None:
                raise NotFoundError(f"stage not found: {stage}")
            stage_row.status = status.value
            if progress is not None:
                stage_row.progress = max(0.0, min(1.0, progress))
            elif status == StageStatus.SUCCEEDED:
                stage_row.progress = 1.0
            stage_row.message = message
            if status == StageStatus.RUNNING and stage_row.started_at is None:
                stage_row.started_at = now
            if status in {
                StageStatus.SUCCEEDED,
                StageStatus.FAILED,
                StageStatus.SKIPPED,
                StageStatus.CANCELLED,
            }:
                stage_row.finished_at = now
            task.current_stage = stage
            session.flush()
            rows = list(
                session.scalars(select(TaskStageRow).where(TaskStageRow.task_id == task_id))
            )
            task.progress = self._overall_progress(rows)

    def complete_task(
        self,
        task_id: str,
        *,
        result: dict[str, Any] | None = None,
        artifacts: dict[str, Any] | None = None,
    ) -> TaskRecord:
        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            task.status = TaskStatus.SUCCEEDED.value
            task.progress = 1.0
            task.current_stage = StageName.FINALIZE.value
            task.finished_at = now
            task.cancel_requested = False
            task.error_code = None
            task.error_message = None
            if result is not None:
                task.result_json = json.dumps(result, ensure_ascii=False)
            if artifacts is not None:
                task.artifacts_json = json.dumps(artifacts, ensure_ascii=False)
            finalize = session.get(TaskStageRow, (task_id, StageName.FINALIZE.value))
            if finalize:
                finalize.status = StageStatus.SUCCEEDED.value
                finalize.progress = 1.0
                finalize.finished_at = now
            session.flush()
            return _task_record(task)

    def fail_task(
        self,
        task_id: str,
        *,
        error_code: str,
        error_message: str,
        stage: str | None = None,
    ) -> TaskRecord:
        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            task.status = TaskStatus.FAILED.value
            task.error_code = error_code
            task.error_message = error_message
            task.finished_at = now
            if stage:
                stage_row = session.get(TaskStageRow, (task_id, stage))
                if stage_row:
                    stage_row.status = StageStatus.FAILED.value
                    stage_row.message = error_message
                    stage_row.finished_at = now
                    task.current_stage = stage
            session.flush()
            return _task_record(task)

    def request_cancel(self, task_id: str) -> TaskRecord:
        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            if task.status == TaskStatus.QUEUED.value:
                task.status = TaskStatus.CANCELLED.value
                task.finished_at = now
            elif task.status == TaskStatus.RUNNING.value:
                task.cancel_requested = True
            session.flush()
            return _task_record(task)

    def mark_cancelled(self, task_id: str) -> TaskRecord:
        """Finalise a running task as cancelled after the worker stops."""

        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            task.status = TaskStatus.CANCELLED.value
            task.cancel_requested = False
            task.finished_at = now
            session.flush()
            return _task_record(task)

    def retry_task(self, task_id: str) -> TaskRecord:
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            if task.status not in {TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}:
                raise ValueError("only failed or cancelled tasks can be retried")
            task.status = TaskStatus.QUEUED.value
            task.cancel_requested = False
            task.error_code = None
            task.error_message = None
            task.finished_at = None
            task.current_stage = None
            task.worker_id = None
            task.heartbeat_at = None
            rows = list(
                session.scalars(select(TaskStageRow).where(TaskStageRow.task_id == task_id))
            )
            for row in rows:
                if row.status in {StageStatus.SUCCEEDED.value, StageStatus.SKIPPED.value}:
                    continue
                row.status = StageStatus.PENDING.value
                row.progress = 0.0
                row.message = ""
                row.started_at = None
                row.finished_at = None
            task.progress = self._overall_progress(rows)
            session.flush()
            return _task_record(task)

    def reset_stages_after(self, task_id: str, stage: str) -> None:
        """Reset every non-skipped stage after ``stage`` back to pending.

        Used when an upstream stage has to run again (for example after an
        artifact was removed or found corrupt), so downstream stages rebuild
        from the fresh upstream output instead of reusing stale artifacts.
        """

        order = {item.value: index for index, item in enumerate(STAGE_ORDER)}
        if stage not in order:
            raise ValueError(f"unknown stage: {stage}")
        cutoff = order[stage]
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            rows = list(
                session.scalars(select(TaskStageRow).where(TaskStageRow.task_id == task_id))
            )
            cleared: set[str] = set()
            for row in rows:
                if order.get(row.name, len(order)) <= cutoff:
                    continue
                if row.status == StageStatus.SKIPPED.value:
                    continue
                row.status = StageStatus.PENDING.value
                row.progress = 0.0
                row.message = ""
                row.started_at = None
                row.finished_at = None
                cleared.add(row.name)
            if task.current_stage in cleared:
                task.current_stage = None
            task.progress = self._overall_progress(rows)
            session.flush()

    def requeue_stale(self, cutoff: datetime) -> int:
        with self._session_factory() as session, session.begin():
            rows = list(
                session.scalars(
                    select(TaskRow).where(
                        TaskRow.status == TaskStatus.RUNNING.value,
                        or_(TaskRow.heartbeat_at.is_(None), TaskRow.heartbeat_at < cutoff),
                    )
                )
            )
            for task in rows:
                task.status = TaskStatus.QUEUED.value
                task.worker_id = None
                task.heartbeat_at = None
                task.current_stage = None
                stage_rows = list(
                    session.scalars(select(TaskStageRow).where(TaskStageRow.task_id == task.id))
                )
                for row in stage_rows:
                    if row.status == StageStatus.RUNNING.value:
                        row.status = StageStatus.PENDING.value
                        row.progress = 0.0
                        row.message = ""
                        row.started_at = None
                        row.finished_at = None
                task.progress = self._overall_progress(stage_rows)
            session.flush()
            return len(rows)

    def touch_started(self, task_id: str) -> None:
        """Ensure started_at is set on claimed tasks."""

        now = self._clock()
        with self._session_factory() as session, session.begin():
            task = session.get(TaskRow, task_id)
            if task and task.started_at is None:
                task.started_at = now


class SettingsRepository:
    """Key/value settings with optional Fernet encryption."""

    def __init__(self, session_factory: sessionmaker[Session], secret_store: SecretStore) -> None:
        self._session_factory = session_factory
        self._secret_store = secret_store

    def set_json(self, key: str, value: Any, *, secret: bool = False) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        stored = self._secret_store.encrypt(payload) if secret else payload
        now = _utcnow()
        with self._session_factory() as session, session.begin():
            row = session.get(SettingRow, key)
            if row is None:
                session.add(SettingRow(key=key, value=stored, is_secret=secret, updated_at=now))
            else:
                row.value = stored
                row.is_secret = secret
                row.updated_at = now

    def get_json(self, key: str, default: Any = None) -> Any:
        with self._session_factory() as session:
            row = session.get(SettingRow, key)
            if row is None:
                return default
            value = self._secret_store.decrypt(row.value) if row.is_secret else row.value
        return _loads(value, default)

    def set_text(self, key: str, value: str, *, secret: bool = False) -> None:
        stored = self._secret_store.encrypt(value) if secret else value
        now = _utcnow()
        with self._session_factory() as session, session.begin():
            row = session.get(SettingRow, key)
            if row is None:
                session.add(SettingRow(key=key, value=stored, is_secret=secret, updated_at=now))
            else:
                row.value = stored
                row.is_secret = secret
                row.updated_at = now

    def get_text(self, key: str, default: str | None = None) -> str | None:
        with self._session_factory() as session:
            row = session.get(SettingRow, key)
            if row is None:
                return default
            return self._secret_store.decrypt(row.value) if row.is_secret else row.value

    def delete(self, key: str) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(SettingRow, key)
            if row:
                session.delete(row)


class CacheRepository:
    """Translation and TTS cache persistence."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_translation(self, key: str) -> str | None:
        with self._session_factory() as session:
            row = session.get(TranslationCacheRow, key)
            return row.text if row else None

    def put_translation(self, key: str, text: str) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(TranslationCacheRow, key)
            if row is None:
                session.add(TranslationCacheRow(cache_key=key, text=text))
            else:
                row.text = text

    def get_tts(self, key: str) -> tuple[str, int] | None:
        with self._session_factory() as session:
            row = session.get(TtsCacheRow, key)
            return (row.audio_path, row.duration_ms) if row else None

    def put_tts(self, key: str, audio_path: str, duration_ms: int) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(TtsCacheRow, key)
            if row is None:
                session.add(
                    TtsCacheRow(cache_key=key, audio_path=audio_path, duration_ms=duration_ms)
                )
            else:
                row.audio_path = audio_path
                row.duration_ms = duration_ms
