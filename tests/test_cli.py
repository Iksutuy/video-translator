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
