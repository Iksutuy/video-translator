"""Shared fake providers and process runners for tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vidtrans.infra.process import ProcessResult


class FakeRunner:
    """A ProcessRunner-compatible fake that can stream stdout lines."""

    def __init__(self, result: ProcessResult, *, before_return: Any | None = None) -> None:
        self.result = result
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.before_return = before_return

    def run(self, args: list[str], **kwargs: Any) -> ProcessResult:
        self.calls.append((list(args), kwargs))
        callback = kwargs.get("on_stdout_line")
        if callback and self.result.stdout:
            for line in self.result.stdout.splitlines():
                callback(line)
        if self.before_return:
            self.before_return(Path(args))
        return self.result


def text_file(directory: Path, name: str, content: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def video_file(directory: Path, name: str = "video.mkv", size: int = 128) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"0" * size)
    return path
