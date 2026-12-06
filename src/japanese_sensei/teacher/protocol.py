"""Compose code-owned Japanese segments with strictly Russian model slots."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from japanese_sensei.japanese_validator import JapaneseValidator

SegmentLanguage = Literal["ru", "ja"]
SegmentSource = Literal["bank", "template", "gated", "llm_ru"]
SegmentStatus = Literal["ok", "fallback"]

_ACTIONS = frozenset(
    {
        "explain",
        "ask_question",
        "start_exercise",
        "repeat_content",
        "recast",
        "micro_drill",
        "backchannel",
        "wrap_up",
        "greet_and_propose_topic",
        "praise_specific",
        "joke",
        "callback",
        "slow_down",
        "answer_question",
        "start_topic",
        "acknowledge_japanese",
        "continue",
        "acknowledge",
        "adapt_input",
        "clarify",
        "return_to_task",
        "show_answer",
        "evaluate_exercise",
    }
)
_JAPANESE_SCRIPT_RANGES = (
    (0x3040, 0x30FF),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0xFF66, 0xFF9D),
    (0x20000, 0x2FA1F),
)
_SENTENCE_END_RE = re.compile(r"[.!?。！？…]+(?:[\"'»）】\]]*)")
_PLACEHOLDER_SLOT_RE = re.compile(r"^\s*teacher_reply\s*:?(?:\s|$)", re.IGNORECASE)
_FACT_MARKER_RE = re.compile(r"\{fact:(\d+)\}")
_INTERNAL_LEARNER_TERMS_RE = re.compile(
    r"\bкаталог(?:а|е|у|ом|и|ов)?\b|\bслот(?:а|е|у|ом|ы|ов)?\b|"
    r"\bfallback(?:_used)?\b|проверенн(?:ый|ого|ому|ым|ом)\s+курс(?:а|е|у|ом|ы)?|"
    r"проверенн(?:ых|ыми)\s+машин",
    re.IGNORECASE,
)
_UNSUPPORTED_PROGRESS_RE = re.compile(
    r"\b(?:освоил[аи]?|выучил[аи]?|запомнил[аи]?|выучено|освоено|"
    r"помню|помнишь|мы уже|ты стал|вы стали|я видел|я помню|"
    r"теперь ты можешь|теперь вы можете|уже ты можешь|уже вы можете|"
    r"можешь писать|можете писать|можешь читать|можете читать|"
    r"можешь говорить|можете говорить|можешь использовать|можете использовать)\b",
    re.IGNORECASE,
)
_COMMON_PERSON_NAMES = frozenset(
    "матвей иван александр алексей андрей сергей дмитрий михаил николай "
    "анна мария елена ольга наталья екатерина".split()
)
_FACT_WORD_RE = re.compile(r"[а-яё]+", re.IGNORECASE)
_FACT_CONNECTORS = frozenset(
    "сегодня мы обсудили выбрали тему ты сказал что пока не понятно давай разберём разберем это "
    "спокойно понял в следующий раз продолжим спасибо за разговор на этом остановимся "
    "вернёмся вернемся к этому вопросу можно чуть позже тут сейчас обратим внимание "
    "на одну вещь попробуем иначе без спешки ещё еще раз и дальше здесь коротко "
    "завершим беседу поговорим снова до встречи "
    "значение слова означает обозначает".split()
)
_FACT_CONNECTORS_WITHOUT_FACTS = frozenset(
    "давай разберём разберем это спокойно можно чуть позже на сегодня в следующий раз продолжим "
    "спасибо за разговор на этом остановимся вернёмся вернемся к этому вопросу "
    "здесь сейчас без спешки до встречи пока уточним какая часть вызывает вопрос "
    "могу объяснить общую идею без примеров "
    "осталось непонятно именно что сказать где".split()
)

SYSTEM_PROMPT = """Ты — русскоязычный текстовый слот локального учителя японского.
Верни только JSON по схеме. Не создавай, не цитируй и не транслитерируй японский.
Японские фразы уже подготовлены кодом и не передаются тебе. Выбери только
запрошенное кодом действие и заполни каждый русский слот коротким естественным
текстом ровно в одном или двух предложениях. Не добавляй полей и не меняй
учебное решение. Не возвращай названия слотов, ID или заглушки вроде teacher_reply.
Не вставляй шутки в ru_slots: юмор обрабатывается отдельно. Каждая реплика должна
опираться на открытое задание, последнюю реплику ученика или последнюю реплику
учителя. Не вводи новые предметы, действия и образы, которых нет в контексте."""

FACT_ANSWER_SYSTEM_PROMPT = """Ты формулируешь короткий ответ на вопрос ученика по одному
переданному факту. Верни только JSON по схеме. В ru_slots[0] верни ровно маркер
«{fact:1}». Не пересказывай и не дополняй факт, не добавляй других слов, японских
символов, английских слов или цифр. Код подставит готовое объяснение. Не меняй действие."""

HUMOR_SYSTEM_PROMPT = """Ты — отдельный необязательный генератор контекстного юмора.
Ты работаешь для локального учителя японского.
Верни только JSON с полем humor: null или одной короткой русской фразой.
Не обязан шутить: null — предпочтительный ответ, если естественная шутка не возникает.
Шутка должна быть явно привязана к конкретному предмету или действию из последней реплики;
по возможности назови этот предмет прямо. Не делай случайных скачков к технике, мемам
или аналогиям, которых нет в разговоре. Избегай философских и поэтических формулировок;
не используй гаджеты, приложения, интернет или селфи. Предпочитай простую, конкретную и
слегка забавную наблюдательность. Не копируй few-shot примеры дословно. Если получается
только красивая метафора, а не лёгкая шутка, верни null. Используй последние реплики и тему.
Не шути над учеником, его ошибками,
уровнем, темпом или незнанием. Запрещены обидное, политика, религия, внешность,
сарказм, сексуальные темы, травма, болезни и уязвимые обстоятельства.
Не используй японские символы и не повторяй предыдущую шутку."""


class ChatClient(Protocol):
    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class Segment:
    lang: SegmentLanguage
    text: str
    source: SegmentSource
    unit_ids: tuple[str, ...] = ()
    status: SegmentStatus = "ok"

    def __post_init__(self) -> None:
        if self.lang not in {"ru", "ja"}:
            raise ValueError("segment lang must be 'ru' or 'ja'")
        if self.source not in {"bank", "template", "gated", "llm_ru"}:
            raise ValueError("unsupported segment source")
        if self.status not in {"ok", "fallback"}:
            raise ValueError("unsupported segment status")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("segment text must be non-empty")
        if self.lang == "ja" and self.source == "llm_ru":
            raise ValueError("Japanese segments cannot come from the language model")
        if self.lang == "ru" and self.source not in {"llm_ru", "template"}:
            raise ValueError("Russian segments must come from an LLM slot or template")
        if self.lang == "ru" and self.unit_ids:
            raise ValueError("Russian segments cannot claim Japanese unit IDs")
        if self.lang == "ja" and not self.unit_ids:
            raise ValueError("Japanese segments must cite at least one unit ID")
        if self.lang == "ru" and _contains_japanese_script(self.text):
            raise ValueError("Japanese script is forbidden in Russian segments")
        if self.lang == "ru" and _INTERNAL_LEARNER_TERMS_RE.search(self.text):
            raise ValueError("internal teacher terminology is forbidden in learner-facing Russian")


@dataclass(frozen=True, slots=True)
class RussianSlot:
    id: str
    instruction: str
    fallback_text: str
    use_model: bool = True
    fact_mode: bool = False
    fact_values: tuple[str, ...] = ()
    fallback_variants: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("Russian slot ID must be non-empty")
        if not self.instruction.strip() or not self.fallback_text.strip():
            raise ValueError("Russian slot instruction and fallback must be non-empty")
        if _contains_japanese_script(self.instruction) or _contains_japanese_script(
            self.fallback_text
        ):
            raise ValueError("Japanese script is forbidden in Russian slot instructions/fallbacks")
        if _INTERNAL_LEARNER_TERMS_RE.search(self.fallback_text) or any(
            _INTERNAL_LEARNER_TERMS_RE.search(value) for value in self.fallback_variants
        ):
            raise ValueError(
                "internal teacher terminology is forbidden in learner-facing fallbacks"
            )
        if self.fact_mode:
            if any(
                not value.strip() or _contains_japanese_script(value) for value in self.fact_values
            ):
                raise ValueError("fact slots require non-empty Russian-only facts")
            if len(self.fallback_variants) < 5:
                raise ValueError("fact slots require at least five safe fallback variants")
        if self.id == "backchannel":
            _validate_backchannel(self.fallback_text)
            for value in self.fallback_variants:
                _validate_backchannel(value)
        elif self.id == "wrap_up":
            _validate_wrap_up(self.fallback_text, self.fact_values)
            for value in self.fallback_variants:
                _validate_wrap_up(value, self.fact_values)
            if any(_contains_japanese_script(value) for value in self.fallback_variants):
                raise ValueError("Japanese script is forbidden in fact fallback variants")


@dataclass(frozen=True, slots=True)
class GateResult:
    accepted: bool
    issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    grammar_pattern_ids: tuple[str, ...] = ()
    diagnostic_reading: str = ""
    grammar_status: str = "insufficient_confidence"


class SlotProtocolError(ValueError):
    """A model response violates one named part of the Russian-slot contract."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class TeacherTurnPlan:
    """Director-owned action and ordered slots; Japanese text never comes from the LLM."""

    action: str
    allowed_actions: tuple[str, ...]
    parts: tuple[Segment | RussianSlot, ...]
    allowed_units: Mapping[str, Collection[str]]
    allowed_grammar_ids: Collection[str]
    validator: JapaneseValidator | None = field(default=None, repr=False, compare=False)
    model: str = "qwen3.5:4b"
    fallback_segments: Mapping[int, Segment] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict, compare=False)
    humor_window: bool = False
    humor_context: tuple[dict[str, str], ...] = ()
    humor_topic: str = ""
    humor_style_examples: tuple[dict[str, str], ...] = ()
    previous_humor: str | None = None
    open_task: str = ""
    last_learner_utterance: str = ""
    last_teacher_utterance: str = ""
    seed: int = 1
    turn_index: int = 0


