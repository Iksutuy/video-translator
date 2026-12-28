"""Pinned runtime tool and faster-whisper model catalog.

All downloads are restricted to the hosts listed here and every asset is
pinned by version, URL, byte size and SHA-256 digest.  Update this module
deliberately when rotating tool versions.
"""

from __future__ import annotations

import platform as platform_module
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field

YTDLP_VERSION = "2026.12.12"
FFMPEG_VERSION = "b6.1.1"

YTDLP_RELEASE_BASE = f"https://github.com/yt-dlp/yt-dlp/releases/download/{YTDLP_VERSION}"
FFMPEG_STATIC_BASE = (
    f"https://github.com/eugeneware/ffmpeg-static/releases/download/{FFMPEG_VERSION}"
)

# Hosts allowed for tool downloads (initial URL and any redirect target).
TOOL_DOWNLOAD_HOSTS = frozenset({"github.com", "release-assets.githubusercontent.com"})
# Hosts allowed for model downloads (Hugging Face Hub and its LFS CDNs).
MODEL_DOWNLOAD_HOSTS = frozenset(
    {"huggingface.co", "hf.co", "cdn-lfs.huggingface.co", "cdn-lfs-us-1.huggingface.co"}
)

TOOL_IDS: tuple[str, ...] = ("yt-dlp", "ffmpeg")
# Mapping from short build-script platform names to catalog platform keys.
FFMPEG_PLATFORMS: Mapping[str, str] = {
    "linux": "linux-x64",
    "win": "win32-x64",
    "mac": "darwin-arm64",
}


