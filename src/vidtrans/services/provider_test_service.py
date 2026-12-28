"""Best-effort provider connectivity checks used by Settings."""

from __future__ import annotations

import importlib.util
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vidtrans.config import Settings
from vidtrans.domain.errors import ConfigError
from vidtrans.logging import redact_text
from vidtrans.providers.asr.factory import resolve_asr_protocol, validate_asr_config
from vidtrans.providers.tts.factory import (
    build_tts_provider,
    resolve_tts_protocol,
    validate_tts_config,
)
from vidtrans.providers.upload.base import redact_secrets
from vidtrans.providers.upload.factory import (
    S3Config,
    WebDavConfig,
    build_uploader,
)
from vidtrans.runtime.catalog import get_asr_model, model_kind
from vidtrans.runtime.models import installed_model_path
from vidtrans.services.settings_service import SettingsService


def _result(ok: bool, message: str) -> dict[str, Any]:
    return {"ok": ok, "message": message}


def _make_client(config: dict[str, Any], factory: Callable[..., Any] | None):
    if factory is not None:
        return factory(
            api_key=config.get("api_key"),
            base_url=config.get("base_url"),
            timeout=15,
        )
    from openai import OpenAI

    return OpenAI(
        api_key=config.get("api_key"),
        base_url=config.get("base_url"),
        timeout=15,
    )


def _log_event(event: str, *, level: str = "info", message: str = "", **fields: Any) -> None:
    """Best-effort structured log event; no-op when the logging helper is absent."""

    try:
        from vidtrans.logging import log_event
    except ImportError:
        return
    try:
        log_event(event, level=level, message=message, **fields)
    except Exception:  # noqa: BLE001 - logging must never break a settings test
        return