def gate_japanese(
    text: str,
    allowed_units: Mapping[str, Collection[str]],
    allowed_grammar_ids: Collection[str],
    *,
    validator: JapaneseValidator,
) -> GateResult:
    """Validate a generated Japanese fragment against allowlisted units and grammar IDs.

    `allowed_units` maps stable content IDs to the exact dictionary forms available
    in those units. Unknown or unclassified multi-token grammar fails closed.
    """
    if not isinstance(text, str) or not text.strip():
        return GateResult(False, ("empty_text",))
    if not isinstance(allowed_units, Mapping) or not allowed_units:
        return GateResult(False, ("no_allowed_units",))
    known_terms: set[str] = set()
    for unit_id, terms in allowed_units.items():
        if not isinstance(unit_id, str) or not unit_id.strip() or isinstance(terms, (str, bytes)):
            return GateResult(False, ("invalid_allowed_units",))
        if not isinstance(terms, Collection) or any(
            not isinstance(term, str) or not term.strip() for term in terms
        ):
            return GateResult(False, (f"invalid_unit_terms:{unit_id}",))
        known_terms.update(terms)
    if not known_terms:
        return GateResult(False, ("no_allowed_terms",))
    if any(
        not isinstance(item, str) or not item.startswith("grammar:") for item in allowed_grammar_ids
    ):
        return GateResult(False, ("invalid_allowed_grammar_ids",))

    result = validator.validate(text, known_terms=known_terms, max_new_terms=0)
    issues = list(result.issues)
    grammar_ids = tuple(result.grammar_pattern_ids)
    unexpected_grammar = sorted(set(grammar_ids) - set(allowed_grammar_ids))
    if unexpected_grammar:
        issues.append(f"grammar_not_allowed:{','.join(unexpected_grammar)}")
    if result.grammar_status == "insufficient_confidence":
        issues.append("grammar_insufficient_confidence")
    elif result.grammar_status == "unclassified" and len(result.tokens) > 1:
        issues.append("grammar_unclassified_multi_token")

    return GateResult(
        accepted=result.accepted and not issues,
        issues=tuple(issues),
        warnings=tuple(result.warnings),
        grammar_pattern_ids=grammar_ids,
        diagnostic_reading=result.diagnostic_reading,
        grammar_status=result.grammar_status,
    )


