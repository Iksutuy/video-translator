"""Sherpa-onnx ASR provider tests with fake recognizer/stream and audio hooks."""

from __future__ import annotations

import sys
import threading
import time
import types
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from vidtrans.domain.errors import AsrError, AsrUnavailableError, TaskCancelled
from vidtrans.media.audio import AudioChunk
from vidtrans.providers.asr.sherpa import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_NUM_THREADS,
    MAX_NUM_THREADS,
    SherpaAsrProvider,
)

_APPROX_WARNING_TOKEN = "时间戳"


class FakeResult:
    """Minimal stand-in for ``sherpa_onnx.OfflineRecognizerResult``."""

    def __init__(
        self,
        text: str = "",
        *,
        tokens: list[str] | None = None,
        timestamps: list[float] | None = None,
    ) -> None:
        self.text = text
        if tokens is not None:
            self.tokens = tokens
        if timestamps is not None:
            self.timestamps = timestamps


class FakeStream:
    """Minimal stand-in for ``sherpa_onnx.OfflineStream``."""

    def __init__(self, recognizer: FakeRecognizer) -> None:
        self._recognizer = recognizer
        self.sample_rate: int | None = None
        self.samples: Any = None
        self.result = FakeResult("")

    def accept_waveform(self, sample_rate: int, samples: Any) -> None:
        self.sample_rate = sample_rate
        self.samples = samples


class FakeRecognizer:
    """Fake offline recognizer returning scripted texts per decoded stream."""

    def __init__(
        self,
        texts: list[str],
        *,
        error: BaseException | None = None,
        token_batches: list[tuple[list[str], list[float]]] | None = None,
    ) -> None:
        self._texts = list(texts)
        self._error = error
        self._token_batches = list(token_batches or [])
        self._index = 0
        self.streams: list[FakeStream] = []

    def create_stream(self) -> FakeStream:
        stream = FakeStream(self)
        self.streams.append(stream)
        return stream

    def decode_stream(self, stream: FakeStream) -> None:
        if self._error is not None:
            raise self._error
        index = self._index
        self._index += 1
        text = self._texts[index] if index < len(self._texts) else ""
        tokens: list[str] | None = None
        timestamps: list[float] | None = None
        if index < len(self._token_batches):
            tokens, timestamps = self._token_batches[index]
        stream.result = FakeResult(text, tokens=tokens, timestamps=timestamps)


class FakeSherpa:
    """Fake ``sherpa_onnx`` module recording recognizer constructor calls."""

    def __init__(
        self,
        texts: list[str] | None = None,
        *,
        error: BaseException | None = None,
        init_error: BaseException | None = None,
        delay: float = 0.0,
        token_batches: list[tuple[list[str], list[float]]] | None = None,
    ) -> None:
        self.texts = list(texts if texts is not None else ["hello"])
        self.error = error
        self.init_error = init_error
        self.delay = delay
        self.token_batches = list(token_batches or [])
        self.calls: dict[str, list[dict[str, Any]]] = {
            "transducer": [],
            "sense_voice": [],
            "qwen3_asr": [],
        }
        self.recognizers: list[FakeRecognizer] = []
        self.creation_count = 0
        self._guard = threading.Lock()
        self.module = types.SimpleNamespace(OfflineRecognizer=self._recognizer_class())

    def _recognizer_class(self) -> type:
        outer = self

        class OfflineRecognizer:
            @classmethod
            def from_transducer(cls, **kwargs: Any) -> FakeRecognizer:
                return outer._create("transducer", kwargs)

            @classmethod
            def from_sense_voice(cls, **kwargs: Any) -> FakeRecognizer:
                return outer._create("sense_voice", kwargs)

            @classmethod
            def from_qwen3_asr(cls, **kwargs: Any) -> FakeRecognizer:
                return outer._create("qwen3_asr", kwargs)

        return OfflineRecognizer

    def _create(self, family: str, kwargs: dict[str, Any]) -> FakeRecognizer:
        with self._guard:
            self.calls[family].append(dict(kwargs))
            self.creation_count += 1
        if self.delay:
            time.sleep(self.delay)
        if self.init_error is not None:
            raise self.init_error
        recognizer = FakeRecognizer(
            self.texts, error=self.error, token_batches=self.token_batches
        )
        with self._guard:
            self.recognizers.append(recognizer)
        return recognizer

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "sherpa_onnx", self.module)


