"""Translation orchestration: model selection, caching and cue fitting."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from typing import Any

from vidtrans.config import Settings
from vidtrans.domain.errors import TranslationError
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.providers.translation.base import PROMPT_VERSION, TranslationRequest, Translator
from vidtrans.providers.translation.openai_compat import OpenAiCompatibleTranslator
from vidtrans.services.settings_service import SettingsService
from vidtrans.subtitles.fit import fit_translated_cues
from vidtrans.subtitles.text import DisplayLimits, limits_for_language


def translation_cache_key(request: TranslationRequest, text: str) -> str:
    """Stable cache key including model, prompt version, languages and glossary."""

    payload = {
        "model": request.model,
        "prompt": request.prompt_version,
        "target": request.target_language,
        "source": request.source_language or "",
        "glossary": request.glossary,
        "text": text,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class TranslationService:
    """Translate cues with cache and reflow for subtitle display."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        settings_service: SettingsService | None = None,
        cache: Any | None = None,
        provider: Translator | None = None,
        client_factory: Callable[..., Any] | None = None,
        limits_factory: Callable[[str | None], DisplayLimits] = limits_for_language,
    ) -> None:
        self._settings = settings
        self._settings_service = settings_service
        self._cache = cache
        self._provider = provider
        self._client_factory = client_factory
        self._limits_factory = limits_factory

    def _build_provider(self, json_mode: bool) -> Translator:
        if self._provider is not None:
            return self._provider
        if self._settings_service is None:
            raise TranslationError("未配置翻译服务")
        config = self._settings_service.get_provider("llm")
        if not (config.get("base_url") and config.get("api_key") and config.get("model")):
            raise TranslationError("尚未配置 LLM（base_url / api_key / model）")
        if self._client_factory is not None:
            client = self._client_factory(
                api_key=config["api_key"],
                base_url=config["base_url"],
                timeout=config.get("timeout_s", 120),
            )
        else:
            from openai import OpenAI

            client = OpenAI(
                api_key=config["api_key"],
                base_url=config["base_url"],
                timeout=config.get("timeout_s", 120),
            )
        return OpenAiCompatibleTranslator(client)

    def translate(
        self,
        cues: Sequence[Cue],
        options: TaskOptions,
        on_progress: Callable[[float], None],
    ) -> list[Cue]:
        """Translate and fit all cues; cached cues skip provider calls."""

        if not cues:
            on_progress(1.0)
            return []
        llm_config: dict[str, Any] = {}
        if self._settings_service is not None:
            llm_config = self._settings_service.get_provider("llm")
        model = options.translation_model or str(llm_config.get("model") or "")
        if not model:
            raise TranslationError("尚未配置翻译模型")
        request = TranslationRequest(
            target_language=options.target_language,
            source_language=options.source_language,
            model=model,
            glossary=options.glossary,
            json_mode=bool(llm_config.get("json_mode", True)),
            prompt_version=PROMPT_VERSION,
            max_chars=2000,
        )
        provider = self._build_provider(request.json_mode)
        translations: list[str | None] = [None] * len(cues)
        pending: list[tuple[int, Cue]] = []
        for index, cue in enumerate(cues):
            key = translation_cache_key(request, cue.text)
            cached = self._cache.get_translation(key) if self._cache is not None else None
            if cached:
                translations[index] = cached
            else:
                pending.append((index, cue))
        if pending:
            pending_cues = [cue for _, cue in pending]
            results = provider.translate(pending_cues, request, on_progress)
            if len(results) != len(pending):
                raise TranslationError("翻译服务返回的条数不一致")
            for (index, cue), text in zip(pending, results, strict=True):
                if not text or not text.strip():
                    raise TranslationError("翻译服务返回空译文", detail=f"cue {cue.index}")
                translations[index] = text.strip()
                if self._cache is not None:
                    self._cache.put_translation(translation_cache_key(request, cue.text), text.strip())
        if any(item is None for item in translations):
            raise TranslationError("翻译结果不完整")
        return fit_translated_cues(
            cues,
            [str(item) for item in translations],
            self._limits_factory(options.target_language),
        )
