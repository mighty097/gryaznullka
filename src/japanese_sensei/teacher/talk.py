"""Interactive teacher conversation with a model-led dialogue and code-owned learning tools."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.grammar_catalog import load_grammar_catalog
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.lesson_runner import evaluate_answer_outcome
from japanese_sensei.skills import skill_for_exercise
from japanese_sensei.teacher.conversation import (
    ConversationClient,
    ConversationEngine,
    ConversationError,
    ConversationUnavailableError,
    OllamaConversationClient,
)
from japanese_sensei.teacher.director import (
    DirectorState,
    Move,
    _is_direct_question,
    advance_state,
    decide,
    humor_window,
)
from japanese_sensei.teacher.explanations import explanation_facts, load_explanations
from japanese_sensei.teacher.personas import compile_character, load_characters
from japanese_sensei.teacher.protocol import (
    ChatClient,
    RussianSlot,
    Segment,
    TeacherTurnPlan,
    compose_turn,
    gate_japanese,
)
from japanese_sensei.teacher.tools import LearningTools
from japanese_sensei.teacher.topics import load_topics, propose_topics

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
_CANT_DO_INPUTS = ("не могу", "нет клавиатуры", "не умею писать", "не могу ввести")
_CONFUSED_INPUTS = ("что?", "что", "не понял", "не поняла", "непонятно")
_AFFIRMATIVE_INPUTS = {"да", "ага", "угу", "ок", "окей", "хорошо", "понятно"}
_OFFTOPIC_INPUTS = ("при чём тут", "при чем тут", "не по теме", "жест руки")
_WRAP_UP_FALLBACKS = (
    "На сегодня закончим. Спасибо за разговор.",
    "Здесь поставим точку и продолжим в другой раз.",
    "На этом остановимся. К теме можно будет вернуться позже.",
    "Завершим на сегодня. Спасибо, что позанимался.",
    "Пока закончим беседу. До следующего раза.",
)
_ASK_FALLBACKS = (
    "Какую часть темы разберём следующей?",
    "Что в этом примере хочется уточнить?",
    "Продолжим с одного короткого вопроса?",
    "Какой следующий шаг будет полезнее?",
    "Что уже понятно, а что пока вызывает вопрос?",
    "Хочешь разобрать следующий пример из этой темы?",
    "На каком месте остановимся подробнее?",
    "Что попробуем понять следующим шагом?",
)
_CONTINUE_FALLBACKS = (
    "Продолжим шаг за шагом.",
    "Остановимся на одном примере.",
    "Сейчас важнее понять основу.",
    "Пойдём дальше без спешки.",
    "Оставим эту мысль и продолжим.",
    "Сосредоточимся на текущем задании.",
    "Сделаем следующий небольшой шаг.",
    "Вернёмся к материалу темы.",
)
_ACK_FALLBACKS = (
    "Принял. Продолжим от этой фразы.",
    "Вижу твою реплику. Давай разберём её смысл.",
    "Хорошо, возьмём эту фразу за отправную точку.",
    "Понял. Сосредоточимся на том, что ты хотел выразить.",
    "Принял ответ. Можно уточнить его смысл.",
    "Эта реплика принята. Продолжим с ней.",
    "Хорошо. Разберём следующий шаг на её основе.",
    "Я получил твою фразу. Давай двигаться дальше.",
)
_BACKCHANNEL_FALLBACKS = (
    "Понял: какая часть осталась неясной?",
    "Хорошо, что именно вызывает вопрос?",
    "Уточним, где возникла трудность.",
    "Можно начать с той части, которая сейчас кажется сложной.",
    "Понял, что стоит разобрать в первую очередь?",
    "Сосредоточимся на одном непонятном фрагменте.",
    "Что именно хочется прояснить?",
    "Хорошо, с какой мысли продолжим?",
)
_SLOW_DOWN_FALLBACKS = (
    "Давай медленнее. Я буду объяснять по-русски и короткими шагами.",
    "Снизим темп и оставим только одну мысль.",
    "Остановимся на одном коротком примере.",
    "Не торопимся. Сначала разберём основу.",
    "Сделаем паузу и продолжим с простого шага.",
    "Я сокращу объяснение и буду двигаться постепенно.",
    "Возьмём меньше материала за один раз.",
    "Сейчас важнее ясность, а не скорость.",
)
_PRAISE_FALLBACKS = (
    "Ты сам заметил, что получилось, — это хороший ориентир.",
    "Ты проверил ответ самостоятельно. Это полезный шаг.",
    "В этот раз ты сам отметил результат.",
    "Ты обратил внимание на конкретное изменение.",
    "Хорошо, что ты проверил себя, а не стал угадывать.",
    "Ты сам отследил результат этой попытки.",
    "Это конкретный шаг вперёд в работе с заданием.",
    "Ты заметил результат и можешь на него опереться.",
)
_CALLBACK_FALLBACKS = (
    "Вернёмся к теме, которую уже открыли.",
    "Продолжим с предыдущей темы.",
    "Снова обратимся к выбранному материалу.",
    "Вернёмся к тому разделу, который обсуждали.",
    "Продолжим от прошлой темы, не меняя направление.",
    "Откроем снова знакомый материал.",
    "Возьмём следующий шаг в прежней теме.",
    "Снова сосредоточимся на выбранном разделе.",
)
_EXPLAIN_FALLBACKS = (
    "Эта трудность повторилась. Разберём её по одному признаку.",
    "Снова возникло то же место. Сосредоточимся на одном различии.",
    "Эту часть стоит разобрать отдельно и без спешки.",
    "Вернёмся к проверенному примеру и рассмотрим его структуру.",
    "Здесь повторилась знакомая трудность; не будем добавлять новые правила.",
    "Остановимся на одной детали и сравним её с примером.",
    "Пока ограничимся этим затруднением и одним проверенным ориентиром.",
    "Разберём повторившуюся ошибку на одном доступном фрагменте.",
)
_FORMAL_ASK_FALLBACKS = (
    "Какую часть темы разберём следующей?",
    "Что в этом примере хотелось бы уточнить?",
    "Продолжим с одного короткого вопроса?",
    "Какой следующий шаг будет полезнее?",
    "Что уже понятно, а что пока вызывает вопрос?",
    "Разберём следующий пример из этой темы?",
    "На каком месте остановимся подробнее?",
    "Что попробуем понять следующим шагом?",
)
_FORMAL_BACKCHANNEL_FALLBACKS = (
    "Понял: какая часть осталась для вас неясной?",
    "Уточните, что именно вызывает у вас вопрос.",
    "Можно начать с той части, которая кажется вам сложной.",
    "Сосредоточимся на одном фрагменте, который вам непонятен.",
    "Что именно вы хотели бы прояснить?",
    "Подскажите, где возникла трудность.",
    "С какой мысли вам удобнее продолжить?",
    "Уточните, что стоит разобрать в первую очередь.",
)
_FORMAL_SLOW_DOWN_FALLBACKS = (
    "Давайте медленнее. Я буду объяснять по-русски и короткими шагами.",
    "Снизим темп и оставим только одну мысль.",
    "Остановимся на одном коротком примере.",
    "Не торопимся. Сначала разберём основу.",
    "Сделаем паузу и продолжим с простого шага.",
    "Я сокращу объяснение и буду двигаться постепенно.",
    "Возьмём меньше материала за один раз.",
    "Сейчас важнее ясность, а не скорость.",
)
_FORMAL_PRAISE_FALLBACKS = (
    "Вы сами заметили, что получилось, — это хороший ориентир.",
    "Вы проверили ответ самостоятельно. Это полезный шаг.",
    "В этот раз вы сами отметили результат.",
    "Вы обратили внимание на конкретное изменение.",
    "Хорошо, что вы проверили себя, а не стали угадывать.",
    "Вы сами отследили результат этой попытки.",
    "Это конкретный шаг вперёд в работе с заданием.",
    "Вы заметили результат и можете на него опереться.",
)
_FORMAL_ACK_FALLBACKS = (
    "Принял вашу реплику. Продолжим от неё.",
    "Вижу вашу реплику. Давайте разберём её смысл.",
    "Хорошо, возьмём эту фразу за отправную точку.",
    "Понял. Сосредоточимся на том, что вы хотели выразить.",
    "Принял ответ. Можно уточнить его смысл.",
    "Эта реплика принята. Продолжим с ней.",
    "Хорошо. Разберём следующий шаг на её основе.",
    "Я получил вашу фразу. Давайте двигаться дальше.",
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


def _adapt_exercise_prompt(prompt: str, formal: bool) -> str:
    if not formal:
        return prompt
    imperatives = {
        "Запиши": "Запишите",
        "Выбери": "Выберите",
        "Скажи": "Скажите",
        "Напиши": "Напишите",
        "Прочитай": "Прочитайте",
        "Переведи": "Переведите",
        "Ответь": "Ответьте",
    }
    return re.sub(
        r"^(Запиши|Выбери|Скажи|Напиши|Прочитай|Переведи|Ответь)\b",
        lambda match: imperatives[match.group(1)],
        prompt,
    )


def _address_form(text: str, formal: bool) -> str:
    if formal:
        replacements = (
            (r"\bтебе\b", "вам"),
            (r"\bтебя\b", "вас"),
            (r"\bтвой\b", "ваш"),
            (r"\bтвоя\b", "ваша"),
            (r"\bтвоё\b", "ваше"),
            (r"\bтвои\b", "ваши"),
            (r"\bтвою\b", "вашу"),
            (r"\bтвоим\b", "вашим"),
            (r"\bты\b", "вы"),
            (r"\bвыбери\b", "выберите"),
            (r"\bзапиши\b", "запишите"),
            (r"\bскажи\b", "скажите"),
            (r"\bпосмотри\b", "посмотрите"),
            (r"\bсравни\b", "сравните"),
            (r"\bпроверь\b", "проверьте"),
            (r"\bсверь\b", "сверьте"),
            (r"\bответь\b", "ответьте"),
            (r"\bнапиши\b", "напишите"),
            (r"\bпопробуй\b", "попробуйте"),
            (r"\bвспомни\b", "вспомните"),
            (r"\bпомни\b", "помните"),
            (r"\bобрати\b", "обратите"),
            (r"\bвыдели\b", "выделите"),
            (r"\bотметь\b", "отметьте"),
            (r"\bпрочитай\b", "прочитайте"),
            (r"\bпереведи\b", "переведите"),
            (r"\bразбери\b", "разберите"),
            (r"\bсосредоточься\b", "сосредоточьтесь"),
            (r"\bсделай\b", "сделайте"),
            (r"\bповтори\b", "повторите"),
            (r"\bдавай\b", "давайте"),
            (r"\bхочешь\b", "хотите"),
            (r"\bможешь\b", "можете"),
            (r"\bготов\b", "готовы"),
        )
    else:
        replacements = (
            (r"\bвыбери(?:те)?\b", "выбери"),
            (r"\bзапиши(?:те)?\b", "запиши"),
            (r"\bскажи(?:те)?\b", "скажи"),
            (r"\bпосмотри(?:те)?\b", "посмотри"),
            (r"\bсравни(?:те)?\b", "сравни"),
            (r"\bпроверь(?:те)?\b", "проверь"),
            (r"\bсверь(?:те)?\b", "сверь"),
            (r"\bответь(?:те)?\b", "ответь"),
            (r"\bнапиши(?:те)?\b", "напиши"),
            (r"\bпопробуй(?:те)?\b", "попробуй"),
            (r"\bвспомни(?:те)?\b", "вспомни"),
            (r"\bпомни(?:те)?\b", "помни"),
            (r"\bобрати(?:те)?\b", "обрати"),
            (r"\bвыдели(?:те)?\b", "выдели"),
            (r"\bотметь(?:те)?\b", "отметь"),
            (r"\bпрочитай(?:те)?\b", "прочитай"),
            (r"\bпереведи(?:те)?\b", "переведи"),
            (r"\bразбери(?:те)?\b", "разбери"),
            (r"\bсосредоточь(?:тесь|ся)\b", "сосредоточься"),
            (r"\bсделай(?:те)?\b", "сделай"),
            (r"\bповтори(?:те)?\b", "повтори"),
            (r"\bдавайте\b", "давай"),
            (r"\bвам\b", "тебе"),
            (r"\bвас\b", "тебя"),
            (r"\bваш\b", "твой"),
            (r"\bваша\b", "твоя"),
            (r"\bваше\b", "твоё"),
            (r"\bваши\b", "твои"),
            (r"\bвы\b", "ты"),
            (r"\bхотите\b", "хочешь"),
            (r"\bможете\b", "можешь"),
            (r"\bготовы\b", "готов"),
        )
    for pattern, replacement in replacements:
        text = re.sub(
            pattern,
            lambda match, replacement=replacement: (
                replacement.capitalize() if match.group(0)[0].isupper() else replacement
            ),
            text,
            flags=re.IGNORECASE,
        )
    return text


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
        "answer_question": "{fact:1}",
        "start_topic": "Начнём с подготовленного задания.",
        "start_exercise": "Начнём упражнение.",
        "acknowledge_japanese": "Принял. Продолжим от этой фразы.",
        "continue": "Продолжим шаг за шагом.",
        "acknowledge": "Пожалуйста. Продолжим, когда будешь готов.",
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


def _run_conversation_loop(
    learner: LearnerStore,
    *,
    session_id: str,
    state: DirectorState,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    model: str,
    persona: dict[str, Any],
    validator: JapaneseValidator | None,
    known_terms: set[str],
    verified_bank: list[dict[str, Any]],
    lookup_bank: list[dict[str, Any]],
    explanation_cards: list[dict[str, Any]],
    selected_topic: dict[str, Any] | None,
    topic_proposals: list[dict[str, Any]],
    client: ConversationClient,
    mode: str = "conversation",
    lesson_minutes: int = 15,
) -> TalkResult:
    toolbox = LearningTools(
        learner,
        session_id=session_id,
        validator=validator,
        verified_bank=verified_bank,
        lookup_bank=lookup_bank,
        topic_units={
            str(item.get("id", "")): list(item.get("unit_ids", []))
            for item in topic_proposals
            if item.get("id")
        },
        selected_topic_id=str(selected_topic.get("id")) if selected_topic else None,
        grammar_cards=explanation_cards,
        known_terms=known_terms,
    )
    engine = ConversationEngine(
        client,
        model=model,
        tool_handlers=toolbox.handlers(),
        validator=validator,
        known_terms=known_terms,
    )
    turn_metrics: list[dict[str, Any]] = []
    turn_count = 0
    topic_title = selected_topic.get("title_ru") if selected_topic else None
    available_topics = [
        {"id": item.get("id", ""), "title": item.get("title_ru", "")}
        for item in topic_proposals[:3]
    ]

    def lesson_state() -> dict[str, Any]:
        active = None if toolbox.active_exercise_completed else toolbox.active_exercise
        return {
            "level": str((learner.get_profile() or {}).get("current_level", "A0")),
            "topic": topic_title,
            "available_topics": available_topics,
            "default_topic_id": str(selected_topic.get("id")) if selected_topic else None,
            "open_exercise": (
                {
                    "id": active.get("id"),
                    "unit_id": active.get("unit_id"),
                    "prompt_ru": active.get("prompt_ru"),
                    "prompt_ja": active.get("prompt_ja"),
                    "answer_mode": active.get("answer_mode", "text"),
                    "response_instructions": active.get("response_instructions"),
                    "choices": active.get("choices", []),
                }
                if active
                else None
            ),
            "weak_spots": [
                item.get("tag", "") for item in learner.list_recent_mistakes(days=14, limit=3)
            ],
            "due_review_count": len(learner.list_due_cards(limit=50)),
            "mode": mode,
            "lesson_minutes": lesson_minutes,
            "exercise_target": 3 if lesson_minutes <= 10 else 4 if lesson_minutes <= 20 else 5,
            "completed_exercises": len(toolbox.checked_answers),
            "progress_facts": list(toolbox.checked_answers),
        }

    def director_advice() -> str:
        if toolbox.active_exercise and not toolbox.active_exercise_completed:
            return "Продолжай открытое упражнение, если ученик не сменил тему вопросом."
        if topic_title:
            return f"Можно предложить доступную тему «{topic_title}», но не навязывай её."
        if mode == "lesson":
            return "Предложи начать с одного доступного упражнения через next_exercise."
        return "Сначала уточни интерес ученика и предложи только доступные темы."

    def emit(result: Any) -> None:
        nonlocal turn_count
        output_fn(f"RU> {result.text}")
        ru_text = _JAPANESE_RE.sub("", result.text).strip()
        stored_segments: list[dict[str, str]] = []
        if ru_text:
            stored_segments.append(
                {"lang": "ru", "text": ru_text, "source": "llm_ru", "status": "ok"}
            )
        for fragment in result.japanese_fragments:
            stored_segments.append(
                {"lang": "ja", "text": fragment, "source": "gated_ja", "status": "ok"}
            )
        if stored_segments:
            learner.record_dialog_turn(
                session_id,
                turn_count,
                "LLM_CONVERSATION" if not result.tool_calls else "LLM_TOOL_CONVERSATION",
                stored_segments,
            )
        turn_metrics.append(
            {
                "turn_index": turn_count,
                "sources": list(result.sources),
                "tool_names": list(result.tool_names),
                "tool_calls": result.tool_calls,
                "tool_results": list(result.tool_results),
                "open_exercise_id": (
                    str(toolbox.active_exercise.get("id")) if toolbox.active_exercise else None
                ),
                "regenerations": result.regenerations,
                "removed_phrases": list(result.removed_phrases),
                "removed_sentences": list(result.removed_sentences),
                "japanese_fragments": list(result.japanese_fragments),
                "metrics": list(result.metrics),
            }
        )
        turn_count += 1

    def safe_reply(learner_input: str | None) -> Any | None:
        nonlocal turn_count
        try:
            return engine.reply(
                learner_input,
                persona_prompt=str(persona.get("character_prompt", "")),
                lesson_state=lesson_state(),
                director_advice=director_advice(),
                mode=mode,
            )
        except ConversationUnavailableError:
            raise
        except ConversationError as exc:
            output_fn(
                "RU> Не удалось подготовить безопасный ответ. Попробуем переформулировать вопрос."
            )
            turn_metrics.append(
                {
                    "turn_index": turn_count,
                    "sources": ["safety_error"],
                    "error": str(exc),
                    "tool_calls": 0,
                    "regenerations": 0,
                    "removed_phrases": [],
                    "removed_sentences": [],
                    "japanese_fragments": [],
                    "metrics": [],
                }
            )
            turn_count += 1
            return None

    try:
        initial = safe_reply(None)
        if initial is not None:
            emit(initial)
        while initial is not None:
            try:
                learner_input = input_fn("")
            except EOFError:
                break
            if not learner_input.strip():
                continue
            if re.fullmatch(
                r"\[(?:UP|DOWN|LEFT|RIGHT|HOME|END|PAGEUP|PAGEDOWN)\]",
                learner_input.strip(),
                re.IGNORECASE,
            ):
                continue
            response = safe_reply(learner_input)
            if response is None:
                break
            emit(response)
    finally:
        learner.finish_session(session_id, f"Диалоговых ходов: {turn_count}")
    return TalkResult(session_id, turn_count, state, turn_metrics=tuple(turn_metrics))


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
    analysis = {
        "japanese_input": True,
        "classified": tag in ERROR_TAGS and tag != "unclassified",
        "tag": tag,
        "issues": list(issues),
        "grammar_pattern_ids": list(result.grammar_pattern_ids),
        "grammar_status": result.grammar_status,
    }
    return _gated_simple_recast(text, analysis, validator, known_terms)


def _gated_simple_recast(
    text: str,
    analysis: dict[str, Any],
    validator: JapaneseValidator | None,
    known_terms: set[str],
) -> dict[str, Any]:
    """Construct only the exact, narrowly classified particle repairs we own."""
    grammar_ids = set(analysis.get("grammar_pattern_ids", ()))
    if validator is None:
        return analysis
    corrected = text
    if "grammar:adjacent-wa-ga-particles" in grammar_ids:
        if "はが" in corrected:
            corrected = corrected.replace("はが", "は", 1)
        elif "がは" in corrected:
            corrected = corrected.replace("がは", "が", 1)
    elif "grammar:repeated-particle" in grammar_ids:
        corrected = re.sub(r"([はがをにでへのと])\1", r"\1", corrected, count=1)
    elif "grammar:invalid-wo-stative-predicate" in grammar_ids:
        corrected = re.sub(r"を(?=(?:好き|嫌い|上手|下手))", "が", corrected, count=1)
    if corrected == text:
        return analysis
    recast_terms: set[str] = set()
    for token in validator.tagger(corrected):
        surface = str(token.surface).strip()
        if not surface or all(char in "。、，．！？!?「」『』（）()" for char in surface):
            continue
        if not (validator.dictionary.contains(surface) or surface in known_terms):
            return analysis
        recast_terms.add(surface)
    if not recast_terms:
        return analysis
    allowed_grammar = {
        item.id for item in load_grammar_catalog() if item.classification == "supported"
    }
    gate = gate_japanese(
        corrected,
        {"teacher:gated-recast": recast_terms},
        allowed_grammar,
        validator=validator,
    )
    if not gate.accepted:
        return analysis
    return {
        **analysis,
        "verified_recast": corrected,
        "recast_unit_id": "teacher:gated-recast",
        "recast_terms": sorted(recast_terms),
        "recast_grammar_ids": list(gate.grammar_pattern_ids),
        "recast_status": "machine_verified",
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
    formal = persona.get("address_form") == "вы"
    style = (
        f"Тон: {', '.join(persona.get('tone', []))}. "
        f"{persona.get('character_prompt', '')} "
        f"Целевой баланс языка: ru={language_ratio['ru']:.0%}, ja={language_ratio['ja']:.0%}. "
        f"Обращайся к ученику на «{'вы' if formal else 'ты'}». "
        "Ты локальный AI-учитель, не человек; не выдумывай прошлое; "
        "не хвали пустыми фразами; одно замечание за ход. "
    )
    fact_values: tuple[str, ...] = ()
    fallback_variants: tuple[str, ...] = ()
    fact_mode = move.kind == "WRAP_UP"
    use_model = True
    if move.kind == "GREET_AND_PROPOSE_TOPIC":
        instruction = (
            f"Коротко поприветствуй от лица {persona['name']}; список тем выводит код отдельно. "
            f"Уровень {level}; целевая доля ru={language_ratio['ru']:.0%}, "
            f"ja={language_ratio['ja']:.0%}."
        )
        fallback = (
            "Здравствуйте. Выберите тему из списка, и начнём с короткого задания."
            if formal
            else "Привет. Выбери тему из списка, и начнём с короткого задания."
        )
        use_model = False
    elif move.kind == "ANSWER_QUESTION":
        if move.facts:
            instruction = (
                "Сформулируй естественный короткий ответ по-русски. Используй только "
                "переданный факт и верни ровно маркер {fact:1}; код подставит объяснение. "
                "Не добавляй сведений от себя."
            )
            fallback = "{fact:1}"
            fact_values = move.facts
            fact_mode = True
            fallback_variants = tuple("{fact:1}" for _ in range(5))
        else:
            instruction = "Честно скажи, что сейчас не можешь надёжно объяснить этот вопрос."
            fallback = (
                "Давайте разберём это отдельно. Сначала уточним, какая часть вопроса "
                "для вас важнее всего."
                if formal
                else "Давай разберём это отдельно. Сначала уточним, какая часть вопроса "
                "для тебя важнее всего."
            )
            use_model = False
    elif move.kind == "START_TOPIC":
        exercise = memory.get("active_exercise")
        prompt = exercise.get("prompt_ru") if isinstance(exercise, dict) else None
        if prompt:
            prompt = _adapt_exercise_prompt(str(prompt), formal)
        instruction = "Начни выбранную тему конкретным вопросом из подготовленного упражнения."
        fallback = (
            f"Начнём с задания: {prompt}"
            if prompt
            else (
                f"Начнём тему «{topic}». Что вам уже известно об этом?"
                if formal
                else f"Начнём тему «{topic}». Что тебе уже известно об этом?"
            )
        )
        use_model = False
    elif move.kind == "START_EXERCISE":
        exercise = memory.get("active_exercise")
        prompt = exercise.get("prompt_ru") if isinstance(exercise, dict) else None
        if prompt:
            prompt = _adapt_exercise_prompt(str(prompt), formal)
        instruction = "Предъяви ученику реальное упражнение дословно, не заменяй его общей фразой."
        fallback = f"Задание: {prompt}" if prompt else "В этой теме пока нет доступного упражнения."
        use_model = False
    elif move.kind == "ADAPT_INPUT":
        exercise = memory.get("active_exercise") or memory.get("last_exercise")
        choices = list(exercise.get("choices", ())) if isinstance(exercise, dict) else []
        if choices:
            rendered = "; ".join(f"{index}) {value}" for index, value in enumerate(choices, 1))
            fallback = f"Хирагану вводить не нужно. Выбери вариант цифрой: {rendered}."
        else:
            fallback = (
                "Хирагану вводить не обязательно: можно написать ответ латиницей "
                "(ромадзи Hepburn) или русской транскрипцией."
            )
        instruction = "Смени способ ответа на доступный ученику, не добавляя нового задания."
        use_model = False
    elif move.kind == "CLARIFY":
        exercise = memory.get("active_exercise") or memory.get("last_exercise")
        if isinstance(exercise, dict):
            prompt = str(exercise.get("prompt_ru") or "").strip()
            choices = list(exercise.get("choices", ()))
            if choices:
                rendered = "; ".join(f"{index}) {value}" for index, value in enumerate(choices, 1))
                fallback = f"Проще: нужно выбрать один вариант — {rendered}."
            else:
                simple_prompt = (
                    prompt[0].lower() + prompt[1:] if prompt else "ответь на текущее задание"
                )
                fallback = f"Проще: {simple_prompt}"
        else:
            fallback = "Я повторю короче: вернёмся к последнему заданию."
        instruction = "Повтори смысл последней инструкции проще и короче, без новой информации."
        use_model = False
    elif move.kind == "RETURN_TO_TASK":
        exercise = memory.get("active_exercise") or memory.get("last_exercise")
        prompt = str(exercise.get("prompt_ru") or "") if isinstance(exercise, dict) else ""
        choices = list(exercise.get("choices", ())) if isinstance(exercise, dict) else []
        if choices:
            rendered = "; ".join(f"{index}) {value}" for index, value in enumerate(choices, 1))
            fallback = f"Сейчас мы разбираем это задание: {prompt} Выбери вариант: {rendered}."
        else:
            fallback = f"Вернёмся к текущему заданию: {prompt}"
        instruction = "Одной фразой верни разговор к открытому заданию, не развивая отступление."
        use_model = False
    elif move.kind == "SHOW_ANSWER":
        exercise = memory.get("revealed_exercise") or memory.get("last_exercise")
        accepted = list(exercise.get("accept", ())) if isinstance(exercise, dict) else []
        answer = str(accepted[0]) if accepted else ""
        meaning = str(exercise.get("_unit_meaning_ru", "")) if isinstance(exercise, dict) else ""
        if answer and _JAPANESE_RE.search(answer):
            explanation = (
                " Это запись слова «синий цвет»."
                if any(word in meaning.casefold() for word in ("синий", "голубой", "цвет"))
                else " Это знак для звука «а»."
                if "звук" in meaning.casefold()
                else ""
            )
            fallback = f"Ответ показан выше.{explanation}"
        else:
            explanation = (
                " Это приблизительное звучание знака."
                if "звук" in meaning.casefold()
                else " Это русская запись названия синего цвета."
                if any(word in meaning.casefold() for word in ("синий", "голубой", "цвет"))
                else " Сверь его с формулировкой задания."
            )
            fallback = (
                f"Ответ: {answer}.{explanation}"
                if answer
                else "Покажу ответ и на этом завершим задание."
            )
        instruction = (
            "Покажи правильный ответ и один короткий факт; не утверждай, что ученик его освоил."
        )
        use_model = False
    elif move.kind == "EVALUATE_EXERCISE":
        outcome = move.exercise_outcome
        hint = move.exercise_hint
        if outcome == "correct":
            fallback = "Верно. Ответ подходит к этому заданию."
        elif outcome == "partial":
            fallback = (
                "Частично верно. Осталась одна деталь — попробуйте уточнить ответ."
                if formal
                else "Частично верно. Осталась одна деталь — попробуй уточнить ответ."
            )
        else:
            prefix = "Пока неверно. " if formal else "Пока неверно. "
            safe_hint = hint if hint and not _JAPANESE_RE.search(hint) else ""
            fallback = prefix + (
                f"Первая подсказка: {safe_hint}"
                if safe_hint
                else (
                    "Посмотрите на формулировку задания и выделите, что именно нужно записать."
                    if formal
                    else "Посмотри на формулировку задания и выдели, что именно нужно записать."
                )
            )
        instruction = (
            "Коротко сообщи результат проверки ответа и, при ошибке, дай только первую подсказку."
        )
        use_model = False
    elif move.kind == "ACKNOWLEDGE_JAPANESE":
        analysis = memory.get("japanese_analysis", {})
        if move.reason == "classified_error_without_verified_recast":
            label = _ERROR_LABELS_RU.get(str(analysis.get("tag")), "одна языковая деталь")
            fallback = (
                f"Похоже, здесь стоит проверить {label}. "
                "Давай пока оставим эту фразу без исправления и разберём правило отдельно."
            )
        else:
            fallback = (
                "Принял вашу японскую фразу. Что вы хотели выразить этим ответом?"
                if formal
                else "Принял японскую фразу. Что ты хотел выразить этим ответом?"
            )
        instruction = (
            "Отреагируй на японскую реплику, не повторяй и не исправляй её "
            "без проверенного варианта."
        )
        fallback_variants = (
            (
                "Принял вашу японскую фразу. Какой смысл вы хотели передать?",
                "Вижу японский ответ. Что вы хотели сказать этой фразой?",
                "Японскую фразу заметил. Какую мысль вы хотели выразить?",
            )
            if formal
            else (
                "Принял японскую фразу. Какой смысл ты хотел передать?",
                "Вижу японский ответ. Что ты хотел сказать этой фразой?",
                "Японскую фразу заметил. Какую мысль ты хотел выразить?",
            )
        )
        use_model = False
    elif move.kind == "CONTINUE":
        instruction = "Продолжи коротким утверждением по текущей теме, не задавай вопрос."
        fallback = f"Продолжим тему «{topic}»: разберём следующий короткий пример."
    elif move.kind == "ACKNOWLEDGE":
        instruction = "Коротко и естественно отреагируй на слова ученика."
        if move.reason == "learner_thanked":
            fallback = "Пожалуйста. На сегодня можно остановиться или продолжить позже."
        elif move.reason == "learner_is_listening":
            fallback = (
                "Тогда проверим понимание: какой звук передаёт первый знак ряда гласных?"
                if "хираганы" in topic.casefold()
                else (
                    f"Тогда проверим понимание темы «{topic}»: что в ней обозначает "
                    "ключевой элемент?"
                )
            )
        else:
            fallback = f"Тогда продолжим тему «{topic}»: какой её элемент хочется проверить?"
        use_model = False
    elif move.kind == "SLOW_DOWN":
        instruction = (
            "Снизь темп, используй больше русского и короткие фразы. Не добавляй японский."
        )
        fallback = (
            _FORMAL_SLOW_DOWN_FALLBACKS[0]
            if formal
            else "Давай медленнее. Я буду объяснять по-русски и короткими шагами."
        )
    elif move.kind == "WRAP_UP":
        instruction = (
            "Коротко попрощайся и закончи разговор. Не начинай упражнение, не предлагай "
            "новое действие и не задавай вопрос. Не утверждай, что ученик что-либо освоил."
        )
        fallback = (
            "На сегодня остановимся. К теме можно вернуться позже."
            if formal
            else "На сегодня остановимся. В следующий раз продолжим с этой темы."
        )
    elif move.kind == "RECAST":
        analysis = memory.get("japanese_analysis", {})
        grammar_ids = set(analysis.get("grammar_pattern_ids", ()))
        compare = "Сравните" if formal else "Сравни"
        attention = "Обратите" if formal else "Обрати"
        if "grammar:adjacent-wa-ga-particles" in grammar_ids:
            fallback = (
                "В этой фразе частица «ва» уже обозначает тему; дополнительная частица «га» "
                f"не нужна. {compare} с вариантом выше."
            )
        elif "grammar:repeated-particle" in grammar_ids:
            fallback = (
                "Одинаковая частица повторилась подряд; оставляем одну. "
                f"{compare} с вариантом выше."
            )
        elif "grammar:invalid-wo-stative-predicate" in grammar_ids:
            fallback = (
                "В этой конструкции перед словом со значением «нравится» нужна частица «га», "
                "а не «о». "
                f"{compare} с вариантом выше."
            )
        else:
            fallback = (
                f"{compare} свою фразу с вариантом выше и {attention.lower()} внимание "
                "на одно различие."
            )
        instruction = "Коротко объясни только отмеченную ошибку, которую уже исправил код."
        use_model = False
    elif move.kind == "EXPLAIN":
        instruction = (
            "Не формулируй новое правило японского и не придумывай исправление. "
            f"Нейтрально отметь повторяющуюся трудность ({weak_hint}) и объясни одно отличие "
            "между исходной и исправленной фразой."
        )
        fallback = (
            "Эта трудность повторилась. Давайте разберём одно отличие между фразами."
            if formal
            else "Эта трудность повторилась. Давай разберём одно отличие между фразами."
        )
    elif move.kind == "MICRO_DRILL":
        instruction = "Предложи одно короткое упражнение по уже изученному материалу."
        fallback = (
            "Давайте потренируем один короткий пример."
            if formal
            else "Давай потренируем один короткий пример."
        )
    elif move.kind == "PRAISE_SPECIFIC":
        instruction = (
            "Отметь только конкретное действие или замеченный учеником прогресс, "
            "без пустой похвалы."
        )
        fallback = (
            _FORMAL_PRAISE_FALLBACKS[0]
            if formal
            else "Ты сам заметил, что получилось, — это хороший ориентир."
        )
    elif move.kind == "JOKE":
        instruction = (
            "Сделай одну очень лёгкую доброжелательную ремарку на русском, не про ошибку ученика."
        )
        fallback = "Короткая пауза для улыбки — и возвращаемся к японскому."
    elif move.kind == "CALLBACK":
        instruction = "Нейтрально вернись к теме из доступной памяти, не придумывая детали."
        fallback = (
            f"Вернёмся к теме «{memory.get('last_topic') or topic}» и разберём следующий пример."
        )
    elif move.kind == "BACKCHANNEL":
        instruction = (
            "Коротко подтверди, что услышал ученика; не добавляй факты или новую активность."
        )
        persona_name = str(persona.get("name", "")).casefold()
        if "строг" in persona_name:
            fallback = "Уточните, что именно вам осталось непонятным."
        elif "коротко" in persona_name:
            fallback = "Что именно непонятно?"
        elif "дружелюб" in persona_name:
            fallback = "Понял, что именно сейчас сбивает с толку?"
        else:
            fallback = (
                "Понял: какая часть последнего объяснения осталась для вас неясной?"
                if formal
                else "Понял: какая часть последнего объяснения осталась неясной?"
            )
    else:
        instruction = (
            f"Задай один короткий вопрос только по выбранной теме «{topic}»; "
            f"не вводи новых предметов или языковых фактов. Учти слабые места: {weak_hint}."
        )
        fallback = f"Продолжим тему «{topic}»: что в ней хотелось бы разобрать?"
        use_model = False
    if move.kind == "BACKCHANNEL":
        fallback_variants = _FORMAL_BACKCHANNEL_FALLBACKS if formal else _BACKCHANNEL_FALLBACKS
        instruction = (
            "Одной короткой фразой естественно подтверди, что услышал ученика. Не вводи "
            "новую тему, упражнение, действие или образ; не оценивай знания и не утверждай "
            "прогресс. Не используй японские слова, имена или цифры."
        )
        use_model = False
    elif move.kind == "WRAP_UP":
        if topic:
            fact_values = (f"«{topic}»",)
        fallback_variants = (
            (
                "На сегодня закончим. Спасибо за занятие.",
                "Здесь поставим точку. К теме можно вернуться позже.",
                "На сегодня остановимся. Хорошего вечера.",
                "Завершим на этом. До следующей встречи.",
                "Пока остановимся здесь. Спасибо за работу.",
            )
            if formal
            else _WRAP_UP_FALLBACKS
        )
        instruction = (
            "Коротко попрощайся и закончи разговор. Если упоминаешь выбранную тему, "
            "используй маркер {fact:1}. Не начинай новую активность и не задавай вопрос."
        )
    return RussianSlot(
        "backchannel"
        if move.kind == "BACKCHANNEL"
        else "wrap_up"
        if move.kind == "WRAP_UP"
        else "teacher_reply",
        style + instruction,
        _address_form(fallback, formal),
        fact_mode=fact_mode,
        fact_values=fact_values,
        fallback_variants=tuple(_address_form(value, formal) for value in fallback_variants),
        use_model=use_model,
    )


def _question_facts(
    learner_input: str,
    verified_bank: list[dict[str, Any]],
    explanation_cards: list[dict[str, Any]],
) -> tuple[str, ...]:
    """Resolve learner-facing answers from verified vocabulary and explanation cards."""
    japanese_terms = re.findall(r"[\u3040-\u30ff\u3400-\u9fff]+", learner_input)
    if japanese_terms:
        for term in japanese_terms:
            for item in verified_bank:
                forms = {str(item.get("headword", "")), str(item.get("kana", ""))}
                forms.update(str(value) for value in item.get("terms", ()))
                if term in forms and item.get("meaning_ru"):
                    return (f"Это слово означает «{item['meaning_ru']}».",)
    return explanation_facts(learner_input, explanation_cards)


def _pick_topic_exercise(
    topic_bank: list[dict[str, Any]],
    due_cards: list[dict[str, Any]],
    used_ids: set[str],
) -> dict[str, Any] | None:
    due_units = {str(card.get("content_id")) for card in due_cards}
    candidates: list[tuple[int, str, dict[str, Any]]] = []
    for item in topic_bank:
        if (
            item.get("unit_status") != "machine_verified"
            or item.get("phrase_status") != "machine_verified"
        ):
            continue
        for exercise in item.get("exercises", ()):
            if (
                not isinstance(exercise, dict)
                or not (exercise.get("schedule_eligible") or exercise.get("choices"))
                or not exercise.get("prompt_ru")
                or exercise.get("id") in used_ids
            ):
                continue
            if item.get("unit_type") == "kana" and not item.get("_unit_known"):
                if exercise.get("skill") == "write" or exercise.get("kind") in {
                    "sound_ru_to_kana",
                    "copy_kana",
                    "spell_kana",
                }:
                    continue
                if exercise.get("skill") not in {"recognize", "recall"} and not exercise.get(
                    "choices"
                ):
                    continue
            priority = 0 if item.get("unit_id") in due_units else 1
            enriched = dict(exercise)
            enriched["_unit_id"] = str(item["unit_id"])
            enriched["_content_id"] = str(exercise.get("grammar_pattern_id") or item["unit_id"])
            enriched["_unit_terms"] = list(item.get("terms", ()))
            enriched["_unit_type"] = str(item.get("unit_type", ""))
            enriched["_unit_meaning_ru"] = str(item.get("meaning_ru", ""))
            enriched["_unit_known"] = bool(item.get("_unit_known", False))
            enriched["answer_mode"] = exercise.get(
                "answer_mode",
                "choice"
                if exercise.get("choices")
                else "kana_transcription"
                if any(_JAPANESE_RE.search(str(value)) for value in exercise.get("accept", ()))
                else "text",
            )
            candidates.append((priority, str(exercise.get("id", "")), enriched))
    candidates.sort(key=lambda row: (row[0], row[1]))
    return dict(candidates[0][2]) if candidates else None


def _exercise_hint(exercise: dict[str, Any]) -> str:
    authored_hint = str(exercise.get("hint_ru", "")).strip()
    safe_authored_hint = bool(
        authored_hint
        and not _JAPANESE_RE.search(authored_hint)
        and not re.search(r"\b(?:gloss|fallback|slot|каталог)\b", authored_hint, re.I)
        and not re.search(r"(.{2,})（\1）", authored_hint)
    )
    if exercise.get("answer_mode") == "kana_transcription":
        note = "Можно ответить хираганой, латиницей (ромадзи Hepburn) или русской транскрипцией."
        return f"{authored_hint} {note}" if safe_authored_hint else note
    if exercise.get("answer_mode") == "choice" and exercise.get("choices"):
        rendered = "; ".join(
            f"{index}) {value}" for index, value in enumerate(exercise["choices"], 1)
        )
        return f"Можно выбрать ответ цифрой: {rendered}."
    if safe_authored_hint:
        return authored_hint
    if exercise.get("kind") in {"kana_to_sound_ru", "sound_ru_to_kana"} and (
        "а" in exercise.get("accept", [])
        or "звука «а»" in str(exercise.get("prompt_ru", "")).casefold()
    ):
        return "Вспомни первый знак ряда гласных хираганы: его звучание близко к русскому «а»."
    meaning = str(exercise.get("_unit_meaning_ru", "")).casefold()
    if any(word in meaning for word in ("синий", "голубой", "цвет")):
        return "Это название цвета. Вспомни, как называется синий или голубой цвет."
    if exercise.get("_unit_type") == "kana":
        sound = re.search(r"звук\s+[«\"]?([^»\"().,; ]+)", meaning)
        if sound:
            return f"Это знак для приблизительного звука «{sound.group(1)}»."
        return "Сначала вспомни звучание этого знака."
    return "Посмотри на формулировку задания: что именно нужно назвать или записать?"


def _reply_is_grounded(
    text: str,
    *,
    task: str,
    learner_input: str,
    previous_teacher: str,
    move: Move,
) -> bool:
    if move.kind in {"GREET_AND_PROPOSE_TOPIC", "WRAP_UP", "SHOW_ANSWER"}:
        return True
    if move.kind == "EVALUATE_EXERCISE" and move.exercise_outcome:
        return True
    if move.kind == "RECAST" and move.verified_recast:
        return True
    lowered = text.casefold()
    normalized_learner = learner_input.casefold()
    if (
        "жест руки" in lowered
        and "жест руки" in normalized_learner
        and re.search(r"при ч[её]м тут", normalized_learner)
        and "жест руки" not in task.casefold()
    ):
        return False

    def stems(value: str) -> set[str]:
        russian = {
            word[:3] if len(word) >= 4 else word
            for word in re.findall(r"[а-яё]{3,}", value.casefold())
        }
        latin = set(re.findall(r"[a-z]{2,}", value.casefold()))
        return russian | latin

    context_text = (
        f"{task} {previous_teacher} {move.exercise_hint} {move.verified_recast or ''} "
        f"{' '.join(move.facts)}"
        if move.kind == "RETURN_TO_TASK"
        else (
            f"{task} {learner_input} {previous_teacher} {move.exercise_hint} "
            f"{move.verified_recast or ''} {' '.join(move.facts)}"
        )
    )
    context_words = stems(context_text)
    reply_words = stems(lowered)
    if move.kind == "PRAISE_SPECIFIC":
        learner_words = stems(learner_input)
        return len(learner_words & reply_words) >= 2
    if len(context_words & reply_words) >= 2:
        return True
    if move.kind == "ANSWER_QUESTION" and move.facts:
        fact_words = stems(" ".join(move.facts))
        return bool(fact_words & reply_words)
    if learner_input.strip() and re.search(r"\b(?:понял|поняла|вижу|услышал|услышала)\b", lowered):
        return True
    return False


def _grounded_fallback(move: Move, memory: dict[str, Any], formal: bool, variant: int = 0) -> str:
    if move.kind == "PRAISE_SPECIFIC":
        return (
            "Вы поняли, что получилось. Это хороший ориентир."
            if formal
            else "Ты понял, что получилось. Это хороший ориентир."
        )
    exercise = (
        memory.get("active_exercise")
        or memory.get("revealed_exercise")
        or memory.get("last_exercise")
    )
    if isinstance(exercise, dict):
        prompt = str(exercise.get("prompt_ru") or "текущее задание").strip()
        choices = list(exercise.get("choices", ()))
        if choices:
            rendered = "; ".join(f"{index}) {value}" for index, value in enumerate(choices, 1))
            templates = (
                f"Вернёмся к заданию: {prompt} Выбери вариант: {rendered}.",
                f"Сейчас нужно выполнить это задание: {prompt} Варианты: {rendered}.",
                f"Сверься с заданием: {prompt} Ответь номером варианта: {rendered}.",
                f"Остаёмся на этом шаге: {prompt} Выбери один ответ: {rendered}.",
                f"Ещё раз посмотрим на задание: {prompt} Укажи номер: {rendered}.",
            )
            return templates[variant % len(templates)]
        templates = (
            f"Вернёмся к заданию: {prompt}",
            f"Сейчас открыт этот шаг: {prompt}",
            f"Сверь ответ с формулировкой: {prompt}",
            f"Остаёмся на этом шаге: {prompt}",
            f"Ещё раз посмотрим на задание: {prompt}",
        )
        return templates[variant % len(templates)]
    topic = str(memory.get("last_topic") or "текущий материал")
    templates = (
        f"Вернёмся к теме «{topic}»: какой её элемент разберём следующим?",
        f"Сейчас открыта тема «{topic}». Что именно в ней уточним?",
        f"Остаёмся в теме «{topic}»: какой вопрос по ней разберём?",
        f"Продолжим тему «{topic}»: назови один непонятный элемент.",
        f"В теме «{topic}» можно разобрать следующий короткий пример.",
    )
    return templates[variant % len(templates)]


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
    model: str = "qwen3.5:9b",
    ollama_url: str = "http://127.0.0.1:11434",
    persona: dict[str, Any] | None = None,
    validator: JapaneseValidator | None = None,
    known_terms: set[str] | None = None,
    verified_bank: list[dict[str, Any]] | None = None,
    show_machine_label: bool = False,
    topic_catalog: list[dict[str, Any]] | None = None,
    llm_client: ChatClient | None = None,
    conversation_client: ConversationClient | None = None,
    mode: str = "conversation",
    lesson_minutes: int = 15,
) -> TalkResult:
    if mode not in {"conversation", "lesson"}:
        raise ValueError("Conversation mode must be 'conversation' or 'lesson'")
    profile = learner.get_profile() or {"current_level": "A0", "preferences": {}}
    if persona is None:
        preferences = profile.get("preferences", {})
        characters = load_characters()
        character_id = (
            preferences.get("teacher_persona", "calm-sensei")
            if isinstance(preferences, dict)
            else "calm-sensei"
        )
        character = characters.get(character_id, characters["calm-sensei"])
        tuning = preferences.get("teacher_tuning", {}) if isinstance(preferences, dict) else {}
        persona = compile_character(character, tuning=tuning)
    humor_style = load_humor_style()
    llm = llm_client or (FakeTeacherLLM() if fake_llm else None)
    level = str(profile.get("current_level", "A0"))
    state = DirectorState(
        seed=seed,
        humor_cooldown_turns=int(persona.get("humor_cooldown_turns", 8)),
        humor_enabled=bool(persona.get("humor_enabled", True)),
        correction_style=str(persona.get("correction_style", "recast_then_explain")),
        question_pause_turns=int(persona.get("question_pause_turns", 0)),
    )
    formal = persona.get("address_form") == "вы"
    recent_mistakes = learner.list_recent_mistakes(days=14, limit=3)
    weakness_notes = learner.list_memory_notes(limit=3, category="weakness")
    profile_preferences = profile.get("preferences", {})
    interest_tags = (
        profile_preferences.get("interest_tags", profile_preferences.get("interests", []))
        if isinstance(profile_preferences, dict)
        else []
    )
    due_cards = learner.list_due_cards(limit=100)
    verified_bank_all = [
        item
        for item in (verified_bank or [])
        if item.get("unit_status") == "machine_verified"
        and item.get("phrase_status") == "machine_verified"
    ]
    known_kana_ids: set[str] = set()
    for item in verified_bank_all:
        if item.get("unit_type") != "kana":
            continue
        unit_id = str(item.get("unit_id", ""))
        if any(
            isinstance(exercise, dict)
            and exercise.get("mastery_eligible", True)
            and str(exercise.get("skill") or skill_for_exercise(exercise))
            in {"recognize", "recall"}
            and exercise.get("id")
            and learner.has_successful_exercise(
                unit_id,
                str(exercise["id"]),
                str(exercise.get("skill") or skill_for_exercise(exercise)),
            )
            for exercise in item.get("exercises", ())
        ):
            known_kana_ids.add(unit_id)
    verified_bank_items = [
        {
            **item,
            "_unit_known": str(item.get("unit_id", "")) in known_kana_ids,
        }
        for item in verified_bank_all
        if set(item.get("prerequisites", ())).issubset(known_kana_ids)
    ]
    available_unit_ids = {str(item["unit_id"]) for item in verified_bank_items}
    catalogue = topic_catalog if topic_catalog is not None else load_topics()
    eligible_topics: list[dict[str, Any]] = []
    for topic in catalogue:
        if topic.get("unit_ids"):
            eligible_ids = [
                unit_id for unit_id in topic["unit_ids"] if unit_id in available_unit_ids
            ]
            if not eligible_ids:
                continue
            eligible_topics.append({**topic, "unit_ids": eligible_ids})
        elif known_kana_ids:
            eligible_topics.append(topic)
    if not eligible_topics and available_unit_ids:
        eligible_topics = [
            {
                "id": "topic:hiragana-basics",
                "title_ru": "Первые знаки хираганы",
                "unit_ids": [
                    unit_id
                    for unit_id in sorted(available_unit_ids)
                    if any(
                        item.get("unit_id") == unit_id and item.get("unit_type") == "kana"
                        for item in verified_bank_items
                    )
                ][:1],
                "grammar_ids": [],
                "min_level": "A0",
                "interest_tags": ["hiragana"],
            }
        ]
        eligible_topics = [topic for topic in eligible_topics if topic["unit_ids"]]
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
            topics=eligible_topics,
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
        "topic_just_selected": False,
    }
    explanation_known_terms = set(known_terms or ()) | {
        "は",
        "が",
        "を",
        "に",
        "で",
        "の",
        "も",
        "か",
        "です",
        "ます",
    }
    explanation_cards = load_explanations(
        validator=validator,
        known_terms=explanation_known_terms,
    )
    dialogue_history: list[dict[str, str]] = []
    last_humor: str | None = None
    humor_samples: list[dict[str, Any]] = []
    turn_metrics: list[dict[str, Any]] = []
    recent_teacher_replies: list[str] = []
    session_id = learner.start_session(
        "lesson" if mode == "lesson" else "conversation",
        focus=(proposals[0]["id"] if proposals else "terminal conversation"),
        model_provider="fake" if fake_llm else "ollama",
        model_name="fake-llm" if fake_llm else model,
    )
    turn_count = 0
    stagnant_turns = 0
    stagnation_stage = 0

    if not fake_llm and llm_client is None:
        try:
            return _run_conversation_loop(
                learner,
                session_id=session_id,
                state=state,
                input_fn=input_fn,
                output_fn=output_fn,
                model=model,
                persona=persona,
                validator=validator,
                known_terms=known_terms or set(),
                verified_bank=verified_bank_items,
                lookup_bank=verified_bank_all,
                explanation_cards=explanation_cards,
                selected_topic=memory.get("selected_topic"),
                topic_proposals=proposals,
                client=conversation_client or OllamaConversationClient(base_url=ollama_url),
                mode=mode,
                lesson_minutes=lesson_minutes,
            )
        except ConversationUnavailableError:
            output_fn("Локальная модель не ответила. Временно включаю аварийный режим учителя.")
            return run_talk(
                learner,
                input_fn=input_fn,
                output_fn=output_fn,
                seed=seed,
                fake_llm=True,
                model=model,
                ollama_url=ollama_url,
                persona=persona,
                validator=validator,
                known_terms=known_terms,
                verified_bank=verified_bank,
                show_machine_label=show_machine_label,
                topic_catalog=topic_catalog,
                mode=mode,
                lesson_minutes=lesson_minutes,
            )

    def emit_turn(learner_input: str) -> Move:
        nonlocal state, turn_count, last_humor, stagnant_turns, stagnation_stage
        dialogue_history.append({"role": "learner", "text": learner_input})
        normalized_input = learner_input.strip().casefold()
        cant_do_input = any(token in normalized_input for token in _CANT_DO_INPUTS)
        confused_input = normalized_input in _CONFUSED_INPUTS
        affirmative_input = normalized_input in _AFFIRMATIVE_INPUTS
        offtopic_input = any(token in normalized_input for token in _OFFTOPIC_INPUTS)
        unintelligible_input = normalized_input in {
            "q",
            "?",
            "??",
            "\x1b[a",
            "\x1b[b",
            "\x1b[c",
            "\x1b[d",
        }
        affirmative_advanced = False
        extra_topic_note: Segment | None = None
        memory["topic_just_selected"] = False
        memory.pop("exercise_submission", None)
        memory.pop("revealed_exercise", None)
        if cant_do_input and isinstance(memory.get("last_exercise"), dict):
            memory["active_exercise"] = memory["last_exercise"]
        if state.turn_index > 0 and proposals:
            selected = _choose_topic(learner_input, proposals, memory.get("selected_topic"))
            if learner_input.strip() in {"1", "2", "3"} and selected is None:
                available_count = min(len(proposals), 3)
                extra_topic_note = Segment(
                    "ru",
                    (
                        "Сейчас доступна только тема 1. Начнём с неё — сначала освоим азбуку."
                        if available_count == 1
                        else f"Такого номера нет. Выбери тему от 1 до {available_count}."
                    ),
                    "template",
                )
                if available_count == 1:
                    # Preserve the novice-safe first topic, but explain that the
                    # requested menu number was unavailable instead of pretending
                    # that it selected the only item.
                    selected = proposals[0]
            explicit_topic = learner_input.strip() in {"1", "2", "3"} or (
                selected is not None
                and any(
                    word in learner_input.casefold()
                    for word in re.findall(r"[а-яёa-z0-9]{5,}", selected["title_ru"].casefold())
                )
            )
            if selected is not None and (
                selected["id"] != memory.get("selected_topic", {}).get("id") or explicit_topic
            ):
                memory["selected_topic"] = selected
                memory["topic_just_selected"] = True
                learner.update_session_focus(session_id, selected["id"])
            elif _is_topic_decline(learner_input):
                next_topic = next(
                    (item for item in proposals if item["id"] not in memory["displayed_topic_ids"]),
                    None,
                )
                if next_topic is not None:
                    memory["selected_topic"] = next_topic
                    memory["topic_just_selected"] = True
                    memory["displayed_topic_ids"].append(next_topic["id"])
                    learner.update_session_focus(session_id, next_topic["id"])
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
        if memory.get("topic_just_selected"):
            used = set(memory.get("used_exercise_ids", []))
            memory["active_exercise"] = _pick_topic_exercise(topic_bank, due_cards, used)
            if memory["active_exercise"]:
                memory.setdefault("used_exercise_ids", []).append(
                    str(memory["active_exercise"].get("id"))
                )
                memory["last_exercise"] = memory["active_exercise"]
        elif any(
            token in learner_input.casefold() for token in ("упражнение", "потренируем", "повторим")
        ):
            used = set(memory.setdefault("used_exercise_ids", []))
            memory["active_exercise"] = _pick_topic_exercise(topic_bank, due_cards, used)
            if memory["active_exercise"]:
                used.add(str(memory["active_exercise"].get("id")))
                memory["last_exercise"] = memory["active_exercise"]
        if affirmative_input and not isinstance(memory.get("active_exercise"), dict):
            used = set(memory.setdefault("used_exercise_ids", []))
            next_exercise = _pick_topic_exercise(topic_bank, due_cards, used)
            if next_exercise is not None:
                memory["active_exercise"] = next_exercise
                memory["last_exercise"] = next_exercise
                used.add(str(next_exercise.get("id")))
                affirmative_advanced = True
            elif any(item.get("exercises") for item in topic_bank):
                memory["topic_exercises_exhausted"] = True
        active_exercise = memory.get("active_exercise")
        if (
            isinstance(active_exercise, dict)
            and not memory.get("topic_just_selected")
            and learner_input.strip()
            and not (
                cant_do_input
                or confused_input
                or affirmative_input
                or offtopic_input
                or unintelligible_input
            )
            and not _is_direct_question(learner_input.casefold())
            and not any(
                token in learner_input.casefold()
                for token in ("упражнение", "потренируем", "повторим")
            )
            and not _is_topic_decline(learner_input)
            and not any(
                signal in learner_input.casefold()
                for signal in (
                    "пока",
                    "/выход",
                    "/exit",
                    "спасибо",
                    "благодарю",
                    "не понимаю",
                    "непонятно",
                    "я слушаю",
                    "слушаю",
                    "помедленнее",
                    "медленнее",
                )
            )
        ):
            exercise = active_exercise
            choices = list(exercise.get("choices", ()))
            answer = learner_input
            if choices:
                match = re.fullmatch(r"\s*(\d+)[.)]?\s*", answer)
                if match:
                    choice_index = int(match.group(1)) - 1
                    if 0 <= choice_index < len(choices):
                        answer = str(choices[choice_index])
            outcome = evaluate_answer_outcome(
                answer,
                list(exercise.get("accept", ())),
                accept_partial=list(exercise.get("accept_partial", ())),
                allow_romaji=(
                    exercise.get("answer_mode") == "kana_transcription"
                    or exercise.get("kind") in {"kana_to_sound_ru", "kana_to_reading"}
                ),
            )
            hint = _exercise_hint(exercise) if outcome == "incorrect" else ""
            content_id = str(exercise.get("_content_id", exercise.get("_unit_id", "")))
            exercise_id = str(exercise.get("id", ""))
            learner.record_attempt(
                session_id=session_id,
                content_id=content_id,
                exercise_id=exercise_id,
                skill=skill_for_exercise(exercise),
                prompt=str(exercise.get("prompt_ru") or exercise.get("prompt_ja") or "Упражнение"),
                answer=answer,
                outcome=outcome,
                hint_level=1 if hint else 0,
                mastery_eligible=bool(exercise.get("mastery_eligible", True)),
            )
            memory["exercise_submission"] = {
                "outcome": outcome,
                "hint": hint,
                "exercise_id": exercise_id,
                "answer": answer,
            }
            memory["last_exercise"] = exercise
            memory["active_exercise"] = None
        if (
            affirmative_input
            and isinstance(memory.get("active_exercise"), dict)
            and not affirmative_advanced
        ):
            memory["revealed_exercise"] = memory["active_exercise"]
            memory["last_exercise"] = memory["active_exercise"]
            memory["active_exercise"] = None
        memory["question_facts"] = _question_facts(
            learner_input, memory["verified_bank"], explanation_cards
        )
        off_topic_question = (
            _is_direct_question(learner_input.casefold())
            and not memory["question_facts"]
            and isinstance(memory.get("last_exercise"), dict)
            and not confused_input
        )
        turn_memory = {
            **memory,
            "verified_bank": topic_bank,
            "japanese_analysis": analysis,
            "explanation_cards": explanation_cards,
        }
        move = decide(state, learner_input, turn_memory)
        if affirmative_advanced:
            move = Move("START_EXERCISE", "affirmative_advances_to_next_exercise")
        if (offtopic_input or off_topic_question or unintelligible_input) and memory.get(
            "last_exercise"
        ):
            move = Move("RETURN_TO_TASK", "offtopic_or_unintelligible_input")
        if affirmative_input and memory.get("topic_exercises_exhausted"):
            move = Move("WRAP_UP", "no_more_exercises_after_affirmation")
        progress_moves = {"START_TOPIC", "START_EXERCISE", "EVALUATE_EXERCISE", "SHOW_ANSWER"}
        has_new_fact = (move.kind == "ANSWER_QUESTION" and bool(move.facts)) or (
            move.kind in {"RECAST", "EXPLAIN"} and bool(move.verified_recast or move.facts)
        )
        if move.kind in progress_moves or has_new_fact or move.kind == "WRAP_UP":
            stagnant_turns = 0
            if move.kind in progress_moves or has_new_fact:
                stagnation_stage = 0
        else:
            if stagnant_turns >= 2:
                if stagnation_stage == 0:
                    move = Move("CLARIFY", "stagnation_simplify")
                elif stagnation_stage == 1:
                    revealed = memory.get("active_exercise") or memory.get("last_exercise")
                    if isinstance(revealed, dict):
                        memory["revealed_exercise"] = revealed
                        memory["active_exercise"] = None
                        move = Move("SHOW_ANSWER", "stagnation_reveal_answer")
                    else:
                        move = Move("WRAP_UP", "stagnation_without_open_exercise")
                elif stagnation_stage == 2:
                    used = set(memory.setdefault("used_exercise_ids", []))
                    next_exercise = _pick_topic_exercise(topic_bank, due_cards, used)
                    if next_exercise is not None:
                        memory["active_exercise"] = next_exercise
                        memory["last_exercise"] = next_exercise
                        used.add(str(next_exercise.get("id")))
                        move = Move("START_EXERCISE", "stagnation_light_exercise")
                    else:
                        move = Move("WRAP_UP", "stagnation_no_light_exercise")
                else:
                    move = Move("WRAP_UP", "stagnation_end_session")
                stagnant_turns = (
                    1 if move.kind not in progress_moves and move.kind != "WRAP_UP" else 0
                )
                stagnation_stage += 1
            else:
                stagnant_turns += 1
        action = move.kind.casefold()
        slot = _slot_for_move(move, persona, level, turn_memory, learner_input)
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
                Segment("ja", move.verified_recast, move.recast_source, move.unit_ids),
            )
            allowed_units = {
                str(item["unit_id"]): set(item.get("terms", []))
                for item in topic_bank
                if item["unit_id"] in move.unit_ids
            }
            if move.recast_source == "gated":
                allowed_units = {move.unit_ids[0]: set(move.unit_terms)}
        if move.kind in {"START_TOPIC", "START_EXERCISE"}:
            exercise = memory.get("active_exercise")
            if isinstance(exercise, dict) and exercise.get("prompt_ja"):
                unit_id = str(exercise.get("_unit_id", ""))
                unit_terms = set(str(term) for term in exercise.get("_unit_terms", ()))
                if unit_id and unit_terms:
                    allowed_units[unit_id] = unit_terms
                    parts_list.append(Segment("ja", str(exercise["prompt_ja"]), "bank", (unit_id,)))
        if move.kind == "SHOW_ANSWER":
            exercise = memory.get("revealed_exercise") or memory.get("last_exercise")
            accepted = list(exercise.get("accept", ())) if isinstance(exercise, dict) else []
            answer = str(accepted[0]) if accepted else ""
            unit_id = str(exercise.get("_unit_id", "")) if isinstance(exercise, dict) else ""
            unit_terms = (
                set(str(term) for term in exercise.get("_unit_terms", ()))
                if isinstance(exercise, dict)
                else set()
            )
            if answer and _JAPANESE_RE.search(answer) and unit_id and unit_terms:
                allowed_units[unit_id] = unit_terms
                parts_list.append(Segment("ja", answer, "bank", (unit_id,)))
        parts_list.append(slot)
        parts = tuple(parts_list)
        plan = TeacherTurnPlan(
            action=action,
            allowed_actions=(action,),
            parts=parts,
            allowed_units=allowed_units,
            allowed_grammar_ids=set(move.unit_grammar_ids),
            validator=validator,
            model=model,
            humor_window=humor_allowed,
            humor_context=tuple(dialogue_history[-3:]),
            humor_topic=str(memory.get("last_topic") or ""),
            humor_style_examples=tuple(humor_style["examples"]),
            previous_humor=last_humor,
            open_task=(
                str(
                    (memory.get("active_exercise") or memory.get("revealed_exercise") or {}).get(
                        "prompt_ru", ""
                    )
                )
                or str(memory.get("last_topic") or "")
            ),
            last_learner_utterance=learner_input,
            last_teacher_utterance=next(
                (
                    item["text"]
                    for item in reversed(dialogue_history[:-1])
                    if item.get("role") == "teacher"
                ),
                "",
            ),
            seed=seed,
            turn_index=state.turn_index,
        )
        segments = compose_turn(plan, llm)
        adjusted_segments: list[Segment] = []
        open_exercise = (
            memory.get("active_exercise")
            or memory.get("revealed_exercise")
            or memory.get("last_exercise")
        )
        open_task_text = (
            str(open_exercise.get("prompt_ru") or "")
            if isinstance(open_exercise, dict)
            else str(memory.get("last_topic") or "")
        )
        previous_teacher_text = plan.last_teacher_utterance
        for segment in segments:
            if segment.lang == "ru" and segment.text in recent_teacher_replies[-8:]:
                if move.kind == "CONTINUE":
                    alternatives = _CONTINUE_FALLBACKS
                elif move.kind == "ACKNOWLEDGE_JAPANESE":
                    alternatives = _FORMAL_ACK_FALLBACKS if formal else _ACK_FALLBACKS
                elif move.kind == "ANSWER_QUESTION" and move.facts:
                    alternatives = (
                        "Коротко: " + move.facts[0],
                        "Главное здесь: " + move.facts[0],
                        "Суть такая: " + move.facts[0],
                        "Можно сказать так: " + move.facts[0],
                        "Обрати внимание: " + move.facts[0],
                    )
                elif move.kind == "ANSWER_QUESTION":
                    alternatives = (
                        "Давай разберём это отдельно. Сначала уточним, какая часть вопроса "
                        "важнее всего.",
                        "Пока не буду угадывать. С чего удобнее начать: со слова или с "
                        "построения фразы?",
                        "Давай начнём с основы: какое слово или окончание вызывает сомнение?",
                    )
                elif move.kind == "BACKCHANNEL":
                    alternatives = (
                        _FORMAL_BACKCHANNEL_FALLBACKS if formal else _BACKCHANNEL_FALLBACKS
                    )
                elif move.kind == "SLOW_DOWN":
                    alternatives = _FORMAL_SLOW_DOWN_FALLBACKS if formal else _SLOW_DOWN_FALLBACKS
                elif move.kind == "PRAISE_SPECIFIC":
                    alternatives = _FORMAL_PRAISE_FALLBACKS if formal else _PRAISE_FALLBACKS
                elif move.kind == "CALLBACK":
                    alternatives = _CALLBACK_FALLBACKS
                elif move.kind == "EXPLAIN":
                    alternatives = _EXPLAIN_FALLBACKS
                elif move.kind == "RECAST":
                    alternatives = (
                        (
                            "Сравните свою фразу с вариантом выше: здесь изменён только "
                            "один фрагмент.",
                            "Посмотрите на частицу перед сказуемым и сопоставьте два варианта.",
                            "Обратите внимание на одно различие между вашей фразой и примером.",
                        )
                        if formal
                        else (
                            "Сравни свою фразу с вариантом выше: здесь изменён только "
                            "один фрагмент.",
                            "Посмотри на частицу перед сказуемым и сопоставь два варианта.",
                            "Обрати внимание на одно различие между твоей фразой и примером.",
                        )
                    )
                elif move.kind == "ACKNOWLEDGE":
                    alternatives = (
                        _FORMAL_ACK_FALLBACKS
                        if formal
                        else (
                            "Пожалуйста. Продолжим, когда будешь готов.",
                            "Хорошо, я продолжу коротко и по теме.",
                            "Принял. Можно двигаться дальше.",
                            "Рад, что ты уточнил это.",
                            "Хорошо. Оставим это и продолжим позже.",
                            "Понял. Не будем торопиться.",
                            "Принял к сведению. Продолжим спокойно.",
                            "Хорошо, вернёмся к заданию.",
                        )
                    )
                elif move.kind in {"ADAPT_INPUT", "CLARIFY", "RETURN_TO_TASK"}:
                    alternatives = tuple(
                        _grounded_fallback(move, memory, formal, variant=index)
                        for index in range(5)
                    )
                else:
                    alternatives = _FORMAL_ASK_FALLBACKS if formal else _ASK_FALLBACKS
                replacement = next(
                    (value for value in alternatives if value not in recent_teacher_replies[-8:]),
                    f"Продолжим тему «{memory.get('last_topic') or 'текущая тема'}»: "
                    "разберём следующий короткий пример.",
                )
                segment = Segment("ru", replacement, "template", status="fallback")
            if segment.lang == "ru" and not _reply_is_grounded(
                segment.text,
                task=open_task_text,
                learner_input=learner_input,
                previous_teacher=previous_teacher_text,
                move=move,
            ):
                segment = Segment(
                    "ru",
                    _grounded_fallback(move, memory, formal, variant=turn_count),
                    "template",
                    status="fallback",
                )
                plan.metrics["context_drift_rejected"] = True
            if segment.lang == "ru":
                addressed_text = _address_form(segment.text, formal)
                if addressed_text != segment.text:
                    segment = Segment(
                        segment.lang,
                        addressed_text,
                        segment.source,
                        segment.unit_ids,
                        segment.status,
                    )
            adjusted_segments.append(segment)
            if segment.lang == "ru":
                recent_teacher_replies.append(segment.text)
        segments = adjusted_segments
        turn_metrics.append(
            {
                "turn_index": state.turn_index,
                "move": move.kind,
                "exercise_id": (
                    memory.get("active_exercise", {}).get("id")
                    if move.kind in {"START_TOPIC", "START_EXERCISE"}
                    and isinstance(memory.get("active_exercise"), dict)
                    else memory.get("exercise_submission", {}).get("exercise_id")
                    if move.kind == "EVALUATE_EXERCISE"
                    else None
                ),
                "exercise_outcome": move.exercise_outcome,
                "exercise_answer": memory.get("exercise_submission", {}).get("answer"),
                "stagnant_turns": stagnant_turns,
                "stagnation_stage": stagnation_stage,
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
                learner_input = input_fn("")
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
