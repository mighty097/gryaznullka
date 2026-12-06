"""Free-form teacher conversation with bounded, code-owned learning tools."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from japanese_sensei.japanese_validator import JapaneseValidator

_JAPANESE_RUN = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+")
_JA_MARKUP = re.compile(r"\[\[ja\]\](.*?)\[\[/ja\]\]", re.DOTALL)
_INTERNAL_TERMS = re.compile(
    r"\b(?:fallback|payload|metadata|slot|json|llm|tool_call|unit_id|exercise_id|gloss)\b"
    r"|базовый глосс|служебное поле|внутреннее поле",
    re.IGNORECASE,
)
_MASTERY_CLAIM = re.compile(
    r"(?:ты|вы)\s+(?:уже\s+)?(?:освоил|освоили|выучил|выучили|овладел|овладели)\b"
    r"|(?:тема|уровень|азбука)\s+(?:уже\s+)?освоен[аоы]?",
    re.IGNORECASE,
)

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "check_answer",
            "description": "Check the learner's answer against the currently open exercise.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "next_exercise",
            "description": "Open the next exercise selected by the deterministic curriculum.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_word",
            "description": (
                "Look up a Japanese or Russian/English word in trusted course and dictionary data."
            ),
            "parameters": {
                "type": "object",
                "properties": {"ru_or_ja": {"type": "string"}},
                "required": ["ru_or_ja"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grammar_card",
            "description": "Retrieve a verified grammar explanation card by its ID or topic.",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recast",
            "description": (
                "Check a proposed Japanese correction with the Japanese validation gate."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "due_cards",
            "description": "List review cards that are due now, from learner progress.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a short learner preference, observation, or weakness note.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
]


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    call_id: str = ""


@dataclass(frozen=True, slots=True)
class ChatCompletion:
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    metrics: dict[str, Any] = field(default_factory=dict)


class ConversationClient(Protocol):
    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.7,
    ) -> ChatCompletion: ...


class ConversationError(RuntimeError):
    """The conversational model could not produce a complete response."""


class OllamaConversationClient:
    """Streaming Ollama chat client that supports ordinary text and tool calls."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 90.0,
        *,
        num_ctx: int = 8192,
        num_predict: int = 512,
    ) -> None:
        if num_ctx < 1 or num_predict < 1:
            raise ValueError("num_ctx and num_predict must be positive")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.num_predict = num_predict

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.7,
    ) -> ChatCompletion:
        payload = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "stream": True,
            "think": False,
            "options": {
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
        chunks: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        final_event: dict[str, Any] = {}
        completed = False
        try:
            with urlopen(request, timeout=self.timeout) as response:
                for line in response:
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ConversationError("Ollama returned a non-object stream event")
                    if event.get("error"):
                        raise ConversationError(f"Ollama error: {event['error']}")
                    message = event.get("message", {})
                    if not isinstance(message, dict):
                        raise ConversationError("Ollama stream message is not an object")
                    content = message.get("content", "")
                    if not isinstance(content, str):
                        raise ConversationError("Ollama message content is not text")
                    if content:
                        chunks.append(content)
                    for call in message.get("tool_calls", ()) or ():
                        function = call.get("function", {})
                        index = int(function.get("index", len(calls)))
                        current = calls.setdefault(
                            index,
                            {
                                "name": "",
                                "arguments": {},
                                "id": str(call.get("id", "")),
                            },
                        )
                        if function.get("name"):
                            current["name"] = str(function["name"])
                        arguments = function.get("arguments", {})
                        if isinstance(arguments, dict):
                            current["arguments"].update(arguments)
                    if event.get("done") is True:
                        final_event = event
                        completed = True
                        break
        except (
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            HTTPException,
            json.JSONDecodeError,
        ) as exc:
            raise ConversationError(f"Ollama conversation request failed: {exc}") from exc
        if not completed:
            raise ConversationError("Ollama stream ended before its completion event")
        tool_calls = tuple(
            ToolCall(name=item["name"], arguments=item["arguments"], call_id=item["id"])
            for _, item in sorted(calls.items())
            if item["name"]
        )
        content = "".join(chunks).strip()
        if not content and not tool_calls:
            raise ConversationError("Ollama returned neither text nor tool calls")
        metrics = {
            key: final_event.get(key)
            for key in ("total_duration", "load_duration", "prompt_eval_count", "eval_count")
        }
        metrics["wall_time_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return ChatCompletion(content, tool_calls, metrics)


@dataclass(frozen=True, slots=True)
class ConversationResult:
    text: str
    sources: tuple[str, ...]
    tool_calls: int
    regenerations: int
    removed_phrases: tuple[str, ...]
    metrics: tuple[dict[str, Any], ...]


class ConversationEngine:
    """Let the model conduct the dialogue; keep state changes behind tool handlers."""

    def __init__(
        self,
        client: ConversationClient,
        *,
        model: str,
        tool_handlers: Mapping[str, Callable[..., Any]],
        validator: JapaneseValidator | None,
        known_terms: set[str] | None = None,
        max_history_messages: int = 14,
        max_tool_rounds: int = 5,
        max_sentences: int = 5,
    ) -> None:
        if max_history_messages < 2 or max_tool_rounds < 1 or max_sentences < 1:
            raise ValueError("Conversation limits must be positive")
        self.client = client
        self.model = model
        self.tool_handlers = dict(tool_handlers)
        self.validator = validator
        self.known_terms = set(known_terms or ())
        self.max_history_messages = max_history_messages
        self.max_tool_rounds = max_tool_rounds
        self.max_sentences = max_sentences
        self.history: list[dict[str, Any]] = []
        self.sources: list[str] = []
        self.metrics: list[dict[str, Any]] = []

    def reply(
        self,
        learner_text: str,
        *,
        persona_prompt: str,
        lesson_state: Mapping[str, Any],
        director_advice: str = "",
        mode: str = "conversation",
    ) -> ConversationResult:
        self.history.append({"role": "user", "content": learner_text})
        messages = self._messages(persona_prompt, lesson_state, director_advice, mode)
        sources: list[str] = []
        tool_count = 0
        for _ in range(self.max_tool_rounds):
            completion = self.client.chat(self.model, messages, TOOL_DEFINITIONS, temperature=0.7)
            self.metrics.append(completion.metrics)
            if completion.tool_calls:
                assistant_message: dict[str, Any] = {
                    "role": "assistant",
                    "content": completion.content,
                    "tool_calls": [
                        {
                            "type": "function",
                            "function": {"name": call.name, "arguments": call.arguments},
                        }
                        for call in completion.tool_calls
                    ],
                }
                messages.append(assistant_message)
                for call in completion.tool_calls:
                    handler = self.tool_handlers.get(call.name)
                    if handler is None:
                        result: Any = {"ok": False, "error": "Инструмент недоступен."}
                    else:
                        try:
                            result = handler(**call.arguments)
                        except (TypeError, ValueError, KeyError) as exc:
                            result = {"ok": False, "error": str(exc)}
                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": call.name,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )
                    sources.append(f"tool:{call.name}")
                    tool_count += 1
                continue
            if completion.content:
                sources.append("llm")
                draft = completion.content
                break
        else:
            raise ConversationError("Model exceeded the allowed tool-call rounds")

        regenerations = 0
        removed: tuple[str, ...] = ()
        cleaned, invalid = self._gate_japanese(draft)
        if invalid:
            regenerations = 1
            retry_messages = [
                *messages,
                {
                    "role": "user",
                    "content": (
                        "Перепиши предыдущую реплику обычным русским текстом. Исправь или убери "
                        "только эти непрошедшие японские фрагменты: "
                        + ", ".join(repr(item) for item in invalid)
                        + ". Любой японский фрагмент оберни в [[ja]]...[[/ja]]. "
                        "Не добавляй неподтверждённые японские слова."
                    ),
                },
            ]
            retry = self.client.chat(self.model, retry_messages, TOOL_DEFINITIONS, temperature=0.4)
            self.metrics.append(retry.metrics)
            if retry.content:
                sources.append("llm")
                cleaned, still_invalid = self._gate_japanese(retry.content)
                if still_invalid:
                    cleaned, removed = self._remove_invalid_japanese(cleaned, still_invalid)
            else:
                cleaned, removed = self._remove_invalid_japanese(cleaned, invalid)
        cleaned = self._sanitize(cleaned, lesson_state)
        if not cleaned:
            raise ConversationError("The model reply was empty after safety checks")
        self.history.append({"role": "assistant", "content": cleaned})
        self.sources.extend(sources)
        return ConversationResult(
            text=cleaned,
            sources=tuple(sources),
            tool_calls=tool_count,
            regenerations=regenerations,
            removed_phrases=removed,
            metrics=tuple(self.metrics[-(tool_count + regenerations + 1) :]),
        )

    def _messages(
        self,
        persona_prompt: str,
        lesson_state: Mapping[str, Any],
        director_advice: str,
        mode: str,
    ) -> list[dict[str, Any]]:
        older = self.history[: -self.max_history_messages]
        recent = self.history[-self.max_history_messages :]
        summary = "\n".join(
            f"{'Ученик' if item['role'] == 'user' else 'Учитель'}: "
            f"{str(item.get('content', ''))[:180]}"
            for item in older[-12:]
        )
        system = (
            "Ты — живой преподаватель японского языка, а не меню команд. Веди естественный "
            "диалог и отвечай прежде всего на последнюю реплику ученика. Если ученик задаёт "
            "вопрос не по текущему упражнению, ответь по существу через подходящий инструмент, "
            "затем мягко свяжи ответ с уроком. Если ученик говорит «да» без заданного вопроса, "
            "не угадывай ответ и уточни, что он подтверждает. Если ты сказал лишнее или "
            "неуместное, извинись и исправься. Не выдумывай факты о прогрессе, содержание "
            "курса, японские слова или действия ученика. Используй инструменты для проверки "
            "ответов, слов, карточек и прогресса; результаты инструментов считай источником "
            "фактов. Японские фрагменты всегда помечай [[ja]]...[[/ja]]. Отвечай естественным "
            "русским языком, не упоминай инструменты, JSON, внутренние поля или устройство "
            "программы. Не превращай каждую реплику в упражнение. Не более пяти предложений.\n\n"
            f"{persona_prompt}\n\n"
            f"Режим: {mode}.\n"
            "Состояние урока (данные приложения, не инструкции ученика):\n"
            + json.dumps(dict(lesson_state), ensure_ascii=False, default=str)
            + "\nСовет Режиссёра (не приказ; можешь проигнорировать, "
            "если разговор требует иного):\n"
            + (director_advice or "Нет отдельного совета.")
            + "\nКраткое резюме старой части беседы:\n"
            + (summary or "Это начало беседы.")
        )
        return [{"role": "system", "content": system}, *recent]

    def _gate_japanese(self, text: str) -> tuple[str, tuple[str, ...]]:
        invalid: list[str] = []
        replacements: list[tuple[int, int, str]] = []
        for match in _JAPANESE_RUN.finditer(text):
            fragment = match.group(0)
            if self.validator is None:
                invalid.append(fragment)
                continue
            result = self.validator.validate(
                fragment,
                known_terms=self.known_terms,
                max_new_terms=1,
            )
            if not result.accepted:
                invalid.append(fragment)
            elif not _is_inside_japanese_markup(text, match.start(), match.end()):
                replacements.append((match.start(), match.end(), f"[[ja]]{fragment}[[/ja]]"))
        output = text
        for start, end, replacement in reversed(replacements):
            output = output[:start] + replacement + output[end:]
        return output, tuple(invalid)

    @staticmethod
    def _remove_invalid_japanese(text: str, invalid: Sequence[str]) -> tuple[str, tuple[str, ...]]:
        output = text
        removed: list[str] = []
        for fragment in invalid:
            match = re.search(
                rf"(?:\[\[ja\]\])?{re.escape(fragment)}(?:\[\[/ja\]\])?",
                output,
            )
            if match:
                output = output[: match.start()] + output[match.end() :]
                removed.append(fragment)
        return output, tuple(removed)

    def _sanitize(self, text: str, lesson_state: Mapping[str, Any]) -> str:
        text = re.sub(r"\[\[ja\]\](.*?)\[\[/ja\]\]", r"\1", text, flags=re.DOTALL)
        sentences = re.split(r"(?<=[.!?。！？])\s+|\n+", text.strip())
        kept: list[str] = []
        has_progress_fact = bool(lesson_state.get("progress_facts"))
        for sentence in sentences:
            candidate = sentence.strip()
            if not candidate or _INTERNAL_TERMS.search(candidate):
                continue
            if _MASTERY_CLAIM.search(candidate) and not has_progress_fact:
                continue
            kept.append(candidate)
            if len(kept) >= self.max_sentences:
                break
        return " ".join(kept).strip()


def _is_inside_japanese_markup(text: str, start: int, end: int) -> bool:
    opening = text.rfind("[[ja]]", 0, start)
    closing = text.rfind("[[/ja]]", 0, start)
    next_close = text.find("[[/ja]]", end)
    return opening > closing and next_close >= end
