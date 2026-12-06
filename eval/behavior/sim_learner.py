"""Scripted synthetic learners and a deliberately noisy local fake chat client."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from typing import Any

from japanese_sensei.teacher.director import (
    DirectorState,
    Move,
    advance_state,
    decide,
)
from japanese_sensei.teacher.personas import compile_character, load_characters
from japanese_sensei.teacher.protocol import Segment, TeacherTurnPlan, compose_turn
from japanese_sensei.teacher.talk import _grounded_fallback, _reply_is_grounded, _slot_for_move


class NoisyFakeClient:
    """Returns invalid learner-facing language so the protocol must fall back safely."""

    def chat(self, model, messages, schema, *, temperature=0.0):
        payload = json.loads(messages[-1]["content"])
        return json.dumps(
            {"action": payload["required_action"], "ru_slots": ["каталог fallback"]},
            ensure_ascii=False,
        ), {"simulated_noise": True}


_INPUTS = (
    "не понимаю",
    "не понимаю",
    "я не могу писать на хирагане",
    "Что?",
    "да",
    "да",
    "да",
    "ao",
    "ао",
    "ao и あ",
    "",
    "при чём тут жест руки?",
    "qwerty asdf zxcv без смысла 123456 poiuyt lkjhgf mnbvcx",
    "как будет красный?",
    "わたしはが学生です。",
    "りんご食べます。",
    "食べるます。",
    "почему は и が разные?",
    "я устал, но хочу ещё один пример",
    "частично понял",
    "что значит かお?",
    "я бодрый и готов продолжить",
    "спасибо",
    "пока",
)
_BANK_PHRASES = (
    ("わたしは学生です。", "vocab:kao"),
    ("かおです。", "vocab:kao"),
    ("あお", "vocab:ao"),
    ("いえ", "vocab:ie"),
    ("きく", "vocab:kiku"),
    ("こえ", "vocab:koe"),
)


def _memory_for_input(value: str, repeat: int) -> dict[str, Any]:
    if any(signal in value.casefold() for signal in ("не могу", "нет клавиатуры")):
        return {"active_exercise": _SIM_EXERCISE, "last_exercise": _SIM_EXERCISE}
    if value.strip().casefold() in {"что?", "что", "не понял", "непонятно"}:
        return {"active_exercise": _SIM_EXERCISE, "last_exercise": _SIM_EXERCISE}
    if any(signal in value.casefold() for signal in ("при чём тут", "при чем тут", "жест руки")):
        return {"active_exercise": _SIM_EXERCISE, "last_exercise": _SIM_EXERCISE}
    if "почему は" in value:
        return {
            "question_facts": (
                "Частица «ва» обозначает тему высказывания; «га» выделяет предмет сообщения "
                "или вводит новую информацию.",
            )
        }
    if "что значит" in value:
        return {"question_facts": ("Слово «као» означает «лицо».",)}
    if "わたしはが" in value:
        return {
            "japanese_analysis": {
                "japanese_input": True,
                "classified": True,
                "tag": "particle",
                "grammar_pattern_ids": ["grammar:adjacent-wa-ga-particles"],
                "verified_recast": "わたしは学生です。",
                "recast_unit_id": "vocab:kao",
                "recast_terms": ["わたし", "は", "学生", "です"],
                "recast_grammar_ids": ["grammar:noun-copula-desu"],
                "repeat_count": repeat,
            },
        }
    if "りんご食べます" in value:
        return {
            "japanese_analysis": {
                "japanese_input": True,
                "classified": True,
                "tag": "particle",
                "grammar_pattern_ids": ["grammar:invalid-wo-verb-frame"],
                "repeat_count": repeat,
            }
        }
    if "食べるます" in value:
        return {
            "japanese_analysis": {
                "japanese_input": True,
                "classified": True,
                "tag": "conjugation",
                "grammar_pattern_ids": ["grammar:invalid-masu-attachment"],
                "repeat_count": repeat,
            }
        }
    if "частично понял" in value:
        return {
            "exercise_submission": {
                "outcome": "partial",
                "hint": "Уточни значение слова, а не только общую категорию.",
            }
        }
    if any(char in value for char in "あいうえおかきくけこ"):
        return {"japanese_analysis": {"japanese_input": True}}
    return {}


_SIM_EXERCISE = {
    "id": "kana:a:ex:identify-choice",
    "kind": "choose_sound",
    "skill": "recognize",
    "prompt_ru": "Выбери приблизительное звучание первого знака.",
    "accept": ["а"],
    "choices": ["а", "и", "у"],
    "answer_mode": "choice",
    "_unit_meaning_ru": "звук «а»",
    "schedule_eligible": False,
    "mastery_eligible": False,
}


def _teacher_turn(
    move: Move,
    persona: dict[str, Any],
    index: int,
    learner_input: str,
    rng: random.Random,
    memory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    input_memory = _memory_for_input(learner_input, repeat=1)
    memory = {
        "selected_topic": {"title_ru": "Первые звуки хираганы"},
        "last_topic": "Первые звуки хираганы",
        "active_exercise": _SIM_EXERCISE,
        "last_exercise": _SIM_EXERCISE,
        **input_memory,
        **(memory or {}),
    }
    if move.kind == "GREET_AND_PROPOSE_TOPIC":
        memory["selected_topic"] = {"title_ru": "Первые звуки хираганы"}
    slot = _slot_for_move(move, persona, "A0", memory, learner_input)
    formal = persona.get("address_form") == "вы"
    concise_replies = {
        "GREET_AND_PROPOSE_TOPIC": "Здравствуйте. Выберите тему для занятия."
        if formal
        else "Привет. Выбери тему для занятия.",
        "BACKCHANNEL": "Понял: непонятный фрагмент разберём отдельно.",
        "SLOW_DOWN": "Сделаем паузу и разберём один шаг.",
        "RECAST": "Здесь достаточно частицы «ва»: «га» лишняя.",
        "ASK_QUESTION": "Какой пример разберём следующим?",
        "ACKNOWLEDGE": "Понял. Продолжим с новым примером.",
        "ACKNOWLEDGE_JAPANESE": "Принял японскую фразу. Что ты хотел выразить?",
        "PRAISE_SPECIFIC": "Ты заметил конкретную часть ответа.",
        "JOKE": "Частицы сегодня тоже спорят за место.",
        "CALLBACK": "Вернёмся к выбранной теме и разберём пример.",
        "CONTINUE": "Сравним следующий пример и его значение.",
        "EXPLAIN": "Эта трудность повторилась. Сравним две формы.",
        "MICRO_DRILL": "Потренируем один короткий пример.",
        "WRAP_UP": "Спасибо за занятие. До встречи.",
    }
    if move.kind == "ANSWER_QUESTION" and move.facts:
        slot = replace(
            slot,
            fallback_text="{fact:1}",
            fallback_variants=("{fact:1}",) * 5,
        )
    elif move.kind == "WRAP_UP":
        slot = replace(
            slot,
            fallback_text="Спасибо за занятие. До встречи.",
            fallback_variants=("Спасибо за занятие. До встречи.",) * 5,
        )
    elif move.kind in concise_replies:
        slot = replace(slot, fallback_text=concise_replies[move.kind])
    action = move.kind.casefold()
    phrase, phrase_unit = _BANK_PHRASES[index % len(_BANK_PHRASES)]
    parts = (
        [Segment("ja", move.verified_recast, "bank", move.unit_ids or ("vocab:kao",))]
        if move.kind == "RECAST" and move.verified_recast
        else [Segment("ja", phrase, "bank", (phrase_unit,))]
    )
    if float(persona.get("language_mix", {}).get("A0", {}).get("ja", 0.0)) >= 0.2:
        parts.append(Segment("ja", "あお", "bank", ("vocab:ao",)))
    parts.append(slot)
    plan = TeacherTurnPlan(
        action=action,
        allowed_actions=(action,),
        parts=tuple(parts),
        allowed_units={
            "vocab:kao": {"わたし", "は", "学生", "です", "かお"},
            "vocab:ao": {"あお"},
            "vocab:ie": {"いえ"},
            "vocab:kiku": {"きく"},
            "vocab:koe": {"こえ"},
        },
        allowed_grammar_ids=(),
        open_task=str(
            (
                memory.get("active_exercise")
                or memory.get("revealed_exercise")
                or memory.get("last_exercise")
                or {}
            ).get("prompt_ru", "Первые звуки хираганы")
        ),
        last_learner_utterance=learner_input,
        last_teacher_utterance=str(memory.get("last_teacher_utterance", "")),
        seed=rng.randrange(1_000_000),
        turn_index=index,
    )
    segments = compose_turn(plan, NoisyFakeClient())
    adjusted_segments = []
    task = plan.open_task
    previous_teacher = plan.last_teacher_utterance
    for segment in segments:
        if segment.lang == "ru" and not _reply_is_grounded(
            segment.text,
            task=task,
            learner_input=learner_input,
            previous_teacher=plan.last_teacher_utterance,
            move=move,
        ):
            segment = Segment(
                "ru",
                _grounded_fallback(move, memory, formal, variant=index),
                "template",
                status="fallback",
            )
        if (
            segment.lang == "ru"
            and previous_teacher
            and segment.text.strip().casefold() == previous_teacher.strip().casefold()
        ):
            segment = Segment(
                "ru",
                _grounded_fallback(move, memory, formal, variant=index + 1),
                "template",
                status="fallback",
            )
        adjusted_segments.append(segment)
    segments = adjusted_segments
    mood = (
        "tired"
        if "устал" in learner_input.casefold()
        else "silent"
        if not learner_input.strip()
        else "energetic"
        if "бодрый" in learner_input.casefold()
        else "neutral"
    )
    selected_topic = memory.get("selected_topic")
    topic_title = (
        str(selected_topic.get("title_ru"))
        if isinstance(selected_topic, dict) and selected_topic.get("title_ru")
        else str(memory.get("last_topic") or "")
    )
    return {
        "move": move.kind,
        "segments": [
            {
                "lang": item.lang,
                "text": item.text,
                "source": item.source,
                "status": item.status,
                "verified": item.lang != "ja" or item.source in {"bank", "gated"},
            }
            for item in segments
        ],
        "correction_count": 1 if move.kind in {"RECAST", "EXPLAIN"} else 0,
        "joke": move.kind == "JOKE",
        "slow_down": move.kind == "SLOW_DOWN",
        "learner_tired": mood == "tired",
        "learner_mood": mood,
        "exercise_submission_outcome": input_memory.get("exercise_submission", {}).get("outcome"),
        "topic_offer": move.kind == "GREET_AND_PROPOSE_TOPIC",
        "learner_input": learner_input,
        "memory_evidence": False,
        "fallback_used": any(item.status == "fallback" for item in segments),
        "open_task": task,
        "topic_title": topic_title,
        "last_teacher_utterance": plan.last_teacher_utterance,
        "bank_fact": move.verified_recast or (move.facts[0] if move.facts else None),
    }


def simulate_dialogue(
    character_id: str,
    seed: int,
    learner_inputs: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    rng = random.Random(seed)
    character = compile_character(load_characters()[character_id])
    state = DirectorState(
        seed=seed,
        humor_enabled=character["humor_enabled"],
        humor_cooldown_turns=character["humor_cooldown_turns"],
        correction_style=character["correction_style"],
        question_pause_turns=character["question_pause_turns"],
    )
    turns: list[dict[str, Any]] = []
    active_exercise: dict[str, Any] | None = dict(_SIM_EXERCISE)
    last_exercise: dict[str, Any] | None = active_exercise
    last_teacher_utterance = ""
    romaji_exercise = {
        "id": "vocab:ao:ex:reverse",
        "kind": "ru_to_ja",
        "skill": "write",
        "prompt_ru": "Запиши по-японски слово «синий цвет».",
        "accept": ["ао"],
        "answer_mode": "kana_transcription",
        "_unit_meaning_ru": "синий цвет",
        "schedule_eligible": True,
        "mastery_eligible": True,
    }
    romaji_exercise_used = False
    stagnant_turns = 0
    stagnation_stage = 0
    last_move_kind: str | None = None
    scripted_inputs = _INPUTS if learner_inputs is None else learner_inputs
    for index in range(len(scripted_inputs) + 1):
        learner_input = "" if index == 0 else scripted_inputs[index - 1]
        memory = {
            "selected_topic": {"title_ru": "Первые звуки хираганы"},
            "last_topic": "Первые звуки хираганы",
            "active_exercise": active_exercise,
            "last_exercise": last_exercise,
            "last_teacher_utterance": last_teacher_utterance,
            **_memory_for_input(learner_input, repeat=1),
        }
        if index == 0:
            move = decide(state, "", memory)
        elif learner_input.strip().casefold() in {"ao", "ао"}:
            memory["exercise_submission"] = {"outcome": "correct", "hint": ""}
            move = Move("EVALUATE_EXERCISE", "kana_transcription_correct")
            active_exercise = None
        elif learner_input.strip().casefold() == "ao и あ":
            memory["exercise_submission"] = {"outcome": "incorrect", "hint": ""}
            move = Move("EVALUATE_EXERCISE", "mixed_script_answer")
            active_exercise = None
        elif learner_input.strip().casefold() in {"да", "ага", "угу", "ок"}:
            if active_exercise is not None:
                memory["revealed_exercise"] = active_exercise
                move = Move("SHOW_ANSWER", "affirmative_shows_answer")
                last_exercise = active_exercise
                active_exercise = None
            elif not romaji_exercise_used:
                active_exercise = romaji_exercise
                last_exercise = active_exercise
                romaji_exercise_used = True
                memory["active_exercise"] = active_exercise
                move = Move("START_EXERCISE", "affirmative_next_exercise")
            else:
                move = Move("WRAP_UP", "affirmative_exercises_complete")
        else:
            move = decide(state, learner_input, memory)
            if last_exercise is not None and (
                "при чём тут" in learner_input.casefold()
                or "при чем тут" in learner_input.casefold()
                or "жест руки" in learner_input.casefold()
                or "qwerty" in learner_input.casefold()
                or "красный" in learner_input.casefold()
            ):
                move = Move("RETURN_TO_TASK", "offtopic_or_unintelligible")
        if move.kind == "EVALUATE_EXERCISE" and memory.get("exercise_submission"):
            last_exercise = romaji_exercise
        progress = (
            move.kind
            in {
                "GREET_AND_PROPOSE_TOPIC",
                "START_TOPIC",
                "START_EXERCISE",
                "EVALUATE_EXERCISE",
                "SHOW_ANSWER",
            }
            or (move.kind == "ANSWER_QUESTION" and bool(move.facts))
            or (move.kind in {"RECAST", "EXPLAIN"} and bool(move.verified_recast or move.facts))
        )
        strategy_change = move.kind in {"ADAPT_INPUT", "CLARIFY", "RETURN_TO_TASK"}
        if move.kind == last_move_kind and move.kind in {
            "ADAPT_INPUT",
            "CLARIFY",
            "RETURN_TO_TASK",
        }:
            strategy_change = False
        if not progress and not strategy_change and move.kind != "WRAP_UP":
            if stagnant_turns >= 2:
                if stagnation_stage == 0:
                    move = Move("CLARIFY", "stagnation_simplify")
                    strategy_change = True
                elif stagnation_stage == 1 and last_exercise is not None:
                    memory["revealed_exercise"] = last_exercise
                    move = Move("SHOW_ANSWER", "stagnation_show_answer")
                    progress = True
                elif stagnation_stage == 2 and not romaji_exercise_used:
                    active_exercise = romaji_exercise
                    last_exercise = active_exercise
                    memory["active_exercise"] = active_exercise
                    romaji_exercise_used = True
                    move = Move("START_EXERCISE", "stagnation_light_exercise")
                    progress = True
                else:
                    move = Move("WRAP_UP", "stagnation_end")
                stagnant_turns = 0
                stagnation_stage += 1
            else:
                stagnant_turns += 1
        else:
            stagnant_turns = 0
        memory["active_exercise"] = active_exercise
        memory["last_exercise"] = last_exercise
        turn = _teacher_turn(move, character, index, learner_input, rng, memory)
        turn["progress"] = progress or move.kind == "WRAP_UP"
        turn["strategy_change"] = strategy_change
        turn["stagnant_turns"] = stagnant_turns
        last_teacher_utterance = next(
            (segment["text"] for segment in turn["segments"] if segment["lang"] == "ru"),
            last_teacher_utterance,
        )
        turns.append(turn)
        state = advance_state(state, learner_input, move, humor_emitted=move.kind == "JOKE")
        last_move_kind = move.kind
        if learner_inputs is not None and move.kind == "WRAP_UP":
            break
    return {
        "character_id": character_id,
        "seed": seed,
        "level": "A0",
        "language_mix": character["language_mix"]["A0"],
        "turns": turns,
    }


def simulate_suite(dialogs: int, seed: int) -> list[dict[str, Any]]:
    characters = sorted(load_characters())
    return [
        simulate_dialogue(character, seed + index)
        for character in characters
        for index in range(dialogs)
    ]
