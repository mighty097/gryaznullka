"""Strict JSON gateway for optional local Ollama teacher generation."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.japanese_validator import JapaneseValidator

TEACHER_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["turn_type", "ja", "ru", "next", "new_units"],
    "properties": {
        "turn_type": {"type": "string", "enum": ["teach", "practice", "feedback", "chat"]},
        "ja": {
            "type": "array",
            "minItems": 1,
            "maxItems": 3,
            "description": (
                "Обычно один японский сегмент; несколько — только при явном запросе сравнения."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "source", "unit_ids"],
                "properties": {
                    "text": {"type": "string", "minLength": 1, "maxLength": 160},
                    "source": {"type": "string", "enum": ["content", "model"]},
                    "unit_ids": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                },
            },
        },
        "ru": {"type": "string", "minLength": 1, "maxLength": 1200},
        "next": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind"],
            "properties": {
                "kind": {"type": "string", "enum": ["exercise", "question"]},
                "exercise_id": {"type": ["string", "null"]},
            },
        },
        "new_units": {
            "type": "integer",
            "minimum": 0,
            "maximum": 1,
            "description": "1 if ja references the current new unit; otherwise 0.",
        },
    },
}

FEEDBACK_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["outcome", "tag", "detail", "corrected_ja", "explanation_ru"],
    "properties": {
        "outcome": {"type": "string", "enum": ["correct", "partial", "incorrect"]},
        "tag": {"type": ["string", "null"], "enum": [*sorted(ERROR_TAGS), None]},
        "detail": {"type": "string", "maxLength": 100},
        "corrected_ja": {"type": "string", "maxLength": 160},
        "explanation_ru": {"type": "string", "minLength": 1, "maxLength": 800},
    },
}


TEACHER_SYSTEM_PROMPT = """Ты — локальный учитель японского Sensei.
Ты ведёшь урок дружелюбно, но оцениваешь строго. Программа, словарь и планировщик
являются источниками фактов и решают, что изучать; ты не меняешь учебный план.

Всегда используй requested_turn_type из контекста. Не подменяй teach на feedback.
Для обычного объяснения одной единицы возвращай ровно один сегмент ja. Несколько сегментов
используй только если контекст явно просит сравнить несколько форм или фраз. Не дублируй
один и тот же японский текст в нескольких сегментах.

Верни только JSON по переданной схеме, без Markdown и пояснений вне JSON.
Используй только переданные материалы и разрешённые unit_ids. Для source=content
копируй японский текст дословно из контента. Для source=model используй только
японский, который можно проверить валидатором. Не добавляй кандзи без фуриганы;
на A0 предпочитай хирагану и не используй ромадзи.

Пиши по-русски 80–90% на A0. Одна новая мысль за реплику, не более 5–6 строк.
В конце ru должен быть вопрос или конкретное задание. Не хвали неверный ответ.
Не ставь метки уверенности: их вычислит код. Не вводи больше одной новой единицы.
new_units должен быть 1, если хотя бы один сегмент ja ссылается на текущую новую единицу;
если все сегменты используют только уже изученный материал, укажи 0.
Если материала недостаточно, честно скажи, что это не из курса, и не выдумывай факт."""

# Scope is supplied by the curriculum/application layer, not inferred by the model.
# When it is explicitly outside_course, the model must refuse the topic and may only
# reuse the exact Japanese anchor from the current unit.
TEACHER_SYSTEM_PROMPT += """

