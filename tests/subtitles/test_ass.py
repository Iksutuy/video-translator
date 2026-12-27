"""ASS subtitle generation tests."""

from __future__ import annotations

import pytest

from vidtrans import config
from vidtrans.domain.transcript import Cue
from vidtrans.subtitles.ass import (
    STYLE_PRESETS,
    AssStylePreset,
    build_ass,
    escape_ass_text,
    get_style_preset,
)

STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
    "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
    "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding"
)
EVENT_FORMAT = (
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
)


def parse_style(ass: str) -> dict[str, str]:
    lines = ass.splitlines()
    format_index = lines.index(STYLE_FORMAT)
    style_line = next(line for line in lines if line.startswith("Style: "))
    keys = [key.strip() for key in lines[format_index].split(":", 1)[1].split(",")]
    values = style_line.split(":", 1)[1].strip().split(",")
    assert len(values) == len(keys)
    return dict(zip(keys, values, strict=True))


def dialogue_texts(ass: str) -> list[str]:
    return [
        line.split(",", 9)[9]
        for line in ass.splitlines()
        if line.startswith("Dialogue: ")
    ]


def test_build_ass_script_info_playres_and_sections() -> None:
    ass = build_ass([], 1920, 1080, font_name="Test Font")

    assert ass.startswith("[Script Info]\n")
    assert "ScriptType: v4.00+" in ass
    assert "PlayResX: 1920" in ass
    assert "PlayResY: 1080" in ass
    assert "[V4+ Styles]" in ass
    assert STYLE_FORMAT in ass
    assert "[Events]" in ass
    assert EVENT_FORMAT in ass
    assert "Dialogue:" not in ass
    assert ass.endswith("\n")
    style = parse_style(ass)
    assert style["Name"] == "Default"
    assert style["Fontname"] == "Test Font"


def test_build_ass_event_time_format() -> None:
    cues = [
        Cue(1, 0, 1234, "Hello"),
        Cue(2, 3661000, 3723004, "Later"),
    ]

    ass = build_ass(cues, 1920, 1080, font_name="Test Font")

    assert "Dialogue: 0,0:00:00.00,0:00:01.23,Default,,0,0,0,,Hello" in ass
    assert "Dialogue: 0,1:01:01.00,1:02:03.00,Default,,0,0,0,,Later" in ass
    assert len(dialogue_texts(ass)) == 2


def test_build_ass_scales_font_and_margins_with_height() -> None:
    hd = parse_style(build_ass([], 1920, 1080, font_name="Test Font"))
    uhd = parse_style(build_ass([], 3840, 2160, font_name="Test Font"))
    hd720 = parse_style(build_ass([], 1280, 720, font_name="Test Font"))

    for field in ("Fontsize", "MarginL", "MarginR", "MarginV", "Outline", "Shadow"):
        hd_value = int(hd[field])
        uhd_value = int(uhd[field])
        hd720_value = int(hd720[field])
        assert uhd_value == 2 * hd_value
        assert hd720_value == round(hd_value * 720 / 1080)

    assert int(hd720["Fontsize"]) < int(hd["Fontsize"])
    assert int(hd720["MarginV"]) < int(hd["MarginV"])
    assert int(hd["Fontsize"]) > int(hd["Outline"])


def test_build_ass_different_resolutions_and_orientation() -> None:
    portrait = build_ass([], 1080, 1920, font_name="Test Font")
    landscape = build_ass([], 1920, 1080, font_name="Test Font")
    small = build_ass([], 854, 480, font_name="Test Font")

    assert "PlayResX: 1080" in portrait
    assert "PlayResY: 1920" in portrait
    portrait_style = parse_style(portrait)
    landscape_style = parse_style(landscape)
    small_style = parse_style(small)
    assert int(portrait_style["Fontsize"]) > int(landscape_style["Fontsize"])
    assert int(portrait_style["MarginV"]) > int(landscape_style["MarginV"])
    assert int(small_style["Fontsize"]) < int(landscape_style["Fontsize"])


def test_style_presets_ordering_and_validation() -> None:
    assert set(STYLE_PRESETS) == {"standard", "large", "minimal"}
    for name, preset in STYLE_PRESETS.items():
        assert isinstance(preset, AssStylePreset)
        assert preset.id == name
    assert get_style_preset("standard") is STYLE_PRESETS["standard"]

    sizes = {}
    for name in ("standard", "large", "minimal"):
        style = parse_style(build_ass([], 1920, 1080, preset=name, font_name="Test Font"))
        sizes[name] = int(style["Fontsize"])
    assert sizes["large"] > sizes["standard"] > sizes["minimal"]

    with pytest.raises(ValueError):
        build_ass([], 1920, 1080, preset="cinematic", font_name="Test Font")
    with pytest.raises(ValueError):
        get_style_preset("nope")


