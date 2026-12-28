"""Tests for local ASR model selection, thread settings and model leases."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

import vidtrans.services.asr_service as asr_module
from vidtrans.config import Settings
from vidtrans.domain.errors import AsrError, AsrUnavailableError, ValidationError
from vidtrans.domain.transcript import Segment
from vidtrans.runtime.models import delete_model
from vidtrans.services.asr_service import AsrService

_CLOUD_CONFIG: dict[str, Any] = {
    "provider_id": "openai",
    "api_key": "sk-cloud",
    "base_url": "https://api.openai.com/v1",
    "model": "whisper-1",
}


class _FakeSettingsService:
    """Minimal settings service exposing local_asr and asr_cloud."""

    def __init__(
        self,
        local: dict[str, Any] | None = None,
        cloud: dict[str, Any] | None = None,
    ) -> None:
        self._local = {"device": "auto", "model": "small", "compute_type": "auto"}
        self._local.update(local or {})
        self._cloud = dict(cloud if cloud is not None else _CLOUD_CONFIG)

    def get_provider(self, name: str) -> dict[str, Any]:
        if name == "local_asr":
            return dict(self._local)
        if name == "asr_cloud":
            return dict(self._cloud)
        raise KeyError(name)


class _FakeProvider:
    """Provider stub recording constructor kwargs and transcribe calls."""

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.model_name = kwargs.get("model_name")
        self.warnings = list(kwargs.get("warnings") or [])

    def transcribe(
        self,
        audio_path: Path,
        language: str | None,
        on_progress: Any,
        is_cancelled: Any,
    ) -> list[Segment]:
        on_progress(1.0)
        return [Segment(0, 1000, "ok")]


def _install_provider(
    monkeypatch: pytest.MonkeyPatch,
    attr_name: str,
    *,
    events: list[tuple[Any, ...]] | None = None,
    fail: BaseException | None = None,
) -> list[_FakeProvider]:
    created: list[_FakeProvider] = []

    class FakeProvider(_FakeProvider):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            created.append(self)
            if events is not None:
                events.append(("build", kwargs.get("model_name")))

        def transcribe(
            self,
            audio_path: Path,
            language: str | None,
            on_progress: Any,
            is_cancelled: Any,
        ) -> list[Segment]:
            if events is not None:
                events.append(("transcribe",))
            if fail is not None:
                raise fail
            return super().transcribe(audio_path, language, on_progress, is_cancelled)

    monkeypatch.setattr(asr_module, attr_name, FakeProvider)
    return created


def _install_lease(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[Any, ...]]
) -> None:
    @contextmanager
    def fake_lease(settings: Settings, name: str):
        events.append(("lease_enter", name))
        try:
            yield
        finally:
            events.append(("lease_exit", name))

    monkeypatch.setattr(asr_module, "model_lease", fake_lease)


def _service(
    settings: Settings,
    local: dict[str, Any] | None = None,
    *,
    cloud: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AsrService:
    return AsrService(
        settings,
        _FakeSettingsService(local=local, cloud=cloud),  # type: ignore[arg-type]
        **kwargs,
    )


def test_whisper_installed_uses_managed_path_and_threads(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created = _install_provider(monkeypatch, "FasterWhisperProvider")
    managed = tmp_path / "managed-small"
    seen: list[str] = []

    def fake_installed(settings_arg: Settings, name: str) -> Path | None:
        seen.append(name)
        return managed if name == "small" else None

    monkeypatch.setattr(asr_module, "installed_model_path", fake_installed)
    service = _service(settings, {"model": "small", "cpu_threads": 4})
    provider = service.build_provider("local_cpu")

    assert provider is created[0]
    kwargs = provider.kwargs
    assert kwargs["model_name"] == str(managed)
    assert kwargs["model_dir"] == settings.models_dir / "whisper"
    assert kwargs["device"] == "cpu"
    assert kwargs["compute_type"] == "auto"
    assert kwargs["cpu_threads"] == 4
    assert seen == ["small"]


@pytest.mark.parametrize(
    ("cpu_threads", "expected"),
    [
        (None, None),
        (0, None),
        (-3, None),
        ("bad", None),
        ("12", 12),
        (7, 7),
        (99, 64),
    ],
)
def test_whisper_cpu_threads_clamped_and_only_positive_passed(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    cpu_threads: Any,
    expected: int | None,
) -> None:
    created = _install_provider(monkeypatch, "FasterWhisperProvider")
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    local: dict[str, Any] = {"model": "small"}
    if cpu_threads is not None:
        local["cpu_threads"] = cpu_threads
    service = _service(settings, local)
    provider = service.build_provider("local_cpu")
    assert provider is created[0]
    assert provider.kwargs["model_name"] == "small"
    if expected is None:
        assert "cpu_threads" not in provider.kwargs
    else:
        assert provider.kwargs["cpu_threads"] == expected


def test_unknown_local_model_raises_clear_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _install_provider(monkeypatch, "FasterWhisperProvider")
    monkeypatch.setattr(
        asr_module,
        "installed_model_path",
        lambda _s, _n: (_ for _ in ()).throw(AssertionError("must not resolve model")),
    )
    service = _service(settings, {"model": "does-not-exist"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service.build_provider("local_cpu")
    assert excinfo.value.message == "未知的本地 ASR 模型: does-not-exist"
    assert created == []

    service_ok = _service(settings, {"model": "small"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service_ok.build_provider("local_cpu", "bogus")
    assert "未知的本地 ASR 模型: bogus" in excinfo.value.message
    assert created == []


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("x-asr-zh-en", "sherpa_x_asr"),
        ("sensevoice-small", "sherpa_sense_voice"),
        ("qwen3-asr-0.6b", "sherpa_qwen3_asr"),
    ],
)
def test_sherpa_model_selection_per_kind(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    name: str,
    kind: str,
) -> None:
    created = _install_provider(monkeypatch, "SherpaAsrProvider")
    model_path = tmp_path / name
    seen: list[str] = []
    monkeypatch.setattr(
        asr_module,
        "installed_model_path",
        lambda _s, model_name: seen.append(model_name) or model_path,
    )
    service = _service(settings, {"model": name, "cpu_threads": 6})
    provider = service.build_provider("local_cpu")
    assert provider is created[0]
    kwargs = provider.kwargs
    assert kwargs["model_name"] == name
    assert kwargs["model_path"] == model_path
    assert kwargs["kind"] == kind
    assert kwargs["ffmpeg_path"] == settings.ffmpeg_path
    assert kwargs["num_threads"] == 6
    assert kwargs["warnings"] == []
    assert seen == [name]


def test_model_override_selects_sherpa_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created = _install_provider(monkeypatch, "SherpaAsrProvider")
    model_path = tmp_path / "sensevoice-model"
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: model_path)
    service = _service(settings, {"model": "small", "cpu_threads": "8"})
    provider = service.build_provider("local_cpu", "sensevoice-small")
    assert provider is created[0]
    kwargs = provider.kwargs
    assert kwargs["model_name"] == "sensevoice-small"
    assert kwargs["model_path"] == model_path
    assert kwargs["kind"] == "sherpa_sense_voice"
    assert kwargs["num_threads"] == 8


def test_sherpa_local_gpu_warns_cpu_inference(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created = _install_provider(monkeypatch, "SherpaAsrProvider")
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: tmp_path / "m")
    service = _service(settings, {"model": "sensevoice-small"})
    provider = service.build_provider("local_gpu")
    assert provider is created[0]
    assert provider.kwargs["warnings"] == ["Sherpa 模型使用 CPU 推理"]
    assert "device" not in provider.kwargs


def test_sherpa_uninstalled_raises_actionable_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = _install_provider(monkeypatch, "SherpaAsrProvider")
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    service = _service(settings, {"model": "qwen3-asr-0.6b"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service.build_provider("local_cpu")
    message = excinfo.value.message
    assert "qwen3-asr-0.6b" in message
    assert "未安装" in message
    assert "设置 → 运行环境" in message or "下载" in message
    assert created == []


def test_transcribe_holds_lease_during_build_and_run(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    _install_provider(monkeypatch, "FasterWhisperProvider", events=events)
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    _install_lease(monkeypatch, events)
    service = _service(settings, {"model": "small"})
    result = service.transcribe(
        tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
    )
    assert events == [
        ("lease_enter", "small"),
        ("build", "small"),
        ("transcribe",),
        ("lease_exit", "small"),
    ]
    assert result.mode == "local_cpu"
    assert result.segments == [Segment(0, 1000, "ok")]


def test_transcribe_leases_resolved_model_override(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    _install_provider(monkeypatch, "FasterWhisperProvider", events=events)
    managed = tmp_path / "managed-tiny"
    monkeypatch.setattr(
        asr_module,
        "installed_model_path",
        lambda _s, name: managed if name == "tiny" else None,
    )
    _install_lease(monkeypatch, events)
    service = _service(settings, {"model": "small"})
    service.transcribe(
        tmp_path / "a.mp3",
        None,
        "local_cpu",
        lambda _: None,
        lambda: False,
        model="tiny",
    )
    assert events == [
        ("lease_enter", "tiny"),
        ("build", str(managed)),
        ("transcribe",),
        ("lease_exit", "tiny"),
    ]


def test_transcribe_releases_lease_when_build_fails(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    _install_lease(monkeypatch, events)
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    service = _service(settings, {"model": "sensevoice-small"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service.transcribe(
            tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
        )
    assert "未安装" in excinfo.value.message
    assert events == [
        ("lease_enter", "sensevoice-small"),
        ("lease_exit", "sensevoice-small"),
    ]


def test_transcribe_releases_lease_on_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    _install_provider(
        monkeypatch,
        "FasterWhisperProvider",
        events=events,
        fail=AsrError("识别失败"),
    )
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    _install_lease(monkeypatch, events)
    service = _service(settings, {"model": "small"})
    with pytest.raises(AsrError):
        service.transcribe(
            tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
        )
    assert events == [
        ("lease_enter", "small"),
        ("build", "small"),
        ("transcribe",),
        ("lease_exit", "small"),
    ]


def test_lease_contention_maps_to_unavailable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created = _install_provider(monkeypatch, "FasterWhisperProvider")

    class BusyLease:
        def __enter__(self) -> None:
            raise ValidationError("模型正在使用或被其他任务占用，请稍后重试")

        def __exit__(self, *exc_info: object) -> bool:
            return False

    monkeypatch.setattr(asr_module, "model_lease", lambda _s, _n: BusyLease())
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    service = _service(settings, {"model": "small"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service.transcribe(
            tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
        )
    assert "small" in excinfo.value.message
    assert "模型正在使用" in excinfo.value.message
    assert created == []


def test_transcribe_real_model_lease_contention_maps_to_unavailable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings.ensure_dirs()
    created = _install_provider(monkeypatch, "FasterWhisperProvider")
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: None)
    service = _service(settings, {"model": "small"})
    with (
        asr_module.model_lease(settings, "small"),
        pytest.raises(AsrUnavailableError) as excinfo,
    ):
        service.transcribe(
            tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
        )
    assert "small" in excinfo.value.message
    assert "正在使用" in excinfo.value.message
    assert created == []


def test_transcribe_rejects_unknown_local_model_before_lease(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    created = _install_provider(monkeypatch, "FasterWhisperProvider")

    def fail_lease(settings_arg: Settings, name: str) -> Any:
        raise AssertionError("lease must not be acquired for unknown models")

    monkeypatch.setattr(asr_module, "model_lease", fail_lease)
    service = _service(settings, {"model": "missing-model"})
    with pytest.raises(AsrUnavailableError) as excinfo:
        service.transcribe(
            tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
        )
    assert "未知的本地 ASR 模型: missing-model" in excinfo.value.message
    assert created == []


def test_transcribe_sherpa_local_gpu_includes_cpu_warning(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    _install_provider(monkeypatch, "SherpaAsrProvider", events=events)
    monkeypatch.setattr(asr_module, "installed_model_path", lambda _s, _n: tmp_path / "m")
    _install_lease(monkeypatch, events)
    service = _service(
        settings, {"model": "sensevoice-small"}, cuda_detector=lambda: True
    )
    result = service.transcribe(
        tmp_path / "a.mp3", None, "local_gpu", lambda _: None, lambda: False
    )
    assert result.mode == "local_gpu"
    assert "Sherpa 模型使用 CPU 推理" in result.warnings
    assert events == [
        ("lease_enter", "sensevoice-small"),
        ("build", "sensevoice-small"),
        ("transcribe",),
        ("lease_exit", "sensevoice-small"),
    ]


def test_transcribe_leases_same_model_it_builds_when_settings_change(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings.ensure_dirs()

    class ChangingSettingsService:
        def __init__(self) -> None:
            self.local_calls = 0

        def get_provider(self, name: str) -> dict[str, Any]:
            if name == "local_asr":
                self.local_calls += 1
                model = "small" if self.local_calls == 1 else "tiny"
                return {"device": "auto", "model": model, "compute_type": "auto"}
            if name == "asr_cloud":
                return dict(_CLOUD_CONFIG)
            raise KeyError(name)

    built: list[Any] = []

    class FakeWhisper:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.warnings: list[str] = []
            built.append(self)

        def transcribe(
            self,
            audio_path: Path,
            language: str | None,
            on_progress: Any,
            is_cancelled: Any,
        ) -> list[Segment]:
            with pytest.raises(ValidationError):
                delete_model(settings, "small")
            delete_model(settings, "tiny")
            return [Segment(0, 1000, "ok")]

    monkeypatch.setattr(asr_module, "FasterWhisperProvider", FakeWhisper)
    (settings.models_dir / "whisper" / "small").mkdir(parents=True, exist_ok=True)
    (settings.models_dir / "whisper" / "tiny").mkdir(parents=True, exist_ok=True)
    settings_service = ChangingSettingsService()
    service = AsrService(settings, settings_service)  # type: ignore[arg-type]
    result = service.transcribe(
        tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
    )
    assert settings_service.local_calls >= 2
    assert built[0].kwargs["model_name"] == "small"
    assert result.mode == "local_cpu"
    assert (settings.models_dir / "whisper" / "small").exists()
    assert not (settings.models_dir / "whisper" / "tiny").exists()


def test_cloud_transcribe_ignores_task_model_override(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, Any] = {}
    provider = _FakeProvider()

    def fake_build_asr_provider(config: dict[str, Any], **kwargs: Any) -> _FakeProvider:
        captured.update(config)
        return provider

    monkeypatch.setattr(asr_module, "build_asr_provider", fake_build_asr_provider)
    service = _service(settings, {"model": "small"})
    result = service.transcribe(
        tmp_path / "a.mp3",
        None,
        "cloud",
        lambda _: None,
        lambda: False,
        model="sensevoice-small",
    )
    assert result.mode == "cloud"
    assert captured["model"] == "whisper-1"
    assert captured["model"] != "sensevoice-small"


def test_cloud_transcribe_skips_local_validation_and_lease(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail_lease(settings_arg: Settings, name: str) -> Any:
        raise AssertionError("cloud must not acquire a model lease")

    def fail_installed(settings_arg: Settings, name: str) -> Any:
        raise AssertionError("cloud must not inspect local models")

    monkeypatch.setattr(asr_module, "model_lease", fail_lease)
    monkeypatch.setattr(asr_module, "installed_model_path", fail_installed)
    provider = _FakeProvider()
    service = AsrService(
        settings,
        _FakeSettingsService(local={"model": "unknown-local"}),  # type: ignore[arg-type]
        provider_factory=lambda mode: provider,
    )
    result = service.transcribe(
        tmp_path / "a.mp3",
        None,
        "cloud",
        lambda _: None,
        lambda: False,
        model="unknown-local",
    )
    assert result.mode == "cloud"
    assert result.segments == [Segment(0, 1000, "ok")]
    assert service.build_provider("cloud", "unknown-local") is provider


def test_provider_factory_bypasses_local_provider_creation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = _FakeProvider()
    monkeypatch.setattr(
        asr_module,
        "installed_model_path",
        lambda _s, _n: (_ for _ in ()).throw(AssertionError("must not inspect")),
    )
    service = AsrService(
        settings,
        _FakeSettingsService(local={"model": "custom-hook-model"}),  # type: ignore[arg-type]
        provider_factory=lambda mode: sentinel,
    )
    assert service.build_provider("local_cpu") is sentinel


def test_transcribe_provider_factory_hook_still_runs_lease(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[tuple[Any, ...]] = []
    sentinel = _FakeProvider()
    _install_lease(monkeypatch, events)
    monkeypatch.setattr(
        asr_module,
        "installed_model_path",
        lambda _s, _n: (_ for _ in ()).throw(AssertionError("must not inspect")),
    )
    service = AsrService(
        settings,
        _FakeSettingsService(local={"model": "small"}),  # type: ignore[arg-type]
        provider_factory=lambda mode: sentinel,
    )
    result = service.transcribe(
        tmp_path / "a.mp3", None, "local_cpu", lambda _: None, lambda: False
    )
    assert result.mode == "local_cpu"
    assert events == [("lease_enter", "small"), ("lease_exit", "small")]
