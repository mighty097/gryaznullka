"""Deterministic conversation policy; the language model never chooses the move."""

from __future__ import annotations

import random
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


@dataclass(frozen=True, slots=True)
class Move:
    kind: MoveKind
    reason: str
    verified_recast: str | None = None
    unit_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DirectorState:
    seed: int = 1
    turn_index: int = 0
    consecutive_slow_requests: int = 0
    last_joke_turn: int = 0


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
        recast = analysis.get("verified_recast")
        if tag and tag != "unclassified":
            if int(analysis.get("repeat_count", 1)) >= 2:
                return Move("EXPLAIN", "repeated_classified_error")
            if not recast:
                return Move("ASK_QUESTION", "classified_error_without_verified_recast")
            return Move(
                "RECAST",
                "first_classified_error",
                verified_recast=str(recast),
                unit_ids=tuple(analysis.get("unit_ids", ())),
            )

    if not text or any(token in text for token in _SLOW_REQUESTS):
        if state.consecutive_slow_requests >= 1:
            return Move("SLOW_DOWN", "repeated_comprehension_signal")
        return Move("BACKCHANNEL", "first_comprehension_signal")
    if any(token in text for token in _DRILL_REQUESTS):
        return Move("MICRO_DRILL", "learner_requested_practice")
    if any(token in text for token in _CALLBACK_REQUESTS) and memory.get("last_topic"):
        return Move("CALLBACK", "explicit_reference_to_previous_topic")
    if any(token in text for token in _POSITIVE_REQUESTS):
        return Move("PRAISE_SPECIFIC", "learner_reported_progress")

    can_joke = (
        state.turn_index - state.last_joke_turn >= 8
        and not (isinstance(analysis, dict) and analysis.get("classified"))
        and random.Random(state.seed + state.turn_index).randrange(8) == 0
    )
    if can_joke:
        return Move("JOKE", "seeded_humor_budget")
    if "?" in text or "？" in text or any(word in text for word in ("почему", "как", "что значит")):
        return Move("EXPLAIN", "learner_question")
    return Move("ASK_QUESTION", "continue_conversation")


def advance_state(
    state: DirectorState,
    learner_input: str,
    move: Move,
) -> DirectorState:
    """Return the next state; at least eight turns separate any two jokes."""
    normalized = learner_input.strip().casefold()
    slow_signal = state.turn_index > 0 and (
        not normalized or any(token in normalized for token in _SLOW_REQUESTS)
    )
    return DirectorState(
        seed=state.seed,
        turn_index=state.turn_index + 1,
        consecutive_slow_requests=state.consecutive_slow_requests + 1 if slow_signal else 0,
        last_joke_turn=state.turn_index if move.kind == "JOKE" else state.last_joke_turn,
    )
