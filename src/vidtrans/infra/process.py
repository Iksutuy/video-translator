"""Cross-platform subprocess execution with line streaming, timeout and cancellation."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass(slots=True)
class ProcessResult:
    """Captured result of a completed process."""

    returncode: int
    stdout: str = ""
    stderr: str = ""
    cancelled: bool = False
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.cancelled and not self.timed_out


def terminate_process_tree(process: subprocess.Popen[str]) -> None:
    """Terminate a process and its children on Windows, macOS and Linux."""

    try:
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        for child in children:
            with suppress(psutil.NoSuchProcess):
                child.terminate()
        with suppress(psutil.NoSuchProcess):
            parent.terminate()
        _, alive = psutil.wait_procs([*children, parent], timeout=3)
        for item in alive:
            with suppress(psutil.NoSuchProcess):
                item.kill()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        with suppress(OSError):
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            process.kill()


class ProcessRunner:
    """Run external commands without a shell and with a cancellable wait loop."""

    def __init__(self, *, popen_factory: Callable[..., subprocess.Popen[str]] = subprocess.Popen) -> None:
        self._popen_factory = popen_factory

    def run(
        self,
        args: Sequence[str],
        *,
        timeout_s: float | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        on_stdout_line: Callable[[str], None] | None = None,
        capture_stdout: bool = False,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> ProcessResult:
        """Run a command and return its captured output.

        Progress callbacks are invoked from a reader thread; cancellation and
        timeout are polled by the calling thread and terminate the whole
        process tree, which is reliable on Windows as well as POSIX systems.
        """

        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        try:
            process = self._popen_factory(
                list(args),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                cwd=str(cwd) if cwd else None,
                env=merged_env,
            )
        except FileNotFoundError as exc:
            return ProcessResult(returncode=127, stderr=str(exc))
        except OSError as exc:
            return ProcessResult(returncode=126, stderr=str(exc))

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        callback_errors: list[BaseException] = []

        def read_stdout() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                clean = line.rstrip("\r\n")
                if capture_stdout:
                    stdout_lines.append(clean)
                if on_stdout_line is not None:
                    try:
                        on_stdout_line(clean)
                    except BaseException as exc:  # pragma: no cover - defensive
                        callback_errors.append(exc)
            process.stdout.close()

        def read_stderr() -> None:
            assert process.stderr is not None
            for line in process.stderr:
                if len(stderr_lines) < 2000:
                    stderr_lines.append(line.rstrip("\r\n"))
            process.stderr.close()

        stdout_thread = threading.Thread(target=read_stdout, name="stdout-reader", daemon=True)
        stderr_thread = threading.Thread(target=read_stderr, name="stderr-reader", daemon=True)
        stdout_thread.start()
        stderr_thread.start()

        started = time.monotonic()
        cancelled = False
        timed_out = False
        while process.poll() is None:
            if is_cancelled is not None and is_cancelled():
                cancelled = True
                terminate_process_tree(process)
                break
            if timeout_s is not None and (time.monotonic() - started) > timeout_s:
                timed_out = True
                terminate_process_tree(process)
                break
            time.sleep(0.05)

        if process.returncode is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                terminate_process_tree(process)

        stdout_thread.join(timeout=5)
        stderr_thread.join(timeout=5)

        if callback_errors and not cancelled and not timed_out:
            raise callback_errors[0]

        return ProcessResult(
            returncode=process.returncode if process.returncode is not None else -1,
            stdout="\n".join(stdout_lines),
            stderr="\n".join(stderr_lines),
            cancelled=cancelled,
            timed_out=timed_out,
        )


def python_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment forcing UTF-8 for Python child processes such as yt-dlp."""

    env = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    if extra:
        env.update(extra)
    return env