def _close_quietly(provider: Any) -> None:
    """Close a provider's owned HTTP client without masking test results."""

    close = getattr(provider, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - cleanup must not fail the check
            return


def _models_list_check(
    config: dict[str, Any], factory: Callable[..., Any] | None
) -> dict[str, Any]:
    """Check an OpenAI-compatible provider by calling ``models.list``."""

    if not (config.get("api_key") and config.get("base_url") and config.get("model")):
        return _result(False, "base_url / api_key / model 未填写完整")
    client = _make_client(config, factory)
    client.models.list()
    return _result(True, "连接成功")


def _native_asr_check(config: dict[str, Any]) -> dict[str, Any]:
    """Validate native ASR settings without claiming a transcription ran."""

    try:
        validate_asr_config(config)
    except ConfigError as exc:
        return _result(False, exc.message)
    return _result(True, "配置完整（未实际调用语音识别服务）")


def _local_asr_check(settings: Settings, config: dict[str, Any]) -> dict[str, Any]:
    """Check readiness of the configured local ASR model family.

    Whisper keeps the faster-whisper import check and auto-download message
    when no managed copy is installed; sherpa-onnx models must be installed
    and importable, and never require CUDA.
    """
    model_name = str(config.get("model") or "small")
    spec = get_asr_model(model_name)
    if spec is None:
        return _result(False, f"未知的本地 ASR 模型: {model_name}")
    kind = model_kind(model_name) or getattr(spec, "kind", "whisper")
    installed = installed_model_path(settings, model_name)
    if kind == "whisper":
        if config.get("device") == "cuda" and not _cuda_available():
            return _result(False, "指定了 CUDA 但当前环境未检测到 GPU")
        if importlib.util.find_spec("faster_whisper") is None:
            return _result(False, "未安装 faster-whisper")
        if installed is None:
            return _result(True, "本地 ASR 可用（首次使用会下载模型）")
        return _result(True, "本地 ASR 可用（模型已安装）")
    if installed is None:
        return _result(
            False, f"本地模型 {model_name} 未安装，请先在 设置 → 运行环境 下载"
        )
    if importlib.util.find_spec("sherpa_onnx") is None:
        return _result(False, "未安装 sherpa-onnx")
    return _result(True, "本地 ASR 可用（Sherpa 模型已安装，CPU 推理）")


def _native_tts_check(
    config: dict[str, Any], client_factory: Callable[..., Any] | None
) -> dict[str, Any]:
    """Synthesize a short phrase to verify a native TTS provider really works."""

    voice = str(config.get("voice") or config.get("default_voice") or "").strip()
    if not voice:
        return _result(False, "未配置 TTS 音色")
    try:
        validate_tts_config(config)
        provider = build_tts_provider(config, client_factory=client_factory)
    except ConfigError as exc:
        return _result(False, exc.message)
    try:
        audio = provider.synthesize("测试", voice, 1.0, None)
    finally:
        _close_quietly(provider)
    if not audio:
        return _result(False, "云 TTS 返回空音频")
    return _result(True, "合成成功")


def _run_provider_test(
    settings: Settings,
    service: SettingsService,
    provider: str,
    *,
    client_factory: Callable[..., Any] | None,
) -> dict[str, Any]:
    """Dispatch one provider check by capability and protocol."""

    if provider == "llm":
        return _models_list_check(service.get_provider("llm"), client_factory)
    if provider == "asr_cloud":
        config = service.get_provider("asr_cloud")
        if resolve_asr_protocol(config) != "openai":
            return _native_asr_check(config)
        return _models_list_check(config, client_factory)
    if provider == "tts_cloud":
        config = service.get_provider("tts_cloud")
        if resolve_tts_protocol(config) != "openai":
            return _native_tts_check(config, client_factory)
        return _models_list_check(config, client_factory)
    if provider == "local_asr":
        return _local_asr_check(settings, service.get_provider("local_asr"))
    if provider == "upload":
        config = service.get_provider("upload")
        backend = str(config.get("backend") or "local")
        if backend == "local":
            root = Path(str((config.get("local") or {}).get("root") or settings.output_dir))
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as handle:
                handle.write("ok")
                name = handle.name
            Path(name).unlink(missing_ok=True)
            return _result(True, "本地目录可写")
        if backend == "s3":
            s3 = config.get("s3") or {}
            s3_cfg = S3Config(
                endpoint_url=s3.get("endpoint_url") or None,
                region=s3.get("region") or None,
                access_key=str(s3.get("access_key") or ""),
                secret_key=str(s3.get("secret_key") or ""),
                bucket=str(s3.get("bucket") or ""),
                prefix=str(s3.get("prefix") or ""),
                path_style=bool(s3.get("path_style")),
            )
            uploader = build_uploader(s3_cfg)
            client = getattr(uploader, "_client", None)
            if client is None:
                return _result(True, "S3 配置有效")
            client.head_bucket(Bucket=s3_cfg.bucket)
            return _result(True, "Bucket 连接成功")
        if backend == "webdav":
            webdav = config.get("webdav") or {}
            webdav_cfg = WebDavConfig(
                base_url=str(webdav.get("base_url") or ""),
                username=str(webdav.get("username") or ""),
                password=str(webdav.get("password") or ""),
                root_path=str(webdav.get("root_path") or ""),
            )
            uploader = build_uploader(webdav_cfg)
            client = getattr(uploader, "_client", None)
            if client is None:
                return _result(True, "WebDAV 配置有效")
            root_path = "/" + str(webdav_cfg.root_path).strip("/") if webdav_cfg.root_path else "/"
            client.exists(root_path)
            return _result(True, "WebDAV 连接成功")
        return _result(False, f"未知上传后端: {backend}")
    return _result(False, f"未知 provider: {provider}")


def test_provider(
    settings: Settings,
    service: SettingsService,
    provider: str,
    *,
    client_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run a small configured-provider check without revealing secrets."""

    started = time.monotonic()
    _log_event("provider.test.start", provider=provider)
    try:
        result = _run_provider_test(settings, service, provider, client_factory=client_factory)
    except Exception as exc:  # noqa: BLE001 - surface only a short non-secret message
        try:
            secrets = service.secret_values()
        except Exception:  # noqa: BLE001 - never fail while reporting an error
            secrets = []
        message = str(exc).replace("\n", " ")
        redacted = redact_text(redact_secrets(message, secrets), secrets)
        _log_event(
            "provider.test.error",
            level="error",
            message=redacted[:300],
            provider=provider,
            error_type=type(exc).__name__,
        )
        return _result(False, f"连接失败: {redacted[:300]}")
    _log_event(
        "provider.test.end",
        provider=provider,
        ok=bool(result.get("ok")),
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return result


def _cuda_available() -> bool:
    import shutil

    if shutil.which("nvidia-smi") is None:
        return False
    import subprocess

    try:
        probe = subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=5)
        return probe.returncode == 0 and bool(probe.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False
