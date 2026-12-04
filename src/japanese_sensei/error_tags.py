"""Closed vocabulary for learner mistake classification."""

ERROR_TAGS = frozenset(
    {
        "particle",
        "conjugation",
        "reading",
        "script",
        "vocab-confusion",
        "word-order",
        "politeness",
        "listening",
        "unclassified",
    }
)


def mistake_tag_for_exercise(kind: str) -> str:
    if kind in {"sound_ru_to_kana", "identify_kana", "copy_kana", "spell_kana", "meaning_to_kana"}:
        return "script"
    if kind in {"kana_to_sound_ru", "kana_to_reading"}:
        return "reading"
    if kind in {
        "ja_to_ru",
        "kana_to_ru",
        "ru_to_ja",
        "translate_ru_ja",
        "choose_meaning",
        "choose_kana",
    }:
        return "vocab-confusion"
    if kind in {"particle", "particle_choice"}:
        return "particle"
    return "unclassified"
