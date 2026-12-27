"""Optional local GPU capability detection (CUDA, NVENC, VideoToolbox)."""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass

from vidtrans.config import Settings
from vidtrans.infra.process import ProcessRunner

SUPPORTED_HARDWARE_ENCODERS = ("h264_nvenc", "h264_videotoolbox")


@dataclass(frozen=True, slots=True)
class DeviceCapabilities:
    """Capabilities surfaced to the API and used for auto selection."""

    cuda_available: bool
    hardware_encoders: tuple[str, ...]
    local_asr_available: bool = True


@functools.lru_cache(maxsize=1)
def detect_cuda() -> bool:
    """Return whether CTranslate2 sees a usable CUDA device."""

    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:  # noqa: BLE001 - missing wheel/driver should mean "no CUDA"
        return False


def parse_encoder_listing(output: str) -> set[str]:
    """Extract supported H.264 encoders from ``ffmpeg -encoders`` output."""

    names: set[str] = set()
    for line in output.splitlines():
        match = re.search(r"\bh264_(?:nvenc|videotoolbox)\b", line)
        if match:
            names.add(match.group(0))
    return names


@functools.lru_cache(maxsize=8)
def detect_ffmpeg_encoders(ffmpeg_path: str) -> tuple[str, ...]:
    """Return supported hardware encoders reported by the local ffmpeg."""

    runner = ProcessRunner()
    result = runner.run([ffmpeg_path, "-hide_banner", "-encoders"], timeout_s=15, capture_stdout=True)
    if not result.ok:
        return ()
    found = parse_encoder_listing(result.stdout)
    return tuple(encoder for encoder in SUPPORTED_HARDWARE_ENCODERS if encoder in found)


def probe_encoder(ffmpeg_path: str, encoder: str, *, runner: ProcessRunner | None = None) -> bool:
    """Run a tiny test encode to prove the encoder is actually usable."""

    if encoder not in SUPPORTED_HARDWARE_ENCODERS:
        return False
    active_runner = runner or ProcessRunner()
    result = active_runner.run(
        [
            ffmpeg_path,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=0.2",
            "-frames:v",
            "3",
            "-c:v",
            encoder,
            "-f",
            "null",
            "-",
        ],
        timeout_s=20,
    )
    return result.ok


def get_capabilities(settings: Settings) -> DeviceCapabilities:
    """Collect optional local capabilities without failing on missing tools."""

    encoders: tuple[str, ...] = ()
    ffmpeg = settings.ffmpeg_path
    if ffmpeg:
        candidates = detect_ffmpeg_encoders(ffmpeg)
        encoders = tuple(encoder for encoder in candidates if probe_encoder(ffmpeg, encoder))
    return DeviceCapabilities(
        cuda_available=detect_cuda(),
        hardware_encoders=encoders,
        local_asr_available=True,
    )


def clear_capability_caches() -> None:
    """Clear caches after changing ffmpeg or driver (used by tests)."""

    detect_cuda.cache_clear()
    detect_ffmpeg_encoders.cache_clear()
