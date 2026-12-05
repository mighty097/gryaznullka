"""Terminal conversation loop driven by the deterministic Director."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.model_gateway import OllamaChatClient
from japanese_sensei.teacher.director import DirectorState, Move, advance_state, decide
from japanese_sensei.teacher.protocol import RussianSlot, Segment, TeacherTurnPlan, compose_turn

_JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]")
_TOPICS = (
    "знакомство и приветствия",
    "повседневные дела",
    "учёба и технологии",
)
_ERROR_LABELS_RU = {
    "particle": "частицы",
    "conjugation": "формы глаголов",
    "reading": "чтение",
    "script": "запись знаков",
    "vocab-confusion": "различение слов",
    "word-order": "порядок слов",
    "politeness": "вежливые формы",
}


def load_persona(path: str | Path | None = None) -> dict[str, Any]:
    persona_path = (
        Path(path).expanduser().resolve()
        if path is not None
        else Path(__file__).resolve().parents[3] / "content" / "teacher" / "persona.yaml"
    )
    raw = yaml.safe_load(persona_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError(f"Unsupported teacher persona: {persona_path}")
    if not isinstance(raw.get("name"), str) or not raw["name"].strip():
        raise ValueError("Teacher persona must define a non-empty name")
    for field in ("tone", "rules"):
        values = raw.get(field)
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(value, str) or not value.strip() for value in values)
        ):
            raise ValueError(f"Teacher persona must define non-empty {field} entries")
    language_mix = raw.get("language_mix")
    if not isinstance(language_mix, dict) or "A0" not in language_mix:
        raise ValueError("Teacher persona must define language ratios including A0")
    for level, ratio in language_mix.items():
        if (
            not isinstance(ratio, dict)
            or set(ratio) != {"ru", "ja"}
            or any(
                not isinstance(value, (int, float)) or not 0 <= value <= 1
                for value in ratio.values()
            )
            or abs(ratio["ru"] + ratio["ja"] - 1.0) > 0.001
        ):
            raise ValueError(f"Invalid language ratio for {level}")
    return raw


class FakeTeacherLLM:
    """Deterministic fake for offline CLI acceptance; never emits Japanese."""

    _TEXT = {
        "greet_and_propose_topic": "Привет. Давай начнём со знакомства: как тебя зовут?",
        "ask_question": "Что ты хотел бы обсудить? Можно отвечать коротко.",
        "explain": "Разберём это спокойно и по шагам.",
        "recast": "Сравни свою фразу с проверенным вариантом.",
        "micro_drill": "Давай потренируем один короткий пример.",
        "praise_specific": "Ты сам заметил, что получилось, — это хороший ориентир.",
        "joke": "Короткая пауза для улыбки — и возвращаемся к японскому.",
        "backchannel": "Скажи, что именно непонятно, и разберём это спокойно.",
        "callback": "Вернёмся к теме, которую уже обсуждали.",
        "slow_down": "Давай медленнее. Я буду использовать больше русского и короткие фразы.",
        "wrap_up": "На сегодня остановимся. В следующий раз продолжим с этой темы.",
    }

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]:
        request = json.loads(messages[1]["content"])
        action = request["required_action"]
        slots = request["ru_slots"]
        result = {
            "action": action,
            "ru_slots": [self._TEXT.get(action, "Продолжим спокойно и по шагам.") for _ in slots],
        }
        return json.dumps(result, ensure_ascii=False), {"fake": True, "eval_count": 0}


@dataclass(frozen=True, slots=True)
class TalkResult:
    session_id: str
    turns: int
    final_state: DirectorState


def classify_learner_japanese(
    text: str,
    validator: JapaneseValidator | None,
    known_terms: set[str],
    grammar_progress: Mapping[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Return conservative diagnostic metadata; never invent a corrected sentence."""
    if not _JAPANESE_RE.search(text) or validator is None or not known_terms:
        return {
            "japanese_input": bool(_JAPANESE_RE.search(text)),
            "classified": False,
            "tag": "unclassified",
            "issues": [],
        }
    result = validator.validate(
        text,
        known_terms=known_terms,
        max_new_terms=0,
        grammar_progress=grammar_progress,
    )
    if result.accepted:
        return {"japanese_input": True, "classified": False, "tag": None, "issues": []}
    issues = result.issues
    tags: set[str] = set()
    grammar_tag_map = {
        "grammar:repeated-particle": "particle",
        "grammar:incompatible-case-particle-sequence": "particle",
        "grammar:invalid-wo-stative-predicate": "particle",
        "grammar:invalid-wo-verb-frame": "particle",
        "grammar:invalid-masu-attachment": "conjugation",
        "grammar:polite-verb-copula": "politeness",
        "grammar:invalid-i-adjective-na-attributive": "word-order",
    }
    tags.update(
        grammar_tag_map[pattern_id]
        for pattern_id in result.grammar_pattern_ids
        if pattern_id in grammar_tag_map
    )
    for issue in issues:
        lowered = issue.casefold()
        if any(token in lowered for token in ("particle", "case_particle")):
            tags.add("particle")
        elif any(token in lowered for token in ("reading", "furigana")):
            tags.add("reading")
        elif any(token in lowered for token in ("conjugation", "verb_form")):
            tags.add("conjugation")
        elif "polite" in lowered or "politeness" in lowered:
            tags.add("politeness")
        elif "script" in lowered:
            tags.add("script")
    tag = (
        next(iter(tags))
        if len(tags) == 1
        and result.grammar_status not in {"unclassified", "insufficient_confidence"}
        else "unclassified"
    )
    return {
        "japanese_input": True,
        "classified": tag in ERROR_TAGS and tag != "unclassified",
        "tag": tag,
        "issues": list(issues),
        "grammar_status": result.grammar_status,
        "verified_recast": None,
    }


