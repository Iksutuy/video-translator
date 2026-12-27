"""Task options validation tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from vidtrans.domain.options import TaskOptions


def test_defaults() -> None:
    options = TaskOptions.defaults()
    assert options.target_language == "zh-CN"
    assert options.subtitle_mode == "hard"
    assert options.dubbing_mode == "off"
    assert options.encoder == "auto"
    assert options.asr_provider == "auto"


@pytest.mark.parametrize(
    "payload",
    [
        {"target_language": "xx"},
        {"source_language": "en", "target_language": "en"},
        {"crf": 5},
        {"max_height": 999},
        {"tts_speed": 3},
        {"tts_mix_original_volume": 2},
        {"tts_max_tempo": 0.5},
        {"tts_overlap_warn_ms": 9999},
        {"encoder": "h264_qsv"},
        {"remote_dir": "../escape"},
        {"remote_dir": "bad\x00dir"},
    ],
)
def test_invalid_options(payload: dict) -> None:
    with pytest.raises(ValidationError):
        TaskOptions(**payload)


def test_tts_options() -> None:
    options = TaskOptions(
        dubbing_mode="mix",
        tts_voice="alloy",
        tts_mix_original_volume=0.2,
        tts_max_tempo=1.4,
        tts_overlap_warn_ms=300,
    )
    assert options.dubbing_mode == "mix"
