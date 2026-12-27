"""Generate resolution-aware ASS subtitle files for libass rendering.

Font sizes and margins are derived from the video height so the same preset
looks consistent at 480p, 720p, 1080p, 1440p, 2160p and vertical videos.  All
text is escaped so user/translated captions cannot inject ASS override tags,
and each cue is wrapped to at most two lines joined with ``\\N``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass

from vidtrans import config
from vidtrans.domain.transcript import Cue
from vidtrans.subtitles.text import is_cjk_text, limits_for_language, wrap_text

_STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
    "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
    "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding"
)
_EVENT_FORMAT = (
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
)
_STYLE_NAME = "Default"
_FONT_ENV_VAR = "VIDTRANS_ASS_FONT"
_WORD_JOINER = "\u2060"
_REFERENCE_HEIGHT = 1080


@dataclass(frozen=True, slots=True)
class AssStylePreset:
    """Visual preset for the ASS subtitle style.

    Ratios are multiplied by the video height to obtain absolute ASS values.
    Colours use ASS ``&HAABBGGRR`` notation.
    """

    id: str
    label: str
    description: str
    font_size_ratio: float
    margin_vertical_ratio: float
    margin_horizontal_ratio: float
    outline_ratio: float
    shadow_ratio: float
    bold: int = 0
    primary_colour: str = "&H00FFFFFF"
    secondary_colour: str = "&H000000FF"
    outline_colour: str = "&H00000000"
    back_colour: str = "&H80000000"
    border_style: int = 1
    alignment: int = 2
    encoding: int = 1


STYLE_PRESETS: dict[str, AssStylePreset] = {
    "standard": AssStylePreset(
        id="standard",
        label="标准",
        description="白字黑边，适合大多数视频。",
        font_size_ratio=0.052,
        margin_vertical_ratio=0.045,
        margin_horizontal_ratio=0.04,
        outline_ratio=0.0035,
        shadow_ratio=0.0015,
    ),
    "large": AssStylePreset(
        id="large",
        label="大号",
        description="更大的字号，适合手机竖屏观看。",
        font_size_ratio=0.062,
        margin_vertical_ratio=0.04,
        margin_horizontal_ratio=0.035,
        outline_ratio=0.004,
        shadow_ratio=0.0018,
    ),
    "minimal": AssStylePreset(
        id="minimal",
        label="极简",
        description="更小的字号与更轻的描边，无阴影。",
        font_size_ratio=0.04,
        margin_vertical_ratio=0.035,
        margin_horizontal_ratio=0.03,
        outline_ratio=0.002,
        shadow_ratio=0.0,
    ),
}


def get_style_preset(preset: str) -> AssStylePreset:
    """Return the style preset by id, raising ``ValueError`` if unknown."""

    key = preset.strip().lower()
    if key not in STYLE_PRESETS:
        known = ", ".join(sorted(STYLE_PRESETS))
        raise ValueError(f"unknown ASS style preset {preset!r}; expected one of {known}")
    return STYLE_PRESETS[key]


def _scaled(height: int, ratio: float, minimum: int) -> int:
    """Scale a 1080p ratio to *height*, keeping rounding proportional.

    The absolute size at the 1080p reference height is rounded once and then
    scaled, so e.g. 720p is always exactly ``round(size_1080p * 720 / 1080)``
    and 2160p is exactly twice the 1080p size.
    """

    reference_value = round(_REFERENCE_HEIGHT * ratio)
    scaled = round(reference_value * height / _REFERENCE_HEIGHT)
    return max(minimum, scaled)


def _clean_font_name(value: str) -> str:
    """Remove characters that would break the comma-separated style line."""

    return " ".join(value.replace(",", " ").split())


def _resolve_font(font_name: str | None) -> str:
    """Resolve the subtitle font: explicit name, env override, platform default."""

    if font_name:
        cleaned = _clean_font_name(font_name)
        if cleaned:
            return cleaned
    env_font = _clean_font_name(os.environ.get(_FONT_ENV_VAR, ""))
    if env_font:
        return env_font
    return _clean_font_name(config.platform_default_font())


def escape_ass_text(text: str) -> str:
    """Escape caption text for ASS dialogue lines.

    * ``{`` / ``}`` become ``\\{`` / ``\\}`` so override blocks cannot start.
    * A literal backslash followed by ``N``/``n``/``h`` gets a word joiner
      (U+2060) inserted, because ASS has no backslash escape and libass would
      otherwise turn ``\\N`` into a line break.
    * Newlines (CRLF, CR or LF) become ``\\N``.
    """

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    parts: list[str] = []
    index = 0
    length = len(normalized)
    while index < length:
        char = normalized[index]
        if char == "\\":
            parts.append("\\")
            if index + 1 < length and normalized[index + 1] in ("N", "n", "h"):
                parts.append(_WORD_JOINER)
        elif char == "{":
            parts.append("\\{")
        elif char == "}":
            parts.append("\\}")
        elif char == "\n":
            parts.append("\\N")
        else:
            parts.append(char)
        index += 1
    return "".join(parts)


def _format_ass_time(ms: int) -> str:
    """Format milliseconds as ASS ``H:MM:SS.cc`` (centiseconds truncated)."""

    total = max(0, int(ms))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    centiseconds = millis // 10
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _wrap_cue_lines(text: str) -> list[str]:
    """Prepare at most two display lines for one cue.

    A single logical line is wrapped with the language-specific limits.  Two
    explicit lines are preserved; three or more are reduced to two lines by
    merging the overflow into the final line without dropping text.
    """

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = [" ".join(line.split()) for line in normalized.split("\n")]
    raw_lines = [line for line in raw_lines if line]
    if not raw_lines:
        return []

    limits = limits_for_language("zh-CN" if is_cjk_text(text) else "en")
    if len(raw_lines) == 1:
        return wrap_text(
            raw_lines[0], limits.max_chars_per_line, limits.max_lines
        )
    if len(raw_lines) <= limits.max_lines:
        return raw_lines
    kept = raw_lines[: limits.max_lines - 1]
    merged = " ".join(raw_lines[limits.max_lines - 1 :])
    return [*kept, merged]


def _style_line(
    preset: AssStylePreset, font: str, video_height: int
) -> str:
    """Render the single ``Style:`` line for the resolved preset and height."""

    font_size = _scaled(video_height, preset.font_size_ratio, 1)
    margin_vertical = _scaled(video_height, preset.margin_vertical_ratio, 1)
    margin_horizontal = _scaled(video_height, preset.margin_horizontal_ratio, 1)
    outline = _scaled(video_height, preset.outline_ratio, 1)
    shadow = _scaled(video_height, preset.shadow_ratio, 0)
    return (
        f"Style: {_STYLE_NAME},{font},{font_size},{preset.primary_colour},"
        f"{preset.secondary_colour},{preset.outline_colour},{preset.back_colour},"
        f"{preset.bold},0,0,0,100,100,0,0,{preset.border_style},{outline},{shadow},"
        f"{preset.alignment},{margin_horizontal},{margin_horizontal},"
        f"{margin_vertical},{preset.encoding}"
    )


def build_ass(
    cues: Sequence[Cue],
    video_width: int,
    video_height: int,
    preset: str = "standard",
    font_name: str | None = None,
) -> str:
    """Build a complete ASS script for *cues* at the given video resolution.

    Parameters
    ----------
    cues:
        Cues to render; empty-text cues are skipped.  Overlapping cues are
        preserved as overlapping ASS events.
    video_width, video_height:
        Pixel resolution of the target video; must be positive.  Written to
        ``PlayResX``/``PlayResY`` and used to scale font size and margins.
    preset:
        One of ``standard``, ``large`` or ``minimal``.  Unknown values raise
        ``ValueError``.
    font_name:
        Optional explicit font.  When omitted, ``VIDTRANS_ASS_FONT`` overrides
        :func:`vidtrans.config.platform_default_font`.

    Returns
    -------
    str
        UTF-8 ASS document with ``[Script Info]``, ``[V4+ Styles]`` and
        ``[Events]`` sections, ending with a newline.
    """

    if video_width <= 0 or video_height <= 0:
        raise ValueError("video dimensions must be positive")
    style_preset = get_style_preset(preset)
    font = _resolve_font(font_name)

    script_info = "\n".join(
        [
            "[Script Info]",
            "Title: vidtrans",
            "ScriptType: v4.00+",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "YCbCr Matrix: TV.601",
            f"PlayResX: {video_width}",
            f"PlayResY: {video_height}",
        ]
    )
    styles = "\n".join(
        [
            "[V4+ Styles]",
            _STYLE_FORMAT,
            _style_line(style_preset, font, video_height),
        ]
    )

    event_lines: list[str] = []
    for cue in cues:
        text_lines = _wrap_cue_lines(cue.text)
        if not text_lines:
            continue
        dialogue_text = "\\N".join(
            escape_ass_text(line) for line in text_lines
        )
        start = _format_ass_time(cue.start_ms)
        end = _format_ass_time(cue.end_ms)
        event_lines.append(
            f"Dialogue: 0,{start},{end},{_STYLE_NAME},,0,0,0,,{dialogue_text}"
        )

    events = "\n".join(["[Events]", _EVENT_FORMAT, *event_lines])
    return "\n\n".join([script_info, styles, events]) + "\n"
