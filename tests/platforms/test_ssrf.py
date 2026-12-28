"""SSRF guard tests."""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Any

import pytest

from vidtrans.domain.errors import ValidationError
from vidtrans.platforms.ssrf import (
    SSRFError,
    assert_public_host,
    is_public_ip,
    resolve_allowed_url,
)


@dataclass
class FakeResponse:
    status_code: int
    headers: dict[str, str]


class FakeClient:
    def __init__(self, responses: dict[str, FakeResponse]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def head(self, url: str, *, follow_redirects: bool = False) -> Any:
        self.calls.append(url)
        return self.responses.get(url, FakeResponse(200, {}))

    def get(self, url: str, *, follow_redirects: bool = False, headers=None) -> Any:
        return self.head(url, follow_redirects=follow_redirects)


def public_resolver(host: str) -> list[str]:
    return {"b23.tv": ["1.1.1.1"], "www.bilibili.com": ["8.8.8.8"]}.get(host, ["9.9.9.9"])


def test_public_ips() -> None:
    assert is_public_ip("8.8.8.8")
    assert is_public_ip("2606:4700:4700::1111")
    for bad in (
        "127.0.0.1",
        "10.0.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",
        "224.0.0.1",
    ):
        assert not is_public_ip(bad), bad


def test_resolve_short_link_happy_path() -> None:
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    client = FakeClient(
        {"https://b23.tv/abc": FakeResponse(302, {"location": target})}
    )
    result = resolve_allowed_url(
        "https://b23.tv/abc", client=client, resolver=public_resolver
    )
    assert result == target
    assert client.calls == ["https://b23.tv/abc"]


def test_resolve_short_link_to_private_host_rejected() -> None:
    client = FakeClient({"https://b23.tv/abc": FakeResponse(302, {"location": "http://10.0.0.1/x"})})
    with pytest.raises(SSRFError):
        resolve_allowed_url("https://b23.tv/abc", client=client, resolver=public_resolver)


def test_resolve_short_link_to_non_allowlisted_rejected() -> None:
    client = FakeClient({"https://b23.tv/abc": FakeResponse(302, {"location": "https://evil.example/x"})})
    with pytest.raises(SSRFError):
        resolve_allowed_url("https://b23.tv/abc", client=client, resolver=public_resolver)


def test_private_dns_rejected() -> None:
    with pytest.raises(SSRFError):
        assert_public_host("www.bilibili.com", lambda host: ["10.0.0.8"])


def test_non_short_url_does_not_hit_client() -> None:
    client = FakeClient({})
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert resolve_allowed_url(url, client=client, resolver=public_resolver) == url
    assert client.calls == []


_WATCH_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
_PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
_HTTPS_PROXY_ENV_NAMES = ("HTTPS_PROXY", "ALL_PROXY", "https_proxy", "all_proxy")
_HTTP_ONLY_PROXY_ENV_NAMES = ("HTTP_PROXY", "http_proxy")
_NO_PROXY_ENV_NAMES = ("NO_PROXY", "no_proxy")
_PRIVATE_ADDRESSES = [
    "10.0.0.8",
    "172.16.0.1",
    "192.168.1.10",
    "100.64.0.1",
    "100.127.255.254",
    "fd00::1",
    "fc00:4000::1",
    "fd00:1234::1",
    "::ffff:10.0.0.8",
]


@pytest.fixture(autouse=True)
def _clear_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate tests from any proxy variables configured in the runner."""

    for name in _PROXY_ENV_NAMES + _NO_PROXY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (_WATCH_URL, _WATCH_URL),
        ("https://youtu.be/dQw4w9WgXcQ", _WATCH_URL),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", _WATCH_URL),
        (
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "https://www.bilibili.com/video/BV1xx411c7mD",
        ),
        ("https://b23.tv/abc", "https://b23.tv/abc"),
    ],
)
@pytest.mark.parametrize("address", ["142.251.167.119", "2606:4700:4700::1111"])
def test_trusted_source_host_public_address_passes(
    url: str, expected: str, address: str
) -> None:
    result = resolve_allowed_url(url, client=FakeClient({}), resolver=lambda _host: [address])
    assert result == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (_WATCH_URL, _WATCH_URL),
        ("https://youtu.be/dQw4w9WgXcQ", _WATCH_URL),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", _WATCH_URL),
        (
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "https://www.bilibili.com/video/BV1xx411c7mD",
        ),
        ("https://b23.tv/abc", "https://b23.tv/abc"),
    ],
)
@pytest.mark.parametrize("address", ["198.18.0.1", "198.19.255.254"])
def test_fake_ip_allowed_for_trusted_source_hosts(
    url: str, expected: str, address: str
) -> None:
    result = resolve_allowed_url(url, client=FakeClient({}), resolver=lambda _host: [address])
    assert result == expected


@pytest.mark.parametrize(
    "address",
    ["fc00::1", "fc00::98", "fc00:3fff:ffff:ffff:ffff:ffff:ffff:ffff"],
)
def test_ipv6_fake_ip_allowed_for_trusted_source_host(address: str) -> None:
    result = resolve_allowed_url(
        _WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address]
    )
    assert result == _WATCH_URL

@pytest.mark.parametrize("address", ["fc00:4000::1", "fd00:1234::1"])
def test_ipv6_ula_outside_fake_ip_range_rejected_without_proxy(address: str) -> None:
    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address])
    assert address in str(excinfo.value)

def test_ipv4_mapped_fake_ip_allowed_for_trusted_source_host() -> None:
    result = resolve_allowed_url(
        _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["::ffff:198.18.0.1"]
    )
    assert result == _WATCH_URL


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "169.254.169.254",
        "169.254.1.1",
        "0.0.0.0",
        "224.0.0.1",
        "239.255.255.255",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "not-an-ip",
    ],
)
def test_dangerous_or_invalid_address_rejected_for_trusted_host(address: str) -> None:
    with pytest.raises(SSRFError):
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address])


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "169.254.169.254", "0.0.0.0", "224.0.0.1", "fe80::1"],
)
def test_dangerous_address_rejected_even_with_proxy_env(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address])


@pytest.mark.parametrize("address", _PRIVATE_ADDRESSES)
def test_private_ranges_rejected_without_proxy(address: str) -> None:
    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address])
    message = str(excinfo.value)
    assert address in message
    assert "HTTP_PROXY" in message


@pytest.mark.parametrize("env_name", _HTTPS_PROXY_ENV_NAMES)
@pytest.mark.parametrize("address", _PRIVATE_ADDRESSES)
def test_private_ranges_allowed_with_https_proxy_env(
    env_name: str, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    result = resolve_allowed_url(
        _WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address]
    )
    assert result == _WATCH_URL


@pytest.mark.parametrize("env_name", _HTTP_ONLY_PROXY_ENV_NAMES)
@pytest.mark.parametrize("address", ["10.0.0.8", "100.64.0.1", "fd00::1"])
def test_http_proxy_only_rejected_for_https_source(
    env_name: str, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(env_name, "http://127.0.0.1:7890")
    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(
            _WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address]
        )
    assert "HTTPS_PROXY" in str(excinfo.value)


def test_empty_proxy_env_is_not_treated_as_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "")
    monkeypatch.setenv("HTTPS_PROXY", "   ")
    monkeypatch.setenv("ALL_PROXY", "")
    with pytest.raises(SSRFError):
        resolve_allowed_url(
            _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["10.0.0.8"]
        )


@pytest.mark.parametrize(
    "no_proxy_value",
    ["*", ".youtube.com", "www.youtube.com", "*.youtube.com", "youtube.com:443"],
)
def test_no_proxy_bypass_rejects_private_address(
    no_proxy_value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("no_proxy", no_proxy_value)
    with pytest.raises(SSRFError):
        resolve_allowed_url(
            _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["10.0.0.8"]
        )


def test_no_proxy_unrelated_host_still_allows_private_with_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("NO_PROXY", "bilibili.com,localhost")
    result = resolve_allowed_url(
        _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["10.0.0.8"]
    )
    assert result == _WATCH_URL


def test_no_proxy_bypass_still_allows_fake_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("NO_PROXY", "*")
    result = resolve_allowed_url(
        _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["198.18.0.1"]
    )
    assert result == _WATCH_URL


@pytest.mark.parametrize(
    "address",
    ["192.0.2.1", "198.51.100.1", "203.0.113.1", "2001:db8::1", "240.0.0.1"],
)
def test_non_proxy_special_ranges_rejected_even_with_proxy(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [address])


def test_mixed_public_and_private_rejected_without_proxy() -> None:
    with pytest.raises(SSRFError):
        resolve_allowed_url(
            _WATCH_URL,
            client=FakeClient({}),
            resolver=lambda _host: ["8.8.8.8", "10.0.0.8"],
        )


def test_mixed_public_and_private_allowed_with_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    result = resolve_allowed_url(
        _WATCH_URL,
        client=FakeClient({}),
        resolver=lambda _host: ["8.8.8.8", "10.0.0.8"],
    )
    assert result == _WATCH_URL


def test_mixed_public_and_dangerous_rejected_with_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        resolve_allowed_url(
            _WATCH_URL,
            client=FakeClient({}),
            resolver=lambda _host: ["8.8.8.8", "127.0.0.1"],
        )


def test_trusted_host_rejection_message_lists_addresses_and_proxy_hint() -> None:
    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(
            _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["10.0.0.8"]
        )
    message = str(excinfo.value)
    assert "10.0.0.8" in message
    assert "HTTP_PROXY" in message
    assert "未检测到" in message


def test_dangerous_address_rejection_message_lists_address_and_proxy_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(
            _WATCH_URL, client=FakeClient({}), resolver=lambda _host: ["127.0.0.1"]
        )
    message = str(excinfo.value)
    assert "127.0.0.1" in message
    assert "HTTP_PROXY" in message


def test_dns_failure_rejected_for_trusted_host() -> None:
    def failing(_host: str) -> list[str]:
        raise socket.gaierror("temporary failure in name resolution")

    with pytest.raises(SSRFError) as excinfo:
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=failing)
    assert "DNS" in str(excinfo.value)


def test_empty_dns_result_rejected_for_trusted_host() -> None:
    with pytest.raises(SSRFError):
        resolve_allowed_url(_WATCH_URL, client=FakeClient({}), resolver=lambda _host: [])


@pytest.mark.parametrize(
    "raw",
    [
        "https://127.0.0.1/watch?v=dQw4w9WgXcQ",
        "https://[::1]/watch?v=dQw4w9WgXcQ",
        "https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com:8443/watch?v=dQw4w9WgXcQ",
        "ftp://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://evil.example/watch?v=dQw4w9WgXcQ",
    ],
)
def test_source_url_restrictions_preserved_with_fake_ip_resolver(
    raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises(SSRFError):
        resolve_allowed_url(raw, client=FakeClient({}), resolver=lambda _host: ["198.18.0.1"])


def test_source_url_path_restrictions_preserved_with_fake_ip_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    with pytest.raises((SSRFError, ValidationError)):
        resolve_allowed_url(
            "https://www.youtube.com/playlist?list=PL123",
            client=FakeClient({}),
            resolver=lambda _host: ["198.18.0.1"],
        )


def test_short_link_redirect_hop_allowed_with_fake_ip() -> None:
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    client = FakeClient({"https://b23.tv/abc": FakeResponse(302, {"location": target})})

    def resolver(host: str) -> list[str]:
        return {"b23.tv": ["198.18.0.1"], "www.bilibili.com": ["198.19.0.5"]}[host]

    result = resolve_allowed_url("https://b23.tv/abc", client=client, resolver=resolver)
    assert result == target
    assert client.calls == ["https://b23.tv/abc"]


def test_short_link_redirect_hop_rejects_dangerous_address() -> None:
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    client = FakeClient({"https://b23.tv/abc": FakeResponse(302, {"location": target})})

    def resolver(host: str) -> list[str]:
        return {"b23.tv": ["198.18.0.1"], "www.bilibili.com": ["127.0.0.1"]}[host]

    with pytest.raises(SSRFError):
        resolve_allowed_url("https://b23.tv/abc", client=client, resolver=resolver)
    assert client.calls == ["https://b23.tv/abc"]


def test_short_link_redirect_hop_private_allowed_with_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    client = FakeClient({"https://b23.tv/abc": FakeResponse(302, {"location": target})})

    def resolver(host: str) -> list[str]:
        return {"b23.tv": ["10.0.0.1"], "www.bilibili.com": ["10.0.0.2"]}[host]

    assert resolve_allowed_url("https://b23.tv/abc", client=client, resolver=resolver) == target


def test_short_link_non_allowlisted_redirect_rejected_after_fake_ip_first_hop() -> None:
    client = FakeClient(
        {"https://b23.tv/abc": FakeResponse(302, {"location": "https://evil.example/x"})}
    )
    with pytest.raises(SSRFError):
        resolve_allowed_url(
            "https://b23.tv/abc", client=client, resolver=lambda _host: ["198.18.0.1"]
        )


def test_is_public_ip_stays_strict_for_platform_private_ranges() -> None:
    for address in ("198.18.0.1", "198.19.255.254", "100.64.0.1", "fc00::1", "fd00::1"):
        assert not is_public_ip(address), address


def test_assert_public_host_stays_strict_for_trusted_platform_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    for address in ("198.18.0.1", "10.0.0.8", "100.64.0.1", "fd00::1"):
        with pytest.raises(SSRFError):
            assert_public_host("www.youtube.com", lambda _host, addr=address: [addr])