def make_model_files(root: Path, kind: str) -> Path:
    """Create minimal model files for ``kind`` inside ``root``."""

    root.mkdir(parents=True, exist_ok=True)
    if kind == "sherpa_x_asr":
        for name in (
            "tokens.txt",
            "encoder.int8.onnx",
            "encoder.onnx",
            "decoder.onnx",
            "joiner.int8.onnx",
            "joiner.onnx",
        ):
            (root / name).write_bytes(b"x")
    elif kind == "sherpa_sense_voice":
        (root / "model.int8.onnx").write_bytes(b"x")
        (root / "model.onnx").write_bytes(b"x")
        (root / "tokens.txt").write_bytes(b"x")
    elif kind == "sherpa_qwen3_asr":
        (root / "conv_frontend.onnx").write_bytes(b"x")
        (root / "encoder.int8.onnx").write_bytes(b"x")
        (root / "encoder.onnx").write_bytes(b"x")
        (root / "decoder.int8.onnx").write_bytes(b"x")
        (root / "decoder.onnx").write_bytes(b"x")
        (root / "tokenizer").mkdir(exist_ok=True)
    else:  # pragma: no cover - defensive test helper
        raise ValueError(kind)
    return root


def write_wav(path: Path, seconds: float, *, sample_rate: int = 16000, empty: bool = False) -> Path:
    """Write a mono int16 WAV with a constant sample value."""

    path.parent.mkdir(parents=True, exist_ok=True)
    frames = 0 if empty else int(round(seconds * sample_rate))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x01\x00" * frames)
    return path


def make_audio_hooks(
    durations: list[float],
    *,
    chunk_seconds: int = DEFAULT_CHUNK_SECONDS,
    calls: list[dict[str, Any]] | None = None,
    empty_wav_indices: set[int] | None = None,
) -> tuple[Callable[..., list[AudioChunk]], Callable[..., Path]]:
    """Return fake chunker/extractor hooks recording calls."""

    recorded = calls if calls is not None else []
    empty_indices = empty_wav_indices or set()

    def chunker(
        input_path: Path,
        output_dir: Path,
        ffmpeg_path: str,
        *,
        chunk_seconds: int = chunk_seconds,
        is_cancelled: Callable[[], bool] | None = None,
        runner: Any = None,
    ) -> list[AudioChunk]:
        recorded.append(
            {
                "fn": "chunk",
                "input": input_path,
                "output_dir": output_dir,
                "ffmpeg_path": ffmpeg_path,
                "chunk_seconds": chunk_seconds,
            }
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        chunks: list[AudioChunk] = []
        for index, _duration in enumerate(durations):
            path = output_dir / f"chunk_{index:03d}.mp3"
            path.write_bytes(b"fake")
            chunks.append(AudioChunk(path=path, offset_ms=index * chunk_seconds * 1000))
        return chunks

    def extractor(
        input_path: Path,
        output_path: Path,
        ffmpeg_path: str,
        *,
        codec: str = "mp3",
        is_cancelled: Callable[[], bool] | None = None,
        runner: Any = None,
    ) -> Path:
        recorded.append(
            {
                "fn": "extract",
                "input": input_path,
                "output_path": output_path,
                "ffmpeg_path": ffmpeg_path,
                "codec": codec,
            }
        )
        index = int(Path(input_path).stem.split("_")[-1])
        return write_wav(output_path, durations[index], empty=index in empty_indices)

    return chunker, extractor


def _build_provider(
    model_dir: Path,
    kind: str,
    *,
    texts: list[str] | None = None,
    durations: list[float] | None = None,
    chunk_seconds: int = DEFAULT_CHUNK_SECONDS,
    calls: list[dict[str, Any]] | None = None,
    empty_wav_indices: set[int] | None = None,
    **kwargs: Any,
) -> tuple[SherpaAsrProvider, list[dict[str, Any]]]:
    del texts  # The installed FakeSherpa supplies scripted texts.
    durations = durations if durations is not None else [1.5, 2.0]
    recorded = calls if calls is not None else []
    chunker, extractor = make_audio_hooks(
        durations,
        chunk_seconds=chunk_seconds,
        calls=recorded,
        empty_wav_indices=empty_wav_indices,
    )
    provider = SherpaAsrProvider(
        model_name="test-model",
        model_path=model_dir,
        kind=kind,
        ffmpeg_path="ffmpeg",
        chunk_seconds=chunk_seconds,
        chunker=chunker,
        extractor=extractor,
        **kwargs,
    )
    return provider, recorded


def test_x_asr_mapping_decode_timings_progress_and_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["你好，世界", "hello"])
    fake.install(monkeypatch)
    provider, calls = _build_provider(
        model_dir,
        "sherpa_x_asr",
        num_threads=4,
        warnings=["Sherpa 模型使用 CPU 推理"],
    )
    progress: list[float] = []
    segments = provider.transcribe(
        tmp_path / "audio.mp3", "zh", progress.append, lambda: False
    )

    kwargs = fake.calls["transducer"][0]
    assert kwargs["tokens"] == str(model_dir / "tokens.txt")
    assert kwargs["encoder"] == str(model_dir / "encoder.int8.onnx")
    assert kwargs["decoder"] == str(model_dir / "decoder.onnx")
    assert kwargs["joiner"] == str(model_dir / "joiner.int8.onnx")
    assert kwargs["num_threads"] == 4
    assert kwargs["sample_rate"] == 16000
    assert kwargs["provider"] == "cpu"
    assert fake.creation_count == 1

    assert len(segments) == 2
    assert segments[0].start_ms == 0
    assert segments[0].end_ms == 1500
    assert segments[0].text == "你好，世界"
    assert segments[0].words == ()
    assert segments[1].start_ms == 20000
    assert segments[1].end_ms == 22000
    assert segments[1].text == "hello"
    assert progress == [0.5, 1.0]

    stream = fake.recognizers[0].streams[0]
    assert stream.sample_rate == 16000
    assert stream.samples.dtype == np.float32
    expected = np.full(int(1.5 * 16000), 1 / 32768, dtype=np.float32)
    assert stream.samples.shape == expected.shape
    np.testing.assert_allclose(stream.samples[:16], expected[:16])

    chunk_call = next(item for item in calls if item["fn"] == "chunk")
    assert chunk_call["ffmpeg_path"] == "ffmpeg"
    assert chunk_call["chunk_seconds"] == DEFAULT_CHUNK_SECONDS
    extract_call = next(item for item in calls if item["fn"] == "extract")
    assert extract_call["codec"] == "wav"
    assert extract_call["ffmpeg_path"] == "ffmpeg"
    for item in calls:
        if item["fn"] == "chunk":
            assert item["input"] == tmp_path / "audio.mp3"

    timestamp_warnings = [w for w in provider.warnings if _APPROX_WARNING_TOKEN in w]
    assert len(timestamp_warnings) == 1
    assert "Sherpa 模型使用 CPU 推理" in provider.warnings


