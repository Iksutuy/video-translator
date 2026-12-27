"""Secret store tests."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from vidtrans.infra.secrets import SecretStore, SecretStoreError


def test_round_trip() -> None:
    store = SecretStore(Fernet.generate_key())
    token = store.encrypt("sk-secret")
    assert token != "sk-secret"
    assert store.decrypt(token) == "sk-secret"


def test_wrong_key_fails() -> None:
    store = SecretStore(Fernet.generate_key())
    token = store.encrypt("value")
    other = SecretStore(Fernet.generate_key())
    with pytest.raises(SecretStoreError):
        other.decrypt(token)


def test_invalid_key_rejected() -> None:
    with pytest.raises(SecretStoreError):
        SecretStore("not-a-key")
