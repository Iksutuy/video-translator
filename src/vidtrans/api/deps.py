"""Shared API helpers: task serialisation, options contract and parse cache."""

from __future__ import annotations

import os
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path
from typing import Any

from vidtrans.config import Settings
from vidtrans.domain.languages import language_options
from vidtrans.domain.models import TaskRecord, VideoInfo
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.device import get_capabilities
from vidtrans.pipeline.artifacts import ArtifactManifest
from vidtrans.runtime.catalog import list_asr_models
from vidtrans.runtime.models import list_models
from vidtrans.services.settings_service import SettingsService
from vidtrans.subtitles.ass import STYLE_PRESETS

_PARSE_TTL_S = 600
MAX_CONCURRENT_PROBES = 2
def _local_asr_model_options(settings: Settings) -> list[dict[str, object]]:
    """Build the local ASR model options from the shared runtime catalog.

    Keeping this derived from :func:`vidtrans.runtime.catalog.list_asr_models`
    and :func:`vidtrans.runtime.models.list_models` prevents the settings
    picker, task picker and environment model list from drifting apart.  The
    ``installed`` flag lets the task page disable models that still need a
    download instead of failing later in the worker.
    """

    installed = {str(item["name"]): bool(item["installed"]) for item in list_models(settings)}
    return [
        {
            "id": spec.name,
            "label": spec.label,
            "kind": spec.kind,
            "languages": list(spec.languages),
            "installed": installed.get(spec.name, False),
        }
        for spec in list_asr_models()
    ]

