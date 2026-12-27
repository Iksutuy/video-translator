"""Validated per-task options.

Defaults are intentionally conservative: cloud providers are used when
configured, hard subtitles are produced, and TTS dubbing is off.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vidtrans.domain.languages import is_supported_language

SubtitleSource = Literal["auto", "captions", "asr"]
AsrProviderName = Literal["auto", "cloud", "local_gpu", "local_cpu"]
SubtitleMode = Literal["hard", "soft"]
DubbingMode = Literal["off", "replace", "mix"]
EncoderName = Literal["auto", "libx264", "h264_nvenc", "h264_videotoolbox"]
EncoderPreset = Literal["fast", "medium"]

STYLE_PRESET_IDS: tuple[str, ...] = ("standard", "large", "minimal")
MAX_HEIGHTS: tuple[int, ...] = (480, 720, 1080, 1440, 2160)


class TaskOptions(BaseModel):
    """Options stored as a JSON snapshot on each task."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_language: str | None = None
    target_language: str = "zh-CN"
    subtitle_source: SubtitleSource = "auto"
    asr_provider: AsrProviderName = "auto"
    asr_model: str | None = Field(default=None, max_length=128)
    translation_model: str | None = Field(default=None, max_length=128)
    glossary: str = Field(default="", max_length=10000)
    subtitle_mode: SubtitleMode = "hard"
    style_preset: str = "standard"
    encoder: EncoderName = "auto"
    max_height: int = 1080
    encoder_preset: EncoderPreset = "fast"
    crf: int = Field(default=21, ge=16, le=30)
    dubbing_mode: DubbingMode = "off"
    tts_voice: str | None = Field(default=None, max_length=128)
    tts_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    tts_mix_original_volume: float = Field(default=0.15, ge=0.0, le=1.0)
    tts_max_tempo: float = Field(default=1.5, ge=1.0, le=2.0)
    tts_overlap_warn_ms: int = Field(default=200, ge=0, le=2000)
    upload_backend: Literal["local", "s3", "webdav"] | None = None
    remote_dir: str = Field(default="", max_length=256)

    @field_validator("source_language")
    @classmethod
    def _validate_source_language(cls, value: str | None) -> str | None:
        if value in (None, "", "auto"):
            return None
        if not is_supported_language(value):
            raise ValueError(f"unsupported source language: {value}")
        return value

    @field_validator("target_language")
    @classmethod
    def _validate_target_language(cls, value: str) -> str:
        if not is_supported_language(value):
            raise ValueError(f"unsupported target language: {value}")
        return value

    @field_validator("style_preset")
    @classmethod
    def _validate_style_preset(cls, value: str) -> str:
        if value not in STYLE_PRESET_IDS:
            raise ValueError(f"unsupported style preset: {value}")
        return value

    @field_validator("max_height")
    @classmethod
    def _validate_max_height(cls, value: int) -> int:
        if value not in MAX_HEIGHTS:
            raise ValueError(f"max_height must be one of {MAX_HEIGHTS}")
        return value

    @field_validator("remote_dir")
    @classmethod
    def _validate_remote_dir(cls, value: str) -> str:
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("remote_dir must not contain control characters")
        parts = [part for part in value.replace("\\", "/").split("/") if part]
        if any(part in {".", ".."} for part in parts):
            raise ValueError("remote_dir must not contain . or .. segments")
        return value

    @model_validator(mode="after")
    def _validate_language_pair(self) -> TaskOptions:
        if self.source_language and self.source_language == self.target_language:
            raise ValueError("source_language and target_language must differ")
        return self

    @classmethod
    def defaults(cls) -> TaskOptions:
        """Return the default options for a new task."""

        return cls()
