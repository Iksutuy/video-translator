"""Resolve yt-dlp, ffmpeg and ffprobe executables and probe them.

Resolution precedence (highest first):

1. Explicit override: ``VIDTRANS_YTDLP`` for yt-dlp; ``VIDTRANS_FFMPEG`` /
   ``VIDTRANS_FFMPEG_BIN`` and ``VIDTRANS_FFPROBE`` / ``VIDTRANS_FFPROBE_BIN``
   (or the matching :class:`vidtrans.config.Settings` fields) for ffmpeg tools.
2. Managed active version from ``data/runtimes/state.json``.
3. Bundled directory: ``VIDTRANS_BUNDLED_DIR`` (a directory containing the
   binaries directly or an ``ffmpeg/`` subdirectory).
4. ``PATH`` discovered via :func:`shutil.which`.
5. Development fallback: the ``yt_dlp`` Python module (hidden CLI
   ``vidtrans _ytdlp`` when frozen) and repository build resources for ffmpeg.

The module never imports :mod:`vidtrans.config` at import time so that
``Settings.ffmpeg_path`` can delegate here without circular imports.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from vidtrans.runtime import catalog
from vidtrans.runtime.state import RuntimeState, load_state

if TYPE_CHECKING:
    from vidtrans.config import Settings

Source = Literal["env", "managed", "bundled", "path", "dev", "missing"]
Runner = Callable[..., Any]

TOOL_NAMES = frozenset({"yt-dlp", "ffmpeg", "ffprobe"})
_STATE_TOOL = {"yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg", "ffprobe": "ffmpeg"}
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_PROBE_TIMEOUT_S = 15.0

# Cached frozen hidden-CLI executability verdicts keyed by
# (command, path, runner id); the runner reference is retained so a new
# injected runner can never reuse a stale id and receive another runner's
# cached verdict.  Production runs with ``runner=None`` and pays the spawn once.
_frozen_ytdlp_probe_cache: dict[
    tuple[tuple[str, ...], str | None, int],
    tuple[Runner | None, tuple[bool, str | None, str]],
] = {}
_frozen_ytdlp_probe_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class ResolvedTool:
    """A resolved tool candidate.

    Attributes:
        tool: Logical tool name (``yt-dlp``, ``ffmpeg`` or ``ffprobe``).
        source: Where the candidate came from.
        path: Executable path (or module/binary path for the dev fallback).
        command: Argv prefix used to execute the tool; empty when missing.
        ok: Whether a candidate was found (execution is probed separately).
        message: Human-readable reason when ``ok`` is false.
        version: Optional version populated by probe helpers.
    """

    tool: str
    source: Source
    path: str | None
    command: tuple[str, ...]
    ok: bool = True
    message: str = ""
    version: str | None = None


@dataclass(slots=True)
class ToolProbe:
    """Result of probing one resolved runtime tool during environment checks.

    Attributes:
        tool: Logical tool name (``yt-dlp``, ``ffmpeg`` or ``ffprobe``).
        ok: Whether the resolved candidate executed/probed successfully.
        version: Parsed version string on success (empty otherwise).
        message: Failure reason when ``ok`` is false.
        path: Resolved executable/module path.
        source: Resolution source enum (``env``, ``managed``, ``dev``, ...).
    """

    tool: str
    ok: bool
    version: str = ""
    message: str = ""
    path: str | None = None
    source: str = "missing"


@dataclass(slots=True)
class ProbeSnapshot:
    """Probe results shared between ``collect_checks`` and tool status."""

    tools: dict[str, ToolProbe] = field(default_factory=dict)
    probe_count: int = 0


def _repo_root() -> Path:
    """Return the repository root for source checkouts (dev fallback lookup)."""

    return Path(__file__).resolve().parents[3]


def _data_path(settings: Settings | None) -> Path:
    """Resolve the effective data directory from settings or the environment."""

    if settings is not None:
        return Path(settings.data_path)
    from vidtrans.config import load_settings

    return load_settings().data_path


def _component(tool: str) -> str:
    """Return the catalog/executable component name for a tool."""

    return "yt-dlp" if tool == "yt-dlp" else tool


def _platform() -> str:
    """Return the current normalized platform key."""

    return catalog.platform_key()


def _from_env(tool: str, env: Mapping[str, str], settings: Settings | None) -> ResolvedTool | None:
    """Return an explicit env/config override candidate, if configured."""

    value: str | None = None
    from_env = False
    if tool == "yt-dlp":
        value = env.get("VIDTRANS_YTDLP")
        from_env = bool(value)
    elif tool == "ffmpeg":
        configured = getattr(settings, "ffmpeg_bin", None) or getattr(settings, "ffmpeg", None)
        env_value = env.get("VIDTRANS_FFMPEG_BIN") or env.get("VIDTRANS_FFMPEG")
        from_env = bool(env_value)
        value = env_value or configured
    elif tool == "ffprobe":
        configured = getattr(settings, "ffprobe_bin", None) or getattr(settings, "ffprobe", None)
        env_value = env.get("VIDTRANS_FFPROBE_BIN") or env.get("VIDTRANS_FFPROBE")
        from_env = bool(env_value)
        value = env_value or configured
    if not value:
        return None
    # A stale/mistyped *environment* override must not hide a working managed or
    # bundled fallback; explicit Settings fields remain authoritative so the
    # check reports exactly what the user configured.
    if (
        from_env
        and not Path(value).expanduser().is_file()
        and shutil.which(value) is None
    ):
        return None
    return ResolvedTool(
        tool=tool,
        source="env",
        path=value,
        command=(value,),
        ok=True,
    )


def _from_managed(tool: str, data_path: Path, state: RuntimeState) -> ResolvedTool | None:
    """Return the active managed version candidate, if present on disk."""

    tool_state = state.tools.get(_STATE_TOOL[tool])
    active = tool_state.active if tool_state is not None else None
    if not active or not _SAFE_VERSION_RE.fullmatch(active):
        return None
    name = catalog.binary_name(_component(tool), _platform())
    path = data_path / "runtimes" / _STATE_TOOL[tool] / active / name
    if not path.is_file():
        return None
    return ResolvedTool(
        tool=tool,
        source="managed",
        path=str(path),
        command=(str(path),),
        ok=True,
    )


def _candidate_names(tool: str, platform: str) -> list[Path]:
    """Return relative candidates inside a bundle directory for a tool."""

    binary = catalog.binary_name(_component(tool), platform)
    names = [Path(binary)]
    names.append(Path("ffmpeg" if tool in {"ffmpeg", "ffprobe"} else "yt-dlp") / binary)
    return names


def _from_bundled(
    tool: str, env: Mapping[str, str], settings: Settings | None
) -> ResolvedTool | None:
    """Return the bundled-directory candidate when the binary exists."""

    raw = env.get("VIDTRANS_BUNDLED_DIR") or getattr(settings, "bundled_dir", None)
    if not raw:
        return None
    bundle = Path(raw).expanduser()
    platform = _platform()
    for relative in _candidate_names(tool, platform):
        candidate = bundle / relative
        if candidate.is_file():
            return ResolvedTool(
                tool=tool,
                source="bundled",
                path=str(candidate),
                command=(str(candidate),),
                ok=True,
            )
    return None


def _from_path(tool: str) -> ResolvedTool | None:
    """Return a PATH-discovered candidate when available."""

    binary = catalog.binary_name(_component(tool), _platform())
    found = shutil.which(binary)
    if not found:
        return None
    return ResolvedTool(
        tool=tool,
        source="path",
        path=found,
        command=(found,),
        ok=True,
    )


def _from_dev(tool: str) -> ResolvedTool:
    """Return the development fallback candidate (or a ``missing`` result)."""

    if tool == "yt-dlp":
        if getattr(sys, "frozen", False):
            return ResolvedTool(
                tool=tool,
                source="dev",
                path=sys.executable,
                command=(sys.executable, "_ytdlp"),
                ok=True,
            )
        try:
            spec = importlib.util.find_spec("yt_dlp")
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            return ResolvedTool(
                tool=tool,
                source="missing",
                path=None,
                command=(),
                ok=False,
                message="yt-dlp module not installed",
            )
        origin = getattr(spec, "origin", None)
        return ResolvedTool(
            tool=tool,
            source="dev",
            path=origin if isinstance(origin, str) and origin else sys.executable,
            command=(sys.executable, "-m", "yt_dlp"),
            ok=True,
        )

    binary = catalog.binary_name(_component(tool), _platform())
    candidate = _repo_root() / "desktop" / "build-resources" / "ffmpeg" / binary
    if candidate.is_file():
        return ResolvedTool(
            tool=tool,
            source="dev",
            path=str(candidate),
            command=(str(candidate),),
            ok=True,
        )
    return ResolvedTool(
        tool=tool,
        source="missing",
        path=None,
        command=(),
        ok=False,
        message=f"{tool} not found",
    )


def resolve_tool(
    tool: str,
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    state: RuntimeState | None = None,
) -> ResolvedTool:
    """Resolve one tool following the documented precedence.

    Args:
        tool: ``yt-dlp``, ``ffmpeg`` or ``ffprobe``.
        settings: Optional settings; loaded from the environment when omitted.
        env: Environment mapping overriding ``os.environ`` (mainly for tests).
        state: Preloaded runtime state; loaded from disk when omitted.

    Returns:
        The first matching :class:`ResolvedTool`, or a ``missing`` result.

    Raises:
        ValueError: If ``tool`` is not a supported tool name.
    """

    if tool not in TOOL_NAMES:
        raise ValueError(f"unsupported runtime tool: {tool}")
    mapping: Mapping[str, str] = os.environ if env is None else env
    data_path = _data_path(settings)
    if state is None:
        state = load_state(data_path)
    for candidate in (
        _from_env(tool, mapping, settings),
        _from_managed(tool, data_path, state),
        _from_bundled(tool, mapping, settings),
        _from_path(tool),
    ):
        if candidate is not None:
            return candidate
    return _from_dev(tool)


def resolve_ytdlp(
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    state: RuntimeState | None = None,
) -> ResolvedTool:
    """Resolve the yt-dlp runner (managed binary, module, or missing)."""

    return resolve_tool("yt-dlp", settings, env=env, state=state)


def resolve_ffmpeg(
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    state: RuntimeState | None = None,
) -> ResolvedTool:
    """Resolve the ffmpeg executable."""

    return resolve_tool("ffmpeg", settings, env=env, state=state)


def resolve_ffprobe(
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    state: RuntimeState | None = None,
) -> ResolvedTool:
    """Resolve the ffprobe executable."""

    return resolve_tool("ffprobe", settings, env=env, state=state)


def ytdlp_command(
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    state: RuntimeState | None = None,
) -> list[str]:
    """Return the argv prefix used to run yt-dlp.

    Uses the resolved standalone binary when available, otherwise the bundled
    hidden CLI (frozen builds) or ``python -m yt_dlp`` in source checkouts.
    """

    resolved = resolve_ytdlp(settings, env=env, state=state)
    if resolved.command:
        return list(resolved.command)
    if getattr(sys, "frozen", False):
        return [sys.executable, "_ytdlp"]
    return [sys.executable, "-m", "yt_dlp"]


def _run_probe(
    runner: Runner, args: list[str], *, timeout: float
) -> tuple[int | None, str, str]:
    """Run a probe command and return ``(returncode, stdout, stderr)``.

    Missing executables and timeouts are returned as ``returncode=None`` with
    a human-readable error in stdout so callers never raise.
    """

    try:
        completed = runner(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return None, f"not found: {args[0]}", ""
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc), ""
    return int(completed.returncode), completed.stdout or "", completed.stderr or ""


def parse_encoder_names(output: str) -> set[str]:
    """Extract encoder names from ``ffmpeg -encoders`` output."""

    names: set[str] = set()
    for line in output.splitlines():
        match = re.match(r"^\s*[A-Z.]{6}\s+(\S+)", line)
        if match:
            names.add(match.group(1))
    return names


def has_filter(output: str, name: str) -> bool:
    """Return whether ``ffmpeg -filters`` output lists a filter exactly."""

    pattern = re.compile(rf"^\s*[A-Z.]{{3}}\s+{re.escape(name)}\s")
    return any(pattern.match(line) for line in output.splitlines())


def parse_version(tool: str, output: str) -> str | None:
    """Extract a version string from version-probe output."""

    text = output.strip()
    if not text:
        return None
    if tool == "yt-dlp":
        for line in text.splitlines():
            if line.strip():
                return line.strip()
        return None
    match = re.search(r"\bversion\s+([^\s(]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    first = text.splitlines()[0].strip()
    return first or None


def probe_version(
    tool: str,
    command: Sequence[str],
    *,
    runner: Runner | None = None,
    timeout: float = _PROBE_TIMEOUT_S,
) -> tuple[bool, str | None, str]:
    """Execute ``--version`` (yt-dlp) or ``-version`` (ffmpeg/ffprobe).

    Args:
        tool: Tool name used to choose flags and parse output.
        command: Argv prefix of the executable/module to probe.
        runner: Injectable ``subprocess.run``-like callable.
        timeout: Seconds before the probe is treated as failed.

    Returns:
        ``(ok, version, message)``; ``version`` is ``None`` on failure.
    """

    args = list(command)
    if not args:
        return False, None, f"{tool} not found"
    flags = ["--version"] if tool == "yt-dlp" else ["-version"]
    code, stdout, stderr = _run_probe(
        runner or subprocess.run, [*args, *flags], timeout=timeout
    )
    if code is None:
        return False, None, stdout.strip() or stderr.strip() or f"{tool} not runnable"
    if code != 0:
        message = stderr.strip() or stdout.strip() or f"{tool} exited with {code}"
        return False, None, message
    version = parse_version(tool, stdout)
    if not version:
        return False, None, f"{tool} version output unavailable"
    return True, version, ""


def bundled_ytdlp_version() -> str | None:
    """Return the in-process ``yt-dlp`` distribution version, if available.

    The dev/frozen bundled module can report its version from package metadata
    without spawning a second Python process; ``None`` signals callers to fall
    back to the subprocess ``--version`` probe.
    """

    try:
        from importlib import metadata as importlib_metadata

        value = importlib_metadata.version("yt-dlp")
    except Exception:  # noqa: BLE001 - missing metadata/broken install -> fallback
        return None
    text = str(value).strip()
    return text or None


def reset_frozen_ytdlp_cache() -> None:
    """Clear cached frozen ``_ytdlp`` executability verdicts (tests)."""

    with _frozen_ytdlp_probe_lock:
        _frozen_ytdlp_probe_cache.clear()


def _probe_frozen_ytdlp_once(
    resolved: ResolvedTool, *, runner: Runner | None = None
) -> tuple[bool, str | None, str]:
    """Probe the frozen hidden ``_ytdlp`` CLI once per process/runner.

    The frozen bundle runs ``sys.executable _ytdlp --version`` to prove the
    bundled module and hidden CLI are executable; the verdict (success or
    failure) is cached so later preflights avoid the spawn.  Normalised
    metadata is not trusted until this executability check succeeds.
    """

    key = (resolved.command, resolved.path, id(runner))
    with _frozen_ytdlp_probe_lock:
        cached = _frozen_ytdlp_probe_cache.get(key)
        if cached is not None and cached[0] is runner:
            return cached[1]
    result = probe_version("yt-dlp", resolved.command, runner=runner)
    with _frozen_ytdlp_probe_lock:
        _frozen_ytdlp_probe_cache[key] = (runner, result)
    return result


def probe_ytdlp_version(
    resolved: ResolvedTool, *, runner: Runner | None = None
) -> tuple[bool, str | None, str]:
    """Probe a resolved yt-dlp candidate without unnecessary subprocesses.

    Args:
        resolved: Resolved yt-dlp candidate (managed/bundled binary, PATH or
            the in-process dev/frozen module).
        runner: Injectable subprocess runner used for binary/fallback probes.

    Returns:
        ``(ok, version, message)``.  The non-frozen dev module uses
        ``importlib.metadata`` (fast, no spawn; subprocess fallback when
        metadata is unavailable).  The frozen dev module verifies the hidden
        ``_ytdlp`` CLI with one real subprocess probe cached per process (so a
        broken runtime cannot pass on metadata alone; later probes are fast).
        Managed/PATH/bundled binaries always execute ``--version``.
    """

    if resolved.source == "dev":
        if getattr(sys, "frozen", False):
            ok, version, message = _probe_frozen_ytdlp_once(resolved, runner=runner)
            if ok and version:
                return True, version, ""
            return False, None, message or "yt-dlp failed"
        version = bundled_ytdlp_version()
        if version:
            return True, version, ""
    return probe_version("yt-dlp", resolved.command, runner=runner)


def _run_ffmpeg_flag_probe(
    command: Sequence[str], flag: str, *, runner: Runner | None
) -> tuple[bool, str, str]:
    """Run an ffmpeg listing probe and return ``(ok, stdout, message)``."""

    args = [*command, "-hide_banner", flag]
    code, stdout, stderr = _run_probe(runner or subprocess.run, args, timeout=_PROBE_TIMEOUT_S)
    if code is None:
        return False, "", stdout.strip() or stderr.strip() or "ffmpeg not runnable"
    if code != 0:
        return False, "", stderr.strip() or stdout.strip() or f"ffmpeg exited with {code}"
    return True, stdout, ""


def probe_filters(
    command: Sequence[str], *, runner: Runner | None = None
) -> tuple[bool, str]:
    """Check that ffmpeg exposes the libass-backed ``ass`` filter."""

    ok, stdout, message = _run_ffmpeg_flag_probe(command, "-filters", runner=runner)
    if not ok:
        return False, message
    if has_filter(stdout, "ass"):
        return True, ""
    return False, "ass filter not listed"


def probe_encoders(
    command: Sequence[str], *, runner: Runner | None = None
) -> tuple[set[str] | None, str]:
    """Return ffmpeg encoder names (or ``None`` plus an error message)."""

    ok, stdout, message = _run_ffmpeg_flag_probe(command, "-encoders", runner=runner)
    if not ok:
        return None, message
    return parse_encoder_names(stdout), ""


def validate_installation(
    tool: str,
    command: Sequence[str],
    *,
    runner: Runner | None = None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    """Validate that a tool installation is executable and functional.

    Args:
        tool: ``yt-dlp``, ``ffmpeg`` or ``ffprobe``.
        command: Argv prefix of the staged/installed binaries.
        runner: Injectable subprocess runner.
        timeout: Probe timeout in seconds.

    Returns:
        ``(ok, message)`` where ``message`` is empty on success.
    """

    if tool == "yt-dlp":
        ok, _version, message = probe_version("yt-dlp", command, runner=runner, timeout=timeout)
        return ok, message
    if tool == "ffprobe":
        ok, _version, message = probe_version("ffprobe", command, runner=runner, timeout=timeout)
        return ok, message
    if tool == "ffmpeg":
        ok, message = probe_filters(command, runner=runner)
        if not ok:
            return False, message
        encoders, error = probe_encoders(command, runner=runner)
        if encoders is None:
            return False, error
        if "libx264" not in encoders:
            return False, "libx264 encoder not listed"
        return True, ""
    raise ValueError(f"unsupported runtime tool: {tool}")
