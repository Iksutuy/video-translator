"""SSRF guard for source URLs and thumbnails.

The guard validates the allowlisted host, resolves DNS and rejects private /
loopback / link-local / metadata addresses. Short links are resolved hop by
hop (no cookies) and every hop is validated again.

Source URLs whose host is in the exact platform allowlist, and thumbnail URLs
on the platform image CDN allowlist, use a narrow trusted-host address policy:
public addresses and the Clash/Surge/sing-box fake-IP ranges
(198.18.0.0/15 and fc00::/18) are accepted; RFC1918, CGNAT and other IPv6 ULA
addresses are accepted only when a proxy
environment variable matching the URL scheme (HTTPS_PROXY/ALL_PROXY for https,
HTTP_PROXY/ALL_PROXY for http) is configured and not bypassed by NO_PROXY;
loopback, link-local, multicast, unspecified, reserved and invalid addresses
are always rejected. Arbitrary hosts remain strictly public-only.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

from vidtrans.domain.errors import UnsafeUrlError
from vidtrans.platforms.urls import ALLOWED_HOSTS, SHORT_REDIRECT_HOSTS, validate_source_url

Resolver = Callable[[str], list[str]]

TRUSTED_THUMBNAIL_HOST_SUFFIXES: tuple[str, ...] = ("ytimg.com", "hdslb.com")

_FAKE_IP_NETWORK = ipaddress.IPv4Network("198.18.0.0/15")
# Standard IPv6 fake-IP pool used by Clash/Mihomo, sing-box and Surge TUN
# configurations (the IPv6 counterpart of 198.18.0.0/15).  Other ULA ranges
# (fd00::/8 and the rest of fc00::/7) still require a proxy environment.
_FAKE_IP_NETWORK_V6 = ipaddress.IPv6Network("fc00::/18")
_PROXY_PRIVATE_V4_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),
)
_PROXY_PRIVATE_V6_NETWORKS = (ipaddress.IPv6Network("fc00::/7"),)
_SCHEME_PROXY_ENV_VARS: dict[str, frozenset[str]] = {
    "http": frozenset({"HTTP_PROXY", "ALL_PROXY"}),
    "https": frozenset({"HTTPS_PROXY", "ALL_PROXY"}),
}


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


def _normalize_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Unwrap IPv4-mapped IPv6 addresses so policies apply to the IPv4 target."""

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_public_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return whether a normalized IP address is public unicast."""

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


def is_public_ip(value: str) -> bool:
    """Return whether an IP string is a public unicast address."""

    try:
        ip = _normalize_ip(ipaddress.ip_address(value))
    except ValueError:
        return False
    return _is_public_address(ip)


def _is_dangerous_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return whether a normalized address is forbidden for every host."""

    if isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local:
        return True
    return bool(
        ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
    )


def _address_allowed_for_trusted_host(address: str, *, proxy_configured: bool) -> bool:
    """Return whether a trusted platform host may resolve to this address.

    Public addresses and the IPv4/IPv6 fake-IP ranges are accepted. RFC1918,
    CGNAT and other IPv6 ULA addresses are accepted only when a proxy
    environment is set. Dangerous, invalid and all other non-public ranges are
    rejected.
    """

    try:
        ip = _normalize_ip(ipaddress.ip_address(address))
    except ValueError:
        return False
    if _is_dangerous_address(ip):
        return False
    if _is_public_address(ip):
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        if ip in _FAKE_IP_NETWORK:
            return True
        return bool(
            proxy_configured
            and any(ip in network for network in _PROXY_PRIVATE_V4_NETWORKS)
        )
    if ip in _FAKE_IP_NETWORK_V6:
        return True
    return bool(
        proxy_configured and any(ip in network for network in _PROXY_PRIVATE_V6_NETWORKS)
    )


def _proxy_configured_for_host(
    host: str, scheme: str, environ: Mapping[str, str] | None = None
) -> bool:
    """Return whether proxy env vars for the URL scheme apply to a host.

    HTTPS URLs require HTTPS_PROXY or ALL_PROXY; HTTP URLs require HTTP_PROXY or
    ALL_PROXY. Variable names are matched case-insensitively (HTTP_PROXY and
    http_proxy). Values are checked for presence only and are never included in
    errors. NO_PROXY supports ``*``, suffix domains, exact hosts and optional
    ports; a matching entry makes the proxy unavailable for the host.
    """

    proxy_env_vars = _SCHEME_PROXY_ENV_VARS.get(scheme.lower())
    if proxy_env_vars is None:
        return False
    active_env = os.environ if environ is None else environ
    proxy_configured = False
    no_proxy_values: list[str] = []
    for key, value in active_env.items():
        upper_key = key.upper()
        if upper_key in proxy_env_vars and value.strip():
            proxy_configured = True
        elif upper_key == "NO_PROXY":
            no_proxy_values.append(value)
    if not proxy_configured:
        return False
    normalized_host = host.rstrip(".").lower()
    for raw_entry in ",".join(no_proxy_values).split(","):
        entry = raw_entry.strip().lower()
        if not entry:
            continue
        if entry == "*":
            return False
        if entry.startswith("*."):
            entry = entry[2:]
        entry = entry.lstrip(".")
        entry_host = entry.split(":", 1)[0].strip("[]")
        if entry_host and (
            normalized_host == entry_host or normalized_host.endswith(f".{entry_host}")
        ):
            return False
    return True


