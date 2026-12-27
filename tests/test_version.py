"""Release version consistency across Python, web and desktop manifests."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from vidtrans import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_release_version_is_aligned() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    web = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    desktop = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__
    assert web["version"] == __version__
    assert desktop["version"] == __version__