Если в контексте scope_status="outside_course", это решение кода: не отвечай по
существу на вопрос, не объясняй запрошенную тему и не создавай японские примеры по
ней. Явно скажи по-русски, что тема не входит в текущий курс. В сегменте ja используй
только точный японский фрагмент из текущего unit; не цитируй и не повторяй японские
слова из вопроса ученика."""

FEEDBACK_SYSTEM_PROMPT = """Ты проверяешь свободный ответ ученика на японском.
Верни только JSON по схеме, без Markdown и текста вне JSON. Не оценивай ответы,
которые уже проверяются точным списком accept: этот режим только для свободного текста.
Используй закрытый словарь tag. Исправляй одну главную ошибку, давай одну короткую
причину и правильный вариант. Не хвали неверный ответ. corrected_ja должен быть
проверяемой фразой из пройденного материала; не добавляй новые факты.
Если ответ полностью соответствует заданию или является допустимым вариантом,
обязательно верни outcome="correct", tag=null и corrected_ja="". Для правильного
ответа никогда не указывай тег ошибки. Если ответ неверный или частично верный,
выбери подходящий tag из закрытого списка и укажи минимальное исправление."""


class ChatClient(Protocol):
    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]: ...


class ModelGatewayError(RuntimeError):
    """Raised when the local model cannot be called or returns invalid data."""


@dataclass(frozen=True, slots=True)
class TeacherTurn:
    turn_type: str
    ja: tuple[dict[str, Any], ...]
    ru: str
    next: dict[str, Any]
    new_units: int
    confidence: str
    attempts: int
    fallback_used: bool
    metrics: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ModelFeedback:
    outcome: str
    tag: str | None
    detail: str
    corrected_ja: str
    explanation_ru: str
    attempts: int
    fallback_used: bool
    metrics: dict[str, Any]
    correction_confidence: str = "не проверено"


class OllamaChatClient:
    """Small standard-library streaming client for Ollama's chat API."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 30.0,
        options: Mapping[str, int | float] | None = None,
        *,
        num_ctx: int = 8192,
        num_predict: int = 768,
    ) -> None:
        if num_ctx < 1 or num_predict < 1:
            raise ValueError("num_ctx and num_predict must be positive integers")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.options = dict(options or {})
        self.num_ctx = num_ctx
        self.num_predict = num_predict

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        *,
        temperature: float = 0.0,
    ) -> tuple[str, dict[str, Any]]:
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "format": schema,
            "think": False,
            "options": {
                **self.options,
                "temperature": temperature,
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
            },
            "keep_alive": "5m",
        }
        request = Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        started = time.perf_counter()
        first_content_ms: float | None = None
        content_chunks: list[str] = []
        result: dict[str, Any] = {}
        stream_completed = False
        try:
            with urlopen(request, timeout=self.timeout) as response:
                for line in response:
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ModelGatewayError("Ollama stream returned a non-object event")
                    if "done" in event and not isinstance(event["done"], bool):
                        raise ModelGatewayError("Ollama stream event has a non-boolean done flag")
                    if event.get("error"):
                        raise ModelGatewayError(f"Ollama stream error: {event['error']}")
                    message = event.get("message", {})
                    if not isinstance(message, dict):
                        raise ModelGatewayError("Ollama stream event has a non-object message")
                    chunk = message.get("content", "")
                    if not isinstance(chunk, str):
                        raise ModelGatewayError("Ollama stream content must be a string")
                    if chunk:
                        if first_content_ms is None:
                            first_content_ms = (time.perf_counter() - started) * 1000
                        content_chunks.append(chunk)
                    if event.get("done") is True:
                        result = event
                        stream_completed = True
                        break
        except (
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            HTTPException,
            json.JSONDecodeError,
        ) as exc:
            raise ModelGatewayError(f"Ollama request failed: {exc}") from exc
        if not stream_completed:
            raise ModelGatewayError("Ollama stream ended before the completion event")
        content = "".join(content_chunks)
        if not isinstance(content, str) or not content.strip():
            raise ModelGatewayError("Ollama response has no non-empty message.content string")
        metrics = {
            key: result.get(key)
            for key in (
                "total_duration",
                "load_duration",
                "prompt_eval_count",
                "prompt_eval_duration",
                "eval_count",
                "eval_duration",
                "done_reason",
            )
        }
        metrics["first_content_ms"] = first_content_ms
        metrics["wall_time_ms"] = (time.perf_counter() - started) * 1000
        if result.get("done_reason") == "length":
            raise ModelGatewayError("Ollama truncated the response at the output token limit")
        return content, metrics


