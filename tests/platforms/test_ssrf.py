"""SSRF guard tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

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
