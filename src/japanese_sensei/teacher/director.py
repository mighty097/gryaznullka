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
]

_SLOW_REQUESTS = ("не понимаю", "непонятно", "помедленнее", "медленнее")
_EXIT_REQUESTS = ("/выход", "/exit", "пока", "завершить беседу")
_DRILL_REQUESTS = ("упражнение", "потренируем", "повторим")
_CALLBACK_REQUESTS = ("вернёмся", "вернемся", "как раньше", "прошлая тема")
_POSITIVE_REQUESTS = ("получилось", "понял", "поняла", "верно")
_TIRED_SIGNALS = ("устал", "устала", "усталость", "нет сил", "хватит", "перерыв")
_RECOVERED_SIGNALS = ("я готов", "я готова", "мне лучше", "можем продолжить", "давай дальше")


@dataclass(frozen=True, slots=True)
class Move:
    kind: MoveKind
    reason: str
    verified_recast: str | None = None
    unit_ids: tuple[str, ...] = ()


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


def humor_window(state: DirectorState) -> bool:
    """Return permission for optional humor; this never requests a joke."""
    return (
        not state.correction_turn
        and not state.slow_down_mode
        and not state.learner_tired
        and not state.learner_silent
        and state.turn_index - state.last_joke_turn >= 8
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

    analysis = memory.get("japanese_analysis")
    if (
        isinstance(analysis, dict)
        and analysis.get("japanese_input")
        and not analysis.get("classified")
    ):
        return Move("ASK_QUESTION", "japanese_error_not_classified")
    if isinstance(analysis, dict) and analysis.get("classified"):
        tag = analysis.get("tag")
        if tag and tag != "unclassified":
            if int(analysis.get("repeat_count", 1)) >= 2:
                return Move("EXPLAIN", "repeated_classified_error")
            grammar_ids = set(analysis.get("grammar_pattern_ids", ()))
            recast = _verified_phrase(memory, grammar_ids=grammar_ids) if grammar_ids else None
            if recast is None:
                return Move("ASK_QUESTION", "classified_error_without_verified_recast")
            return Move(
                "RECAST",
                "first_classified_error",
                verified_recast=recast[0],
                unit_ids=recast[1],
            )

    if not text or any(token in text for token in _SLOW_REQUESTS):
        if state.consecutive_slow_requests >= 1:
            return Move("SLOW_DOWN", "repeated_comprehension_signal")
        return Move("BACKCHANNEL", "first_comprehension_signal")
    if any(token in text for token in _DRILL_REQUESTS):
        phrase = _verified_phrase(memory)
        if phrase is not None:
            return Move("MICRO_DRILL", "learner_requested_practice", phrase[0], phrase[1])
        return Move("ASK_QUESTION", "no_machine_verified_drill_material")
    if any(token in text for token in _CALLBACK_REQUESTS) and memory.get("last_topic"):
        return Move("CALLBACK", "explicit_reference_to_previous_topic")
    if any(token in text for token in _POSITIVE_REQUESTS):
        return Move("PRAISE_SPECIFIC", "learner_reported_progress")

    if "?" in text or "？" in text or any(word in text for word in ("почему", "как", "что значит")):
        return Move("EXPLAIN", "learner_question")
    phrase = _verified_phrase(memory)
    if phrase is not None:
        return Move("ASK_QUESTION", "continue_conversation", phrase[0], phrase[1])
    return Move("ASK_QUESTION", "continue_conversation")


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
    )
