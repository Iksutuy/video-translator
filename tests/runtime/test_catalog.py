"""Pinned runtime tool/model catalog tests."""

from __future__ import annotations

import re

from vidtrans.runtime import catalog

YTDLP_HASHES = {
    "win32-x64": ("yt-dlp.exe", "4ecf269cf8d492df9a1e5c8b52658a2b531bb18cb7739045229707fa3d8c76b6"),
    "linux-x64": ("yt-dlp_linux", "57fb976d662123be366065e364f0f4a8924007c2988c7b1ca3b309201333cc7a"),
    "darwin-arm64": ("yt-dlp_macos", "1f5896e8d8f6a29c97ce1b9831923284cbe852d086a52b9d7286065e5bbed619"),
}
FFMPEG_HASHES = {
    "linux-x64": {
        "ffmpeg": "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa",
        "ffprobe": "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067",
    },
    "darwin-arm64": {
        "ffmpeg": "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
        "ffprobe": "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
    },
    "win32-x64": {
        "ffmpeg": "8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77",
        "ffprobe": "f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d",
    },
}
MODEL_REVISIONS = {
    "tiny": "d90ca5fe260221311c53c58e660288d3deb8d356",
    "base": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "small": "536b0662742c02347bc0e980a01041f333bce120",
    "medium": "08e178d48790749d25932bbc082711ddcfdfbc4f",
    "large-v3": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
}


def test_platform_key_normalization() -> None:
    assert catalog.platform_key("linux", "x86_64") == "linux-x64"
    assert catalog.platform_key("linux", "aarch64") == "linux-arm64"
    assert catalog.platform_key("win32", "AMD64") == "win32-x64"
    assert catalog.platform_key("darwin", "arm64") == "darwin-arm64"


def test_binary_names_follow_platform() -> None:
    assert catalog.binary_name("ffmpeg", "linux-x64") == "ffmpeg"
    assert catalog.binary_name("ffprobe", "darwin-arm64") == "ffprobe"
    assert catalog.binary_name("ffmpeg", "win32-x64") == "ffmpeg.exe"
    assert catalog.binary_name("yt-dlp", "win32-x64") == "yt-dlp.exe"
    assert catalog.binary_name("yt-dlp", "linux-x64") == "yt-dlp"


def test_ytdlp_catalog_is_pinned_with_verified_hashes() -> None:
    spec = catalog.get_tool_spec("yt-dlp")
    assert spec is not None
    assert spec.id == "yt-dlp"
    assert catalog.TOOL_IDS == ("yt-dlp", "ffmpeg")
    assert spec.releases[0].version == catalog.YTDLP_VERSION == "2026.12.12"
    assert catalog.latest_release("yt-dlp") is spec.releases[0]
    release = catalog.get_release("yt-dlp", "2026.12.12")
    assert release is not None
    assert release.label == "latest"
    for platform, (filename, digest) in YTDLP_HASHES.items():
        assets = release.assets[platform]
        assert len(assets) == 1
        asset = assets[0]
        assert asset.component == "yt-dlp"
        assert asset.filename == filename
        assert asset.url == (
            f"https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/{filename}"
        )
        assert asset.sha256 == digest
        assert asset.size_bytes > 0
    assert catalog.get_release("yt-dlp", "1999.01.01") is None
    assert catalog.available_releases("yt-dlp", "linux-x64") == [release]


def test_ffmpeg_catalog_uses_ffmpeg_static_ffmpeg_and_ffprobe_gz() -> None:
    release = catalog.get_release("ffmpeg", catalog.FFMPEG_VERSION)
    assert release is not None
    assert catalog.FFMPEG_VERSION == "b6.1.1"
    base = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
    for platform, hashes in FFMPEG_HASHES.items():
        assets = release.assets[platform]
        assert {asset.component for asset in assets} == {"ffmpeg", "ffprobe"}
        by_component = {asset.component: asset for asset in assets}
        for component, digest in hashes.items():
            asset = by_component[component]
            assert asset.filename == f"{component}-{platform}.gz"
            assert asset.url == f"{base}/{component}-{platform}.gz"
            assert asset.sha256 == digest
            assert asset.size_bytes > 0
        assert catalog.release_size(release, platform) == sum(
            asset.size_bytes for asset in assets
        )
        assert catalog.ffmpeg_license_url(platform) == f"{base}/{platform}.LICENSE"
    assert catalog.available_releases("ffmpeg", "linux-x64") == [release]
    assert catalog.available_releases("ffmpeg", "linux-mips") == []


def test_download_host_whitelists() -> None:
    expected_hosts = {"github.com", "release-assets.githubusercontent.com"}
    assert expected_hosts == catalog.TOOL_DOWNLOAD_HOSTS
    assert "huggingface.co" in catalog.MODEL_DOWNLOAD_HOSTS
    assert "evil.example" not in catalog.TOOL_DOWNLOAD_HOSTS
    assert "evil.example" not in catalog.MODEL_DOWNLOAD_HOSTS


def test_whisper_model_catalog_pins_revisions_sizes_and_lfs_hashes() -> None:
    assert list(catalog.WHISPER_MODELS) == ["tiny", "base", "small", "medium", "large-v3"]
    for name, revision in MODEL_REVISIONS.items():
        model = catalog.get_whisper_model(name)
        assert model is not None
        assert model.name == name
        assert model.label
        assert model.repo_id == f"Systran/faster-whisper-{name}"
        assert model.revision == revision
        assert model.size_bytes > 0
        assert re.fullmatch(r"[0-9a-f]{64}", model.lfs_sha256["model.bin"])
    assert catalog.get_whisper_model("../evil") is None
    assert catalog.get_whisper_model("turbo") is None
    assert catalog.WHISPER_MODELS["small"].size_bytes > catalog.WHISPER_MODELS["base"].size_bytes
    assert catalog.WHISPER_MODELS["large-v3"].size_bytes > catalog.WHISPER_MODELS["medium"].size_bytes
