"""Regression tests for thumbnail SSRF URL validation."""

from __future__ import annotations

import pytest

from vidtrans.platforms.ssrf import SSRFError, assert_public_url


def test_assert_public_url_rejects_embedded_credentials() -> None:
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://user:pass@cdn.example.com/thumb.jpg",
            resolver=lambda _host: ["8.8.8.8"],
        )


def test_assert_public_url_accepts_public_https_url() -> None:
    assert_public_url(
        "https://cdn.example.com/thumb.jpg",
        resolver=lambda _host: ["8.8.8.8"],
    )
