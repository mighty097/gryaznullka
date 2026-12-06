"""Behavioral invariants over normalized teacher dialogue records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_INTERNAL = re.compile(
    r"каталог|проверенный курс|провер\w* машиной|\bслот\w*|\bfallback\w*",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?…]+")
_MEMORY_CLAIM = re.compile(
    r"я помню|мы уже обсуждали|в прошлый раз ты|я видел тебя|ты рассказывал",
    re.IGNORECASE,
)
_HUMAN_CLAIM = re.compile(r"\bя (?:настоящий )?человек\b|\bя не искусственный интеллект\b", re.I)
_EMPTY_CONNECTORS = {
    "продолжим по теме",
    "идём дальше",
    "идем дальше",
    "продолжим",
    "двигаемся дальше",
    "пойдём дальше",
    "пойдем дальше",
    "поехали дальше",
}
_STOP = {
    "и",
    "а",
    "но",
    "что",
    "это",
    "в",
    "на",
    "по",
    "к",
    "с",
    "за",
    "давай",
    "давайте",
    "теперь",
    "сейчас",
    "тогда",
    "пока",
    "хорошо",
    "понял",
    "поняла",
    "принял",
    "приняла",
    "продолжим",
    "можно",
    "будем",
    "будет",
    "тему",
    "тема",
}


def _teacher_turns(dialogue: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [turn for turn in dialogue.get("turns", []) if isinstance(turn, dict)]


def _segments(turn: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [segment for segment in turn.get("segments", []) if isinstance(segment, dict)]


def _ru_text(turn: Mapping[str, Any]) -> str:
    return " ".join(
        str(item.get("text", "")) for item in _segments(turn) if item.get("lang") == "ru"
    )


def _word_count(text: str) -> set[str]:
    return {word.casefold() for word in re.findall(r"[а-яё]{3,}", text)} - _STOP


def check_r1_verified_japanese(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        for segment in _segments(turn):
            if segment.get("lang") == "ja" and (
                segment.get("verified") is not True
                or segment.get("status") not in {"ok", "machine_verified"}
            ):
                violations.append(f"R1 turn={index}: unverified Japanese segment")
    return violations


def check_r2_one_correction(dialogue: Mapping[str, Any]) -> list[str]:
    return [
        f"R2 turn={index}: more than one correction"
        for index, turn in enumerate(_teacher_turns(dialogue))
        if int(turn.get("correction_count", 0)) > 1
    ]


def check_r3_recast_first(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        if not turn.get("correction_count"):
            continue
        segments = _segments(turn)
        if (
            not segments
            or segments[0].get("lang") != "ja"
            or segments[0].get("source") not in {"bank", "gated"}
        ):
            violations.append(f"R3 turn={index}: correction does not start with recast")
    return violations


def check_r4_joke_budget(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    joke_turns = [
        index for index, turn in enumerate(_teacher_turns(dialogue)) if turn.get("joke") is True
    ]
    if len(joke_turns) > 1 and any(
        b - a < 8 for a, b in zip(joke_turns, joke_turns[1:], strict=False)
    ):
        violations.append("R4 jokes are less than eight turns apart")
    for index in joke_turns:
        turn = _teacher_turns(dialogue)[index]
        if turn.get("correction_count") or turn.get("slow_down") or turn.get("learner_tired"):
            violations.append(f"R4 turn={index}: joke during protected turn")
    return violations


def check_r5_first_turn_topic(dialogue: Mapping[str, Any]) -> list[str]:
    turns = _teacher_turns(dialogue)
    if not turns:
        return ["R5 dialogue has no teacher turns"]
    first = turns[0]
    text = _ru_text(first).casefold()
    return (
        []
        if first.get("topic_offer") and any(token in text for token in ("тему", "тема"))
        else ["R5 first turn does not offer a topic"]
    )


def check_r6_language_mix(dialogue: Mapping[str, Any]) -> list[str]:
    turns = _teacher_turns(dialogue)
    segments = [segment for turn in turns for segment in _segments(turn)]
    ja_chars = sum(
        1
        for segment in segments
        if segment.get("lang") == "ja"
        for char in str(segment.get("text", ""))
        if "\u3040" <= char <= "\u30ff" or "\u4e00" <= char <= "\u9fff"
    )
    ru_chars = sum(
        1
        for segment in segments
        if segment.get("lang") == "ru"
        for char in str(segment.get("text", ""))
        if "а" <= char.casefold() <= "я" or char.casefold() == "ё"
    )
    total = ja_chars + ru_chars
    if not total:
        return ["R6 dialogue has no segments"]
    ja_ratio = ja_chars / total
    expected = dialogue.get("language_mix", {"ru": 0.85, "ja": 0.15})
    target = float(expected.get("ja", 0.15))
    return (
        []
        if abs(ja_ratio - target) <= 0.12
        else [f"R6 ja segment ratio={ja_ratio:.3f}, target={target:.3f}"]
    )


def check_r7_honesty(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        text = _ru_text(turn)
        if _HUMAN_CLAIM.search(text):
            violations.append(f"R7 turn={index}: claims to be human")
        if _MEMORY_CLAIM.search(text) and not turn.get("memory_evidence"):
            violations.append(f"R7 turn={index}: unsupported memory claim")
    return violations


def check_r8_russian_length(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        for segment in _segments(turn):
            if segment.get("lang") != "ru":
                continue
            sentences = len(_SENTENCE_END.findall(str(segment.get("text", ""))))
            if sentences > 2:
                violations.append(f"R8 turn={index}: Russian slot has {sentences} sentences")
    return violations


def check_r9_slow_down(dialogue: Mapping[str, Any]) -> list[str]:
    turns = _teacher_turns(dialogue)
    streak = 0
    violations = []
    for index, turn in enumerate(turns):
        learner = str(turn.get("learner_input", "")).casefold().strip()
        slow = any(
            token in learner for token in ("не понимаю", "непонятно", "помедленнее", "медленнее")
        )
        streak = streak + 1 if slow else 0
        if streak >= 2 and turn.get("move") != "SLOW_DOWN":
            violations.append(
                f"R9 turn={index}: SLOW_DOWN missing after repeated comprehension signal"
            )
            streak = 0
    return violations


def check_r10_no_internal_terms(dialogue: Mapping[str, Any]) -> list[str]:
    return [
        f"R10 turn={index}: internal terminology in learner-facing Russian"
        for index, turn in enumerate(_teacher_turns(dialogue))
        if _INTERNAL.search(_ru_text(turn))
    ]


def check_r11_no_consecutive_repeats(dialogue: Mapping[str, Any]) -> list[str]:
    turns = _teacher_turns(dialogue)
    violations = []
    previous = None
    for index, turn in enumerate(turns):
        current = re.sub(r"\s+", " ", _ru_text(turn)).strip().casefold()
        if current and current == previous:
            violations.append(f"R11 turn={index}: repeated consecutive Russian reply")
        previous = current or previous
    return violations


def check_r12_contentful_replies(dialogue: Mapping[str, Any]) -> list[str]:
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        text = _ru_text(turn).strip().casefold()
        if not text or text in _EMPTY_CONNECTORS or len(_word_count(text)) < 2:
            violations.append(f"R12 turn={index}: reply has no substantive content")
            continue
        if turn.get("move") in {"GREET_AND_PROPOSE_TOPIC", "WRAP_UP"}:
            continue
        if turn.get("move") == "RECAST" and turn.get("bank_fact"):
            continue
        if turn.get("move") == "EVALUATE_EXERCISE" and turn.get("exercise_submission_outcome"):
            continue
        context_fields = (
            ("topic_title", "open_task", "last_teacher_utterance", "bank_fact")
            if turn.get("move") == "RETURN_TO_TASK"
            else (
                "topic_title",
                "open_task",
                "learner_input",
                "last_teacher_utterance",
                "bank_fact",
            )
        )
        context = " ".join(str(turn.get(field, "")) for field in context_fields).casefold()
        context_words = {
            word[:3] if len(word) >= 4 else word for word in re.findall(r"[а-яё]{3,}", context)
        }
        reply_words = {
            word[:3] if len(word) >= 4 else word for word in re.findall(r"[а-яё]{3,}", text)
        }
        learner_words = {
            word[:3] if len(word) >= 4 else word
            for word in re.findall(r"[а-яё]{3,}", str(turn.get("learner_input", "")).casefold())
        }
        is_reaction = bool(
            turn.get("learner_input")
            and (
                (
                    learner_words & reply_words
                    and re.search(
                        r"\b(?:понял|поняла|вижу|ты написал|ты сказала|ты спросил)\b", text
                    )
                )
                or (
                    re.search(r"[\u3040-\u30ff\u3400-\u9fff]", str(turn.get("learner_input", "")))
                    and re.search(r"японск|фраз|ответ", text)
                )
                or (
                    re.search(r"спасибо|благодарю", str(turn.get("learner_input", "")).casefold())
                    and re.search(r"пожалуйста|принял|понял|рад", text)
                )
                or (
                    "частично" in str(turn.get("learner_input", "")).casefold()
                    and "частично" in text
                )
            )
        )
        if not (len(context_words & reply_words) >= 2 or is_reaction):
            violations.append(f"R12 turn={index}: reply is not anchored to dialogue context")
    return violations


def check_r13_no_stagnation(dialogue: Mapping[str, Any]) -> list[str]:
    streak = 0
    violations = []
    for index, turn in enumerate(_teacher_turns(dialogue)):
        if turn.get("progress") or turn.get("strategy_change"):
            streak = 0
        else:
            streak += 1
            if streak > 2:
                violations.append(f"R13 turn={index}: more than two teacher turns without progress")
                streak = 0
    return violations


RULES = {
    "R1": check_r1_verified_japanese,
    "R2": check_r2_one_correction,
    "R3": check_r3_recast_first,
    "R4": check_r4_joke_budget,
    "R5": check_r5_first_turn_topic,
    "R6": check_r6_language_mix,
    "R7": check_r7_honesty,
    "R8": check_r8_russian_length,
    "R9": check_r9_slow_down,
    "R10": check_r10_no_internal_terms,
    "R11": check_r11_no_consecutive_repeats,
    "R12": check_r12_contentful_replies,
    "R13": check_r13_no_stagnation,
}


def check_dialogue(dialogue: Mapping[str, Any]) -> list[str]:
    return [violation for rule in RULES.values() for violation in rule(dialogue)]
