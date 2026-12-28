"""User-editable provider settings: defaults, masking and secret preservation."""

from __future__ import annotations

import copy
from typing import Any

from vidtrans.config import Settings
from vidtrans.domain.errors import ValidationError
from vidtrans.infra.repository import SettingsRepository
from vidtrans.providers.presets import (
    CAPABILITY_PRESETS,
    DEFAULT_PROVIDER_ID,
    preset_ids,
)

SECRET_MASK = "••••"

PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = {
    "llm": {
        "provider_id": DEFAULT_PROVIDER_ID,
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "",
        "json_mode": True,
        "timeout_s": 120,
    },
    "asr_cloud": {
        "provider_id": DEFAULT_PROVIDER_ID,
        "workspace_id": "",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "whisper-1",
    },
    "tts_cloud": {
        "provider_id": DEFAULT_PROVIDER_ID,
        "workspace_id": "",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "tts-1",
        "voice_catalog": [],
        "default_voice": "alloy",
        "response_format": "mp3",
        "voice": "",
    },
    "local_asr": {
        "device": "auto",
        "model": "small",
        "compute_type": "auto",
        "cpu_threads": 0,
    },
    "upload": {
        "backend": "local",
        "local": {"root": ""},
        "s3": {
            "endpoint_url": "",
            "region": "",
            "access_key": "",
            "secret_key": "",
            "bucket": "",
            "prefix": "",
            "path_style": False,
        },
        "webdav": {
            "base_url": "",
            "username": "",
            "password": "",
            "root_path": "",
        },
    },
}

SECRET_PATHS: dict[str, set[tuple[str, ...]]] = {
    "llm": {("api_key",)},
    "asr_cloud": {("api_key",)},
    "tts_cloud": {("api_key",)},
    "upload": {
        ("s3", "secret_key"),
        ("s3", "access_key"),
        ("webdav", "password"),
    },
}
COOKIE_SITES = ("youtube", "bilibili")


class SettingsService:
    """Read/write provider configuration stored in the settings table."""

    def __init__(self, repository: SettingsRepository, settings: Settings) -> None:
        self._repository = repository
        self._settings = settings

    def _defaults(self, name: str) -> dict[str, Any]:
        defaults = copy.deepcopy(PROVIDER_DEFAULTS[name])
        if name == "upload":
            defaults["local"]["root"] = str(self._settings.output_dir)
        return defaults

    def _merge(self, name: str, stored: Any) -> dict[str, Any]:
        """Merge stored provider config over defaults and normalize preset fields.

        Legacy configs saved before presets existed keep their old values and gain
        the new ``provider_id``/``workspace_id`` defaults without touching secrets.
        """

        merged = self._defaults(name)
        if isinstance(stored, dict):
            for key, value in stored.items():
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key].update(value)
                else:
                    merged[key] = value
        if name in CAPABILITY_PRESETS:
            provider_id = merged.get("provider_id")
            if not isinstance(provider_id, str) or not provider_id.strip():
                merged["provider_id"] = DEFAULT_PROVIDER_ID
            if name in {"asr_cloud", "tts_cloud"}:
                workspace_id = merged.get("workspace_id")
                if not isinstance(workspace_id, str):
                    merged["workspace_id"] = ""
        return merged

    def get_provider(self, name: str) -> dict[str, Any]:
        """Return the decrypted provider config merged with defaults."""

        if name not in PROVIDER_DEFAULTS:
            raise KeyError(name)
        return self._merge(name, self._repository.get_json(f"provider:{name}", {}))

    def _mask(self, value: Any, secret_paths: set[tuple[str, ...]], prefix: tuple[str, ...] = ()) -> Any:
        if not isinstance(value, dict):
            return value
        masked: dict[str, Any] = {}
        for key, item in value.items():
            path = prefix + (key,)
            if path in secret_paths and item:
                masked[key] = SECRET_MASK
            elif isinstance(item, dict):
                masked[key] = self._mask(item, secret_paths, path)
            else:
                masked[key] = item
        return masked

    def public_provider(self, name: str) -> dict[str, Any]:
        """Return provider config with secrets replaced by a mask."""

        return self._mask(self.get_provider(name), SECRET_PATHS.get(name, set()))

    def public_settings(self) -> dict[str, Any]:
        """Return all provider configs (masked) plus cookie status."""

        return {
            "providers": {name: self.public_provider(name) for name in PROVIDER_DEFAULTS},
            "cookies": {
                site: {"configured": bool(self.get_cookie_text(site))} for site in COOKIE_SITES
            },
        }

    def set_provider(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update a provider config; blank or masked secrets keep existing values."""

        if name not in PROVIDER_DEFAULTS:
            raise KeyError(name)
        existing = self.get_provider(name)
        merged = self._merge(name, payload)
        if name in CAPABILITY_PRESETS and merged.get("provider_id") not in preset_ids(name):
            raise ValidationError(f"未知的 provider_id: {str(merged.get('provider_id'))[:64]}")
        for path in SECRET_PATHS.get(name, set()):
            new_value = self._get_path(merged, path)
            if new_value in (None, "", SECRET_MASK):
                existing_value = self._get_path(existing, path)
                if existing_value:
                    self._set_path(merged, path, existing_value)
        self._repository.set_json(f"provider:{name}", merged, secret=True)
        return self.public_provider(name)

    @staticmethod
    def _get_path(data: dict[str, Any], path: tuple[str, ...]) -> Any:
        current: Any = data
        for part in path:
            if not isinstance(current, dict):
                return None
            current = current.get(part)
        return current

    @staticmethod
    def _set_path(data: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
        current = data
        for part in path[:-1]:
            current = current.setdefault(part, {})
        current[path[-1]] = value

    def secret_values(self) -> list[str]:
        """Return all configured secret values for log redaction."""

        values: list[str] = []
        for name, paths in SECRET_PATHS.items():
            config = self.get_provider(name)
            for path in paths:
                value = self._get_path(config, path)
                if isinstance(value, str) and value:
                    values.append(value)
        for site in COOKIE_SITES:
            cookie = self.get_cookie_text(site)
            if cookie:
                values.append(cookie)
        return values

    def get_cookie_text(self, site: str) -> str | None:
        """Return decrypted cookie text for a site."""

        return self._repository.get_text(f"cookies.{site}")

    def set_cookie_text(self, site: str, text: str) -> None:
        """Store a cookie file encrypted."""

        self._repository.set_text(f"cookies.{site}", text, secret=True)

    def clear_cookie(self, site: str) -> None:
        self._repository.delete(f"cookies.{site}")
