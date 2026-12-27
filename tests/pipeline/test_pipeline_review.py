"""Regression tests for pipeline recovery, logging and cookie temp files."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.fakes import FakeBackend
from vidtrans.domain.errors import RenderError
from vidtrans.domain.models import StageStatus, TaskStatus
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.repository import SettingsRepository, TaskRepository
from vidtrans.infra.secrets import SecretStore
from vidtrans.pipeline.orchestrator import run_task
from vidtrans.services.settings_service import SettingsService


class _FailingRenderBackend(FakeBackend):
    def __init__(self, detail: str) -> None:
        super().__init__(captions=True)
        self.detail = detail

    def render_hard(self, input_path, output_path, cues, options, audio_override, on_progress, is_cancelled):
        raise RenderError("渲染失败", detail=self.detail)


class _CookieService:
    def __init__(self, text: str | None) -> None:
        self.text = text
        self.sites: list[str] = []

    def get_cookie_text(self, site: str) -> str | None:
        self.sites.append(site)
        return self.text


class _CorruptAwareBackend(FakeBackend):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.corrupt_output = False

    def probe_media(self, path):
        if self.corrupt_output and Path(path).name == "output.mp4":
            raise RenderError("invalid output")
        return super().probe_media(path)


def _start(session_factory, options: TaskOptions | None = None):
    repo = TaskRepository(session_factory)
    repo.create_task("https://youtu.be/x", "youtube", options or TaskOptions())
    claimed = repo.claim_next("w")
    assert claimed
    return repo, claimed


def test_resume_reruns_downstream_when_tts_artifact_is_missing(session_factory, settings) -> None:
    repo, task = _start(session_factory, TaskOptions(dubbing_mode="replace"))
    backend = FakeBackend(captions=True, tts=True, upload_failures=1)

    first = run_task(task, backend=backend, settings=settings, repository=repo)
    assert first.status == TaskStatus.FAILED
    assert first.error_code == "upload_error"
    assert backend.calls.count("synthesize_dub") == 1
    assert backend.calls.count("render_hard") == 1

    (settings.work_dir / task.id / "dub.wav").unlink()
    repo.retry_task(task.id)
    claimed = repo.claim_next("w")
    assert claimed
    second = run_task(claimed, backend=backend, settings=settings, repository=repo)

    assert second.status == TaskStatus.SUCCEEDED
    assert backend.calls.count("synthesize_dub") == 2
    assert backend.calls.count("render_hard") == 2
    assert backend.calls.count("download") == 1
    assert backend.calls.count("translate") == 1
    assert backend.calls.count("upload") == 2


def test_resume_reruns_downstream_when_translation_artifact_is_missing(
    session_factory, settings
) -> None:
    repo, task = _start(session_factory)
    backend = FakeBackend(captions=True, upload_failures=1)

    first = run_task(task, backend=backend, settings=settings, repository=repo)
    assert first.status == TaskStatus.FAILED
    assert first.error_code == "upload_error"

    (settings.work_dir / task.id / "translated.srt").unlink()
    repo.retry_task(task.id)
    claimed = repo.claim_next("w")
    assert claimed
    second = run_task(claimed, backend=backend, settings=settings, repository=repo)

    assert second.status == TaskStatus.SUCCEEDED
    assert backend.calls.count("translate") == 2
    assert backend.calls.count("render_hard") == 2
    assert backend.calls.count("download") == 1
    assert backend.calls.count("upload") == 2


def test_resume_reruns_render_when_output_is_non_empty_but_corrupt(
    session_factory, settings
) -> None:
    repo, task = _start(session_factory)
    backend = _CorruptAwareBackend(captions=True, upload_failures=1)

    first = run_task(task, backend=backend, settings=settings, repository=repo)
    assert first.status == TaskStatus.FAILED
    assert first.error_code == "upload_error"
    workdir = settings.work_dir / task.id
    (workdir / "output.mp4").write_bytes(b"corrupt-nonempty")
    backend.corrupt_output = True

    repo.retry_task(task.id)
    claimed = repo.claim_next("w")
    assert claimed
    second = run_task(claimed, backend=backend, settings=settings, repository=repo)

    assert second.status == TaskStatus.SUCCEEDED
    assert backend.calls.count("render_hard") == 2
    assert backend.calls.count("upload") == 2
    assert backend.calls.count("download") == 1
    assert backend.calls.count("translate") == 1


def test_resume_reruns_downstream_when_source_subtitle_is_corrupt(
    session_factory, settings
) -> None:
    repo, task = _start(session_factory)
    backend = FakeBackend(captions=True, upload_failures=1)

    first = run_task(task, backend=backend, settings=settings, repository=repo)
    assert first.status == TaskStatus.FAILED
    assert first.error_code == "upload_error"
    workdir = settings.work_dir / task.id
    (workdir / "source.srt").write_text("not a subtitle at all\n", encoding="utf-8")

    repo.retry_task(task.id)
    claimed = repo.claim_next("w")
    assert claimed
    second = run_task(claimed, backend=backend, settings=settings, repository=repo)

    assert second.status == TaskStatus.SUCCEEDED
    assert backend.calls.count("translate") == 2
    assert backend.calls.count("render_hard") == 2
    assert backend.calls.count("download") == 1
    assert backend.calls.count("upload") == 2


def test_reset_stages_after_preserves_skipped_and_prefix_stages(session_factory) -> None:
    repo, task = _start(session_factory)
    repo.update_stage(task.id, "prepare", StageStatus.SUCCEEDED)
    repo.update_stage(task.id, "download", StageStatus.SUCCEEDED)
    repo.update_stage(task.id, "source", StageStatus.SUCCEEDED)
    repo.update_stage(task.id, "translate", StageStatus.SUCCEEDED)
    repo.update_stage(task.id, "tts", StageStatus.SKIPPED)
    repo.update_stage(task.id, "render", StageStatus.SUCCEEDED)

    repo.reset_stages_after(task.id, "source")

    stages = {stage.name: stage for stage in repo.get_stages(task.id)}
    assert stages["download"].status == StageStatus.SUCCEEDED
    assert stages["source"].status == StageStatus.SUCCEEDED
    assert stages["translate"].status == StageStatus.PENDING
    assert stages["translate"].progress == 0.0
    assert stages["translate"].started_at is None
    assert stages["translate"].finished_at is None
    assert stages["tts"].status == StageStatus.SKIPPED
    assert stages["render"].status == StageStatus.PENDING
    assert stages["upload"].status == StageStatus.PENDING
    assert stages["finalize"].status == StageStatus.PENDING
    refreshed = repo.require_task(task.id)
    assert refreshed.current_stage is None


def test_stage_failure_detail_is_redacted_in_task_log(session_factory, settings) -> None:
    repo, task = _start(session_factory)
    settings_service = SettingsService(
        SettingsRepository(session_factory, SecretStore(settings.resolve_secret_key())),
        settings,
    )
    settings_service.set_provider("llm", {"api_key": "sk-log-secret", "model": "gpt-test"})
    backend = _FailingRenderBackend("ffmpeg stderr: sk-log-secret invalid data")

    result = run_task(
        task,
        backend=backend,
        settings=settings,
        repository=repo,
        settings_service=settings_service,
    )

    assert result.status == TaskStatus.FAILED
    assert result.error_code == "render_error"
    log = (settings.work_dir / task.id / "task.log").read_text(encoding="utf-8")
    assert "ffmpeg stderr" in log
    assert "sk-log-secret" not in log
    assert "[REDACTED]" in log


def test_pipeline_cookie_file_is_private_and_removed(tmp_path) -> None:
    from vidtrans.pipeline.stages import _cookie_file

    service = _CookieService("cookie-data")
    ctx = SimpleNamespace(workdir=tmp_path, settings_service=service)
    with _cookie_file(ctx, "youtube") as path:
        assert path is not None
        assert path.exists()
        assert path.read_text(encoding="utf-8") == "cookie-data"
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    assert not path.exists()
    assert service.sites == ["youtube"]

    with pytest.raises(RuntimeError), _cookie_file(ctx, "bilibili") as failing_path:
        assert failing_path is not None
        raise RuntimeError("boom")
    assert failing_path is not None
    assert not failing_path.exists()
    assert service.sites == ["youtube", "bilibili"]


def test_pipeline_cookie_file_yields_none_without_cookie(tmp_path) -> None:
    from vidtrans.pipeline.stages import _cookie_file

    ctx = SimpleNamespace(workdir=tmp_path, settings_service=_CookieService(None))
    with _cookie_file(ctx, "youtube") as path:
        assert path is None
