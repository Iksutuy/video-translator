"""Text wrapping, display limits and auto-caption cleanup tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.domain.transcript import Cue
from vidtrans.subtitles.cues import parse_vtt
from vidtrans.subtitles.text import (
    CJK_CHARS_PER_LINE,
    LATIN_CHARS_PER_LINE,
    DisplayLimits,
    clean_caption_cues,
    is_cjk_text,
    limits_for_language,
    wrap_text,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "subtitles"


def test_display_limit_constants_match_design() -> None:
    assert CJK_CHARS_PER_LINE == 18
    assert LATIN_CHARS_PER_LINE == 42


@pytest.mark.parametrize("code", ["zh-CN", "zh-TW", "zh", "ja", "ja-JP", "ko", "ko-KR"])
def test_limits_for_cjk_languages(code: str) -> None:
    limits = limits_for_language(code)

    assert limits == DisplayLimits(
        max_chars_per_line=18,
        max_lines=2,
        max_duration_ms=7000,
        min_duration_ms=1200,
        pause_threshold_ms=600,
    )


@pytest.mark.parametrize("code", ["en", "en-US", "fr", "de", None])
def test_limits_for_latin_and_unknown_languages(code: str | None) -> None:
    limits = limits_for_language(code)

    assert limits.max_chars_per_line == 42
    assert limits.max_lines == 2
    assert limits.max_duration_ms == 7000
    assert limits.min_duration_ms == 1200
    assert limits.pause_threshold_ms == 600


def test_display_limits_rejects_invalid_values() -> None:
    with pytest.raises(ValueError):
        DisplayLimits(max_chars_per_line=0)
    with pytest.raises(ValueError):
        DisplayLimits(max_lines=0)
    with pytest.raises(ValueError):
        DisplayLimits(min_duration_ms=8000, max_duration_ms=7000)


def test_is_cjk_text() -> None:
    assert is_cjk_text("你好") is True
    assert is_cjk_text("こんにちは") is True
    assert is_cjk_text("안녕하세요") is True
    assert is_cjk_text("hello 世界") is True
    assert is_cjk_text("hello") is False
    assert is_cjk_text("123") is False
    assert is_cjk_text("café") is False
    assert is_cjk_text("") is False


def test_wrap_text_chinese_keeps_punctuation_at_line_end() -> None:
    text = "今天天气很好，我们去公园吧。"

    lines = wrap_text(text, 7, 2)

    assert lines == ["今天天气很好，", "我们去公园吧。"]
    assert "".join(lines) == text
    assert all(len(line) <= 7 for line in lines)


def test_wrap_text_latin_does_not_split_words() -> None:
    text = "the quick brown fox jumps over the lazy dog"

    lines = wrap_text(text, 20, 3)

    assert lines == ["the quick brown fox", "jumps over the lazy", "dog"]
    assert all(len(line) <= 20 for line in lines)
    assert " ".join(lines) == text


def test_wrap_text_caps_at_max_lines_without_dropping_words() -> None:
    text = "one two three four five six seven eight nine ten"

    lines = wrap_text(text, 12, 2)

    assert len(lines) == 2
    assert lines[0] == "one two"
    assert lines[1] == "three four five six seven eight nine ten"
    assert " ".join(lines) == text


def test_wrap_text_hard_splits_overlong_word() -> None:
    lines = wrap_text("supercalifragilisticexpialidocious", 10, 4)

    assert lines == ["supercalif", "ragilistic", "expialidoc", "ious"]


def test_wrap_text_empty_and_invalid_limits() -> None:
    assert wrap_text("", 10, 2) == []
    assert wrap_text("   \n  ", 10, 2) == []
    with pytest.raises(ValueError):
        wrap_text("hello", 0, 2)
    with pytest.raises(ValueError):
        wrap_text("hello", 10, 0)


def test_clean_caption_cues_youtube_rolling_fixture() -> None:
    raw = (FIXTURES / "youtube_auto.vtt").read_text(encoding="utf-8")
    parsed = parse_vtt(raw)

    cleaned = clean_caption_cues(parsed)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 2490, "hello everyone"),
        (2, 2490, 4970, "welcome to the channel"),
        (3, 4970, 7450, "today we talk about subtitles"),
        (4, 7450, 9900, "& how to clean them"),
        (5, 9900, 12000, "thanks for watching"),
    ]
    for cue in cleaned:
        lines = cue.text.split("\n")
        assert len(lines) == len(set(lines))
        assert "" not in lines
    for prev, cur in zip(cleaned, cleaned[1:], strict=False):
        assert cur.start_ms >= prev.end_ms
        assert cur.start_ms >= prev.start_ms


def test_clean_caption_cues_strips_rolling_prefix_and_merges_duplicate_cue() -> None:
    cues = [
        Cue(1, 0, 1000, "Hello"),
        Cue(2, 1000, 2000, "Hello\nworld"),
        Cue(3, 2000, 3000, "world\nagain"),
        Cue(4, 3000, 4000, "again"),
    ]

    cleaned = clean_caption_cues(cues)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 1000, "Hello"),
        (2, 1000, 2000, "world"),
        (3, 2000, 4000, "again"),
    ]


def test_clean_caption_cues_dedupes_whitespace_and_empty_cues() -> None:
    cues = [
        Cue(1, 0, 1000, "  Hello   world  \n\n Hello   world\n"),
        Cue(2, 1000, 2000, "   "),
    ]

    cleaned = clean_caption_cues(cues)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 1000, "Hello world"),
    ]


def test_clean_caption_cues_trims_overlaps_and_renumbers() -> None:
    cues = [
        Cue(5, 0, 2000, "one"),
        Cue(9, 1000, 3000, "two"),
        Cue(11, 2500, 3500, "three"),
    ]

    cleaned = clean_caption_cues(cues)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 1000, "one"),
        (2, 1000, 2500, "two"),
        (3, 2500, 3500, "three"),
    ]
    for prev, cur in zip(cleaned, cleaned[1:], strict=False):
        assert cur.start_ms >= prev.end_ms


def test_clean_caption_cues_keeps_distant_repeated_text_as_new_cue() -> None:
    cues = [
        Cue(1, 0, 1000, "again"),
        Cue(2, 5000, 6000, "again"),
    ]

    cleaned = clean_caption_cues(cues)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 1000, "again"),
        (2, 5000, 6000, "again"),
    ]


def test_clean_caption_cues_sorts_out_of_order_input() -> None:
    cues = [
        Cue(1, 2000, 3000, "B"),
        Cue(2, 0, 1000, "A"),
    ]

    cleaned = clean_caption_cues(cues)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cleaned] == [
        (1, 0, 1000, "A"),
        (2, 2000, 3000, "B"),
    ]


def test_clean_caption_cues_empty_input() -> None:
    assert clean_caption_cues([]) == []
