"""Protected thumbnail proxy/artifact access."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from vidtrans.api.deps import get_task_or_404
from vidtrans.api.security import require_auth
from vidtrans.platforms import ssrf

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_auth)])
_MAX_THUMBNAIL_BYTES = 5 * 1024 * 1024


@router.get("/thumbnails/{task_id}")
def thumbnail(task_id: str, request: Request) -> Response:
    """Serve a local thumbnail or proxy the parse-cache thumbnail safely."""

    task = get_task_or_404(request.app, task_id)
    if task.thumbnail_path:
        path = Path(task.thumbnail_path)
        if not path.is_absolute():
            path = request.app.state.settings.work_dir / task.id / path
        if path.is_file() and path.stat().st_size <= _MAX_THUMBNAIL_BYTES:
            return Response(content=path.read_bytes(), media_type=_image_type(path.suffix))

    cached = request.app.state.parse_cache.get(task.source_url)
    if not cached:
        raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found", "message": "暂无缩略图"})
    url = cached[1].get("thumbnail_url")
    if not url:
        raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found", "message": "暂无缩略图"})
    try:
        ssrf.assert_public_url(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found", "message": "缩略图地址不可用"}) from exc
    import httpx

    try:
        with httpx.Client(follow_redirects=False, timeout=5.0) as client:
            remote = client.get(url)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail={"code": "thumbnail_fetch_failed", "message": "缩略图获取失败"}) from exc
    content_type = remote.headers.get("content-type", "")
    if remote.status_code != 200 or not content_type.startswith("image/") or len(remote.content) > _MAX_THUMBNAIL_BYTES:
        raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found", "message": "暂无缩略图"})
    return Response(content=remote.content, media_type=content_type.split(";")[0], headers={"Cache-Control": "private, max-age=600"})


def _image_type(suffix: str) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(suffix.lower(), "application/octet-stream")
