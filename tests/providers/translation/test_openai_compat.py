"""Translation prompt/provider tests."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from vidtrans.domain.errors import TranslationError
from vidtrans.domain.transcript import Cue
from vidtrans.providers.translation.base import TranslationRequest
from vidtrans.providers.translation.openai_compat import OpenAiCompatibleTranslator
from vidtrans.providers.translation.prompts import (
    build_messages,
    build_system_prompt,
    chunk_cues,
    parse_translation_payload,
)


def make_cues(count: int = 2) -> list[Cue]:
    return [Cue(i + 1, i * 2000, i * 2000 + 1800, f"source {i}") for i in range(count)]


def make_request(**kwargs) -> TranslationRequest:
    return TranslationRequest(target_language="zh-CN", source_language="en", model="m", **kwargs)


def test_prompt_keeps_cue_text_out_of_system_prompt() -> None:
    request = make_request(glossary="API => 接口")
    system = build_system_prompt(request)
    messages = build_messages(make_cues(1), request)
    assert "接口" in system
    assert "source 0" not in system
    assert "source 0" in messages[1]["content"]
    payload = json.loads(messages[1]["content"])
    assert payload["cues"] == [{"id": 1, "text": "source 0"}]


def test_parse_strict_ids() -> None:
    raw = '```json\n{"translations":[{"id":1,"text":"你好"},{"id":2,"text":"世界"}]}\n```'
    assert parse_translation_payload(raw, [1, 2]) == {1: "你好", 2: "世界"}
    with pytest.raises(ValueError):
        parse_translation_payload('{"translations":[{"id":1,"text":"x"}]}', [1, 2])
    with pytest.raises(ValueError):
        parse_translation_payload('{"translations":[{"id":1,"text":""}]}', [1])
    with pytest.raises(ValueError):
        parse_translation_payload(
            '{"translations":[{"id":1,"text":"a"},{"id":1,"text":"b"}]}', [1]
        )


def test_chunking() -> None:
    cues = make_cues(5)
    chunks = chunk_cues(cues, max_chars=20)
    assert [len(chunk) for chunk in chunks] == [2, 2, 1]


class FakeCompletions:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=item))]
        )


class FakeClient:
    def __init__(self, responses) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))


def test_translates_and_retries_invalid_json() -> None:
    valid = json.dumps({"translations": [{"id": 1, "text": "你好"}, {"id": 2, "text": "世界"}]})
    client = FakeClient(["not json", valid])
    provider = OpenAiCompatibleTranslator(client, sleep=lambda _: None)
    progress: list[float] = []
    result = provider.translate(make_cues(2), make_request(), progress.append)
    assert result == ["你好", "世界"]
    assert progress == [1.0]
    assert len(client.chat.completions.calls) == 2
    assert client.chat.completions.calls[0]["response_format"] == {"type": "json_object"}


def test_invalid_json_exhausts_retries() -> None:
    client = FakeClient(["bad", "bad", "bad"])
    provider = OpenAiCompatibleTranslator(client, attempts=3, sleep=lambda _: None)
    with pytest.raises(TranslationError):
        provider.translate(make_cues(2), make_request(), lambda _: None)


def test_api_retry_429() -> None:
    class RateLimit(Exception):
        status_code = 429

    valid = json.dumps({"translations": [{"id": 1, "text": "你好"}]})
    client = FakeClient([RateLimit("slow"), valid])
    provider = OpenAiCompatibleTranslator(client, sleep=lambda _: None)
    assert provider.translate(make_cues(1), make_request(), lambda _: None) == ["你好"]


def test_json_mode_400_falls_back() -> None:
    class BadRequest(Exception):
        status_code = 400

    valid = json.dumps({"translations": [{"id": 1, "text": "你好"}]})
    client = FakeClient([BadRequest("response_format unsupported"), valid])
    provider = OpenAiCompatibleTranslator(client, sleep=lambda _: None)
    assert provider.translate(make_cues(1), make_request(), lambda _: None) == ["你好"]
    calls = client.chat.completions.calls
    assert "response_format" in calls[0]
    assert "response_format" not in calls[1]
