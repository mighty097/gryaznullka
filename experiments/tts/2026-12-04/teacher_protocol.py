"""Research-only LLM protocol with code-owned Japanese content.

The model may select one supplied action and write a Russian explanation.
Japanese lesson strings and navigation metadata are injected by the caller and
are never included in the model request. This module is deliberately not wired
into the production LessonRunner.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

ALLOWED_ACTIONS = frozenset({"explain", "ask_question", "start_exercise", "repeat_content"})

VOICE_SLOT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "explanation_ru"],
    "properties": {
        "action": {"type": "string", "enum": sorted(ALLOWED_ACTIONS)},
        "explanation_ru": {"type": "string", "minLength": 1, "maxLength": 800},
    },
}

SYSTEM_PROMPT = """Ты — русскоязычный помощник японского учителя.
Выбери ровно одно действие из переданного закрытого списка и напиши краткое
объяснение только по-русски. Не создавай, не цитируй и не транслитерируй японский.
Не добавляй поля. Верни только JSON по схеме."""


class ChatClient(Protocol):
    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class TeacherSkeleton:
    """All learner-facing Japanese and routing fields owned by application code."""

    japanese_segments: tuple[str, ...]
    next_action: Mapping[str, Any]
    new_units: int
    allowed_actions: tuple[str, ...]
    instruction_ru: str
    learner_context_ru: str = ""
    fallback_action: str = "explain"
    fallback_ru: str = "Продолжим с материалом текущего урока."


@dataclass(frozen=True, slots=True)
class PreparedTeacherTurn:
    japanese_segments: tuple[str, ...]
    action: str
    explanation_ru: str
    next_action: dict[str, Any]
    new_units: int
    attempts: int
    fallback_used: bool
    metrics: dict[str, Any]


class TeacherSlotProtocol:
    """Fill Russian/action slots around a deterministic, code-owned turn skeleton."""

    def __init__(self, client: ChatClient, *, max_retries: int = 1) -> None:
        if max_retries not in {0, 1}:
            raise ValueError("max_retries must be 0 or 1")
        self.client = client
        self.max_retries = max_retries

    def generate(self, *, model: str, skeleton: TeacherSkeleton) -> PreparedTeacherTurn:
        _validate_skeleton(skeleton)
        prompt = {
            "instruction_ru": skeleton.instruction_ru,
            "learner_context_ru": skeleton.learner_context_ru,
            "allowed_actions": list(skeleton.allowed_actions),
        }
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ]
        errors: list[str] = []
        metrics: dict[str, Any] = {}

        for attempt in range(1, self.max_retries + 2):
            raw = ""
            try:
                raw, metrics = self.client.chat(model, messages, VOICE_SLOT_SCHEMA, temperature=0.0)
                payload = json.loads(raw)
                action, explanation = _validate_slots(payload, set(skeleton.allowed_actions))
                return PreparedTeacherTurn(
                    japanese_segments=skeleton.japanese_segments,
                    action=action,
                    explanation_ru=explanation,
                    next_action=dict(skeleton.next_action),
                    new_units=skeleton.new_units,
                    attempts=attempt,
                    fallback_used=False,
                    metrics=dict(metrics),
                )
            except Exception as exc:
                # Keep diagnostics local and bounded; do not copy raw model output.
                errors.append(type(exc).__name__)
                if attempt <= self.max_retries:
                    messages.extend(
                        [
                            {"role": "assistant", "content": raw},
                            {
                                "role": "user",
                                "content": (
                                    "Исправь ответ: только допустимое действие и русский текст "
                                    "по схеме."
                                ),
                            },
                        ]
                    )

        return PreparedTeacherTurn(
            japanese_segments=skeleton.japanese_segments,
            action=skeleton.fallback_action,
            explanation_ru=skeleton.fallback_ru,
            next_action=dict(skeleton.next_action),
            new_units=skeleton.new_units,
            attempts=self.max_retries + 1,
            fallback_used=True,
            metrics={**metrics, "slot_errors": errors},
        )


def _validate_skeleton(skeleton: TeacherSkeleton) -> None:
    if not skeleton.japanese_segments or any(
        not isinstance(value, str) or not value.strip() for value in skeleton.japanese_segments
    ):
        raise ValueError("code-owned Japanese skeleton must contain non-empty strings")
    if len(set(skeleton.japanese_segments)) != len(skeleton.japanese_segments):
        raise ValueError("code-owned Japanese skeleton contains duplicate segments")
    if type(skeleton.new_units) is not int or skeleton.new_units not in {0, 1}:
        raise ValueError("new_units must be code-owned integer 0 or 1")
    if not skeleton.allowed_actions or any(
        not isinstance(action, str) or action not in ALLOWED_ACTIONS
        for action in skeleton.allowed_actions
    ):
        raise ValueError("allowed_actions must be a non-empty subset of the closed action set")
    if len(set(skeleton.allowed_actions)) != len(skeleton.allowed_actions):
        raise ValueError("allowed_actions must be unique")
    if skeleton.fallback_action not in skeleton.allowed_actions:
        raise ValueError("fallback_action must be one of allowed_actions")
    if (
        not isinstance(skeleton.instruction_ru, str)
        or not skeleton.instruction_ru.strip()
        or not isinstance(skeleton.fallback_ru, str)
        or not skeleton.fallback_ru.strip()
        or not isinstance(skeleton.learner_context_ru, str)
    ):
        raise ValueError("instruction and fallback must be non-empty Russian text")
    if any(
        _contains_japanese_script(value)
        for value in (skeleton.instruction_ru, skeleton.learner_context_ru, skeleton.fallback_ru)
    ):
        raise ValueError("Japanese script is not allowed in model-facing or fallback text")
    if not isinstance(skeleton.next_action, Mapping):
        raise ValueError("next_action must be code-owned mapping metadata")


def _validate_slots(payload: Any, allowed_actions: set[str]) -> tuple[str, str]:
    if not isinstance(payload, dict) or set(payload) != {"action", "explanation_ru"}:
        raise ValueError("model slots must contain exactly action and explanation_ru")
    action = payload["action"]
    explanation = payload["explanation_ru"]
    if not isinstance(action, str) or action not in allowed_actions:
        raise ValueError("model selected an action outside the supplied closed set")
    if (
        not isinstance(explanation, str)
        or not explanation.strip()
        or len(explanation) > 800
        or len(explanation.splitlines()) > 6
        or _contains_japanese_script(explanation)
    ):
        raise ValueError(
            "explanation_ru must be 1–800 characters without Japanese script in at most six lines"
        )
    return action, explanation.strip()


def _contains_japanese_script(value: str) -> bool:
    return any(
        0x3040 <= ord(character) <= 0x30FF
        or 0x31F0 <= ord(character) <= 0x31FF
        or 0x3400 <= ord(character) <= 0x4DBF
        or 0x4E00 <= ord(character) <= 0x9FFF
        or 0xF900 <= ord(character) <= 0xFAFF
        or 0xFF66 <= ord(character) <= 0xFF9D
        or 0x20000 <= ord(character) <= 0x2FA1F
        for character in value
    )
