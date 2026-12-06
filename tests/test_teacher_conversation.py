from __future__ import annotations

import json

from japanese_sensei.teacher.conversation import (
    ChatCompletion,
    ConversationEngine,
    OllamaConversationClient,
    ToolCall,
)


class FakeValidator:
    def validate(self, text: str, **_kwargs):
        return type("Result", (), {"accepted": text in {"あか", "あお", "ねこ"}})()


class FakeClient:
    def __init__(self, completions):
        self.completions = list(completions)
        self.calls = []

    def chat(self, model, messages, tools, *, temperature=0.7):
        self.calls.append(
            {
                "model": model,
                "messages": messages,
                "tools": tools,
                "temperature": temperature,
            }
        )
        return self.completions.pop(0)


def test_model_uses_tool_then_answers_in_ordinary_text_and_japanese_is_gated():
    client = FakeClient(
        [
            ChatCompletion(
                "",
                (ToolCall("lookup_word", {"ru_or_ja": "red"}, "call-1"),),
                {"wall_time_ms": 10},
            ),
            ChatCompletion("Красный — [[ja]]あか[[/ja]] (aka).", metrics={"wall_time_ms": 12}),
        ]
    )
    looked_up = []
    engine = ConversationEngine(
        client,
        model="qwen3.5:9b",
        tool_handlers={
            "lookup_word": lambda **kwargs: looked_up.append(kwargs) or {"reading": "あか"}
        },
        validator=FakeValidator(),
    )

    result = engine.reply(
        "Как будет красный?",
        persona_prompt="Спокойный сэнсэй",
        lesson_state={"topic": "цвета", "progress_facts": []},
        director_advice="Можно связать ответ с текущей темой.",
    )

    assert looked_up == [{"ru_or_ja": "red"}]
    assert result.text == "Красный — あか (aka)."
    assert result.sources == ("tool:lookup_word", "llm")
    assert result.tool_calls == 1
    assert "tool_name" in client.calls[1]["messages"][-1]
    system = client.calls[0]["messages"][0]["content"]
    assert "Совет Режиссёра" in system
    assert "Спокойный сэнсэй" in system


def test_invalid_japanese_gets_one_regeneration_then_only_bad_phrase_is_removed():
    client = FakeClient(
        [
            ChatCompletion("Это [[ja]]ねこ[[/ja]] и [[ja]]でたらめ[[/ja]]."),
            ChatCompletion("Это [[ja]]でたらめ[[/ja]] и проверенное [[ja]]あか[[/ja]]."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    result = engine.reply(
        "Покажи пример",
        persona_prompt="character",
        lesson_state={},
    )

    assert result.regenerations == 1
    assert result.removed_phrases == ("でたらめ",)
    assert "でたらめ" not in result.text
    assert "あか" in result.text
    assert "ねこ" not in result.text


def test_unmarked_valid_japanese_is_marked_and_internal_or_unsupported_claims_removed():
    client = FakeClient(
        [
            ChatCompletion(
                "Правильно: あお. Ты уже освоил всю азбуку. "
                "Внутренний payload подтверждён. Продолжим с цветами."
            )
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    result = engine.reply("ao", persona_prompt="character", lesson_state={})

    assert result.text == "Правильно: あお. Продолжим с цветами."
    assert "payload" not in result.text
    assert "освоил" not in result.text


def test_history_is_bounded_and_older_turns_are_summarized():
    client = FakeClient([ChatCompletion("Понял.")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
        max_history_messages=2,
    )
    engine.history = [
        {"role": "user", "content": "Старый вопрос"},
        {"role": "assistant", "content": "Старый ответ"},
        {"role": "user", "content": "Недавний вопрос"},
    ]

    engine.reply("Новый вопрос", persona_prompt="character", lesson_state={})

    system = client.calls[0]["messages"][0]["content"]
    assert "Старый вопрос" in system
    assert [item["content"] for item in client.calls[0]["messages"][1:]] == [
        "Недавний вопрос",
        "Новый вопрос",
    ]


def test_ollama_stream_client_collects_tool_calls(monkeypatch):
    events = [
        {"message": {"content": ""}},
        {
            "message": {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "function": {
                            "index": 0,
                            "name": "lookup_word",
                            "arguments": {"ru_or_ja": "red"},
                        },
                    }
                ]
            },
            "done": True,
            "total_duration": 123,
        },
    ]

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def __iter__(self):
            return iter(json.dumps(item).encode() + b"\n" for item in events)

    monkeypatch.setattr(
        "japanese_sensei.teacher.conversation.urlopen", lambda *_a, **_k: Response()
    )
    result = OllamaConversationClient().chat("test-model", [], [], temperature=0.2)

    assert result.content == ""
    assert result.tool_calls == (ToolCall("lookup_word", {"ru_or_ja": "red"}, "call-1"),)
    assert result.metrics["total_duration"] == 123
