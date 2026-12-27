"""ASR segment timing, splitting and display reflow tests."""

from __future__ import annotations

from vidtrans.domain.transcript import Cue, Segment, Word
from vidtrans.subtitles.segments import segments_to_cues, split_cue_for_display
from vidtrans.subtitles.text import DisplayLimits, limits_for_language, wrap_text


def assert_cue_invariants(cues: list[Cue], limits: DisplayLimits) -> None:
    assert [cue.index for cue in cues] == list(range(1, len(cues) + 1))
    for position, cue in enumerate(cues):
        assert cue.text.strip() != ""
        assert len(cue.words) >= 0
        assert cue.start_ms >= 0
        assert cue.end_ms >= cue.start_ms
        assert limits.min_duration_ms <= cue.end_ms - cue.start_ms <= limits.max_duration_ms
        wrapped = wrap_text(cue.text, limits.max_chars_per_line, limits.max_lines)
        assert 1 <= len(wrapped) <= limits.max_lines
        if position:
            prev = cues[position - 1]
            assert cue.start_ms >= prev.end_ms
            assert cue.start_ms >= prev.start_ms


def test_segments_to_cues_merges_words_across_short_pauses_and_breaks_on_punctuation() -> None:
    limits = limits_for_language("en")
    words = (
        Word("Hello", 0, 700),
        Word("world.", 700, 1500),
        Word("How", 2000, 2500),
        Word("are", 2500, 3000),
        Word("you?", 3000, 3600),
    )
    segment = Segment(0, 3600, "Hello world. How are you?", words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 1500, "Hello world."),
        (2, 2000, 3600, "How are you?"),
    ]
    assert cues[0].words == (Word("Hello", 0, 700), Word("world.", 700, 1500))
    assert cues[1].words == (
        Word("How", 2000, 2500),
        Word("are", 2500, 3000),
        Word("you?", 3000, 3600),
    )
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_splits_on_long_pause_and_extends_min_duration() -> None:
    limits = limits_for_language("en")
    words = (
        Word("first", 0, 1000),
        Word("second", 1700, 2700),
    )
    segment = Segment(0, 2700, "first second", words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 1200, "first"),
        (2, 1700, 2900, "second"),
    ]
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_word_level_wraps_cjk_to_two_line_limit() -> None:
    limits = limits_for_language("zh-CN")
    words = tuple(Word("字", index * 100, (index + 1) * 100) for index in range(40))
    segment = Segment(0, 4000, "字" * 40, words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 3600, "字" * 36),
        (2, 3600, 4800, "字" * 4),
    ]
    assert cues[0].words == words[:36]
    assert cues[1].words == words[36:]
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_splits_at_max_duration() -> None:
    limits = limits_for_language("en")
    words = tuple(
        Word(f"w{index}", index * 700, (index + 1) * 700) for index in range(12)
    )
    segment = Segment(0, 8400, " ".join(word.text for word in words), words=words)

    cues = segments_to_cues([segment], limits)

    assert len(cues) == 2
    assert (cues[0].start_ms, cues[0].end_ms) == (0, 7000)
    assert (cues[1].start_ms, cues[1].end_ms) == (7000, 8400)
    assert cues[0].text == " ".join(word.text for word in words[:10])
    assert cues[1].text == " ".join(word.text for word in words[10:])
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_splits_wide_latin_word_runs_to_two_lines() -> None:
    limits = limits_for_language("en")
    words = tuple(
        Word(f"word{index:02d}", index * 100, (index + 1) * 100) for index in range(15)
    )
    segment = Segment(0, 1500, " ".join(word.text for word in words), words=words)

    cues = segments_to_cues([segment], limits)

    assert len(cues) == 2
    assert cues[0].text == " ".join(word.text for word in words[:12])
    assert cues[1].text == " ".join(word.text for word in words[12:])
    assert cues[0].text == " ".join(cues[0].text.split())
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_without_words_allocates_by_character_ratio() -> None:
    limits = limits_for_language("zh-CN")
    segment = Segment(0, 12000, "字" * 80)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, len(c.text)) for c in cues] == [
        (1, 0, 5400, 36),
        (2, 5400, 10800, 36),
        (3, 10800, 12000, 8),
    ]
    assert all(cue.words == () for cue in cues)
    assert "".join(cue.text for cue in cues) == "字" * 80
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_without_words_splits_sentences_proportionally() -> None:
    limits = limits_for_language("en")
    segment = Segment(0, 4000, "Hello there. General Kenobi.")

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 1714, "Hello there."),
        (2, 1714, 4000, "General Kenobi."),
    ]
    assert all(cue.words == () for cue in cues)
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_uses_segment_text_punctuation_with_word_timings() -> None:
    limits = limits_for_language("en")
    words = (
        Word("Hello", 0, 500),
        Word("there", 500, 1000),
        Word("General", 1500, 2000),
        Word("Kenobi", 2000, 2500),
    )
    segment = Segment(0, 2500, "Hello there. General Kenobi!", words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 1200, "Hello there."),
        (2, 1500, 2700, "General Kenobi!"),
    ]
    assert cues[0].words == (Word("Hello", 0, 500), Word("there", 500, 1000))
    assert cues[1].words == (Word("General", 1500, 2000), Word("Kenobi", 2000, 2500))
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_splits_cjk_word_timing_across_characters() -> None:
    limits = limits_for_language("zh-CN")
    words = (
        Word("你好", 0, 1000),
        Word("世界", 1000, 2000),
    )
    segment = Segment(0, 2000, "你好世界", words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 2000, "你好世界"),
    ]
    assert cues[0].words == words
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_filters_empty_segments_and_falls_back_to_text() -> None:
    limits = limits_for_language("en")
    segments = [
        Segment(0, 500, "   "),
        Segment(500, 1500, "Hello", words=(Word("   ", 500, 600),)),
    ]

    cues = segments_to_cues(segments, limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 500, 1700, "Hello"),
    ]
    assert cues[0].words == ()
    assert segments_to_cues([], limits) == []


