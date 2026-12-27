"""Source URL allowlist and canonicalisation.

Only single-video YouTube and Bilibili URLs are accepted. Short links are
canonicalised where possible; b23.tv is kept and resolved later by the SSRF
guard.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from vidtrans.domain.errors import UnsafeUrlError, ValidationError

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}
BILIBILI_HOSTS = {
    "bilibili.com",
    "www.bilibili.com",
    "m.bilibili.com",
    "b23.tv",
}
ALLOWED_HOSTS = YOUTUBE_HOSTS | BILIBILI_HOSTS
SHORT_REDIRECT_HOSTS = {"b23.tv"}

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_BILI_ID = re.compile(r"^(BV[0-9A-Za-z]{10}|av[0-9]+)$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Validated source URL."""

    platform: str
    canonical_url: str
    original_url: str


def _clean_host(hostname: str | None) -> str:
    if not hostname:
        raise UnsafeUrlError("链接缺少域名")
    host = hostname.rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    raise UnsafeUrlError("不接受直接 IP 地址")


def validate_source_url(raw: str) -> SourceRef:
    """Validate and canonicalise a single YouTube/Bilibili video URL."""

    if not raw or len(raw) > 2048:
        raise UnsafeUrlError("链接为空或过长")
    try:
        parts = urlsplit(raw.strip())
    except ValueError as exc:
        raise UnsafeUrlError("无法解析链接") from exc
    if parts.scheme not in {"http", "https"}:
        raise UnsafeUrlError("只接受 http(s) 链接")
    if parts.username or parts.password:
        raise UnsafeUrlError("链接不能包含用户名或密码")
    host = _clean_host(parts.hostname)
    if host not in ALLOWED_HOSTS:
        raise UnsafeUrlError("只支持 YouTube 与哔哩哔哩链接")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrlError("链接端口不合法") from exc
    if port not in (None, 80, 443):
        raise UnsafeUrlError("不接受非标准端口")
    if host == "b23.tv":
        if not parts.path.strip("/"):
            raise UnsafeUrlError("无效的哔哩哔哩短链")
        return SourceRef(
            platform="bilibili",
            canonical_url=f"https://b23.tv/{parts.path.strip('/')}",
            original_url=raw,
        )

    query = parse_qs(parts.query, keep_blank_values=False)
    if host in YOUTUBE_HOSTS:
        video_id: str | None = None
        if host == "youtu.be":
            candidate = parts.path.strip("/").split("/")[0]
            if _VIDEO_ID.match(candidate):
                video_id = candidate
        elif parts.path in {"/watch", "/watch/"}:
            values = query.get("v", [])
            if values and _VIDEO_ID.match(values[0]):
                video_id = values[0]
        elif parts.path.startswith("/shorts/"):
            candidate = parts.path.split("/", 2)[2].strip("/")
            if _VIDEO_ID.match(candidate):
                video_id = candidate
        if not video_id:
            raise ValidationError("只支持 YouTube 单个视频链接")
        return SourceRef(
            platform="youtube",
            canonical_url=f"https://www.youtube.com/watch?v={video_id}",
            original_url=raw,
        )

    # Bilibili
    path_parts = [part for part in parts.path.split("/") if part]
    if len(path_parts) < 2 or path_parts[0] != "video" or not _BILI_ID.match(path_parts[1]):
        raise ValidationError("只支持哔哩哔哩单个视频链接")
    clean_query: dict[str, str] = {}
    p_values = query.get("p", [])
    if p_values and p_values[0].isdigit():
        clean_query["p"] = p_values[0]
    canonical = f"https://www.bilibili.com/video/{path_parts[1]}"
    if clean_query:
        canonical = f"{canonical}?{urlencode(clean_query)}"
    return SourceRef(platform="bilibili", canonical_url=canonical, original_url=raw)


def build_url(base: str, params: dict[str, str]) -> str:
    """Helper used by callers/tests to append query parameters."""

    parts = urlsplit(base)
    query = parse_qs(parts.query)
    for key, value in params.items():
        query[key] = [value]
    encoded = urlencode(query, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, encoded, ""))
