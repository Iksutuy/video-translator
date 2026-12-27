"""Tests for cross-platform filename and remote directory sanitisation."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from vidtrans.domain.filenames import (
    sanitize_filename,
    sanitize_remote_dir,
    unique_name_in_dir,
)

RESERVED_NAMES = [
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
]
RESERVED_SET = set(RESERVED_NAMES)


@pytest.mark.parametrize("reserved", RESERVED_NAMES)
def test_windows_reserved_names_are_prefixed(reserved: str) -> None:
    assert sanitize_filename(reserved.lower()) == f"_{reserved.lower()}"


@pytest.mark.parametrize("reserved", ["CON", "PRN", "AUX", "NUL", "COM1", "LPT9"])
def test_windows_reserved_names_with_extension_are_prefixed(reserved: str) -> None:
    assert sanitize_filename(f"{reserved}.txt") == f"_{reserved}.txt"
    assert sanitize_filename(f"{reserved}.tar.gz") == f"_{reserved}.tar.gz"


def test_reserved_names_with_trailing_spaces_or_dots_are_prefixed() -> None:
    assert sanitize_filename("CON .txt") == "_CON .txt"
    assert sanitize_filename("NUL.") == "_NUL"
    assert sanitize_filename(" aux ") == "_aux"


def test_truncation_never_leaves_a_reserved_name() -> None:
    result = sanitize_filename("CONsole.txt", max_len=3)
    assert len(result) <= 3
    assert result.upper() not in RESERVED_SET
    assert result


@pytest.mark.parametrize("raw", ["video. ", " video...", "name . . ", "trailing. "])
def test_trailing_dots_and_spaces_are_removed(raw: str) -> None:
    result = sanitize_filename(raw)
    assert result
    assert not result.endswith((" ", "."))
    assert result == result.strip()


@pytest.mark.parametrize("raw", ["a/b", "a\\b", "../evil.mp4", "..\\..\\evil", "C:\\temp\\x.mp4"])
def test_path_separators_never_survive(raw: str) -> None:
    result = sanitize_filename(raw)
    assert "/" not in result
    assert "\\" not in result
    assert result not in {"", ".", ".."}
    assert Path(result).name == result


@pytest.mark.parametrize(
    "raw",
    ["a\x00b", "a\nb", "a\x1fb", "a\x7fb", "a\x80b", "a\x9fb", '<>:"|?*'],
)
def test_illegal_and_control_characters_are_replaced(raw: str) -> None:
    result = sanitize_filename(raw)
    assert result
    for char in '<>:"/\\|?*':
        assert char not in result
    assert not any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in result)


def test_unicode_is_normalised_to_nfc() -> None:
    decomposed = "cafe\u0301.mp4"
    composed = "caf\u00e9.mp4"
    result = sanitize_filename(decomposed)
    assert result == composed
    assert unicodedata.is_normalized("NFC", result)


def test_cjk_names_are_preserved() -> None:
    assert sanitize_filename("第1集 视频.mp4") == "第1集 视频.mp4"


def test_long_names_keep_the_extension_within_max_len() -> None:
    result = sanitize_filename("a" * 300 + ".mp4", max_len=160)
    assert len(result) == 160
    assert result.endswith(".mp4")
    assert result == "a" * 156 + ".mp4"


def test_length_limit_applies_with_short_max_len() -> None:
    result = sanitize_filename("abcdefghij.txt", max_len=8)
    assert len(result) <= 8
    assert result == "abcd.txt"


def test_truncation_never_leaves_trailing_dots() -> None:
    result = sanitize_filename("abc.def.ghi", max_len=4)
    assert len(result) <= 4
    assert not result.endswith((" ", "."))


@pytest.mark.parametrize("raw", ["", "   ", "...", " . "])
def test_empty_names_fall_back(raw: str) -> None:
    assert sanitize_filename(raw) == "video"


def test_fallback_is_sanitised_and_bounded() -> None:
    assert sanitize_filename("", fallback="a/b") == "a_b"
    assert sanitize_filename("", fallback="CON") == "_CON"
    assert sanitize_filename("", fallback="longfallback", max_len=4) == "long"


def test_fallback_itself_falls_back_to_default_when_unusable() -> None:
    assert sanitize_filename("", fallback="...") == "video"
    assert sanitize_filename(".env", max_len=1) == "v"


def test_max_len_must_be_positive() -> None:
    with pytest.raises(ValueError):
        sanitize_filename("x", max_len=0)


def test_traversal_name_is_not_a_path() -> None:
    result = sanitize_filename("../etc/passwd")
    assert result == ".._etc_passwd"
    assert Path(result).name == result


@pytest.mark.parametrize("raw", ["", "   ", "/", ".", "./", "\\", "./."])
def test_remote_dir_empty_or_dot_returns_empty(raw: str) -> None:
    assert sanitize_remote_dir(raw) == ""


def test_remote_dir_is_normalised_to_posix_relative_path() -> None:
    assert sanitize_remote_dir(" uploads\\2026-12-27/ ./final// ") == "uploads/2026-12-27/final"
    assert sanitize_remote_dir("/var/uploads/") == "var/uploads"


def test_remote_dir_sanitises_each_segment() -> None:
    assert sanitize_remote_dir("my videos/CON/第1集") == "my videos/_CON/第1集"


@pytest.mark.parametrize("raw", ["..", "../x", "a/../b", "a/..", "..\\evil", " .. /x"])
def test_remote_dir_rejects_parent_traversal(raw: str) -> None:
    with pytest.raises(ValueError):
        sanitize_remote_dir(raw)


@pytest.mark.parametrize("raw", ["bad\x00dir", "bad\ndir", "\tdir", "dir\x7f", "dir\x80"])
def test_remote_dir_rejects_control_characters(raw: str) -> None:
    with pytest.raises(ValueError):
        sanitize_remote_dir(raw)


def test_unique_name_avoids_case_insensitive_collisions(tmp_path: Path) -> None:
    (tmp_path / "Video.MP4").write_bytes(b"x")
    assert unique_name_in_dir(tmp_path, "video.mp4") == "video-2.mp4"
    (tmp_path / "video-2.mp4").write_bytes(b"x")
    assert unique_name_in_dir(tmp_path, "video.mp4") == "video-3.mp4"


def test_unique_name_handles_names_without_extension(tmp_path: Path) -> None:
    (tmp_path / "README").write_text("x")
    assert unique_name_in_dir(tmp_path, "readme") == "readme-2"


def test_unique_name_handles_hidden_files(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("x")
    assert unique_name_in_dir(tmp_path, ".env") == ".env-2"


def test_unique_name_in_missing_directory(tmp_path: Path) -> None:
    assert unique_name_in_dir(tmp_path / "missing", "video.mp4") == "video.mp4"
