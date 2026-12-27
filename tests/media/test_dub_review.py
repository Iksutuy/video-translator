"""Regression tests for dub-track helper cross-platform behaviour."""

from __future__ import annotations

from pathlib import Path

from vidtrans.media.dub import _concat_list_entry


def test_concat_list_entry_uses_forward_slashes_and_escapes_quotes() -> None:
    entry = _concat_list_entry(Path(r"C:\Users\A B\it's.wav"))

    assert entry == r"file 'C:/Users/A B/it'\''s.wav'"
