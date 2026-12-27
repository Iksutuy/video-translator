"""Symmetric encryption for provider credentials and cookies."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from vidtrans.config import Settings


class SecretStoreError(Exception):
    """Raised when a stored secret cannot be decrypted."""


class SecretStore:
    """Fernet wrapper used by settings and cookie storage."""

    def __init__(self, key: str | bytes) -> None:
        key_bytes = key.encode("utf-8") if isinstance(key, str) else key
        try:
            self._fernet = Fernet(key_bytes)
        except Exception as exc:  # noqa: BLE001 - surface a clear configuration error
            raise SecretStoreError("invalid secret key for Fernet encryption") from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> SecretStore:
        """Create a store from the application secret key."""

        return cls(settings.resolve_secret_key())

    def encrypt(self, value: str) -> str:
        """Encrypt a UTF-8 string into an ASCII token."""

        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        """Decrypt a token produced by :meth:`encrypt`."""

        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeError) as exc:
            raise SecretStoreError("stored secret could not be decrypted") from exc
