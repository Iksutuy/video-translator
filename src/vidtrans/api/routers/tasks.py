"""Task creation, history, cancellation, retry and SSE endpoints."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sse_starlette.sse import EventSourceResponse

from vidtrans.api.deps import get_task_or_404, probe_video, task_detail
from vidtrans.api.schemas import TaskCreateRequest
from vidtrans.api.security import check_same_origin, require_auth
from vidtrans.domain.errors import ValidationError
from vidtrans.domain.models import TaskStatus
from vidtrans.domain.options import TaskOptions
from vidtrans.logging import log_event
from vidtrans.platforms.urls import validate_source_url

router = APIRouter(prefix="/api/v1/tasks", dependencies=[Depends(require_auth)])
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_TERMINAL = {TaskStatus.SUCCEEDED.value, TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}


def _parse_range(range_header: str, size: int) -> tuple[int, int] | None:
    """Parse one single-range ``bytes`` header; return None when unsatisfiable."""

    match = _RANGE_RE.match(range_header.strip())
    if not match:
        return None
    raw_start, raw_end = match.groups()
    if raw_start == "" and raw_end == "":
        return None
    if size <= 0:
        return None
    try:
        if raw_start == "":
            suffix_length = int(raw_end)
            if suffix_length <= 0:
                return None
            start = max(0, size - suffix_length)
            end = size - 1
        else:
            start = int(raw_start)
            end = int(raw_end) if raw_end else size - 1
    except ValueError:
        return None
    if start >= size or start > end:
        return None
    return start, min(end, size - 1)


def _detail(request: Request, task_id: str) -> dict[str, Any]:
    task = get_task_or_404(request.app, task_id)
    return task_detail(request.app, task)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreateRequest, request: Request) -> dict[str, Any]:
    """Validate the URL, resolve metadata and enqueue a task."""

    check_same_origin(request)
    ref = validate_source_url(payload.url)
    info = probe_video(request.app, ref.canonical_url)
    options = payload.options or TaskOptions()
    settings = request.app.state.settings
    if info.duration_s and info.duration_s > settings.max_duration_s:
        raise ValidationError(f"视频超过最大时长限制（{settings.max_duration_s // 60} 分钟）")
    task = request.app.state.repository.create_task(
        ref.canonical_url,
        ref.platform,
        options,
        title=info.title,
        duration_s=info.duration_s,
    )
    log_event(
        "task.created",
        message=f"task {task.id} created",
        task_id=task.id,
        platform=ref.platform,
        status=task.status.value,
    )
    return task_detail(request.app, task)


@router.get("")
def list_tasks(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List tasks newest first with optional status filter."""

    if status_filter and status_filter not in {item.value for item in TaskStatus}:
        raise ValidationError("未知的任务状态")
    repo = request.app.state.repository
    tasks = repo.list_tasks(status=status_filter, limit=limit, offset=offset)
    return {
        "items": [task_detail(request.app, task) for task in tasks],
        "total": repo.count_tasks(status=status_filter),
        "limit": limit,
        "offset": offset,
    }


@router.get("/{task_id}")
def get_task(task_id: str, request: Request) -> dict[str, Any]:
    """Return task detail with stages and artifacts."""

    return _detail(request, task_id)


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
    """Cancel a queued task or request cancellation for a running one."""

    check_same_origin(request)
    task = request.app.state.repository.request_cancel(task_id)
    log_event(
        "task.cancel_requested",
        message=f"task {task_id} cancel requested",
        task_id=task_id,
        status=task.status.value,
    )
    return task_detail(request.app, task)


@router.post("/{task_id}/retry")
def retry_task(task_id: str, request: Request) -> dict[str, Any]:
    """Requeue a failed or cancelled task."""

    check_same_origin(request)
    try:
        request.app.state.repository.retry_task(task_id)
    except ValueError as exc:
        log_event(
            "task.retry_rejected",
            level="warning",
            message=f"task {task_id} retry rejected",
            task_id=task_id,
            reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "invalid_state", "message": str(exc)},
        ) from exc
    detail = _detail(request, task_id)
    log_event(
        "task.retried",
        message=f"task {task_id} retried",
        task_id=task_id,
        status=detail.get("status"),
    )
    return detail


@router.get("/{task_id}/logs")
def task_logs(
    task_id: str,
    request: Request,
    tail: int = Query(default=200, ge=1, le=5000),
) -> Any:
    """Return the tail of the task log file."""

    from fastapi.responses import PlainTextResponse

    get_task_or_404(request.app, task_id)
    log_path = request.app.state.settings.work_dir / task_id / "task.log"
    if not log_path.exists():
        return PlainTextResponse("")
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    return PlainTextResponse("\n".join(lines[-tail:]))


@router.get("/{task_id}/events")
async def task_events(task_id: str, request: Request) -> EventSourceResponse:
    """Stream task snapshots until the task reaches a terminal state."""

    get_task_or_404(request.app, task_id)

    async def events():
        last: str | None = None
        while True:
            task = request.app.state.repository.get_task(task_id)
            if task is None:
                yield {"event": "error", "data": json.dumps({"code": "not_found"})}
                break
            payload = task_detail(request.app, task)
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            if encoded != last:
                last = encoded
                yield {"event": "update", "data": encoded}
            if task.status.value in _TERMINAL:
                break
            await asyncio.sleep(0.5)

    return EventSourceResponse(events(), ping=15)


@router.get("/{task_id}/artifacts/{name:path}")
def download_artifact(
    task_id: str,
    name: str,
    request: Request,
) -> StreamingResponse:
    """Serve a manifest-listed artifact with Range support for video playback."""

    get_task_or_404(request.app, task_id)
    from vidtrans.pipeline.artifacts import ArtifactManifest

    workdir = request.app.state.settings.work_dir / task_id
    manifest = ArtifactManifest.load(workdir)
    allowed = set(manifest.all_files())
    if name not in allowed:
        raise HTTPException(status_code=404, detail={"code": "artifact_not_found", "message": "文件不存在"})
    path = (workdir / name).resolve()
    if not path.is_relative_to(workdir.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail={"code": "artifact_not_found", "message": "文件不存在"})
    size = path.stat().st_size
    media_type = _media_type(path.suffix)
    range_header = request.headers.get("range")
    start, end = 0, max(0, size - 1)
    status_code = 200
    if range_header:
        parsed = _parse_range(range_header, size)
        if parsed is None:
            raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        start, end = parsed
        status_code = 206
    length = 0 if size == 0 else max(0, end - start + 1)

    def chunks():
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                data = handle.read(min(1024 * 256, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Range": f"bytes {start}-{end}/{size}" if status_code == 206 else f"bytes */{size}",
        "Content-Length": str(length),
        "Content-Disposition": f'inline; filename="{path.name}"',
    }
    if status_code == 200:
        headers.pop("Content-Range")
    return StreamingResponse(chunks(), status_code=status_code, media_type=media_type, headers=headers)


def _media_type(suffix: str) -> str:
    return {
        ".mp4": "video/mp4",
        ".srt": "application/x-subrip; charset=utf-8",
        ".vtt": "text/vtt; charset=utf-8",
        ".ass": "text/plain; charset=utf-8",
        ".wav": "audio/wav",
        ".json": "application/json",
        ".log": "text/plain; charset=utf-8",
    }.get(suffix.lower(), "application/octet-stream")