def test_x_asr_falls_back_to_non_int8_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    (model_dir / "encoder.int8.onnx").unlink()
    (model_dir / "joiner.int8.onnx").unlink()
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", texts=["ok"], durations=[1.0]
    )
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    kwargs = fake.calls["transducer"][0]
    assert kwargs["encoder"] == str(model_dir / "encoder.onnx")
    assert kwargs["joiner"] == str(model_dir / "joiner.onnx")


def test_x_asr_builds_punctuation_and_gap_cues_from_token_timestamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(
        ["ABCD", "你好。再见"],
        token_batches=[
            (["A", "B", "C", "D"], [0.1, 0.2, 1.4, 1.6]),
            (["你", "好", "。", "再", "见"], [0.1, 0.3, 0.5, 0.7, 0.9]),
        ],
    )
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", durations=[2.0, 2.0], chunk_seconds=20
    )
    progress: list[float] = []
    segments = provider.transcribe(
        tmp_path / "audio.mp3", None, progress.append, lambda: False
    )
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [
        (100, 1400, "AB"),
        (1400, 2000, "CD"),
        (20100, 20700, "你好。"),
        (20700, 22000, "再见"),
    ]
    assert all(segment.words == () for segment in segments)
    assert progress == [0.5, 1.0]
    timestamp_warnings = [w for w in provider.warnings if _APPROX_WARNING_TOKEN in w]
    assert len(timestamp_warnings) == 1


