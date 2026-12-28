"""Build the environment status / startup preflight payload.

The payload is shared by ``GET /api/v1/environment`` and the public
``GET /api/v1/environment/preflight`` endpoint.  Checks are collected by
:func:`vidtrans.cli.collect_checks` (the same source as ``vidtrans check``) and
combined with managed tool and local model state.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidtrans.runtime import catalog
from vidtrans.runtime.installer import installed_versions, tool_state
from vidtrans.runtime.models import list_models
from vidtrans.runtime.resolver import (
    ResolvedTool,
    probe_version,
    resolve_ffmpeg,
    resolve_ffprobe,
    resolve_ytdlp,
)

if TYPE_CHECKING:
    from vidtrans.config import Settings
    from vidtrans.runtime.resolver import Runner

# Tool spec metadata is always present in catalog; used as defensive fallback.
_MISSING_SPEC = catalog.ToolSpec(
    id="", label="", description="", notes="", releases=()
)


def _current_tool(
    tool: str, resolved: ResolvedTool, *, runner: Runner | None
) -> dict[str, Any]:
    """Probe one resolved tool and return the API ``current`` object."""

    if not resolved.command:
        return {
            "version": "",
            "path": resolved.path,
            "source": resolved.source,
            "ok": False,
            "message": resolved.message or f"{tool} not found",
        }
    ok, version, message = probe_version(tool, resolved.command, runner=runner)
    return {
        "version": (version or "") if ok else "",
        "path": resolved.path,
        "source": resolved.source,
        "ok": ok,
        "message": "" if ok else (message or f"{tool} not runnable"),
    }


def _ffmpeg_current(
    settings: Settings, *, runner: Runner | None, env: Mapping[str, str] | None
) -> dict[str, Any]:
    """Probe the ffmpeg + ffprobe pair and report it as one tool entry."""

    current = _current_tool("ffmpeg", resolve_ffmpeg(settings, env=env), runner=runner)
    if not current["ok"]:
        return current
    ffprobe = resolve_ffprobe(settings, env=env)
    if not ffprobe.command:
        current["ok"] = False
        current["message"] = f"ffprobe: {ffprobe.message or 'not found'}"
        return current
    ffprobe_ok, _version, message = probe_version(
        "ffprobe", ffprobe.command, runner=runner
    )
    if not ffprobe_ok:
        current["ok"] = False
        current["message"] = f"ffprobe: {message or 'not runnable'}"
    return current


def _tool_status(
    tool: str,
    settings: Settings,
    *,
    runner: Runner | None,
    env: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Build one tool entry for the environment payload."""

    spec = catalog.get_tool_spec(tool) or _MISSING_SPEC
    if tool == "yt-dlp":
        current = _current_tool("yt-dlp", resolve_ytdlp(settings, env=env), runner=runner)
    else:
        current = _ffmpeg_current(settings, runner=runner, env=env)
    active, previous = tool_state(settings, tool)
    installed = [
        {
            "version": entry.version,
            "path": str(Path(settings.data_path) / "runtimes" / tool / entry.version),
            "size_bytes": entry.size_bytes,
            "installed_at": entry.installed_at,
        }
        for entry in installed_versions(settings, tool)
    ]
    platform = catalog.platform_key()
    available = [
        {
            "version": release.version,
            "label": release.label,
            "size_bytes": catalog.release_size(release, platform),
            "notes": release.notes,
        }
        for release in catalog.available_releases(tool, platform)
    ]
    return {
        "id": tool,
        "label": spec.label,
        "description": spec.description,
        "notes": spec.notes,
        "current": current,
        "active_version": active,
        "previous_version": previous,
        "installed": installed,
        "available": available,
    }


def build_environment_status(
    settings: Settings,
    *,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    **check_kwargs: Any,
) -> dict[str, Any]:
    """Collect environment checks, tool state and model status.

    Args:
        settings: Application settings (data directory, font, binary overrides).
        runner: Injectable subprocess runner forwarded to checks and probes.
        env: Environment mapping used for tool resolution (defaults to os.environ).
        platform: Optional platform override forwarded to ``collect_checks``.
        **check_kwargs: Extra keyword arguments for ``collect_checks`` (tests).

    Returns:
        The ``EnvironmentStatus`` payload with ``ok``, ``required_ok``,
        ``checked_at``, ``platform``, ``checks``, ``tools`` and ``models``.

    Side effects:
        Executes version/list probes for resolved tools; does not modify state.
    """

    from vidtrans.cli import collect_checks

    report = collect_checks(
        settings, runner=runner, env=env, platform=platform, **check_kwargs
    )
    checks = report.get("checks", [])
    required_ok = not report.get("required_failures", []) and all(
        (not check.get("required", True)) or bool(check.get("ok")) for check in checks
    )
    ok = bool(required_ok and all(bool(check.get("ok")) for check in checks))
    return {
        "ok": ok,
        "required_ok": required_ok,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": catalog.platform_key(),
        "checks": checks,
        "tools": [
            _tool_status(tool, settings, runner=runner, env=env)
            for tool in catalog.TOOL_IDS
        ],
        "models": list_models(settings),
    }
