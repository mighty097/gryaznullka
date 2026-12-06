"""Free-form teacher conversation with bounded, code-owned learning tools."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from http.client import HTTPException
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from japanese_sensei.japanese_validator import JapaneseValidator

_JAPANESE_RUN = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+")
_SCRIPT_TOKEN = re.compile(r"[A-Za-zА-Яа-яЁё\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+")
_JA_MARKUP = re.compile(r"\[\[ja\]\](.*?)\[\[/ja\]\]", re.DOTALL)
_INTERNAL_TERMS = re.compile(
    r"\b(?:fallback|payload|metadata|slot|json|llm|tool_call|unit_id|exercise_id|gloss)\b"
    r"|базовый глосс|служебное поле|внутреннее поле",
    re.IGNORECASE,
)
_MASTERY_CLAIM = re.compile(
    r"(?:ты|вы)\s+(?:уже\s+)?(?:освоил|освоили|выучил|выучили|овладел|овладели|"
    r"запомнил|запомнили|знаешь|знаете|помнишь|помните)\b"
    r"|\b(?:запомнил|запомнила|запомнили|выучил|выучила|выучили)\b"
    r"|(?:тема|уровень|азбука)\s+(?:уже\s+)?освоен[аоы]?",
    re.IGNORECASE,
)
_CORRECTNESS_CLAIM = re.compile(
    r"\b(?:ты|вы)\s+(?:всё\s+)?(?:верно|правильно|успешно)\s+"
    r"(?:ответил|ответила|ответили|написал|написала|написали|выбрал|выбрала|выбрали|"
    r"определил|определила|определили)\b"
    r"|\b(?:ответ|ответил|ответила|написал|написала|выбрал|выбрала)\b.{0,32}"
    r"\b(?:верно|правильно|верный|верная|верное|корректно)\b"
    r"|\b(?:верно|правильно|корректно)\s+(?:ответил|ответила|написал|написала|выбрал|выбрала)\b"
    r"|\b(?:чтение|произношение|запись|написание|выбор|вариант)\b.{0,32}"
    r"\b(?:верно|правильно|корректно)\b"
    r"|\b(?:верно|правильно|корректно)\b.{0,32}"
    r"\b(?:чтение|произношение|запись|написание|выбор|вариант)\b",
    re.IGNORECASE,
)
_UNSOURCED_EXERCISE = re.compile(
    r"\b(?:попробуй\s+(?:написать|прочитать|произнести|назвать|составить|повторить)|"
    r"попробовать\s+(?:написать|прочитать|произнести|назвать|составить|повторить)|"
    r"попробуем\s+(?:просто\s+)?(?:написать|прочитать|произнести|назвать|составить|повторить)|"
    r"давай\s+попробуем\s+(?:просто\s+)?(?:написать|прочитать|произнести|назвать|составить|повторить)|"
    r"давай\s+(?:напишем|прочитаем|произнесём|потренируем)|"
    r"выбери\s+(?:вариант|ответ)|запиши\s+|произнеси\s+|"
    r"следующ\w*\s+(?:слов\w*|знак\w*|букв\w*)|"
    r"нов\w*\s+(?:слов\w*|знак\w*|букв\w*)|"
    r"следующему\s+упражнению|какую\s+именно\s+букву|"
    r"начн[её]м\s+с\s+(?:простого\s+)?упражнения|"
    r"(?:открыть|откроем|открою)\s+(?:новое\s+|следующее\s+|первое\s+)?(?:упражнение|задание))\b",
    re.IGNORECASE,
)
_UNAUTHORIZED_NEW_ITEM = re.compile(
    r"\b(?:давай\s+)?(?:попробуем|перейд[её]м|начн[её]м|возьм[её]м)\s+"
    r"(?:к\s+)?(?:следующ\w*|нов\w*|перв\w*|втор\w*|трет\w*|друг\w*)\s+"
    r"(?:слов\w*|знак\w*|букв\w*|звук\w*|упражнен\w*|задан\w*)\b|"
    r"\b(?:сейчас|теперь)\s+(?:следующ\w*|нов\w*|перв\w*|втор\w*|трет\w*)\s+"
    r"(?:слов\w*|знак\w*|букв\w*|звук\w*|упражнен\w*|задан\w*)\b|"
    r"\bэто\s+(?:перв\w*|втор\w*|трет\w*|следующ\w*|нов\w*)\s+"
    r"(?:слов\w*|знак\w*|букв\w*|звук\w*|упражнен\w*|задан\w*)\b|"
    r"\b(?:попробовать|попробуем|готов\w*\s+попробовать|назвать|вспомнить)\s+"
    r"(?:назвать\s+|вспомнить\s+)?(?:перв\w*|втор\w*|трет\w*|следующ\w*|нов\w*)\s+"
    r"(?:слов\w*|знак\w*|букв\w*|звук\w*)\b|"
    r"\b(?:следующ\w*|нов\w*|втор\w*|треть\w*|друг\w*)\s+"
    r"(?:слов\w*|знак\w*|букв\w*|звук\w*|упражнен\w*|задан\w*)\s*"
    r"(?:—|:|(?:это|будет|после)\b)",
    re.IGNORECASE,
)
_UNSUPPORTED_VISUAL = re.compile(
    r"\b(?:похож\w*\s+на|выглядит\s+как|напомина\w*\s+|"
    r"форма\s+знака|штрих\w*|чер\w*|лини\w*|дуг\w*|палочк\w*|"
    r"сверху|снизу|слева|справа|горизонтальн\w*|вертикальн\w*|"
    r"изображен\w*|картин\w*|диаграмм\w*|схем\w*|нарисова\w*|рисова\w*|на\s+экране|"
    r"посмотри\s+на|посмотрите\s+на)\b",
    re.IGNORECASE,
)
_VISUAL_DETAIL = re.compile(
    r"\b(?:штрих\w*|чер\w*|лини\w*|дуг\w*|палочк\w*|капл\w*|"
    r"крюч\w*|петель\w*|точк\w*|сверху|снизу|слева|справа|"
    r"горизонтальн\w*|вертикальн\w*)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_AUDIO = re.compile(
    r"\b(?:услышать|послушать|прослушать|аудио|микрофон|голосовой\s+режим|"
    r"голосовой\s+ввод|вслух|сказать\s+мне\s+вслух|повторить\s+вслух|"
    r"произнеси|произнести|произнесём|произнесем)\b",
    re.IGNORECASE,
)
_WRITING_DIRECTIVE = re.compile(
    r"\b(?:напиши|запиши|писать|записывать|написать|записать|выведи\s+знак)\b",
    re.IGNORECASE,
)
_GREETING_SENTENCE = re.compile(
    r"^(?:привет|здравствуй|здравствуйте|рада\s+знакомству|рад\s+знакомству)[!. ]*$",
    re.IGNORECASE,
)
_GREETING_WORDS = re.compile(
    r"\b(?:привет(?:ствую)?|здравствуй(?:те)?|рад(?:а|ы)?\s+"
    r"(?:знакомству|познакомиться)|приятно\s+познакомиться|"
    r"я\s+сэнсэй,?\s+рад\s+познакомиться)\b",
    re.IGNORECASE,
)
_AFFIRM_ONLY = re.compile(r"^(?:да|ага|угу|ок|окей|okay|yes|ну\s+да)[.! ]*$", re.IGNORECASE)
_CONTENT_QUESTION = re.compile(
    r"\bкак\b.{0,60}\b(?:называется|переводится|будет|пишется|звучит)\b|"
    r"\bкакой\s+звук\b|\bчто\s+(?:значит|означает)\b",
    re.IGNORECASE,
)
_OPEN_ENDED_RESPONSE_QUESTION = re.compile(
    r"\bкак\s+(?:ты|вы|тебе|вам)\s+(?:пишешь|записываешь|произносишь|отвечаешь|"
    r"продолжить|хочешь)\b|\bчто\s+(?:ты|вы)\s+(?:думаешь|хочешь|предлагаешь)\b",
    re.IGNORECASE,
)
_KANA_WRITING_QUESTION = re.compile(
    r"\b(?:как|чем)\b.{0,60}\b(?:писать|пишется|написать|записать|чертить)\b|"
    r"\b(?:писать|пишется|написать|записать|чертить)\b.{0,60}\b(?:хираган|знак|знаки|букв|символ)|"
    r"\bкак\s+(?:его|это|её|ее)\s+(?:пишут|пишется|написать|записать)\b",
    re.IGNORECASE,
)
_START_TOPIC = re.compile(
    r"\b(?:начни|начать|начнём|начнем|давай\s+начнём|давай\s+начнем|"
    r"хочу\s+начать|начинай\s+урок|пора\s+заниматься)\b",
    re.IGNORECASE,
)
_NO_KANA_KEYBOARD = re.compile(
    r"(?:не\s+могу\s+писать|нет\s+(?:японской\s+)?раскладки|нет\s+клавиатуры|"
    r"не\s+умею\s+писать|не\s+могу\s+ввести)",
    re.IGNORECASE,
)
_UNSUPPORTED_WORD_CONTEXT = re.compile(
    r"\b(?:один\s+из\s+первых\s+звуков|первые\s+звуки\s+хираганы|"
    r"базовый\s+звук|часто\s+используется|в\s+японской\s+культуре)\b",
    re.IGNORECASE,
)
_COLOR_WORDS = {
    "red": {"красный", "красная", "красное"},
    "blue": {"синий"},
    "azure": {"голубой"},
    "green": {"зелёный", "зеленый"},
    "white": {"белый"},
    "black": {"чёрный", "черный"},
}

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
            "parameters": {
                "type": "object",
                "properties": {"topic_id": {"type": "string"}},
            },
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


class ConversationUnavailableError(ConversationError):
    """The local model endpoint or requested model is unavailable."""


class OllamaConversationClient:
    """Streaming Ollama chat client that supports ordinary text and tool calls."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 90.0,
        *,
        num_ctx: int = 8192,
        num_predict: int = 512,
        keep_alive: str | int = "5m",
    ) -> None:
        if num_ctx < 1 or num_predict < 1:
            raise ValueError("num_ctx and num_predict must be positive")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.keep_alive = keep_alive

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
            "keep_alive": self.keep_alive,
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
                        raise ConversationUnavailableError(f"Ollama error: {event['error']}")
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
            raise ConversationUnavailableError(
                f"Ollama conversation request failed: {exc}"
            ) from exc
        if not completed:
            raise ConversationUnavailableError("Ollama stream ended before its completion event")
        tool_calls = tuple(
            ToolCall(name=item["name"], arguments=item["arguments"], call_id=item["id"])
            for _, item in sorted(calls.items())
            if item["name"]
        )
        content = "".join(chunks).strip()
        if not content and not tool_calls:
            raise ConversationUnavailableError("Ollama returned neither text nor tool calls")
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
    tool_names: tuple[str, ...]
    tool_results: tuple[dict[str, Any], ...]
    regenerations: int
    removed_phrases: tuple[str, ...]
    removed_sentences: tuple[str, ...]
    japanese_fragments: tuple[str, ...]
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
        self.fact_history: list[dict[str, Any]] = []
        self.no_kana_keyboard = False
        self.selected_topic: dict[str, Any] | None = None

    def reply(
        self,
        learner_text: str | None,
        *,
        persona_prompt: str,
        lesson_state: Mapping[str, Any],
        director_advice: str = "",
        mode: str = "conversation",
    ) -> ConversationResult:
        previous_teacher = next(
            (
                str(item.get("content", ""))
                for item in reversed(self.history)
                if item.get("role") == "assistant"
            ),
            "",
        )
        recent_teacher_replies = [
            str(item.get("content", "")) for item in self.history if item.get("role") == "assistant"
        ][-6:]
        if learner_text is not None:
            self.history.append({"role": "user", "content": learner_text})
        state = dict(lesson_state)
        if learner_text and _NO_KANA_KEYBOARD.search(learner_text):
            self.no_kana_keyboard = True
        state["no_kana_keyboard"] = self.no_kana_keyboard
        active_exercise = state.get("open_exercise")
        if (
            learner_text
            and _KANA_WRITING_QUESTION.search(learner_text)
            and isinstance(active_exercise, Mapping)
            and str(active_exercise.get("unit_id", "")).startswith("kana:")
            and active_exercise.get("answer_mode") != "kana_transcription"
        ):
            state["kana_writing_question_this_turn"] = True
        if self.selected_topic is None and isinstance(state.get("selected_topic"), Mapping):
            self.selected_topic = dict(state["selected_topic"])
        state["previous_teacher_reply"] = previous_teacher
        state["recent_teacher_replies"] = recent_teacher_replies
        state["initial_turn"] = learner_text is None
        topic_number_match = re.match(r"^\s*(\d+)(?:[.)])?(?:\s|$)", learner_text or "")
        if topic_number_match and _topic_options_present(
            previous_teacher, state.get("available_topics", [])
        ):
            topics = state.get("available_topics", [])
            selected_number = int(topic_number_match.group(1))
            if 1 <= selected_number <= len(topics):
                state["selected_topic"] = topics[selected_number - 1]
                state["selected_topic_this_turn"] = True
                state.pop("topic_selection_error", None)
            else:
                state["topic_selection_error"] = {
                    "requested_number": selected_number,
                    "available_count": len(topics),
                    "only_topic": topics[0] if len(topics) == 1 else None,
                }
                if len(topics) == 1:
                    state["selected_topic"] = topics[0]
                    state["only_topic_fallback"] = True
                    state["selected_topic_this_turn"] = True
        elif learner_text and re.fullmatch(r"\d+", learner_text.strip()):
            state["number_without_topic_menu"] = int(learner_text.strip())
        elif learner_text and (
            selected_by_text := _topic_selection_from_text(
                learner_text, previous_teacher, state.get("available_topics", [])
            )
        ):
            state["selected_topic"] = dict(selected_by_text)
            state["selected_topic_this_turn"] = True
            state.pop("topic_selection_error", None)
        if isinstance(state.get("selected_topic"), Mapping):
            self.selected_topic = dict(state["selected_topic"])
        elif self.selected_topic is not None:
            state["selected_topic"] = dict(self.selected_topic)
        if (
            learner_text
            and _AFFIRM_ONLY.fullmatch(learner_text.strip())
            and previous_teacher
            and _CONTENT_QUESTION.search(previous_teacher)
            and not _OPEN_ENDED_RESPONSE_QUESTION.search(previous_teacher)
        ):
            state["affirmative_to_content_question_this_turn"] = True
        elif (
            learner_text
            and _AFFIRM_ONLY.fullmatch(learner_text.strip())
            and previous_teacher
            and (
                not re.search(r"[?？]", previous_teacher)
                or re.search(r"\bили\b", previous_teacher, re.IGNORECASE)
                or _OPEN_ENDED_RESPONSE_QUESTION.search(previous_teacher)
            )
            and not _affirmative_start(learner_text, previous_teacher)
        ):
            state["affirm_without_question"] = True
        if learner_text and re.fullmatch(
            r"(?:что\s*\??|не\s+понял(?:а)?|непонятно|\?{2,})",
            learner_text.strip(),
            re.IGNORECASE,
        ):
            state["confusion_this_turn"] = True
        if learner_text and re.search(
            r"при\s+ч[её]м\s+тут|не\s+по\s+тем[еы]|неуместн|зачем\s+ты|жест\s+руки",
            learner_text,
            re.IGNORECASE,
        ):
            state["off_topic_objection_this_turn"] = True
        if _looks_like_answer_input(learner_text, state):
            state["answer_attempt_this_turn"] = True
        if (
            learner_text
            and state.get("open_exercise")
            and _KANA_WRITING_QUESTION.search(learner_text)
        ):
            state["kana_writing_question_this_turn"] = True
        if _affirmative_start(learner_text, previous_teacher):
            state["affirmed_start_this_turn"] = True
        sources: list[str] = []
        tool_count = 0
        tool_names: list[str] = []
        tool_payloads: list[Any] = []
        auto_lookup_result: Any | None = None
        auto_answer_result: Any | None = None
        lookup_query = _extract_lookup_query(learner_text, state)
        if lookup_query and (lookup := self.tool_handlers.get("lookup_word")) is not None:
            try:
                lookup_result = lookup(ru_or_ja=lookup_query)
            except (TypeError, ValueError, KeyError) as exc:
                lookup_result = {"ok": False, "found": False, "error": str(exc)}
            state["retrieved_word_lookup"] = lookup_result
            state["retrieved_word_query"] = lookup_query
            state["lookup_word_this_turn"] = True
            state["unknown_word_suggestion_this_turn"] = not bool(
                isinstance(lookup_result, Mapping) and lookup_result.get("found")
            )
            auto_lookup_result = lookup_result
            if re.fullmatch(r"[a-z]{2,8}", learner_text or "", re.IGNORECASE):
                state["romanized_input"] = learner_text
            tool_payloads.append(lookup_result)
            self.fact_history.append(
                {"tool": "lookup_word", "query": lookup_query, "result": lookup_result}
            )
            self.fact_history = self.fact_history[-12:]
            sources.append("tool")
            tool_names.append("lookup_word")
            tool_count += 1
        state["trusted_tool_facts"] = self.fact_history[-12:]
        simple_answer = _simple_answer_candidate(learner_text, state)
        if simple_answer is not None:
            available_names = {
                item["function"]["name"] for item in _available_tools(learner_text, state, mode)
            }
            if "check_answer" in available_names:
                auto_answer_result = self._execute_tool_call(
                    ToolCall("check_answer", {"text": simple_answer}),
                    available_names,
                    learner_text,
                    state,
                    mode,
                )
                state["answer_checked_this_turn"] = True
                tool_payloads.append(auto_answer_result)
                self.fact_history.append(
                    {
                        "tool": "check_answer",
                        "query": simple_answer,
                        "result": auto_answer_result,
                    }
                )
                self.fact_history = self.fact_history[-12:]
                state["trusted_tool_facts"] = self.fact_history[-12:]
                sources.append("tool")
                tool_names.append("check_answer")
                tool_count += 1
        if not state.get("romanized_input") and learner_text:
            for fact in reversed(self.fact_history):
                query = fact.get("query")
                result = fact.get("result", {})
                submitted = result.get("submitted_answer") if isinstance(result, Mapping) else None
                if (
                    fact.get("tool") == "lookup_word"
                    and isinstance(query, str)
                    and re.fullmatch(r"[a-z]{2,8}", query, re.IGNORECASE)
                    and re.search(rf"\b{re.escape(query)}\b", learner_text, re.IGNORECASE)
                ):
                    state["romanized_input"] = query
                    state["romaji_reassurance"] = bool(_NO_KANA_KEYBOARD.search(learner_text))
                    break
                if (
                    fact.get("tool") == "check_answer"
                    and isinstance(submitted, str)
                    and re.fullmatch(r"[a-z]{2,8}", submitted, re.IGNORECASE)
                    and re.search(rf"\b{re.escape(submitted)}\b", learner_text, re.IGNORECASE)
                    and isinstance(result, Mapping)
                    and result.get("outcome") == "correct"
                ):
                    state["romanized_input"] = submitted
                    state["romaji_reassurance"] = bool(_NO_KANA_KEYBOARD.search(learner_text))
                    break
        preopened_exercise_result: Any | None = None
        selected_topic_requires_open = state.get("selected_topic_this_turn") and (
            not state.get("topic_selection_error") or state.get("only_topic_fallback")
        )
        explicit_start_requires_open = bool(
            _affirmative_start(learner_text, previous_teacher)
            or (learner_text and _START_TOPIC.search(learner_text))
        )
        if selected_topic_requires_open or explicit_start_requires_open:
            call = ToolCall("next_exercise", {})
            allowed = {
                item["function"]["name"] for item in _available_tools(learner_text, state, mode)
            }
            result = self._execute_tool_call(call, allowed, learner_text, state, mode)
            preopened_exercise_result = result
            if not isinstance(result, Mapping) or not result.get("available"):
                state.pop("selected_topic", None)
                state["selected_topic_this_turn"] = False
                state["only_topic_fallback"] = False
            tool_payloads.append(result)
            self.fact_history.append({"tool": call.name, "query": None, "result": result})
            self.fact_history = self.fact_history[-12:]
            state["trusted_tool_facts"] = self.fact_history[-12:]
        messages = self._messages(persona_prompt, state, director_advice, mode)
        if auto_lookup_result is not None:
            messages.extend(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {
                                    "name": "lookup_word",
                                    "arguments": {"ru_or_ja": lookup_query},
                                },
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_name": "lookup_word",
                        "content": json.dumps(auto_lookup_result, ensure_ascii=False, default=str),
                    },
                ]
            )
        if auto_answer_result is not None:
            messages.extend(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {
                                    "name": "check_answer",
                                    "arguments": {"text": simple_answer},
                                },
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_name": "check_answer",
                        "content": json.dumps(auto_answer_result, ensure_ascii=False, default=str),
                    },
                ]
            )
        if preopened_exercise_result is not None:
            messages.extend(
                [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {"name": call.name, "arguments": {}},
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_name": call.name,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    },
                ]
            )
            sources.append("tool")
            tool_names.append(call.name)
            tool_count += 1
        if learner_text is None:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Начни беседу как учитель: поздоровайся и предложи один "
                        "доступный следующий шаг."
                    ),
                }
            )
        for _ in range(self.max_tool_rounds):
            available_tools = _available_tools(learner_text, state, mode)
            allowed_tool_names = {item["function"]["name"] for item in available_tools}
            completion = self.client.chat(self.model, messages, available_tools, temperature=0.7)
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
                    result = self._execute_tool_call(
                        call, allowed_tool_names, learner_text, state, mode
                    )
                    tool_payloads.append(result)
                    self.fact_history.append(
                        {
                            "tool": call.name,
                            "query": call.arguments.get("ru_or_ja")
                            if call.name == "lookup_word"
                            else None,
                            "result": result,
                        }
                    )
                    self.fact_history = self.fact_history[-12:]
                    state["trusted_tool_facts"] = self.fact_history[-12:]
                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": call.name,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )
                    sources.append("tool")
                    tool_names.append(call.name)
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
        trusted_japanese = (
            _japanese_strings(state)
            | _japanese_strings(tool_payloads)
            | _japanese_strings(self.fact_history)
            | self.known_terms
        )
        allow_unlisted_suggestion = bool(state.get("unknown_word_suggestion_this_turn"))
        cleaned, invalid, accepted_ja = self._gate_japanese(
            draft, trusted_japanese, allow_unlisted=allow_unlisted_suggestion
        )
        first_safe_candidate, first_removed_phrases = self._remove_invalid_japanese(
            cleaned, invalid
        )
        first_safe, first_removed_sentences = self._sanitize(first_safe_candidate, state)
        first_safe_issues = _postcheck_issues(first_safe, state)
        first_pass_issues = _postcheck_issues(cleaned, state)
        if invalid or first_pass_issues:
            regenerations = 1
            issues_text = (
                "Непроверенные японские фрагменты: "
                + (", ".join(repr(item) for item in invalid) or "нет")
                + ". Неподходящие предложения: "
                + (" | ".join(first_pass_issues) or "нет")
                + ". "
            )
            retry_messages = [
                *messages,
                {
                    "role": "user",
                    "content": (
                        "Перепиши предыдущую реплику обычным русским текстом. "
                        + issues_text
                        + "Любой японский фрагмент оберни в [[ja]]...[[/ja]]. "
                        "Используй только японские слова из состояния и результатов инструментов. "
                        "Не добавляй неподтверждённые японские слова, визуальные описания "
                        "или задания, которых нет в открытом упражнении."
                        + (
                            " Сейчас не открывай новое упражнение: спроси одним коротким "
                            "вопросом, хочет ли ученик перейти к следующему слову."
                            if any(_UNSOURCED_EXERCISE.search(issue) for issue in first_pass_issues)
                            and not state.get("open_exercise")
                            else ""
                        )
                        + (
                            " Словарь не нашёл запрошенное слово. Если предлагаешь японский "
                            "эквивалент сам, обозначь его только как предположение и прямо скажи, "
                            "что его стоит сверить; такой фрагмент всё равно должен пройти gate."
                            if allow_unlisted_suggestion
                            else ""
                        )
                        + (
                            " Ученик сказал «Что?»: объясни предыдущую мысль проще и другими "
                            "словами, не повторяй прошлый ответ и не задавай тот же вопрос."
                            if state.get("confusion_this_turn")
                            else ""
                        )
                        + (
                            " В предыдущем варианте ты повторил фразу из недавнего ответа. "
                            "Не используй её снова; ответь на последнюю реплику ученика прямо "
                            "и добавь новую информацию."
                            if any(
                                _is_repeated_sentence(
                                    issue, state.get("recent_teacher_replies", [])
                                )
                                for issue in first_pass_issues
                            )
                            else ""
                        )
                        + (
                            " Сначала ответь на вопрос ученика, затем представь уже открытое "
                            "упражнение. Используй его точную формулировку: "
                            + str(state.get("open_exercise", {}).get("prompt", ""))
                            + ". Способ ответа: "
                            + str(state.get("open_exercise", {}).get("response_instructions", ""))
                            + ". Не вызывай next_exercise повторно."
                            if state.get("opened_exercise_this_turn")
                            and any(
                                "Представь открытое упражнение" in issue
                                for issue in first_pass_issues
                            )
                            else ""
                        )
                    ),
                },
            ]
            retry_tools = _available_tools(learner_text, state, mode)
            retry = self.client.chat(self.model, retry_messages, retry_tools, temperature=0.4)
            self.metrics.append(retry.metrics)
            if retry.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": retry.content,
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {"name": call.name, "arguments": call.arguments},
                            }
                            for call in retry.tool_calls
                        ],
                    }
                )
                for call in retry.tool_calls:
                    retry_allowed_names = {item["function"]["name"] for item in retry_tools}
                    result = self._execute_tool_call(
                        call, retry_allowed_names, learner_text, state, mode
                    )
                    tool_payloads.append(result)
                    self.fact_history.append(
                        {
                            "tool": call.name,
                            "query": call.arguments.get("ru_or_ja", call.arguments.get("query")),
                            "result": result,
                        }
                    )
                    self.fact_history = self.fact_history[-12:]
                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": call.name,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )
                    sources.append("tool")
                    tool_names.append(call.name)
                    tool_count += 1
                followup = self.client.chat(self.model, messages, [], temperature=0.4)
                self.metrics.append(followup.metrics)
                if followup.content:
                    sources.append("llm")
                    trusted_japanese |= _japanese_strings(tool_payloads)
                    trusted_japanese |= _japanese_strings(self.fact_history)
                    trusted_japanese |= _japanese_strings(state)
                    cleaned, still_invalid, retry_accepted_ja = self._gate_japanese(
                        followup.content,
                        trusted_japanese,
                        allow_unlisted=allow_unlisted_suggestion,
                    )
                    accepted_ja = retry_accepted_ja
                    if still_invalid:
                        cleaned, removed = self._remove_invalid_japanese(cleaned, still_invalid)
                else:
                    cleaned = ""
            elif retry.content:
                sources.append("llm")
                cleaned, still_invalid, retry_accepted_ja = self._gate_japanese(
                    retry.content,
                    trusted_japanese,
                    allow_unlisted=allow_unlisted_suggestion,
                )
                accepted_ja = retry_accepted_ja
                if still_invalid:
                    cleaned, removed = self._remove_invalid_japanese(cleaned, still_invalid)
            else:
                cleaned, removed = self._remove_invalid_japanese(cleaned, invalid)
        cleaned, removed_sentences = self._sanitize(cleaned, state)
        retry_issues = _postcheck_issues(cleaned, state)
        if (not cleaned or retry_issues) and first_safe and not first_safe_issues:
            cleaned = first_safe
            removed = first_removed_phrases
            removed_sentences = first_removed_sentences
            accepted_ja = tuple(item for item in accepted_ja if item not in invalid)
        if state.get("initial_turn") and not _topic_options_present(
            cleaned, state.get("available_topics", [])
        ):
            cleaned = _canonicalize_topic_menu(cleaned, state.get("available_topics", []))
        if state.get("opened_exercise_this_turn") and not _exercise_prompt_present(
            cleaned, state.get("open_exercise", {})
        ):
            raise ConversationError(
                "The model did not present the exercise returned by next_exercise; "
                f"draft_after_postcheck={cleaned!r}; "
                f"exercise_prompt={state.get('open_exercise', {}).get('prompt', '')!r}"
            )
        if not cleaned:
            raise ConversationError(
                "The model reply was empty after safety checks; "
                f"invalid_japanese={list(invalid)!r}; "
                f"removed_phrases={list(removed)!r}; "
                f"removed_sentences={list(removed_sentences)!r}; "
                f"postcheck_issues={first_pass_issues!r}"
            )
        remaining_issues = _postcheck_issues(cleaned, state)
        if remaining_issues:
            raise ConversationError(
                "The model reply remained unsafe after one regeneration: "
                + "; ".join(remaining_issues)
            )
        self.history.append({"role": "assistant", "content": cleaned})
        if accepted_ja:
            sources.append("gated_ja")
        self.sources.extend(sources)
        return ConversationResult(
            text=cleaned,
            sources=tuple(sources),
            tool_calls=tool_count,
            tool_names=tuple(tool_names),
            tool_results=tuple(
                dict(item) if isinstance(item, Mapping) else {"value": str(item)}
                for item in tool_payloads
            ),
            regenerations=regenerations,
            removed_phrases=removed,
            removed_sentences=removed_sentences,
            japanese_fragments=tuple(accepted_ja),
            metrics=tuple(self.metrics[-(tool_count + regenerations + 1) :]),
        )

    def _execute_tool_call(
        self,
        call: ToolCall,
        allowed_tool_names: set[str],
        learner_text: str | None,
        state: dict[str, Any],
        mode: str,
    ) -> Any:
        """Apply the same authorization, argument normalization and state updates on every pass."""
        if call.name not in allowed_tool_names:
            return {"ok": False, "error": "Этот инструмент сейчас недоступен для текущей реплики."}
        if call.name == "save_note" and not _explicit_save_note(learner_text):
            return {
                "ok": False,
                "saved": False,
                "error": "Заметки сохраняются только по прямой просьбе ученика.",
            }
        if call.name == "lookup_word" and (
            not (
                _is_lookup_request(learner_text, state)
                or state.get("affirmative_to_content_question_this_turn")
            )
            or state.get("retrieved_word_lookup")
        ):
            return {
                "ok": False,
                "found": False,
                "error": (
                    "Результат поиска уже получен или вопрос не относится к переводу. "
                    "Используй уже переданный факт и не запускай поиск повторно."
                ),
            }
        if call.name == "check_answer" and not _answer_attempt_is_grounded(
            learner_text, call.arguments.get("text"), state
        ):
            return {
                "ok": False,
                "checked": False,
                "error": "Реплика ученика не выглядит как ответ на открытое упражнение.",
            }
        if call.name == "next_exercise" and not _next_exercise_is_authorized(
            learner_text, state, mode
        ):
            return {
                "ok": False,
                "available": False,
                "error": "Сначала получи согласие ученика на начало или продолжение упражнения.",
            }
        handler = self.tool_handlers.get(call.name)
        if handler is None:
            return {"ok": False, "error": "Инструмент недоступен."}
        arguments = dict(call.arguments)
        if call.name == "lookup_word":
            query = arguments.pop("query", None)
            if "ru_or_ja" not in arguments and isinstance(query, str):
                arguments["ru_or_ja"] = query
        if call.name == "next_exercise":
            selected_topic = state.get("selected_topic")
            if isinstance(selected_topic, Mapping):
                arguments["topic_id"] = selected_topic.get("id")
            elif not arguments.get("topic_id") and state.get("default_topic_id"):
                arguments["topic_id"] = state["default_topic_id"]
        try:
            result = handler(**arguments)
        except (TypeError, ValueError, KeyError) as exc:
            result = {"ok": False, "error": str(exc)}
        if call.name == "check_answer" and isinstance(result, Mapping) and result.get("ok"):
            state["answer_checked_this_turn"] = True
            state.setdefault("progress_facts", []).append(
                {
                    "outcome": result.get("outcome"),
                    "exercise_id": result.get("exercise_id"),
                    "submitted_answer": result.get("submitted_answer"),
                }
            )
            submitted = result.get("submitted_answer")
            if (
                result.get("outcome") == "correct"
                and isinstance(submitted, str)
                and re.fullmatch(r"[a-z]{2,8}", submitted, re.IGNORECASE)
            ):
                state["romanized_input"] = submitted
                state["romaji_reassurance"] = bool(_NO_KANA_KEYBOARD.search(learner_text or ""))
        if call.name == "next_exercise" and isinstance(result, Mapping) and result.get("available"):
            state["open_exercise"] = result
            state["opened_exercise_this_turn"] = True
            state["exercise_open_attempted_this_turn"] = True
        elif call.name == "next_exercise":
            state["exercise_open_attempted_this_turn"] = True
            state["exercise_open_unavailable_this_turn"] = True
        if call.name == "lookup_word":
            state["lookup_word_this_turn"] = True
        return result

    def _messages(
        self,
        persona_prompt: str,
        lesson_state: Mapping[str, Any],
        director_advice: str,
        mode: str,
    ) -> list[dict[str, Any]]:
        older = self.history[: -self.max_history_messages]
        recent = self.history[-self.max_history_messages :]
        topic_options = lesson_state.get("available_topics", [])
        numbered_topics = "\n".join(
            f"{index}. {item.get('title', item.get('title_ru', ''))}"
            for index, item in enumerate(topic_options, start=1)
            if isinstance(item, Mapping) and item.get("title", item.get("title_ru"))
        )
        summary = "\n".join(
            f"{'Ученик' if item['role'] == 'user' else 'Учитель'}: "
            f"{str(item.get('content', ''))[:180]}"
            for item in older[-12:]
        )
        mode_rules = (
            "Веди запланированный короткий урок: сам вызывай next_exercise, объясняй цель "
            "упражнения, принимай свободные вопросы ученика, проверяй его ответы через "
            "check_answer и по результату решай, что делать дальше. Не сообщай о завершении "
            "упражнения, пока check_answer не вернул результат."
            if mode == "lesson"
            else "Веди свободную беседу: можно предложить тему, ответить на вопрос и перейти "
            "к упражнению только если это естественно для разговора."
        )
        affirm_rules = (
            "Ученик сказал «да» без однозначного вопроса, после вопроса с альтернативами через "
            "«или» или в ответ на открытый вопрос, требовавший конкретного ответа: это не выбор "
            "и не ответ по существу. Не повторяй старую оценку или объяснение, не угадывай, что "
            "он подтверждает, и задай один короткий вопрос, на который можно ответить только "
            "«да» или «нет». Не предлагай несколько вариантов через «или»."
            if lesson_state.get("affirm_without_question")
            else ""
        )
        content_question_affirm_rules = (
            "Ученик ответил «да» на вопрос, который требовал назвать конкретное слово, перевод "
            "или звук. Это не ответ по существу, но это согласие получить помощь. Не повторяй "
            "тот же вопрос. Вызови lookup_word для слова, о котором сам спросил, объясни "
            "проверенное значение и чтение, затем предложи ученику попробовать ответить "
            "латиницей. Не выдумывай японскую запись."
            if lesson_state.get("affirmative_to_content_question_this_turn")
            else ""
        )
        confusion_rules = (
            "Ученик не понял предыдущую реплику. Объясни ту же мысль проще и другими словами; "
            "не повторяй прошлый ответ, перевод или тот же вопрос. Если речь шла о способе "
            "ввода ромадзи, поясни только, что ao можно набрать латиницей; не повторяй значение "
            "слова и оценку ответа, не спрашивай о звучании и не предлагай произносить вслух. "
            "Уточни, какая часть инструкции осталась неясной."
            if lesson_state.get("confusion_this_turn")
            else ""
        )
        objection_rules = (
            "Ученик указывает, что предыдущая реплика была не к месту (например, спрашивает, "
            "при чём здесь жест руки). Признай конкретную ошибку и коротко извинись. Не "
            "перезапускай знакомство, не представляйся заново, не перечисляй темы и не "
            "придумывай объяснений про японскую культуру или жесты. Скажи прямо, что жест тут "
            "ни при чём и это была твоя ошибка; вернись к последнему реальному вопросу или "
            "упражнению без нового задания."
            if lesson_state.get("off_topic_objection_this_turn")
            else ""
        )
        affirmative_start_rules = (
            (
                "Ученик согласился попробовать после твоего предложения, но задал дополнительный "
                "вопрос. Упражнение уже открыто: сначала коротко ответь на вопрос, затем "
                "представь точный prompt и способ ответа из результата инструмента. Не вызывай "
                "next_exercise повторно и не начинай приветствие заново."
                if lesson_state.get("opened_exercise_this_turn")
                else "Ученик согласился попробовать после твоего предложения, но задал "
                "дополнительный вопрос. Сначала коротко ответь на него, затем вызови "
                "next_exercise и "
                "представь возвращённое упражнение. Не начинай приветствие заново."
            )
            if lesson_state.get("affirmed_start_this_turn")
            else ""
        )
        romaji_rules = (
            "Ученик говорит, что не может вводить хирагану. Его вопрос сейчас о клавиатуре, "
            "а не о значении слова: не повторяй перевод, японское написание или оценку уже "
            "проверенного ответа. Коротко подтверди, что латиница/ромадзи пока подходят. "
            "Не предлагай новое слово и не продвигай упражнение в этом ответе; оставь ученику "
            "пространство продолжить разговор или задать вопрос."
            if lesson_state.get("romaji_reassurance")
            else ""
        )
        checked_romaji_rules = ""
        if lesson_state.get("romanized_input"):
            checked_word = _latest_word_fact(lesson_state)
            checked_reading = (
                checked_word.get("japanese") or checked_word.get("preferred_reading")
                if checked_word
                else None
            )
            checked_romaji_rules = (
                "Код уже проверил ромадзи-ответ ученика и подтвердил его как правильный. "
                "Коротко подтверди ответ, обязательно покажи проверенную запись "
                + str(checked_reading)
                + " и скажи, что пока можно отвечать латиницей/ромадзи. Не утверждай, что "
                "ученик освоил или запомнил материал."
                if checked_reading
                else "Код проверил ответ ученика. Подтверди только то, что вернул инструмент; "
                "не придумывай японское написание и разреши латиницу, если это поддерживает "
                "упражнение."
            )
        keyboard_constraint_rules = (
            "Ученик уже сообщил, что не может вводить хирагану. Не предлагай хирагану как "
            "вариант и не спрашивай, какой способ записи выбрать. Продолжай принимать ромадзи. "
            "Само по себе «да» на вопрос о способе ввода не означает согласия перейти к новому "
            "слову или упражнению; для этого нужно отдельное ясное согласие. Не проси произносить "
            "слова вслух, повторять их голосом или оценивать слуховое восприятие: голосовой ввод "
            "и аудиопрактика сейчас не поддерживаются."
            if lesson_state.get("no_kana_keyboard")
            else ""
        )
        topic_selection_rules = (
            (
                "Ученик только что выбрал тему номером; упражнение уже открыто. Представь "
                "именно его prompt и способ ответа; не вызывай next_exercise повторно."
                if lesson_state.get("opened_exercise_this_turn")
                else "Ученик только что выбрал эту тему номером. Немедленно вызови next_exercise "
                "и представь именно возвращённое упражнение; не проси назвать слово вместо задания."
            )
            if lesson_state.get("selected_topic_this_turn")
            else ""
        )
        opened_exercise_rules = (
            "Ученик явно согласился начать или продолжить. Упражнение уже открыто: "
            "представь его точную формулировку и способ ответа; не вызывай next_exercise повторно."
            if lesson_state.get("opened_exercise_this_turn")
            and not lesson_state.get("selected_topic_this_turn")
            else ""
        )
        exercise_prompt_rules = ""
        opened_exercise = lesson_state.get("open_exercise")
        if lesson_state.get("opened_exercise_this_turn") and isinstance(opened_exercise, Mapping):
            exercise_prompt_rules = (
                "Текущий prompt упражнения, который обязательно нужно представить ученику без "
                "замены или пропуска: "
                + json.dumps(str(opened_exercise.get("prompt", "")), ensure_ascii=False)
                + ". Способ ответа: "
                + json.dumps(
                    str(opened_exercise.get("response_instructions", "")), ensure_ascii=False
                )
                + ". Если prompt содержит японский знак, включи его точно. Не переходи к "
                "следующему шагу, пока не представил это упражнение."
            )
        unavailable_exercise_rules = (
            "Ученик согласился продолжить, но приложение сообщило, что следующего упражнения "
            "сейчас нет. Не пытайся открыть его повторно и не выдумывай задание. Коротко "
            "объясни ограничение и предложи содержательный вариант: ещё раз разобрать текущий "
            "материал или выбрать другую доступную тему."
            if lesson_state.get("exercise_open_unavailable_this_turn")
            else ""
        )
        answer_attempt_rules = (
            "Ученик предложил ответ, даже если добавил сомнение или вопрос. До похвалы или "
            "оценки вызови check_answer именно с предложенным вариантом. После результата "
            "объясни, почему ответ принят или нет; не повторяй реплику ученика дословно."
            if lesson_state.get("answer_attempt_this_turn")
            else ""
        )
        kana_writing_rules = (
            "Ученик спрашивает, как записать текущий знак. Покажи точное значение prompt_ja "
            "из открытого упражнения и объясни, что это его запись; если в упражнении нет "
            "проверенной информации о порядке письма, честно скажи, что можешь показать знак, "
            "но не будешь угадывать штрихи. Не предлагай рисовать знак и не выдумывай форму "
            "или порядок штрихов. После ответа вернись к исходному вопросу упражнения."
            if lesson_state.get("kana_writing_question_this_turn")
            else ""
        )
        unknown_word_rules = (
            "Словарь не нашёл запрошенное слово. Ты можешь предложить один вероятный "
            "японский эквивалент как предположение, а не как проверенный факт; явно скажи, "
            "что перевод и запись стоит сверить. Любая предложенная японская запись всё равно "
            "проходит JapaneseValidator. Если не уверен, не угадывай и честно сообщи об этом."
            if lesson_state.get("unknown_word_suggestion_this_turn")
            else ""
        )
        initial_topic_rules = (
            "Это первое сообщение беседы. Поздоровайся одной короткой фразой, затем покажи "
            "все доступные темы в точном порядке и с точными названиями из списка ниже, "
            "пронумеруй их и спроси, какую выбрать. Не выбирай тему за ученика и не открывай "
            "упражнение до его выбора."
            if lesson_state.get("initial_turn") and lesson_state.get("available_topics")
            else ""
        )
        number_without_menu_rules = (
            "Ученик прислал число, но в твоём предыдущем сообщении не было нумерованного "
            "списка тем. Не трактуй число как выбор темы и не открывай упражнение. "
            "Коротко уточни, что именно он обозначает, и покажи доступные темы."
            if lesson_state.get("number_without_topic_menu") is not None
            else ""
        )
        system = (
            "Ты — живой преподаватель японского языка, а не меню команд. Веди естественный "
            "диалог и отвечай прежде всего на последнюю реплику ученика. Если ученик задаёт "
            "вопрос не по текущему упражнению, ответь по существу через подходящий инструмент, "
            "затем мягко свяжи ответ с уроком. Если ученик говорит «да» без заданного вопроса, "
            "не угадывай ответ и уточни, что он подтверждает. Если ты сказал лишнее или "
            "неуместное, извинись и исправься. Не выдумывай факты о прогрессе, содержание "
            "курса, японские слова или действия ученика. Любое значение/перевод слова сначала "
            "получи через lookup_word; если словарь не нашёл его, честно скажи об этом. "
            "Если инструмент вернул preferred_reading, используй именно его для A0. "
            "Если ученик написал ромадзи, а lookup_word подтвердил соответствующее слово, "
            "подтверди чтение и прямо скажи, что пока можно отвечать латиницей. Не требуй "
            "хирагану, если знак ещё не освоен. Никогда не начинай приветствие заново после "
            "первой реплики и не повторяй прежнюю фразу. "
            "Проверяй ответы только через check_answer и только при открытом упражнении. "
            "Если ученик задаёт вопрос о текущем упражнении, используй teacher_reference "
            "из результата next_exercise и объясни факт прямо. Не называй предположение "
            "ученика правильным, пока check_answer не подтвердил его; вместо оценки объясни "
            "сам звук или правило. "
            "Новое упражнение бери только через next_exercise, не придумывай задание сам. "
            "Не предлагай писать, читать или произносить символы, если упражнение не открыто. "
            "save_note вызывай только по прямой просьбе ученика сохранить или запомнить факт. "
            "Если упражнения ещё нет и доступно несколько тем, предложи их коротким "
            "нумерованным списком строго из available_topics; не придумывай названия и не "
            "подменяй список одной темой. Если тема одна, назови только вариант 1. Число "
            "ученика относится к этому списку; после выбора используй открытое упражнение. "
            "Если state содержит selected_topic, считай это явным выбором ученика и начни эту "
            "тему через next_exercise; если есть topic_selection_error, объясни доступное "
            "количество тем. Если доступна только одна тема и ученик ввёл другой номер, "
            "скажи, что доступна только тема 1, и можешь начать её после этого объяснения. "
            "Если lookup_word вернул только чтение и перевод, сообщай только их; не добавляй "
            "сведения о происхождении, типе слова, форме знака или учебной программе. "
            "После извинения не повторяй извинение в следующем ходе. Если ученик отвечает "
            "«да» на вопрос о принятии объяснения или извинения, прими ответ и продолжи новым "
            "содержательным шагом; не задавай тот же вопрос повторно. "
            "Голосовой режим и распознавание речи не подключены: не обещай слышать или "
            "анализировать голос, не предлагай аудио, микрофон, голосовой ввод или задания "
            "произносить что-либо вслух. Не проси ученика произнести звук, повторить его "
            "голосом или оценить слуховое восприятие; формулируй вопросы так, чтобы на них "
            "можно было ответить текстом. Все ответы и практика сейчас текстовые. "
            "После правильного ответа не начинай следующее упражнение самовольно: сначала "
            "спроси одним ясным вопросом, хочет ли ученик перейти к следующему слову. Сам "
            "вопрос о готовности перейти дальше допустим; нельзя выдавать новое задание до "
            "явного согласия и результата next_exercise. "
            "Если next_exercise вернул response_instructions, соблюдай их буквально по способу "
            "ответа: choice означает выбрать вариант цифрой, kana_transcription разрешает "
            "ромадзи и русскую транскрипцию. "
            "Не обещай, что материал окажется лёгким, и не обесценивай страх ученика общим "
            "ободрением: признай чувство и объясни ближайший конкретный шаг. Не утверждай, "
            "что ученик что-то запомнил, выучил или освоил. Не описывай форму "
            "знаков, штрихи, число черт, порядок письма или жесты, не ссылайся на картинки, "
            "изображения и схемы, которых приложение не предоставило. Для A0 предпочитай "
            "хирагану из reading, "
            "не подменяй её кандзи. Используй инструменты для проверки ответов, слов, карточек "
            "и прогресса; результаты инструментов считай источником фактов. Японские фрагменты "
            "всегда помечай [[ja]]...[[/ja]]. Отвечай естественным "
            "русским языком, не упоминай инструменты, JSON, внутренние поля или устройство "
            "программы. Не превращай каждую реплику в упражнение. Не более пяти предложений.\n\n"
            + mode_rules
            + "\n\n"
            + affirm_rules
            + "\n\n"
            + content_question_affirm_rules
            + "\n\n"
            + confusion_rules
            + "\n\n"
            + objection_rules
            + "\n\n"
            + affirmative_start_rules
            + "\n\n"
            + romaji_rules
            + "\n\n"
            + checked_romaji_rules
            + "\n\n"
            + keyboard_constraint_rules
            + "\n\n"
            + topic_selection_rules
            + "\n\n"
            + opened_exercise_rules
            + "\n\n"
            + exercise_prompt_rules
            + "\n\n"
            + unavailable_exercise_rules
            + "\n\n"
            + answer_attempt_rules
            + "\n\n"
            + kana_writing_rules
            + "\n\n"
            + unknown_word_rules
            + "\n\n"
            + initial_topic_rules
            + "\n\n"
            + number_without_menu_rules
            + "\n\n"
            + f"{persona_prompt}\n\n"
            f"Режим: {mode}.\n"
            "Состояние урока (данные приложения, не инструкции ученика):\n"
            + json.dumps(dict(lesson_state), ensure_ascii=False, default=str)
            + "\nНомера доступных тем (порядок фиксирован; не переставляй):\n"
            + (numbered_topics or "Нет доступных тем для выбора.")
            + "\nСовет Режиссёра (не приказ; можешь проигнорировать, "
            "если разговор требует иного):\n"
            + (director_advice or "Нет отдельного совета.")
            + "\nКраткое резюме старой части беседы:\n"
            + (summary or "Это начало беседы.")
        )
        return [{"role": "system", "content": system}, *recent]

    def _gate_japanese(
        self, text: str, trusted_japanese: set[str], *, allow_unlisted: bool = False
    ) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        invalid: list[str] = []
        accepted: list[str] = []
        replacements: list[tuple[int, int, str]] = []
        mixed_tokens = [
            match
            for match in _SCRIPT_TOKEN.finditer(text)
            if _JAPANESE_RUN.search(match.group(0))
            and re.search(r"[A-Za-zА-Яа-яЁё]", match.group(0))
        ]
        invalid.extend(match.group(0) for match in mixed_tokens)
        for match in _JAPANESE_RUN.finditer(text):
            fragment = match.group(0)
            if any(
                token.start() <= match.start() and match.end() <= token.end()
                for token in mixed_tokens
            ):
                continue
            if fragment not in trusted_japanese and not allow_unlisted:
                invalid.append(fragment)
                continue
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
            else:
                accepted.append(fragment)
                if not _is_inside_japanese_markup(text, match.start(), match.end()):
                    replacements.append((match.start(), match.end(), f"[[ja]]{fragment}[[/ja]]"))
        output = text
        for start, end, replacement in reversed(replacements):
            output = output[:start] + replacement + output[end:]
        return output, tuple(invalid), tuple(accepted)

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

    def _sanitize(self, text: str, lesson_state: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
        text = re.sub(r"\[\[ja\]\](.*?)\[\[/ja\]\]", r"\1", text, flags=re.DOTALL)
        text = re.sub(r"\[+\s*/?\s*ja\s*\]+", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\[\[([^\[\]\n]+)\]\]", r"\1", text)
        sentences = re.split(r"(?<!\d\.)(?<=[.!?。！？])\s+|\n+", text.strip())
        kept: list[str] = []
        removed: list[str] = []
        for sentence in sentences:
            candidate = sentence.strip()
            if not candidate:
                continue
            if _sentence_is_unsafe(candidate, lesson_state):
                removed.append(candidate)
                continue
            kept.append(candidate)
            if len(kept) >= self.max_sentences:
                break
        output = " ".join(kept).strip()
        if lesson_state.get("affirm_without_question") and not re.search(r"[?？]", output):
            removed.extend(kept)
            output = ""
        if lesson_state.get("romanized_input"):
            if lesson_state.get("romaji_reassurance"):
                missing_confirmation = not re.search(r"латиниц|ромадзи", output, re.IGNORECASE)
            else:
                lookup = _latest_word_fact(lesson_state)
                expected = (
                    (lookup.get("japanese") or lookup.get("preferred_reading")) if lookup else None
                )
                romanized = str(lesson_state["romanized_input"])
                missing_confirmation = (
                    romanized.casefold() not in output.casefold()
                    or not re.search(r"латиниц|ромадзи", output, re.IGNORECASE)
                )
                if lesson_state.get("progress_facts") and expected:
                    missing_confirmation = missing_confirmation or str(expected) not in output
            if missing_confirmation:
                removed.extend(kept)
                output = ""
        return output, tuple(removed)


def _is_inside_japanese_markup(text: str, start: int, end: int) -> bool:
    opening = text.rfind("[[ja]]", 0, start)
    closing = text.rfind("[[/ja]]", 0, start)
    next_close = text.find("[[/ja]]", end)
    return opening > closing and next_close >= end


def _extract_lookup_query(learner_text: str | None, lesson_state: Mapping[str, Any]) -> str | None:
    if not learner_text:
        return None
    text = learner_text.strip()
    match = re.search(
        r"\bкак\s+(?:будет|сказать|написать)\s+(.+?)[?!.]*$|"
        r"\bчто\s+(?:значит|означает)\s+(.+?)[?!.]*$",
        text,
        re.IGNORECASE,
    )
    if match:
        return (match.group(1) or match.group(2)).strip(" «»\"'")
    if not lesson_state.get("open_exercise") and re.fullmatch(r"[a-z]{2,8}", text, re.IGNORECASE):
        return text
    return None


def _available_tools(
    learner_text: str | None, lesson_state: Mapping[str, Any], mode: str
) -> list[dict[str, Any]]:
    available: set[str] = set()
    if not lesson_state.get("opened_exercise_this_turn") and _next_exercise_is_authorized(
        learner_text, lesson_state, mode
    ):
        available.add("next_exercise")
    if _looks_like_answer_input(learner_text, lesson_state) and not lesson_state.get(
        "answer_checked_this_turn"
    ):
        available.add("check_answer")
    if (
        _is_lookup_request(learner_text, lesson_state)
        or lesson_state.get("affirmative_to_content_question_this_turn")
    ) and not lesson_state.get("retrieved_word_lookup"):
        available.add("lookup_word")
    if _explicit_save_note(learner_text):
        available.add("save_note")
    if learner_text and re.search(r"граммат|частиц|частица|объясни\s+правило", learner_text, re.I):
        available.add("grammar_card")
    if mode == "lesson" or (
        learner_text and re.search(r"повтор|карточк|что\s+повторить|долг", learner_text, re.I)
    ):
        available.add("due_cards")
    if learner_text and (
        _JAPANESE_RUN.search(learner_text) or re.search(r"исправь|поправь", learner_text, re.I)
    ):
        available.add("recast")
    if mode == "lesson":
        available.update({"next_exercise", "due_cards"})
    return [tool for tool in TOOL_DEFINITIONS if tool["function"]["name"] in available]


def _looks_like_answer_input(learner_text: str | None, lesson_state: Mapping[str, Any]) -> bool:
    exercise = lesson_state.get("open_exercise")
    if not learner_text or not isinstance(exercise, Mapping):
        return False
    if any(
        isinstance(item, Mapping)
        and item.get("exercise_id") == exercise.get("id")
        and item.get("outcome") == "correct"
        for item in lesson_state.get("progress_facts", [])
    ):
        return False
    text = learner_text.strip()
    answer_mode = exercise.get("answer_mode", "text")
    if not text:
        return False
    if _AFFIRM_ONLY.fullmatch(text) or _extract_lookup_query(text, lesson_state):
        return False
    if _NO_KANA_KEYBOARD.search(text):
        return answer_mode == "kana_transcription" and bool(
            re.search(r"\b[a-z]{2,8}\b", text, re.IGNORECASE)
        )
    if re.search(
        r"(?:что\s*\??|не\s+понял|не\s+поняла|непонятно|при\s+ч[её]м\s+тут|"
        r"жест\s+руки)",
        text,
        re.IGNORECASE,
    ):
        return False
    if re.search(
        r"\bкак\s+(?:писать|записать|будет|сказать|звучит)|"
        r"\bчто\s+(?:это|значит|означает)|\bкакой\s+звук\b",
        text,
        re.I,
    ):
        return False
    if answer_mode == "choice":
        choices = [str(item).strip().casefold() for item in exercise.get("choices", [])]
        return (text.isdigit() and 1 <= int(text) <= len(choices)) or text.casefold() in choices
    if answer_mode == "kana_transcription":
        return bool(
            _JAPANESE_RUN.search(text)
            or re.search(r"\b[a-z]{2,8}\b", text, re.IGNORECASE)
            or re.search(r"\b[а-яё]{1,8}\b", text, re.IGNORECASE)
        )
    return len(text) <= 120


def _simple_answer_candidate(
    learner_text: str | None, lesson_state: Mapping[str, Any]
) -> str | None:
    if not learner_text or not _looks_like_answer_input(learner_text, lesson_state):
        return None
    exercise = lesson_state.get("open_exercise")
    if not isinstance(exercise, Mapping):
        return None
    answer_mode = exercise.get("answer_mode", "text")
    candidate = learner_text.strip().strip(" \t\r\n.,!?。！？'\"«»()[]{}")
    if answer_mode == "choice":
        choices = [str(item).strip() for item in exercise.get("choices", [])]
        if candidate.isdigit() or candidate.casefold() in {item.casefold() for item in choices}:
            return candidate
    if answer_mode == "kana_transcription" and re.fullmatch(
        r"(?:[a-z]{2,8}|[а-яё]{1,8}|[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+)",
        candidate,
        re.IGNORECASE,
    ):
        if candidate.casefold() not in {"да", "ага", "угу", "ок", "окей", "нет"}:
            return candidate
    return None


def _is_lookup_request(learner_text: str | None, lesson_state: Mapping[str, Any]) -> bool:
    return bool(
        _extract_lookup_query(learner_text, lesson_state)
        or (
            learner_text
            and _JAPANESE_RUN.search(learner_text)
            and not lesson_state.get("open_exercise")
        )
    )


def _answer_attempt_is_grounded(
    learner_text: str | None, candidate: Any, lesson_state: Mapping[str, Any]
) -> bool:
    exercise = lesson_state.get("open_exercise")
    if not learner_text or not isinstance(candidate, str) or not isinstance(exercise, Mapping):
        return False
    answer = candidate.strip()
    if not answer or _extract_lookup_query(learner_text, lesson_state):
        return False
    if not re.search(rf"(?<!\w){re.escape(answer)}(?!\w)", learner_text, re.IGNORECASE):
        return False
    answer_mode = exercise.get("answer_mode", "text")
    if answer_mode == "choice":
        choices = [str(item).strip().casefold() for item in exercise.get("choices", [])]
        if answer.casefold() in choices:
            return True
        return answer.isdigit() and 1 <= int(answer) <= len(choices)
    if answer_mode == "kana_transcription":
        if answer.casefold() in {"да", "ага", "угу", "ок", "okay", "yes", "нет", "no"}:
            return False
        return bool(
            re.fullmatch(r"[a-z]{2,8}", answer, re.IGNORECASE)
            or _JAPANESE_RUN.fullmatch(answer)
            or re.fullmatch(r"[а-яё]{1,8}", answer, re.IGNORECASE)
        )
    return len(answer) <= 40


def _next_exercise_is_authorized(
    learner_text: str | None, lesson_state: Mapping[str, Any], mode: str
) -> bool:
    if mode == "lesson":
        return True
    if lesson_state.get("selected_topic_this_turn") and isinstance(
        lesson_state.get("selected_topic"), Mapping
    ):
        return True
    if learner_text and _START_TOPIC.search(learner_text):
        return True
    return _affirmative_start(learner_text, str(lesson_state.get("previous_teacher_reply", "")))


def _affirmative_start(learner_text: str | None, previous_teacher: str) -> bool:
    affirmative = bool(
        learner_text
        and (
            _AFFIRM_ONLY.fullmatch(learner_text.strip())
            or re.match(
                r"^(?:да|ага|угу|ок|окей)[.!?,]\s*(?:а\s+)?",
                learner_text.strip(),
                re.IGNORECASE,
            )
            or re.match(
                r"^(?:ну[, ]*)?(?:(?:да|ага)[, ]*)?(?:давай\s+(?:попробую|попробуем|начн[её]м)|"
                r"(?:хочу|готов(?:а)?|могу)\s+(?:попробовать|начать)|попробую|попробовать)\b",
                learner_text.strip(),
                re.IGNORECASE,
            )
            or (
                re.search(r"\bдавай\s+(?:попробуем|начн[её]м)\b", learner_text, re.I)
                and not re.search(r"\bне\s+давай\b", learner_text, re.I)
            )
        )
    )
    if learner_text and affirmative and _CONTENT_QUESTION.search(previous_teacher):
        return False
    learning_item = re.search(
        r"упражнен\w*|задан\w*|урок\w*|заняти\w*|тем[аыу]|"
        r"звук\w*|знак\w*|(?:следующ\w*|друг\w*|перв\w*|нов\w*)\s+"
        r"(?:слов\w*|цвет\w*|звук\w*|знак\w*)",
        previous_teacher,
        re.IGNORECASE,
    )
    yes_no_offer = re.search(
        r"\b(?:хочешь|готов\w*|можешь)[,:—-]?\s*(?:ли\s+)?"
        r"(?:попробовать|попробуем|перейти|начать|продолжить|открыть|взять|узнать)\b",
        previous_teacher,
        re.IGNORECASE,
    )
    ready_for_first = re.search(
        r"(?:готов\w*|хочешь|можешь)\s+(?:попробовать|начать)\s+"
        r"(?:(?:произнести|прочитать|написать|назвать)\s+)?(?:перв\w*\s+)?"
        r"(?:упражнен\w*|задан\w*|урок\w*|звук\w*)",
        previous_teacher,
        re.IGNORECASE,
    )
    explicit_offer = re.search(
        r"\bдавай\s+(?:попробуем|начн[её]м|перейд[её]м)|"
        r"\bдавай\b.{0,60}\bпопробуем\b|"
        r"\bесли\s+(?:ты\s+)?готов\w*",
        previous_teacher,
        re.IGNORECASE,
    )
    return bool(
        affirmative
        and not re.search(r"\bили\b", previous_teacher, re.IGNORECASE)
        and not _UNSUPPORTED_AUDIO.search(previous_teacher)
        and (yes_no_offer or ready_for_first or explicit_offer)
        and learning_item
    )


def _explicit_save_note(learner_text: str | None) -> bool:
    return bool(
        learner_text
        and re.search(
            r"\b(?:запомни|сохрани|запиши\s+в\s+заметки|сделай\s+заметку|помни,?\s+что)\b",
            learner_text,
            re.IGNORECASE,
        )
    )


def _has_correct_answer(lesson_state: Mapping[str, Any]) -> bool:
    progress_facts = lesson_state.get("progress_facts", [])
    romanized = lesson_state.get("romanized_input")
    lookup_query = lesson_state.get("retrieved_word_query")
    lookup = _latest_word_fact(lesson_state)
    return bool(
        (
            isinstance(romanized, str)
            and isinstance(lookup_query, str)
            and romanized.casefold() == lookup_query.casefold()
            and lookup
            and lookup.get("found")
        )
        or (
            lesson_state.get("answer_checked_this_turn")
            and progress_facts
            and isinstance(progress_facts[-1], Mapping)
            and progress_facts[-1].get("outcome") == "correct"
        )
    )


def _sentence_is_unsafe(sentence: str, lesson_state: Mapping[str, Any]) -> bool:
    return bool(
        _INTERNAL_TERMS.search(sentence)
        or _MASTERY_CLAIM.search(sentence)
        or (_CORRECTNESS_CLAIM.search(sentence) and not _has_correct_answer(lesson_state))
        or (
            _UNSOURCED_EXERCISE.search(sentence)
            and not lesson_state.get("open_exercise")
            and not re.search(r"[?？]", sentence)
        )
        or (
            _UNAUTHORIZED_NEW_ITEM.search(sentence)
            and not lesson_state.get("opened_exercise_this_turn")
        )
        or _visual_claim_is_unsupported(sentence, lesson_state.get("visual_facts"))
        or _UNSUPPORTED_AUDIO.search(sentence)
        or _is_repeated_greeting(sentence, lesson_state)
        or _exercise_mode_mismatch(sentence, lesson_state)
        or (
            _UNSUPPORTED_WORD_CONTEXT.search(sentence)
            and _latest_word_fact(lesson_state)
            and not lesson_state.get("open_exercise")
        )
        or _word_claim_mismatch(sentence, lesson_state)
        or (
            _is_repeated_sentence(
                sentence,
                lesson_state.get("recent_teacher_replies")
                or [str(lesson_state.get("previous_teacher_reply", ""))],
            )
            and not (
                lesson_state.get("romaji_reassurance")
                and re.search(r"латиниц|ромадзи", sentence, re.IGNORECASE)
            )
        )
    )


def _postcheck_issues(text: str, lesson_state: Mapping[str, Any]) -> list[str]:
    plain = re.sub(r"\[\[ja\]\](.*?)\[\[/ja\]\]", r"\1", text, flags=re.DOTALL)
    sentences = re.split(r"(?<=[.!?。！？])\s+|\n+", plain.strip())
    issues = [
        sentence.strip()
        for sentence in sentences
        if sentence.strip() and _sentence_is_unsafe(sentence, lesson_state)
    ]
    if lesson_state.get("initial_turn") and not _topic_options_present(
        plain, lesson_state.get("available_topics", [])
    ):
        issues.append(
            "В первом сообщении покажи все доступные темы точными названиями и в исходном "
            "порядке, пронумеруй их и спроси, какую выбрать. Не открывай упражнение."
        )
    if lesson_state.get("affirm_without_question") and not re.search(r"[?？]", plain):
        issues.append(
            "Уточни значение «да» вопросом; не угадывай ответ и не начинай приветствие заново."
        )
    questions = " ".join(
        sentence
        for sentence in re.split(r"(?<=[.!?。！？])\s+|\n+", plain)
        if re.search(r"[?？]", sentence)
    )
    if lesson_state.get("affirm_without_question") and re.search(
        r"\bили\b", questions, re.IGNORECASE
    ):
        issues.append(
            "Не предлагай несколько вариантов через «или». Задай один короткий вопрос с "
            "ответом «да» или «нет», чтобы следующее согласие было однозначным."
        )
    selection_error = lesson_state.get("topic_selection_error")
    if isinstance(selection_error, Mapping) and not re.search(
        r"доступн|только\s+одн|номер|тем[аыу]\s+1|названи[ея]\s+тем",
        plain,
        re.IGNORECASE,
    ):
        issues.append(
            "Объясни, что выбранного номера нет среди доступных тем, и назови доступные варианты."
        )
    if lesson_state.get("selected_topic_this_turn") and not lesson_state.get(
        "opened_exercise_this_turn"
    ):
        issues.append(
            "Ученик выбрал тему. Вызови next_exercise и представь возвращённое упражнение, "
            "не спрашивай ученика назвать слово самостоятельно."
        )
    if lesson_state.get("affirmed_start_this_turn") and not lesson_state.get(
        "exercise_open_attempted_this_turn"
    ):
        issues.append(
            "Ученик согласился начать. Ответь на его дополнительный вопрос и открой "
            "упражнение через next_exercise."
        )
    if lesson_state.get("exercise_open_unavailable_this_turn") and not re.search(
        r"пока\s+нет|пока\s+следующ\w*\s+упражнен\w*\s+нет|сейчас\s+нет|"
        r"недоступн|не\s+нашлось|не\s+осталось|нет\s+следующ|больше\s+нет|"
        r"(?:упражнен\w*|задан\w*)\s+(?:закончились|завершились|исчерпаны)|"
        r"закончились\s+(?:доступн\w*\s+)?(?:упражнен\w*|задан\w*)|"
        r"на\s+сегодня\s+(?:все\s+)?(?:доступн\w*\s+)?(?:упражнен\w*|задан\w*)\s+закончились",
        plain,
        re.IGNORECASE,
    ):
        issues.append(
            "Объясни, что следующего упражнения сейчас нет; не придумывай задание и "
            "предложи повторить текущий материал или выбрать другую доступную тему."
        )
    if lesson_state.get("opened_exercise_this_turn") and not _exercise_prompt_present(
        plain, lesson_state.get("open_exercise", {})
    ):
        exercise = lesson_state.get("open_exercise", {})
        issues.append(
            "Представь открытое упражнение по его prompt и response_instructions: "
            + str(exercise.get("prompt", ""))
            + "; "
            + str(exercise.get("response_instructions", ""))
        )
    if lesson_state.get("romanized_input"):
        if lesson_state.get("romaji_reassurance"):
            missing_confirmation = not re.search(r"латиниц|ромадзи", plain, re.IGNORECASE)
        else:
            lookup = _latest_word_fact(lesson_state)
            expected = (
                (lookup.get("japanese") or lookup.get("preferred_reading")) if lookup else None
            )
            romanized = str(lesson_state["romanized_input"])
            missing_confirmation = bool(
                expected
                and (
                    str(expected) not in plain
                    or romanized.casefold() not in plain.casefold()
                    or not re.search(r"латиниц|ромадзи", plain, re.IGNORECASE)
                )
            )
        if missing_confirmation:
            issues.append(
                "Подтверди ромадзи-ответ, укажи проверенную кану и разреши пока отвечать латиницей."
            )
    lookup = _latest_lookup_fact(lesson_state)
    if lesson_state.get("lookup_word_this_turn") and lookup and lookup.get("found"):
        expected = lookup.get("japanese") or lookup.get("preferred_reading")
        if expected and str(expected) not in plain:
            issues.append(
                "Ответь на вопрос с использованием проверенного японского чтения "
                + str(expected)
                + "; оберни его в [[ja]]...[[/ja]]."
            )
    return issues


def _topic_options_present(text: str, topics: Any) -> bool:
    if not isinstance(topics, Sequence) or isinstance(topics, (str, bytes)) or not topics:
        return True
    for index, topic in enumerate(topics, start=1):
        if not isinstance(topic, Mapping):
            return False
        title = str(topic.get("title", topic.get("title_ru", ""))).strip()
        if not title:
            return False
        pattern = rf"(?m)(?:^|\s){index}[.)]\s*[\*_\"«]*{re.escape(title)}"
        if not re.search(pattern, text, re.IGNORECASE):
            return False
    return True


def _topic_selection_from_text(
    learner_text: str, previous_teacher: str, topics: Any
) -> Mapping[str, Any] | None:
    if not isinstance(topics, Sequence) or isinstance(topics, (str, bytes)) or not topics:
        return None
    has_single_topic_confirmation = len(topics) == 1 and bool(
        re.search(r"\b(?:только\s+)?одна\s+тем\w*\b", previous_teacher, re.IGNORECASE)
    )
    if not _topic_options_present(previous_teacher, topics) and not has_single_topic_confirmation:
        return None
    normalized = learner_text.casefold()
    explicit_selection = bool(
        re.search(
            r"\b(?:хочу|выбираю|выбрать|беру|давай|начн[её]м|интересует)\b",
            normalized,
        )
    )
    ordinal = re.search(r"\b(перв\w*|втор\w*|трет\w*)\b", normalized)
    if ordinal:
        short_ordinal_reply = len(re.findall(r"[а-яё]{2,}", normalized)) <= 3 and all(
            token in {"да", "ага", "угу", "ок", "окей", "хорошо", "ладно"}
            or token.startswith(("перв", "втор", "трет"))
            for token in re.findall(r"[а-яё]{2,}", normalized)
        )
        if "?" in learner_text or "？" in learner_text:
            if not explicit_selection and not short_ordinal_reply:
                return None
        if (
            not re.search(r"\bтем\w*\b", normalized)
            and not explicit_selection
            and not short_ordinal_reply
        ):
            return None
        index = {"перв": 0, "втор": 1, "трет": 2}[ordinal.group(1)[:4]]
        if index < len(topics) and isinstance(topics[index], Mapping):
            return topics[index]
        return None
    if "?" in learner_text or "？" in learner_text:
        return None
    if not explicit_selection and len(re.findall(r"[а-яё]{2,}", normalized)) > 2:
        return None
    stop_words = {"первые", "первый", "тема", "тему", "части", "фокус", "предложения"}
    matches: list[Mapping[str, Any]] = []
    for topic in topics:
        if not isinstance(topic, Mapping):
            continue
        title = str(topic.get("title", topic.get("title_ru", ""))).casefold()
        tokens = [token for token in re.findall(r"[а-яё]{4,}", title) if token not in stop_words]
        if any(token[:5] in normalized for token in tokens):
            matches.append(topic)
    return matches[0] if len(matches) == 1 else None


def _canonicalize_topic_menu(text: str, topics: Any) -> str:
    """Keep the LLM's greeting, but render code-owned topic options in their canonical order."""
    if not isinstance(topics, Sequence) or isinstance(topics, (str, bytes)) or not topics:
        return text
    title_positions = [
        text.casefold().find(str(topic.get("title", topic.get("title_ru", ""))).casefold())
        for topic in topics
        if isinstance(topic, Mapping) and topic.get("title", topic.get("title_ru"))
    ]
    present_positions = [position for position in title_positions if position >= 0]
    if present_positions:
        first_title = min(present_positions)
        boundaries = [text.rfind(mark, 0, first_title) for mark in (".", "!", "?", "\n")]
        boundary = max(boundaries)
        prefix = text[: boundary + 1] if boundary >= 0 else ""
        prefix = re.sub(
            r"\s*(?:выбери(?:те)?\s+тему|темы\s+на\s+выбор)\s*:?\s*$",
            "",
            prefix,
            flags=re.IGNORECASE,
        )
    else:
        prefix = text.strip()
    options = "\n".join(
        f"{index}. {topic.get('title', topic.get('title_ru', ''))}"
        for index, topic in enumerate(topics, start=1)
        if isinstance(topic, Mapping) and topic.get("title", topic.get("title_ru"))
    )
    menu = f"Темы на выбор:\n{options}\nКакую тему хочешь выбрать?"
    return f"{prefix.strip()}\n{menu}".strip()


def _exercise_prompt_present(text: str, exercise: Any) -> bool:
    if not isinstance(exercise, Mapping):
        return False
    prompt = str(exercise.get("prompt", "")).casefold()
    answer_mode = exercise.get("answer_mode")
    plain = text.casefold()
    if answer_mode == "choice":
        return bool(re.search(r"выбери|вариант|звук|звучан|цифр", plain))
    tokens = [
        token
        for token in re.findall(r"[а-яё]{3,}", prompt)
        if token
        not in {"запиши", "напиши", "попробуй", "по", "японски", "выбери", "приблизительное"}
    ]
    japanese_prompt = _JAPANESE_RUN.findall(prompt)
    content_mentioned = any(token[:4] in plain for token in tokens) or any(
        fragment in text for fragment in japanese_prompt
    )
    if answer_mode == "kana_transcription":
        return content_mentioned and bool(
            re.search(r"запиши|напиши|ответь|введи|по-японски|латиниц|ромадзи", plain)
        )
    return content_mentioned


def _japanese_strings(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(_JAPANESE_RUN.findall(value))
    if isinstance(value, Mapping):
        return set().union(*(_japanese_strings(item) for item in value.values()))
    if isinstance(value, (list, tuple, set)):
        return set().union(*(_japanese_strings(item) for item in value))
    return set()


def _latest_lookup_fact(lesson_state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    current = lesson_state.get("retrieved_word_lookup")
    if isinstance(current, Mapping):
        return current
    facts = lesson_state.get("trusted_tool_facts", [])
    for item in reversed(facts):
        if isinstance(item, Mapping) and item.get("tool") == "lookup_word":
            result = item.get("result")
            if isinstance(result, Mapping):
                return result
    return None


def _latest_word_fact(lesson_state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    facts = lesson_state.get("trusted_tool_facts", [])
    for item in reversed(facts):
        if not isinstance(item, Mapping):
            continue
        result = item.get("result")
        if not isinstance(result, Mapping):
            continue
        if item.get("tool") == "lookup_word":
            return result
        if item.get("tool") == "check_answer":
            if result.get("outcome") == "correct":
                return {
                    "found": True,
                    "japanese": result.get("correct_answer"),
                    "preferred_reading": result.get("correct_answer"),
                    "meaning_ru": result.get("meaning_ru"),
                    "source": "checked_exercise_answer",
                }
            return None
    current_lookup = lesson_state.get("retrieved_word_lookup")
    return current_lookup if isinstance(current_lookup, Mapping) else None


def _visual_claim_is_unsupported(sentence: str, visual_facts: Any) -> bool:
    if not _UNSUPPORTED_VISUAL.search(sentence):
        return False
    if not visual_facts:
        return True
    evidence = json.dumps(visual_facts, ensure_ascii=False, default=str).casefold()
    details = _VISUAL_DETAIL.findall(sentence.casefold())
    return not details or any(detail[:3] not in evidence for detail in details)


def _word_claim_mismatch(sentence: str, lesson_state: Mapping[str, Any]) -> bool:
    if not _JAPANESE_RUN.search(sentence):
        return False
    lookup = _latest_word_fact(lesson_state)
    if not lookup or not lookup.get("found"):
        return False
    if lookup.get("meaning_ru"):
        meaning = str(lookup["meaning_ru"]).casefold()
        allowed = {
            color
            for colors in _COLOR_WORDS.values()
            for color in colors
            if re.search(rf"\b{re.escape(color)}\b", meaning)
        }
    else:
        allowed = _COLOR_WORDS.get(str(lookup.get("dictionary_query", "")).casefold(), set())
    if not allowed:
        return False
    mentioned_colors = {
        color
        for color in (
            "красный",
            "красная",
            "красное",
            "синий",
            "голубой",
            "зелёный",
            "зеленый",
            "белый",
            "чёрный",
            "черный",
        )
        if re.search(rf"\b{re.escape(color)}\b", sentence, re.IGNORECASE)
    }
    return bool(mentioned_colors - allowed)


def _exercise_mode_mismatch(sentence: str, lesson_state: Mapping[str, Any]) -> bool:
    exercise = lesson_state.get("open_exercise")
    return bool(
        isinstance(exercise, Mapping)
        and exercise.get("answer_mode") == "choice"
        and _WRITING_DIRECTIVE.search(sentence)
    )


def _is_repeated_sentence(sentence: str, previous_replies: str | Sequence[str]) -> bool:
    if not previous_replies:
        return False

    def normalize(value: str) -> str:
        return re.sub(r"\W+", " ", value.casefold()).strip()

    current = normalize(sentence)
    if len(current) < 12:
        return False
    previous_texts = [previous_replies] if isinstance(previous_replies, str) else previous_replies
    previous_sentences = [
        part for reply in previous_texts for part in re.split(r"(?<=[.!?。！？])\s+|\n+", reply)
    ]
    for previous in previous_sentences:
        normalized_previous = normalize(previous)
        if len(normalized_previous) < 12:
            continue
        if len(current) < 28 or len(normalized_previous) < 28:
            if current == normalized_previous:
                return True
        elif SequenceMatcher(None, current, normalized_previous).ratio() >= 0.96:
            return True
    return False


def _is_repeated_greeting(sentence: str, lesson_state: Mapping[str, Any]) -> bool:
    if not _GREETING_WORDS.search(sentence):
        return False
    previous_replies = lesson_state.get("recent_teacher_replies", [])
    return any(
        _GREETING_WORDS.search(previous)
        for previous in previous_replies
        if isinstance(previous, str)
    )