def test_x_asr_detokenizes_real_shaped_tokens_into_clean_cues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    tokens = [
        " 昨",
        " 天",
        " 是",
        " ",
        "M",
        "on",
        "da",
        "y",
        " ,",
        " today",
        " is",
        " 礼",
        " 拜",
        " 二",
        " ，",
    ]
    timestamps = [
        0.0,
        0.2,
        0.4,
        0.5,
        0.6,
        0.7,
        0.8,
        0.9,
        1.0,
        1.2,
        1.4,
        1.6,
        1.8,
        2.0,
        2.2,
    ]
    fake = FakeSherpa(
        ["昨天是 Monday, today is 礼拜二，"],
        token_batches=[(tokens, timestamps)],
    )
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", durations=[2.5]
    )
    segments = provider.transcribe(tmp_path / "audio.mp3", None, lambda _: None, lambda: False)
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [
        (0, 1200, "昨天是 Monday,"),
        (1200, 2500, "today is 礼拜二，"),
    ]
    assert all(segment.text.strip(" ,，。") for segment in segments)
    assert all("昨 天" not in segment.text for segment in segments)
    assert all("礼 拜" not in segment.text for segment in segments)


def test_x_asr_leading_punctuation_attaches_and_never_emits_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(
        [", today is ok"],
        token_batches=[([",", " today", " is", " ok"], [0.0, 0.2, 0.4, 0.6])],
    )
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", durations=[1.5]
    )
    segments = provider.transcribe(tmp_path / "audio.mp3", None, lambda _: None, lambda: False)
    assert len(segments) == 1
    assert segments[0].text.endswith("today is ok")
    assert segments[0].text.strip() not in {",", "，", "."}


def test_x_asr_punctuation_only_tokens_do_not_emit_punctuation_cue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(
        [","],
        token_batches=[([","], [0.2])],
    )
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", durations=[1.0]
    )
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(tmp_path / "audio.mp3", None, lambda _: None, lambda: False)
    assert "没有识别到语音" in excinfo.value.message


def test_x_asr_breaks_long_tokens_by_max_cue_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    tokens = [" word"] * 20
    timestamps = [index * 0.1 for index in range(20)]
    fake = FakeSherpa(["word" * 20], token_batches=[(tokens, timestamps)])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", durations=[3.0]
    )
    segments = provider.transcribe(tmp_path / "audio.mp3", None, lambda _: None, lambda: False)
    assert len(segments) > 1
    assert all(len(segment.text) <= 24 for segment in segments)
    assert "".join(segment.text.replace(" ", "") for segment in segments) == "word" * 20


def test_sense_voice_ignores_token_timestamps_and_uses_chunk_timing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(
        ["你好。再见"],
        token_batches=[(["你", "好", "。", "再", "见"], [0.1, 0.3, 0.5, 0.7, 0.9])],
    )
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_sense_voice", durations=[1.0]
    )
    segments = provider.transcribe(tmp_path / "audio.mp3", None, lambda _: None, lambda: False)
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [(0, 1000, "你好。再见")]


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("zh-CN", "zh"),
        ("en_US", "en"),
        ("ja", "ja"),
        ("ko-KR", "ko"),
        ("yue", "yue"),
        ("zh-yue", "yue"),
        (None, "auto"),
        ("fr", "auto"),
    ],
)
def test_sense_voice_mapping_and_language_mapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    language: str | None,
    expected: str,
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["转写"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_sense_voice", texts=["转写"], durations=[1.0]
    )
    provider.transcribe(tmp_path / "a.mp3", language, lambda _: None, lambda: False)
    kwargs = fake.calls["sense_voice"][0]
    assert kwargs["model"] == str(model_dir / "model.int8.onnx")
    assert kwargs["tokens"] == str(model_dir / "tokens.txt")
    assert kwargs["num_threads"] == DEFAULT_NUM_THREADS == 2
    assert kwargs["use_itn"] is True
    assert kwargs["language"] == expected
    assert kwargs["provider"] == "cpu"