def _slot_for_move(
    move: Move, persona: dict[str, Any], level: str, memory: dict[str, Any]
) -> RussianSlot:
    language_ratio = persona["language_mix"].get(level, persona["language_mix"]["A0"])
    weak_spots = memory.get("weak_spots", [])
    weak_hint = (
        ", ".join(_ERROR_LABELS_RU.get(str(item), str(item)) for item in weak_spots[:2])
        or "текущий материал"
    )
    topic = _TOPICS[0]
    style = (
        f"Тон: {', '.join(persona.get('tone', []))}. "
        "Ты локальный AI-учитель, не человек; не выдумывай прошлое; "
        "не хвали пустыми фразами; одно замечание за ход. "
    )
    if move.kind == "GREET_AND_PROPOSE_TOPIC":
        instruction = (
            f"Представься как {persona['name']}, предложи тему «{topic}» "
            "и задай один простой вопрос. "
            f"Уровень {level}; целевая доля ru={language_ratio['ru']:.0%}, "
            f"ja={language_ratio['ja']:.0%}."
        )
        fallback = f"Привет. Давай начнём с темы «{topic}»: как тебя зовут?"
    elif move.kind == "SLOW_DOWN":
        instruction = (
            "Снизь темп, используй больше русского и короткие фразы. Не добавляй японский."
        )
        fallback = "Давай медленнее. Я буду объяснять по-русски и короткими шагами."
    elif move.kind == "WRAP_UP":
        instruction = "Коротко заверши беседу без выдуманного обещания или воспоминания."
        fallback = "На сегодня остановимся. В следующий раз продолжим с этой темы."
    elif move.kind == "RECAST":
        instruction = (
            "Предложи сравнить ответ с уже подготовленной проверенной фразой; не создавай японский."
        )
        fallback = "Сравни свою фразу с проверенным вариантом."
    elif move.kind == "EXPLAIN":
        instruction = (
            "Не формулируй новое правило японского и не придумывай исправление. "
            f"Нейтрально отметь повторяющуюся трудность ({weak_hint}) и предложи разобрать "
            "её на проверенном примере."
        )
        fallback = "Эта трудность повторилась. Давай разберём её на проверенном примере."
    elif move.kind == "MICRO_DRILL":
        instruction = "Предложи одно короткое упражнение по уже изученному материалу."
        fallback = "Давай потренируем один короткий пример."
    elif move.kind == "PRAISE_SPECIFIC":
        instruction = (
            "Отметь только конкретное действие или замеченный учеником прогресс, "
            "без пустой похвалы."
        )
        fallback = "Ты сам заметил, что получилось, — это хороший ориентир."
    elif move.kind == "JOKE":
        instruction = (
            "Сделай одну очень лёгкую доброжелательную ремарку на русском, не про ошибку ученика."
        )
        fallback = "Короткая пауза для улыбки — и возвращаемся к японскому."
    elif move.kind == "CALLBACK":
        instruction = "Нейтрально вернись к теме из доступной памяти, не придумывая детали."
        fallback = "Вернёмся к теме, которую уже обсуждали."
    elif move.kind == "BACKCHANNEL":
        instruction = (
            "Коротко уточни, что именно осталось непонятным; не добавляй оценку или похвалу."
        )
        fallback = "Скажи, что именно непонятно, и разберём это спокойно."
    else:
        instruction = (
            f"Задай один короткий вопрос для продолжения беседы; учти слабые места: {weak_hint}."
        )
        fallback = "Что ты хотел бы обсудить? Можно отвечать коротко."
    return RussianSlot("teacher_reply", style + instruction, fallback)


