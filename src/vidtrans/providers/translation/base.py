"""Translation provider contracts."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from vidtrans.domain.transcript import Cue

PROMPT_VERSION = "v1"


@dataclass(frozen=True, slots=True)
class TranslationRequest:
    """All trusted inputs that shape one translation request."""

    target_language: str
    source_language: str | None
    model: str
    glossary: str = ""
    json_mode: bool = True
    prompt_version: str = PROMPT_VERSION
    max_chars: int = 2000


class Translator(Protocol):
    """A batch translator; every cue must be returned in order."""

    def translate(
        self,
        cues: Sequence[Cue],
        request: TranslationRequest,
        on_progress: Callable[[float], None],
    ) -> list[str]: ...
