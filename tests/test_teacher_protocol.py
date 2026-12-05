from __future__ import annotations

import json
import random

import pytest

from japanese_sensei.dictionary import DictionaryRepository, build_dictionary
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.teacher.protocol import (
    RussianSlot,
    Segment,
    TeacherTurnPlan,
    compose_turn,
    gate_japanese,
)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, model, messages, schema, *, temperature=0.0):
        self.calls.append(
            {"model": model, "messages": messages, "schema": schema, "temperature": temperature}
        )
        return self.responses.pop(0), {"wall_time_ms": 4.0}


def _validator(tmp_path):
    source = tmp_path / "jmdict.json"
    words = [
        ("ねこ", "cat", "n"),
        ("です", "be", "cop"),
        ("こんにちは", "hello", "int"),
        ("がくせい", "student", "n"),
    ]
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "dictDate": "test",
                "languages": ["eng"],
                "words": [
                    {
                        "id": str(index),
                        "kanji": [],
                        "kana": [
                            {
                                "text": form,
                                "common": True,
                                "tags": [],
                                "appliesToKanji": ["*"],
                            }
                        ],
                        "sense": [
                            {
                                "partOfSpeech": [part],
                                "gloss": [{"lang": "eng", "text": gloss}],
                            }
                        ],
                    }
                    for index, (form, gloss, part) in enumerate(words, start=1)
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    database = tmp_path / "jmdict.sqlite"
    build_dictionary(source, database)
    return JapaneseValidator(DictionaryRepository(database))


def _plan(validator, **overrides):
    values = {
        "action": "explain",
        "allowed_actions": ("explain", "ask_question"),
        "parts": (
            Segment("ja", "こんにちは", "bank", ("vocab:greeting",)),
            RussianSlot("explanation", "Объясни приветствие коротко.", "Это обычное приветствие."),
        ),
        "allowed_units": {"vocab:greeting": {"こんにちは"}},
        "allowed_grammar_ids": set(),
        "validator": validator,
        "model": "fake-model",
    }
    values.update(overrides)
    return TeacherTurnPlan(**values)


def _response(action="explain", ru_slots=None):
    return json.dumps(
        {"action": action, "ru_slots": ru_slots or ["Это обычное приветствие."]},
        ensure_ascii=False,
    )


def test_composes_ordered_code_owned_japanese_and_russian_llm_slot(tmp_path):
    validator = _validator(tmp_path)
    client = FakeClient([_response("explain", ["Это обычное приветствие."])])

    segments = compose_turn(_plan(validator), client)

    assert [(item.lang, item.text, item.source) for item in segments] == [
        ("ja", "こんにちは", "bank"),
        ("ru", "Это обычное приветствие.", "llm_ru"),
    ]
    prompt = client.calls[0]["messages"][1]["content"]
    assert "こんにちは" not in prompt
    assert client.calls[0]["schema"]["additionalProperties"] is False


@pytest.mark.parametrize(
    "bad_response",
    [
        "not-json",
        '{"action":"explain","ru_slots":["Ответ оборван',
        '{"action":"explain","ru_slots":["こんにちは"]}',
        '{"action":"explain","ru_slots":["teacher_reply"]}',
        '{"action":"explain","ru_slots":["teacher_reply: пояснение от модели."]}',
        '{"action":"ask_question","ru_slots":["Действие не принадлежит Director."]}',
        '{"action":"explain","ru_slots":["Текст.","Лишний слот."]}',
        '{"action":"explain","ru_slots":["Первое. Второе. Третье."]}',
        '{"action":"explain","ru_slots":["Текст.","extra":true]}',
    ],
)
def test_invalid_response_retries_once_then_uses_russian_template(tmp_path, bad_response):
    validator = _validator(tmp_path)
    client = FakeClient([bad_response, bad_response])

    segments = compose_turn(_plan(validator), client)

    assert len(client.calls) == 2
    assert segments[-1] == Segment("ru", "Это обычное приветствие.", "template", status="fallback")


def test_invalid_first_response_retries_and_accepts_valid_second_response(tmp_path):
    validator = _validator(tmp_path)
    client = FakeClient(["not-json", _response("explain", ["Давай разберём это спокойно."])])
    plan = _plan(validator)

    segments = compose_turn(plan, client)

    assert len(client.calls) == 2
    assert segments[-1] == Segment("ru", "Давай разберём это спокойно.", "llm_ru")
    assert "одного или двух предложений" in client.calls[1]["messages"][-1]["content"]
    assert plan.metrics["attempts"] == 2
    assert not plan.metrics["fallback_used"]
    assert not plan.metrics["first_attempt_valid"]
    assert plan.metrics["failure_reasons"] == ["invalid_json"]


@pytest.mark.parametrize(
    ("response", "expected_reason"),
    [
        ('{"action":"explain","ru_slots":["こんにちは"]}', "japanese_in_russian_slot"),
        ('{"action":"explain","ru_slots":["teacher_reply:"]}', "placeholder_slot"),
        (
            '{"action":"explain","ru_slots":["teacher_reply: пояснение от модели."]}',
            "placeholder_slot",
        ),
        ('{"action":"ask_question","ru_slots":["Не то действие."]}', "action_outside_allowed_list"),
        ('{"action":"explain","ru_slots":["Оборвано', "truncated_response"),
        ("not-json", "invalid_json"),
    ],
)
def test_fallback_failure_reason_is_classified(tmp_path, response, expected_reason):
    validator = _validator(tmp_path)
    plan = _plan(validator)
    compose_turn(plan, FakeClient([response, response]))
    assert plan.metrics["failure_reasons"] == [expected_reason, expected_reason]


def test_code_owned_russian_slot_does_not_call_the_model(tmp_path):
    validator = _validator(tmp_path)
    plan = _plan(
        validator,
        parts=(
            RussianSlot("safe_exit", "Не генерируй.", "На сегодня остановимся.", use_model=False),
        ),
    )
    client = FakeClient([])

    segments = compose_turn(plan, client)

    assert segments == [Segment("ru", "На сегодня остановимся.", "template")]
    assert client.calls == []


def test_gated_japanese_is_replaced_with_bank_fallback_when_lexically_invalid(tmp_path):
    validator = _validator(tmp_path)
    plan = _plan(
        validator,
        parts=(
            Segment("ja", "неизвестное слово", "gated", ("vocab:greeting",)),
            RussianSlot("explanation", "Объясни.", "Повторим проверенную фразу."),
        ),
        fallback_segments={0: Segment("ja", "こんにちは", "bank", ("vocab:greeting",))},
    )
    client = FakeClient([_response()])

    segments = compose_turn(plan, client)

    assert segments[0] == Segment("ja", "こんにちは", "bank", ("vocab:greeting",), "fallback")


def test_gate_rejects_grammar_outside_allowlist(tmp_path):
    validator = _validator(tmp_path)
    result = gate_japanese(
        "ねこです",
        {"vocab:greeting": {"ねこ", "です"}},
        set(),
        validator=validator,
    )

    assert not result.accepted
    assert any(issue.startswith("grammar_not_allowed:") for issue in result.issues)


def test_gate_accepts_allowlisted_noun_copula_pattern(tmp_path):
    validator = _validator(tmp_path)
    result = gate_japanese(
        "ねこです",
        {"vocab:greeting": {"ねこ", "です"}},
        {"grammar:noun-copula-desu"},
        validator=validator,
    )

    assert result.accepted
    assert result.grammar_pattern_ids == ("grammar:noun-copula-desu",)


def test_gated_segment_requires_bank_fallback_before_model_call(tmp_path):
    validator = _validator(tmp_path)
    plan = _plan(
        validator,
        parts=(
            Segment("ja", "ねこです", "gated", ("vocab:greeting",)),
            RussianSlot("explanation", "Объясни.", "Повторим."),
        ),
        allowed_units={"vocab:greeting": {"ねこ", "です"}},
        allowed_grammar_ids={"grammar:noun-copula-desu"},
    )
    client = FakeClient([_response()])

    with pytest.raises(ValueError, match="requires a deterministic bank fallback"):
        compose_turn(plan, client)
    assert client.calls == []


def test_one_thousand_dirty_model_runs_never_emit_japanese_in_llm_ru(tmp_path):
    validator = _validator(tmp_path)
    rng = random.Random(20261205)
    dirty_values = ["こんにちは", "学生です", "かな", "ねこ", "日本語", "Русский текст."]
    for _ in range(1000):
        dirty = rng.choice(dirty_values)
        response = _response(ru_slots=[dirty])
        client = FakeClient([response, response])
        segments = compose_turn(_plan(validator), client)
        assert all(
            not any(
                0x3040 <= ord(char) <= 0x30FF or 0x4E00 <= ord(char) <= 0x9FFF for char in item.text
            )
            for item in segments
            if item.source == "llm_ru"
        )


def test_segment_rejects_japanese_text_in_russian_even_for_templates():
    with pytest.raises(ValueError, match="Japanese script"):
        Segment("ru", "Это こんにちは.", "template", status="fallback")
