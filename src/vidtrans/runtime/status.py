"""Build the environment status / startup preflight payload.

The payload is shared by ``GET /api/v1/environment`` and the public
``GET /api/v1/environment/preflight`` endpoint.  Checks are collected by
:func:`vidtrans.cli.collect_checks` (the same source as ``vidtrans check``) and
combined with managed tool and local model state.

:func:`get_environment_status` wraps :func:`build_environment_status` with a
bounded in-process TTL cache and single-flight lock so repeated startup/UI
requests do not re-run the probes; ``force=True`` (``?refresh=1`` /
``?force=1``) bypasses the cache.  Mutations must call
:func:`invalidate_status_cache` so stale payloads are dropped and any build
already in flight cannot write its result back.
"""

from __future__ import annotations

import copy
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidtrans.runtime import catalog
from vidtrans.runtime.installer import installed_versions, tool_state
from vidtrans.runtime.models import list_models
from vidtrans.runtime.resolver import (
    ProbeSnapshot,
    ResolvedTool,
    ToolProbe,
    probe_version,
    probe_ytdlp_version,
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

# Bounded in-process status cache (seconds / entry count).
STATUS_CACHE_TTL_S = 30.0
STATUS_CACHE_MAX_ENTRIES = 8
_CLOCK = time.monotonic
# Environment variables that alter tool resolution or font discovery.
_CACHE_ENV_KEYS = (
    "VIDTRANS_FFMPEG",
    "VIDTRANS_FFMPEG_BIN",
    "VIDTRANS_FFPROBE",
    "VIDTRANS_FFPROBE_BIN",
    "VIDTRANS_YTDLP",
    "VIDTRANS_BUNDLED_DIR",
    "PATH",
    "WINDIR",
    "LOCALAPPDATA",
)


@dataclass(slots=True)
class _CacheEntry:
    """One cached environment status payload with its absolute expiry."""

    payload: dict[str, Any]
    expires_at: float


@dataclass(slots=True)
class _Flight:
    """Single-flight coordination state for one in-progress status build."""

    event: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: BaseException | None = None


_cache: OrderedDict[str, _CacheEntry] = OrderedDict()
_cache_lock = threading.Lock()
_inflight: dict[tuple[str, int], _Flight] = {}
_generation = 0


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
    if tool == "yt-dlp":
        ok, version, message = probe_ytdlp_version(resolved, runner=runner)
    else:
        ok, version, message = probe_version(tool, resolved.command, runner=runner)
    return {
        "version": (version or "") if ok else "",
        "path": resolved.path,
        "source": resolved.source,
        "ok": ok,
        "message": "" if ok else (message or f"{tool} not runnable"),
    }


def _current_from_probe(tool: str, probe: ToolProbe) -> dict[str, Any]:
    """Convert a shared :class:`ToolProbe` snapshot into the ``current`` object."""

    return {
        "version": probe.version if probe.ok else "",
        "path": probe.path,
        "source": probe.source,
        "ok": probe.ok,
        "message": "" if probe.ok else (probe.message or f"{tool} not runnable"),
    }


def _ytdlp_current(
    settings: Settings,
    *,
    runner: Runner | None,
    env: Mapping[str, str] | None,
    probes: ProbeSnapshot | None,
) -> dict[str, Any]:
    """Return the yt-dlp ``current`` object, reusing shared probe results."""

    probe = probes.tools.get("yt-dlp") if probes is not None else None
    if probe is not None:
        return _current_from_probe("yt-dlp", probe)
    return _current_tool(
        "yt-dlp", resolve_ytdlp(settings, env=env), runner=runner
    )


def _ffmpeg_current(
    settings: Settings,
    *,
    runner: Runner | None,
    env: Mapping[str, str] | None,
    probes: ProbeSnapshot | None = None,
) -> dict[str, Any]:
    """Return the ffmpeg+ffprobe ``current`` object, reusing shared probes.

    When ``probes`` holds a snapshot from ``collect_checks`` no process is
    spawned again; the tool entry is assembled from the already-probed ffmpeg
    and ffprobe results.  Without a snapshot the binaries are resolved and
    probed directly (kept for callers that mock ``collect_checks``).
    """

    if probes is not None and "ffmpeg" in probes.tools:
        ffmpeg_probe = probes.tools["ffmpeg"]
        current = _current_from_probe("ffmpeg", ffmpeg_probe)
        if not current["ok"]:
            return current
        ffprobe_probe = probes.tools.get("ffprobe")
        if ffprobe_probe is None:
            return current
        if not ffprobe_probe.ok:
            current["ok"] = False
            current["message"] = (
                f"ffprobe: {ffprobe_probe.message or 'not runnable'}"
            )
        return current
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
    probes: ProbeSnapshot | None = None,
) -> dict[str, Any]:
    """Build one tool entry for the environment payload."""

    spec = catalog.get_tool_spec(tool) or _MISSING_SPEC
    if tool == "yt-dlp":
        current = _ytdlp_current(settings, runner=runner, env=env, probes=probes)
    else:
        current = _ffmpeg_current(
            settings, runner=runner, env=env, probes=probes
        )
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


