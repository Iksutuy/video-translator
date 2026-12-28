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
    assert {"raw.githubusercontent.com"} == catalog.FONT_DOWNLOAD_HOSTS
    assert "raw.githubusercontent.com" not in catalog.TOOL_DOWNLOAD_HOSTS
    assert "github.com" not in catalog.FONT_DOWNLOAD_HOSTS
    assert "huggingface.co" in catalog.MODEL_DOWNLOAD_HOSTS
    assert "evil.example" not in catalog.TOOL_DOWNLOAD_HOSTS
    assert "evil.example" not in catalog.FONT_DOWNLOAD_HOSTS
    assert "evil.example" not in catalog.MODEL_DOWNLOAD_HOSTS


def test_managed_font_catalog_is_pinned() -> None:
    font = catalog.MANAGED_FONT
    assert font.name == "NotoSansCJKsc-Regular.otf"
    assert font.family == "Noto Sans CJK SC"
    assert font.url == (
        "https://raw.githubusercontent.com/notofonts/noto-cjk/"
        "f8d157532fbfaeda587e826d4cd5b21a49186f7c/Sans/OTF/SimplifiedChinese/"
        "NotoSansCJKsc-Regular.otf"
    )
    assert font.size_bytes == 16_437_364
    assert font.sha256 == (
        "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b"
    )
    assert font.license == "OFL-1.1"
    parsed_host = font.url.split("/")[2]
    assert parsed_host in catalog.FONT_DOWNLOAD_HOSTS
    assert parsed_host not in catalog.TOOL_DOWNLOAD_HOSTS


def test_whisper_model_catalog_pins_revisions_sizes_and_lfs_hashes() -> None:
    assert list(catalog.WHISPER_MODELS) == [
        "tiny",
        "base",
        "small",
        "medium",
        "large-v3",
        "large-v3-turbo",
    ]
    for name, revision in MODEL_REVISIONS.items():
        model = catalog.get_whisper_model(name)
        assert model is not None
        assert model.name == name
        assert model.label
        assert model.kind == "whisper"
        assert list(model.languages) == ["多语言"]
        assert model.repo_id == f"Systran/faster-whisper-{name}"
        assert model.revision == revision
        assert model.size_bytes > 0
        assert re.fullmatch(r"[0-9a-f]{64}", model.lfs_sha256["model.bin"])
    assert catalog.get_whisper_model("../evil") is None
    assert catalog.get_whisper_model("turbo") is None
    assert catalog.WHISPER_MODELS["small"].size_bytes > catalog.WHISPER_MODELS["base"].size_bytes
    assert catalog.WHISPER_MODELS["large-v3"].size_bytes > catalog.WHISPER_MODELS["medium"].size_bytes


def test_large_v3_turbo_whisper_model_is_pinned() -> None:
    model = catalog.get_whisper_model("large-v3-turbo")
    assert model is not None
    assert model.name == "large-v3-turbo"
    assert model.label
    assert model.kind == "whisper"
    assert model.languages
    assert model.repo_id == "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    assert model.revision == "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
    assert model.size_bytes == 1_621_668_947
    assert model.lfs_sha256["model.bin"] == (
        "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", model.lfs_sha256["model.bin"])


def test_sherpa_asr_catalog_pins_archives_hashes_sizes_and_required_files() -> None:
    expected = {
        "x-asr-zh-en": {
            "kind": "sherpa_x_asr",
            "version": "2026-06-03",
            "archive_name": (
                "sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03.tar.bz2"
            ),
            "size_bytes": 136_396_739,
            "sha256": "5d02c36d7b44e886b7c8f0d8e051f8713acab96c264bb6ef9e718be39a6a2224",
            "languages": ["zh", "en"],
            "required_files": (
                "encoder*.int8.onnx",
                "decoder*.onnx",
                "joiner*.int8.onnx",
                "tokens.txt",
            ),
        },
        "sensevoice-small": {
            "kind": "sherpa_sense_voice",
            "version": "2025-09-09",
            "archive_name": (
                "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2"
            ),
            "size_bytes": 165_783_878,
            "sha256": "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63",
            "languages": ["zh", "en", "ja", "ko", "yue"],
            "required_files": ("model.int8.onnx", "tokens.txt"),
        },
        "qwen3-asr-0.6b": {
            "kind": "sherpa_qwen3_asr",
            "version": "2026-03-25",
            "archive_name": "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2",
            "size_bytes": 878_702_423,
            "sha256": "393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96",
            "languages": ["多语言（52 种）"],
            "required_files": (
                "conv_frontend.onnx",
                "encoder.int8.onnx",
                "decoder.int8.onnx",
                "tokenizer/",
            ),
        },
    }
    assert (
        catalog.SHERPA_ASR_BASE
        == "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    )
    for name, values in expected.items():
        spec = catalog.get_asr_model(name)
        assert spec is not None
        assert spec.name == name
        assert spec.label
        assert spec.kind == values["kind"]
        assert spec.version == values["version"]
        assert spec.archive_name == values["archive_name"]
        assert spec.url == catalog.SHERPA_ASR_BASE + spec.archive_name
        assert spec.size_bytes == values["size_bytes"]
        assert spec.sha256 == values["sha256"]
        assert re.fullmatch(r"[0-9a-f]{64}", spec.sha256)
        assert list(spec.languages) == values["languages"]
        assert spec.license
        assert spec.notes
        assert spec.required_files == values["required_files"]
        assert catalog.get_sherpa_model(name) is spec
        assert catalog.model_kind(name) == values["kind"]
    assert "github.com" in catalog.TOOL_DOWNLOAD_HOSTS
    assert "release-assets.githubusercontent.com" in catalog.TOOL_DOWNLOAD_HOSTS


def test_asr_model_catalog_order_and_lookup() -> None:
    ordered = catalog.list_asr_models()
    assert [spec.name for spec in ordered] == [
        "tiny",
        "base",
        "small",
        "medium",
        "large-v3",
        "large-v3-turbo",
        "x-asr-zh-en",
        "sensevoice-small",
        "qwen3-asr-0.6b",
    ]
    assert [spec.kind for spec in ordered] == [
        "whisper",
        "whisper",
        "whisper",
        "whisper",
        "whisper",
        "whisper",
        "sherpa_x_asr",
        "sherpa_sense_voice",
        "sherpa_qwen3_asr",
    ]
    for spec in ordered:
        assert spec.label
        assert spec.languages
        assert catalog.get_asr_model(spec.name) is spec
        assert catalog.model_kind(spec.name) == spec.kind
    assert catalog.get_asr_model("../evil") is None
    assert catalog.get_asr_model("turbo") is None
    assert catalog.model_kind("turbo") is None
    assert catalog.get_sherpa_model("small") is None
