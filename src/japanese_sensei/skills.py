"""Explicit learner skills and legacy exercise-kind defaults."""

from __future__ import annotations

from collections.abc import Mapping

LEARNER_SKILLS = frozenset({"recognize", "recall", "listen", "speak", "write"})

EXERCISE_SKILL_DEFAULTS = {
    "sound_ru_to_kana": "write",
    "spell_kana": "write",
    "ja_to_ru": "recognize",
    "kana_to_ru": "recognize",
    "kana_to_sound_ru": "recognize",
    "identify_kana": "recall",
    "copy_kana": "write",
    "ru_to_ja": "recall",
    "meaning_to_kana": "write",
    "listen_to_meaning": "listen",
    "speak_from_prompt": "speak",
    "choose_meaning": "recognize",
    "choose_kana": "recognize",
    "choose_context": "recognize",
    "choose_sound": "recognize",
    "free_text": "recall",
    "translate_ru_ja": "recall",
    "particle": "recognize",
    "particle_choice": "recognize",
}


def skill_for_exercise(exercise: str | Mapping[str, object]) -> str:
    """Return the declared skill, falling back only for legacy content fixtures."""
    if isinstance(exercise, str):
        kind = exercise
        explicit_skill = None
    else:
        kind_value = exercise.get("kind")
        if not isinstance(kind_value, str):
            raise ValueError("exercise kind must be a string")
        kind = kind_value
        explicit_skill = exercise.get("skill")

    if explicit_skill is not None:
        if not isinstance(explicit_skill, str) or explicit_skill not in LEARNER_SKILLS:
            raise ValueError(f"Unsupported learner skill for exercise {kind!r}: {explicit_skill!r}")
        return explicit_skill
    try:
        return EXERCISE_SKILL_DEFAULTS[kind]
    except KeyError as exc:
        raise ValueError(f"Exercise kind has no learner-skill mapping: {kind!r}") from exc