def compose_turn(plan: TeacherTurnPlan, llm: ChatClient) -> list[Segment]:
    """Fill Russian slots once (one retry maximum), then compose validated segments."""
    _validate_plan(plan)
    started = time.perf_counter()
    slots = [part for part in plan.parts if isinstance(part, RussianSlot) and part.use_model]
    payload: dict[str, Any] | None = None
    metrics: dict[str, Any] = {}
    errors: list[str] = []
    failure_reasons: list[str] = []
    candidate_texts: list[list[str]] = []
    gate_failures = 0
    attempts = 0
    if slots:
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["action", "ru_slots"],
            "properties": {
                "action": {"type": "string", "enum": list(plan.allowed_actions)},
                "ru_slots": {
                    "type": "array",
                    "minItems": len(slots),
                    "maxItems": len(slots),
                    "items": {"type": "string", "minLength": 1, "maxLength": 400},
                },
            },
        }
        user_payload = {
            "required_action": plan.action,
            "allowed_actions": list(plan.allowed_actions),
            "context": {
                "open_task": plan.open_task,
                "last_learner_utterance": plan.last_learner_utterance,
                "last_teacher_utterance": plan.last_teacher_utterance,
            },
            "ru_slots": [
                {
                    "instruction": slot.instruction,
                    "facts": [
                        (
                            {"fact": index}
                            if plan.action == "answer_question"
                            else {"fact": index, "value": value}
                        )
                        for index, value in enumerate(slot.fact_values, start=1)
                    ]
                    if slot.fact_mode
                    else [],
                }
                for slot in slots
            ],
        }
        messages = [
            {
                "role": "system",
                "content": (
                    FACT_ANSWER_SYSTEM_PROMPT if plan.action == "answer_question" else SYSTEM_PROMPT
                ),
            },
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]
        for attempt in range(2):
            attempts = attempt + 1
            raw = ""
            try:
                raw, metrics = llm.chat(plan.model, messages, schema, temperature=0.0)
                try:
                    candidate = json.loads(raw)
                except json.JSONDecodeError as exc:
                    reason = "truncated_response" if _looks_truncated_json(exc) else "invalid_json"
                    raise SlotProtocolError(reason, str(exc)) from exc
                if isinstance(candidate, dict) and isinstance(candidate.get("ru_slots"), list):
                    candidate_texts.append(
                        [value for value in candidate["ru_slots"] if isinstance(value, str)]
                    )
                _validate_llm_payload(candidate, plan, len(slots))
                payload = candidate
                break
            except Exception as exc:
                errors.append(f"{type(exc).__name__}:{str(exc)[:160]}")
                failure_reasons.append(_classify_slot_failure(exc))
                if attempt == 0:
                    messages.extend(
                        [
                            {"role": "assistant", "content": raw},
                            {
                                "role": "user",
                                "content": (
                                    "Исправь ответ: верни только JSON по схеме; "
                                    "ru_slots[0] должен быть ровно «{fact:1}». "
                                    "Не добавляй иных слов, цифр или японских символов."
                                    if plan.action == "answer_question"
                                    else (
                                        "Исправь ответ: только JSON по схеме. "
                                        "Сократи каждый русский слот до одного или двух "
                                        "предложений, не более 400 символов, только по-русски. "
                                        "Для backchannel одна короткая фатическая фраза без новой "
                                        "темы или действия. Для wrap_up только попрощайся, не "
                                        "начинай упражнение и не задавай вопрос."
                                    )
                                ),
                            },
                        ]
                    )

    ru_values = iter(
        payload["ru_slots"] if payload is not None else [slot.fallback_text for slot in slots]
    )
    output: list[Segment] = []
    humor_text: str | None = None
    for index, part in enumerate(plan.parts):
        if isinstance(part, RussianSlot):
            if not part.use_model:
                fallback = part.fallback_text
                if part.fallback_variants and part.id not in {"backchannel", "wrap_up"}:
                    fallback = part.fallback_variants[plan.turn_index % len(part.fallback_variants)]
                    if part.fact_mode:
                        fallback = _substitute_facts(fallback, part.fact_values)
                output.append(Segment("ru", fallback, "template"))
                continue
            if payload is None:
                fallback = (
                    _substitute_facts(
                        part.fallback_variants[
                            (plan.seed + plan.turn_index) % len(part.fallback_variants)
                        ],
                        part.fact_values,
                    )
                    if part.fact_mode
                    else next(ru_values)
                )
                output.append(Segment("ru", fallback, "template", status="fallback"))
            else:
                value = next(ru_values)
                if part.fact_mode:
                    value = _substitute_facts(value, part.fact_values)
                output.append(Segment("ru", value, "llm_ru"))
            continue
        if part.lang == "ja" and part.source == "gated":
            if plan.validator is None:
                raise ValueError("a JapaneseValidator is required for gated Japanese segments")
            gate = gate_japanese(
                part.text,
                {unit_id: plan.allowed_units[unit_id] for unit_id in part.unit_ids},
                plan.allowed_grammar_ids,
                validator=plan.validator,
            )
            if not gate.accepted:
                gate_failures += 1
                fallback = plan.fallback_segments.get(index)
                if fallback is None:
                    continue
                output.append(
                    Segment(
                        "ja",
                        fallback.text,
                        fallback.source,
                        fallback.unit_ids,
                        "fallback",
                    )
                )
                continue
        output.append(part)
    humor_error = None
    if plan.humor_window and payload is not None:
        try:
            humor_text = _request_humor(plan, llm)
        except Exception as exc:
            humor_error = type(exc).__name__
            humor_text = None
    if humor_text is not None:
        output.append(Segment("ru", humor_text, "llm_ru"))
    plan.metrics.clear()
    plan.metrics.update(
        {
            "attempts": attempts,
            "first_attempt_valid": attempts == 1 and payload is not None,
            "fallback_used": bool(slots and payload is None),
            "slot_errors": errors,
            "failure_reasons": failure_reasons,
            "candidate_texts": candidate_texts,
            "gate_failures": gate_failures,
            "wall_time_ms": (time.perf_counter() - started) * 1000,
            "client_metrics": metrics,
            "humor_offered": plan.humor_window,
            "humor_emitted": humor_text is not None,
            "humor_error": humor_error,
        }
    )
    return output


