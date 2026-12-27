"""Task and stage domain types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from vidtrans.domain.options import TaskOptions


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StageName(StrEnum):
    PREPARE = "prepare"
    DOWNLOAD = "download"
    SOURCE = "source"
    TRANSLATE = "translate"
    TTS = "tts"
    RENDER = "render"
    UPLOAD = "upload"
    FINALIZE = "finalize"


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


STAGE_ORDER: tuple[StageName, ...] = tuple(StageName)
STAGE_WEIGHTS: dict[StageName, float] = {
    StageName.PREPARE: 0.0,
    StageName.DOWNLOAD: 0.15,
    StageName.SOURCE: 0.25,
    StageName.TRANSLATE: 0.15,
    StageName.TTS: 0.10,
    StageName.RENDER: 0.25,
    StageName.UPLOAD: 0.10,
    StageName.FINALIZE: 0.0,
}


@dataclass(slots=True)
class TaskRecord:
    """A detached view of a task row."""

    id: str
    source_url: str
    platform: str
    title: str | None
    duration_s: float | None
    thumbnail_path: str | None
    options: TaskOptions
    status: TaskStatus
    current_stage: str | None
    progress: float
    error_code: str | None
    error_message: str | None
    cancel_requested: bool
    worker_id: str | None
    heartbeat_at: datetime | None
    attempt: int
    artifacts: dict[str, object]
    result: dict[str, object]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(slots=True)
class StageRecord:
    """A detached view of a task stage row."""

    task_id: str
    name: str
    status: StageStatus
    progress: float
    message: str
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(slots=True)
class VideoInfo:
    """Metadata returned by a downloader probe."""

    platform: str
    url: str
    title: str
    duration_s: float | None
    thumbnail_url: str | None
    source_language: str | None
    manual_subtitles: dict[str, object] = field(default_factory=dict)
    automatic_captions: dict[str, object] = field(default_factory=dict)
    max_height: int | None = None
    uploader: str | None = None


@dataclass(slots=True)
class DownloadResult:
    """Files produced by the download stage."""

    video_path: str
    info: dict[str, object]
    subtitle_path: str | None = None
    subtitle_kind: str | None = None
    subtitle_language: str | None = None
    thumbnail_path: str | None = None
