"""Pipeline orchestration, retry and TTS stage tests."""

from __future__ import annotations

from tests.fakes import FakeBackend
from vidtrans.domain.models import StageStatus, TaskStatus
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.repository import TaskRepository
from vidtrans.pipeline.orchestrator import run_task


def start(session_factory, options: TaskOptions | None = None):
    repo = TaskRepository(session_factory)
    repo.create_task("https://youtu.be/x", "youtube", options or TaskOptions())
    claimed = repo.claim_next("w")
    assert claimed
    return repo, claimed


def test_happy_path_with_captions(session_factory, settings) -> None:
    repo, task = start(session_factory)
    backend = FakeBackend(captions=True)
    result = run_task(
        task, backend=backend, settings=settings, repository=repo
    )
    assert result.status == TaskStatus.SUCCEEDED
    assert result.progress == 1.0
    stages = {stage.name: stage.status for stage in repo.get_stages(task.id)}
    assert stages["download"] == StageStatus.SUCCEEDED
    assert stages["source"] == StageStatus.SUCCEEDED
    assert stages["tts"] == StageStatus.SKIPPED
    assert stages["upload"] == StageStatus.SUCCEEDED
    assert stages["finalize"] == StageStatus.SUCCEEDED
    assert "upload" in backend.calls and "transcribe" not in backend.calls
    workdir = settings.work_dir / task.id
    assert (workdir / "translated.srt").exists()
    assert (workdir / "output.mp4").exists()
    assert (workdir / "artifacts.json").exists()
    assert result.artifacts["stages"]["render"]["files"]["output"] == "output.mp4"


def test_no_captions_uses_asr(session_factory, settings) -> None:
    repo, task = start(session_factory)
    backend = FakeBackend(captions=False)
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.SUCCEEDED
    assert "transcribe" in backend.calls and "extract_audio" in backend.calls


def test_captions_required_but_missing_fails(session_factory, settings) -> None:
    repo, task = start(session_factory, TaskOptions(subtitle_source="captions"))
    backend = FakeBackend(captions=False)
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.FAILED
    assert result.error_code == "validation_error"
    assert "transcribe" not in backend.calls


def test_tts_stage_and_missing_provider(session_factory, settings) -> None:
    repo, task = start(session_factory, TaskOptions(dubbing_mode="replace"))
    backend = FakeBackend(captions=True, tts=False)
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.FAILED
    assert result.error_code == "tts_error"
    assert "download" not in backend.calls

    repo2, task2 = start(session_factory, TaskOptions(dubbing_mode="mix"))
    backend2 = FakeBackend(captions=True, tts=True)
    result2 = run_task(task2, backend=backend2, settings=settings, repository=repo2)
    assert result2.status == TaskStatus.SUCCEEDED
    assert "synthesize_dub" in backend2.calls
    assert (settings.work_dir / task2.id / "dub_meta.json").exists()


def test_upload_failure_retry_does_not_redo_work(session_factory, settings) -> None:
    repo, task = start(session_factory)
    backend = FakeBackend(captions=True, upload_failures=1)
    first = run_task(task, backend=backend, settings=settings, repository=repo)
    assert first.status == TaskStatus.FAILED
    assert first.error_code == "upload_error"
    assert backend.calls.count("download") == 1

    repo.retry_task(task.id)
    claimed = repo.claim_next("w")
    assert claimed
    second = run_task(claimed, backend=backend, settings=settings, repository=repo)
    assert second.status == TaskStatus.SUCCEEDED
    assert backend.calls.count("download") == 1
    assert backend.calls.count("translate") == 1
    assert backend.calls.count("render_hard") == 1
    assert backend.calls.count("upload") == 2


def test_cancel_marks_cancelled(session_factory, settings) -> None:
    repo, task = start(session_factory)
    repo.request_cancel(task.id)
    backend = FakeBackend(captions=True)
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.CANCELLED
    assert backend.calls == []


def test_render_failure(session_factory, settings) -> None:
    repo, task = start(session_factory)
    backend = FakeBackend(captions=True)
    backend.fail_render = True
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.FAILED
    assert result.error_code == "render_error"


def test_soft_render_path(session_factory, settings) -> None:
    repo, task = start(session_factory, TaskOptions(subtitle_mode="soft"))
    backend = FakeBackend(captions=True)
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.SUCCEEDED
    assert "render_soft" in backend.calls


def test_upload_size_limit_fails_before_upload(session_factory, settings) -> None:
    repo, task = start(session_factory)
    backend = FakeBackend(captions=True)
    settings.max_upload_bytes = 5
    result = run_task(task, backend=backend, settings=settings, repository=repo)
    assert result.status == TaskStatus.FAILED
    assert result.error_code == "upload_error"
    assert "upload" not in backend.calls
