"""Deterministic conversation policy; the language model never chooses the move."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

MoveKind = Literal[
    "GREET_AND_PROPOSE_TOPIC",
    "ASK_QUESTION",
    "EXPLAIN",
    "RECAST",
    "MICRO_DRILL",
    "PRAISE_SPECIFIC",
    "JOKE",
    "BACKCHANNEL",
    "CALLBACK",
    "SLOW_DOWN",
    "WRAP_UP",
    "ANSWER_QUESTION",
    "START_TOPIC",
    "START_EXERCISE",
    "ACKNOWLEDGE_JAPANESE",
    "CONTINUE",
    "ACKNOWLEDGE",
    "EVALUATE_EXERCISE",
    "ADAPT_INPUT",
    "CLARIFY",
    "RETURN_TO_TASK",
    "SHOW_ANSWER",
]

_SLOW_REQUESTS = ("не понимаю", "непонятно", "помедленнее", "медленнее")
_EXIT_REQUESTS = ("/выход", "/exit", "пока", "завершить беседу")
_DRILL_REQUESTS = ("упражнение", "потренируем", "повторим")
_CALLBACK_REQUESTS = ("вернёмся", "вернемся", "как раньше", "прошлая тема")
_POSITIVE_REQUESTS = ("получилось", "понял", "поняла", "верно")
_THANKS_REQUESTS = ("спасибо", "благодарю")
_LISTENING_REQUESTS = ("я слушаю", "слушаю", "понятно")
_TIRED_SIGNALS = ("устал", "устала", "усталость", "нет сил", "хватит", "перерыв")
_RECOVERED_SIGNALS = ("я готов", "я готова", "мне лучше", "можем продолжить", "давай дальше")
_CANT_DO_SIGNALS = ("не могу", "нет клавиатуры", "не умею писать", "не могу ввести")
_CONFUSED_SIGNALS = ("что?", "что", "не понял", "не поняла", "непонятно", "не понял тебя")
_AFFIRM_SIGNALS = {"да", "ага", "угу", "ок", "окей", "хорошо", "понятно"}
_OFFTOPIC_SIGNALS = ("при чём тут", "при чем тут", "не по теме", "жест руки")


@dataclass(frozen=True, slots=True)
class Move:
    kind: MoveKind
    reason: str
    verified_recast: str | None = None
    unit_ids: tuple[str, ...] = ()
    facts: tuple[str, ...] = ()
    recast_source: str = "bank"
    unit_terms: tuple[str, ...] = ()
    unit_grammar_ids: tuple[str, ...] = ()
    exercise_outcome: str | None = None
    exercise_hint: str = ""


def _verified_phrase(
    memory: dict[str, Any],
    *,
    grammar_ids: set[str] | None = None,
    unit_ids: set[str] | None = None,
) -> tuple[str, tuple[str, ...]] | None:
    bank = memory.get("verified_bank", ())
    if not isinstance(bank, (list, tuple)):
        return None
    candidates = [
        item
        for item in bank
        if isinstance(item, dict)
        and item.get("unit_status") == "machine_verified"
        and item.get("phrase_status") == "machine_verified"
        and isinstance(item.get("ja"), str)
        and item["ja"].strip()
        and isinstance(item.get("unit_id"), str)
        and item["unit_id"].strip()
    ]
    if grammar_ids:
        candidates = [item for item in candidates if item.get("grammar_pattern_id") in grammar_ids]
    if unit_ids:
        candidates = [item for item in candidates if item.get("unit_id") in unit_ids]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["unit_id"], item["ja"]))
    selected = candidates[0]
    return selected["ja"], (selected["unit_id"],)


@dataclass(frozen=True, slots=True)
class DirectorState:
    seed: int = 1
    turn_index: int = 0
    consecutive_slow_requests: int = 0
    last_joke_turn: int = 0
    correction_turn: bool = False
    slow_down_mode: bool = False
    learner_tired: bool = False
    learner_silent: bool = False
    humor_cooldown_turns: int = 8
    humor_enabled: bool = True
    correction_style: str = "recast_then_explain"
    question_pause_turns: int = 0
    last_question_turn: int = -1000


def humor_window(state: DirectorState) -> bool:
    """Return permission for optional humor; this never requests a joke."""
    return (
        not state.correction_turn
        and not state.slow_down_mode
        and not state.learner_tired
        and not state.learner_silent
        and state.humor_enabled
        and state.turn_index - state.last_joke_turn >= max(8, state.humor_cooldown_turns)
    )


def decide(
    state: DirectorState,
    learner_input: str,
    memory: dict[str, Any] | None = None,
) -> Move:
    """Select exactly one move using code-owned rules and a reproducible seed."""
    memory = memory or {}
    text = learner_input.strip().casefold()
    if state.turn_index == 0:
        return Move("GREET_AND_PROPOSE_TOPIC", "first_turn")
    if any(token in text for token in _EXIT_REQUESTS):
        return Move("WRAP_UP", "learner_requested_exit")

    if any(token in text for token in _CANT_DO_SIGNALS) and (
        memory.get("active_exercise") or memory.get("last_exercise")
    ):
        return Move("ADAPT_INPUT", "learner_cannot_use_current_input_mode")
    if (not text or text in _CONFUSED_SIGNALS) and (
        memory.get("active_exercise") or memory.get("last_exercise")
    ):
        return Move("CLARIFY", "learner_confused_about_open_exercise")
    if any(token in text for token in _OFFTOPIC_SIGNALS) and (
        memory.get("active_exercise") or memory.get("last_exercise")
    ):
        return Move("RETURN_TO_TASK", "offtopic_during_open_exercise")
    if text in _AFFIRM_SIGNALS and memory.get("revealed_exercise"):
        return Move("SHOW_ANSWER", "learner_affirmed_without_answer")
    if text in _AFFIRM_SIGNALS and memory.get("active_exercise"):
        return Move("SHOW_ANSWER", "learner_affirmed_without_answer")
    if text in _AFFIRM_SIGNALS and memory.get("selected_topic"):
        return Move("START_EXERCISE", "affirmative_advances_to_next_exercise")

    if memory.get("topic_just_selected"):
        return Move("START_TOPIC", "learner_selected_topic")

    if any(token in text for token in _DRILL_REQUESTS):
        reason = (
            "learner_requested_exercise"
            if memory.get("active_exercise")
            else "no_schedule_eligible_exercise"
        )
        return Move("START_EXERCISE", reason)

    if _is_direct_question(text):
        facts = tuple(
            value for value in memory.get("question_facts", ()) if isinstance(value, str) and value
        )
        return Move("ANSWER_QUESTION", "learner_question", facts=facts)

    submission = memory.get("exercise_submission")
    if isinstance(submission, dict) and submission.get("outcome") in {
        "correct",
        "partial",
        "incorrect",
    }:
        return Move(
            "EVALUATE_EXERCISE",
            "learner_answered_active_exercise",
            exercise_outcome=str(submission["outcome"]),
            exercise_hint=str(submission.get("hint", "")),
        )

    analysis = memory.get("japanese_analysis")
    if isinstance(analysis, dict) and analysis.get("classified"):
        tag = analysis.get("tag")
        if tag and tag != "unclassified":
            grammar_ids = set(analysis.get("grammar_pattern_ids", ()))
            recast = None
            recast_source = "bank"
            recast_terms: tuple[str, ...] = ()
            recast_grammar_ids: tuple[str, ...] = ()
            if analysis.get("verified_recast") and analysis.get("recast_unit_id"):
                recast = (
                    str(analysis["verified_recast"]),
                    (str(analysis["recast_unit_id"]),),
                )
                recast_source = "gated"
                recast_terms = tuple(str(item) for item in analysis.get("recast_terms", ()))
                recast_grammar_ids = tuple(
                    str(item) for item in analysis.get("recast_grammar_ids", ())
                )
            elif grammar_ids:
                recast = _verified_phrase(memory, grammar_ids=grammar_ids)
            if int(analysis.get("repeat_count", 1)) >= 2:
                if recast is None:
                    return Move("ACKNOWLEDGE_JAPANESE", "classified_error_without_verified_recast")
                if state.correction_style == "recast_only":
                    return Move(
                        "RECAST",
                        "recast_only_persona",
                        recast[0],
                        recast[1],
                        recast_source=recast_source,
                        unit_terms=recast_terms,
                        unit_grammar_ids=recast_grammar_ids,
                    )
                return Move(
                    "EXPLAIN",
                    "repeated_classified_error",
                    recast[0],
                    recast[1],
                    recast_source=recast_source,
                    unit_terms=recast_terms,
                    unit_grammar_ids=recast_grammar_ids,
                )
            if recast is None:
                return Move("ACKNOWLEDGE_JAPANESE", "classified_error_without_verified_recast")
            return Move(
                "RECAST",
                "first_classified_error",
                verified_recast=recast[0],
                unit_ids=recast[1],
                recast_source=recast_source,
                unit_terms=recast_terms,
                unit_grammar_ids=recast_grammar_ids,
            )

    if isinstance(analysis, dict) and analysis.get("japanese_input"):
        return Move("ACKNOWLEDGE_JAPANESE", "learner_used_japanese")

    if any(token in text for token in _POSITIVE_REQUESTS):
        return Move("PRAISE_SPECIFIC", "learner_reported_progress")
    if any(token in text for token in _THANKS_REQUESTS):
        return Move("ACKNOWLEDGE", "learner_thanked")
    if any(token in text for token in _LISTENING_REQUESTS):
        return Move("ACKNOWLEDGE", "learner_is_listening")

    if not text or any(token in text for token in _SLOW_REQUESTS):
        if state.consecutive_slow_requests >= 1:
            return Move("SLOW_DOWN", "repeated_comprehension_signal")
        return Move("BACKCHANNEL", "first_comprehension_signal")
    if any(token in text for token in _CALLBACK_REQUESTS) and memory.get("last_topic"):
        return Move("CALLBACK", "explicit_reference_to_previous_topic")
    if state.question_pause_turns and (
        state.turn_index - state.last_question_turn <= state.question_pause_turns
    ):
        return Move("CONTINUE", "persona_question_spacing")
    return Move("ASK_QUESTION", "continue_conversation")


def _is_direct_question(text: str) -> bool:
    return (
        "?" in text
        or "？" in text
        or any(
            phrase in text
            for phrase in ("что значит", "почему", "как сказать", "как будет", "что такое")
        )
    )


def advance_state(
    state: DirectorState,
    learner_input: str,
    move: Move,
    *,
    humor_emitted: bool = False,
) -> DirectorState:
    """Return the next state; at least eight turns separate any two jokes."""
    normalized = learner_input.strip().casefold()
    slow_signal = state.turn_index > 0 and (
        not normalized or any(token in normalized for token in _SLOW_REQUESTS)
    )
    recovered = any(signal in normalized for signal in _RECOVERED_SIGNALS)
    tired = any(signal in normalized for signal in _TIRED_SIGNALS)
    return DirectorState(
        seed=state.seed,
        turn_index=state.turn_index + 1,
        consecutive_slow_requests=state.consecutive_slow_requests + 1 if slow_signal else 0,
        last_joke_turn=state.turn_index if humor_emitted else state.last_joke_turn,
        learner_tired=(state.learner_tired and not recovered) or tired,
        learner_silent=not normalized,
        humor_cooldown_turns=state.humor_cooldown_turns,
        humor_enabled=state.humor_enabled,
        correction_style=state.correction_style,
        question_pause_turns=state.question_pause_turns,
        last_question_turn=(
            state.turn_index
            if move.kind in {"ASK_QUESTION", "START_TOPIC", "START_EXERCISE", "ANSWER_QUESTION"}
            else state.last_question_turn
        ),
    )
