"""Tests for the local-directory uploader."""

from __future__ import annotations

from pathlib import Path

import pytest

from vidtrans.domain.errors import ConfigError, TaskCancelled, UploadError
from vidtrans.providers.upload.local import LocalConfig, LocalUploader


def _noop_progress(_done: int, _total: int) -> None:
    return None


def _never_cancelled() -> bool:
    return False


def _make_source(tmp_path: Path, data: bytes = b"hello world") -> Path:
    source = tmp_path / "source.mp4"
    source.write_bytes(data)
    return source


def test_upload_copies_file_with_progress_and_result(tmp_path: Path) -> None:
    data = b"hello world" * 100
    source = _make_source(tmp_path, data)
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))
    events: list[tuple[int, int]] = []

    result = uploader.upload(
        source,
        "2026-12-27",
        "clip.mp4",
        lambda done, total: events.append((done, total)),
        _never_cancelled,
    )

    target = root / "2026-12-27" / "clip.mp4"
    assert target.read_bytes() == data
    assert result.backend == "local"
    assert result.location == str(target.resolve())
    assert result.size_bytes == len(data)
    assert result.elapsed_s >= 0
    assert events[0] == (0, len(data))
    assert events[-1] == (len(data), len(data))
    assert [done for done, _ in events] == sorted(done for done, _ in events)
    assert all(total == len(data) for _, total in events)
    assert not (target.with_name(target.name + ".part")).exists()


def test_progress_is_monotonic_across_chunks(tmp_path: Path) -> None:
    data = bytes(range(256)) * 40
    source = _make_source(tmp_path, data)
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root), chunk_size=1024)
    events: list[tuple[int, int]] = []

    uploader.upload(
        source,
        "",
        "clip.bin",
        lambda done, total: events.append((done, total)),
        _never_cancelled,
    )

    assert len(events) >= 11
    assert events[0] == (0, len(data))
    assert events[-1] == (len(data), len(data))
    assert [done for done, _ in events] == sorted(done for done, _ in events)


def test_upload_uses_part_file_and_atomic_rename(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"new content")
    root = tmp_path / "output"
    target = root / "nested" / "clip.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old content")
    part = target.with_name(target.name + ".part")
    observed: list[tuple[bytes, bool]] = []
    uploader = LocalUploader(LocalConfig(root=root), chunk_size=4)

    result = uploader.upload(
        source,
        "nested",
        "clip.mp4",
        lambda done, total: observed.append((target.read_bytes(), part.exists())),
        _never_cancelled,
    )

    assert all(previous == b"old content" for previous, _ in observed)
    assert any(part_exists for _, part_exists in observed)
    assert target.read_bytes() == b"new content"
    assert not part.exists()
    assert result.size_bytes == len(b"new content")


def test_cancel_mid_upload_removes_part_and_keeps_no_target(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"x" * 10_000)
    root = tmp_path / "output"
    events: list[tuple[int, int]] = []
    uploader = LocalUploader(LocalConfig(root=root), chunk_size=1024)

    def on_progress(done: int, total: int) -> None:
        events.append((done, total))

    with pytest.raises(TaskCancelled):
        uploader.upload(source, "sub", "clip.mp4", on_progress, lambda: len(events) >= 2)

    target = root / "sub" / "clip.mp4"
    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()
    assert events
    assert list((root / "sub").iterdir()) == []


def test_cancel_before_start_does_not_create_target(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"payload")
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(TaskCancelled):
        uploader.upload(source, "sub", "clip.mp4", _noop_progress, lambda: True)

    assert not (root / "sub" / "clip.mp4").exists()
    assert not (root / "sub" / "clip.mp4.part").exists()


@pytest.mark.parametrize("remote_dir", ["..", "../evil", "a/../../b", "..\\evil"])
def test_upload_rejects_remote_dir_traversal(tmp_path: Path, remote_dir: str) -> None:
    source = _make_source(tmp_path, b"payload")
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(UploadError):
        uploader.upload(source, remote_dir, "clip.mp4", _noop_progress, _never_cancelled)

    assert not (tmp_path / "evil" / "clip.mp4").exists()
    if root.exists():
        assert not any(root.rglob("*"))


