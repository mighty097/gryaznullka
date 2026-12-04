from __future__ import annotations

import pytest

from japanese_sensei.skills import skill_for_exercise


def test_explicit_exercise_skill_overrides_legacy_kind_default():
    assert skill_for_exercise({"kind": "ja_to_ru", "skill": "recall"}) == "recall"
    assert skill_for_exercise({"kind": "ru_to_ja", "skill": "write"}) == "write"


def test_legacy_content_uses_a_known_kind_default():
    assert skill_for_exercise("translate_ru_ja") == "recall"
    assert skill_for_exercise("kana_to_sound_ru") == "recognize"


def test_unknown_exercise_kind_is_not_silently_classified_as_recall():
    with pytest.raises(ValueError, match="no learner-skill mapping"):
        skill_for_exercise("invented_exercise_kind")


def test_unknown_explicit_skill_is_rejected():
    with pytest.raises(ValueError, match="Unsupported learner skill"):
        skill_for_exercise({"kind": "ja_to_ru", "skill": "memorize"})