def test_qwen3_mapping_prefers_int8_and_decodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_qwen3_asr")
    fake = FakeSherpa(["qwen text"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_qwen3_asr", texts=["qwen text"], durations=[2.0], num_threads=8
    )
    segments = provider.transcribe(tmp_path / "a.mp3", "en", lambda _: None, lambda: False)
    kwargs = fake.calls["qwen3_asr"][0]
    assert kwargs["conv_frontend"] == str(model_dir / "conv_frontend.onnx")
    assert kwargs["encoder"] == str(model_dir / "encoder.int8.onnx")
    assert kwargs["decoder"] == str(model_dir / "decoder.int8.onnx")
    assert kwargs["tokenizer"] == str(model_dir / "tokenizer")
    assert kwargs["num_threads"] == 8
    assert kwargs["sample_rate"] == 16000
    assert kwargs["feature_dim"] == 128
    assert kwargs["provider"] == "cpu"
    assert kwargs["max_new_tokens"] == 256
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [(0, 2000, "qwen text")]


@pytest.mark.parametrize(
    ("kind", "missing_name", "expectation"),
    [
        ("sherpa_x_asr", "encoder", "encoder"),
        ("sherpa_x_asr", "joiner", "joiner"),
        ("sherpa_sense_voice", "model", "model"),
        ("sherpa_sense_voice", "tokens", "tokens.txt"),
        ("sherpa_qwen3_asr", "tokenizer", "tokenizer"),
        ("sherpa_qwen3_asr", "conv_frontend", "conv_frontend"),
    ],
)
def test_missing_model_files_fail_clearly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    missing_name: str,
    expectation: str,
) -> None:
    model_dir = make_model_files(tmp_path / "model", kind)
    if missing_name in {"encoder", "joiner", "model", "conv_frontend"}:
        for path in model_dir.glob(f"{missing_name}*.onnx"):
            path.unlink()
    elif missing_name == "tokens":
        (model_dir / "tokens.txt").unlink()
    elif missing_name == "tokenizer":
        for child in (model_dir / "tokenizer").iterdir():
            child.unlink()
        (model_dir / "tokenizer").rmdir()
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, calls = _build_provider(model_dir, kind, durations=[1.0])
    with pytest.raises(AsrUnavailableError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert expectation in excinfo.value.message
    assert calls == []
    assert fake.creation_count == 0


def test_missing_model_directory_fails_clearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, calls = _build_provider(
        tmp_path / "does-not-exist", "sherpa_sense_voice", durations=[1.0]
    )
    with pytest.raises(AsrUnavailableError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert "模型目录" in excinfo.value.message or "模型文件" in excinfo.value.message
    assert calls == []


def test_missing_sherpa_dependency_raises_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    provider, calls = _build_provider(model_dir, "sherpa_sense_voice", durations=[1.0])

    with pytest.raises(AsrUnavailableError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert "sherpa-onnx" in excinfo.value.message
    assert calls == []


def test_missing_ffmpeg_raises_asr_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    chunker, extractor = make_audio_hooks([1.0])
    calls: list[dict[str, Any]] = []
    provider = SherpaAsrProvider(
        model_name="sensevoice-small",
        model_path=model_dir,
        kind="sherpa_sense_voice",
        ffmpeg_path=None,
        chunker=chunker,
        extractor=extractor,
    )
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert type(excinfo.value) is AsrError
    assert "ffmpeg" in excinfo.value.message
    assert fake.creation_count == 0
    assert calls == []


def test_empty_text_chunks_are_skipped_and_all_empty_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["", "  第二段  "])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", texts=["", "  第二段  "], durations=[1.0, 2.0]
    )
    progress: list[float] = []
    segments = provider.transcribe(
        tmp_path / "a.mp3", None, progress.append, lambda: False
    )
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [(20000, 22000, "第二段")]
    assert progress == [0.5, 1.0]

    empty_fake = FakeSherpa(["", "  "])
    empty_fake.install(monkeypatch)
    empty_provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", texts=["", "  "], durations=[1.0, 2.0]
    )
    with pytest.raises(AsrError) as excinfo:
        empty_provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert "没有识别到语音" in excinfo.value.message


def test_duration_falls_back_to_chunk_seconds_for_empty_wav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["fallback"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir,
        "sherpa_x_asr",
        texts=["fallback"],
        durations=[1.0],
        chunk_seconds=25,
        empty_wav_indices={0},
    )
    segments = provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert [(s.start_ms, s.end_ms, s.text) for s in segments] == [(0, 25000, "fallback")]


def test_cancel_before_start_skips_audio_and_recognizer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, calls = _build_provider(model_dir, "sherpa_x_asr", durations=[1.0])
    with pytest.raises(TaskCancelled):
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: True)
    assert calls == []
    assert fake.creation_count == 0


