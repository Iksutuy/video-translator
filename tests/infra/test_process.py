"""Cross-platform subprocess runner tests."""

from __future__ import annotations

import sys

from vidtrans.infra.process import ProcessRunner


def test_captures_stdout_and_lines() -> None:
    lines: list[str] = []
    result = ProcessRunner().run(
        [sys.executable, "-c", "print('one'); print('two')"],
        capture_stdout=True,
        on_stdout_line=lines.append,
        timeout_s=10,
    )
    assert result.ok
    assert lines == ["one", "two"]
    assert "one" in result.stdout


def test_timeout_kills_process() -> None:
    result = ProcessRunner().run(
        [sys.executable, "-c", "import time; time.sleep(5)"], timeout_s=0.2
    )
    assert result.timed_out
    assert not result.ok


def test_cancellation_kills_process() -> None:
    result = ProcessRunner().run(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        is_cancelled=lambda: True,
        timeout_s=10,
    )
    assert result.cancelled
