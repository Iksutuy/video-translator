"""Request/response schemas for the HTTP API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from vidtrans.domain.options import TaskOptions


class ParseRequest(BaseModel):
    """URL submitted for metadata parsing."""

    url: str = Field(min_length=1, max_length=2048)


class TaskCreateRequest(BaseModel):
    """Create a task from a source URL and optional options."""

    url: str = Field(min_length=1, max_length=2048)
    options: TaskOptions | None = None


class SettingsUpdateRequest(BaseModel):
    """Update one or more provider configs."""

    providers: dict[str, dict] = Field(default_factory=dict)


class ProviderTestRequest(BaseModel):
    """Test a configured provider."""

    provider: Literal["llm", "asr_cloud", "tts_cloud", "upload", "local_asr"]


class LoginRequest(BaseModel):
    """Single-user login payload."""

    password: str = Field(min_length=1, max_length=256)