def test_cancel_between_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["first", "second"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", texts=["first", "second"], durations=[1.0, 1.0]
    )
    state = {"cancelled": False}
    progress: list[float] = []

    def on_progress(value: float) -> None:
        progress.append(value)
        if value >= 0.5:
            state["cancelled"] = True

    with pytest.raises(TaskCancelled):
        provider.transcribe(
            tmp_path / "a.mp3", None, on_progress, lambda: state["cancelled"]
        )
    assert progress == [0.5]
    assert len(fake.recognizers[0].streams) == 1


def test_recognizer_created_once_and_reused_across_transcribes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["a", "b"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir,
        "sherpa_sense_voice",
        texts=["a", "b"],
        durations=[1.0],
        warnings=["Sherpa 模型使用 CPU 推理"],
    )
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert fake.creation_count == 1
    assert len(fake.calls["sense_voice"]) == 1
    timestamp_warnings = [w for w in provider.warnings if _APPROX_WARNING_TOKEN in w]
    assert len(timestamp_warnings) == 1
    assert provider.warnings.count("Sherpa 模型使用 CPU 推理") == 1


def test_sense_voice_recognizer_cache_keyed_by_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["一", "二", "三"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_sense_voice", durations=[1.0]
    )
    first = provider.transcribe(tmp_path / "a.mp3", "zh-CN", lambda _: None, lambda: False)
    second = provider.transcribe(tmp_path / "a.mp3", "en-US", lambda _: None, lambda: False)
    third = provider.transcribe(tmp_path / "a.mp3", "zh", lambda _: None, lambda: False)
    assert fake.creation_count == 2
    assert [call["language"] for call in fake.calls["sense_voice"]] == ["zh", "en"]
    assert first and second and third


@pytest.mark.parametrize(
    ("kind", "family"),
    [
        ("sherpa_x_asr", "transducer"),
        ("sherpa_qwen3_asr", "qwen3_asr"),
    ],
)
def test_language_independent_kinds_reuse_recognizer_across_languages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    family: str,
) -> None:
    model_dir = make_model_files(tmp_path / "model", kind)
    fake = FakeSherpa(["first", "second"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(model_dir, kind, durations=[1.0])
    provider.transcribe(tmp_path / "a.mp3", "en", lambda _: None, lambda: False)
    provider.transcribe(tmp_path / "a.mp3", "zh", lambda _: None, lambda: False)
    assert fake.creation_count == 1
    assert len(fake.calls[family]) == 1


def test_recognizer_creation_is_thread_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["ok"], delay=0.05)
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_sense_voice", texts=["ok"], durations=[1.0]
    )
    barrier = threading.Barrier(4)
    results: list[Any] = []

    def worker() -> None:
        barrier.wait()
        results.append(provider._get_recognizer())

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert fake.creation_count == 1
    assert len(results) == 4
    assert all(result is results[0] for result in results)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 2), (0, 2), (-3, 2), (8, 8), (64, 64), (100, MAX_NUM_THREADS)],
)
def test_num_threads_normalized_and_passed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    value: int | None,
    expected: int,
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir,
        "sherpa_sense_voice",
        texts=["ok"],
        durations=[1.0],
        num_threads=value,
    )
    assert provider.num_threads == expected
    provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert fake.calls["sense_voice"][0]["num_threads"] == expected


def test_decode_error_is_wrapped_and_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    secret = "sk-secret1234567890abcdef"
    fake = FakeSherpa(["x"], error=RuntimeError(f"boom api_key={secret}"))
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_x_asr", texts=["x"], durations=[1.0]
    )
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert "本地 ASR 识别失败" in excinfo.value.message
    detail = excinfo.value.detail or ""
    assert secret not in detail
    assert "[REDACTED]" in detail


def test_recognizer_init_error_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_sense_voice")
    fake = FakeSherpa(["ok"], init_error=RuntimeError("init boom"))
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "sherpa_sense_voice", texts=["ok"], durations=[1.0]
    )
    with pytest.raises(AsrError) as excinfo:
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
    assert "初始化" in excinfo.value.message
    assert "init boom" in (excinfo.value.detail or "")


def test_unknown_kind_fails_clearly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_dir = make_model_files(tmp_path / "model", "sherpa_x_asr")
    fake = FakeSherpa(["ok"])
    fake.install(monkeypatch)
    provider, _calls = _build_provider(
        model_dir, "unsupported_kind", texts=["ok"], durations=[1.0]
    )
    with pytest.raises(AsrError):
        provider.transcribe(tmp_path / "a.mp3", None, lambda _: None, lambda: False)
