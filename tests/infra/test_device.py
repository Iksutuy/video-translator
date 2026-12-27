"""Encoder parsing tests."""

from __future__ import annotations

from vidtrans.infra.device import parse_encoder_listing


def test_parse_encoder_listing() -> None:
    text = """
 V....D h264_nvenc          NVIDIA NVENC H.264 encoder
 V....D h264_videotoolbox   VideoToolbox H.264 Encoder
 V....D h264_qsv            Intel QSV H.264
"""
    assert parse_encoder_listing(text) == {"h264_nvenc", "h264_videotoolbox"}


def test_non_hardware_encoders_ignored() -> None:
    assert parse_encoder_listing(" V..... libx264   H.264") == set()
