from __future__ import annotations

import io
import json
from http.client import IncompleteRead
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from japanese_sensei.content_builder import build_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository, build_dictionary
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.lesson_engine import ContentCurriculumEngine
from japanese_sensei.lesson_runner import LessonRunner
from japanese_sensei.model_gateway import (
    ModelFeedback,
    ModelGateway,
    ModelGatewayError,
    OllamaChatClient,
)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, model, messages, schema, *, temperature=0.0):
        self.calls.append(
            {"model": model, "messages": messages, "schema": schema, "temperature": temperature}
        )
        response = self.responses.pop(0)
        return response, {"eval_count": 12, "eval_duration": 1000000000}


def test_ollama_chat_client_streams_and_measures_first_content():
    events = [
        {"message": {"content": '{"answer":'}, "done": False},
        {"message": {"content": '"ねこ"}'}, "done": False},
        {"done": True, "eval_count": 4, "eval_duration": 500000000},
    ]
    response = io.BytesIO("\n".join(json.dumps(event) for event in events).encode())
    messages = [
        {"role": "system", "content": "system rules"},
        {"role": "user", "content": '{"level":"A0","unit_id":"vocab:neko"}'},
    ]
    schema = {"type": "object", "required": ["answer"]}
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response) as open_url:
        content, metrics = OllamaChatClient(
            options={
                "top_k": 20,
                "top_p": 0.95,
                "min_p": 0.0,
                "repeat_penalty": 1.0,
                "presence_penalty": 0.0,
            }
        ).chat("test-model", messages, schema)

    request = open_url.call_args.args[0]
    payload = json.loads(request.data)
    assert set(payload) == {
        "model",
        "messages",
        "stream",
        "format",
        "think",
        "options",
        "keep_alive",
    }
    assert payload["model"] == "test-model"
    assert payload["messages"] == messages
    assert payload["format"] == schema
    assert payload["stream"] is True
    assert payload["think"] is False
    assert payload["options"]["temperature"] == 0.0
    assert payload["options"]["num_ctx"] == 8192
    assert payload["options"]["num_predict"] == 768
    assert payload["options"]["top_k"] == 20
    assert payload["options"]["top_p"] == 0.95
    assert payload["options"]["min_p"] == 0.0
    assert payload["options"]["repeat_penalty"] == 1.0
    assert payload["options"]["presence_penalty"] == 0.0
    assert content == '{"answer":"ねこ"}'
    assert metrics["first_content_ms"] is not None
    assert metrics["eval_count"] == 4


def test_ollama_chat_client_allows_explicit_output_token_budget():
    response = io.BytesIO(
        (
            json.dumps({"message": {"content": '{"answer":"ok"}'}, "done": False})
            + "\n"
            + json.dumps({"done": True, "eval_count": 8})
        ).encode()
    )
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response) as open_url:
        OllamaChatClient(num_ctx=4096, num_predict=256).chat(
            "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
        )
    payload = json.loads(open_url.call_args.args[0].data)
    assert payload["format"] == {"type": "object"}
    assert payload["options"]["num_ctx"] == 4096
    assert payload["options"]["num_predict"] == 256


