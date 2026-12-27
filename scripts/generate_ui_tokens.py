#!/usr/bin/env python3
"""Generate ``web/src/styles/tokens.css`` from the frozen UI token source.

The single source of truth is ``docs/ui-tokens.json``.  This script turns the
colour roles, pop brand colours, effects, shape and typography tokens into CSS
custom properties.  The output is committed and the frontend test-suite checks
that it stays in sync with the JSON (``--check``).

Generated CSS layout:

* ``:root`` – light theme (``color-scheme: light``), pop brand colours, shape
  and typography tokens.
* ``@media (prefers-color-scheme: dark)`` – fallback that only matches while no
  explicit ``data-theme`` attribute is set on the root element.
* ``[data-theme="light"]`` / ``[data-theme="dark"]`` – explicit overrides that
  always win over the system media query.
* Dark/light effect tokens live in each theme scope, so ink lines, hard
  shadows and halftone dots switch together with the colour roles.

Usage::

    python3 scripts/generate_ui_tokens.py            # write tokens.css
    python3 scripts/generate_ui_tokens.py --check    # verify tokens.css is in sync
    python3 scripts/generate_ui_tokens.py --stdout   # print CSS, do not write

Exit codes: ``0`` success / in sync, ``1`` out of sync with ``--check``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOKENS = REPO_ROOT / "docs" / "ui-tokens.json"
DEFAULT_OUTPUT = REPO_ROOT / "web" / "src" / "styles" / "tokens.css"
COLOR_PREFIX = "--md-sys-color-"

HEADER = """\
/* AUTO-GENERATED FILE - DO NOT EDIT BY HAND.
 * Source of truth: docs/ui-tokens.json
 * Regenerate with: python3 scripts/generate_ui_tokens.py
 * Verified by: web/tests/tokens.test.ts (sync + WCAG contrast checks)
 */"""


def load_tokens(path: Path) -> dict[str, Any]:
    """Read and minimally validate the token JSON source.

    Args:
        path: Location of ``ui-tokens.json``.

    Returns:
        The parsed JSON document.

    Raises:
        ValueError: If a required top-level section is missing.
    """

    data = json.loads(path.read_text(encoding="utf-8"))
    required = ("light", "dark", "pop", "custom-semantic", "effects", "shape", "typography")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"ui-tokens.json is missing sections: {', '.join(missing)}")
    return data


def _color_lines(theme_tokens: dict[str, str], semantic: dict[str, str]) -> list[str]:
    """Render M3 colour role declarations plus custom semantic colours."""

    lines = [f"  {COLOR_PREFIX}{key}: {value};" for key, value in theme_tokens.items()]
    lines.extend(f"  {COLOR_PREFIX}{key}: {value};" for key, value in semantic.items())
    return lines


def _effect_lines(effects: dict[str, str]) -> list[str]:
    """Render pop effect declarations (ink line, hard shadow, halftone dots)."""

    return [f"  --{key}: {value};" for key, value in effects.items()]


def _theme_declarations(theme: str, tokens: dict[str, Any]) -> list[str]:
    """Render the colour-scheme flag, colour roles and effects for a theme."""

    lines = [f"  color-scheme: {theme};"]
    lines.append("  /* Material 3 color roles */")
    lines.extend(_color_lines(tokens[theme], tokens["custom-semantic"][theme]))
    lines.append("  /* Pop effects */")
    lines.extend(_effect_lines(tokens["effects"][theme]))
    return lines


def render_css(tokens: dict[str, Any]) -> str:
    """Build the complete ``tokens.css`` text from the parsed token JSON.

    Args:
        tokens: Parsed ``docs/ui-tokens.json`` document.

    Returns:
        Deterministic UTF-8 CSS text ending with a newline.
    """

    lines: list[str] = [HEADER, "", ":root {"]
    lines.append("  color-scheme: light;")
    lines.append("  /* Material 3 color roles (light) */")
    lines.extend(_color_lines(tokens["light"], tokens["custom-semantic"]["light"]))
    lines.append("  /* Pop brand colors (theme independent) */")
    lines.extend(f"  --{key}: {value};" for key, value in tokens["pop"].items())
    lines.append("  /* Pop effects (light) */")
    lines.extend(_effect_lines(tokens["effects"]["light"]))
    lines.append("  /* Shape */")
    lines.extend(f"  --{key}: {value};" for key, value in tokens["shape"].items())
    lines.append("  /* Typography */")
    lines.extend(f"  --{key}: {value};" for key, value in tokens["typography"].items())
    lines.extend(["}", ""])

    lines.append("@media (prefers-color-scheme: dark) {")
    lines.append("  /* System dark fallback: only while no explicit data-theme is set. */")
    lines.append("  :root:not([data-theme]) {")
    lines.extend(f"  {line}" for line in _theme_declarations("dark", tokens))
    lines.extend(["  }", "}", ""])

    lines.append('[data-theme="light"] {')
    lines.extend(_theme_declarations("light", tokens))
    lines.extend(["}", ""])

    lines.append('[data-theme="dark"] {')
    lines.extend(_theme_declarations("dark", tokens))
    lines.extend(["}", ""])

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Run the CLI.

    Args:
        argv: Optional argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code (``0`` on success, ``1`` when ``--check`` detects drift).
    """

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--tokens", type=Path, default=DEFAULT_TOKENS, help="path to ui-tokens.json"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="path to tokens.css")
    parser.add_argument(
        "--check", action="store_true", help="verify the output file matches the JSON"
    )
    parser.add_argument(
        "--stdout", action="store_true", help="print generated CSS instead of writing"
    )
    args = parser.parse_args(argv)

    tokens = load_tokens(args.tokens)
    css = render_css(tokens)

    if args.stdout:
        sys.stdout.write(css)
        return 0

    output: Path = args.output
    if args.check:
        if not output.is_file():
            print(f"tokens.css is missing: {output}", file=sys.stderr)
            return 1
        current = output.read_text(encoding="utf-8")
        if current != css:
            print(
                f"{output} is out of sync with {args.tokens}. "
                "Run: python3 scripts/generate_ui_tokens.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {output} is in sync with {args.tokens}")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(css, encoding="utf-8", newline="\n")
    print(f"Wrote {output} ({len(css)} bytes) from {args.tokens}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
