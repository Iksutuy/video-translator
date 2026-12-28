"""Pinned runtime tool and local ASR model catalog.

All downloads are restricted to the hosts listed here and every asset is
pinned by version, URL, byte size and SHA-256 digest.  Update this module
deliberately when rotating tool versions.

ASR models come from two families: pinned faster-whisper snapshots on Hugging
Face (:data:`WHISPER_MODELS`) and pinned sherpa-onnx ``.tar.bz2`` archives on
GitHub releases (:data:`SHERPA_MODELS`).  :func:`list_asr_models` exposes both
in UI order; :func:`get_asr_model` and :func:`model_kind` are the shared lookup
helpers used by the runtime, providers and API layers.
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
# Hosts allowed for managed font downloads only (pinned raw GitHub URL below).
FONT_DOWNLOAD_HOSTS = frozenset({"raw.githubusercontent.com"})
# Hosts allowed for model downloads (Hugging Face Hub and its LFS CDNs).
MODEL_DOWNLOAD_HOSTS = frozenset(
    {"huggingface.co", "hf.co", "cdn-lfs.huggingface.co", "cdn-lfs-us-1.huggingface.co"}
)

# sherpa-onnx ASR archives are GitHub release assets; downloads reuse
# TOOL_DOWNLOAD_HOSTS for both the initial URL and redirect targets.
SHERPA_ASR_BASE = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
)
# Display label for the multilingual faster-whisper family (99 languages).
WHISPER_LANGUAGES: tuple[str, ...] = ("多语言",)
# Qwen3-ASR-0.6B supports 30 languages plus 22 Chinese dialects.
QWEN3_ASR_LANGUAGES: tuple[str, ...] = ("多语言（52 种）",)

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
        kind: Model family kind (always ``whisper``).
        languages: Supported language codes (``multilingual`` for Whisper).
        license: Human-readable license name.
        notes: UI/description note.
    """

    name: str
    label: str
    repo_id: str
    revision: str
    size_bytes: int
    lfs_sha256: Mapping[str, str]
    kind: str = "whisper"
    languages: tuple[str, ...] = WHISPER_LANGUAGES
    license: str = "MIT"
    notes: str = "OpenAI Whisper 多语言模型（faster-whisper 快照，MIT 许可）。"


@dataclass(frozen=True, slots=True)
class SherpaModelSpec:
    """Pinned sherpa-onnx ASR archive on GitHub releases.

    Attributes:
        name: Short model id used in API paths (e.g. ``sensevoice-small``).
        label: Human-readable display label.
        kind: Model family: ``sherpa_x_asr``, ``sherpa_sense_voice`` or
            ``sherpa_qwen3_asr``.
        version: Archive release date (e.g. ``2025-09-09``) used in the
            install path ``<data>/models/asr/<name>/<version>``.
        url: HTTPS download URL on a whitelisted host.
        archive_name: Release asset filename (``.tar.bz2``).
        sha256: Expected lowercase SHA-256 hex digest of the archive bytes.
        size_bytes: Expected archive size in bytes.
        languages: Supported language codes (short strings).
        license: Human-readable license name.
        notes: UI/description note.
        required_files: Relative file globs (or ``dir/`` directory patterns)
            that must exist after extraction for the model to be complete.
    """

    name: str
    label: str
    kind: str
    version: str
    url: str
    archive_name: str
    sha256: str
    size_bytes: int
    languages: tuple[str, ...]
    license: str
    notes: str
    required_files: tuple[str, ...]


AsrModelSpec = WhisperModelSpec | SherpaModelSpec


@dataclass(frozen=True, slots=True)
class FontSpec:
    """Pinned managed subtitle font asset.

    Attributes:
        name: Installed font filename under ``<data>/fonts/``.
        family: Font family name matched by the environment font check.
        url: HTTPS download URL on a whitelisted host.
        sha256: Expected lowercase SHA-256 hex digest of the font file.
        size_bytes: Expected exact size of the font file in bytes.
        license: SPDX license identifier of the redistributed font.
    """

    name: str
    family: str
    url: str
    sha256: str
    size_bytes: int
    license: str