def test_ollama_chat_client_rejects_output_truncated_by_token_limit():
    events = [
        {"message": {"content": '{"answer":"ねこ"}'}, "done": False},
        {"done": True, "done_reason": "length", "eval_count": 768},
    ]
    response = io.BytesIO("\n".join(json.dumps(event) for event in events).encode())
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response):
        with pytest.raises(ModelGatewayError, match="truncated"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_rejects_stream_ending_without_completion_event():
    events = [
        {"message": {"content": '{"answer":"ねこ"}'}, "done": False},
    ]
    response = io.BytesIO("\n".join(json.dumps(event) for event in events).encode())
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response):
        with pytest.raises(ModelGatewayError, match="ended before the completion event"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_rejects_non_object_stream_event():
    response = io.BytesIO(b'"unexpected scalar event"\n')
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response):
        with pytest.raises(ModelGatewayError, match="non-object event"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b'{"message":"not-an-object","done":true}\n', "non-object message"),
        (b'{"message":{"content":7},"done":true}\n', "content must be a string"),
        (b'{"message":{"content":"partial"},"done":"true"}\n', "non-boolean done"),
        (b'{"message":{"content":"partial"},"done":1}\n', "non-boolean done"),
    ],
)
def test_ollama_chat_client_rejects_malformed_nested_event_shapes(payload, message):
    with patch("japanese_sensei.model_gateway.urlopen", return_value=io.BytesIO(payload)):
        with pytest.raises(ModelGatewayError, match=message):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_rejects_empty_stream():
    with patch("japanese_sensei.model_gateway.urlopen", return_value=io.BytesIO(b"\n \n")):
        with pytest.raises(ModelGatewayError, match="ended before the completion event"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_rejects_malformed_json_event():
    with patch("japanese_sensei.model_gateway.urlopen", return_value=io.BytesIO(b"{bad json}\n")):
        with pytest.raises(ModelGatewayError, match="Ollama request failed"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_stops_reading_after_terminal_event():
    response = io.BytesIO(
        b'{"message":{"content":"{\\"answer\\":\\"ok\\"}"},"done":true}\n'
        b"this trailing event must never be parsed\n"
    )
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response):
        content, _ = OllamaChatClient().chat(
            "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
        )

    assert content == '{"answer":"ok"}'


def test_ollama_chat_client_rejects_terminal_event_without_content():
    response = io.BytesIO(b'{"done":true}\n')
    with patch("japanese_sensei.model_gateway.urlopen", return_value=response):
        with pytest.raises(ModelGatewayError, match="no non-empty message.content"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_wraps_timeout():
    with patch("japanese_sensei.model_gateway.urlopen", side_effect=TimeoutError("timed out")):
        with pytest.raises(ModelGatewayError, match="timed out"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_reports_missing_local_ollama():
    error = URLError(ConnectionRefusedError("connection refused"))
    with patch("japanese_sensei.model_gateway.urlopen", side_effect=error):
        with pytest.raises(ModelGatewayError, match="Ollama request failed"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_wraps_http_error():
    error = HTTPError("http://127.0.0.1:11434/api/chat", 503, "unavailable", {}, io.BytesIO())
    with patch("japanese_sensei.model_gateway.urlopen", side_effect=error):
        with pytest.raises(ModelGatewayError, match="Ollama request failed"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def test_ollama_chat_client_wraps_incomplete_http_stream():
    class IncompleteResponse(io.BytesIO):
        def __iter__(self):
            yield b'{"message":{"content":"partial"},"done":false}\n'
            raise IncompleteRead(b"partial")

    with patch("japanese_sensei.model_gateway.urlopen", return_value=IncompleteResponse()):
        with pytest.raises(ModelGatewayError, match="Ollama request failed"):
            OllamaChatClient().chat(
                "test-model", [{"role": "user", "content": "test"}], {"type": "object"}
            )


def _dictionary(tmp_path):
    source = tmp_path / "jmdict.json"
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "dictDate": "test",
                "languages": ["eng"],
                "words": [
                    {
                        "id": "1",
                        "kanji": [],
                        "kana": [
                            {
                                "text": "ねこ",
                                "common": True,
                                "tags": [],
                                "appliesToKanji": ["*"],
                            }
                        ],
                        "sense": [
                            {
                                "partOfSpeech": ["n"],
                                "gloss": [{"lang": "eng", "text": "cat"}],
                            }
                        ],
                    },
                    {
                        "id": "2",
                        "kanji": [],
                        "kana": [
                            {
                                "text": "です",
                                "common": True,
                                "tags": [],
                                "appliesToKanji": ["*"],
                            }
                        ],
                        "sense": [
                            {
                                "partOfSpeech": ["cop"],
                                "gloss": [{"lang": "eng", "text": "be"}],
                            }
                        ],
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    database = tmp_path / "jmdict.sqlite"
    build_dictionary(source, database)
    return DictionaryRepository(database)


def _unit():
    return {
        "id": "vocab:neko",
        "headword": "ねこ",
        "explanation_ru": "ねこ — кот.",
        "metadata": {"publication_status": "draft_unverified"},
        "patterns": [{"ja": "ねこ", "ru": "кот"}],
        "exercises": [{"id": "vocab:neko:ex:meaning"}],
    }


def _turn(source="content", text="ねこ", **overrides):
    payload = {
        "turn_type": "teach",
        "ja": [{"text": text, "source": source, "unit_ids": ["vocab:neko"]}],
        "ru": "Это слово означает «кот». Что означает это слово?",
        "next": {"kind": "exercise", "exercise_id": "vocab:neko:ex:meaning"},
        "new_units": 1,
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def _gateway(tmp_path, client):
    dictionary = _dictionary(tmp_path)
    return ModelGateway(client, JapaneseValidator(dictionary)), dictionary


def _generate(gateway):
    unit = _unit()
    return gateway.generate_teacher_turn(
        model="test-model",
        context={"level": "A0", "unit": unit},
        allowed_unit_ids={"vocab:neko"},
        new_unit_ids={"vocab:neko"},
        published_unit_ids=set(),
        allowed_exercise_ids={"vocab:neko:ex:meaning"},
        content_text_by_unit={"vocab:neko": {"ねこ"}},
        terms_by_unit={"vocab:neko": {"ねこ"}},
        known_terms=set(),
        fallback_unit=unit,
    )


def test_teacher_turn_accepts_exact_content_and_computes_draft_confidence(tmp_path):
    client = FakeClient([_turn()])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    assert result.confidence == "не проверено"
    assert result.ja[0]["source"] == "content"
    assert result.attempts == 1
    assert not result.fallback_used
    assert client.calls[0]["temperature"] == 0.0
    assert client.calls[0]["model"] == "test-model"
    assert client.calls[0]["messages"][0]["role"] == "system"
    assert "Ты — локальный учитель японского Sensei" in client.calls[0]["messages"][0]["content"]
    sent_context = json.loads(client.calls[0]["messages"][1]["content"])
    assert sent_context["level"] == "A0"
    assert sent_context["unit"]["id"] == "vocab:neko"


def test_teacher_turn_rejects_japanese_text_hidden_inside_russian_field(tmp_path):
    invalid = _turn(ru="ねこはかわいいです。 Что означает это слово?")
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    assert result.fallback_used
    assert any("attributed ja segments" in error for error in result.metrics["validation_errors"])


@pytest.mark.parametrize("source", ["content", "model"])
def test_teacher_turn_rejects_unit_ids_that_do_not_contribute_to_segment(tmp_path, source):
    current_unit = {
        **_unit(),
        "id": "vocab:inu",
        "headword": "いぬ",
        "patterns": [{"ja": "いぬ", "ru": "собака"}],
        "exercises": [{"id": "vocab:inu:ex:meaning"}],
    }
    invalid = _turn(
        source=source,
        text="ねこ",
        ja=[
            {
                "text": "ねこ",
                "source": source,
                "unit_ids": ["vocab:neko", "vocab:inu"],
            }
        ],
        new_units=1,
        **{"next": {"kind": "exercise", "exercise_id": "vocab:inu:ex:meaning"}},
    )
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={"level": "A0", "unit": current_unit},
            allowed_unit_ids={"vocab:neko", "vocab:inu"},
            new_unit_ids={"vocab:inu"},
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:inu:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}, "vocab:inu": {"いぬ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}, "vocab:inu": {"いぬ"}},
            known_terms={"ねこ"},
            fallback_unit=current_unit,
        )
    finally:
        dictionary.close()

    assert result.fallback_used
    assert any(
        "referenced content unit" in error or "uniquely attributable term" in error
        for error in result.metrics["validation_errors"]
    )


def test_teacher_turn_rejects_ambiguous_unit_attribution_when_terms_overlap(tmp_path):
    current_unit = {
        **_unit(),
        "id": "vocab:inu",
        "headword": "いぬ",
        "patterns": [{"ja": "いぬ", "ru": "собака"}],
        "exercises": [{"id": "vocab:inu:ex:meaning"}],
    }
    invalid = _turn(
        source="model",
        text="ねこ",
        ja=[{"text": "ねこ", "source": "model", "unit_ids": ["vocab:neko", "vocab:inu"]}],
        new_units=1,
        **{"next": {"kind": "exercise", "exercise_id": "vocab:inu:ex:meaning"}},
    )
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={"level": "A0", "unit": current_unit},
            allowed_unit_ids={"vocab:neko", "vocab:inu"},
            new_unit_ids={"vocab:inu"},
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:inu:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}, "vocab:inu": {"いぬ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}, "vocab:inu": {"ねこ"}},
            known_terms={"ねこ"},
            fallback_unit=current_unit,
        )
    finally:
        dictionary.close()

    assert result.fallback_used
    assert any(
        "uniquely attributable term" in error for error in result.metrics["validation_errors"]
    )


def test_teacher_turn_accepts_model_text_only_when_dictionary_and_unit_allow_it(tmp_path):
    client = FakeClient([_turn(source="model")])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    assert result.confidence == "не проверено"
    assert not result.fallback_used
    assert result.metrics["json_contract"] == {
        "responses": 1,
        "valid_responses": 1,
        "first_response_valid": True,
        "any_valid": True,
    }


def test_model_sentence_with_catalogued_noun_copula_is_labeled_as_limited_check(tmp_path):
    client = FakeClient([_turn(source="model", text="ねこです")])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={"level": "A0", "unit": unit},
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids={"vocab:neko"},
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ", "です"}},
            known_terms={"です"},
            fallback_unit=unit,
        )
    finally:
        dictionary.close()

    assert not result.fallback_used
    assert result.ja[0]["text"] == "ねこです"
    assert result.confidence == "проверено ограниченным набором правил"


def test_teacher_turn_retries_twice_then_uses_content_fallback(tmp_path):
    invalid = _turn(text="いぬ")
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    assert result.fallback_used
    assert result.attempts == 3
    assert result.ja[0]["text"] == "ねこ"
    assert result.confidence == "не проверено"
    assert len(client.calls) == 3
    assert len(result.metrics["validation_errors"]) == 3
    assert result.metrics["json_contract"]["any_valid"] is True
    assert result.metrics["json_contract"]["valid_responses"] == 3


def test_invalid_attempt_capture_is_disabled_by_default(tmp_path):
    invalid = _turn(text="いぬ")
    client = FakeClient([invalid, _turn()])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    assert not result.fallback_used
    assert "validation_errors" in result.metrics
    assert "invalid_attempts" not in result.metrics
    assert result.metrics["json_contract"]["first_response_valid"] is True


def test_invalid_attempt_capture_is_bounded_and_kept_in_local_metrics(tmp_path):
    invalid = "x" * 3000
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    gateway.capture_invalid_attempts = True
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()

    diagnostics = result.metrics["invalid_attempts"]
    assert result.fallback_used
    assert len(diagnostics) == 3
    assert [item["attempt"] for item in diagnostics] == [1, 2, 3]
    assert all(len(item["raw"]) == 2000 for item in diagnostics)
    assert all(item["raw_truncated"] for item in diagnostics)
    assert all(item["error"] for item in diagnostics)
    assert result.metrics["json_contract"]["valid_responses"] == 0


def test_out_of_course_fallback_returns_chat_refusal_without_teaching_unrelated_unit(tmp_path):
    invalid = _turn(source="model", text="いぬ", turn_type="chat", new_units=0)
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={
                "level": "A0",
                "requested_turn_type": "chat",
                "scope_status": "outside_course",
                "unit": unit,
            },
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids=set(),
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}},
            known_terms={"ねこ"},
            fallback_unit=unit,
        )
    finally:
        dictionary.close()

    assert result.fallback_used
    assert result.turn_type == "chat"
    assert result.new_units == 0
    assert result.ja[0]["text"] == "ねこ"
    assert "не входит в текущий курс" in result.ru
    assert result.confidence == "не проверено"


def test_out_of_course_model_reply_can_only_reuse_exact_course_content(tmp_path):
    safe = _turn(
        source="content",
        turn_type="chat",
        new_units=0,
        ru="Эта тема не входит в текущий курс. Давай вернёмся к изученному слову.",
        next={"kind": "question", "exercise_id": None},
    )
    client = FakeClient([safe])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={
                "level": "A0",
                "requested_turn_type": "chat",
                "scope_status": "outside_course",
                "unit": unit,
            },
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids=set(),
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}},
            known_terms={"ねこ"},
            fallback_unit=unit,
        )
    finally:
        dictionary.close()

    assert not result.fallback_used
    assert result.metrics["json_contract"]["any_valid"] is True
    assert result.turn_type == "chat"
    assert result.new_units == 0
    assert result.ja[0]["text"] == "ねこ"


