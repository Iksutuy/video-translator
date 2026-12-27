"""Frozen-backend entry point used by PyInstaller and the Electron sidecar."""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import time
from contextlib import suppress


def _terminate_children() -> None:
    """Stop child processes (ffmpeg, yt-dlp) before the sidecar hard-exits."""

    import psutil

    try:
        children = psutil.Process().children(recursive=True)
    except psutil.Error:
        return
    for child in children:
        with suppress(psutil.Error):
            child.terminate()
    _, alive = psutil.wait_procs(children, timeout=1)
    for child in alive:
        with suppress(psutil.Error):
            child.kill()


def _watch_parent(pid: int) -> None:
    """Exit if the Electron shell that spawned us disappears."""

    import psutil

    while True:
        if not psutil.pid_exists(pid):
            _terminate_children()
            os._exit(0)
        time.sleep(2)


def main() -> int:
    """Run the normal CLI inside the frozen executable."""

    multiprocessing.freeze_support()
    parent_pid = os.environ.get("VIDTRANS_DESKTOP_PARENT_PID", "").strip()
    if parent_pid.isdigit():
        threading.Thread(target=_watch_parent, args=(int(parent_pid),), daemon=True).start()
    from vidtrans.cli import main as cli_main

    return int(cli_main())


if __name__ == "__main__":
    sys.exit(main())
