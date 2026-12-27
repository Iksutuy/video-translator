"""Per-task artifact manifest used for resume decisions and API downloads."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class ArtifactManifest:
    """A small JSON manifest stored in the task work directory."""

    workdir: Path
    stages: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def path(self) -> Path:
        return self.workdir / "artifacts.json"

    @classmethod
    def load(cls, workdir: Path) -> ArtifactManifest:
        """Load an existing manifest or create an empty one."""

        path = workdir / "artifacts.json"
        stages: dict[str, dict[str, Any]] = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("stages"), dict):
                    stages = data["stages"]
            except (OSError, json.JSONDecodeError):
                stages = {}
        return cls(workdir=workdir, stages=stages)

    def record(self, stage: str, files: dict[str, str], meta: dict[str, Any] | None = None) -> None:
        """Record one completed stage and persist immediately."""

        self.stages[stage] = {"files": dict(files), "meta": dict(meta or {})}
        self.save()

    def save(self) -> None:
        """Write the manifest atomically."""

        self.workdir.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".json.part")
        temp.write_text(
            json.dumps({"stages": self.stages}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.path)

    def files(self, stage: str) -> dict[str, str]:
        """Return the recorded files for a stage."""

        return dict(self.stages.get(stage, {}).get("files", {}))

    def meta(self, stage: str) -> dict[str, Any]:
        return dict(self.stages.get(stage, {}).get("meta", {}))

    def path_of(self, stage: str, kind: str) -> Path | None:
        name = self.files(stage).get(kind)
        return self.workdir / name if name else None

    def is_complete(self, stage: str) -> bool:
        """Return whether a stage is recorded and all files are non-empty."""

        files = self._present_files(stage)
        return files is not None

    def validate(
        self,
        stage: str,
        *,
        media_probe: Callable[[Path], Any] | None = None,
    ) -> bool:
        """Return whether a stage is complete and its artifacts are usable.

        Besides existence and non-empty size, media files are checked through
        ``media_probe`` (ffprobe in production), subtitle files through the
        shared parsers, and JSON files through ``json.loads``. ``media_probe``
        must expose ``has_video``/``has_audio`` and ``duration_ms``.
        """

        files = self._present_files(stage)
        if files is None:
            return False
        return all(
            self._validate_file(str(kind), path, media_probe)
            for kind, path in files.items()
        )

    def _present_files(self, stage: str) -> dict[str, Path] | None:
        """Return existing non-empty stage files keyed by artifact kind."""

        entry = self.stages.get(stage)
        if not entry:
            return None
        files = entry.get("files") or {}
        if not files:
            return None
        present: dict[str, Path] = {}
        for kind, name in files.items():
            path = self.workdir / str(name)
            try:
                if not path.is_file() or path.stat().st_size <= 0:
                    return None
            except OSError:
                return None
            present[str(kind)] = path
        return present

    @staticmethod
    def _validate_file(
        kind: str,
        path: Path,
        media_probe: Callable[[Path], Any] | None,
    ) -> bool:
        """Validate one artifact according to its kind and extension."""

        suffix = path.suffix.lower()
        if kind in {"video", "output"}:
            if media_probe is None:
                return False
            try:
                info = media_probe(path)
            except Exception:  # noqa: BLE001 - unreadable media is incomplete
                return False
            return bool(info.has_video and info.duration_ms > 0)
        if kind == "dub":
            if media_probe is None:
                return False
            try:
                info = media_probe(path)
            except Exception:  # noqa: BLE001 - unreadable media is incomplete
                return False
            return bool(info.has_audio and info.duration_ms > 0)
        if kind in {"caption", "srt", "vtt"} or suffix in {".srt", ".vtt"}:
            from vidtrans.subtitles.cues import parse_srt, parse_vtt

            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                cues = parse_vtt(text) if suffix == ".vtt" else parse_srt(text)
            except Exception:  # noqa: BLE001 - malformed subtitles are incomplete
                return False
            return bool(cues)
        if suffix == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            return isinstance(data, (dict, list))
        if suffix == ".ass":
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            return "[script info]" in text[:2000].lower()
        return True

    def all_files(self) -> list[str]:
        """List unique relative artifact names for API download whitelists."""

        names: list[str] = []
        for entry in self.stages.values():
            for name in (entry.get("files") or {}).values():
                if name not in names:
                    names.append(str(name))
        return names

    def as_dict(self) -> dict[str, Any]:
        return {"stages": self.stages}