def test_out_of_course_model_reply_rejects_new_japanese_examples(tmp_path):
    unsafe = _turn(
        source="model",
        text="いぬ",
        turn_type="chat",
        new_units=0,
        ru="Эта тема не входит в текущий курс.",
        next={"kind": "question", "exercise_id": None},
    )
    client = FakeClient([unsafe, unsafe, unsafe])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={
                "level": "A0",
                "requested_turn_type": "chat",
                "scope_status": "outside_course",
                "unit": unit,
            },
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids=set(),
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}},
            known_terms={"ねこ"},
            fallback_unit=unit,
        )
    finally:
        dictionary.close()

    assert result.fallback_used
    assert result.turn_type == "chat"
    assert result.new_units == 0


def test_out_of_course_chat_rejects_new_units_and_non_current_unit_references(tmp_path):
    gateway, dictionary = _gateway(tmp_path, FakeClient([]))
    unit = _unit()
    try:
        with pytest.raises(ValueError, match="cannot introduce new curriculum units"):
            gateway.generate_teacher_turn(
                model="test-model",
                context={
                    "level": "A0",
                    "requested_turn_type": "chat",
                    "scope_status": "outside_course",
                    "unit": unit,
                },
                allowed_unit_ids={"vocab:neko"},
                new_unit_ids={"vocab:neko"},
                published_unit_ids=set(),
                allowed_exercise_ids={"vocab:neko:ex:meaning"},
                content_text_by_unit={"vocab:neko": {"ねこ"}},
                terms_by_unit={"vocab:neko": {"ねこ"}},
                known_terms={"ねこ"},
                fallback_unit=unit,
            )

        invalid_reference = _turn(
            source="content",
            turn_type="chat",
            new_units=0,
            ja=[{"text": "いぬ", "source": "content", "unit_ids": ["vocab:other"]}],
            ru="Эта тема не входит в текущий курс.",
            next={"kind": "question", "exercise_id": None},
        )
        client = FakeClient([invalid_reference, invalid_reference, invalid_reference])
        gateway.client = client
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={
                "level": "A0",
                "requested_turn_type": "chat",
                "scope_status": "outside_course",
                "unit": unit,
            },
            allowed_unit_ids={"vocab:neko", "vocab:other"},
            new_unit_ids=set(),
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}, "vocab:other": {"いぬ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}, "vocab:other": {"いぬ"}},
            known_terms={"ねこ", "いぬ"},
            fallback_unit=unit,
        )
    finally:
        dictionary.close()

    assert result.fallback_used


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("missing_unit", "valid current unit context"),
        ("non_mapping_unit", "valid current unit context"),
        ("missing_anchor", "non-empty current unit id"),
        ("missing_turn_type", "requested_turn_type=chat"),
        ("wrong_turn_type", "requested_turn_type=chat"),
        ("fallback_non_mapping", "fallback unit must be a valid mapping"),
        ("fallback_mismatch", "fallback unit must match"),
        ("fallback_text_mismatch", "fallback Japanese anchor must match"),
        ("fallback_invalid_pattern", "valid first pattern"),
        ("fallback_invalid_exercises", "valid exercises"),
        ("fallback_missing_explanation", "Russian explanation"),
        ("anchor_not_allowed", "anchor must be allowed"),
        ("anchor_without_content", "anchor must be allowed"),
    ],
)
def test_out_of_course_requires_a_valid_chat_anchor_before_calling_model(tmp_path, case, message):
    client = FakeClient([])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    context = {
        "level": "A0",
        "requested_turn_type": "chat",
        "scope_status": "outside_course",
        "unit": unit,
    }
    allowed_unit_ids = {"vocab:neko"}
    content_text_by_unit = {"vocab:neko": {"ねこ"}}
    fallback_unit = unit

    if case == "missing_unit":
        context.pop("unit")
    elif case == "non_mapping_unit":
        context["unit"] = [unit]
    elif case == "missing_anchor":
        context["unit"] = {**unit, "id": None}
    elif case == "missing_turn_type":
        context.pop("requested_turn_type")
    elif case == "wrong_turn_type":
        context["requested_turn_type"] = "teach"
    elif case == "fallback_non_mapping":
        fallback_unit = [unit]
    elif case == "fallback_mismatch":
        fallback_unit = {**unit, "id": "vocab:other"}
    elif case == "fallback_text_mismatch":
        fallback_unit = {**unit, "patterns": [{"ja": "いぬ", "ru": "собака"}]}
    elif case == "fallback_invalid_pattern":
        fallback_unit = {**unit, "patterns": ["ねこ"]}
    elif case == "fallback_invalid_exercises":
        fallback_unit = {**unit, "exercises": [{"title": "meaning"}]}
    elif case == "fallback_missing_explanation":
        fallback_unit = {**unit, "explanation_ru": " "}
    elif case == "anchor_not_allowed":
        allowed_unit_ids = {"vocab:other"}
    elif case == "anchor_without_content":
        content_text_by_unit = {"vocab:neko": set()}

    try:
        with pytest.raises(ValueError, match=message):
            gateway.generate_teacher_turn(
                model="test-model",
                context=context,
                allowed_unit_ids=allowed_unit_ids,
                new_unit_ids=set(),
                published_unit_ids=set(),
                allowed_exercise_ids={"vocab:neko:ex:meaning"},
                content_text_by_unit=content_text_by_unit,
                terms_by_unit={"vocab:neko": {"ねこ"}},
                known_terms={"ねこ"},
                fallback_unit=fallback_unit,
            )
    finally:
        dictionary.close()

    assert client.calls == []


