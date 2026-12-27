"""SSRF guard for source URLs and thumbnails.

The guard validates the allowlisted host, resolves DNS and rejects private /
loopback / link-local / metadata addresses. Short links are resolved hop by
hop (no cookies) and every hop is validated again.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

from vidtrans.domain.errors import UnsafeUrlError
from vidtrans.platforms.urls import SHORT_REDIRECT_HOSTS, validate_source_url

Resolver = Callable[[str], list[str]]


class SSRFError(UnsafeUrlError):
    """Raised when a URL resolves to a non-public or disallowed destination."""


class RedirectClient(Protocol):
    def head(self, url: str, *, follow_redirects: bool = False) -> Any: ...
    def get(self, url: str, *, follow_redirects: bool = False, headers: dict[str, str] | None = None) -> Any: ...


def default_resolver(host: str) -> list[str]:
    """Resolve a host to all addresses; tests inject a fake resolver."""

    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    addresses: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0] not in addresses:
            addresses.append(str(sockaddr[0]))
    return addresses


def is_public_ip(value: str) -> bool:
    """Return whether an IP string is a public unicast address."""

    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local:
        return False
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def assert_public_host(host: str, resolver: Resolver | None = None) -> list[str]:
    """Resolve a host and reject it unless every address is public."""

    active_resolver = resolver or default_resolver
    try:
        addresses = active_resolver(host)
    except OSError as exc:
        raise SSRFError(f"无法解析域名 {host}") from exc
    if not addresses:
        raise SSRFError(f"域名 {host} 没有可用地址")
    for address in addresses:
        if not is_public_ip(address):
            raise SSRFError(f"域名 {host} 解析到非公网地址")
    return addresses


def _client_request(client: RedirectClient, method: str, url: str) -> Any:
    if method == "HEAD":
        try:
            response = client.head(url, follow_redirects=False)
        except Exception:  # noqa: BLE001 - fallback to GET if HEAD is unsupported
            response = client.get(url, follow_redirects=False, headers={"Range": "bytes=0-0"})
        if getattr(response, "status_code", 0) == 405:
            response = client.get(url, follow_redirects=False, headers={"Range": "bytes=0-0"})
        return response
    return client.get(url, follow_redirects=False, headers={"Range": "bytes=0-0"})


def _default_client() -> Any:
    import httpx

    return httpx.Client(
        follow_redirects=False,
        timeout=httpx.Timeout(10.0),
        headers={"User-Agent": "vidtrans/0.1 (+https://github.com/)"},
    )


def resolve_allowed_url(
    url: str,
    *,
    client: RedirectClient | None = None,
    resolver: Resolver | None = None,
    max_hops: int = 5,
) -> str:
    """Validate a source URL and resolve short-link redirects safely."""

    current = url
    owned_client = client is None
    active_client = client or _default_client()
    try:
        seen: set[str] = set()
        for _ in range(max_hops + 1):
            try:
                ref = validate_source_url(current)
            except UnsafeUrlError as exc:
                raise SSRFError(str(exc.message)) from exc
            host = (urlsplit(ref.canonical_url).hostname or "").lower()
            assert_public_host(host, resolver)
            current = ref.canonical_url
            if host not in SHORT_REDIRECT_HOSTS:
                return current
            if current in seen:
                raise SSRFError("短链出现循环重定向")
            seen.add(current)
            response = _client_request(active_client, "HEAD", current)
            status = int(getattr(response, "status_code", 0))
            if status in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise SSRFError("短链重定向缺少 Location")
                current = urljoin(current, location)
                continue
            if status >= 400:
                raise SSRFError(f"短链解析失败（HTTP {status}）")
            return current
        raise SSRFError("重定向次数超过上限")
    finally:
        if owned_client:
            close = getattr(active_client, "close", None)
            if close:
                close()


def assert_public_url(url: str, resolver: Resolver | None = None) -> None:
    """Validate a fully qualified URL for thumbnail fetches."""

    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise SSRFError("缩略图地址不合法")
    if parts.username is not None or parts.password is not None:
        raise SSRFError("缩略图地址不能包含凭据")
    assert_public_host(parts.hostname.lower(), resolver)


def iter_private_addresses(addresses: Iterable[str]) -> list[str]:
    """Helper for tests: return any non-public addresses in a list."""

    return [address for address in addresses if not is_public_ip(address)]
