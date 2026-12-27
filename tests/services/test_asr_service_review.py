"""Regression tests for ASR auto-mode CUDA fallback wiring."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from vidtrans.config import Settings


class _FakeSettingsService:
    def __init__(self, local: dict) -> None:
        self._local = local

    def get_provider(self, name: str):
        if name == "asr_cloud":
            return {"api_key": "", "model": "", "base_url": ""}
        if name == "local_asr":
            return dict(self._local)
        raise KeyError(name)


def test_auto_local_gpu_keeps_cpu_fallback_while_explicit_gpu_is_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import vidtrans.services.asr_service as asr_module

    created_devices: list[str] = []

    class FakeProvider:
        def __init__(
            self,
            model_name: str = "small",
            device: str = "cpu",
            compute_type: str = "auto",
            **kwargs,
        ) -> None:
            created_devices.append(device)
            self.warnings: list[str] = []

        def transcribe(self, audio_path, language, on_progress, is_cancelled):
            return []

    monkeypatch.setattr(asr_module, "FasterWhisperProvider", FakeProvider)
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key=Fernet.generate_key().decode(),
    )
    service = asr_module.AsrService(
        settings,
        _FakeSettingsService({"device": "auto", "model": "small", "compute_type": "auto"}),  # type: ignore[arg-type]
        cuda_detector=lambda: True,
    )

    service.transcribe(tmp_path / "a.mp3", None, "auto", lambda _: None, lambda: False)
    service.transcribe(tmp_path / "a.mp3", None, "local_gpu", lambda _: None, lambda: False)
    service.transcribe(tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False)

    assert created_devices == ["auto", "cuda", "cpu"]
