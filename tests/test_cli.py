"""CLI parser tests."""

from __future__ import annotations

import json

from vidtrans import cli
from vidtrans.cli import build_parser


def test_serve_flags() -> None:
    parser = build_parser()
    args = parser.parse_args(["serve", "--no-worker", "--port", "9000"])
    assert args.command == "serve"
    assert args.no_worker is True
    assert args.port == 9000


def test_worker_and_check_commands() -> None:
    parser = build_parser()
    assert parser.parse_args(["worker"]).command == "worker"
    assert parser.parse_args(["check"]).command == "check"
    assert parser.parse_args(["hash-password"]).command == "hash-password"


def test_check_command_prints_json(monkeypatch, capsys, settings) -> None:
    report = {"ok": True, "required_failures": [], "warnings": [], "checks": []}
    monkeypatch.setattr(cli, "load_settings", lambda **_overrides: settings)
    monkeypatch.setattr(cli, "collect_checks", lambda _settings: report)

    assert cli.main(["check"]) == 0
    assert json.loads(capsys.readouterr().out) == report


def test_hidden_ytdlp_command_forwards_args(monkeypatch, capsys) -> None:
    import yt_dlp

    parser = build_parser()
    args = parser.parse_args(["_ytdlp", "--no-color", "-J", "https://example.com"])
    assert args.command == "_ytdlp"
    assert args.args == ["--no-color", "-J", "https://example.com"]
    assert "_ytdlp" not in parser.format_help()

    calls: list[list[str]] = []

    def fake_main(argv: list[str]) -> None:
        calls.append(list(argv))
        raise SystemExit(0)

    monkeypatch.setattr(yt_dlp, "main", fake_main)
    assert cli.main(["_ytdlp", "--no-color", "-J", "https://example.com"]) == 0
    assert calls == [["--no-color", "-J", "https://example.com"]]


def test_hidden_ytdlp_command_maps_system_exit(monkeypatch, capsys) -> None:
    import yt_dlp

    def failing_main(_argv: list[str]) -> None:
        raise SystemExit("ERROR: unsupported")

    monkeypatch.setattr(yt_dlp, "main", failing_main)
    assert cli.main(["_ytdlp", "https://example.com"]) == 1
    assert "ERROR: unsupported" in capsys.readouterr().err


def test_hidden_ytdlp_runs_bundled_module(capsys) -> None:
    import yt_dlp

    assert cli.main(["_ytdlp", "--version"]) == 0
    assert yt_dlp.version.__version__ in capsys.readouterr().out