def _is_trusted_source_host(host: str) -> bool:
    """Return whether a source host is on the exact platform allowlist."""

    return host.rstrip(".").lower() in ALLOWED_HOSTS


def is_trusted_thumbnail_host(host: str) -> bool:
    """Return whether a thumbnail host is under an allowlisted platform CDN."""

    normalized = host.rstrip(".").lower()
    if not normalized or normalized.startswith(".") or ".." in normalized:
        return False
    return any(normalized.endswith(f".{suffix}") for suffix in TRUSTED_THUMBNAIL_HOST_SUFFIXES)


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


def _assert_trusted_host(
    host: str, scheme: str, resolver: Resolver | None = None
) -> list[str]:
    """Resolve an allowlisted host with the narrow trusted-host address policy.

    Callers must only pass source hosts from ``ALLOWED_HOSTS`` or thumbnail
    hosts accepted by ``is_trusted_thumbnail_host``. ``scheme`` is the URL
    scheme used to decide which proxy variable can cover private destinations.
    DNS failure or an empty answer still raises ``SSRFError`` and every
    resolved address must pass.
    """

    active_resolver = resolver or default_resolver
    try:
        addresses = active_resolver(host)
    except OSError as exc:
        raise SSRFError(
            f"无法解析域名 {host}（请检查 DNS；如使用代理，请确认 "
            "HTTP_PROXY/HTTPS_PROXY/ALL_PROXY 已设置且未被 NO_PROXY 排除）"
        ) from exc
    if not addresses:
        raise SSRFError(
            f"域名 {host} 没有可用地址（请检查 DNS；如使用代理，请确认 "
            "HTTP_PROXY/HTTPS_PROXY/ALL_PROXY 已设置且未被 NO_PROXY 排除）"
        )
    proxy_configured = _proxy_configured_for_host(host, scheme)
    rejected = [
        address
        for address in addresses
        if not _address_allowed_for_trusted_host(address, proxy_configured=proxy_configured)
    ]
    if not rejected:
        return addresses
    rejected_text = ", ".join(rejected[:8])
    if len(rejected) > 8:
        rejected_text += f" 等 {len(rejected)} 个地址"
    if proxy_configured:
        hint = (
            "已检测到适用于当前协议的代理环境变量（HTTPS 需 HTTPS_PROXY/ALL_PROXY，"
            "HTTP 需 HTTP_PROXY/ALL_PROXY）；请检查 DNS 或代理，"
            "无代理/TUN 路由时仍可能网络失败"
        )
    else:
        hint = (
            "未检测到适用于当前协议的代理（HTTPS 需 HTTPS_PROXY/ALL_PROXY，"
            "HTTP 需 HTTP_PROXY/ALL_PROXY，且未被 NO_PROXY 排除）；"
            "除 IPv4/IPv6 fake-IP 段外的内网/CGNAT/ULA 仅在有代理时放行（无代理/TUN 路由时仍可能网络失败）"
        )
    raise SSRFError(
        f"域名 {host} 解析到不允许的地址 {rejected_text}"
        f"（IPv4/IPv6 fake-IP 段已放行；回环/链路本地/保留地址始终拒绝）；{hint}"
    )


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
            canonical_parts = urlsplit(ref.canonical_url)
            host = (canonical_parts.hostname or "").lower()
            if _is_trusted_source_host(host):
                _assert_trusted_host(host, canonical_parts.scheme, resolver)
            else:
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
    host = parts.hostname.lower()
    try:
        ipaddress.ip_address(host.rstrip("."))
    except ValueError:
        pass
    else:
        raise SSRFError("缩略图地址不接受直接 IP 地址")
    try:
        port = parts.port
    except ValueError as exc:
        raise SSRFError("缩略图地址端口不合法") from exc
    if port not in (None, 80, 443):
        raise SSRFError("缩略图地址不接受非标准端口")
    if is_trusted_thumbnail_host(host):
        _assert_trusted_host(host, parts.scheme, resolver)
    else:
        assert_public_host(host, resolver)


def iter_private_addresses(addresses: Iterable[str]) -> list[str]:
    """Helper for tests: return any non-public addresses in a list."""

    return [address for address in addresses if not is_public_ip(address)]
