"""Regression tests for thumbnail SSRF URL validation."""

from __future__ import annotations

import pytest

from vidtrans.platforms.ssrf import SSRFError, assert_public_url

_PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
_NO_PROXY_ENV_NAMES = ("NO_PROXY", "no_proxy")
_THUMBNAIL_URLS = [
    "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    "https://i9.ytimg.com/vi_webp/dQw4w9WgXcQ/maxresdefault.webp",
    "https://i0.hdslb.com/bfs/archive/abc.jpg",
]
_PRIVATE_ADDRESSES = ["10.0.0.8", "172.16.0.1", "192.168.1.10", "100.64.0.1", "fd00::1"]


@pytest.fixture(autouse=True)
def _clear_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate tests from any proxy variables configured in the runner."""

    for name in _PROXY_ENV_NAMES + _NO_PROXY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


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


@pytest.mark.parametrize("url", _THUMBNAIL_URLS)
@pytest.mark.parametrize(
    "address",
    ["198.18.0.1", "198.19.255.254", "8.8.8.8", "fc00::1", "fc00::98"],
)
def test_thumbnail_cdn_allows_public_and_fake_ip(url: str, address: str) -> None:
    assert_public_url(url, resolver=lambda _host: [address])

@pytest.mark.parametrize("address", ["fc00:4000::1", "fd00:1234::1"])
def test_thumbnail_cdn_rejects_ula_outside_fake_ip_range(address: str) -> None:
    with pytest.raises(SSRFError):
        assert_public_url(
            _THUMBNAIL_URLS[0], resolver=lambda _host: [address]
        )


@pytest.mark.parametrize("url", _THUMBNAIL_URLS)
@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "not-an-ip",
    ],
)
def test_thumbnail_cdn_rejects_dangerous_addresses_even_with_proxy(
    url: str, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        assert_public_url(url, resolver=lambda _host: [address])


@pytest.mark.parametrize("url", _THUMBNAIL_URLS)
@pytest.mark.parametrize("address", _PRIVATE_ADDRESSES)
def test_thumbnail_cdn_rejects_private_ranges_without_proxy(url: str, address: str) -> None:
    with pytest.raises(SSRFError) as excinfo:
        assert_public_url(url, resolver=lambda _host: [address])
    message = str(excinfo.value)
    assert address in message
    assert "HTTP_PROXY" in message


@pytest.mark.parametrize("url", _THUMBNAIL_URLS)
@pytest.mark.parametrize("address", _PRIVATE_ADDRESSES)
def test_thumbnail_cdn_allows_private_ranges_with_proxy(
    url: str, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:7890")
    assert_public_url(url, resolver=lambda _host: [address])


@pytest.mark.parametrize("env_name", ["HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"])
def test_thumbnail_https_url_allows_https_or_all_proxy(
    env_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    assert_public_url(
        "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        resolver=lambda _host: ["10.0.0.8"],
    )


@pytest.mark.parametrize("env_name", ["HTTP_PROXY", "http_proxy"])
def test_thumbnail_https_url_rejects_http_proxy_only(
    env_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["10.0.0.8"],
        )


@pytest.mark.parametrize("env_name", ["HTTPS_PROXY", "https_proxy"])
def test_thumbnail_http_url_rejects_https_proxy_only(
    env_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        assert_public_url(
            "http://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["10.0.0.8"],
        )


@pytest.mark.parametrize("env_name", ["HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"])
def test_thumbnail_http_url_allows_http_or_all_proxy(
    env_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    assert_public_url(
        "http://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        resolver=lambda _host: ["10.0.0.8"],
    )


def test_thumbnail_http_url_no_proxy_bypass_rejects_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("NO_PROXY", ".ytimg.com")
    with pytest.raises(SSRFError):
        assert_public_url(
            "http://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["10.0.0.8"],
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://8.8.8.8/x.jpg",
        "http://1.1.1.1/x.jpg",
        "https://[2606:4700:4700::1111]/x.jpg",
        "https://[::ffff:8.8.8.8]/x.jpg",
        "https://8.8.8.8./x.jpg",
    ],
)
def test_assert_public_url_rejects_literal_ip(url: str) -> None:
    with pytest.raises(SSRFError):
        assert_public_url(url, resolver=lambda _host: ["8.8.8.8"])


@pytest.mark.parametrize(
    "url",
    [
        "https://i.ytimg.com:notaport/x.jpg",
        "https://i.ytimg.com:99999/x.jpg",
        "https://cdn.example.com:99999/x.jpg",
        "https://i.ytimg.com:8443/x.jpg",
        "http://cdn.example.com:8080/x.jpg",
    ],
)
def test_assert_public_url_rejects_invalid_or_nonstandard_ports(url: str) -> None:
    with pytest.raises(SSRFError):
        assert_public_url(url, resolver=lambda _host: ["8.8.8.8"])


@pytest.mark.parametrize(
    "url",
    [
        "https://i.ytimg.com:443/vi/dQw4w9WgXcQ/hqdefault.jpg",
        "http://i.ytimg.com:80/vi/dQw4w9WgXcQ/hqdefault.jpg",
    ],
)
def test_assert_public_url_allows_standard_ports(url: str) -> None:
    assert_public_url(url, resolver=lambda _host: ["198.18.0.1"])


def test_thumbnail_cdn_no_proxy_bypass_rejects_private_ranges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:7890")
    monkeypatch.setenv("NO_PROXY", ".ytimg.com")
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["10.0.0.8"],
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        "https://hdslb.com/bfs/archive/abc.jpg",
        "https://evil-ytimg.com/thumb.jpg",
        "https://ytimg.com.evil.example/thumb.jpg",
        "https://evilhdslb.com/thumb.jpg",
        "https://hdslb.com.evil.example/thumb.jpg",
        "https://cdn.example.com/thumb.jpg",
    ],
)
@pytest.mark.parametrize("address", ["198.18.0.1", "10.0.0.8"])
def test_non_cdn_or_spoofed_host_remains_strict_even_with_proxy(
    url: str, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        assert_public_url(url, resolver=lambda _host: [address])


def test_thumbnail_cdn_rejects_loopback_even_without_proxy() -> None:
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["127.0.0.1"],
        )


def test_thumbnail_cdn_rejects_mixed_public_and_dangerous_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["8.8.8.8", "169.254.169.254"],
        )


def test_thumbnail_cdn_rejects_credentials() -> None:
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://user:pass@i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: ["198.18.0.1"],
        )


def test_thumbnail_cdn_rejects_dns_failure_and_empty_result() -> None:
    def failing(_host: str) -> list[str]:
        raise OSError("dns down")

    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", resolver=failing
        )
    with pytest.raises(SSRFError):
        assert_public_url(
            "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            resolver=lambda _host: [],
        )
