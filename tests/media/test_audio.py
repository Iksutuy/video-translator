"""Audio helper tests."""

from __future__ import annotations

from pathlib import Path

from tests.fakes import FakeRunner
from vidtrans.infra.process import ProcessResult
from vidtrans.media.audio import chunk_audio, extract_audio
from vidtrans.media.probe import probe_media


def test_extract_audio_command(tmp_path: Path) -> None:
    source = tmp_path / "in.mkv"
    source.write_bytes(b"x")
    output = tmp_path / "out.mp3"
    output.write_bytes(b"audio")
    runner = FakeRunner(ProcessResult(0))
    extract_audio(source, output, "ffmpeg", runner=runner)
    args, _ = runner.calls[0]
    assert args[0] == "ffmpeg"
    assert "-ac" in args and args[args.index("-ac") + 1] == "1"
    assert "16000" in args
    assert "-c:a" in args


def test_chunk_audio_offsets(tmp_path: Path) -> None:
    source = tmp_path / "in.mp3"
    source.write_bytes(b"x")
    out_dir = tmp_path / "chunks"
    out_dir.mkdir()
    (out_dir / "chunk_000.mp3").write_bytes(b"a")
    (out_dir / "chunk_001.mp3").write_bytes(b"b")
    runner = FakeRunner(ProcessResult(0))
    chunks = chunk_audio(source, out_dir, "ffmpeg", chunk_seconds=600, runner=runner)
    assert [chunk.offset_ms for chunk in chunks] == [0, 600_000]
    args, _ = runner.calls[0]
    assert args[args.index("-segment_time") + 1] == "600"


def test_probe_media_parses_ffprobe(tmp_path: Path) -> None:
    import json

    from vidtrans.config import Settings

    media = tmp_path / "in.mp4"
    media.write_bytes(b"x")
    payload = {
        "streams": [
            {"codec_type": "video", "width": 1920, "height": 1080},
            {"codec_type": "audio"},
        ],
        "format": {"duration": "12.5"},
    }
    runner = FakeRunner(ProcessResult(0, stdout=json.dumps(payload)))
    settings = Settings(data_dir=tmp_path / "data", ffprobe_bin="ffprobe")
    info = probe_media(media, settings, runner=runner)
    assert (info.width, info.height) == (1920, 1080)
    assert info.duration_ms == 12500
    assert info.has_video and info.has_audio