def test_upload_rejects_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    try:
        (root / "sub").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    source = _make_source(tmp_path, b"payload")
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(UploadError):
        uploader.upload(source, "sub", "clip.mp4", _noop_progress, _never_cancelled)

    assert not (outside / "clip.mp4").exists()


def test_upload_sanitizes_remote_name(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"payload")
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))

    result = uploader.upload(source, "sub", "CON.mp4", _noop_progress, _never_cancelled)

    target = root / "sub" / "_CON.mp4"
    assert target.read_bytes() == b"payload"
    assert result.location == str(target.resolve())


def test_upload_keeps_traversal_in_name_inside_root(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"payload")
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))

    result = uploader.upload(source, "", "../evil.mp4", _noop_progress, _never_cancelled)

    expected = root / ".._evil.mp4"
    assert expected.read_bytes() == b"payload"
    assert result.location == str(expected.resolve())
    assert not (tmp_path / "evil.mp4").exists()


def test_upload_refuses_symlinked_part_file(tmp_path: Path) -> None:
    root = tmp_path / "output"
    target = root / "sub" / "clip.mp4"
    target.parent.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"untouched")
    part = target.with_name("clip.mp4.part")
    try:
        part.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    source = _make_source(tmp_path, b"payload")
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(UploadError):
        uploader.upload(source, "sub", "clip.mp4", _noop_progress, _never_cancelled)

    assert outside.read_bytes() == b"untouched"
    assert not target.exists()


def test_upload_missing_source_raises_upload_error(tmp_path: Path) -> None:
    uploader = LocalUploader(LocalConfig(root=tmp_path / "output"))

    with pytest.raises(UploadError):
        uploader.upload(
            tmp_path / "missing.mp4", "", "clip.mp4", _noop_progress, _never_cancelled
        )


def test_root_that_is_a_file_raises_config_error(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.write_text("not a directory")

    with pytest.raises(ConfigError):
        LocalUploader(LocalConfig(root=root))


def test_blank_local_root_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        LocalUploader(LocalConfig(root=Path("   ")))


def test_invalid_chunk_size_raises_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        LocalUploader(LocalConfig(root=tmp_path), chunk_size=0)


def test_root_becoming_a_file_after_construction_raises_upload_error(tmp_path: Path) -> None:
    root = tmp_path / "root"
    uploader = LocalUploader(LocalConfig(root=root))
    root.write_text("not a directory")
    source = _make_source(tmp_path, b"payload")

    with pytest.raises(UploadError):
        uploader.upload(source, "", "clip.mp4", _noop_progress, _never_cancelled)

    assert root.read_text() == "not a directory"


def test_directory_creation_failure_maps_to_upload_error(tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    (root / "sub").write_text("blocking file")
    source = _make_source(tmp_path, b"payload")
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(UploadError):
        uploader.upload(source, "sub", "clip.mp4", _noop_progress, _never_cancelled)

    assert (root / "sub").read_text() == "blocking file"


def test_rename_failure_cleans_part_and_maps_to_upload_error(tmp_path: Path) -> None:
    root = tmp_path / "output"
    (root / "sub" / "clip.mp4").mkdir(parents=True)
    source = _make_source(tmp_path, b"payload")
    uploader = LocalUploader(LocalConfig(root=root))

    with pytest.raises(UploadError):
        uploader.upload(source, "sub", "clip.mp4", _noop_progress, _never_cancelled)

    assert (root / "sub" / "clip.mp4").is_dir()
    assert not (root / "sub" / "clip.mp4.part").exists()


def test_empty_file_upload_reports_zero_progress(tmp_path: Path) -> None:
    source = _make_source(tmp_path, b"")
    root = tmp_path / "output"
    uploader = LocalUploader(LocalConfig(root=root))
    events: list[tuple[int, int]] = []

    result = uploader.upload(
        source,
        "",
        "empty.bin",
        lambda done, total: events.append((done, total)),
        _never_cancelled,
    )

    assert result.size_bytes == 0
    assert (root / "empty.bin").read_bytes() == b""
    assert events == [(0, 0)]