@dataclass(frozen=True, slots=True)
class DownloadAsset:
    """One downloadable file belonging to a tool release.

    Attributes:
        component: Logical component installed by this file (``yt-dlp``,
            ``ffmpeg`` or ``ffprobe``).
        filename: Release asset filename (``.gz`` assets are decompressed to a
            single binary; no archive extraction is performed).
        url: HTTPS download URL on a whitelisted host.
        sha256: Expected lowercase SHA-256 hex digest of the downloaded bytes.
        size_bytes: Expected size of the downloaded file in bytes.
    """

    component: str
    filename: str
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class ToolRelease:
    """One installable version of a managed tool."""

    version: str
    label: str
    notes: str
    assets: Mapping[str, tuple[DownloadAsset, ...]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Catalog entry for a managed tool; ``releases[0]`` is the latest."""

    id: str
    label: str
    description: str
    notes: str
    releases: tuple[ToolRelease, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class WhisperModelSpec:
    """Pinned faster-whisper model snapshot on Hugging Face.

    Attributes:
        name: Short model name used in API paths (e.g. ``small``).
        label: Human-readable display label.
        repo_id: Hugging Face repository, e.g. ``Systran/faster-whisper-small``.
        revision: Pinned commit SHA for the snapshot.
        size_bytes: Total snapshot download size in bytes.
        lfs_sha256: Expected LFS SHA-256 digests keyed by relative filename.
    """

    name: str
    label: str
    repo_id: str
    revision: str
    size_bytes: int
    lfs_sha256: Mapping[str, str]


def platform_key(system: str | None = None, machine: str | None = None) -> str:
    """Return a normalized ``<os>-<arch>`` platform key.

    Args:
        system: ``sys.platform``-style value; defaults to the current platform.
        machine: ``platform.machine()``-style value; defaults to the current host.

    Returns:
        A key such as ``linux-x64``, ``darwin-arm64`` or ``win32-x64``.
    """

    raw_system = (system or sys.platform).lower()
    if raw_system.startswith("win"):
        os_name = "win32"
    elif raw_system == "darwin":
        os_name = "darwin"
    else:
        os_name = "linux"
    raw_machine = (machine or platform_module.machine()).lower()
    arch = {
        "x86_64": "x64",
        "amd64": "x64",
        "x64": "x64",
        "aarch64": "arm64",
        "arm64": "arm64",
    }.get(raw_machine, raw_machine or "unknown")
    return f"{os_name}-{arch}"


def binary_name(component: str, platform: str) -> str:
    """Return the installed executable filename for a component on a platform."""

    suffix = ".exe" if platform.startswith("win") else ""
    return f"{component}{suffix}"


def _ytdlp_release() -> ToolRelease:
    """Build the pinned yt-dlp release entry."""

    entries = (
        ("win32-x64", "yt-dlp.exe", "4ecf269cf8d492df9a1e5c8b52658a2b531bb18cb7739045229707fa3d8c76b6", 23_676_803),
        ("linux-x64", "yt-dlp_linux", "57fb976d662123be366065e364f0f4a8924007c2988c7b1ca3b309201333cc7a", 41_443_808),
        ("darwin-arm64", "yt-dlp_macos", "1f5896e8d8f6a29c97ce1b9831923284cbe852d086a52b9d7286065e5bbed619", 37_929_376),
    )
    assets: dict[str, tuple[DownloadAsset, ...]] = {}
    for key, filename, digest, size_bytes in entries:
        assets[key] = (
            DownloadAsset(
                component="yt-dlp",
                filename=filename,
                url=f"{YTDLP_RELEASE_BASE}/{filename}",
                sha256=digest,
                size_bytes=size_bytes,
            ),
        )
    return ToolRelease(
        version=YTDLP_VERSION,
        label="latest",
        notes="Official standalone yt-dlp binary (Unlicense).",
        assets=assets,
    )


def _ffmpeg_release() -> ToolRelease:
    """Build the pinned ffmpeg-static release entry (ffmpeg + ffprobe)."""

    entries = (
        (
            "linux-x64",
            "ffmpeg-linux-x64.gz",
            "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa",
            29_354_986,
            "ffprobe-linux-x64.gz",
            "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067",
            29_276_839,
        ),
        (
            "darwin-arm64",
            "ffmpeg-darwin-arm64.gz",
            "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
            19_246_198,
            "ffprobe-darwin-arm64.gz",
            "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
            19_207_077,
        ),
        (
            "win32-x64",
            "ffmpeg-win32-x64.gz",
            "8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77",
            29_581_307,
            "ffprobe-win32-x64.gz",
            "f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d",
            29_521_644,
        ),
    )
    assets: dict[str, tuple[DownloadAsset, ...]] = {}
    for key, ff_name, ff_sha, ff_size, fp_name, fp_sha, fp_size in entries:
        assets[key] = (
            DownloadAsset(
                component="ffmpeg",
                filename=ff_name,
                url=f"{FFMPEG_STATIC_BASE}/{ff_name}",
                sha256=ff_sha,
                size_bytes=ff_size,
            ),
            DownloadAsset(
                component="ffprobe",
                filename=fp_name,
                url=f"{FFMPEG_STATIC_BASE}/{fp_name}",
                sha256=fp_sha,
                size_bytes=fp_size,
            ),
        )
    return ToolRelease(
        version=FFMPEG_VERSION,
        label="latest",
        notes="Static FFmpeg + ffprobe from ffmpeg-static (GPLv3; libass + libx264).",
        assets=assets,
    )


TOOL_CATALOG: dict[str, ToolSpec] = {
    "yt-dlp": ToolSpec(
        id="yt-dlp",
        label="yt-dlp",
        description="视频下载与元数据解析引擎",
        notes="可安装官方独立可执行文件；未激活时回退到内置 Python 模块。",
        releases=(_ytdlp_release(),),
    ),
    "ffmpeg": ToolSpec(
        id="ffmpeg",
        label="ffmpeg",
        description="音频提取、字幕烧录与媒体探测（ffmpeg + ffprobe 成对管理）",
        notes="使用 ffmpeg-static 静态构建（GPLv3，含 libass 与 libx264）。",
        releases=(_ffmpeg_release(),),
    ),
}

WHISPER_MODELS: dict[str, WhisperModelSpec] = {
    "tiny": WhisperModelSpec(
        name="tiny",
        label="Tiny",
        repo_id="Systran/faster-whisper-tiny",
        revision="d90ca5fe260221311c53c58e660288d3deb8d356",
        size_bytes=78_207_087,
        lfs_sha256={
            "model.bin": "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"
        },
    ),
    "base": WhisperModelSpec(
        name="base",
        label="Base",
        repo_id="Systran/faster-whisper-base",
        revision="ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        size_bytes=147_886_409,
        lfs_sha256={
            "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"
        },
    ),
    "small": WhisperModelSpec(
        name="small",
        label="Small",
        repo_id="Systran/faster-whisper-small",
        revision="536b0662742c02347bc0e980a01041f333bce120",
        size_bytes=486_215_847,
        lfs_sha256={
            "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"
        },
    ),
    "medium": WhisperModelSpec(
        name="medium",
        label="Medium",
        repo_id="Systran/faster-whisper-medium",
        revision="08e178d48790749d25932bbc082711ddcfdfbc4f",
        size_bytes=1_530_575_217,
        lfs_sha256={
            "model.bin": "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"
        },
    ),
    "large-v3": WhisperModelSpec(
        name="large-v3",
        label="Large v3",
        repo_id="Systran/faster-whisper-large-v3",
        revision="edaa852ec7e145841d8ffdb056a99866b5f0a478",
        size_bytes=3_090_839_273,
        lfs_sha256={
            "model.bin": "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"
        },
    ),
}


def get_tool_spec(tool: str) -> ToolSpec | None:
    """Return the catalog entry for a tool id, or ``None`` when unknown."""

    return TOOL_CATALOG.get(tool)


def get_release(tool: str, version: str) -> ToolRelease | None:
    """Return a pinned release for ``tool``/``version``, or ``None``."""

    spec = get_tool_spec(tool)
    if spec is None:
        return None
    for release in spec.releases:
        if release.version == version:
            return release
    return None


def latest_release(tool: str) -> ToolRelease | None:
    """Return the newest catalog release for a tool, or ``None``."""

    spec = get_tool_spec(tool)
    if spec is None or not spec.releases:
        return None
    return spec.releases[0]


def available_releases(tool: str, platform: str) -> list[ToolRelease]:
    """Return releases that have downloadable assets for ``platform``."""

    spec = get_tool_spec(tool)
    if spec is None:
        return []
    return [
        release
        for release in spec.releases
        if release.assets.get(platform)
    ]


def release_size(release: ToolRelease, platform: str) -> int:
    """Return the total download size of a release on ``platform``."""

    return sum(asset.size_bytes for asset in release.assets.get(platform, ()))


def ffmpeg_license_url(platform: str) -> str:
    """Return the license file URL for an ffmpeg-static platform build."""

    return f"{FFMPEG_STATIC_BASE}/{platform}.LICENSE"


def get_whisper_model(name: str) -> WhisperModelSpec | None:
    """Return the pinned Whisper model spec for an exact catalog name."""

    return WHISPER_MODELS.get(name)