def _validate_plan(plan: TeacherTurnPlan) -> None:
    if plan.action not in _ACTIONS or plan.action not in plan.allowed_actions:
        raise ValueError("Director action must be in the closed allowed action set")
    if not plan.allowed_actions or any(action not in _ACTIONS for action in plan.allowed_actions):
        raise ValueError("allowed_actions must be a non-empty subset of the closed action set")
    if not plan.parts or not any(isinstance(part, RussianSlot) for part in plan.parts):
        raise ValueError("turn plan must contain at least one Russian slot")
    slot_ids = [part.id for part in plan.parts if isinstance(part, RussianSlot)]
    if len(slot_ids) != len(set(slot_ids)):
        raise ValueError("Russian slot IDs must be unique")
    for index, part in enumerate(plan.parts):
        if not isinstance(part, (Segment, RussianSlot)):
            raise ValueError("turn plan contains an unsupported part")
        if isinstance(part, Segment) and part.lang == "ja":
            if any(unit_id not in plan.allowed_units for unit_id in part.unit_ids):
                raise ValueError("Japanese segment references a unit outside the plan allowlist")
            if part.source == "gated":
                if any(not plan.allowed_units[unit_id] for unit_id in part.unit_ids):
                    raise ValueError("gated Japanese segment has an empty unit term allowlist")
                if plan.validator is None:
                    raise ValueError("gated Japanese segment requires a JapaneseValidator")
                fallback = plan.fallback_segments.get(index)
                if fallback is not None:
                    if fallback.lang != "ja" or fallback.source not in {"bank", "template"}:
                        raise ValueError("gated Japanese fallback must be a bank/template segment")
                    if any(unit_id not in plan.allowed_units for unit_id in fallback.unit_ids):
                        raise ValueError(
                            "Japanese fallback references a unit outside the plan allowlist"
                        )


