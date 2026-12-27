"""URL allowlist tests."""

from __future__ import annotations

import pytest

from vidtrans.domain.errors import UnsafeUrlError, ValidationError
from vidtrans.platforms.urls import validate_source_url


@pytest.mark.parametrize(
    ("raw", "platform", "canonical"),
    [
        (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=2",
            "youtube",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        ("https://youtu.be/dQw4w9WgXcQ?si=x", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("https://m.youtube.com/shorts/dQw4w9WgXcQ", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        (
            "https://www.bilibili.com/video/BV1xx411c7mD/?p=2&spm_id_from=x",
            "bilibili",
            "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
        ),
        ("https://b23.tv/abc123", "bilibili", "https://b23.tv/abc123"),
    ],
)
def test_accepts_single_video_variants(raw: str, platform: str, canonical: str) -> None:
    ref = validate_source_url(raw)
    assert ref.platform == platform
    assert ref.canonical_url == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://evil.example/watch?v=dQw4w9WgXcQ",
        "http://127.0.0.1/watch?v=dQw4w9WgXcQ",
        "file:///etc/passwd",
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/watch?v=short",
        "https://www.bilibili.com/list/123",
        "https://www.youtube.com:8443/watch?v=dQw4w9WgXcQ",
        "not a url",
    ],
)
def test_rejects_unsafe_or_unsupported(raw: str) -> None:
    with pytest.raises((UnsafeUrlError, ValidationError)):
        validate_source_url(raw)


def test_playlist_query_is_stripped() -> None:
    ref = validate_source_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1")
    assert "list" not in ref.canonical_url
