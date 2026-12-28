"""ASR mode selection and provider construction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from vidtrans.config import Settings
from vidtrans.domain.errors import AsrUnavailableError, ConfigError
from vidtrans.domain.transcript import Segment
from vidtrans.infra.device import detect_cuda
from vidtrans.providers.asr.base import AsrProvider
from vidtrans.providers.asr.factory import build_asr_provider, validate_asr_config
from vidtrans.providers.asr.faster_whisper import FasterWhisperProvider
from vidtrans.runtime.models import local_model_path
from vidtrans.services.settings_service import SettingsService

AsrMode = Literal["cloud", "local_gpu", "local_cpu"]


@dataclass(slots=True)
class TranscriptionResult:
    """Result of an ASR run including the chosen mode and warnings."""

    segments: list[Segment]
    mode: AsrMode
    warnings: list[str] = field(default_factory=list)


def resolve_asr_mode(
    requested: str,
    *,
    cloud_configured: bool,
    cuda_available: bool,
) -> AsrMode:
    """Resolve ``auto`` and validate explicit provider choices."""

    if requested == "auto":
        if cloud_configured:
            return "cloud"
        return "local_gpu" if cuda_available else "local_cpu"
    if requested == "cloud":
        if not cloud_configured:
            raise AsrUnavailableError("云 ASR 尚未配置，请在设置中填写 API Key / 模型")
        return "cloud"
    if requested == "local_gpu":
        if not cuda_available:
            raise AsrUnavailableError("未检测到 CUDA 设备，请改用云 ASR 或本地 CPU")
        return "local_gpu"
    if requested == "local_cpu":
        return "local_cpu"
    raise AsrUnavailableError(f"未知的 ASR 模式: {requested}")


class AsrService:
    """Build the right ASR provider from user settings."""

    def __init__(
        self,
        settings: Settings,
        settings_service: SettingsService,
        *,
        cuda_detector: Callable[[], bool] = detect_cuda,
        client_factory: Callable[..., Any] | None = None,
        provider_factory: Callable[..., AsrProvider] | None = None,
    ) -> None:
        self._settings = settings
        self._settings_service = settings_service
        self._cuda_detector = cuda_detector
        self._client_factory = client_factory
        self._provider_factory = provider_factory

    def cloud_configured(self) -> bool:
        """Return whether the saved cloud ASR config can build a provider."""

        config = self._settings_service.get_provider("asr_cloud")
        try:
            validate_asr_config(config)
        except ConfigError:
            return False
        return True

    def resolve_mode(self, requested: str) -> AsrMode:
        return resolve_asr_mode(
            requested,
            cloud_configured=self.cloud_configured(),
            cuda_available=bool(self._cuda_detector()),
        )

    def build_provider(
        self,
        mode: AsrMode,
        model_override: str | None = None,
        *,
        allow_cuda_fallback: bool = False,
    ) -> AsrProvider:
        """Build the concrete provider for a resolved mode.

        ``allow_cuda_fallback`` makes local GPU selection use the provider's
        ``auto`` device so a CUDA model load failure can fall back to CPU with a
        warning when the user chose ``asr_provider=auto``.
        """

        if self._provider_factory is not None:
            return self._provider_factory(mode)
        if mode == "cloud":
            config = dict(self._settings_service.get_provider("asr_cloud"))
            if model_override:
                config["model"] = model_override
            try:
                return build_asr_provider(
                    config,
                    client_factory=self._client_factory,
                    ffmpeg_path=self._settings.ffmpeg_path,
                )
            except ConfigError as exc:
                raise AsrUnavailableError(exc.message) from exc
        local = self._settings_service.get_provider("local_asr")
        model_name = str(model_override or local.get("model") or "small")
        device = ("auto" if allow_cuda_fallback else "cuda") if mode == "local_gpu" else "cpu"
        compute_type = str(local.get("compute_type") or "auto")
        installed = local_model_path(self._settings, model_name)
        return FasterWhisperProvider(
            # A managed copy has a flat pinned snapshot directory; loading it
            # directly avoids a network download and HF cache layout ambiguity.
            model_name=str(installed) if installed is not None else model_name,
            device=device,
            compute_type=compute_type,
            cuda_detector=self._cuda_detector,
            model_dir=self._settings.models_dir / "whisper",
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
        mode = self.resolve_mode(requested)
        provider = self.build_provider(
            mode,
            model,
            allow_cuda_fallback=(requested == "auto" and mode == "local_gpu"),
        )
        segments = provider.transcribe(audio_path, language, on_progress, is_cancelled)
        return TranscriptionResult(
            segments=segments, mode=mode, warnings=list(getattr(provider, "warnings", []))
        )
