"""Offline tests for the release version, checksum and desktop bundle gates."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"vidtrans_release_scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, content: str, *, executable: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if executable and os.name != "nt":
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _repo(
    tmp_path: Path,
    *,
    versions: dict[str, str] | None = None,
    notes: str | None = "# Video Translator 0.2.0\n",
) -> Path:
    versions = dict(versions or {})
    defaults = {
        "pyproject.toml": "0.2.0",
        "src/vidtrans/__init__.py": "0.2.0",
        "web/package.json": "0.2.0",
        "desktop/package.json": "0.2.0",
    }
    for key, value in defaults.items():
        versions.setdefault(key, value)
    root = tmp_path / "repo"
    _write(
        root / "pyproject.toml",
        '[project]\nname = "vidtrans"\nversion = "' + versions["pyproject.toml"] + '"\n',
    )
    _write(
        root / "src/vidtrans/__init__.py",
        '"""Video Translator core package."""\n'
        f'__version__ = "{versions["src/vidtrans/__init__.py"]}"\n',
    )
    _write(
        root / "web/package.json",
        json.dumps({"name": "vidtrans-web", "version": versions["web/package.json"]}),
    )
    _write(
        root / "desktop/package.json",
        json.dumps({"name": "desktop", "version": versions["desktop/package.json"]}),
    )
    if notes is not None:
        _write(root / "docs/releases/v0.2.0.md", notes)
    return root


# ---------------------------------------------------------------------------
# check_release_version.py
# ---------------------------------------------------------------------------


def test_parse_tag_is_strict_semver() -> None:
    module = _load("check_release_version")
    assert module.parse_tag("v0.2.0") == "0.2.0"
    assert module.parse_tag("v1.20.300") == "1.20.300"
    assert module.parse_tag("v0.2") is None
    assert module.parse_tag("0.2.0") is None
    assert module.parse_tag("v01.2.3") is None


def test_version_manifests_consistent_without_tag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path)

    assert module.main(["--root", str(root)]) == 0
    captured = capsys.readouterr()
    assert "all manifests match version 0.2.0" in captured.out
    assert captured.err == ""


def test_version_tag_matches_and_release_notes_exist(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path)

    assert module.main(["--root", str(root), "--tag", "v0.2.0"]) == 0
    captured = capsys.readouterr()
    assert "matches manifest version 0.2.0" in captured.out
    assert "release notes present" in captured.out


def test_version_tag_mismatch_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path)

    assert module.main(["--root", str(root), "--tag", "v0.3.0"]) == 1
    captured = capsys.readouterr()
    assert "does not match manifest version '0.2.0'" in captured.err


@pytest.mark.parametrize(
    "tag",
    ["0.2.0", "v0.2", "v0.2.0.1", "v01.2.3", "v0.2.0-beta.1", "v1.2.x"],
)
def test_version_tag_rejects_invalid_semver(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tag: str
) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path)

    assert module.main(["--root", str(root), "--tag", tag]) == 1
    assert "not valid semver" in capsys.readouterr().err


def test_version_tag_missing_release_notes_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path, notes=None)

    assert module.main(["--root", str(root), "--tag", "v0.2.0"]) == 1
    captured = capsys.readouterr()
    assert "release notes missing: docs/releases/v0.2.0.md" in captured.err


def test_version_manifest_mismatch_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path, versions={"web/package.json": "0.1.9"})

    assert module.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert "manifest versions differ" in captured.err
    assert "web/package.json=0.1.9" in captured.err


def test_version_missing_manifest_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _load("check_release_version")
    root = _repo(tmp_path)
    (root / "desktop/package.json").unlink()

    assert module.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert "desktop/package.json: file not found" in captured.err


# ---------------------------------------------------------------------------
# generate_release_checksums.py
# ---------------------------------------------------------------------------

CHECKSUM_ARTIFACTS = [
    "latest-linux.yml",
    "latest-mac.yml",
    "VideoTranslator-0.2.0-linux-x64.blockmap",
    "VideoTranslator-0.2.0-linux-x64.exe",
    "VideoTranslator-0.2.0-linux-x64.tar.gz",
    "VideoTranslator-0.2.0-linux-x64.zip",
    "VideoTranslator-0.2.0-linux-x86_64.AppImage",
    "VideoTranslator-0.2.0-mac-arm64.dmg",
]


def _checksum_release_dir(tmp_path: Path) -> Path:
    release = tmp_path / "release"
    release.mkdir()
    for name in CHECKSUM_ARTIFACTS:
        _write(release / name, f"payload for {name}\n")
    _write(release / "builder-debug.yml", "debug: true\n")
    _write(release / "builder-effective-config.yaml", "effective: true\n")
    _write(release / "notes.txt", "not an artifact\n")
    _write(release / "checksums.sha256", "deadbeef  file\n")
    _write(release / "SHA256SUMS-linux.txt", "stale checksum\n")
    _write(release / "SHA256SUMS-win.txt", "other platform\n")
    _write(release / "mac-arm64" / "nested.zip", "nested artifact\n")
    _write(release / "linux-unpacked" / "resources" / "ignored.zip", "nested artifact\n")
    return release


def test_generate_checksums_filters_sorts_and_hashes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("generate_release_checksums")
    release = _checksum_release_dir(tmp_path)

    assert module.main(["--release-dir", str(release), "--platform", "linux"]) == 0
    output = release / "SHA256SUMS-linux.txt"
    lines = output.read_text(encoding="utf-8").splitlines()

    assert [line.split("  ", 1)[1] for line in lines] == CHECKSUM_ARTIFACTS
    for line in lines:
        digest, name = line.split("  ", 1)
        assert digest == hashlib.sha256((release / name).read_bytes()).hexdigest()
    captured = capsys.readouterr()
    assert f"Wrote {output}" in captured.out
    assert f"({len(CHECKSUM_ARTIFACTS)} artifacts)" in captured.out


def test_generate_checksums_is_deterministic_and_excludes_itself(tmp_path: Path) -> None:
    module = _load("generate_release_checksums")
    release = tmp_path / "release"
    release.mkdir()
    _write(release / "VideoTranslator-0.2.0-win-x64.exe", "installer\n")
    _write(release / "VideoTranslator-0.2.0-win-x64.zip", "portable\n")

    first = module.generate_checksums(release, "win")
    first_content = first.read_text(encoding="utf-8")
    second = module.generate_checksums(release, "win")

    assert first.name == "SHA256SUMS-win.txt"
    assert second.read_text(encoding="utf-8") == first_content
    assert "SHA256SUMS" not in first_content


def test_generate_checksums_fails_without_artifacts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("generate_release_checksums")
    release = tmp_path / "release"
    release.mkdir()
    _write(release / "builder-debug.yml", "debug: true\n")
    _write(release / "notes.txt", "not an artifact\n")

    assert module.main(["--release-dir", str(release), "--platform", "linux"]) == 1
    captured = capsys.readouterr()
    assert "no release artifacts found" in captured.err
    assert not (release / "SHA256SUMS-linux.txt").exists()


# ---------------------------------------------------------------------------
# verify_desktop_bundle.py
# ---------------------------------------------------------------------------


def _bundle(tmp_path: Path, platform: str, *, missing: str | None = None) -> Path:
    release = tmp_path / "release"
    if platform == "linux":
        resources = release / "linux-unpacked" / "resources"
    elif platform == "win":
        resources = release / "win-unpacked" / "resources"
    else:
        resources = (
            release / "mac-arm64" / "Video Translator.app" / "Contents" / "Resources"
        )
    suffix = ".exe" if platform == "win" else ""
    files = {
        "backend": resources / "backend" / f"vidtrans-backend{suffix}",
        "index": resources / "web" / "dist" / "index.html",
        "ffmpeg": resources / "ffmpeg" / f"ffmpeg{suffix}",
        "ffprobe": resources / "ffmpeg" / f"ffprobe{suffix}",
        "license": resources / "LICENSE",
        "notices": resources / "THIRD_PARTY_NOTICES.md",
    }
    for key, path in files.items():
        if key == missing:
            continue
        executable = platform != "win" and key in {"backend", "ffmpeg", "ffprobe"}
        _write(path, f"{key} payload\n", executable=executable)
    return release


FAKE_BACKEND = """#!{python}
import json
import os
import sys
import time