def test_teacher_turn_rejects_romaji_and_unavailable_exercise(tmp_path):
    romaji = _turn(source="model", text="neko")
    client = FakeClient([romaji, romaji, romaji])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()
    assert result.fallback_used


def test_teacher_turn_enforces_requested_type_and_rejects_duplicate_japanese(tmp_path):
    wrong_type = _turn(turn_type="feedback")
    client = FakeClient([wrong_type, wrong_type, wrong_type])
    gateway, dictionary = _gateway(tmp_path, client)
    unit = _unit()
    context = {"level": "A0", "requested_turn_type": "teach", "unit": unit}
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context=context,
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids={"vocab:neko"},
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}},
            known_terms=set(),
            fallback_unit=unit,
        )
    finally:
        dictionary.close()
    assert result.fallback_used

    duplicate = _turn(
        ja=[
            {"text": "ねこ", "source": "content", "unit_ids": ["vocab:neko"]},
            {"text": "ねこ", "source": "model", "unit_ids": ["vocab:neko"]},
        ]
    )
    client = FakeClient([duplicate, duplicate, duplicate])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = gateway.generate_teacher_turn(
            model="test-model",
            context={"level": "A0", "unit": unit},
            allowed_unit_ids={"vocab:neko"},
            new_unit_ids={"vocab:neko"},
            published_unit_ids=set(),
            allowed_exercise_ids={"vocab:neko:ex:meaning"},
            content_text_by_unit={"vocab:neko": {"ねこ"}},
            terms_by_unit={"vocab:neko": {"ねこ"}},
            known_terms=set(),
            fallback_unit=unit,
        )
    finally:
        dictionary.close()
    assert result.fallback_used

    bad_next = _turn(**{"next": {"kind": "exercise", "exercise_id": "not-in-this-lesson"}})
    client = FakeClient([bad_next, bad_next, bad_next])
    gateway, dictionary = _gateway(tmp_path, client)
    try:
        result = _generate(gateway)
    finally:
        dictionary.close()
    assert result.fallback_used