def _log_preflight_timing(
    *, duration_ms: float, probe_count: int, ok: bool, checks: int
) -> None:
    """Emit one best-effort structured preflight timing event (no paths/keys)."""

    try:
        from vidtrans.logging import log_event

        log_event(
            "environment.preflight",
            duration_ms=duration_ms,
            probe_count=probe_count,
            ok=ok,
            checks=checks,
        )
    except Exception:  # noqa: BLE001 - instrumentation must never break status
        return


def build_environment_status(
    settings: Settings,
    *,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    **check_kwargs: Any,
) -> dict[str, Any]:
    """Collect environment checks, tool state and model status (fresh probe).

    Args:
        settings: Application settings (data directory, font, binary overrides).
        runner: Injectable subprocess runner forwarded to checks and probes.
        env: Environment mapping used for tool resolution (defaults to os.environ).
        platform: Optional platform override forwarded to ``collect_checks``.
        **check_kwargs: Extra keyword arguments for ``collect_checks`` (tests).

    Returns:
        The ``EnvironmentStatus`` payload with ``ok``, ``required_ok``,
        ``checked_at``, ``platform``, ``checks``, ``tools`` and ``models``.
        Non-applicable checks (``applicable=False``) keep their capability
        ``ok`` value but are excluded from ``ok`` aggregation.

    Side effects:
        Executes version/list probes for resolved tools; does not modify state.
        Emits an ``environment.preflight`` timing event (best effort).
    """

    from vidtrans.cli import collect_checks

    started = time.perf_counter()
    snapshot = ProbeSnapshot()
    report = collect_checks(
        settings,
        runner=runner,
        env=env,
        platform=platform,
        probe_snapshot=snapshot,
        **check_kwargs,
    )
    checks = report.get("checks", [])
    required_ok = not report.get("required_failures", []) and all(
        (not check.get("required", True))
        or (not check.get("applicable", True))
        or bool(check.get("ok"))
        for check in checks
    )
    ok = bool(
        required_ok
        and all(
            bool(check.get("ok")) or not check.get("applicable", True)
            for check in checks
        )
    )
    payload = {
        "ok": ok,
        "required_ok": required_ok,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": catalog.platform_key(),
        "checks": checks,
        "tools": [
            _tool_status(tool, settings, runner=runner, env=env, probes=snapshot)
            for tool in catalog.TOOL_IDS
        ],
        "models": list_models(settings),
    }
    _log_preflight_timing(
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        probe_count=snapshot.probe_count,
        ok=ok,
        checks=len(checks),
    )
    return payload


