"""Structured application errors with stable codes for the API."""

from __future__ import annotations


class VidtransError(Exception):
    """Base error that is safe to show to the user."""

    code = "internal_error"
    retryable = False

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.detail:
            payload["detail"] = self.detail
        return payload


class ConfigError(VidtransError):
    code = "config_error"


class ValidationError(VidtransError):
    code = "validation_error"


class UnsafeUrlError(ValidationError):
    code = "unsafe_url"


class DownloadError(VidtransError):
    code = "download_error"
    retryable = True


class BotCheckError(DownloadError):
    code = "bot_check"
    retryable = False


class LoginRequiredError(DownloadError):
    code = "login_required"
    retryable = False


class AsrError(VidtransError):
    code = "asr_error"


class AsrUnavailableError(AsrError):
    code = "asr_unavailable"


class TranslationError(VidtransError):
    code = "translation_error"


class TtsError(VidtransError):
    code = "tts_error"


class RenderError(VidtransError):
    code = "render_error"


class UploadError(VidtransError):
    code = "upload_error"


class TaskCancelled(VidtransError):
    code = "cancelled"
    retryable = True


class NotFoundError(VidtransError):
    code = "not_found"


class AuthError(VidtransError):
    code = "unauthorized"