def test_build_ass_rejects_invalid_video_dimensions() -> None:
    with pytest.raises(ValueError):
        build_ass([], 0, 1080, font_name="Test Font")
    with pytest.raises(ValueError):
        build_ass([], 1920, -1, font_name="Test Font")


def test_escape_ass_text_braces_and_override_injection() -> None:
    assert escape_ass_text("a{b}c") == "a\\{b\\}c"
    assert escape_ass_text("{\\an8}top") == "\\{\\an8\\}top"


def test_escape_ass_text_protects_literal_backslash_sequences_and_newlines() -> None:
    assert escape_ass_text("C:\\New") == "C:\\\u2060New"
    assert escape_ass_text("literal \\N marker") == "literal \\\u2060N marker"
    assert escape_ass_text("back\\slash") == "back\\slash"
    assert escape_ass_text("line1\nline2") == "line1\\Nline2"
    assert escape_ass_text("line1\r\nline2") == "line1\\Nline2"


def test_build_ass_escapes_special_characters_in_dialogue_text() -> None:
    cue = Cue(1, 0, 1000, "Hello {world} \\N C:\\New")

    ass = build_ass([cue], 1920, 1080, font_name="Test Font")

    assert dialogue_texts(ass) == [
        "Hello \\{world\\} \\\u2060N C:\\\u2060New",
    ]


def test_build_ass_skips_empty_cues() -> None:
    cues = [
        Cue(1, 0, 1000, "   \n "),
        Cue(2, 1000, 2000, "Shown"),
    ]

    ass = build_ass(cues, 1920, 1080, font_name="Test Font")

    assert dialogue_texts(ass) == ["Shown"]


def test_build_ass_wraps_long_text_to_at_most_two_lines() -> None:
    long_en = (
        "This is a long subtitle line that should be wrapped onto two lines for display."
    )
    ass = build_ass([Cue(1, 0, 3000, long_en)], 1920, 1080, font_name="Test Font")
    text = dialogue_texts(ass)[0]
    lines = text.split("\\N")
    assert len(lines) == 2
    assert " ".join(lines) == long_en
    assert all(len(line) <= 42 for line in lines)

    cjk = "这是一个用于测试字幕换行的中文句子需要被正确换行"
    ass_cjk = build_ass([Cue(1, 0, 3000, cjk)], 1920, 1080, font_name="Test Font")
    cjk_lines = dialogue_texts(ass_cjk)[0].split("\\N")
    assert len(cjk_lines) == 2
    assert "".join(cjk_lines) == cjk
    assert all(len(line) <= 18 for line in cjk_lines)

    very_long = "字" * 100
    ass_long = build_ass([Cue(1, 0, 3000, very_long)], 1920, 1080, font_name="Test Font")
    long_lines = dialogue_texts(ass_long)[0].split("\\N")
    assert len(long_lines) == 2
    assert "".join(long_lines) == very_long


def test_build_ass_preserves_two_manual_lines_and_caps_three_lines() -> None:
    ass = build_ass(
        [Cue(1, 0, 2000, "first line\nsecond line")],
        1920,
        1080,
        font_name="Test Font",
    )
    assert dialogue_texts(ass) == ["first line\\Nsecond line"]

    ass_three = build_ass(
        [Cue(1, 0, 2000, "one\ntwo\nthree")],
        1920,
        1080,
        font_name="Test Font",
    )
    lines = dialogue_texts(ass_three)[0].split("\\N")
    assert len(lines) == 2
    assert " ".join(lines) == "one two three"


def test_build_ass_default_font_uses_platform_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VIDTRANS_ASS_FONT", raising=False)
    monkeypatch.setattr(config, "platform_default_font", lambda: "Platform Font")

    ass = build_ass([], 1920, 1080)

    assert parse_style(ass)["Fontname"] == "Platform Font"


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("linux", "Noto Sans CJK SC"),
        ("win32", "Microsoft YaHei"),
        ("darwin", "PingFang SC"),
    ],
)
def test_build_ass_default_font_follows_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: str
) -> None:
    monkeypatch.delenv("VIDTRANS_ASS_FONT", raising=False)
    monkeypatch.setattr("sys.platform", platform)

    assert parse_style(build_ass([], 1920, 1080))["Fontname"] == expected


def test_build_ass_font_env_override_and_explicit_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config, "platform_default_font", lambda: "Platform Font")
    monkeypatch.setenv("VIDTRANS_ASS_FONT", "Env Ass Font")

    assert parse_style(build_ass([], 1920, 1080))["Fontname"] == "Env Ass Font"
    assert (
        parse_style(build_ass([], 1920, 1080, font_name="Explicit Font"))["Fontname"]
        == "Explicit Font"
    )
