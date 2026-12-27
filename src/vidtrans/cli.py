"""Command line entry point: serve, worker, check and password hashing."""

from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
from collections.abc import Sequence

from vidtrans import __version__
from vidtrans.config import Settings, load_settings


def _run_check(settings: Settings) -> int:
    """Minimal environment check; extended by Task 15."""

    results: list[dict[str, object]] = []
    ffmpeg = settings.ffmpeg_path
    ffprobe = settings.ffprobe_path
    results.append({"name": "ffmpeg", "ok": bool(ffmpeg), "value": ffmpeg})
    results.append({"name": "ffprobe", "ok": bool(ffprobe), "value": ffprobe})
    try:
        settings.ensure_dirs()
        probe = settings.data_path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        results.append({"name": "data_dir_writable", "ok": True, "value": str(settings.data_path)})
    except OSError as exc:
        results.append({"name": "data_dir_writable", "ok": False, "value": str(exc)})
    if ffmpeg:
        try:
            completed = subprocess.run(
                [ffmpeg, "-hide_banner", "-filters"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            has_ass = " ass " in completed.stdout or "\n ass " in completed.stdout
            results.append({"name": "libass", "ok": has_ass, "value": has_ass})
        except (OSError, subprocess.SubprocessError) as exc:
            results.append({"name": "libass", "ok": False, "value": str(exc)})
    print(json.dumps({"ok": all(item["ok"] for item in results), "checks": results}, indent=2))
    return 0 if all(item["ok"] for item in results) else 1


def _hash_password() -> int:
    """Print an Argon2id hash for VIDTRANS_AUTH_PASSWORD_HASH."""

    from argon2 import PasswordHasher

    password = getpass.getpass("New password: ")
    if not password:
        print("password must not be empty", file=sys.stderr)
        return 2
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("passwords do not match", file=sys.stderr)
        return 2
    print(PasswordHasher().hash(password))
    return 0


def _serve(args: argparse.Namespace) -> int:
    """Start the API (with embedded worker unless --no-worker)."""

    import uvicorn

    overrides: dict[str, object] = {}
    if args.host:
        overrides["host"] = args.host
    if args.port:
        overrides["port"] = args.port
    settings = load_settings(**overrides)
    from vidtrans.api.app import create_app

    app = create_app(settings)
    if not args.no_worker:
        # Task 11 wires WorkerLoop into the app lifecycle.
        from vidtrans.worker import maybe_start_embedded_worker

        maybe_start_embedded_worker(app, settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser (also imported by tests)."""

    parser = argparse.ArgumentParser(prog="vidtrans", description="Video Translator")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the web API")
    serve.add_argument("--host", help="bind address (default from settings)")
    serve.add_argument("--port", type=int, help="port (default from settings)")
    serve.add_argument("--no-worker", action="store_true", help="API only; run worker separately")
    serve.set_defaults(func=_serve)

    worker = sub.add_parser("worker", help="run the background worker")
    worker.set_defaults(func=lambda _args: _run_worker())

    check = sub.add_parser("check", help="check ffmpeg, data directory and libass")
    check.set_defaults(func=lambda _args: _run_check(load_settings()))

    hash_password = sub.add_parser("hash-password", help="generate an Argon2 password hash")
    hash_password.set_defaults(func=lambda _args: _hash_password())
    return parser


def _run_worker() -> int:
    """Run the standalone worker."""

    from vidtrans.worker import run_worker_forever

    settings = load_settings()
    run_worker_forever(settings)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""

    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
