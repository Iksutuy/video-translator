"""yt-dlp integration: metadata probing, subtitle selection and downloading."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidtrans.domain.errors import (
    BotCheckError,
    DownloadError,
    LoginRequiredError,
    TaskCancelled,
    ValidationError,
    VidtransError,
)
from vidtrans.domain.languages import asr_language_code
from vidtrans.domain.models import DownloadResult, VideoInfo
from vidtrans.domain.options import TaskOptions
from vidtrans.infra.process import ProcessRunner, python_env
from vidtrans.platforms.ssrf import resolve_allowed_url
from vidtrans.platforms.urls import SourceRef, validate_source_url
from vidtrans.runtime.resolver import ytdlp_command

if TYPE_CHECKING:
    from vidtrans.config import Settings

_VIDEO_EXTS = {".mkv", ".mp4", ".webm", ".mov", ".flv", ".avi"}
_PROGRESS = re.compile(r"download:(\d+)/(\d+)")
_PERCENT = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)%")
_BOT_RE = re.compile(r"not\s+a\s+bot|sign\s+in\s+to\s+confirm|confirm\s+you.?re\s+not", re.I)
_LOGIN_RE = re.compile(
    r"login\s+required|cookies.*(?:login|authentication|required)|members.?only|"
    r"sign\s+in\s+to\s+view|private\s+video",
    re.I,
)
_FORMAT_RE = re.compile(r"requested format is not available|no video formats found", re.I)
_UNSUPPORTED_RE = re.compile(r"unsupported url|is not a valid url", re.I)
_NETWORK_RE = re.compile(r"timed?\s*out|unable to download|http error|connection|network", re.I)


def parse_download_progress(line: str) -> float | None:
    """Parse our yt-dlp progress template (or a percent line) into 0..1."""

    match = _PROGRESS.search(line)
    if match:
        downloaded, total = int(match.group(1)), int(match.group(2))
        if total <= 0:
            return None
        return max(0.0, min(1.0, downloaded / total))
    percent = _PERCENT.search(line)
    if percent:
        return max(0.0, min(1.0, float(percent.group(1)) / 100.0))
    return None


def classify_download_error(text: str) -> VidtransError:
    """Map yt-dlp/subprocess stderr to a structured, user-actionable error."""

    sample = (text or "")[-4000:]
    if _BOT_RE.search(sample):
        return BotCheckError("平台要求人机校验，请更新 Cookie 或稍后重试")
    if _LOGIN_RE.search(sample):
        return LoginRequiredError("该视频需要登录 Cookie 才能下载")
    if _UNSUPPORTED_RE.search(sample):
        return ValidationError("不支持的链接或视频页面")
    if _FORMAT_RE.search(sample):
        return DownloadError("没有符合条件的视频格式，请降低画质或更新 yt-dlp")
    if _NETWORK_RE.search(sample):
        return DownloadError("下载网络失败，请检查网络后重试")
    return DownloadError("yt-dlp 下载失败", detail=sample[-1000:])


@dataclass(frozen=True, slots=True)
class SubtitleChoice:
    """The subtitle track requested from yt-dlp."""

    kind: str  # manual | auto
    language: str


_LANGUAGE_ALIASES = {
    "he": "iw",
    "iw": "he",
    "id": "in",
    "in": "id",
    "nb": "no",
    "no": "nb",
}

def _language_candidates(code: str) -> list[str]:
    """Return ordered match candidates for a possibly regional language code.

    yt-dlp reports e.g. YouTube's ``language`` as ``en-US`` while the manual
    and automatic caption maps use ``en``.  Prefer the exact region tag, then
    the ASR/base code, then the primary language; Chinese region/script tags
    prefer the matching script variant (``zh-Hans``/``zh-Hant``), and legacy
    language aliases (``he``/``iw``, ``id``/``in``, ``nb``/``no``) are tried.
    """

    normalized = code.strip().replace("_", "-")
    if not normalized:
        return []
    parts = normalized.split("-")
    base = parts[0] if parts else normalized
    lower_parts = {part.lower() for part in parts[1:]}
    raw: list[str | None] = [normalized]
    if base.lower() == "zh":
        if "hant" in lower_parts or lower_parts & {"tw", "hk", "mo"}:
            raw.append("zh-Hant")
        elif "hans" in lower_parts or lower_parts & {"cn", "sg"}:
            raw.append("zh-Hans")
    raw.append(asr_language_code(normalized))
    raw.append(base)
    raw.append(_LANGUAGE_ALIASES.get(base.lower()))
    candidates: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not item:
            continue
        lowered = item.lower()
        if lowered not in seen:
            seen.add(lowered)
            candidates.append(item)
    return candidates

def _matching_language(keys: list[str], code: str) -> str | None:
    """Match a language/region code against caption track keys."""

    if not keys:
        return None
    candidates = _language_candidates(code)
    normalized_keys = {key.replace("_", "-").lower(): key for key in keys}
    for candidate in candidates:
        exact = normalized_keys.get(candidate.lower())
        if exact is not None:
            return exact
    for candidate in candidates:
        prefix = candidate.lower() + "-"
        for key in keys:
            if key.replace("_", "-").lower().startswith(prefix):
                return key
    return None

def _choose_from(
    mapping: dict[str, Any], preferred: str | None, *, automatic: bool
) -> str | None:
    if not mapping:
        return None
    keys = list(mapping.keys())
    if preferred:
        matched = _matching_language(keys, preferred)
        if matched:
            return matched
        return None
    if automatic:
        for key in keys:
            if key.lower().endswith("-orig"):
                return key
    for fallback in ("en", "ja", "ko", "zh"):
        matched = _matching_language(keys, fallback)
        if matched:
            return matched
    return keys[0]


def choose_caption(
    info: VideoInfo,
    source_language: str | None,
    subtitle_source: str,
) -> SubtitleChoice | None:
    """Choose manual subtitles before automatic captions."""

    if subtitle_source == "asr":
        return None
    preferred = source_language or info.source_language
    manual = _choose_from(info.manual_subtitles, preferred, automatic=False)
    if manual:
        return SubtitleChoice("manual", manual)
    automatic = _choose_from(info.automatic_captions, preferred, automatic=True)
    if automatic:
        return SubtitleChoice("auto", automatic)
    return None


class YtDlpDownloader:
    """Probe and download videos using the yt-dlp Python module."""

    def __init__(
        self,
        runner: ProcessRunner | None = None,
        resolve_url: Callable[[str], str] | None = None,
        settings: Settings | None = None,
    ) -> None:
        """Create a downloader.

        Args:
            runner: Subprocess runner (defaults to :class:`ProcessRunner`).
            resolve_url: URL policy callback (SSRF/allow-list validation).
            settings: Optional settings for managed/bundled yt-dlp resolution;
                loaded from the environment when omitted.
        """
        self._runner = runner or ProcessRunner()
        self._resolve_url = resolve_url or resolve_allowed_url
        self._settings = settings

    def _base_command(self) -> list[str]:
        """Return the yt-dlp argv prefix using the resolved runtime tool.

        Prefers an explicit ``VIDTRANS_YTDLP`` override, the managed active
        standalone binary, a bundled binary or PATH entry; otherwise uses the
        hidden ``vidtrans _ytdlp`` command when frozen and ``python -m yt_dlp``
        in source checkouts.
        """

        return [*ytdlp_command(self._settings), "--no-color", "--no-playlist"]

    def _resolve(self, raw_url: str) -> SourceRef:
        safe_url = self._resolve_url(raw_url)
        return validate_source_url(safe_url)

    def _run_probe(self, ref: SourceRef, cookie_path: str | Path | None) -> VideoInfo:
        args = [
            *self._base_command(),
            "-J",
            "--skip-download",
            "--no-warnings",
        ]
        if cookie_path:
            args.extend(["--cookies", str(cookie_path)])
        args.append(ref.canonical_url)
        result = self._runner.run(
            args,
            timeout_s=180,
            capture_stdout=True,
            env=python_env(),
        )
        if result.cancelled:
            raise TaskCancelled("探测已取消")
        if result.timed_out:
            raise DownloadError("探测超时，请稍后重试")
        if not result.ok:
            raise classify_download_error(result.stderr or result.stdout)
        raw = result.stdout.strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Some yt-dlp versions print warnings before the JSON object.
            line = next((line for line in raw.splitlines() if line.startswith("{")), "")
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DownloadError("无法解析 yt-dlp 元数据", detail=raw[-1000:]) from exc
        formats = data.get("formats") or []
        heights = [
            int(item["height"])
            for item in formats
            if isinstance(item, dict) and isinstance(item.get("height"), (int, float))
        ]
        return VideoInfo(
            platform=ref.platform,
            url=ref.canonical_url,
            title=str(data.get("title") or "untitled"),
            duration_s=(
                float(data["duration"]) if isinstance(data.get("duration"), (int, float)) else None
            ),
            thumbnail_url=data.get("thumbnail") or None,
            source_language=data.get("language") or None,
            manual_subtitles=dict(data.get("subtitles") or {}),
            automatic_captions=dict(data.get("automatic_captions") or {}),
            max_height=max(heights) if heights else None,
            uploader=data.get("uploader") or None,
        )

    def probe(self, url: str, cookie_path: str | Path | None = None) -> VideoInfo:
        """Probe a source URL after SSRF-safe resolution."""

        ref = self._resolve(url)
        return self._run_probe(ref, cookie_path)

    def _build_download_args(
        self,
        ref: SourceRef,
        options: TaskOptions,
        target_dir: Path,
        subtitle_choice: SubtitleChoice | None,
        cookie_path: str | Path | None,
    ) -> list[str]:
        args = [
            *self._base_command(),
            "--newline",
            "--progress",
            "--no-simulate",
            "--write-info-json",
            "--write-thumbnail",
            "--merge-output-format",
            "mkv",
            "-f",
            f"bv*[height<={options.max_height}]+ba/b[height<={options.max_height}]",
            "--retries",
            "3",
            "--fragment-retries",
            "3",
            "--progress-template",
            "download:%(progress.downloaded_bytes)s/%(progress.total_bytes)s",
            "--print",
            "after_move:filepath",
            "-P",
            str(target_dir),
            "-o",
            "%(id)s.%(ext)s",
        ]
        if cookie_path:
            args.extend(["--cookies", str(cookie_path)])
        if subtitle_choice is not None:
            args.extend(
                [
                    "--write-subs" if subtitle_choice.kind == "manual" else "--write-auto-subs",
                    "--sub-langs",
                    subtitle_choice.language,
                    "--sub-format",
                    "vtt",
                    "--convert-subs",
                    "vtt",
                ]
            )
        args.append(ref.canonical_url)
        return args

    def _find_outputs(
        self,
        target_dir: Path,
        stdout: str,
        subtitle_choice: SubtitleChoice | None,
    ) -> tuple[Path, Path | None, Path | None, Path | None]:
        paths_from_print: list[Path] = []
        for line in stdout.splitlines():
            candidate = Path(line.strip())
            if candidate.suffix.lower() in _VIDEO_EXTS:
                if not candidate.is_absolute():
                    candidate = target_dir / candidate
                if candidate.exists() and not candidate.name.endswith(".part"):
                    paths_from_print.append(candidate)
        video: Path | None = paths_from_print[-1] if paths_from_print else None
        if video is None:
            candidates = [
                path
                for path in target_dir.iterdir()
                if path.is_file()
                and path.suffix.lower() in _VIDEO_EXTS
                and not path.name.endswith(".part")
                and not path.name.endswith(".temp")
            ]
            if candidates:
                video = max(candidates, key=lambda path: path.stat().st_size)
        if video is None:
            raise DownloadError("下载完成但找不到视频文件")
        subtitles = [
            path
            for path in target_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".vtt", ".srt"}
        ]
        subtitle: Path | None = None
        if subtitles:
            if subtitle_choice:
                lang = subtitle_choice.language.lower()
                matched = [path for path in subtitles if lang in path.name.lower()]
                subtitle = matched[-1] if matched else subtitles[-1]
            else:
                subtitle = subtitles[-1]
        info_json = next(iter(target_dir.glob("*.info.json")), None)
        thumbnails = [
            path
            for path in target_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        ]
        return video, subtitle, info_json, (thumbnails[-1] if thumbnails else None)

    def download(
        self,
        url: str,
        options: TaskOptions,
        target_dir: Path,
        subtitle_choice: SubtitleChoice | None,
        cookie_path: str | Path | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> DownloadResult:
        """Download the best video up to the requested height.

        Progress is reported as 0..1. The method never uses a shell and
        terminates the yt-dlp process tree when cancellation is requested.
        """

        ref = self._resolve(url)
        target_dir.mkdir(parents=True, exist_ok=True)
        args = self._build_download_args(ref, options, target_dir, subtitle_choice, cookie_path)

        def report_line(line: str) -> None:
            progress = parse_download_progress(line)
            if progress is not None:
                on_progress(progress)

        result = self._runner.run(
            args,
            timeout_s=None,
            is_cancelled=is_cancelled,
            on_stdout_line=report_line,
            capture_stdout=True,
            env=python_env(),
        )
        if result.cancelled:
            raise TaskCancelled("下载已取消")
        if result.timed_out:
            raise DownloadError("下载超时，请稍后重试")
        if not result.ok:
            raise classify_download_error(result.stderr or result.stdout)

        video, subtitle, info_json, thumbnail = self._find_outputs(
            target_dir, result.stdout, subtitle_choice
        )
        info: dict[str, Any] = {}
        if info_json and info_json.exists():
            try:
                info = json.loads(info_json.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                info = {}
        language = subtitle_choice.language if subtitle_choice else None
        kind = subtitle_choice.kind if subtitle_choice else None
        return DownloadResult(
            video_path=str(video),
            info=info,
            subtitle_path=str(subtitle) if subtitle else None,
            subtitle_kind=kind,
            subtitle_language=language,
            thumbnail_path=str(thumbnail) if thumbnail else None,
        )
