"""ffprobe helpers for video/audio metadata."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from vidtrans.config import Settings
from vidtrans.domain.errors import RenderError
from vidtrans.infra.process import ProcessRunner


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """Basic facts needed by subtitles, dubbing and rendering."""

    width: int
    height: int
    duration_ms: int
    has_video: bool
    has_audio: bool


def _ffprobe(settings: Settings) -> str:
    path = settings.ffprobe_path
    if not path:
        raise RenderError("找不到 ffprobe，请安装 ffmpeg 并设置 VIDTRANS_FFPROBE")
    return path


def probe_media(
    path: Path,
    settings: Settings,
    *,
    runner: ProcessRunner | None = None,
) -> MediaInfo:
    """Read width/height/duration and stream presence with ffprobe."""

    active_runner = runner or ProcessRunner()
    result = active_runner.run(
        [
            _ffprobe(settings),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        timeout_s=60,
        capture_stdout=True,
    )
    if not result.ok:
        raise RenderError("无法读取媒体信息", detail=(result.stderr or "")[-1000:])
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RenderError("ffprobe 输出无法解析") from exc
    streams = data.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    format_info = data.get("format") or {}
    duration = 0.0
    for source in (format_info.get("duration"), (video or {}).get("duration")):
        try:
            if source is not None:
                duration = float(source)
                break
        except (TypeError, ValueError):
            continue
    return MediaInfo(
        width=int((video or {}).get("width") or 0),
        height=int((video or {}).get("height") or 0),
        duration_ms=int(round(duration * 1000)),
        has_video=video is not None,
        has_audio=audio is not None,
    )