def _validate_llm_payload(payload: Any, plan: TeacherTurnPlan, slot_count: int) -> None:
    if not isinstance(payload, dict) or set(payload) != {"action", "ru_slots"}:
        raise SlotProtocolError(
            "invalid_json", "model response must contain action, ru_slots and optional humor"
        )
    if payload["action"] != plan.action or payload["action"] not in plan.allowed_actions:
        raise SlotProtocolError(
            "action_outside_allowed_list", "model action differs from the Director-owned action"
        )
    values = payload["ru_slots"]
    if not isinstance(values, list) or len(values) != slot_count:
        raise SlotProtocolError("invalid_json", "model ru_slots count does not match the turn plan")
    model_slots = [part for part in plan.parts if isinstance(part, RussianSlot) and part.use_model]
    for slot, value in zip(model_slots, values, strict=True):
        if not isinstance(value, str) or not value.strip():
            raise SlotProtocolError("invalid_json", "each ru_slot must be a non-empty string")
        reason = None
        if _PLACEHOLDER_SLOT_RE.match(value):
            reason = "placeholder_slot"
        elif _contains_japanese_script(value):
            reason = "japanese_in_russian_slot"
        elif _INTERNAL_LEARNER_TERMS_RE.search(value):
            reason = "internal_teacher_terminology"
        elif len(value) > 400:
            reason = "slot_too_long"
        elif _sentence_count(value) > 2:
            reason = "too_many_sentences"
        if reason:
            raise SlotProtocolError(
                reason, "each ru_slot must be 1–400 Russian characters and at most two sentences"
            )
        if plan.action == "answer_question":
            if value.strip() != "{fact:1}" or _FACT_MARKER_RE.findall(value) != ["1"]:
                raise SlotProtocolError(
                    "ungrounded_fact_claim",
                    "answer_question must return only the supplied {fact:1} marker",
                )
        elif plan.action == "backchannel":
            _validate_backchannel(value)
        elif plan.action == "wrap_up":
            _validate_wrap_up(value, slot.fact_values)
        elif slot.fact_mode:
            _validate_fact_template(value, slot.fact_values)
        if plan.open_task or plan.last_learner_utterance or plan.last_teacher_utterance:
            _validate_contextual_slot(value, plan)


