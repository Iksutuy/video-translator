"""Best-effort provider connectivity checks used by Settings."""

from __future__ import annotations

import importlib.util
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vidtrans.config import Settings
from vidtrans.logging import redact_text
from vidtrans.providers.upload.base import redact_secrets
from vidtrans.providers.upload.factory import (
    S3Config,
    WebDavConfig,
    build_uploader,
)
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


def test_provider(
    settings: Settings,
    service: SettingsService,
    provider: str,
    *,
    client_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run a small configured-provider check without revealing secrets."""

    try:
        if provider in {"llm", "asr_cloud", "tts_cloud"}:
            config = service.get_provider(provider)
            if not (config.get("api_key") and config.get("base_url") and config.get("model")):
                return _result(False, "base_url / api_key / model 未填写完整")
            client = _make_client(config, client_factory)
            client.models.list()
            return _result(True, "连接成功")
        if provider == "local_asr":
            config = service.get_provider("local_asr")
            if config.get("device") == "cuda" and not _cuda_available():
                return _result(False, "指定了 CUDA 但当前环境未检测到 GPU")
            if importlib.util.find_spec("faster_whisper") is None:
                return _result(False, "未安装 faster-whisper")
            return _result(True, "本地 ASR 可用（首次使用会下载模型）")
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
    except Exception as exc:  # noqa: BLE001 - surface only a short non-secret message
        try:
            secrets = service.secret_values()
        except Exception:  # noqa: BLE001 - never fail while reporting an error
            secrets = []
        message = str(exc).replace("\n", " ")
        redacted = redact_text(redact_secrets(message, secrets), secrets)
        return _result(False, f"连接失败: {redacted[:300]}")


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
