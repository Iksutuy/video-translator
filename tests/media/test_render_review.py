"""Regression tests for render temp-output cleanup."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from vidtrans.domain.errors import RenderError, TaskCancelled
from vidtrans.infra.process import ProcessResult
from vidtrans.media.render import _run_render


class _PartialRunner:
    """Fake runner that leaves a partial temp output behind, then returns a result."""

    def __init__(self, result: ProcessResult, temp_output: Path) -> None:
        self.result = result
        self.temp_output = temp_output
        self.calls: list[list[str]] = []

    def run(self, args: list[str], **kwargs: Any) -> ProcessResult:
        self.calls.append(list(args))
        self.temp_output.write_bytes(b"partial-output")
        return self.result


def _runner(tmp_path: Path, result: ProcessResult) -> tuple[Path, Path, _PartialRunner]:
    temp_output = tmp_path / "output.part.mp4"
    output_path = tmp_path / "output.mp4"
    return temp_output, output_path, _PartialRunner(result, temp_output)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (ProcessResult(0, cancelled=True), TaskCancelled),
        (ProcessResult(1, stderr="ffmpeg failed"), RenderError),
    ],
)
def test_run_render_removes_partial_output_on_failure(
    tmp_path: Path, result: ProcessResult, expected: type[Exception]
) -> None:
    temp_output, output_path, runner = _runner(tmp_path, result)

    with pytest.raises(expected):
        _run_render(
            ["ffmpeg"],
            workdir=tmp_path,
            temp_output=temp_output,
            output_path=output_path,
            duration_ms=1000,
            runner=runner,
            is_cancelled=None,
            on_progress=None,
        )

    assert not temp_output.exists()
    assert not output_path.exists()


def test_run_render_replaces_temp_output_on_success(tmp_path: Path) -> None:
    temp_output, output_path, runner = _runner(tmp_path, ProcessResult(0))

    _run_render(
        ["ffmpeg"],
        workdir=tmp_path,
        temp_output=temp_output,
        output_path=output_path,
        duration_ms=1000,
        runner=runner,
        is_cancelled=None,
        on_progress=None,
    )

    assert not temp_output.exists()
    assert output_path.read_bytes() == b"partial-output"