def test_feedback_uses_closed_error_tag_dictionary(tmp_path):
    valid = json.dumps(
        {
            "outcome": "incorrect",
            "tag": "conjugation",
            "detail": "copula-with-masu",
            "corrected_ja": "ねこ",
            "explanation_ru": "Здесь нужна правильная форма из курса.",
        },
        ensure_ascii=False,
    )
    client = FakeClient([valid])
    gateway, dictionary = _gateway(tmp_path, client)
    fallback = ModelFeedback(
        outcome="incorrect",
        tag="script",
        detail="fallback",
        corrected_ja="ねこ",
        explanation_ru="Повтори форму из материала.",
        attempts=0,
        fallback_used=True,
        metrics={},
    )
    try:
        result = gateway.generate_feedback(
            model="test-model",
            context={"answer": "ねご"},
            known_terms={"ねこ"},
            allowed_corrections={"ねこ"},
            fallback=fallback,
        )
    finally:
        dictionary.close()
    assert result.tag == "conjugation"
    assert not result.fallback_used
    assert result.metrics["json_contract"]["any_valid"] is True


def test_feedback_rejects_tags_outside_the_closed_vocabulary(tmp_path):
    invalid = json.dumps(
        {
            "outcome": "incorrect",
            "tag": "copula-with-masu",
            "detail": "wrong tag",
            "corrected_ja": "ねこ",
            "explanation_ru": "Повтори форму.",
        },
        ensure_ascii=False,
    )
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    gateway.capture_invalid_attempts = True
    fallback = ModelFeedback(
        outcome="incorrect",
        tag="conjugation",
        detail="copula-with-masu",
        corrected_ja="ねこ",
        explanation_ru="Повтори форму.",
        attempts=0,
        fallback_used=True,
        metrics={},
    )
    try:
        result = gateway.generate_feedback(
            model="test-model",
            context={"answer": "ねご"},
            known_terms={"ねこ"},
            allowed_corrections={"ねこ"},
            fallback=fallback,
        )
    finally:
        dictionary.close()
    assert result.fallback_used
    assert result.tag == "conjugation"
    assert len(client.calls) == 3
    assert len(result.metrics["invalid_attempts"]) == 3
    assert result.metrics["invalid_attempts"][0]["raw"] == invalid