def _cache_key(
    settings: Settings, *, env: Mapping[str, str] | None, platform: str | None
) -> str:
    """Build the cache key from data path, platform and relevant env/settings."""

    mapping = os.environ if env is None else env
    relevant_env = tuple((name, mapping.get(name, "")) for name in _CACHE_ENV_KEYS)
    parts = (
        str(Path(settings.data_path)),
        str(platform or ""),
        catalog.platform_key(),
        relevant_env,
        getattr(settings, "ffmpeg_bin", None),
        getattr(settings, "ffprobe_bin", None),
        getattr(settings, "ffmpeg", None),
        getattr(settings, "ffprobe", None),
        getattr(settings, "bundled_dir", None),
        getattr(settings, "ass_font", None),
    )
    return repr(parts)


def get_environment_status(
    settings: Settings,
    *,
    force: bool = False,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    **check_kwargs: Any,
) -> dict[str, Any]:
    """Return the environment status through a bounded TTL cache.

    Args:
        settings: Application settings; the data path is part of the key.
        force: Bypass a cached payload and force a fresh probe.
        runner: Injectable subprocess runner (forwarded to the fresh build).
        env: Environment mapping (relevant vars are part of the key).
        platform: Optional platform override (part of the key).
        **check_kwargs: Extra keyword arguments for ``build_environment_status``.

    Returns:
        A deep copy of the cached/fresh ``EnvironmentStatus`` payload.  Callers
        can mutate it freely; cached data is never shared by reference.

    Side effects:
        Populates the module-level cache on successful builds.  Exceptions are
        never cached.  Concurrent callers for the same key share one build.

    Raises:
        Exception: Whatever the fresh build raises (propagated to waiters too).
    """

    key = _cache_key(settings, env=env, platform=platform)
    while True:
        with _cache_lock:
            generation = _generation
            if not force:
                entry = _cache.get(key)
                if entry is not None:
                    if entry.expires_at > _CLOCK():
                        _cache.move_to_end(key)
                        return copy.deepcopy(entry.payload)
                    _cache.pop(key, None)
            flight_key = (key, generation)
            existing = _inflight.get(flight_key)
            if existing is None:
                flight = _Flight()
                _inflight[flight_key] = flight
                break
            flight = existing
        # Waiter: share the in-flight build once it completes.
        flight.event.wait()
        if flight.error is not None:
            raise flight.error
        assert flight.result is not None
        return copy.deepcopy(flight.result)

    try:
        result = build_environment_status(
            settings,
            runner=runner,
            env=env,
            platform=platform,
            **check_kwargs,
        )
    except BaseException as exc:
        with _cache_lock:
            _inflight.pop(flight_key, None)
        flight.error = exc
        flight.event.set()
        raise
    with _cache_lock:
        _inflight.pop(flight_key, None)
        if _generation == generation:
            _cache[key] = _CacheEntry(
                payload=copy.deepcopy(result),
                expires_at=_CLOCK() + STATUS_CACHE_TTL_S,
            )
            _cache.move_to_end(key)
            while len(_cache) > STATUS_CACHE_MAX_ENTRIES:
                _cache.popitem(last=False)
    flight.result = result
    flight.event.set()
    return copy.deepcopy(result)


def invalidate_status_cache() -> int:
    """Drop cached status payloads and advance the generation counter.

    In-flight builds that started before this call see a stale generation and
    will not write their payload back into the cache.  Returns the new
    generation number.
    """

    global _generation
    with _cache_lock:
        _generation += 1
        _cache.clear()
        return _generation


def clear_status_cache() -> None:
    """Clear the status cache and generation (test/helper alias)."""

    invalidate_status_cache()


def status_cache_info() -> dict[str, Any]:
    """Return a small snapshot of cache state for tests and diagnostics."""

    with _cache_lock:
        return {
            "entries": len(_cache),
            "generation": _generation,
            "in_flight": len(_inflight),
            "ttl_s": STATUS_CACHE_TTL_S,
            "max_entries": STATUS_CACHE_MAX_ENTRIES,
        }
