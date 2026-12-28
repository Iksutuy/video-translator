"""Diagnostics log listing, tailing and download endpoints."""

from __future__ import annotations

import re
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from vidtrans.api.security import require_auth
from vidtrans.config import Settings

router = APIRouter(prefix="/api/v1/diagnostics", dependencies=[Depends(require_auth)])
_LOG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.(?:jsonl|log)(?:\.\d+)?$")
_MAX_LOG_NAME_LENGTH = 128


def _allowed_name(name: str) -> bool:
    """Return whether a log file name is a safe direct child of the logs dir."""

    return (
        bool(name)
        and len(name) <= _MAX_LOG_NAME_LENGTH
        and _LOG_NAME_RE.fullmatch(name) is not None
        and ".." not in name
    )


def _invalid_name() -> HTTPException:
    """Build the HTTP error returned for unsafe or disallowed log names."""

    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"code": "invalid_log_name", "message": "日志文件名不合法"},
    )


def _not_found() -> HTTPException:
    """Build the HTTP error returned when an allowed log file does not exist."""

    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "log_not_found", "message": "日志文件不存在"},
    )


def _logs_dir(settings: Settings) -> Path:
    """Return the resolved directory that contains diagnostic log files."""

    return settings.logs_dir.resolve()


def _resolve_log(settings: Settings, name: str) -> Path:
    """Resolve an allowed log name inside the logs directory.

    Args:
        settings: Application settings providing ``logs_dir``.
        name: Requested log file name (for example ``app.jsonl.1``).

    Returns:
        The resolved path of an existing regular file directly inside the logs
        directory.

    Raises:
        HTTPException: 400 for unsafe/disallowed names or symlink escapes, 404
            when the file is missing.
    """

    if not _allowed_name(name):
        raise _invalid_name()
    logs_dir = _logs_dir(settings)
    try:
        path = (logs_dir / name).resolve()
    except OSError as exc:
        raise _invalid_name() from exc
    if path.parent != logs_dir:
        raise _invalid_name()
    if not path.is_file():
        raise _not_found()
    return path


@router.get("/logs")
def list_logs(request: Request) -> dict[str, Any]:
    """List allowed log files in the logs directory with size and mtime.

    Args:
        request: Current request carrying ``app.state.settings``.

    Returns:
        ``{"dir": str, "files": [{"name", "size_bytes", "modified_at"}]}`` with
        files sorted by name. Missing directories yield an empty list.
    """

    settings: Settings = request.app.state.settings
    logs_dir = _logs_dir(settings)
    files: list[dict[str, Any]] = []
    if logs_dir.is_dir():
        for entry in sorted(logs_dir.iterdir(), key=lambda item: item.name):
            if not entry.is_file() or not _allowed_name(entry.name):
                continue
            try:
                if entry.resolve().parent != logs_dir:
                    continue
                stat = entry.stat()
            except OSError:
                continue
            files.append(
                {
                    "name": entry.name,
                    "size_bytes": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
                }
            )
    return {"dir": str(settings.logs_dir), "files": files}


@router.get("/logs/{name}")
def tail_log(
    request: Request,
    name: str,
    tail: int = Query(default=500, ge=1, le=5000),
) -> dict[str, Any]:
    """Return the last ``tail`` lines of an allowed log file.

    Args:
        request: Current request carrying ``app.state.settings``.
        name: Log file name inside the logs directory.
        tail: Maximum number of trailing lines to return (1-5000).

    Returns:
        ``{"name", "lines", "total_lines", "truncated"}`` where newline
        characters are stripped from each returned line.

    Raises:
        HTTPException: 400 for invalid names, 404 for missing files.
    """

    settings: Settings = request.app.state.settings
    path = _resolve_log(settings, name)
    lines: deque[str] = deque(maxlen=tail)
    total_lines = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            for raw_line in handle:
                total_lines += 1
                lines.append(raw_line.rstrip("\r\n"))
    except OSError as exc:
        raise _not_found() from exc
    result = list(lines)
    return {
        "name": name,
        "lines": result,
        "total_lines": total_lines,
        "truncated": total_lines > len(result),
    }


@router.get("/logs/{name}/download")
def download_log(request: Request, name: str) -> FileResponse:
    """Download an allowed log file as a ``text/plain`` attachment.

    Args:
        request: Current request carrying ``app.state.settings``.
        name: Log file name inside the logs directory.

    Returns:
        A ``FileResponse`` with ``Content-Disposition: attachment`` and
        ``nosniff`` protection.

    Raises:
        HTTPException: 400 for invalid names, 404 for missing files.
    """

    settings: Settings = request.app.state.settings
    path = _resolve_log(settings, name)
    return FileResponse(
        path,
        media_type="text/plain",
        filename=name,
        headers={"X-Content-Type-Options": "nosniff"},
    )
