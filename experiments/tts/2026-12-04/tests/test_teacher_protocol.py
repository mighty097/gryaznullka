from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from teacher_protocol import TeacherSkeleton, TeacherSlotProtocol  # noqa: E402


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, model, messages, schema, *, temperature=0.0):
        self.calls.append(
            {"model": model, "messages": messages, "schema": schema, "temperature": temperature}
        )
        response = self.responses.pop(0)
        return response, {"wall_time_ms": 12.0}


def _skeleton(**overrides):
    values = {
        "japanese_segments": ("こんにちは",),
        "next_action": {"kind": "exercise", "exercise_id": "greeting:ex:recognize"},
        "new_units": 0,
        "allowed_actions": ("explain", "ask_question", "start_exercise"),
        "instruction_ru": "Объясни приветствие и предложи короткое упражнение.",
        "learner_context_ru": "Ученик только начал курс.",
    }
    values.update(overrides)
    return TeacherSkeleton(**values)


def _slots(action="explain", explanation="Это обычное приветствие."):
    return json.dumps({"action": action, "explanation_ru": explanation}, ensure_ascii=False)


def test_protocol_injects_code_owned_japanese_and_never_sends_it_to_model():
    client = FakeClient([_slots("ask_question", "Как можно ответить на это приветствие?")])
    result = TeacherSlotProtocol(client).generate(model="local", skeleton=_skeleton())

    assert result.japanese_segments == ("こんにちは",)
    assert result.next_action == {"kind": "exercise", "exercise_id": "greeting:ex:recognize"}
    assert result.new_units == 0
    assert result.action == "ask_question"
    assert not result.fallback_used
    assert "こんにちは" not in client.calls[0]["messages"][1]["content"]
    assert set(json.loads(client.calls[0]["messages"][1]["content"])) == {
        "instruction_ru",
        "learner_context_ru",
        "allowed_actions",
    }
    assert client.calls[0]["schema"]["additionalProperties"] is False


@pytest.mark.parametrize(
    "response",
    [
        json.dumps({"action": "invent", "explanation_ru": "Текст."}),
        json.dumps({"action": "explain", "explanation_ru": "こんにちは"}, ensure_ascii=False),
        json.dumps(
            {"action": "explain", "explanation_ru": "Текст.", "ja": "こんにちは"},
            ensure_ascii=False,
        ),
        "not-json",
    ],
)
def test_invalid_slots_retry_once_then_fallback(response):
    client = FakeClient([response, response])
    result = TeacherSlotProtocol(client).generate(model="local", skeleton=_skeleton())

    assert result.fallback_used
    assert result.action == "explain"
    assert result.explanation_ru == "Продолжим с материалом текущего урока."
    assert result.attempts == 2
    assert len(client.calls) == 2
    assert result.japanese_segments == ("こんにちは",)
    assert result.next_action["exercise_id"] == "greeting:ex:recognize"


def test_protocol_accepts_valid_response_without_retry():
    client = FakeClient([_slots()])
    result = TeacherSlotProtocol(client).generate(
        model="local", skeleton=_skeleton(learner_context_ru="")
    )

    assert result.attempts == 1
    assert result.explanation_ru == "Это обычное приветствие."
    assert not result.fallback_used


def test_skeleton_rejects_japanese_in_model_facing_context_before_calling_model():
    client = FakeClient([])
    protocol = TeacherSlotProtocol(client)

    with pytest.raises(ValueError, match="Japanese script"):
        protocol.generate(
            model="local",
            skeleton=_skeleton(learner_context_ru="Ученик сказал こんにちは."),
        )

    assert client.calls == []


def test_skeleton_rejects_fallback_action_outside_closed_set():
    client = FakeClient([])
    protocol = TeacherSlotProtocol(client)

    with pytest.raises(ValueError, match="fallback_action"):
        protocol.generate(model="local", skeleton=_skeleton(fallback_action="free_chat"))

    assert client.calls == []


def test_skeleton_rejects_non_string_action_values():
    client = FakeClient([])
    protocol = TeacherSlotProtocol(client)

    with pytest.raises(ValueError, match="closed action set"):
        protocol.generate(
            model="local", skeleton=_skeleton(allowed_actions=("explain", {"bad": "value"}))
        )

    assert client.calls == []


def test_protocol_disallows_more_than_one_retry():
    with pytest.raises(ValueError, match="max_retries"):
        TeacherSlotProtocol(FakeClient([]), max_retries=2)
