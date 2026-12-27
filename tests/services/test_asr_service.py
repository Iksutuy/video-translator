"""ASR mode selection tests."""

from __future__ import annotations

import pytest

from vidtrans.domain.errors import AsrUnavailableError
from vidtrans.services.asr_service import resolve_asr_mode


def test_auto_order() -> None:
    assert resolve_asr_mode("auto", cloud_configured=True, cuda_available=False) == "cloud"
    assert resolve_asr_mode("auto", cloud_configured=False, cuda_available=True) == "local_gpu"
    assert resolve_asr_mode("auto", cloud_configured=False, cuda_available=False) == "local_cpu"


def test_explicit_modes_fail_when_unavailable() -> None:
    with pytest.raises(AsrUnavailableError):
        resolve_asr_mode("cloud", cloud_configured=False, cuda_available=False)
    with pytest.raises(AsrUnavailableError):
        resolve_asr_mode("local_gpu", cloud_configured=True, cuda_available=False)