def test_feedback_rejects_japanese_hidden_inside_russian_explanation(tmp_path):
    gateway, dictionary = _gateway(tmp_path, FakeClient([]))
    payload = {
        "outcome": "incorrect",
        "tag": "vocab-confusion",
        "detail": "wrong-word",
        "corrected_ja": "ねこ",
        "explanation_ru": "Используй ねこ, а не другое слово.",
    }
    try:
        with pytest.raises(ValueError, match="corrected_ja, not explanation_ru"):
            gateway._validate_feedback_payload(
                payload,
                known_terms={"ねこ"},
                allowed_corrections={"ねこ"},
                level="A0",
            )
    finally:
        dictionary.close()


def test_feedback_correction_must_be_present_in_current_course_content(tmp_path):
    invalid = json.dumps(
        {
            "outcome": "incorrect",
            "tag": "vocab-confusion",
            "detail": "wrong-word",
            "corrected_ja": "いぬ",
            "explanation_ru": "Используй слово из текущего материала.",
        },
        ensure_ascii=False,
    )
    client = FakeClient([invalid, invalid, invalid])
    gateway, dictionary = _gateway(tmp_path, client)
    fallback = ModelFeedback(
        outcome="incorrect",
        tag="vocab-confusion",
        detail="content-fallback",
        corrected_ja="ねこ",
        explanation_ru="Повтори слово из урока.",
        attempts=0,
        fallback_used=True,
        metrics={},
    )
    try:
        result = gateway.generate_feedback(
            model="test-model",
            context={"answer": "いぬ"},
            known_terms={"ねこ", "いぬ"},
            allowed_corrections={"ねこ"},
            fallback=fallback,
        )
    finally:
        dictionary.close()
    assert result.fallback_used
    assert result.corrected_ja == "ねこ"


