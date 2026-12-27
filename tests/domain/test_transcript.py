"""Transcript model tests."""

from __future__ import annotations

import pytest

from vidtrans.domain.transcript import Cue, Segment, Word


def test_word_and_cue_hold_timing() -> None:
    word = Word("hello", 100, 300)
    cue = Cue(1, 0, 1000, "hello", (word,))
    assert cue.with_text("你好").text == "你好"
    assert cue.start_ms == 0


def test_negative_timestamps_rejected() -> None:
    with pytest.raises(ValueError):
        Segment(-1, 100, "x")
    with pytest.raises(ValueError):
        Cue(1, 10, 5, "x")
    with pytest.raises(ValueError):
        Cue(0, 0, 10, "x")
