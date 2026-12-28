"""ASR mode selection and provider construction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from vidtrans.config import Settings
from vidtrans.domain.errors import AsrUnavailableError, ConfigError, ValidationError
from vidtrans.domain.transcript import Segment
from vidtrans.infra.device import detect_cuda
from vidtrans.providers.asr.base import AsrProvider
from vidtrans.providers.asr.factory import build_asr_provider, validate_asr_config
from vidtrans.providers.asr.faster_whisper import FasterWhisperProvider
from vidtrans.providers.asr.sherpa import SherpaAsrProvider
from vidtrans.runtime.catalog import get_asr_model
from vidtrans.runtime.models import installed_model_path, model_lease
from vidtrans.services.settings_service import SettingsService

AsrMode = Literal["cloud", "local_gpu", "local_cpu"]
_MAX_CPU_THREADS = 64
_SHERPA_KINDS = frozenset(
    {"sherpa_x_asr", "sherpa_sense_voice", "sherpa_qwen3_asr"}
)
_SHERPA_GPU_WARNING = "Sherpa 模型使用 CPU 推理"


def _resolve_cpu_threads(value: Any) -> int:
    """Clamp local ``cpu_threads`` to ``0..64``; invalid values mean auto (0)."""
    try:
        threads = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(_MAX_CPU_THREADS, threads))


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
        spec = get_asr_model(model_name)
        if spec is None:
            raise AsrUnavailableError(f"未知的本地 ASR 模型: {model_name}")
        cpu_threads = _resolve_cpu_threads(local.get("cpu_threads"))
        kind = getattr(spec, "kind", "whisper")
        if kind == "whisper":
            device = (
                ("auto" if allow_cuda_fallback else "cuda") if mode == "local_gpu" else "cpu"
            )
            compute_type = str(local.get("compute_type") or "auto")
            installed = installed_model_path(self._settings, model_name)
            whisper_kwargs: dict[str, Any] = {
                # A managed copy has a flat pinned snapshot directory; loading it
                # directly avoids a network download and HF cache layout ambiguity.
                "model_name": str(installed) if installed is not None else model_name,
                "device": device,
                "compute_type": compute_type,
                "cuda_detector": self._cuda_detector,
                "model_dir": self._settings.models_dir / "whisper",
            }
            if cpu_threads > 0:
                whisper_kwargs["cpu_threads"] = cpu_threads
            return FasterWhisperProvider(**whisper_kwargs)
        if kind not in _SHERPA_KINDS:
            raise AsrUnavailableError(f"未知的本地 ASR 模型类型: {kind}")
        installed = installed_model_path(self._settings, model_name)
        if installed is None:
            raise AsrUnavailableError(
                f"本地模型 {model_name} 未安装，请先在 设置 → 运行环境 下载"
            )
        warnings = [_SHERPA_GPU_WARNING] if mode == "local_gpu" else []
        return SherpaAsrProvider(
            model_name=model_name,
            model_path=installed,
            kind=kind,
            ffmpeg_path=self._settings.ffmpeg_path,
            num_threads=cpu_threads,
            warnings=warnings,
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
        """Transcribe audio; local modes hold the model lease while running."""
        mode = self.resolve_mode(requested)
        fallback = requested == "auto" and mode == "local_gpu"
        if mode == "cloud":
            # Task-level asr_model only applies to local models; the cloud
            # provider configuration owns its model name.
            provider = self.build_provider(mode, None, allow_cuda_fallback=fallback)
            segments = provider.transcribe(
                audio_path, language, on_progress, is_cancelled
            )
            return TranscriptionResult(
                segments=segments,
                mode=mode,
                warnings=list(getattr(provider, "warnings", [])),
            )
        resolved_model = str(
            model
            or self._settings_service.get_provider("local_asr").get("model")
            or "small"
        )
        if self._provider_factory is None and get_asr_model(resolved_model) is None:
            raise AsrUnavailableError(f"未知的本地 ASR 模型: {resolved_model}")
        try:
            with model_lease(self._settings, resolved_model):
                # Reuse the leased model id so provider construction cannot
                # pick a different model if settings change in between.
                provider = self.build_provider(
                    mode, resolved_model, allow_cuda_fallback=fallback
                )
                segments = provider.transcribe(
                    audio_path, language, on_progress, is_cancelled
                )
        except ValidationError as exc:
            raise AsrUnavailableError(
                f"本地模型 {resolved_model} 暂不可用，请稍后重试：{exc.message}"
            ) from exc
        return TranscriptionResult(
            segments=segments,
            mode=mode,
            warnings=list(getattr(provider, "warnings", [])),
        )
