"""Persistent runtime tool state (``data/runtimes/state.json``).

The state file records, per managed tool, the active and previous version and
the installed version metadata.  Writes are atomic (temp file plus replace) so
readers never observe a partially written file.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATE_VERSION = 1
STATE_FILENAME = "state.json"
_SAFE_TOOL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


@dataclass(slots=True)
class InstalledVersion:
    """Metadata for one installed tool version."""

    version: str
    installed_at: str
    size_bytes: int


@dataclass(slots=True)
class ToolState:
    """Active/previous/installed versions for one tool."""

    active: str | None = None
    previous: str | None = None
    installed: dict[str, InstalledVersion] = field(default_factory=dict)


@dataclass(slots=True)
class RuntimeState:
    """Top-level runtime state keyed by tool id."""

    tools: dict[str, ToolState] = field(default_factory=dict)

    def for_tool(self, tool: str) -> ToolState:
        """Return the mutable state entry for ``tool``, creating it if needed."""

        return self.tools.setdefault(tool, ToolState())


def state_path(data_dir: Path) -> Path:
    """Return the path of the runtime state file for a data directory."""

    return Path(data_dir) / "runtimes" / STATE_FILENAME


def _safe_version(value: Any) -> str | None:
    """Return ``value`` when it is a safe version string, else ``None``."""

    if isinstance(value, str) and _SAFE_VERSION_RE.fullmatch(value):
        return value
    return None


def _parse_installed(raw: Any) -> dict[str, InstalledVersion]:
    """Parse the installed list; raise ``ValueError`` on malformed input."""

    if not isinstance(raw, list):
        raise ValueError("installed must be a list")
    installed: dict[str, InstalledVersion] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        version = _safe_version(entry.get("version"))
        if version is None:
            continue
        installed_at = entry.get("installed_at")
        if not isinstance(installed_at, str):
            installed_at = ""
        size_bytes = entry.get("size_bytes")
        if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes < 0:
            size_bytes = 0
        installed[version] = InstalledVersion(
            version=version, installed_at=installed_at, size_bytes=size_bytes
        )
    return installed


def _parse_tool_state(raw: Any) -> ToolState:
    """Parse one tool section; raise ``ValueError`` when malformed."""

    if not isinstance(raw, dict):
        raise ValueError("tool state must be an object")
    installed = _parse_installed(raw.get("installed", []))
    active = _safe_version(raw.get("active"))
    previous = _safe_version(raw.get("previous"))
    return ToolState(active=active, previous=previous, installed=installed)


def load_state(data_dir: Path) -> RuntimeState:
    """Load runtime state, returning an empty state when missing or corrupt."""

    path = state_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return RuntimeState()
    if not isinstance(raw, dict):
        return RuntimeState()
    tools_raw = raw.get("tools")
    if not isinstance(tools_raw, dict):
        return RuntimeState()
    state = RuntimeState()
    for tool, tool_raw in tools_raw.items():
        if not isinstance(tool, str) or not _SAFE_TOOL_RE.fullmatch(tool):
            continue
        try:
            state.tools[tool] = _parse_tool_state(tool_raw)
        except ValueError:
            continue
    return state


def _serialize(state: RuntimeState) -> dict[str, Any]:
    """Convert state into a JSON-serializable dictionary."""

    tools: dict[str, Any] = {}
    for tool, tool_state in state.tools.items():
        installed = [
            {
                "version": entry.version,
                "installed_at": entry.installed_at,
                "size_bytes": entry.size_bytes,
            }
            for entry in sorted(tool_state.installed.values(), key=lambda item: item.version)
        ]
        tools[tool] = {
            "active": tool_state.active,
            "previous": tool_state.previous,
            "installed": installed,
        }
    return {"version": STATE_VERSION, "tools": tools}


def save_state(data_dir: Path, state: RuntimeState) -> None:
    """Atomically persist runtime state to ``data/runtimes/state.json``."""

    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(_serialize(state), ensure_ascii=False, indent=2, sort_keys=True)
    temp_path = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temp_path.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            temp_path.unlink(missing_ok=True)
        raise