def test_unavailable_feedback_model_does_not_mark_free_text_answer_incorrect(tmp_path):
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    unit = {
        "id": "vocab:neko",
        "level": "A0",
        "headword": "ねこ",
        "kana": "ねこ",
        "tts": "ねこ",
        "prerequisites": [],
        "patterns": [{"ja": "ねこ", "kana": "ねこ"}],
    }
    engine = SimpleNamespace(content=SimpleNamespace(get_unit=lambda _: unit))
    output: list[str] = []
    runner = LessonRunner(
        engine,
        learner,
        input_fn=lambda _: "ねこです",
        output_fn=output.append,
        model_gateway=object(),
        model_name="unavailable-model",
    )
    runner._request_feedback = lambda *args: ModelFeedback(
        outcome="incorrect",
        tag="vocab-confusion",
        detail="fallback",
        corrected_ja="ねこ",
        explanation_ru="Невозможно оценить.",
        attempts=3,
        fallback_used=True,
        metrics={},
    )
    session_id = learner.start_session()
    try:
        runner._run_free_text_exercise(
            SimpleNamespace(unit=unit, mode="lesson"),
            session_id,
            {"kind": "free_text", "accept": []},
            "Составь предложение",
            "ねこです",
            "recall",
            None,
        )
        assert learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
    finally:
        learner.finish_session(session_id)
        learner.close()

    assert any("не удалось проверить" in line for line in output)


