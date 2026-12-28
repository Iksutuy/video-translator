"""Real provider container used by the worker."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from vidtrans.config import Settings
from vidtrans.domain.errors import ConfigError, RenderError, TaskCancelled, TtsError
from vidtrans.domain.models import DownloadResult, VideoInfo
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.infra.device import get_capabilities
from vidtrans.infra.process import ProcessRunner
from vidtrans.media.audio import extract_audio
from vidtrans.media.dub import DubResult, build_dub_track
from vidtrans.media.probe import MediaInfo, probe_media
from vidtrans.media.render import (
    RenderResult,
    render_hard,
    render_soft,
    select_encoder,
)
from vidtrans.platforms.ytdlp import SubtitleChoice, YtDlpDownloader
from vidtrans.providers.tts.base import TtsRequest
from vidtrans.providers.tts.factory import build_tts_provider, validate_tts_config
from vidtrans.providers.upload.base import UploadResult
from vidtrans.providers.upload.factory import (
    LocalConfig,
    S3Config,
    WebDavConfig,
    build_uploader,
)
from vidtrans.services.asr_service import AsrService, TranscriptionResult
from vidtrans.services.settings_service import SettingsService
from vidtrans.services.translation_service import TranslationService
from vidtrans.services.tts_service import TtsService

# Share of the TTS stage progress spent on per-cue synthesis; the remaining
# share covers assembling the chunked dub track.
_SYNTHESIS_PROGRESS_SHARE = 0.85


class RuntimeBackend:
    """Connect pipeline stage calls to concrete providers."""

    def __init__(
        self,
        settings: Settings,
        settings_service: SettingsService,
        cache: Any | None = None,
        *,
        runner: ProcessRunner | None = None,
        downloader: YtDlpDownloader | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.settings_service = settings_service
        self.cache = cache
        self.runner = runner or ProcessRunner()
        self.downloader = downloader or YtDlpDownloader(self.runner, settings=settings)
        self.client_factory = client_factory
        self._asr = AsrService(settings, settings_service, client_factory=client_factory)
        self._translation = TranslationService(
            settings=settings,
            settings_service=settings_service,
            cache=cache,
            client_factory=client_factory,
        )

    def check_ready(self) -> None:
        """Fail fast in prepare when required media tools are missing."""

        missing: list[str] = []
        for name, value in (
            ("ffmpeg", self.settings.ffmpeg_path),
            ("ffprobe", self.settings.ffprobe_path),
        ):
            if not value or (not Path(value).is_file() and shutil.which(value) is None):
                missing.append(name)
        if missing:
            raise ConfigError(
                "找不到 " + "/".join(missing) + "，请安装或设置 VIDTRANS_FFMPEG / VIDTRANS_FFPROBE"
            )

    def probe(self, url: str, cookie_path: Path | None) -> VideoInfo:
        return self.downloader.probe(url, cookie_path)

    def download(
        self,
        url: str,
        options: TaskOptions,
        target_dir: Path,
        subtitle_choice: SubtitleChoice | None,
        cookie_path: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> DownloadResult:
        return self.downloader.download(
            url,
            options,
            target_dir,
            subtitle_choice,
            cookie_path,
            on_progress,
            is_cancelled,
        )

    def probe_media(self, path: Path) -> MediaInfo:
        return probe_media(path, self.settings, runner=self.runner)

    def extract_audio(
        self, input_path: Path, output_path: Path, is_cancelled: Callable[[], bool]
    ) -> Path:
        ffmpeg = self.settings.ffmpeg_path
        if not ffmpeg:
            raise ConfigError("找不到 ffmpeg，请安装并设置 VIDTRANS_FFMPEG")
        return extract_audio(
            input_path, output_path, ffmpeg, runner=self.runner, is_cancelled=is_cancelled
        )

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        requested: str,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
        model: str | None = None,
    ) -> TranscriptionResult:
        return self._asr.transcribe(
            audio_path, language, requested, on_progress, is_cancelled, model=model
        )

    def translate(
        self,
        cues: Sequence[Cue],
        options: TaskOptions,
        on_progress: Callable[[float], None],
    ) -> list[Cue]:
        return self._translation.translate(cues, options, on_progress)

    def has_tts(self) -> bool:
        """Return whether cloud TTS is configured (legacy or native protocol)."""

        config = self.settings_service.get_provider("tts_cloud")
        voice = config.get("voice") or config.get("default_voice")
        if not voice:
            return False
        try:
            validate_tts_config(config)
        except ConfigError:
            return False
        return True

    def synthesize_dub(
        self,
        cues: Sequence[Cue],
        options: TaskOptions,
        video_duration_ms: int,
        original_audio: Path,
        output_path: Path,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> DubResult:
        config = self.settings_service.get_provider("tts_cloud")
        if not self.has_tts():
            raise TtsError("尚未配置云 TTS（base_url / api_key / model）")
        voice = options.tts_voice or config.get("voice") or config.get("default_voice") or ""
        if not voice:
            raise TtsError("未配置 TTS 音色")
        provider = build_tts_provider(config, client_factory=self.client_factory)
        provider_id = str(config.get("provider_id") or "openai").strip().lower() or "openai"
        response_format = str(config.get("response_format") or "mp3")
        service = TtsService(
            provider,
            # Cache entries must not be shared across different TTS providers
            # that happen to use the same model name or protocol.
            provider_model=f"{config['base_url']}|{config['model']}|{provider_id}",
            cache_dir=self.settings.tts_cache_dir,
            cache=self.cache,
            duration_probe=lambda path: self.probe_media(path).duration_ms,
        )
        request = TtsRequest(
            voice=str(voice),
            speed=options.tts_speed,
            language=options.target_language,
            mix_original_volume=options.tts_mix_original_volume,
            max_tempo=options.tts_max_tempo,
            overlap_warn_ms=options.tts_overlap_warn_ms,
            max_duration_s=self.settings.max_tts_duration_s,
            response_format=response_format,
        )

        def report_synthesis(value: float) -> None:
            clamped = min(1.0, max(0.0, value))
            on_progress(clamped * _SYNTHESIS_PROGRESS_SHARE)

        result = service.synthesize_cues(
            cues,
            request,
            report_synthesis,
            is_cancelled,
            video_duration_ms=video_duration_ms,
        )
        ffmpeg = self.settings.ffmpeg_path
        if not ffmpeg:
            raise TtsError("找不到 ffmpeg，无法合成配音轨")
        source_audio: Path | None = None
        if options.dubbing_mode == "mix" and self.probe_media(original_audio).has_audio:
            source_audio = original_audio

        def report_dub(value: float) -> None:
            clamped = min(1.0, max(0.0, value))
            on_progress(_SYNTHESIS_PROGRESS_SHARE + (1.0 - _SYNTHESIS_PROGRESS_SHARE) * clamped)

        return build_dub_track(
            result.clips,
            video_duration_ms,
            options.dubbing_mode,
            source_audio,
            output_path,
            mix_volume=options.tts_mix_original_volume,
            ffmpeg_path=ffmpeg,
            runner=self.runner,
            is_cancelled=is_cancelled,
            on_progress=report_dub,
        )

    def _encoder(self, options: TaskOptions):
        capabilities = get_capabilities(self.settings)
        return select_encoder(options.encoder, capabilities)

    def _media_tools(self) -> tuple[str, str]:
        ffmpeg = self.settings.ffmpeg_path
        ffprobe = self.settings.ffprobe_path
        if not ffmpeg or not ffprobe:
            raise RenderError("找不到 ffmpeg/ffprobe，请安装并设置路径")
        return ffmpeg, ffprobe

    def _render_font_name(self) -> str:
        """Resolve the installed subtitle family for ASS rendering.

        Uses the same fallback-aware font resolution as the environment check
        (platform font directories plus the managed ``<data>/fonts``) so the
        ASS ``Fontname`` matches the family that actually satisfied the check
        even when the configured family is absent and a fallback is used.
        Falls back to the configured family when resolution fails.
        """

        requested = self.settings.font_name
        try:
            from vidtrans.cli import resolve_subtitle_font

            match = resolve_subtitle_font(self.settings)
        except Exception:  # noqa: BLE001 - font probing must never break render
            return requested
        return match.family if match is not None else requested

    def render_hard(
        self,
        input_path: Path,
        output_path: Path,
        cues: Sequence[Cue],
        options: TaskOptions,
        audio_override: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> RenderResult:
        ffmpeg, ffprobe = self._media_tools()
        choice = self._encoder(options)
        result = render_hard(
            input_path,
            output_path,
            cues,
            encoder=choice,
            preset=options.encoder_preset,
            crf=options.crf,
            style_preset=options.style_preset,
            font_name=self._render_font_name(),
            audio_override=audio_override,
            ffmpeg_path=ffmpeg,
            ffprobe_path=ffprobe,
            fonts_dir=self.settings.data_path / "fonts",
            runner=self.runner,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
        )
        return RenderResult(
            output_path=result.output_path,
            mode=result.mode,
            duration_ms=result.duration_ms,
            encoder=result.encoder,
            warnings=tuple(choice.warnings) + tuple(result.warnings),
        )

    def render_soft(
        self,
        input_path: Path,
        output_path: Path,
        cues: Sequence[Cue],
        options: TaskOptions,
        audio_override: Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> RenderResult:
        ffmpeg, ffprobe = self._media_tools()
        return render_soft(
            input_path,
            output_path,
            cues,
            audio_override=audio_override,
            ffmpeg_path=ffmpeg,
            ffprobe_path=ffprobe,
            runner=self.runner,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
        )

    def _build_uploader(self, options: TaskOptions):
        config = self.settings_service.get_provider("upload")
        backend = options.upload_backend or config.get("backend") or "local"
        if backend == "local":
            local = config.get("local") or {}
            root = local.get("root") or str(self.settings.output_dir)
            return build_uploader(LocalConfig(Path(str(root))))
        if backend == "s3":
            s3 = config.get("s3") or {}
            return build_uploader(
                S3Config(
                    endpoint_url=s3.get("endpoint_url") or None,
                    region=s3.get("region") or None,
                    access_key=str(s3.get("access_key") or ""),
                    secret_key=str(s3.get("secret_key") or ""),
                    bucket=str(s3.get("bucket") or ""),
                    prefix=str(s3.get("prefix") or ""),
                    path_style=bool(s3.get("path_style")),
                )
            )
        if backend == "webdav":
            webdav = config.get("webdav") or {}
            return build_uploader(
                WebDavConfig(
                    base_url=str(webdav.get("base_url") or ""),
                    username=str(webdav.get("username") or ""),
                    password=str(webdav.get("password") or ""),
                    root_path=str(webdav.get("root_path") or ""),
                )
            )
        raise ConfigError(f"未知上传后端: {backend}")

    def upload(
        self,
        files: Sequence[tuple[Path, str]],
        options: TaskOptions,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[UploadResult]:
        uploader = self._build_uploader(options)
        results: list[UploadResult] = []
        total = max(1, len(files))
        for index, (path, name) in enumerate(files):
            if is_cancelled():
                raise TaskCancelled("上传已取消")
            result = uploader.upload(
                path,
                options.remote_dir,
                name,
                lambda done, size, idx=index: on_progress(
                    (idx + (done / size if size else 1.0)) / total
                ),
                is_cancelled,
            )
            results.append(result)
        on_progress(1.0)
        return results
