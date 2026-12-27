#!/usr/bin/env python3
"""Check release version consistency, tag format and release notes.

The script compares the version declared in every release manifest
(``pyproject.toml``, ``src/vidtrans/__init__.py``, ``web/package.json`` and
``desktop/package.json``).  With ``--tag`` it also validates the
``vMAJOR.MINOR.PATCH`` tag format, verifies that the tag matches the manifests
and that ``docs/releases/<tag>.md`` exists and is not empty.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATHS = (
    "pyproject.toml",
    "src/vidtrans/__init__.py",
    "web/package.json",
    "desktop/package.json",
)
SEMVER_TAG_PATTERN = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")


def parse_tag(tag: str) -> str | None:
    """Return ``MAJOR.MINOR.PATCH`` for a valid release tag, otherwise ``None``."""

    match = SEMVER_TAG_PATTERN.fullmatch(tag)
    if match is None:
        return None
    return ".".join(match.groups())


def _read_pyproject_version(path: Path) -> str:
    """Read ``[project].version`` from a pyproject file."""

    with path.open("rb") as handle:
        data = tomllib.load(handle)
    project = data.get("project")
    if not isinstance(project, dict):
        raise ValueError("missing [project] table")
    version = project.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("missing [project].version")
    return version.strip()


def _read_init_version(path: Path) -> str:
    """Read the literal ``__version__`` assignment from an ``__init__.py``."""

    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        if not any(isinstance(target, ast.Name) and target.id == "__version__" for target in targets):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            version = node.value.value.strip()
            if version:
                return version
            raise ValueError("__version__ is empty")
        raise ValueError("__version__ is not a string literal")
    raise ValueError("__version__ not found")


def _read_package_version(path: Path) -> str:
    """Read the ``version`` field from a package.json file."""

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("package.json must contain an object")
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("missing package.json version")
    return version.strip()


def _read_version(path: Path) -> str:
    """Dispatch to the manifest-specific version reader."""

    if path.name == "pyproject.toml":
        return _read_pyproject_version(path)
    if path.name == "__init__.py":
        return _read_init_version(path)
    return _read_package_version(path)


def collect_versions(root: Path) -> tuple[dict[str, str], list[str]]:
    """Return ``(manifest -> version, errors)`` for the four release manifests."""

    versions: dict[str, str] = {}
    errors: list[str] = []
    for relative in MANIFEST_PATHS:
        path = root / relative
        try:
            versions[relative] = _read_version(path)
        except FileNotFoundError:
            errors.append(f"{relative}: file not found")
        except (OSError, ValueError, SyntaxError) as exc:
            errors.append(f"{relative}: cannot read version ({exc})")
    return versions, errors


def validate(root: Path, tag: str | None = None) -> tuple[dict[str, str], list[str]]:
    """Validate manifests (and tag/release notes when a tag is given).

    Returns the versions that could be read plus a list of human-readable
    errors; an empty error list means the check passed.
    """

    versions, errors = collect_versions(root)
    expected: str | None = None
    distinct = set(versions.values())
    if len(distinct) > 1:
        details = ", ".join(f"{name}={value}" for name, value in versions.items())
        errors.append(f"manifest versions differ: {details}")
    elif versions:
        expected = next(iter(distinct))

    if tag is not None:
        tag_version = parse_tag(tag)
        if tag_version is None:
            errors.append(f"tag '{tag}' is not valid semver (expected vMAJOR.MINOR.PATCH)")
        else:
            if expected is not None and tag_version != expected:
                errors.append(f"tag '{tag}' does not match manifest version '{expected}'")
            notes_relative = Path("docs") / "releases" / f"{tag}.md"
            notes = root / notes_relative
            if not notes.is_file():
                errors.append(f"release notes missing: {notes_relative.as_posix()}")
            elif notes.stat().st_size == 0:
                errors.append(f"release notes empty: {notes_relative.as_posix()}")
    return versions, errors


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: print the manifest report and exit 0/1."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="release tag to validate, for example v0.2.0")
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="repository root (default: the checkout containing this script)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    versions, errors = validate(root, args.tag)
    print(f"Release version check ({root})")
    for relative in MANIFEST_PATHS:
        print(f"  {relative}: {versions.get(relative, 'MISSING')}")
    if args.tag is not None:
        print(f"  tag: {args.tag}")
        print(f"  release notes: docs/releases/{args.tag}.md")

    if errors:
        print("FAILED:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    if args.tag is not None:
        tag_version = parse_tag(args.tag)
        print(
            f"OK: tag {args.tag} matches manifest version {tag_version}; "
            "release notes present."
        )
    else:
        version = next(iter(versions.values()))
        print(f"OK: all manifests match version {version}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