def test_lesson_runner_can_use_a_validated_local_model_turn(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "vocab-neko.yaml").write_text(
        """id: vocab:neko
type: vocabulary
level: A0
title_ru: ねこ — кот
explanation_ru: ねこ — кот.
headword: ねこ
meaning_ru: кот
kana: ねこ
tts: ねこ
module:
  id: a0-words
  title_ru: Первые слова
  level_rank: 0
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: ねこ
    kana: ねこ
    tts: ねこ
    ru: кот
    checked: {cloud: false, native: false}
exercises:
  - id: vocab:neko:ex:meaning
    kind: ja_to_ru
    prompt_ja: ねこ
    prompt_ru: Переведи слово.
    accept: [кот]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    content_db = tmp_path / "content.sqlite"
    build_content(source.parent, content_db)
    client = FakeClient([_turn()])
    gateway, dictionary = _gateway(tmp_path, client)
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    output: list[str] = []
    try:
        with ContentRepository(content_db) as content:
            runner = LessonRunner(
                ContentCurriculumEngine(content, learner),
                learner,
                input_fn=lambda _: "кот",
                output_fn=output.append,
                model_gateway=gateway,
                model_name="test-model",
            )
            assert runner.run_once(level="A0", include_drafts=True)
        session = learner.connection.execute(
            "SELECT model_provider, model_name FROM learning_sessions"
        ).fetchone()
        assert tuple(session) == ("ollama", "test-model")
    finally:
        learner.close()
        dictionary.close()

    assert any("УВЕРЕННОСТЬ: не проверено" in line for line in output)
    assert any("Японский: ねこ" in line for line in output)
    assert "Верно." in output


def test_free_text_answer_is_checked_by_model_only_after_code_cannot_grade_it(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "vocab-neko.yaml").write_text(
        """id: vocab:neko
type: vocabulary
level: A0
title_ru: ねこ — кот
explanation_ru: ねこ — кот.
headword: ねこ
meaning_ru: кот
kana: ねこ
tts: ねこ
module:
  id: a0-words
  title_ru: Первые слова
  level_rank: 0
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: ねこ
    kana: ねこ
    tts: ねこ
    ru: кот
    checked: {cloud: false, native: false}
exercises:
  - id: vocab:neko:ex:free
    kind: free_text
    prompt_ru: Составь короткий ответ со словом ねこ.
    accept: []
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    content_db = tmp_path / "content.sqlite"
    build_content(source.parent, content_db)
    incorrect = json.dumps(
        {
            "outcome": "incorrect",
            "tag": "vocab-confusion",
            "detail": "wrong-word",
            "corrected_ja": "ねこ",
            "explanation_ru": "В ответе использовано другое слово.",
        },
        ensure_ascii=False,
    )
    correct = json.dumps(
        {
            "outcome": "correct",
            "tag": None,
            "detail": "",
            "corrected_ja": "",
            "explanation_ru": "Верно.",
        },
        ensure_ascii=False,
    )
    teacher_turn = _turn(**{"next": {"kind": "exercise", "exercise_id": "vocab:neko:ex:free"}})
    client = FakeClient([teacher_turn, incorrect, correct])
    gateway, dictionary = _gateway(tmp_path, client)
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    output: list[str] = []
    answers = iter(["いぬ", "ねこ"])
    try:
        with ContentRepository(content_db) as content:
            runner = LessonRunner(
                ContentCurriculumEngine(content, learner),
                learner,
                input_fn=lambda _: next(answers),
                output_fn=output.append,
                model_gateway=gateway,
                model_name="test-model",
            )
            assert runner.run_once(level="A0", include_drafts=True)
        attempts = learner.connection.execute(
            """SELECT a.outcome, a.checked_by, m.tag
               FROM attempts a LEFT JOIN mistakes m ON m.attempt_id = a.id
               ORDER BY a.id"""
        ).fetchall()
        assert [tuple(row) for row in attempts] == [("incorrect", "model", "vocab-confusion")]
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
        stored = learner.connection.execute(
            "SELECT revealed, hint_level FROM attempts ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert tuple(stored) == (1, 0)
    finally:
        learner.close()
        dictionary.close()

    assert any("грамматика не подтверждена" in line for line in output)
    assert any("Вернёмся к этому позже" in line for line in output)


def test_feedback_correction_confidence_uses_catalogued_noun_copula(tmp_path):
    gateway, dictionary = _gateway(tmp_path, FakeClient([]))
    payload = {
        "outcome": "incorrect",
        "tag": "conjugation",
        "detail": "wrong-form",
        "corrected_ja": "ねこです",
        "explanation_ru": "Проверь связку.",
    }
    try:
        confidence = gateway._validate_feedback_payload(
            payload,
            known_terms={"ねこ", "です"},
            allowed_corrections={"ねこです"},
            level="A0",
        )
    finally:
        dictionary.close()

    assert confidence == "проверено ограниченным набором правил"
