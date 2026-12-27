"""Per-task artifact manifest used for resume decisions and API downloads."""

from __future__ import annotations

import json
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

        entry = self.stages.get(stage)
        if not entry:
            return False
        files = entry.get("files") or {}
        if not files:
            return False
        for name in files.values():
            path = self.workdir / str(name)
            if not path.exists() or path.stat().st_size <= 0:
                return False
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
