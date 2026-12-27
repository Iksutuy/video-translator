"""Task repository, settings and cache tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from vidtrans.domain.models import StageName, StageStatus, TaskStatus
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.orm import SettingRow
from vidtrans.infra.repository import CacheRepository, SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def make_repo(session_factory):
    return TaskRepository(session_factory, clock=FakeClock())


def test_task_stages_and_progress(session_factory) -> None:
    repo = make_repo(session_factory)
    task = repo.create_task("https://youtu.be/x", "youtube", TaskOptions(), title="t")
    assert len(repo.get_stages(task.id)) == 8
    repo.update_stage(task.id, StageName.DOWNLOAD, StageStatus.SUCCEEDED)
    repo.update_stage(task.id, StageName.SOURCE, StageStatus.SUCCEEDED)
    repo.update_stage(task.id, StageName.TTS, StageStatus.SKIPPED)
    current = repo.require_task(task.id)
    assert current.progress == pytest.approx(0.40 / 0.90, abs=1e-4)
    assert current.current_stage == "tts"


def test_claim_once_and_fifo(session_factory) -> None:
    clock = FakeClock()
    repo = TaskRepository(session_factory, clock=clock)
    first = repo.create_task("https://youtu.be/a", "youtube", TaskOptions())
    clock.advance(1)
    second = repo.create_task("https://youtu.be/b", "youtube", TaskOptions())
    claimed = repo.claim_next("worker-1")
    assert claimed and claimed.id == first.id
    claimed2 = repo.claim_next("worker-2")
    assert claimed2 and claimed2.id == second.id
    assert repo.claim_next("worker-2") is None


def test_heartbeat_and_stale_requeue(session_factory) -> None:
    clock = FakeClock()
    repo = TaskRepository(session_factory, clock=clock)
    task = repo.create_task("https://youtu.be/a", "youtube", TaskOptions())
    claimed = repo.claim_next("worker-1")
    assert claimed
    repo.update_stage(task.id, StageName.DOWNLOAD, StageStatus.RUNNING, 0.2)
    clock.advance(10)
    assert repo.heartbeat(task.id, "worker-1") is True
    assert repo.heartbeat(task.id, "wrong") is False
    clock.advance(400)
    cutoff = clock.now - timedelta(seconds=180)
    assert repo.requeue_stale(cutoff) == 1
    requeued = repo.require_task(task.id)
    assert requeued.status == TaskStatus.QUEUED
    stages = {stage.name: stage for stage in repo.get_stages(task.id)}
    assert stages["download"].status == StageStatus.PENDING


def test_failure_and_retry_keeps_success(session_factory) -> None:
    repo = make_repo(session_factory)
    task = repo.create_task("https://youtu.be/a", "youtube", TaskOptions())
    repo.claim_next("w")
    repo.update_stage(task.id, StageName.DOWNLOAD, StageStatus.SUCCEEDED)
    repo.update_stage(task.id, StageName.SOURCE, StageStatus.FAILED, message="asr down")
    repo.fail_task(task.id, error_code="asr_error", error_message="asr down", stage="source")
    assert repo.require_task(task.id).status == TaskStatus.FAILED
    repo.retry_task(task.id)
    retried = repo.require_task(task.id)
    assert retried.status == TaskStatus.QUEUED
    stages = {stage.name: stage for stage in repo.get_stages(task.id)}
    assert stages["download"].status == StageStatus.SUCCEEDED
    assert stages["source"].status == StageStatus.PENDING


def test_cancel_queued_and_running(session_factory) -> None:
    repo = make_repo(session_factory)
    queued = repo.create_task("https://youtu.be/a", "youtube", TaskOptions())
    cancelled = repo.request_cancel(queued.id)
    assert cancelled.status == TaskStatus.CANCELLED
    running_task = repo.create_task("https://youtu.be/b", "youtube", TaskOptions())
    repo.claim_next("w")
    # The first task was cancelled before claim, so second is next.
    repo.claim_next("w")
    requested = repo.request_cancel(running_task.id)
    assert requested.status == TaskStatus.RUNNING
    assert requested.cancel_requested is True


def test_complete_task(session_factory) -> None:
    repo = make_repo(session_factory)
    task = repo.create_task("https://youtu.be/a", "youtube", TaskOptions())
    repo.claim_next("w")
    done = repo.complete_task(task.id, result={"upload": "local"}, artifacts={"output": "x"})
    assert done.status == TaskStatus.SUCCEEDED
    assert done.progress == 1.0
    assert done.result["upload"] == "local"


def test_settings_secret_round_trip(session_factory, settings) -> None:
    store = SettingsRepository(session_factory, SecretStore(settings.resolve_secret_key()))
    store.set_json("llm", {"api_key": "sk-secret", "model": "m"}, secret=True)
    assert store.get_json("llm")["api_key"] == "sk-secret"
    with session_factory() as session:
        row = session.get(SettingRow, "llm")
        assert row is not None
        assert "sk-secret" not in row.value
    store.set_text("cookies.youtube", "cookie-value", secret=True)
    assert store.get_text("cookies.youtube") == "cookie-value"


def test_cache_repository(session_factory) -> None:
    cache = CacheRepository(session_factory)
    assert cache.get_translation("k") is None
    cache.put_translation("k", "你好")
    assert cache.get_translation("k") == "你好"
    cache.put_tts("t", "/tmp/a.mp3", 1234)
    assert cache.get_tts("t") == ("/tmp/a.mp3", 1234)
