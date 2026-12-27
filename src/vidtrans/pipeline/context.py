"""Pipeline context, cancellation polling and backend protocol."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from vidtrans.config import Settings
from vidtrans.domain.models import DownloadResult, StageName, TaskRecord, VideoInfo
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.logging import TaskLogger
from vidtrans.media.dub import DubResult
from vidtrans.media.probe import MediaInfo
from vidtrans.media.render import RenderResult
from vidtrans.platforms.ytdlp import SubtitleChoice
from vidtrans.providers.upload.base import UploadResult
from vidtrans.services.asr_service import TranscriptionResult


@dataclass(slots=True)
class PipelineContext:
    """Mutable context passed to pipeline stages."""

    task: TaskRecord
    workdir: Path
    options: TaskOptions
    settings: Settings
    log: TaskLogger
    is_cancelled: Callable[[], bool]
    progress: Callable[[StageName, float, str], None]
    repository: Any | None = None
    settings_service: Any | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def check_cancel(self) -> None:
        """Raise TaskCancelled if the task has been cancelled."""

        from vidtrans.domain.errors import TaskCancelled

        if self.is_cancelled():
            raise TaskCancelled("任务已取消")


class PipelineBackend(Protocol):
    """High-level provider facade used by the orchestrator (fakeable in tests)."""

    def check_ready(self) -> None: ...
    def probe(self, url: str, cookie_path: Path | None) -> VideoInfo: ...
    def download(
        self,
        url: str,
        options: TaskOptions,
        target_dir: Path,
        subtitle_choice: SubtitleChoice | None,
        cookie_path: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> DownloadResult: ...
    def probe_media(self, path: Path) -> MediaInfo: ...
    def extract_audio(
        self, input_path: Path, output_path: Path, is_cancelled: Callable[[], bool]
    ) -> Path: ...
    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        requested: str,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
        model: str | None = None,
    ) -> TranscriptionResult: ...
    def translate(
        self,
        cues: Sequence[Cue],
        options: TaskOptions,
        on_progress: Callable[[float], None],
    ) -> list[Cue]: ...
    def has_tts(self) -> bool: ...
    def synthesize_dub(
        self,
        cues: Sequence[Cue],
        options: TaskOptions,
        video_duration_ms: int,
        original_audio: Path,
        output_path: Path,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> DubResult: ...
    def render_hard(
        self,
        input_path: Path,
        output_path: Path,
        cues: Sequence[Cue],
        options: TaskOptions,
        audio_override: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> RenderResult: ...
    def render_soft(
        self,
        input_path: Path,
        output_path: Path,
        cues: Sequence[Cue],
        options: TaskOptions,
        audio_override: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> RenderResult: ...
    def upload(
        self,
        files: Sequence[tuple[Path, str]],
        options: TaskOptions,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[UploadResult]: ...


class DBTaskCancelCheck:
    """Poll the task's cancel flag from SQLite at a bounded interval."""

    def __init__(self, repository: Any, task_id: str, *, interval_s: float = 0.5) -> None:
        self._repository = repository
        self._task_id = task_id
        self._interval_s = interval_s
        self._last_check = 0.0
        self._cancelled = False

    def __call__(self) -> bool:
        now = time.monotonic()
        if not self._cancelled and (now - self._last_check) >= self._interval_s:
            self._last_check = now
            task = self._repository.get_task(self._task_id)
            if task is not None:
                self._cancelled = bool(task.cancel_requested)
        return self._cancelled


def noop_progress(_value: float) -> None:
    """Useful default in tests."""


def make_progress_bridge(
    repository: Any, task_id: str, stage: str, *, message: str = ""
) -> Callable[[float], None]:
    """Return a callback updating the current stage's progress."""

    def update(value: float) -> None:
        from vidtrans.domain.models import StageStatus

        repository.update_stage(task_id, stage, StageStatus.RUNNING, value, message)

    return update