# Managed CJK subtitle font (Noto Sans CJK SC Regular, SIL Open Font License
# 1.1).  Pinned to a commit, exact size and digest; update deliberately.
MANAGED_FONT = FontSpec(
    name="NotoSansCJKsc-Regular.otf",
    family="Noto Sans CJK SC",
    url=(
        "https://raw.githubusercontent.com/notofonts/noto-cjk/"
        "f8d157532fbfaeda587e826d4cd5b21a49186f7c/Sans/OTF/SimplifiedChinese/"
        "NotoSansCJKsc-Regular.otf"
    ),
    sha256="2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
    size_bytes=16_437_364,
    license="OFL-1.1",
)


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
        label="tiny（最快，低准确率）",
        repo_id="Systran/faster-whisper-tiny",
        revision="d90ca5fe260221311c53c58e660288d3deb8d356",
        size_bytes=78_207_087,
        lfs_sha256={
            "model.bin": "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"
        },
    ),
    "base": WhisperModelSpec(
        name="base",
        label="base",
        repo_id="Systran/faster-whisper-base",
        revision="ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        size_bytes=147_886_409,
        lfs_sha256={
            "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"
        },
    ),
    "small": WhisperModelSpec(
        name="small",
        label="small（默认 CPU 推荐）",
        repo_id="Systran/faster-whisper-small",
        revision="536b0662742c02347bc0e980a01041f333bce120",
        size_bytes=486_215_847,
        lfs_sha256={
            "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"
        },
    ),
    "medium": WhisperModelSpec(
        name="medium",
        label="medium",
        repo_id="Systran/faster-whisper-medium",
        revision="08e178d48790749d25932bbc082711ddcfdfbc4f",
        size_bytes=1_530_575_217,
        lfs_sha256={
            "model.bin": "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"
        },
    ),
    "large-v3": WhisperModelSpec(
        name="large-v3",
        label="large-v3",
        repo_id="Systran/faster-whisper-large-v3",
        revision="edaa852ec7e145841d8ffdb056a99866b5f0a478",
        size_bytes=3_090_839_273,
        lfs_sha256={
            "model.bin": "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"
        },
    ),
    "large-v3-turbo": WhisperModelSpec(
        name="large-v3-turbo",
        label="large-v3-turbo（质量高，需更多内存）",
        repo_id="mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        revision="0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        size_bytes=1_621_668_947,
        lfs_sha256={
            "model.bin": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"
        },
        notes="Whisper large-v3 蒸馏加速版（faster-whisper 快照，MIT 许可）。",
    ),
}


def _sherpa_model(
    *,
    name: str,
    label: str,
    kind: str,
    version: str,
    archive_name: str,
    sha256: str,
    size_bytes: int,
    languages: tuple[str, ...],
    license: str,
    notes: str,
    required_files: tuple[str, ...],
) -> SherpaModelSpec:
    """Build one pinned sherpa-onnx archive catalog entry.

    The download URL is derived from :data:`SHERPA_ASR_BASE` and
    ``archive_name`` so every entry stays on the whitelisted GitHub host.
    """
    return SherpaModelSpec(
        name=name,
        label=label,
        kind=kind,
        version=version,
        url=f"{SHERPA_ASR_BASE}{archive_name}",
        archive_name=archive_name,
        sha256=sha256,
        size_bytes=size_bytes,
        languages=languages,
        license=license,
        notes=notes,
        required_files=required_files,
    )


SHERPA_MODELS: dict[str, SherpaModelSpec] = {
    "x-asr-zh-en": _sherpa_model(
        name="x-asr-zh-en",
        label="X-ASR 中英（带标点）",
        kind="sherpa_x_asr",
        version="2026-06-03",
        archive_name=(
            "sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03.tar.bz2"
        ),
        sha256="5d02c36d7b44e886b7c8f0d8e051f8713acab96c264bb6ef9e718be39a6a2224",
        size_bytes=136_396_739,
        languages=("zh", "en"),
        license="Apache-2.0",
        notes="中英双语 Zipformer transducer（带标点，int8 量化）。",
        required_files=(
            "encoder*.int8.onnx",
            "decoder*.onnx",
            "joiner*.int8.onnx",
            "tokens.txt",
        ),
    ),
    "sensevoice-small": _sherpa_model(
        name="sensevoice-small",
        label="SenseVoice Small",
        kind="sherpa_sense_voice",
        version="2025-09-09",
        archive_name=(
            "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2"
        ),
        sha256="7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63",
        size_bytes=165_783_878,
        languages=("zh", "en", "ja", "ko", "yue"),
        license="FunASR Model License 1.1",
        notes="中英日韩粤 CTC（int8 量化）。",
        required_files=("model.int8.onnx", "tokens.txt"),
    ),
    "qwen3-asr-0.6b": _sherpa_model(
        name="qwen3-asr-0.6b",
        label="Qwen3-ASR 0.6B",
        kind="sherpa_qwen3_asr",
        version="2026-03-25",
        archive_name="sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2",
        sha256="393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96",
        size_bytes=878_702_423,
        languages=QWEN3_ASR_LANGUAGES,
        license="Apache-2.0",
        notes="52 种语言与中文方言（0.6B int8 量化）。",
        required_files=(
            "conv_frontend.onnx",
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "tokenizer/",
        ),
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


def get_sherpa_model(name: str) -> SherpaModelSpec | None:
    """Return the pinned sherpa-onnx model spec for an exact catalog name."""

    return SHERPA_MODELS.get(name)


def list_asr_models() -> list[AsrModelSpec]:
    """Return all local ASR models in UI order.

    Whisper models come first (tiny, base, small, medium, large-v3,
    large-v3-turbo) followed by the sherpa-onnx models (x-asr-zh-en,
    sensevoice-small, qwen3-asr-0.6b).
    """

    return [*WHISPER_MODELS.values(), *SHERPA_MODELS.values()]


def get_asr_model(name: str) -> AsrModelSpec | None:
    """Return the local ASR model spec for an exact catalog name, or ``None``."""

    whisper = WHISPER_MODELS.get(name)
    if whisper is not None:
        return whisper
    return SHERPA_MODELS.get(name)


def model_kind(name: str) -> str | None:
    """Return the model family kind for ``name``, or ``None`` when unknown.

    Kinds are ``whisper``, ``sherpa_x_asr``, ``sherpa_sense_voice`` and
    ``sherpa_qwen3_asr``.
    """

    spec = get_asr_model(name)
    return spec.kind if spec is not None else None