def _validate_contextual_slot(value: str, plan: TeacherTurnPlan) -> None:
    """Reject Russian slots that do not refer to the open exchange or task."""
    if plan.action in {"show_answer", "wrap_up"}:
        return
    instruction_markers = (
        "выбери",
        "выберите",
        "ответь",
        "ответьте",
        "запиши",
        "запишите",
        "назови",
        "назовите",
        "повтори",
        "повторите",
    )
    if any(marker in value.casefold() for marker in instruction_markers) and plan.open_task:
        return
    context_fields = (
        (plan.open_task, plan.last_teacher_utterance)
        if plan.action == "return_to_task"
        else (plan.open_task, plan.last_learner_utterance, plan.last_teacher_utterance)
    )
    context = " ".join(context_fields).casefold()
    response_words = {
        word[:3] if len(word) >= 4 else word for word in re.findall(r"[а-яё]{3,}", value.casefold())
    }
    context_words = {
        word[:3] if len(word) >= 4 else word for word in re.findall(r"[а-яё]{3,}", context)
    }
    if len(response_words & context_words) >= 2:
        return
    if plan.action == "answer_question" and plan.open_task:
        return
    raise SlotProtocolError(
        "context_drift",
        "Russian slot does not intersect the open task or recent dialogue context",
    )


def _validate_fact_template(value: str, facts: tuple[str, ...]) -> None:
    markers = [int(item) for item in _FACT_MARKER_RE.findall(value)]
    if any(index < 1 or index > len(facts) for index in markers):
        raise SlotProtocolError("ungrounded_fact_claim", "fact marker is outside the supplied list")
    without_markers = _FACT_MARKER_RE.sub(" ", value)
    if "{" in without_markers or "}" in without_markers:
        raise SlotProtocolError("ungrounded_fact_claim", "malformed fact marker")
    if re.sub(r"[а-яё\s.,!?;:—–()«»\"'…-]+", "", without_markers, flags=re.IGNORECASE):
        raise SlotProtocolError(
            "ungrounded_fact_claim", "slot contains non-Russian text or numbers"
        )
    words = _FACT_WORD_RE.findall(without_markers.casefold())
    allowed_connectors = _FACT_CONNECTORS if markers else _FACT_CONNECTORS_WITHOUT_FACTS
    if any(word not in allowed_connectors for word in words):
        raise SlotProtocolError(
            "ungrounded_fact_claim", "slot contains words outside facts/connectors"
        )
    if facts and not markers and any(word not in _FACT_CONNECTORS_WITHOUT_FACTS for word in words):
        raise SlotProtocolError(
            "ungrounded_fact_claim", "fact slot must cite facts or stay neutral"
        )


def _validate_backchannel(value: str) -> None:
    if (
        re.search(r"\d", value)
        or _UNSUPPORTED_PROGRESS_RE.search(value)
        or _sentence_count(value) > 1
    ):
        raise SlotProtocolError(
            "unsafe_backchannel_claim", "backchannel must be one short phatic sentence"
        )
    if _contains_noninitial_proper_name(value):
        raise SlotProtocolError("backchannel_name", "backchannel may not introduce a proper name")


