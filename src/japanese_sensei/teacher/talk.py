"""Terminal conversation loop driven by the deterministic Director."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.model_gateway import OllamaChatClient
from japanese_sensei.teacher.director import (
    DirectorState,
    Move,
    advance_state,
    decide,
    humor_window,
)
from japanese_sensei.teacher.protocol import (
    ChatClient,
    RussianSlot,
    Segment,
    TeacherTurnPlan,
    compose_turn,
)
from japanese_sensei.teacher.topics import propose_topics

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
_TIRED_SIGNALS = ("устал", "устала", "нет сил", "хватит", "перерыв")
_RECOVERED_SIGNALS = ("я готов", "я готова", "мне лучше", "можем продолжить", "давай дальше")
_BACKCHANNEL_FALLBACKS = (
    "Давай разберём это спокойно и по одному шагу.",
    "Можно не торопиться. С чего начнём разбор?",
    "Остановимся на одном месте и посмотрим внимательнее.",
    "Давай уточним, какая часть сейчас вызывает вопрос.",
    "Пойдём медленнее и оставим только одну мысль за раз.",
)
_WRAP_UP_FALLBACKS = (
    "На сегодня закончим. Спасибо за разговор.",
    "Здесь поставим точку и продолжим в другой раз.",
    "На этом остановимся. К теме можно будет вернуться позже.",
    "Завершим на сегодня. Спасибо, что позанимался.",
    "Пока закончим беседу. До следующего раза.",
)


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


def load_humor_style(path: str | Path | None = None) -> dict[str, Any]:
    style_path = (
        Path(path).expanduser().resolve()
        if path is not None
        else Path(__file__).resolve().parents[3] / "content" / "teacher" / "humor_style.yaml"
    )
    raw = yaml.safe_load(style_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError(f"Unsupported teacher humor style: {style_path}")
    examples = raw.get("examples")
    forbidden = raw.get("forbidden")
    if not isinstance(examples, list) or not 10 <= len(examples) <= 15:
        raise ValueError("Humor style must contain 10–15 few-shot examples")
    if any(
        not isinstance(item, dict)
        or not isinstance(item.get("context"), str)
        or not item["context"].strip()
        or not isinstance(item.get("style"), str)
        or not item["style"].strip()
        or not isinstance(item.get("illustration"), str)
        or not item["illustration"].strip()
        for item in examples
    ):
        raise ValueError("Each humor style example needs context and style")
    if not isinstance(forbidden, list) or len(forbidden) < 6:
        raise ValueError("Humor style must define its prohibited topics")
    return raw


class FakeTeacherLLM:
    """Deterministic fake for offline CLI acceptance; never emits Japanese."""

    _TEXT = {
        "greet_and_propose_topic": "Привет. Выбери одну из трёх тем выше.",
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
        if "humor" in schema.get("properties", {}):
            return json.dumps({"humor": None}), {"fake": True, "eval_count": 0}
        request = json.loads(messages[1]["content"])
        action = request["required_action"]
        slots = request["ru_slots"]
        facts = slots[0].get("facts", []) if slots else []
        slot_text = self._TEXT.get(action, "Продолжим спокойно и по шагам.")
        if action == "backchannel":
            slot_text = (
                "Понял: {fact:1}. Давай разберём это спокойно."
                if facts
                else "Давай разберём это спокойно."
            )
        elif action == "wrap_up" and facts:
            slot_text = "Сегодня мы выбрали тему {fact:1}. Спасибо за разговор."
        result = {
            "action": action,
            "ru_slots": [slot_text for _ in slots],
        }
        return json.dumps(result, ensure_ascii=False), {"fake": True, "eval_count": 0}


@dataclass(frozen=True, slots=True)
class TalkResult:
    session_id: str
    turns: int
    final_state: DirectorState
    humor_samples: tuple[dict[str, Any], ...] = ()
    turn_metrics: tuple[dict[str, Any], ...] = ()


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
        "grammar:adjacent-wa-ga-particles": "particle",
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
        "grammar_pattern_ids": list(result.grammar_pattern_ids),
        "grammar_status": result.grammar_status,
    }


def _slot_for_move(
    move: Move,
    persona: dict[str, Any],
    level: str,
    memory: dict[str, Any],
    learner_input: str = "",
) -> RussianSlot:
    language_ratio = persona["language_mix"].get(level, persona["language_mix"]["A0"])
    weak_spots = memory.get("weak_spots", [])
    weak_hint = (
        ", ".join(_ERROR_LABELS_RU.get(str(item), str(item)) for item in weak_spots[:2])
        or "текущий материал"
    )
    selected_topic = memory.get("selected_topic")
    topic = selected_topic.get("title_ru") if isinstance(selected_topic, dict) else _TOPICS[0]
    style = (
        f"Тон: {', '.join(persona.get('tone', []))}. "
        "Ты локальный AI-учитель, не человек; не выдумывай прошлое; "
        "не хвали пустыми фразами; одно замечание за ход. "
    )
    if move.kind == "GREET_AND_PROPOSE_TOPIC":
        instruction = (
            f"Представься как {persona['name']}, предложи выбрать одну из трёх тем, "
            "которые перечислены отдельным блоком кода, и задай один простой вопрос. "
            f"Уровень {level}; целевая доля ru={language_ratio['ru']:.0%}, "
            f"ja={language_ratio['ja']:.0%}."
        )
        fallback = f"Привет. Выбери тему «{topic}» или назови другую из списка."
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
    fact_values: tuple[str, ...] = ()
    fallback_variants: tuple[str, ...] = ()
    fact_mode = move.kind in {"BACKCHANNEL", "WRAP_UP"}
    if move.kind == "BACKCHANNEL":
        if learner_input.strip():
            fact_values = ("ты написал, что пока не понимаешь",)
        fallback_variants = _BACKCHANNEL_FALLBACKS
        instruction = (
            "Сформулируй естественный короткий ответ только из разрешённых связок и маркеров "
            "переданных фактов. Не делай выводов об освоении или ошибках. "
            "Факт вставляй дословно через {fact:1}; можно вернуть только нейтральную "
            "просьбу уточнить."
        )
    elif move.kind == "WRAP_UP":
        if topic:
            fact_values = (f"«{topic}»",)
        fallback_variants = _WRAP_UP_FALLBACKS
        instruction = (
            "Естественно заверши разговор. Используй только разрешённые связки и переданные "
            "маркеры фактов; не утверждай, что ученик что-либо освоил или выучил. "
            "Можно сказать: «Сегодня мы выбрали тему {fact:1}». Если используешь факт, "
            "вставь его дословно через маркер."
        )
    return RussianSlot(
        "teacher_reply",
        style + instruction,
        fallback,
        fact_mode=fact_mode,
        fact_values=fact_values,
        fallback_variants=fallback_variants,
    )


def _is_topic_decline(text: str) -> bool:
    normalized = text.strip().casefold()
    if normalized in {"нет", "другая", "другую", "не хочу"}:
        return True
    return any(
        phrase in normalized
        for phrase in (
            "другая тема",
            "другую тему",
            "не хочу эту",
            "не подходит",
            "не интересно",
            "следующая тема",
        )
    )


def _choose_topic(
    text: str,
    proposals: list[dict[str, Any]],
    current: dict[str, Any] | None,
) -> dict[str, Any] | None:
    normalized = text.strip().casefold()
    if not normalized or _is_topic_decline(normalized):
        return None
    if normalized in {"1", "2", "3"}:
        index = int(normalized) - 1
        return proposals[index] if index < len(proposals) else None
    for topic in proposals:
        title = topic["title_ru"].casefold()
        if title in normalized or normalized in title:
            return topic
        title_words = [word for word in re.findall(r"[а-яёa-z0-9]+", title) if len(word) >= 5]
        if title_words and any(word in normalized for word in title_words):
            return topic
    return current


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
    verified_bank: list[dict[str, Any]] | None = None,
    show_machine_label: bool = True,
    topic_catalog: list[dict[str, Any]] | None = None,
    llm_client: ChatClient | None = None,
) -> TalkResult:
    persona = persona or load_persona()
    humor_style = load_humor_style()
    llm = llm_client or (FakeTeacherLLM() if fake_llm else OllamaChatClient(base_url=ollama_url))
    profile = learner.get_profile() or {"current_level": "A0"}
    level = str(profile.get("current_level", "A0"))
    state = DirectorState(seed=seed)
    recent_mistakes = learner.list_recent_mistakes(days=14, limit=3)
    weakness_notes = learner.list_memory_notes(limit=3, category="weakness")
    profile_preferences = profile.get("preferences", {})
    interest_tags = (
        profile_preferences.get("interest_tags", profile_preferences.get("interests", []))
        if isinstance(profile_preferences, dict)
        else []
    )
    due_cards = learner.list_due_cards(limit=100)
    verified_bank_items = [
        item
        for item in (verified_bank or [])
        if item.get("unit_status") == "machine_verified"
        and item.get("phrase_status") == "machine_verified"
    ]
    available_unit_ids = {str(item["unit_id"]) for item in verified_bank_items}
    known_unit_ids = {
        row["content_id"]
        for row in learner.connection.execute("SELECT DISTINCT content_id FROM cards")
    }
    proposals = [
        proposal.as_dict()
        for proposal in propose_topics(
            {
                "level": level,
                "available_unit_ids": available_unit_ids,
                "known_unit_ids": known_unit_ids,
                "due_ids": {row["content_id"] for row in due_cards},
                "weak_spots": [row["tag"] for row in recent_mistakes]
                + [note["title"] for note in weakness_notes],
                "weak_grammar_ids": {
                    row["content_id"]
                    for row in recent_mistakes
                    if str(row["content_id"]).startswith("grammar:")
                },
                "interest_tags": interest_tags if isinstance(interest_tags, list) else [],
                "recent_topic_ids": learner.list_recent_topic_ids(limit=3),
                "seed": seed,
            },
            k=12,
            topics=topic_catalog,
        )
    ]
    memory: dict[str, Any] = {
        "weak_spots": [note["title"] for note in weakness_notes]
        + [row["tag"] for row in recent_mistakes],
        "error_counts": {},
        "verified_bank": verified_bank_items,
        "topic_proposals": proposals,
        "displayed_topic_ids": [item["id"] for item in proposals[:3]],
        "selected_topic": proposals[0] if proposals else None,
        "last_topic": proposals[0]["title_ru"] if proposals else None,
    }
    dialogue_history: list[dict[str, str]] = []
    last_humor: str | None = None
    humor_samples: list[dict[str, Any]] = []
    turn_metrics: list[dict[str, Any]] = []
    session_id = learner.start_session(
        "conversation",
        focus=(f"topic:{proposals[0]['id']}" if proposals else "terminal conversation"),
        model_provider="fake" if fake_llm else "ollama",
        model_name="fake-llm" if fake_llm else model,
    )
    turn_count = 0

    def emit_turn(learner_input: str) -> Move:
        nonlocal state, turn_count, last_humor
        dialogue_history.append({"role": "learner", "text": learner_input})
        extra_topic_note: Segment | None = None
        if state.turn_index > 0 and proposals:
            selected = _choose_topic(learner_input, proposals, memory.get("selected_topic"))
            if selected is not None and selected["id"] != memory.get("selected_topic", {}).get(
                "id"
            ):
                memory["selected_topic"] = selected
                learner.update_session_focus(session_id, f"topic:{selected['id']}")
            elif _is_topic_decline(learner_input):
                next_topic = next(
                    (item for item in proposals if item["id"] not in memory["displayed_topic_ids"]),
                    None,
                )
                if next_topic is not None:
                    memory["selected_topic"] = next_topic
                    memory["displayed_topic_ids"].append(next_topic["id"])
                    learner.update_session_focus(session_id, f"topic:{next_topic['id']}")
                    extra_topic_note = Segment(
                        "ru",
                        f"Тогда следующая тема — «{next_topic['title_ru']}».",
                        "template",
                    )
            selected_topic = memory.get("selected_topic")
            if isinstance(selected_topic, dict):
                memory["last_topic"] = selected_topic["title_ru"]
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
        selected_topic = memory.get("selected_topic")
        selected_unit_ids = (
            set(selected_topic.get("unit_ids", [])) if isinstance(selected_topic, dict) else set()
        )
        topic_bank = [
            item for item in memory["verified_bank"] if item["unit_id"] in selected_unit_ids
        ]
        turn_memory = {**memory, "verified_bank": topic_bank, "japanese_analysis": analysis}
        move = decide(state, learner_input, turn_memory)
        action = move.kind.casefold()
        slot = _slot_for_move(move, persona, level, memory, learner_input)
        humor_state = replace(
            state,
            correction_turn=bool(analysis.get("classified")) or move.kind == "RECAST",
            slow_down_mode=move.kind == "SLOW_DOWN",
            learner_tired=(
                state.learner_tired
                and not any(signal in learner_input.casefold() for signal in _RECOVERED_SIGNALS)
            )
            or any(signal in learner_input.casefold() for signal in _TIRED_SIGNALS),
            learner_silent=not learner_input.strip(),
        )
        humor_allowed = humor_window(humor_state)
        parts: tuple[Segment | RussianSlot, ...]
        allowed_units: dict[str, set[str]] = {}
        parts_list: list[Segment | RussianSlot] = []
        if move.kind == "GREET_AND_PROPOSE_TOPIC" and proposals:
            titles = [item["title_ru"] for item in proposals[:3]]
            options_text = (
                "Темы на выбор: "
                + "; ".join(f"{index + 1}) {title}" for index, title in enumerate(titles))
                + "."
            )
            parts_list.append(Segment("ru", options_text, "template"))
        if extra_topic_note is not None:
            parts_list.append(extra_topic_note)
        if move.verified_recast and move.unit_ids:
            parts_list.append(
                Segment("ja", move.verified_recast, "bank", move.unit_ids),
            )
            allowed_units = {
                str(item["unit_id"]): set(item.get("terms", []))
                for item in topic_bank
                if item["unit_id"] in move.unit_ids
            }
        parts_list.append(slot)
        parts = tuple(parts_list)
        plan = TeacherTurnPlan(
            action=action,
            allowed_actions=(action,),
            parts=parts,
            allowed_units=allowed_units,
            allowed_grammar_ids=set(),
            model=model,
            humor_window=humor_allowed,
            humor_context=tuple(dialogue_history[-3:]),
            humor_topic=str(memory.get("last_topic") or ""),
            humor_style_examples=tuple(humor_style["examples"]),
            previous_humor=last_humor,
            seed=seed,
            turn_index=state.turn_index,
        )
        segments = compose_turn(plan, llm)
        turn_metrics.append(
            {
                "turn_index": state.turn_index,
                "move": move.kind,
                **plan.metrics,
            }
        )
        stored_segments = [
            {"lang": item.lang, "text": item.text, "source": item.source, "status": item.status}
            for item in segments
        ]
        learner.record_dialog_turn(session_id, state.turn_index, move.kind, stored_segments)
        for item in segments:
            label = " (проверено машиной)" if item.lang == "ja" and show_machine_label else ""
            output_fn(f"{item.lang.upper()}> {item.text}{label}")
        humor_emitted = bool(plan.metrics.get("humor_emitted"))
        if humor_emitted:
            last_humor = next(
                item.text
                for item in reversed(segments)
                if item.lang == "ru" and item.source == "llm_ru"
            )
            humor_samples.append(
                {
                    "turn_index": state.turn_index,
                    "topic": str(memory.get("last_topic") or ""),
                    "context": list(dialogue_history[-3:]),
                    "humor": last_humor,
                }
            )
        dialogue_history.append(
            {"role": "teacher", "text": " ".join(item.text for item in segments)}
        )
        turn_count += 1
        state = advance_state(state, learner_input, move, humor_emitted=humor_emitted)
        return move

    try:
        emit_turn("")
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
    return TalkResult(
        session_id,
        turn_count,
        state,
        tuple(humor_samples),
        tuple(turn_metrics),
    )
