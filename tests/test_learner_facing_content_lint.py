from __future__ import annotations

import re
from pathlib import Path

from japanese_sensei.content_builder import load_content


_SERVICE_WORDS = re.compile(
    r"\b(?:gloss|fallback|slot|teacher_reply|metadata|schema|token|prompt|payload|"
    r"json|yaml|sqlite|api|llm)\b|базовый\s+глосс",
    re.IGNORECASE,
)
_DUPLICATED_PARENTHETICAL = re.compile(r"(.{2,})（\1）")
_LATIN_WORD = re.compile(r"(?<![а-яё])[A-Za-z]{2,}(?![а-яё])")


def _learner_facing_fields(unit: dict):
    for field in ("title_ru", "explanation_ru", "meaning_ru"):
        yield field, unit.get(field, "")
    for index, pattern in enumerate(unit.get("patterns", ())):
        yield f"patterns[{index}].ru", pattern.get("ru", "")
    for index, exercise in enumerate(unit.get("exercises", ())):
        for field in ("prompt_ru", "hint_ru"):
            yield f"exercises[{index}].{field}", exercise.get(field, "")
        for choice_index, choice in enumerate(exercise.get("choices", ())):
            yield f"exercises[{index}].choices[{choice_index}]", choice
    for index, mistake in enumerate(unit.get("common_mistakes", ())):
        for field in ("wrong", "why_ru"):
            yield f"common_mistakes[{index}].{field}", mistake.get(field, "")


def test_all_learner_facing_content_is_free_of_internal_labels_and_english():
    root = Path(__file__).resolve().parents[1] / "content" / "levels"
    violations = []
    for source in load_content(root):
        unit = source.data
        for field, value in _learner_facing_fields(unit):
            if not isinstance(value, str) or not value.strip():
                continue
            if _SERVICE_WORDS.search(value):
                violations.append(f"{unit['id']}:{field}:service terminology")
            if _DUPLICATED_PARENTHETICAL.search(value):
                violations.append(f"{unit['id']}:{field}:duplicated parenthetical")
            if _LATIN_WORD.search(value):
                violations.append(f"{unit['id']}:{field}:English/Latin word")

    assert violations == []
