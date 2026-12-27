"""SRT / WebVTT parsing and writing tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.domain.transcript import Cue
from vidtrans.subtitles.cues import parse_srt, parse_vtt, write_srt, write_vtt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "subtitles"


def test_parse_srt_fixture_handles_bom_crlf_tags_entities_and_multiline() -> None:
    raw = (FIXTURES / "manual_en.srt").read_bytes().decode("utf-8")
    assert raw.startswith("\ufeff")
    assert "\r\n" in raw

    cues = parse_srt(raw)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 1000, 3500, "Hello world & friends"),
        (2, 4000, 6250, "This is a multi-line\nsubtitle cue."),
        (3, 7000, 8000, "Numbering gap skipped."),
    ]
    for cue in cues:
        assert isinstance(cue.start_ms, int)
        assert isinstance(cue.end_ms, int)
        assert cue.words == ()


def test_parse_srt_accepts_lf_positioning_and_dot_milliseconds() -> None:
    raw = (
        "1\n"
        "00:00:01.000 --> 00:00:02.500 X1:10 X2:20 Y1:30 Y2:40\n"
        "Plain line\n"
    )

    cues = parse_srt(raw)

    assert len(cues) == 1
    assert (cues[0].start_ms, cues[0].end_ms, cues[0].text) == (1000, 2500, "Plain line")


def test_parse_srt_drops_empty_cues_and_renumbers() -> None:
    raw = (
        "7\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "\n"
        "8\n"
        "00:00:03,000 --> 00:00:04,000\n"
        "Hello\n"
        "\n"
        "9\n"
        "00:00:05,000 --> 00:00:06,000\n"
        "   \n"
    )

    cues = parse_srt(raw)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 3000, 4000, "Hello"),
    ]


def test_parse_empty_input_returns_empty_list() -> None:
    assert parse_srt("") == []
    assert parse_srt("  \n\r\n") == []
    assert parse_vtt("") == []
    assert parse_vtt("WEBVTT\n") == []
    assert parse_vtt("WEBVTT\n\n") == []


def test_parse_srt_malformed_timestamp_raises() -> None:
    raw = "1\n00:00:xx,000 --> 00:00:02,000\nHello\n"

    with pytest.raises(ValueError):
        parse_srt(raw)


def test_write_srt_roundtrips_milliseconds_and_multiline_text() -> None:
    cues = [
        Cue(1, 0, 1234, "One"),
        Cue(2, 3723004, 3723999, "Two\nlines"),
    ]

    rendered = write_srt(cues)

    assert "1\n00:00:00,000 --> 00:00:01,234\nOne\n" in rendered
    assert "2\n01:02:03,004 --> 01:02:03,999\nTwo\nlines\n" in rendered
    assert parse_srt(rendered) == cues


def test_write_srt_renumbers_sequentially_and_empty_returns_empty_string() -> None:
    rendered = write_srt([Cue(7, 0, 1000, "a"), Cue(9, 1000, 2000, "b")])

    assert rendered.startswith("1\n")
    assert "\n2\n" in rendered
    assert write_srt([]) == ""


def test_parse_vtt_fixture_skips_note_style_settings_and_cleans_markup() -> None:
    raw = (FIXTURES / "youtube_auto.vtt").read_text(encoding="utf-8")

    cues = parse_vtt(raw)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 0, 2480, "hello everyone"),
        (2, 2480, 2490, "hello everyone"),
        (3, 2490, 4960, "hello everyone\nwelcome to the channel"),
        (4, 4960, 4970, "welcome to the channel"),
        (5, 4970, 7450, "welcome to the channel\ntoday we talk about subtitles"),
        (6, 7450, 9900, "today we talk about subtitles\n& how to clean them"),
        (7, 9900, 12000, "& how to clean them\nthanks for watching"),
    ]


def test_parse_vtt_handles_short_timestamps_settings_tags_and_entities() -> None:
    raw = (
        "WEBVTT\n"
        "\n"
        "NOTE comment block\n"
        "still a comment\n"
        "\n"
        "cue-id\n"
        "00:01.500 --> 00:03.250 line:90% align:middle\n"
        "<i>Hi</i> &lt;there&gt; &amp; welcome\n"
    )

    cues = parse_vtt(raw)

    assert len(cues) == 1
    assert (cues[0].start_ms, cues[0].end_ms, cues[0].text) == (
        1500,
        3250,
        "Hi <there> & welcome",
    )


def test_parse_vtt_requires_webvtt_header() -> None:
    with pytest.raises(ValueError):
        parse_vtt("00:00:01.000 --> 00:00:02.000\nHello\n")


def test_parse_vtt_skips_region_block_and_handles_bom_crlf() -> None:
    raw = (
        "\ufeffWEBVTT\r\n"
        "\r\n"
        "REGION\r\n"
        "id:r1\r\n"
        "width:40%\r\n"
        "\r\n"
        "00:00:01.000 --> 00:00:02.000\r\n"
        "Hello\r\n"
    )

    cues = parse_vtt(raw)

    assert [(c.index, c.start_ms, c.end_ms, c.text) for c in cues] == [
        (1, 1000, 2000, "Hello"),
    ]


def test_parse_vtt_malformed_timestamp_raises() -> None:
    raw = "WEBVTT\n\n00:00:xx.000 --> 00:00:02.000\nHello\n"

    with pytest.raises(ValueError):
        parse_vtt(raw)


def test_write_vtt_roundtrips_milliseconds_and_multiline_text() -> None:
    cues = [
        Cue(1, 0, 1234, "One"),
        Cue(2, 3723004, 3723999, "Two\nlines"),
    ]

    rendered = write_vtt(cues)

    assert rendered.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:01.234\nOne\n" in rendered
    assert "01:02:03.004 --> 01:02:03.999\nTwo\nlines\n" in rendered
    assert parse_vtt(rendered) == cues


def test_write_vtt_empty_returns_header_only() -> None:
    assert write_vtt([]) == "WEBVTT\n"


def test_srt_and_vtt_agree_on_timing_after_roundtrip() -> None:
    cues = [
        Cue(1, 0, 1000, "first"),
        Cue(2, 1500, 2750, "second"),
    ]

    from_srt = parse_srt(write_srt(cues))
    from_vtt = parse_vtt(write_vtt(cues))

    assert [(c.start_ms, c.end_ms, c.text) for c in from_srt] == [
        (c.start_ms, c.end_ms, c.text) for c in from_vtt
    ]
    assert from_vtt == cues