def _iso(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def serialize_task(task: TaskRecord) -> dict[str, Any]:
    """Serialize a task record for list/detail responses."""

    return {
        "id": task.id,
        "source_url": task.source_url,
        "platform": task.platform,
        "title": task.title,
        "duration_s": task.duration_s,
        "status": task.status.value,
        "current_stage": task.current_stage,
        "progress": task.progress,
        "error_code": task.error_code,
        "error_message": task.error_message,
        "cancel_requested": task.cancel_requested,
        "options": task.options.model_dump(mode="json"),
        "attempt": task.attempt,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
        "artifacts": task.artifacts,
        "result": task.result,
    }


def task_detail(app, task: TaskRecord) -> dict[str, Any]:
    """Build detail payload including stages and downloadable artifacts."""

    repository = app.state.repository
    stages = repository.get_stages(task.id)
    manifest = ArtifactManifest.load(app.state.settings.work_dir / task.id)
    files = manifest.all_files()
    artifacts = []
    for name in files:
        path = app.state.settings.work_dir / task.id / name
        if path.exists():
            artifacts.append({"name": name, "size": path.stat().st_size})
    payload = serialize_task(task)
    payload["stages"] = [
        {
            "name": stage.name,
            "status": stage.status.value,
            "progress": stage.progress,
            "message": stage.message,
            "started_at": _iso(stage.started_at),
            "finished_at": _iso(stage.finished_at),
        }
        for stage in stages
    ]
    payload["artifacts"] = artifacts
    return payload


def options_response(app) -> dict[str, Any]:
    """Return the frozen OptionsResponse contract."""

    settings: Settings = app.state.settings
    service: SettingsService = app.state.settings_service
    capabilities = get_capabilities(settings)
    llm = service.get_provider("llm")
    asr_cloud = service.get_provider("asr_cloud")
    tts_cloud = service.get_provider("tts_cloud")
    upload = service.get_provider("upload")
    try:
        from vidtrans.providers.asr.factory import validate_asr_config

        validate_asr_config(asr_cloud)
        cloud_asr = True
    except Exception:  # noqa: BLE001 - incomplete provider config is reported to the UI
        cloud_asr = False
    try:
        from vidtrans.providers.tts.factory import validate_tts_config

        validate_tts_config(tts_cloud)
        cloud_tts = bool(tts_cloud.get("voice") or tts_cloud.get("default_voice"))
    except Exception:  # noqa: BLE001 - incomplete provider config is reported to the UI
        cloud_tts = False
    llm_ok = bool(llm.get("api_key") and llm.get("model") and llm.get("base_url"))
    s3 = upload.get("s3") or {}
    webdav = upload.get("webdav") or {}
    s3_ok = bool(s3.get("access_key") and s3.get("secret_key") and s3.get("bucket"))
    webdav_ok = bool(webdav.get("base_url") and webdav.get("username") and webdav.get("password"))
    voices = tts_cloud.get("voice_catalog") or []
    normalized_voices = []
    for voice in voices:
        if isinstance(voice, dict):
            normalized_voices.append(
                {"id": str(voice.get("id") or voice.get("value") or ""), "label": str(voice.get("label") or voice.get("id") or "")}
            )
        else:
            normalized_voices.append({"id": str(voice), "label": str(voice)})
    asr_providers = [
        {"value": "auto", "label": "自动（云优先，其次本地 GPU / CPU）", "available": True, "reason": None},
        {"value": "cloud", "label": "云 ASR", "available": cloud_asr, "reason": None if cloud_asr else "未配置云 ASR"},
        {
            "value": "local_gpu",
            "label": "本地 GPU（CUDA）",
            "available": capabilities.cuda_available,
            "reason": None if capabilities.cuda_available else "未检测到 CUDA",
        },
        {"value": "local_cpu", "label": "本地 CPU", "available": True, "reason": None},
    ]
    encoders = [
        {"value": "auto", "label": "自动（GPU 优先）", "available": True},
        {"value": "libx264", "label": "libx264（CPU）", "available": True},
        {
            "value": "h264_nvenc",
            "label": "NVENC（NVIDIA）",
            "available": "h264_nvenc" in capabilities.hardware_encoders,
        },
        {
            "value": "h264_videotoolbox",
            "label": "VideoToolbox（macOS）",
            "available": "h264_videotoolbox" in capabilities.hardware_encoders,
        },
    ]
    return {
        "languages": language_options(),
        "defaults": TaskOptions().model_dump(mode="json"),
        "subtitle_sources": [
            {"value": "auto", "label": "自动（人工字幕 → 自动字幕 → ASR）", "description": "优先下载平台自带字幕并跳过 ASR；无字幕时才使用 ASR"},
            {"value": "captions", "label": "仅平台字幕", "description": "没有字幕时任务失败"},
            {"value": "asr", "label": "强制 ASR", "description": "忽略平台字幕，按 ASR 选择识别"},
        ],
        "subtitle_modes": [
            {"value": "hard", "label": "硬字幕（烧录，需重编码）"},
            {"value": "soft", "label": "软字幕（封装，速度快）"},
        ],
        "dubbing_modes": [
            {"value": "off", "label": "关闭配音"},
            {"value": "replace", "label": "替换原声"},
            {"value": "mix", "label": "混合原声"},
        ],
        "asr_providers": asr_providers,
        "local_asr_models": _local_asr_model_options(settings),
        "style_presets": [
            {"id": preset.id, "label": preset.label, "description": preset.description}
            for preset in STYLE_PRESETS.values()
        ],
        "encoders": encoders,
        "upload_backends": [
            {"value": "local", "label": "本地目录", "configured": True},
            {"value": "s3", "label": "S3 兼容存储", "configured": s3_ok},
            {"value": "webdav", "label": "WebDAV", "configured": webdav_ok},
        ],
        "tts": {
            "available": cloud_tts,
            "voices": [item for item in normalized_voices if item["id"]],
            "default_voice": tts_cloud.get("default_voice") or tts_cloud.get("voice") or None,
            "max_tempo": settings.default_tts_max_tempo,
            "mix_original_volume": settings.default_tts_mix_original_volume,
            "overlap_warn_ms": settings.default_tts_overlap_warn_ms,
        },
        "capabilities": {
            "cuda_available": capabilities.cuda_available,
            "hardware_encoders": list(capabilities.hardware_encoders),
            "cloud_asr_configured": cloud_asr,
            "cloud_tts_configured": cloud_tts,
            "llm_configured": llm_ok,
            "local_asr_available": True,
            "auth_enabled": bool(settings.auth_password_hash),
        },
    }


@contextmanager
def cookie_file_for(app, platform: str) -> Iterator[Path | None]:
    """Create a short-lived 0600 cookie file for the downloader."""

    service: SettingsService = app.state.settings_service
    site = "youtube" if platform == "youtube" else "bilibili"
    text = service.get_cookie_text(site)
    if not text:
        yield None
        return
    directory = app.state.settings.cache_dir
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=directory, prefix="cookie-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        with suppress(OSError):
            os.chmod(name, 0o600)
        yield Path(name)
    finally:
        with suppress(OSError):
            Path(name).unlink()


def probe_video(app, url: str) -> VideoInfo:
    """Probe with a short-lived parse cache and bounded concurrency."""

    cache: dict[str, tuple[float, dict[str, Any]]] = app.state.parse_cache
    lock: threading.Lock = app.state.parse_lock
    now = time.monotonic()
    with lock:
        cached = cache.get(url)
        if cached and cached[0] > now:
            return VideoInfo(**cached[1])
    from vidtrans.platforms.urls import validate_source_url

    ref = validate_source_url(url)
    semaphore = getattr(app.state, "parse_semaphore", None)
    gate = semaphore if semaphore is not None else nullcontext()
    with gate, cookie_file_for(app, ref.platform) as cookie_path:
        info = app.state.backend.probe(ref.canonical_url, cookie_path)
    payload = {
        "platform": info.platform,
        "url": info.url,
        "title": info.title,
        "duration_s": info.duration_s,
        "thumbnail_url": info.thumbnail_url,
        "source_language": info.source_language,
        "manual_subtitles": info.manual_subtitles,
        "automatic_captions": info.automatic_captions,
        "max_height": info.max_height,
        "uploader": info.uploader,
    }
    with lock:
        expires = now + _PARSE_TTL_S
        cache[url] = (expires, payload)
        cache[ref.canonical_url] = (expires, payload)
    return info


def public_parse(app, info: VideoInfo) -> dict[str, Any]:
    """Serialize a probe into the parse response."""

    return {
        "platform": info.platform,
        "url": info.url,
        "title": info.title,
        "duration_s": info.duration_s,
        "thumbnail_url": info.thumbnail_url,
        "source_language": info.source_language,
        "uploader": info.uploader,
        "max_height": info.max_height,
        "manual_subtitles": sorted(info.manual_subtitles.keys()),
        "automatic_captions": sorted(info.automatic_captions.keys()),
        "recommended_options": TaskOptions().model_dump(mode="json"),
    }


def get_task_or_404(app, task_id: str) -> TaskRecord:
    task = app.state.repository.get_task(task_id)
    if task is None:
        from vidtrans.domain.errors import NotFoundError

        raise NotFoundError(f"task not found: {task_id}")
    return task