class ModelGateway:
    """Generates structured teacher turns; code validates every returned field."""

    def __init__(
        self,
        client: ChatClient,
        validator: JapaneseValidator,
        *,
        max_retries: int = 2,
        capture_invalid_attempts: bool = False,
    ) -> None:
        if max_retries < 0 or max_retries > 2:
            raise ValueError("max_retries must be between 0 and 2")
        self.client = client
        self.validator = validator
        self.max_retries = max_retries
        self.capture_invalid_attempts = capture_invalid_attempts

    def generate_teacher_turn(
        self,
        *,
        model: str,
        context: Mapping[str, Any],
        allowed_unit_ids: set[str],
        new_unit_ids: set[str],
        published_unit_ids: set[str],
        allowed_exercise_ids: set[str],
        content_text_by_unit: Mapping[str, set[str]],
        terms_by_unit: Mapping[str, set[str]],
        known_terms: set[str],
        fallback_unit: Mapping[str, Any],
    ) -> TeacherTurn:
        scope_status = context.get("scope_status")
        scope_anchor_unit_id: str | None = None
        if scope_status == "outside_course":
            if context.get("requested_turn_type") != "chat":
                raise ValueError("out-of-course requests must use requested_turn_type=chat")
            if new_unit_ids:
                raise ValueError("out-of-course chat cannot introduce new curriculum units")
            unit_context = context.get("unit")
            if not isinstance(unit_context, Mapping):
                raise ValueError("out-of-course chat requires a valid current unit context")
            candidate_anchor = unit_context.get("id")
            if not isinstance(candidate_anchor, str) or not candidate_anchor.strip():
                raise ValueError("out-of-course chat requires a non-empty current unit id")
            scope_anchor_unit_id = candidate_anchor
            if (
                scope_anchor_unit_id not in allowed_unit_ids
                or scope_anchor_unit_id not in content_text_by_unit
                or not content_text_by_unit[scope_anchor_unit_id]
            ):
                raise ValueError(
                    "out-of-course chat anchor must be allowed and have course content"
                )
            if not isinstance(fallback_unit, Mapping):
                raise ValueError("out-of-course fallback unit must be a valid mapping")
            if fallback_unit.get("id") != scope_anchor_unit_id:
                raise ValueError("out-of-course fallback unit must match the current unit anchor")
            fallback_patterns = fallback_unit.get("patterns")
            if not isinstance(fallback_patterns, list):
                raise ValueError("out-of-course fallback unit must contain valid patterns")
            if fallback_patterns and not isinstance(fallback_patterns[0], Mapping):
                raise ValueError("out-of-course fallback unit must contain a valid first pattern")
            fallback_anchor_text = (
                fallback_patterns[0].get("ja")
                if fallback_patterns
                else fallback_unit.get("headword")
            )
            if (
                not isinstance(fallback_anchor_text, str)
                or fallback_anchor_text not in content_text_by_unit[scope_anchor_unit_id]
            ):
                raise ValueError("out-of-course fallback Japanese anchor must match course content")
            fallback_exercises = fallback_unit.get("exercises")
            if not isinstance(fallback_exercises, list) or (
                fallback_exercises
                and (
                    not isinstance(fallback_exercises[0], Mapping)
                    or not isinstance(fallback_exercises[0].get("id"), str)
                )
            ):
                raise ValueError("out-of-course fallback unit must contain valid exercises")
            if (
                not isinstance(fallback_unit.get("explanation_ru"), str)
                or not fallback_unit["explanation_ru"].strip()
            ):
                raise ValueError("out-of-course fallback unit must contain a Russian explanation")
        user_content = json.dumps(context, ensure_ascii=False, indent=2)
        messages = [
            {"role": "system", "content": TEACHER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
        metrics: dict[str, Any] = {}
        validation_errors: list[str] = []
        invalid_attempts: list[dict[str, Any]] = []
        json_contract_results: list[bool] = []
        for attempt in range(1, self.max_retries + 2):
            try:
                raw, metrics = self.client.chat(
                    model, messages, TEACHER_RESPONSE_SCHEMA, temperature=0.0
                )
            except ModelGatewayError as exc:
                validation_errors.append(f"request: {exc}")
                messages.append({"role": "user", "content": f"Локальная модель недоступна: {exc}"})
                continue
            try:
                payload = json.loads(raw)
                _validate_teacher_json_contract(payload)
                json_contract_results.append(True)
            except (ValueError, TypeError, KeyError) as exc:
                json_contract_results.append(False)
                validation_errors.append(f"json_contract: {exc}")
                if self.capture_invalid_attempts:
                    invalid_attempts.append(_invalid_attempt_diagnostic(attempt, raw, exc))
                messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": f"Ответ не прошёл JSON-контракт: {exc}. Исправь JSON.",
                        },
                    ]
                )
                continue
            try:
                confidence = self._validate_teacher_payload(
                    payload,
                    allowed_unit_ids=allowed_unit_ids,
                    new_unit_ids=new_unit_ids,
                    published_unit_ids=published_unit_ids,
                    allowed_exercise_ids=allowed_exercise_ids,
                    content_text_by_unit=content_text_by_unit,
                    terms_by_unit=terms_by_unit,
                    known_terms=known_terms,
                    level=str(context.get("level", "A0")),
                    grammar_progress=context.get("grammar_progress", {}),
                    course_level_rank=context.get("course_level_rank", 0),
                    expected_turn_type=context.get("requested_turn_type"),
                    scope_status=scope_status,
                    scope_anchor_unit_id=scope_anchor_unit_id,
                )
                return TeacherTurn(
                    turn_type=payload["turn_type"],
                    ja=tuple(payload["ja"]),
                    ru=payload["ru"],
                    next=payload["next"],
                    new_units=payload["new_units"],
                    confidence=confidence,
                    attempts=attempt,
                    fallback_used=False,
                    metrics=_metrics_with_errors(
                        metrics, validation_errors, invalid_attempts, json_contract_results
                    ),
                )
            except (ValueError, TypeError, KeyError) as exc:
                validation_errors.append(f"validation: {exc}")
                if self.capture_invalid_attempts:
                    invalid_attempts.append(_invalid_attempt_diagnostic(attempt, raw, exc))
                messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": (
                                f"Ответ не прошёл проверку: {exc}. "
                                "Исправь JSON и верни только JSON."
                            ),
                        },
                    ]
                )
        fallback_metrics = _metrics_with_errors(
            metrics, validation_errors, invalid_attempts, json_contract_results
        )
        if context.get("scope_status") == "outside_course":
            return self._fallback_out_of_course_turn(
                fallback_unit,
                attempts=self.max_retries + 1,
                metrics=fallback_metrics,
            )
        return self._fallback_turn(
            fallback_unit,
            attempts=self.max_retries + 1,
            metrics=fallback_metrics,
        )

    def generate_feedback(
        self,
        *,
        model: str,
        context: Mapping[str, Any],
        known_terms: set[str],
        allowed_corrections: set[str],
        fallback: ModelFeedback,
    ) -> ModelFeedback:
        messages = [
            {"role": "system", "content": FEEDBACK_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, indent=2)},
        ]
        metrics: dict[str, Any] = {}
        validation_errors: list[str] = []
        invalid_attempts: list[dict[str, Any]] = []
        json_contract_results: list[bool] = []
        for attempt in range(1, self.max_retries + 2):
            try:
                raw, metrics = self.client.chat(
                    model, messages, FEEDBACK_RESPONSE_SCHEMA, temperature=0.0
                )
            except ModelGatewayError as exc:
                validation_errors.append(f"request: {exc}")
                messages.append({"role": "user", "content": f"Локальная модель недоступна: {exc}"})
                continue
            try:
                payload = json.loads(raw)
                _validate_feedback_json_contract(payload)
                json_contract_results.append(True)
            except (ValueError, TypeError, KeyError) as exc:
                json_contract_results.append(False)
                validation_errors.append(f"json_contract: {exc}")
                if self.capture_invalid_attempts:
                    invalid_attempts.append(_invalid_attempt_diagnostic(attempt, raw, exc))
                messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": f"Ответ не прошёл JSON-контракт: {exc}. Исправь JSON.",
                        },
                    ]
                )
                continue
            try:
                correction_confidence = self._validate_feedback_payload(
                    payload,
                    known_terms,
                    allowed_corrections,
                    level=str(context.get("level", "A0")),
                    grammar_progress=context.get("grammar_progress", {}),
                    course_level_rank=context.get("course_level_rank", 0),
                )
                return ModelFeedback(
                    outcome=payload["outcome"],
                    tag=payload["tag"],
                    detail=payload["detail"],
                    corrected_ja=payload["corrected_ja"],
                    explanation_ru=payload["explanation_ru"],
                    attempts=attempt,
                    fallback_used=False,
                    metrics=_metrics_with_errors(
                        metrics, validation_errors, invalid_attempts, json_contract_results
                    ),
                    correction_confidence=correction_confidence,
                )
            except (ValueError, TypeError, KeyError) as exc:
                validation_errors.append(f"validation: {exc}")
                if self.capture_invalid_attempts:
                    invalid_attempts.append(_invalid_attempt_diagnostic(attempt, raw, exc))
                messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": f"Ответ не прошёл проверку: {exc}. Исправь JSON.",
                        },
                    ]
                )
        return ModelFeedback(
            outcome=fallback.outcome,
            tag=fallback.tag,
            detail=fallback.detail,
            corrected_ja=fallback.corrected_ja,
            explanation_ru=fallback.explanation_ru,
            attempts=self.max_retries + 1,
            fallback_used=True,
            metrics=_metrics_with_errors(
                metrics, validation_errors, invalid_attempts, json_contract_results
            ),
            correction_confidence=fallback.correction_confidence,
        )

    def _validate_teacher_payload(
        self,
        payload: Any,
        *,
        allowed_unit_ids: set[str],
        new_unit_ids: set[str],
        published_unit_ids: set[str],
        allowed_exercise_ids: set[str],
        content_text_by_unit: Mapping[str, set[str]],
        terms_by_unit: Mapping[str, set[str]],
        known_terms: set[str],
        level: str,
        grammar_progress: Mapping[str, set[str]] | None,
        course_level_rank: int,
        expected_turn_type: str | None,
        scope_status: str | None,
        scope_anchor_unit_id: str | None,
    ) -> str:
        _require_exact_keys(payload, {"turn_type", "ja", "ru", "next", "new_units"})
        if payload["turn_type"] not in {"teach", "practice", "feedback", "chat"}:
            raise ValueError("invalid turn_type")
        if expected_turn_type and payload["turn_type"] != expected_turn_type:
            raise ValueError(f"turn_type must be {expected_turn_type} for this interaction")
        if not isinstance(payload["ru"], str) or not payload["ru"].strip():
            raise ValueError("ru must be a non-empty string")
        if len(payload["ru"].splitlines()) > 6:
            raise ValueError("ru exceeds the six-line limit")
        if _contains_japanese_script(payload["ru"]):
            raise ValueError("Japanese text must be returned in attributed ja segments, not ru")
        if type(payload["new_units"]) is not int or payload["new_units"] not in {0, 1}:
            raise ValueError("new_units must be 0 or 1")
        if not isinstance(payload["ja"], list) or not 1 <= len(payload["ja"]) <= 3:
            raise ValueError("ja must contain one to three Japanese segments")
        if scope_status == "outside_course" and len(payload["ja"]) != 1:
            raise ValueError(
                "out-of-course replies must reuse exactly one in-course Japanese anchor"
            )
        japanese_segments = [
            segment.get("text") for segment in payload["ja"] if isinstance(segment, dict)
        ]
        if len(japanese_segments) != len(set(japanese_segments)):
            raise ValueError("ja contains duplicate Japanese segments")

        model_new_terms: set[str] = set()
        confidences: list[str] = []
        used_unit_ids: set[str] = set()
        for segment in payload["ja"]:
            _require_exact_keys(segment, {"text", "source", "unit_ids"})
            text = segment["text"]
            source = segment["source"]
            unit_ids = segment["unit_ids"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Japanese segment text is empty")
            if source not in {"content", "model"}:
                raise ValueError("invalid Japanese segment source")
            if scope_status == "outside_course" and source != "content":
                raise ValueError("out-of-course replies may only reuse exact course content")
            if not isinstance(unit_ids, list) or not unit_ids:
                raise ValueError("each Japanese segment must reference unit_ids")
            if len(unit_ids) != len(set(unit_ids)):
                raise ValueError("Japanese segment unit_ids must be unique")
            if scope_status == "outside_course" and unit_ids != [scope_anchor_unit_id]:
                raise ValueError("out-of-course replies must reference only the current unit")
            if any(
                not isinstance(unit_id, str) or unit_id not in allowed_unit_ids
                for unit_id in unit_ids
            ):
                raise ValueError("Japanese segment references a unit outside the current lesson")
            used_unit_ids.update(unit_ids)
            if level == "A0" and any(
                character.isascii() and character.isalpha() for character in text
            ):
                raise ValueError("romaji/Latin letters are not allowed in A0 Japanese output")

            if source == "content":
                if any(
                    text not in content_text_by_unit.get(unit_id, set()) for unit_id in unit_ids
                ):
                    raise ValueError(
                        "source=content text does not exactly match every referenced content unit"
                    )
                confidences.append(
                    "из курса"
                    if all(unit_id in published_unit_ids for unit_id in unit_ids)
                    else "не проверено"
                )
            else:
                validation = self.validator.validate(
                    text,
                    known_terms=known_terms | model_new_terms,
                    max_new_terms=1,
                    require_furigana=level == "A0",
                    grammar_progress=grammar_progress,
                    course_level_rank=course_level_rank,
                )
                if not validation.accepted:
                    raise ValueError(
                        "model Japanese failed deterministic lexical/reading/curriculum checks: "
                        f"{' ; '.join(validation.issues)}"
                    )
                referenced_terms = set().union(
                    *(terms_by_unit.get(unit_id, set()) for unit_id in unit_ids)
                )
                token_lemmas = {token.lemma for token in validation.tokens}
                for unit_id in unit_ids:
                    other_unit_terms = set().union(
                        *(
                            terms_by_unit.get(other_id, set())
                            for other_id in unit_ids
                            if other_id != unit_id
                        )
                    )
                    uniquely_attributed_terms = terms_by_unit.get(unit_id, set()) - other_unit_terms
                    if not token_lemmas.intersection(uniquely_attributed_terms):
                        raise ValueError(
                            "model Japanese references a unit without a uniquely attributable term"
                        )
                unreferenced = {lemma for lemma in token_lemmas if lemma not in referenced_terms}
                if unreferenced:
                    raise ValueError(
                        "model Japanese uses words not covered by referenced units: "
                        + ", ".join(sorted(unreferenced))
                    )
                model_new_terms.update(
                    token.lemma for token in validation.tokens if not token.known
                )
                confidences.append(
                    "не проверено"
                    if validation.grammar_status in {"unclassified", "insufficient_confidence"}
                    else "проверено ограниченным набором правил"
                )

        if len(model_new_terms) > 1:
            raise ValueError("Japanese output introduces more than one new lexical item")
        actual_new_units = len(used_unit_ids & new_unit_ids)
        if actual_new_units != payload["new_units"]:
            raise ValueError(
                f"new_units={payload['new_units']} but unit references contain "
                f"{actual_new_units} new units"
            )
        if payload["new_units"] == 0 and model_new_terms:
            raise ValueError("new_units=0 but model Japanese contains a new lexical item")
        next_action = payload["next"]
        if not isinstance(next_action, dict) or set(next_action) - {"kind", "exercise_id"}:
            raise ValueError("next must contain only kind and optional exercise_id")
        if next_action.get("kind") not in {"exercise", "question"}:
            raise ValueError("next.kind must be exercise or question")
        if next_action["kind"] == "exercise":
            exercise_id = next_action.get("exercise_id")
            if not isinstance(exercise_id, str) or exercise_id not in allowed_exercise_ids:
                raise ValueError("next.exercise_id is not available in this lesson")
        elif next_action.get("exercise_id") is not None:
            raise ValueError("next.exercise_id must be null or omitted for a question")

        if "не проверено" in confidences:
            return "не проверено"
        if "проверено ограниченным набором правил" in confidences:
            return "проверено ограниченным набором правил"
        if "проверено кодом" in confidences:
            return "проверено кодом"
        return "из курса"

    def _validate_feedback_payload(
        self,
        payload: Any,
        known_terms: set[str],
        allowed_corrections: set[str],
        *,
        level: str,
        grammar_progress: Mapping[str, set[str]] | None = None,
        course_level_rank: int = 0,
    ) -> str:
        _require_exact_keys(
            payload,
            {"outcome", "tag", "detail", "corrected_ja", "explanation_ru"},
        )
        if payload["outcome"] not in {"correct", "partial", "incorrect"}:
            raise ValueError("invalid feedback outcome")
        if payload["tag"] is not None and payload["tag"] not in ERROR_TAGS:
            raise ValueError("feedback tag is not in the closed error-tag vocabulary")
        if payload["outcome"] != "correct" and payload["tag"] is None:
            raise ValueError("non-correct feedback must include an error tag")
        if payload["outcome"] == "correct" and payload["tag"] is not None:
            raise ValueError("correct feedback must not include an error tag")
        if not isinstance(payload["detail"], str) or len(payload["detail"]) > 100:
            raise ValueError("feedback detail is invalid")
        if _contains_japanese_script(payload["detail"]):
            raise ValueError("Japanese text is not allowed in feedback detail")
        if not isinstance(payload["explanation_ru"], str) or not payload["explanation_ru"].strip():
            raise ValueError("feedback explanation is empty")
        if len(payload["explanation_ru"].splitlines()) > 6:
            raise ValueError("feedback explanation exceeds six lines")
        if _contains_japanese_script(payload["explanation_ru"]):
            raise ValueError("Japanese text must be returned in corrected_ja, not explanation_ru")
        corrected = payload["corrected_ja"]
        correction_confidence = "не проверено"
        if not isinstance(corrected, str):
            raise ValueError("corrected_ja must be a string")
        if payload["outcome"] != "correct" and not corrected:
            raise ValueError("non-correct feedback must include corrected_ja")
        if corrected:
            if corrected not in allowed_corrections:
                raise ValueError("corrected_ja is not present in the current course content")
            result = self.validator.validate(
                corrected,
                known_terms=known_terms,
                max_new_terms=0,
                require_furigana=level == "A0",
                grammar_progress=grammar_progress,
                course_level_rank=course_level_rank,
            )
            if not result.accepted:
                raise ValueError(
                    "corrected Japanese failed deterministic lexical/reading checks: "
                    f"{' ; '.join(result.issues)}"
                )
            correction_confidence = (
                "не проверено"
                if result.grammar_status in {"unclassified", "insufficient_confidence"}
                else "проверено ограниченным набором правил"
            )
        return correction_confidence

    @staticmethod
    def _fallback_out_of_course_turn(
        unit: Mapping[str, Any], *, attempts: int, metrics: dict[str, Any]
    ) -> TeacherTurn:
        """Return a safe refusal instead of teaching an unrelated fallback unit."""
        patterns = unit["patterns"]
        exercises = unit["exercises"]
        ja = patterns[0]["ja"] if patterns else unit["headword"]
        exercise = exercises[0]["id"] if exercises else None
        return TeacherTurn(
            turn_type="chat",
            ja=({"text": ja, "source": "content", "unit_ids": [unit["id"]]},),
            ru=(
                "Эта тема не входит в текущий курс. Я не буду придумывать объяснение. "
                f"Вернёмся к материалу урока: {unit['explanation_ru']} Что означает {ja}?"
            ),
            next={"kind": "exercise", "exercise_id": exercise},
            new_units=0,
            confidence="не проверено",
            attempts=attempts,
            fallback_used=True,
            metrics=metrics,
        )

    @staticmethod
    def _fallback_turn(
        unit: Mapping[str, Any], *, attempts: int, metrics: dict[str, Any]
    ) -> TeacherTurn:
        patterns = unit["patterns"]
        exercises = unit["exercises"]
        ja = patterns[0]["ja"] if patterns else unit["headword"]
        published = unit["metadata"].get("publication_status") == "published"
        return TeacherTurn(
            turn_type="teach",
            ja=({"text": ja, "source": "content", "unit_ids": [unit["id"]]},),
            ru=unit["explanation_ru"],
            next={"kind": "exercise", "exercise_id": exercises[0]["id"]},
            new_units=1,
            confidence="из курса" if published else "не проверено",
            attempts=attempts,
            fallback_used=True,
            metrics=metrics,
        )


def _require_exact_keys(value: Any, required: set[str]) -> None:
    if not isinstance(value, dict):
        raise ValueError("JSON value must be an object")
    if set(value) != required:
        missing = sorted(required - set(value))
        extra = sorted(set(value) - required)
        raise ValueError(f"JSON object keys mismatch; missing={missing}, extra={extra}")


def _contains_japanese_script(value: str) -> bool:
    """Detect kana and CJK ideographs that must be attributed in a Japanese field."""
    return any(
        0x3040 <= ord(character) <= 0x30FF
        or 0x31F0 <= ord(character) <= 0x31FF
        or 0x3400 <= ord(character) <= 0x4DBF
        or 0x4E00 <= ord(character) <= 0x9FFF
        or 0xF900 <= ord(character) <= 0xFAFF
        or 0xFF66 <= ord(character) <= 0xFF9D
        or 0x20000 <= ord(character) <= 0x2FA1F
        for character in value
    )


def _validate_teacher_json_contract(payload: Any) -> None:
    """Validate JSON shape/types without judging Japanese or teaching quality."""
    _require_exact_keys(payload, {"turn_type", "ja", "ru", "next", "new_units"})
    if payload["turn_type"] not in {"teach", "practice", "feedback", "chat"}:
        raise ValueError("invalid turn_type")
    if not isinstance(payload["ru"], str) or not payload["ru"].strip() or len(payload["ru"]) > 1200:
        raise ValueError("ru must be a non-empty string of at most 1200 characters")
    if type(payload["new_units"]) is not int or payload["new_units"] not in {0, 1}:
        raise ValueError("new_units must be 0 or 1")
    segments = payload["ja"]
    if not isinstance(segments, list) or not 1 <= len(segments) <= 3:
        raise ValueError("ja must contain one to three Japanese segments")
    for segment in segments:
        _require_exact_keys(segment, {"text", "source", "unit_ids"})
        if (
            not isinstance(segment["text"], str)
            or not segment["text"].strip()
            or len(segment["text"]) > 160
        ):
            raise ValueError("Japanese segment text must contain 1–160 characters")
        if segment["source"] not in {"content", "model"}:
            raise ValueError("invalid Japanese segment source")
        unit_ids = segment["unit_ids"]
        if (
            not isinstance(unit_ids, list)
            or not unit_ids
            or any(not isinstance(unit_id, str) or not unit_id.strip() for unit_id in unit_ids)
        ):
            raise ValueError("each Japanese segment must reference non-empty unit_ids")
    next_action = payload["next"]
    if not isinstance(next_action, dict) or set(next_action) - {"kind", "exercise_id"}:
        raise ValueError("next must contain only kind and optional exercise_id")
    if next_action.get("kind") not in {"exercise", "question"}:
        raise ValueError("next.kind must be exercise or question")
    exercise_id = next_action.get("exercise_id")
    if exercise_id is not None and not isinstance(exercise_id, str):
        raise ValueError("next.exercise_id must be a string or null")


def _validate_feedback_json_contract(payload: Any) -> None:
    """Validate feedback JSON shape/types separately from Japanese corrections."""
    _require_exact_keys(payload, {"outcome", "tag", "detail", "corrected_ja", "explanation_ru"})
    if payload["outcome"] not in {"correct", "partial", "incorrect"}:
        raise ValueError("invalid feedback outcome")
    if payload["tag"] is not None and payload["tag"] not in ERROR_TAGS:
        raise ValueError("feedback tag is not in the closed error-tag vocabulary")
    if not isinstance(payload["detail"], str) or len(payload["detail"]) > 100:
        raise ValueError("feedback detail is invalid")
    if not isinstance(payload["corrected_ja"], str) or len(payload["corrected_ja"]) > 160:
        raise ValueError("corrected_ja must be a string of at most 160 characters")
    if (
        not isinstance(payload["explanation_ru"], str)
        or not payload["explanation_ru"].strip()
        or len(payload["explanation_ru"]) > 800
    ):
        raise ValueError("feedback explanation must contain 1–800 characters")


def _invalid_attempt_diagnostic(attempt: int, raw: str, error: Exception) -> dict[str, Any]:
    max_raw_chars = 2000
    return {
        "attempt": attempt,
        "error": str(error)[:500],
        "raw": raw[:max_raw_chars],
        "raw_truncated": len(raw) > max_raw_chars,
    }


def _metrics_with_errors(
    metrics: dict[str, Any],
    errors: list[str],
    invalid_attempts: list[dict[str, Any]] | None = None,
    json_contract_results: list[bool] | None = None,
) -> dict[str, Any]:
    result = dict(metrics)
    if errors:
        result["validation_errors"] = list(errors)
    if invalid_attempts:
        result["invalid_attempts"] = list(invalid_attempts)
    if json_contract_results is not None:
        result["json_contract"] = {
            "responses": len(json_contract_results),
            "valid_responses": sum(json_contract_results),
            "first_response_valid": (json_contract_results[0] if json_contract_results else None),
            "any_valid": any(json_contract_results),
        }
    return result
