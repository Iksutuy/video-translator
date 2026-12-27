"""Dub timeline planning and ffmpeg integration tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from vidtrans.media.dub import build_dub_track, plan_dub_chunks
from vidtrans.services.tts_service import TtsClip


def clip(index: int, start_ms: int, end_ms: int | None = None) -> TtsClip:
    return TtsClip(
        text=f"t{index}",
        start_ms=start_ms,
        end_ms=end_ms or start_ms + 1000,
        audio_path="x.mp3",
        duration_ms=1000,
    )


def test_plan_chunks_cover_timeline_without_crossing_cues() -> None:
    clips = [clip(i, i * 2000) for i in range(100)]
    chunks = plan_dub_chunks(clips, 300_000, max_chunk_s=600, max_clips=64)
    assert len(chunks) == 2
    assert chunks[0].start_ms == 0
    assert chunks[0].end_ms == chunks[1].start_ms
    assert chunks[-1].end_ms == 300_000
    for chunk in chunks:
        assert all(chunk.start_ms <= item.start_ms and item.end_ms <= chunk.end_ms for item in chunk.clips)
    assert sum(len(chunk.clips) for chunk in chunks) == 100


def test_plan_chunks_pads_gaps() -> None:
    clips = [clip(0, 5000, 6000), clip(1, 20_000, 21_000)]
    chunks = plan_dub_chunks(clips, 30_000, max_chunk_s=10, max_clips=1)
    assert [(chunk.start_ms, chunk.end_ms) for chunk in chunks] == [
        (0, 20_000),
        (20_000, 30_000),
    ]
    assert chunks[0].clips[0].start_ms == 5000


def test_plan_empty_timeline() -> None:
    chunks = plan_dub_chunks([], 1000)
    assert len(chunks) == 1
    assert (chunks[0].start_ms, chunks[0].end_ms) == (0, 1000)


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


@pytest.mark.integration
def test_build_dub_track_real_ffmpeg(tmp_path: Path) -> None:
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")
    original = tmp_path / "original.wav"
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=4", str(original)],
        check=True,
    )
    clip_a = tmp_path / "a.wav"
    clip_b = tmp_path / "b.wav"
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", str(clip_a)],
        check=True,
    )
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=660:duration=0.4", str(clip_b)],
        check=True,
    )
    clips = [
        TtsClip("a", 500, 1500, str(clip_a), 400, 1.0),
        TtsClip("b", 2500, 3500, str(clip_b), 400, 1.0),
    ]
    output = tmp_path / "dub.wav"
    result = build_dub_track(
        clips,
        4000,
        "mix",
        original,
        output,
        mix_volume=0.2,
        ffmpeg_path=ffmpeg,
    )
    assert result.duration_ms == 4000
    assert output.exists()
    probe = subprocess.run(
        [ffmpeg, "-i", str(output)], capture_output=True, text=True, check=False
    )
    assert "Duration: 00:00:04" in probe.stderr