def run_talk(
    learner: LearnerStore,
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    seed: int = 1,
    fake_llm: bool = True,
    model: str = "qwen3.5:4b",
    ollama_url: str = "http://127.0.0.1:11434",
    persona: dict[str, Any] | None = None,
    validator: JapaneseValidator | None = None,
    known_terms: set[str] | None = None,
) -> TalkResult:
    persona = persona or load_persona()
    llm = FakeTeacherLLM() if fake_llm else OllamaChatClient(base_url=ollama_url)
    profile = learner.get_profile() or {"current_level": "A0"}
    level = str(profile.get("current_level", "A0"))
    state = DirectorState(seed=seed)
    recent_mistakes = learner.list_recent_mistakes(days=14, limit=3)
    weakness_notes = learner.list_memory_notes(limit=3, category="weakness")
    memory: dict[str, Any] = {
        "weak_spots": [note["title"] for note in weakness_notes]
        + [row["tag"] for row in recent_mistakes],
        "error_counts": {},
    }
    session_id = learner.start_session(
        "conversation",
        focus="terminal conversation",
        model_provider="fake" if fake_llm else "ollama",
        model_name="fake-llm" if fake_llm else model,
    )
    turn_count = 0

    def emit_turn(learner_input: str) -> Move:
        nonlocal state, turn_count
        analysis = classify_learner_japanese(
            learner_input,
            validator,
            known_terms or set(),
            learner.get_grammar_pattern_progress(),
        )
        if analysis.get("classified"):
            error_key = "|".join(sorted(analysis.get("issues", [])))
            error_counts = memory["error_counts"]
            error_counts[error_key] = error_counts.get(error_key, 0) + 1
            analysis["repeat_count"] = error_counts[error_key]
        turn_memory = {**memory, "japanese_analysis": analysis}
        move = decide(state, learner_input, turn_memory)
        action = move.kind.casefold()
        slot = _slot_for_move(move, persona, level, memory)
        parts: tuple[Segment | RussianSlot, ...]
        allowed_units: dict[str, set[str]] = {}
        if move.kind == "RECAST" and move.verified_recast and move.unit_ids:
            parts = (
                Segment("ja", move.verified_recast, "bank", move.unit_ids),
                slot,
            )
            allowed_units = {unit_id: known_terms or set() for unit_id in move.unit_ids}
        else:
            parts = (slot,)
        plan = TeacherTurnPlan(
            action=action,
            allowed_actions=(action,),
            parts=parts,
            allowed_units=allowed_units,
            allowed_grammar_ids=set(),
            model=model,
        )
        segments = compose_turn(plan, llm)
        stored_segments = [
            {"lang": item.lang, "text": item.text, "source": item.source, "status": item.status}
            for item in segments
        ]
        learner.record_dialog_turn(session_id, state.turn_index, move.kind, stored_segments)
        for item in segments:
            output_fn(f"{item.lang.upper()}> {item.text}")
        turn_count += 1
        state = advance_state(state, learner_input, move)
        return move

    try:
        emit_turn("")
        memory["last_topic"] = _TOPICS[0]
        while True:
            try:
                learner_input = input_fn("Ты> ")
            except EOFError:
                break
            move = emit_turn(learner_input)
            if move.kind == "WRAP_UP":
                break
    finally:
        learner.finish_session(session_id, f"Диалоговых ходов: {turn_count}")
    return TalkResult(session_id, turn_count, state)