args = sys.argv[1:]
if args == ["--version"]:
    print("{version}")
elif args == ["check"]:
    if os.environ.get("FAKE_BACKEND_SLEEP"):
        time.sleep(10)
    required = ["VIDTRANS_DATA_DIR", "VIDTRANS_FFMPEG", "VIDTRANS_FFPROBE"]
    missing = [name for name in required if not os.environ.get(name)]
    if not missing:
        missing.extend(
            name
            for name in ("VIDTRANS_FFMPEG", "VIDTRANS_FFPROBE")
            if not os.path.isfile(os.environ[name])
        )
        if not os.path.isdir(os.environ["VIDTRANS_DATA_DIR"]):
            missing.append("VIDTRANS_DATA_DIR")
    report = {{"ok": not missing, "required_failures": missing, "checks": []}}
    print(json.dumps(report))
    sys.exit(0 if report["ok"] else 1)
else:
    sys.exit(2)
"""


def _manifest_version() -> str:
    import tomllib

    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

def _install_fake_backend(release: Path, platform: str, *, failing: bool = False) -> Path:
    resources = _resources_for(release, platform)
    suffix = ".exe" if platform == "win" else ""
    backend = resources / "backend" / f"vidtrans-backend{suffix}"
    script = FAKE_BACKEND.format(python=sys.executable, version=_manifest_version())
    if failing:
        script = script.replace(
            'report = {"ok": not missing, "required_failures": missing, "checks": []}',
            'report = {"ok": False, "required_failures": ["ffmpeg"], "checks": []}',
        )
    _write(backend, script, executable=True)
    return backend


def _resources_for(release: Path, platform: str) -> Path:
    if platform == "linux":
        return release / "linux-unpacked" / "resources"
    if platform == "win":
        return release / "win-unpacked" / "resources"
    return release / "mac-arm64" / "Video Translator.app" / "Contents" / "Resources"


@pytest.mark.parametrize("platform", ["linux", "win", "mac"])
def test_bundle_discovery_and_skip_run(
    tmp_path: Path, platform: str, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, platform)

    assert module.find_resources(release, platform) == _resources_for(release, platform)
    assert (
        module.main(["--platform", platform, "--release-dir", str(release), "--skip-run"]) == 0
    )
    captured = capsys.readouterr()
    assert "Skipping backend execution (--skip-run)" in captured.out
    assert f"Desktop bundle verification passed ({platform})" in captured.out


def test_bundle_missing_resources_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = tmp_path / "release"
    release.mkdir()

    assert module.main(["--platform", "linux", "--release-dir", str(release), "--skip-run"]) == 1
    assert "resources directory not found" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("platform", "missing"),
    [("linux", "license"), ("win", "backend"), ("mac", "index")],
)
def test_bundle_missing_required_file_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    platform: str,
    missing: str,
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, platform, missing=missing)

    assert (
        module.main(["--platform", platform, "--release-dir", str(release), "--skip-run"]) == 1
    )
    captured = capsys.readouterr()
    assert "missing" in captured.err.lower()


@pytest.mark.skipif(os.name == "nt", reason="POSIX execute bits only")
def test_bundle_requires_executable_backend_on_posix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, "linux")
    backend = _resources_for(release, "linux") / "backend" / "vidtrans-backend"
    backend.chmod(0o644)

    assert module.main(["--platform", "linux", "--release-dir", str(release), "--skip-run"]) == 1
    assert "not executable" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="fake backend script uses a POSIX shebang")
def test_bundle_runs_backend_and_validates_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, "linux")
    _install_fake_backend(release, "linux")

    assert module.main(["--platform", "linux", "--release-dir", str(release)]) == 0
    captured = capsys.readouterr()
    assert f"backend --version: {_manifest_version()}" in captured.out
    assert "backend check: ok=True" in captured.out


@pytest.mark.skipif(os.name == "nt", reason="fake backend script uses a POSIX shebang")
def test_bundle_rejects_backend_version_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, "linux")
    _install_fake_backend(release, "linux")

    exit_code = module.main(
        [
            "--platform",
            "linux",
            "--release-dir",
            str(release),
            "--expected-version",
            "9.9.9",
        ]
    )
    assert exit_code == 1
    assert "expected '9.9.9'" in capsys.readouterr().err

@pytest.mark.skipif(os.name == "nt", reason="fake backend script uses a POSIX shebang")
def test_bundle_fails_when_backend_check_is_not_ok(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, "linux")
    _install_fake_backend(release, "linux", failing=True)

    assert module.main(["--platform", "linux", "--release-dir", str(release)]) == 1
    captured = capsys.readouterr()
    assert "required failures" in captured.err
    assert "ffmpeg" in captured.err


@pytest.mark.skipif(os.name == "nt", reason="fake backend script uses a POSIX shebang")
def test_bundle_times_out_instead_of_hanging(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load("verify_desktop_bundle")
    release = _bundle(tmp_path, "linux")
    _install_fake_backend(release, "linux")
    monkeypatch.setenv("FAKE_BACKEND_SLEEP", "1")

    assert (
        module.main(
            [
                "--platform",
                "linux",
                "--release-dir",
                str(release),
                "--timeout",
                "0.5",
            ]
        )
        == 1
    )
    assert "timed out" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Release workflow guards
# ---------------------------------------------------------------------------


def _workflow() -> dict[str, object]:
    path = ROOT / ".github" / "workflows" / "release.yml"
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _step_commands(job: dict[str, object]) -> str:
    steps = job.get("steps")
    assert isinstance(steps, list)
    return "\n".join(str(step.get("run", "")) for step in steps if isinstance(step, dict))


def test_release_workflow_publish_requires_push_tag() -> None:
    workflow = _workflow()
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    publish = jobs["publish"]
    assert isinstance(publish, dict)
    condition = str(publish["if"])
    assert "github.event_name == 'push'" in condition
    assert "startsWith(github.ref, 'refs/tags/v')" in condition
    assert publish["needs"] == "build-desktop"
    assert publish["permissions"] == {"contents": "write"}
    commands = _step_commands(publish)
    assert "sha256sum" in commands
    assert "SHA256SUMS-*.txt" in commands
    assert "docs/releases" in commands


def test_release_workflow_validate_gates_then_builds() -> None:
    workflow = _workflow()
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    validate = jobs["validate"]
    build = jobs["build-desktop"]
    assert isinstance(validate, dict)
    assert isinstance(build, dict)
    assert build["needs"] == "validate"
    assert validate.get("env", {}).get("ELECTRON_SKIP_BINARY_DOWNLOAD") == "1"

    commands = _step_commands(validate)
    assert "scripts/check_release_version.py --tag" in commands
    assert "scripts/check_release_version.py" in commands
    assert "pytest -q" in commands
    assert "ruff check" in commands
    assert "mypy src" in commands

    steps = validate["steps"]
    assert isinstance(steps, list)
    version_steps = [
        step
        for step in steps
        if isinstance(step, dict) and "check_release_version.py" in str(step.get("run", ""))
    ]
    conditions = {str(step.get("if", "")) for step in version_steps}
    assert "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')" in conditions
    assert "github.event_name == 'workflow_dispatch'" in conditions
    assert "--tag" not in str(
        next(
            step
            for step in version_steps
            if step.get("if") == "github.event_name == 'workflow_dispatch'"
        )["run"]
    )

    matrix = build["strategy"]["matrix"]["include"]
    assert isinstance(matrix, list)
    mac_platforms = [entry for entry in matrix if entry["platform"] == "mac"]
    assert [entry["os"] for entry in mac_platforms] == ["macos-latest"]
    assert all(entry["os"] != "macos-15-intel" for entry in matrix)

    build_commands = _step_commands(build)
    assert "scripts/verify_desktop_bundle.py --platform" in build_commands
    assert "scripts/generate_release_checksums.py --platform" in build_commands
    assert "SHA256SUMS-" in build_commands

def test_release_workflow_does_not_interpolate_tag_into_shell() -> None:
    workflow = _workflow()
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    validate = jobs["validate"]
    assert isinstance(validate, dict)
    steps = validate["steps"]
    assert isinstance(steps, list)
    for step in steps:
        if not isinstance(step, dict):
            continue
        run = str(step.get("run", ""))
        assert "${{ github.ref_name }}" not in run
        if "check_release_version.py --tag" in run:
            assert step.get("env", {}).get("RELEASE_TAG") == "${{ github.ref_name }}"
            assert '--tag "$RELEASE_TAG"' in run


def test_release_workflow_installs_xauth_and_pins_windows_font() -> None:
    workflow = _workflow()
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    build = jobs["build-desktop"]
    assert isinstance(build, dict)
    commands = _step_commands(build)
    assert commands.count("xauth") >= 2
    assert "NotoSansCJKsc-Regular.otf" in commands
    assert "f8d157532fbfaeda587e826d4cd5b21a49186f7c" in commands
    assert "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b" in commands
