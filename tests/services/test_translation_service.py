"""Translation service, cache and fitting tests."""

from __future__ import annotations

import pytest

from vidtrans.domain.errors import TranslationError
from vidtrans.domain.options import TaskOptions
from vidtrans.domain.transcript import Cue
from vidtrans.providers.translation.base import TranslationRequest
from vidtrans.services.translation_service import TranslationService, translation_cache_key
from vidtrans.subtitles.fit import FitLimits, fit_translated_cues


class FakeProvider:
    def __init__(self, result: list[str]) -> None:
        self.result = result
        self.calls = 0

    def translate(self, cues, request, on_progress):
        self.calls += 1
        on_progress(1.0)
        return self.result


class FakeCache:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get_translation(self, key: str) -> str | None:
        return self.data.get(key)

    def put_translation(self, key: str, text: str) -> None:
        self.data[key] = text


def cues(count: int = 2) -> list[Cue]:
    return [Cue(i + 1, i * 2000, i * 2000 + 1800, f"source {i}") for i in range(count)]


def test_cache_skips_provider_second_time() -> None:
    cache = FakeCache()
    provider = FakeProvider(["你好", "世界"])
    service = TranslationService(provider=provider, cache=cache)
    first = service.translate(cues(), TaskOptions(translation_model="test-model"), lambda _: None)
    assert [cue.text for cue in first] == ["你好", "世界"]
    assert provider.calls == 1
    second = service.translate(cues(), TaskOptions(translation_model="test-model"), lambda _: None)
    assert [cue.text for cue in second] == ["你好", "世界"]
    assert provider.calls == 1


def test_cache_key_changes_with_glossary() -> None:
    request = TranslationRequest("zh-CN", "en", "m")
    other = TranslationRequest("zh-CN", "en", "m", glossary="API => 接口")
    assert translation_cache_key(request, "text") != translation_cache_key(other, "text")


def test_provider_count_mismatch_fails() -> None:
    service = TranslationService(provider=FakeProvider(["only one"]), cache=FakeCache())
    with pytest.raises(TranslationError):
        service.translate(cues(2), TaskOptions(translation_model="test-model"), lambda _: None)


def test_fit_short_text_wraps_lines() -> None:
    result = fit_translated_cues(cues(1), ["你好世界"], FitLimits(max_chars_per_line=18))
    assert len(result) == 1
    assert result[0].text == "你好世界"


def test_fit_long_text_splits_and_keeps_time_bounds() -> None:
    original = Cue(1, 1000, 9000, "source")
    long_text = "这是一段非常长的翻译文本，" * 10
    result = fit_translated_cues([original], [long_text], FitLimits(max_chars_per_line=18))
    assert len(result) > 1
    assert result[0].start_ms == 1000
    assert result[-1].end_ms == 9000
    assert all(
        left.end_ms <= right.start_ms for left, right in zip(result, result[1:], strict=False)
    )
    assert "".join(cue.text.replace("\n", "") for cue in result) == long_text


def test_fit_rejects_empty_translation() -> None:
    with pytest.raises(TranslationError):
        fit_translated_cues(cues(1), [""], FitLimits())