def _validate_wrap_up(value: str, facts: tuple[str, ...]) -> None:
    markers = [int(item) for item in _FACT_MARKER_RE.findall(value)]
    if any(index < 1 or index > len(facts) for index in markers):
        raise SlotProtocolError(
            "ungrounded_fact_claim", "wrap-up fact marker is outside supplied facts"
        )
    without_markers = _FACT_MARKER_RE.sub(" ", value)
    duplicate_fact = any(
        fact.strip("«» ").casefold() in without_markers.casefold()
        for fact in facts
        if fact.strip("«» ")
    )
    if (
        "{" in without_markers
        or "}" in without_markers
        or re.search(r"[^а-яё\s.,!?;:—–()«»\"'…-]", without_markers, re.IGNORECASE)
        or re.search(r"\d", without_markers)
        or _UNSUPPORTED_PROGRESS_RE.search(without_markers)
        or _INTERNAL_LEARNER_TERMS_RE.search(without_markers)
        or duplicate_fact
        or "?" in without_markers
        or "？" in without_markers
        or re.search(
            r"\b(?:давай(?:те)?|попробуем|попробуй(?:те)?|произнес(?:ти|ём|ите)?|"
            r"запиши(?:те)?|потренируем|упражнение|задание|движение|выполним|"
            r"сделаем|начнём|начните|посмотри(?:те)?|проверь(?:те)?)\b",
            without_markers,
            re.IGNORECASE,
        )
    ):
        raise SlotProtocolError(
            "unsafe_wrap_up_claim", "wrap-up contains an unsupported progress claim"
        )
    if _contains_noninitial_proper_name(without_markers):
        raise SlotProtocolError("wrap_up_name", "wrap-up may not introduce a proper name")


def _contains_noninitial_proper_name(value: str) -> bool:
    for match in re.finditer(r"\b[А-ЯЁ][а-яё]+\b", value):
        if match.group(0).casefold() in _COMMON_PERSON_NAMES:
            return True
        prefix = value[: match.start()].rstrip()
        if prefix and prefix[-1] not in ".!?…":
            return True
    return False


def _substitute_facts(value: str, facts: tuple[str, ...]) -> str:
    return _FACT_MARKER_RE.sub(lambda match: facts[int(match.group(1)) - 1], value)


def _validated_humor(value: Any, plan: TeacherTurnPlan) -> str | None:
    if not plan.humor_window or not isinstance(value, str) or not value.strip():
        return None
    candidate = " ".join(value.split())
    if len(candidate) > 160 or _sentence_count(candidate) > 1:
        return None
    if "{" in candidate or "}" in candidate:
        return None
    if not re.search(r"[а-яё]", candidate, flags=re.IGNORECASE) or re.search(
        r"[a-z]", candidate, flags=re.IGNORECASE
    ):
        return None
    if _contains_japanese_script(candidate):
        return None
    if plan.previous_humor and candidate.casefold().rstrip(
        ".!?…"
    ) == plan.previous_humor.casefold().rstrip(".!?…"):
        return None
    return candidate


def _request_humor(plan: TeacherTurnPlan, llm: ChatClient) -> str | None:
    if not plan.humor_window:
        return None
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["humor"],
        "properties": {"humor": {"type": ["string", "null"], "maxLength": 160, "default": None}},
    }
    context = {
        "last_messages": list(plan.humor_context[-3:]),
        "topic": plan.humor_topic,
        "style_examples": list(plan.humor_style_examples),
        "previous_humor": plan.previous_humor,
    }
    raw, _metrics = llm.chat(
        plan.model,
        [
            {"role": "system", "content": HUMOR_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
        schema,
        temperature=0.2,
    )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or set(payload) != {"humor"}:
        return None
    return _validated_humor(payload["humor"], plan)


def _looks_truncated_json(error: json.JSONDecodeError) -> bool:
    return error.pos >= max(0, len(error.doc.rstrip()) - 1) or error.msg.startswith(
        "Unterminated string"
    )


def _classify_slot_failure(error: Exception) -> str:
    if isinstance(error, SlotProtocolError):
        return error.reason
    if "truncated" in str(error).lower() or "output token limit" in str(error).lower():
        return "truncated_response"
    return "invalid_json"


def _sentence_count(value: str) -> int:
    return len([match for match in _SENTENCE_END_RE.finditer(value) if match.group(0).strip()])


def _contains_japanese_script(value: str) -> bool:
    return any(
        start <= ord(character) <= end
        for character in value
        for start, end in _JAPANESE_SCRIPT_RANGES
    )
