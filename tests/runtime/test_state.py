"""Runtime state persistence tests."""

from __future__ import annotations

import json
from pathlib import Path

from vidtrans.runtime.state import (
    InstalledVersion,
    RuntimeState,
    ToolState,
    load_state,
    save_state,
    state_path,
)


def test_state_path_and_missing_file(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    assert state_path(data_dir) == data_dir / "runtimes" / "state.json"
    state = load_state(data_dir)
    assert state.tools == {}


def test_state_round_trip(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    state = RuntimeState()
    tool = state.for_tool("yt-dlp")
    tool.active = "2026.12.12"
    tool.previous = "2026.11.11"
    tool.installed["2026.12.12"] = InstalledVersion(
        version="2026.12.12",
        installed_at="2026-12-28T00:00:00+00:00",
        size_bytes=1234,
    )
    save_state(data_dir, state)

    path = state_path(data_dir)
    assert path.is_file()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["tools"]["yt-dlp"]["active"] == "2026.12.12"
    assert raw["tools"]["yt-dlp"]["installed"][0]["version"] == "2026.12.12"
    assert sorted(p.name for p in path.parent.iterdir()) == ["state.json"]

    loaded = load_state(data_dir)
    restored = loaded.for_tool("yt-dlp")
    assert restored.active == "2026.12.12"
    assert restored.previous == "2026.11.11"
    assert restored.installed["2026.12.12"].installed_at == "2026-12-28T00:00:00+00:00"
    assert restored.installed["2026.12.12"].size_bytes == 1234


def test_unknown_tool_state_defaults_to_empty(tmp_path: Path) -> None:
    state = RuntimeState()
    tool = state.for_tool("ffmpeg")
    assert isinstance(tool, ToolState)
    assert tool.active is None
    assert tool.previous is None
    assert tool.installed == {}


def test_corrupt_state_file_falls_back_to_empty(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    path = state_path(data_dir)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    state = load_state(data_dir)
    assert state.tools == {}

    path.write_text('{"tools": {"yt-dlp": {"installed": "bad"}}}', encoding="utf-8")
    assert load_state(data_dir).tools == {}


def test_save_state_is_atomic_and_replaces_existing(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    state = RuntimeState()
    state.for_tool("yt-dlp").active = "1"
    save_state(data_dir, state)
    state.for_tool("yt-dlp").active = "2"
    save_state(data_dir, state)
    loaded = load_state(data_dir)
    assert loaded.for_tool("yt-dlp").active == "2"
    assert sorted(p.name for p in state_path(data_dir).parent.iterdir()) == ["state.json"]
