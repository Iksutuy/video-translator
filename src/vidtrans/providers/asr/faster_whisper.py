"""Local faster-whisper provider (CPU or optional NVIDIA CUDA)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vidtrans.domain.errors import AsrError, AsrUnavailableError, TaskCancelled
from vidtrans.domain.transcript import Segment, Word
from vidtrans.infra.device import detect_cuda


class FasterWhisperProvider:
    """Lazy-loading wrapper around ``faster_whisper.WhisperModel``."""

    def __init__(
        self,
        model_name: str = "small",
        device: str = "auto",
        compute_type: str = "auto",
        *,
        model_factory: Callable[..., Any] | None = None,
        cuda_detector: Callable[[], bool] = detect_cuda,
        model_dir: str | Path | None = None,
        cpu_threads: int | None = None,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type
        self._model_factory = model_factory
        self._cuda_detector = cuda_detector
        self._model_dir = str(model_dir) if model_dir else None
        self._cpu_threads = cpu_threads if cpu_threads and cpu_threads > 0 else None
        self._model: Any | None = None
        self._model_lock = threading.Lock()
        self.warnings: list[str] = []

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model

            cuda = bool(self._cuda_detector())
            if self.device == "cuda" and not cuda:
                raise AsrUnavailableError("未检测到可用的 CUDA 设备，请改用云 ASR 或本地 CPU")
            use_cuda = self.device == "cuda" or (self.device == "auto" and cuda)
            if self.device == "auto" and not cuda:
                use_cuda = False
            device_name = "cuda" if use_cuda else "cpu"
            if self.compute_type == "auto":
                compute_type = "float16" if use_cuda else "int8"
            else:
                compute_type = self.compute_type

            factory = self._model_factory
            if factory is None:
                try:
                    from faster_whisper import WhisperModel
                except Exception as exc:  # noqa: BLE001
                    raise AsrUnavailableError("未安装 faster-whisper，请运行 uv sync") from exc
                factory = WhisperModel

            def build(dev: str, ctype: str) -> Any:
                kwargs: dict[str, Any] = {
                    "device": dev,
                    "compute_type": ctype,
                }
                if self._model_dir:
                    kwargs["download_root"] = self._model_dir
                if self._cpu_threads:
                    kwargs["cpu_threads"] = self._cpu_threads
                return factory(self.model_name, **kwargs)

            try:
                self._model = build(device_name, compute_type)
            except Exception as exc:  # noqa: BLE001
                if self.device == "auto" and device_name == "cuda":
                    self.warnings.append("CUDA 模型加载失败，已回退到 CPU int8")
                    try:
                        self._model = build("cpu", "int8")
                    except Exception as cpu_exc:  # noqa: BLE001
                        raise AsrUnavailableError(
                            "本地 ASR 模型加载失败", detail=str(cpu_exc)
                        ) from cpu_exc
                else:
                    raise AsrUnavailableError(
                        "本地 ASR 模型加载失败", detail=str(exc)
                    ) from exc
        return self._model

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Callable[[float], None],
        is_cancelled: Callable[[], bool],
    ) -> list[Segment]:
        if is_cancelled():
            raise TaskCancelled("ASR 已取消")
        model = self._load_model()
        try:
            raw_segments, info = model.transcribe(
                str(audio_path),
                language=language,
                vad_filter=True,
                word_timestamps=True,
                beam_size=5,
            )
        except Exception as exc:  # noqa: BLE001
            raise AsrError("本地 ASR 识别失败", detail=str(exc)) from exc

        duration = getattr(info, "duration", None)
        result: list[Segment] = []
        for raw in raw_segments:
            if is_cancelled():
                raise TaskCancelled("ASR 已取消")
            text = str(getattr(raw, "text", "") or "").strip()
            start = float(getattr(raw, "start", 0.0) or 0.0)
            end = float(getattr(raw, "end", start) or start)
            if not text:
                continue
            words: list[Word] = []
            for raw_word in getattr(raw, "words", None) or []:
                word_text = str(getattr(raw_word, "word", "") or "").strip()
                if not word_text:
                    continue
                ws = int(round(float(getattr(raw_word, "start", start)) * 1000))
                we = int(round(float(getattr(raw_word, "end", end)) * 1000))
                if we >= ws:
                    words.append(Word(word_text, ws, we))
            result.append(
                Segment(
                    int(round(start * 1000)),
                    int(round(end * 1000)),
                    text,
                    tuple(words),
                )
            )
            if duration:
                on_progress(min(1.0, max(0.0, end / float(duration))))
        if not result:
            raise AsrError("本地 ASR 没有识别到语音")
        on_progress(1.0)
        return result
