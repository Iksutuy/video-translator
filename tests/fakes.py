"""Shared fake providers and process runners for tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vidtrans.infra.process import ProcessResult


class FakeRunner:
    """A ProcessRunner-compatible fake that can stream stdout lines."""

    def __init__(self, result: ProcessResult, *, before_return: Any | None = None) -> None:
        self.result = result
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.before_return = before_return

    def run(self, args: list[str], **kwargs: Any) -> ProcessResult:
        self.calls.append((list(args), kwargs))
        callback = kwargs.get("on_stdout_line")
        if callback and self.result.stdout:
            for line in self.result.stdout.splitlines():
                callback(line)
        if self.before_return:
            self.before_return(Path(args))
        return self.result


def text_file(directory: Path, name: str, content: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def video_file(directory: Path, name: str = "video.mkv", size: int = 128) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"0" * size)
    return path


class FakeBackend:
    """In-memory backend for pipeline tests; records calls and writes artifacts."""

    def __init__(self, *, captions: bool = True, tts: bool = False, upload_failures: int = 0) -> None:
        self.captions = captions
        self.tts = tts
        self.upload_failures = upload_failures
        self.calls: list[str] = []
        self.uploaded: list[tuple[Path, str]] = []
        self.fail_render = False

    def _record(self, name: str) -> None:
        self.calls.append(name)

    def check_ready(self) -> None:
        return None

    def probe(self, url, cookie_path):
        from vidtrans.domain.models import VideoInfo

        return VideoInfo(
            platform="youtube",
            url=url,
            title="Fake video",
            duration_s=10.0,
            thumbnail_url=None,
            source_language="en",
            manual_subtitles={"en": []} if self.captions else {},
            automatic_captions={},
        )

    def download(self, url, options, target_dir, subtitle_choice, cookie_path, on_progress, is_cancelled):
        from vidtrans.domain.models import DownloadResult

        self._record("download")
        target_dir.mkdir(parents=True, exist_ok=True)
        video = target_dir / "video.mkv"
        video.write_bytes(b"fake-video")
        caption = None
        if self.captions and subtitle_choice is not None:
            caption = target_dir / "caption.en.vtt"
            caption.write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nhello world\n\n"
                "00:00:05.000 --> 00:00:09.000\nsecond line\n",
                encoding="utf-8",
            )
        on_progress(1.0)
        return DownloadResult(
            video_path=str(video),
            info={},
            subtitle_path=str(caption) if caption else None,
            subtitle_kind="manual" if caption else None,
            subtitle_language="en" if caption else None,
        )

    def probe_media(self, path):
        from vidtrans.media.probe import MediaInfo

        return MediaInfo(width=1280, height=720, duration_ms=10_000, has_video=True, has_audio=True)

    def extract_audio(self, input_path, output_path, is_cancelled):
        self._record("extract_audio")
        output_path.write_bytes(b"fake-audio")
        return output_path

    def transcribe(self, audio_path, language, requested, on_progress, is_cancelled, model=None):
        from vidtrans.domain.transcript import Segment, Word
        from vidtrans.services.asr_service import TranscriptionResult

        self._record("transcribe")
        on_progress(1.0)
        return TranscriptionResult(
            segments=[
                Segment(0, 4000, "hello world", (Word("hello", 0, 2000), Word("world", 2000, 4000))),
                Segment(5000, 9000, "second line"),
            ],
            mode="local_cpu",
        )

    def translate(self, cues, options, on_progress):
        from vidtrans.domain.transcript import Cue

        self._record("translate")
        on_progress(1.0)
        return [
            Cue(i + 1, cue.start_ms, cue.end_ms, f"译文 {i + 1}")
            for i, cue in enumerate(cues)
        ]

    def has_tts(self):
        return self.tts

    def synthesize_dub(self, cues, options, video_duration_ms, original_audio, output_path, on_progress, is_cancelled):
        from vidtrans.media.dub import DubResult
        from vidtrans.services.tts_service import TtsClip

        self._record("synthesize_dub")
        output_path.write_bytes(b"fake-dub")
        on_progress(1.0)
        return DubResult(
            output_path=str(output_path),
            duration_ms=video_duration_ms,
            chunks=1,
            warnings=[],
            clips=[TtsClip("译文", 0, 1000, str(output_path), 1000)],
        )

    def render_hard(self, input_path, output_path, cues, options, audio_override, on_progress, is_cancelled):
        from vidtrans.domain.errors import RenderError
        from vidtrans.media.render import RenderResult

        self._record("render_hard")
        if self.fail_render:
            raise RenderError("render failed")
        output_path.write_bytes(b"fake-output")
        (output_path.parent / "subs.ass").write_text("[Script Info]\n", encoding="utf-8")
        on_progress(1.0)
        return RenderResult(str(output_path), "hard", 10_000, "libx264")

    def render_soft(self, input_path, output_path, cues, options, audio_override, on_progress, is_cancelled):
        from vidtrans.media.render import RenderResult

        self._record("render_soft")
        output_path.write_bytes(b"fake-output")
        (output_path.parent / "subs.srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nfake subtitle\n", encoding="utf-8"
        )
        on_progress(1.0)
        return RenderResult(str(output_path), "soft", 10_000, "copy")

    def upload(self, files, options, on_progress, is_cancelled):
        from vidtrans.domain.errors import UploadError
        from vidtrans.providers.upload.base import UploadResult

        self._record("upload")
        if self.upload_failures > 0:
            self.upload_failures -= 1
            raise UploadError("upload failed")
        results = []
        for path, name in files:
            self.uploaded.append((Path(path), name))
            results.append(UploadResult("local", f"/out/{name}", Path(path).stat().st_size, 0.01))
        on_progress(1.0)
        return results
