"""CLI parser tests."""

from __future__ import annotations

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
