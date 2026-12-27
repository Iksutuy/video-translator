"""Language catalogue shared by API, ASR, translation and subtitle fitting."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Language:
    """A supported subtitle/target language."""

    code: str
    label: str
    asr_code: str
    cjk: bool = False


LANGUAGES: tuple[Language, ...] = (
    Language("zh-CN", "简体中文", "zh", True),
    Language("zh-TW", "繁体中文", "zh", True),
    Language("en", "英语", "en"),
    Language("ja", "日语", "ja", True),
    Language("ko", "韩语", "ko", True),
    Language("fr", "法语", "fr"),
    Language("de", "德语", "de"),
    Language("es", "西班牙语", "es"),
    Language("ru", "俄语", "ru"),
    Language("pt", "葡萄牙语", "pt"),
    Language("it", "意大利语", "it"),
    Language("ar", "阿拉伯语", "ar"),
    Language("tr", "土耳其语", "tr"),
    Language("hi", "印地语", "hi"),
    Language("vi", "越南语", "vi"),
    Language("th", "泰语", "th"),
    Language("id", "印尼语", "id"),
    Language("ms", "马来语", "ms"),
    Language("nl", "荷兰语", "nl"),
    Language("pl", "波兰语", "pl"),
    Language("sv", "瑞典语", "sv"),
    Language("uk", "乌克兰语", "uk"),
    Language("cs", "捷克语", "cs"),
    Language("hu", "匈牙利语", "hu"),
    Language("ro", "罗马尼亚语", "ro"),
    Language("el", "希腊语", "el"),
    Language("he", "希伯来语", "he"),
    Language("fa", "波斯语", "fa"),
)

_BY_CODE = {language.code: language for language in LANGUAGES}
_BY_ASR = {language.asr_code: language for language in LANGUAGES}


def language_label(code: str) -> str:
    """Return the display label for a language code."""

    return _BY_CODE[code].label if code in _BY_CODE else code


def language_options() -> list[dict[str, str]]:
    """Return language options for the API and frontend."""

    return [{"code": language.code, "label": language.label} for language in LANGUAGES]


def is_supported_language(code: str) -> bool:
    """Return whether a language code is supported."""

    return code in _BY_CODE


def asr_language_code(code: str | None) -> str | None:
    """Map a subtitle language code to the ASR language code."""

    if not code:
        return None
    language = _BY_CODE.get(code)
    if language:
        return language.asr_code
    if code in _BY_ASR:
        return code
    return None


def is_cjk_language(code: str | None) -> bool:
    """Return whether the language uses CJK-style short subtitle lines."""

    if not code:
        return False
    language = _BY_CODE.get(code)
    return bool(language and language.cjk)