def test_segments_to_cues_enforces_non_overlap_and_non_retreating() -> None:
    limits = limits_for_language("en")
    segments = [
        Segment(0, 2000, "First", words=(Word("First", 0, 2000),)),
        Segment(1000, 3000, "Second", words=(Word("Second", 1000, 3000),)),
    ]

    cues = segments_to_cues(segments, limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 2000, "First"),
        (2, 2000, 4000, "Second"),
    ]
    assert_cue_invariants(cues, limits)


def test_segments_to_cues_extends_short_cues_and_shifts_followers() -> None:
    limits = limits_for_language("en")
    words = (
        Word("Hi.", 0, 300),
        Word("Bye.", 400, 700),
    )
    segment = Segment(0, 700, "Hi. Bye.", words=words)

    cues = segments_to_cues([segment], limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 1200, "Hi."),
        (2, 1200, 2400, "Bye."),
    ]
    assert_cue_invariants(cues, limits)


def test_split_cue_for_display_keeps_short_cue_and_numbers_from_one() -> None:
    limits = limits_for_language("en")
    cue = Cue(3, 1000, 4000, "Hello world")

    pieces = split_cue_for_display(cue, limits)

    assert pieces == [Cue(1, 1000, 4000, "Hello world", ())]
    assert_cue_invariants(pieces, limits)


def test_split_cue_for_display_splits_long_cjk_and_reallocates_time() -> None:
    limits = limits_for_language("zh-CN")
    text = "字" * 40
    cue = Cue(1, 0, 4000, text)

    pieces = split_cue_for_display(cue, limits)

    assert [(c.index, c.start_ms, c.end_ms, len(c.text)) for c in pieces] == [
        (1, 0, 3600, 36),
        (2, 3600, 4800, 4),
    ]
    assert "".join(c.text for c in pieces) == text
    assert_cue_invariants(pieces, limits)


def test_split_cue_for_display_splits_sentences_and_partitions_words() -> None:
    limits = limits_for_language("en")
    words = (
        Word("Hello", 0, 500),
        Word("there.", 500, 1000),
        Word("General", 1000, 1500),
        Word("Kenobi.", 1500, 2000),
    )
    cue = Cue(1, 0, 2000, "Hello there. General Kenobi.", words)

    pieces = split_cue_for_display(cue, limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in pieces] == [
        (1, 0, 1200, "Hello there."),
        (2, 1200, 2400, "General Kenobi."),
    ]
    assert pieces[0].words == (Word("Hello", 0, 500), Word("there.", 500, 1000))
    assert pieces[1].words == (Word("General", 1000, 1500), Word("Kenobi.", 1500, 2000))
    assert_cue_invariants(pieces, limits)


def test_split_cue_for_display_splits_cue_longer_than_max_duration() -> None:
    limits = limits_for_language("en")
    text = "one two three four five six seven eight"
    cue = Cue(1, 0, 10000, text)

    pieces = split_cue_for_display(cue, limits)

    assert len(pieces) == 2
    assert " ".join(p.text for p in pieces) == text
    assert_cue_invariants(pieces, limits)


def test_split_cue_for_display_caps_unsplittable_single_token_duration() -> None:
    limits = limits_for_language("en")
    cue = Cue(1, 0, 10000, "Hello")

    pieces = split_cue_for_display(cue, limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in pieces] == [
        (1, 0, 7000, "Hello"),
    ]
    assert_cue_invariants(pieces, limits)


def test_split_cue_for_display_honours_custom_limits() -> None:
    limits = DisplayLimits(
        max_chars_per_line=5,
        max_lines=1,
        max_duration_ms=7000,
        min_duration_ms=0,
        pause_threshold_ms=600,
    )
    cue = Cue(1, 0, 2000, "aa bb cc")

    pieces = split_cue_for_display(cue, limits)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in pieces] == [
        (1, 0, 1428, "aa bb"),
        (2, 1428, 2000, "cc"),
    ]
    assert [c.index for c in pieces] == [1, 2]


def test_split_cue_for_display_empty_text_returns_empty_list() -> None:
    limits = limits_for_language("en")

    assert split_cue_for_display(Cue(1, 0, 1000, ""), limits) == []
    assert split_cue_for_display(Cue(1, 0, 1000, "   \n "), limits) == []
