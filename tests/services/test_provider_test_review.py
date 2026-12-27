"""Regression tests for provider connectivity test secret redaction."""

from __future__ import annotations

from pathlib import Path

from vidtrans.config import Settings
from vidtrans.services.provider_test_service import test_provider as run_provider_test


class _FailingModels:
    def __init__(self, message: str) -> None:
        self._message = message

    def list(self):
        raise RuntimeError(self._message)


class _FakeClient:
    def __init__(self, message: str) -> None:
        self.models = _FailingModels(message)


class _FakeService:
    def __init__(self, config: dict, secrets: list[str]) -> None:
        self._config = config
        self._secrets = secrets

    def get_provider(self, name: str):
        if name != "llm":
            raise KeyError(name)
        return dict(self._config)

    def secret_values(self) -> list[str]:
        return list(self._secrets)


def test_provider_error_redacts_api_key_and_url_credentials(tmp_path: Path) -> None:
    config = {
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-super-secret",
        "model": "gpt-test",
    }
    service = _FakeService(config, ["sk-super-secret"])
    message = (
        "Incorrect API key provided: sk-super-secret "
        "(POST https://alice:pw@api.example.com/v1)"
    )

    result = run_provider_test(
        Settings(data_dir=tmp_path / "data"),
        service,  # type: ignore[arg-type]
        "llm",
        client_factory=lambda **kwargs: _FakeClient(message),
    )

    assert result["ok"] is False
    assert "sk-super-secret" not in result["message"]
    assert "alice:pw" not in result["message"]
    assert "***" in result["message"]
