"""Concrete pipeline stages operating on a PipelineContext."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vidtrans.domain.errors import (
    ConfigError,
    DownloadError,
    TtsError,
    UploadError,
    ValidationError,
)
from vidtrans.domain.filenames import sanitize_filename
from vidtrans.domain.languages import asr_language_code
from vidtrans.domain.models import StageName
from vidtrans.domain.transcript import Cue
from vidtrans.pipeline.artifacts import ArtifactManifest
from vidtrans.pipeline.context import PipelineBackend, PipelineContext
from vidtrans.platforms.ytdlp import choose_caption
from vidtrans.subtitles.cues import parse_srt, parse_vtt, write_srt, write_vtt
from vidtrans.subtitles.segments import segments_to_cues, split_cue_for_display
from vidtrans.subtitles.text import clean_caption_cues, limits_for_language


@dataclass(slots=True)
class StageResult:
    """Files and metadata produced by one stage."""

    files: dict[str, str] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


_MIN_FREE_DISK_BYTES = 512 * 1024 * 1024


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _relative(ctx: PipelineContext, path: Path) -> str:
    resolved = Path(path).resolve()
    try:
        return str(resolved.relative_to(ctx.workdir.resolve()))
    except ValueError:
        return str(resolved)


def _reindex(cues: list[Cue]) -> list[Cue]:
    return [
        Cue(index, cue.start_ms, cue.end_ms, cue.text, cue.words)
        for index, cue in enumerate(cues, start=1)
    ]


def _asr_language(code: str | None) -> str | None:
    if not code:
        return None
    mapped = asr_language_code(code)
    if mapped:
        return mapped
    return code.split("-")[0].lower() or None


@contextmanager
def _cookie_file(ctx: PipelineContext, platform: str) -> Iterator[Path | None]:
    """Materialise a site cookie as a 0600 temp file and remove it afterwards."""

    if ctx.settings_service is None:
        yield None
        return
    site = "youtube" if platform == "youtube" else "bilibili"
    text = ctx.settings_service.get_cookie_text(site)
    if not text:
        yield None
        return
    ctx.workdir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".cookies-", suffix=".txt", dir=ctx.workdir)
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        with suppress(OSError):
            os.chmod(path, 0o600)
        yield path
    finally:
        path.unlink(missing_ok=True)


def stage_prepare(ctx: PipelineContext, backend: PipelineBackend) -> StageResult:
    """Validate resources and provider configuration."""

    ctx.workdir.mkdir(parents=True, exist_ok=True)
    backend.check_ready()
    if ctx.task.duration_s and ctx.task.duration_s > ctx.settings.max_duration_s:
        raise ValidationError(
            f"视频超过最大时长限制（{ctx.settings.max_duration_s // 60} 分钟）"
        )
    try:
        free_bytes = shutil.disk_usage(ctx.settings.data_path).free
    except OSError as exc:
        raise ConfigError("无法检查数据目录磁盘空间", detail=str(exc)) from exc
    if free_bytes < _MIN_FREE_DISK_BYTES:
        raise ConfigError("数据目录磁盘剩余空间不足 512 MB，请清理后重试")
    info = {
        "dubbing_mode": ctx.options.dubbing_mode,
        "max_tts_duration_s": ctx.settings.max_tts_duration_s,
    }
    if ctx.options.dubbing_mode != "off":
        if not backend.has_tts():
            raise TtsError("已开启配音但尚未配置云 TTS，请先在设置中配置或关闭配音")
        if ctx.task.duration_s and ctx.task.duration_s > ctx.settings.max_tts_duration_s:
            raise TtsError(
                f"视频超过配音时长上限（{ctx.settings.max_tts_duration_s // 60} 分钟），请关闭配音或提高上限"
            )
    else:
        if ctx.repository is not None:
            from vidtrans.domain.models import StageStatus

            ctx.repository.update_stage(
                ctx.task.id, StageName.TTS, StageStatus.SKIPPED, 0.0, "未开启配音"
            )
    _write_json(ctx.workdir / "prepare.json", info)
    return StageResult(files={"prepare": "prepare.json"}, meta=info)


def stage_download(ctx: PipelineContext, backend: PipelineBackend) -> StageResult:
    """Probe, choose captions and download the source video."""

    with _cookie_file(ctx, ctx.task.platform) as cookie_path:
        info = backend.probe(ctx.task.source_url, cookie_path)
        choice = choose_caption(info, ctx.options.source_language, ctx.options.subtitle_source)
        if ctx.options.subtitle_source == "captions" and choice is None:
            raise ValidationError("没有找到可用的平台字幕，请改用自动 ASR")
        if choice is None:
            if ctx.options.subtitle_source == "asr":
                ctx.log.info("字幕来源为强制 ASR，跳过平台字幕")
            else:
                ctx.log.info("未检测到可用平台字幕，将使用 ASR")
        else:
            kind_label = "人工字幕" if choice.kind == "manual" else "自动字幕"
            ctx.log.info(
                f"检测到平台{kind_label} {choice.language}，将下载并优先跳过 ASR"
            )
        result = backend.download(
            ctx.task.source_url,
            ctx.options,
            ctx.workdir,
            choice,
            cookie_path,
            lambda value: ctx.progress(StageName.DOWNLOAD, value, "下载中"),
            ctx.is_cancelled,
        )
    video = Path(result.video_path)
    if not video.exists() or video.stat().st_size <= 0:
        raise DownloadError("下载完成但没有找到视频文件")
    files: dict[str, str] = {"video": _relative(ctx, video)}
    if result.subtitle_path:
        subtitle = Path(result.subtitle_path)
        if subtitle.exists() and subtitle.stat().st_size > 0:
            files["caption"] = _relative(ctx, subtitle)
    if result.thumbnail_path:
        thumb = Path(result.thumbnail_path)
        if thumb.exists():
            files["thumbnail"] = _relative(ctx, thumb)
    meta = {
        "source_language": info.source_language,
        "title": info.title,
        "duration_s": info.duration_s,
        "subtitle_kind": result.subtitle_kind,
        "subtitle_language": result.subtitle_language,
        "max_height": info.max_height,
    }
    if ctx.repository is not None:
        ctx.repository.update_task_metadata(
            ctx.task.id,
            title=info.title,
            duration_s=info.duration_s,
            thumbnail_path=files.get("thumbnail"),
        )
    ctx.log.info(f"下载完成: {video.name}")
    return StageResult(files=files, meta=meta)


def _caption_cues(ctx: PipelineContext, path: Path, language: str | None) -> list[Cue]:
    text = path.read_text(encoding="utf-8", errors="replace")
    raw = parse_vtt(text) if path.suffix.lower() == ".vtt" else parse_srt(text)
    cleaned = clean_caption_cues(raw)
    limits = limits_for_language(language)
    pieces: list[Cue] = []
    for cue in cleaned:
        pieces.extend(split_cue_for_display(cue, limits))
    return _reindex(pieces)


def stage_source(ctx: PipelineContext, backend: PipelineBackend, manifest: ArtifactManifest) -> StageResult:
    """Get source cues from platform captions or ASR."""

    video_name = manifest.files(StageName.DOWNLOAD).get("video")
    if not video_name:
        raise DownloadError("缺少下载阶段的视频文件")
    video = ctx.workdir / video_name
    media = backend.probe_media(video)
    if media.duration_ms <= 0:
        raise DownloadError("无法读取视频时长")
    download_meta = manifest.meta(StageName.DOWNLOAD)
    detected_language = (
        ctx.options.source_language
        or download_meta.get("source_language")
        or download_meta.get("subtitle_language")
    )
    caption_name = manifest.files(StageName.DOWNLOAD).get("caption")
    cues: list[Cue] = []
    source_kind = "captions"
    asr_mode: str | None = None
    if ctx.options.subtitle_source != "asr" and caption_name:
        caption_path = ctx.workdir / caption_name
        try:
            cues = _caption_cues(ctx, caption_path, detected_language)
        except Exception as exc:  # noqa: BLE001
            ctx.log.warning(f"平台字幕解析失败: {exc}")
            cues = []
        if not cues and ctx.options.subtitle_source == "captions":
            raise ValidationError("平台字幕为空或无法解析，请改用自动 ASR")
    elif ctx.options.subtitle_source == "captions":
        raise ValidationError("没有找到可用的平台字幕，请改用 ASR")

    if cues:
        ctx.log.info(f"使用平台字幕 {len(cues)} 条，跳过 ASR 阶段")
    if not cues:
        source_kind = "asr"
        audio_path = ctx.workdir / "audio.mp3"
        ctx.progress(StageName.SOURCE, 0.02, "抽取音频")
        backend.extract_audio(video, audio_path, ctx.is_cancelled)
        ctx.progress(StageName.SOURCE, 0.10, "语音识别")
        asr_result = backend.transcribe(
            audio_path,
            _asr_language(detected_language),
            ctx.options.asr_provider,
            lambda value: ctx.progress(StageName.SOURCE, 0.10 + 0.90 * value, "语音识别"),
            ctx.is_cancelled,
            model=ctx.options.asr_model,
        )
        for warning in asr_result.warnings:
            ctx.log.warning(warning)
        asr_mode = asr_result.mode
        cues = _reindex(segments_to_cues(asr_result.segments, limits_for_language(detected_language)))
        if not cues:
            raise DownloadError("ASR 没有生成有效字幕")
    source_srt = ctx.workdir / "source.srt"
    source_vtt = ctx.workdir / "source.vtt"
    source_srt.write_text(write_srt(cues), encoding="utf-8")
    source_vtt.write_text(write_vtt(cues), encoding="utf-8")
    ctx.log.info(f"源字幕完成: {len(cues)} 条 ({source_kind})")
    return StageResult(
        files={"srt": "source.srt", "vtt": "source.vtt"},
        meta={
            "source_kind": source_kind,
            "source_language": detected_language,
            "asr_mode": asr_mode,
            "video_duration_ms": media.duration_ms,
            "video_width": media.width,
            "video_height": media.height,
        },
    )


def stage_translate(ctx: PipelineContext, backend: PipelineBackend, manifest: ArtifactManifest) -> StageResult:
    """Translate source cues and write SRT/VTT."""

    source_name = manifest.files(StageName.SOURCE).get("srt")
    if not source_name:
        raise ValidationError("缺少源字幕")
    cues = parse_srt((ctx.workdir / source_name).read_text(encoding="utf-8"))
    translated = backend.translate(
        cues,
        ctx.options,
        lambda value: ctx.progress(StageName.TRANSLATE, value, "翻译字幕"),
    )
    if not translated:
        raise ValidationError("翻译结果为空")
    (ctx.workdir / "translated.srt").write_text(write_srt(translated), encoding="utf-8")
    (ctx.workdir / "translated.vtt").write_text(write_vtt(translated), encoding="utf-8")
    ctx.log.info(f"翻译完成: {len(translated)} 条")
    return StageResult(
        files={"srt": "translated.srt", "vtt": "translated.vtt"},
        meta={"target_language": ctx.options.target_language, "count": len(translated)},
    )


def stage_tts(ctx: PipelineContext, backend: PipelineBackend, manifest: ArtifactManifest) -> StageResult:
    """Synthesize and assemble an optional dub track."""

    if ctx.options.dubbing_mode == "off":
        return StageResult()
    translated_name = manifest.files(StageName.TRANSLATE).get("srt")
    video_name = manifest.files(StageName.DOWNLOAD).get("video")
    if not translated_name or not video_name:
        raise ValidationError("缺少翻译字幕或视频，无法配音")
    cues = parse_srt((ctx.workdir / translated_name).read_text(encoding="utf-8"))
    duration_ms = int(manifest.meta(StageName.SOURCE).get("video_duration_ms") or 0)
    if duration_ms <= 0:
        raise ValidationError("缺少视频时长，无法配音")
    if duration_ms > ctx.settings.max_tts_duration_s * 1000:
        raise TtsError("视频超过配音时长上限，请关闭配音或提高上限")
    result = backend.synthesize_dub(
        cues,
        ctx.options,
        duration_ms,
        ctx.workdir / video_name,
        ctx.workdir / "dub.wav",
        lambda value: ctx.progress(StageName.TTS, value, "合成配音"),
        ctx.is_cancelled,
    )
    meta = {
        "duration_ms": result.duration_ms,
        "chunks": result.chunks,
        "warnings": result.warnings,
        "clips": [
            {
                "text": clip.text,
                "start_ms": clip.start_ms,
                "end_ms": clip.end_ms,
                "duration_ms": clip.duration_ms,
                "tempo": clip.tempo,
                "audio_path": clip.audio_path,
            }
            for clip in result.clips
        ],
    }
    _write_json(ctx.workdir / "dub_meta.json", meta)
    for warning in result.warnings:
        ctx.log.warning(warning)
    ctx.log.info(f"配音轨完成: {result.chunks} 个分块")
    return StageResult(files={"dub": "dub.wav", "meta": "dub_meta.json"}, meta=meta)


def stage_render(ctx: PipelineContext, backend: PipelineBackend, manifest: ArtifactManifest) -> StageResult:
    """Render hard or soft subtitles, optionally with the dub track."""

    translated_name = manifest.files(StageName.TRANSLATE).get("srt")
    video_name = manifest.files(StageName.DOWNLOAD).get("video")
    if not translated_name or not video_name:
        raise ValidationError("缺少翻译字幕或视频，无法压制")
    cues = parse_srt((ctx.workdir / translated_name).read_text(encoding="utf-8"))
    input_path = ctx.workdir / video_name
    output_path = ctx.workdir / "output.mp4"
    audio_override: Path | None = None
    if ctx.options.dubbing_mode != "off":
        dub_name = manifest.files(StageName.TTS).get("dub")
        if not dub_name:
            raise TtsError("已开启配音但没有找到配音轨")
        audio_override = ctx.workdir / dub_name
    if ctx.options.subtitle_mode == "hard":
        result = backend.render_hard(
            input_path,
            output_path,
            cues,
            ctx.options,
            audio_override,
            lambda value: ctx.progress(StageName.RENDER, value, "压制硬字幕"),
            ctx.is_cancelled,
        )
        subs_name = "subs.ass"
    else:
        result = backend.render_soft(
            input_path,
            output_path,
            cues,
            ctx.options,
            audio_override,
            lambda value: ctx.progress(StageName.RENDER, value, "封装软字幕"),
            ctx.is_cancelled,
        )
        subs_name = "subs.srt"
    files = {"output": Path(result.output_path).name}
    if (ctx.workdir / subs_name).exists():
        files["subs"] = subs_name
    ctx.log.info(f"压制完成: {result.mode} / {result.encoder}")
    return StageResult(
        files=files,
        meta={
            "mode": result.mode,
            "encoder": result.encoder,
            "duration_ms": result.duration_ms,
            "warnings": list(result.warnings),
        },
    )


def stage_upload(ctx: PipelineContext, backend: PipelineBackend, manifest: ArtifactManifest) -> StageResult:
    """Upload output video and subtitle files."""

    output_name = manifest.files(StageName.RENDER).get("output")
    if not output_name:
        raise ValidationError("缺少成片，无法上传")
    base = sanitize_filename(manifest.meta(StageName.DOWNLOAD).get("title") or ctx.task.title or "video")
    target = ctx.options.target_language
    uploads: list[tuple[Path, str]] = [
        (ctx.workdir / output_name, f"{base}.{target}.mp4")
    ]
    for stage, kind, label in (
        (StageName.TRANSLATE, "srt", f"{base}.{target}.srt"),
        (StageName.TRANSLATE, "vtt", f"{base}.{target}.vtt"),
        (StageName.SOURCE, "srt", f"{base}.source.srt"),
        (StageName.SOURCE, "vtt", f"{base}.source.vtt"),
    ):
        name = manifest.files(stage).get(kind)
        if name:
            uploads.append((ctx.workdir / name, label))
    total_bytes = sum(path.stat().st_size for path, _name in uploads if path.exists())
    if total_bytes > ctx.settings.max_upload_bytes:
        raise UploadError(
            f"待上传文件共 {total_bytes // (1024 * 1024)} MB，超过上限 "
            f"{ctx.settings.max_upload_bytes // (1024 * 1024)} MB"
        )
    results = backend.upload(
        uploads,
        ctx.options,
        lambda value: ctx.progress(StageName.UPLOAD, value, "上传到网盘"),
        ctx.is_cancelled,
    )
    payload = {
        "uploads": [dataclasses.asdict(item) for item in results],
    }
    _write_json(ctx.workdir / "upload.json", payload)
    for item in results:
        ctx.log.info(f"上传完成: {item.backend} {item.location}")
    return StageResult(files={"result": "upload.json"}, meta=payload)
