from __future__ import annotations

import json

from japanese_sensei.teacher.conversation import (
    ChatCompletion,
    ConversationEngine,
    OllamaConversationClient,
    ToolCall,
    _affirmative_start,
    _available_tools,
    _exercise_prompt_present,
    _has_correct_answer,
    _is_repeated_sentence,
    _latest_word_fact,
    _looks_like_answer_input,
    _next_exercise_is_authorized,
    _postcheck_issues,
    _sentence_is_unsafe,
    _topic_selection_from_text,
)


class FakeValidator:
    def validate(self, text: str, **_kwargs):
        return type(
            "Result",
            (),
            {"accepted": text in {"あ", "い", "あか", "あお", "ねこ", "でたらめ", "はい"}},
        )()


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
    client = FakeClient([ChatCompletion("Красный — [[ja]]あか[[/ja]] (aka).")])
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

    assert looked_up == [{"ru_or_ja": "красный"}]
    assert result.text == "Красный — あか (aka)."
    assert result.sources == ("tool", "llm", "gated_ja")
    assert result.tool_names == ("lookup_word",)
    assert result.tool_calls == 1
    assert "lookup_word" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}
    assert any(
        message.get("role") == "tool"
        and message.get("tool_name") == "lookup_word"
        and "あか" in message.get("content", "")
        for message in client.calls[0]["messages"]
    )
    system = client.calls[0]["messages"][0]["content"]
    assert "Совет Режиссёра" in system
    assert "Спокойный сэнсэй" in system
    assert "retrieved_word_lookup" in system
    assert "teacher_reference" in system
    assert "нумерованным списком строго из available_topics" in system


def test_unknown_double_bracket_tags_are_removed_without_losing_romaji():
    client = FakeClient(
        [ChatCompletion("Слово звучит как [[ao]], а проверенная запись — [[ja]]あお[[/ja]].")]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
        known_terms={"あお"},
    )

    result = engine.reply("Как звучит это слово?", persona_prompt="character", lesson_state={})

    assert result.text == "Слово звучит как ao, а проверенная запись — あお."
    assert "[[" not in result.text


def test_safe_first_pass_sentences_survive_a_failed_safety_retry():
    client = FakeClient(
        [
            ChatCompletion(
                "Пока можно отвечать латиницей. "
                "Давай попробуем следующее слово: запиши по-японски красный цвет."
            ),
            ChatCompletion("Ты уже освоил всю азбуку."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    result = engine.reply(
        "Он звучит как ao, я не могу писать на хирагане",
        persona_prompt="character",
        lesson_state={},
    )

    assert result.regenerations == 1
    assert result.text == "Пока можно отвечать латиницей."
    assert result.removed_sentences == (
        "Давай попробуем следующее слово: запиши по-японски красный цвет.",
    )


def test_word_lookup_answer_must_include_the_verified_japanese_reading():
    client = FakeClient(
        [
            ChatCompletion("Красный по-японски читается aka."),
            ChatCompletion("Красный по-японски — [[ja]]あか[[/ja]] (aka)."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "lookup_word": lambda **_kwargs: {
                "ok": True,
                "found": True,
                "preferred_reading": "あか",
                "dictionary_query": "red",
            }
        },
        validator=FakeValidator(),
    )

    result = engine.reply("Как будет красный?", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.text == "Красный по-японски — あか (aka)."
    assert result.japanese_fragments == ("あか",)


def test_mixed_script_japanese_token_is_removed_without_losing_the_russian_reply():
    client = FakeClient(
        [
            ChatCompletion("Это слово: [[ja]]あо[[/ja]]. Продолжим."),
            ChatCompletion("Это слово: [[ja]]あо[[/ja]]. Продолжим."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    result = engine.reply("Продолжим.", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.removed_phrases == ("あо",)
    assert "Продолжим" in result.text
    assert "あо" not in result.text
    assert result.japanese_fragments == ()


def test_keyboard_constraint_persists_and_affirmative_does_not_repeat_an_alternative():
    client = FakeClient(
        [
            ChatCompletion("Можно продолжить латиницей или перейти к хирагане?"),
            ChatCompletion("Хорошо. Хочешь продолжить упражнение?"),
        ]
    )
    engine = ConversationEngine(
        client, model="test-model", tool_handlers={}, validator=FakeValidator()
    )

    engine.reply("Я не могу писать на хирагане", persona_prompt="character", lesson_state={})
    result = engine.reply("да", persona_prompt="character", lesson_state={})

    system = client.calls[1]["messages"][0]["content"]
    assert "не предлагай хирагану как вариант" in system.casefold()
    assert '"affirm_without_question": true' in system
    assert "Хочешь продолжить упражнение?" in result.text


def test_unlisted_translation_suggestion_is_allowed_only_after_lookup_misses_and_passes_gate():
    client = FakeClient(
        [ChatCompletion("Возможно, «да» по-японски — [[ja]]はい[[/ja]], но перевод стоит сверить.")]
    )
    validated = []

    class RecordingValidator(FakeValidator):
        def validate(self, text: str, **kwargs):
            validated.append((text, kwargs))
            return super().validate(text, **kwargs)

    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"lookup_word": lambda **_kwargs: {"ok": True, "found": False}},
        validator=RecordingValidator(),
    )

    result = engine.reply("Как будет да?", persona_prompt="character", lesson_state={})

    assert result.text == "Возможно, «да» по-японски — はい, но перевод стоит сверить."
    assert result.japanese_fragments == ("はい",)
    assert result.sources == ("tool", "llm", "gated_ja")
    assert validated == [("はい", {"known_terms": set(), "max_new_terms": 1})]


def test_retry_can_execute_any_authorized_tool_through_the_shared_dispatcher():
    client = FakeClient(
        [
            ChatCompletion("Объяснение: [[ja]]でたらめ[[/ja]]."),
            ChatCompletion("", (ToolCall("grammar_card", {"id": "noun-copula-desu"}),)),
            ChatCompletion("Это правило связывает существительное с вежливой формой."),
        ]
    )
    calls = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "grammar_card": lambda **kwargs: (
                calls.append(kwargs)
                or {"ok": True, "id": "noun-copula-desu", "explanation": "Проверенное правило."}
            )
        },
        validator=FakeValidator(),
    )

    result = engine.reply("Объясни грамматику.", persona_prompt="character", lesson_state={})

    assert calls == [{"id": "noun-copula-desu"}]
    assert result.tool_names == ("grammar_card",)
    assert result.regenerations == 1
    assert "вежливой формой" in result.text


def test_dictionary_lookup_does_not_authorize_claim_that_learner_answered_correctly():
    assert not _has_correct_answer(
        {
            "romanized_input": "ao",
            "retrieved_word_lookup": {"ok": True, "found": True, "preferred_reading": "あか"},
            "progress_facts": [],
        }
    )
    assert _has_correct_answer(
        {"progress_facts": [{"outcome": "correct"}], "answer_checked_this_turn": True}
    )


def test_auto_lookup_result_prevents_duplicate_model_lookup_call():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("lookup_word", {"query": "red"}),)),
            ChatCompletion("Красный по-японски — [[ja]]あか[[/ja]] (aka)."),
        ]
    )
    calls = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "lookup_word": lambda **kwargs: (
                calls.append(kwargs)
                or {"found": True, "preferred_reading": "あか", "dictionary_query": "red"}
            )
        },
        validator=FakeValidator(),
    )

    result = engine.reply("Как будет красный?", persona_prompt="character", lesson_state={})

    assert calls == [{"ru_or_ja": "красный"}]
    assert result.text == "Красный по-японски — あか (aka)."
    assert "недоступен" in result.tool_results[-1]["error"]


def test_romaji_input_is_confirmed_and_allowed_until_kana_is_learned():
    client = FakeClient(
        [
            ChatCompletion(
                "Ты верно написал ao: [[ja]]あお[[/ja]] читается «ао». "
                "Пока можешь отвечать латиницей — это нормально."
            )
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "lookup_word": lambda **_kwargs: {
                "ok": True,
                "found": True,
                "japanese": "あお",
                "meaning_ru": "синий",
                "source": "verified_course_content",
            }
        },
        validator=FakeValidator(),
    )

    result = engine.reply("ao", persona_prompt="character", lesson_state={})

    assert result.text == (
        "Ты верно написал ao: あお читается «ао». Пока можешь отвечать латиницей — это нормально."
    )
    assert result.japanese_fragments == ("あお",)


def test_no_keyboard_complaint_gets_reassurance_without_repeating_the_whole_answer():
    client = FakeClient(
        [ChatCompletion("Да, пока можно отвечать латиницей. Хирагану разберём позже.")]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    engine.fact_history.append(
        {
            "tool": "check_answer",
            "result": {
                "outcome": "correct",
                "submitted_answer": "ao",
                "correct_answer": "あお",
            },
        }
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": "Ты прав: ao — ромадзи для あお. Пока можешь отвечать латиницей.",
        }
    )

    result = engine.reply(
        "Он звучит как ao, я не могу писать на хирагане",
        persona_prompt="character",
        lesson_state={},
    )

    assert result.text == "Да, пока можно отвечать латиницей. Хирагану разберём позже."


def test_previous_lookup_does_not_force_repeating_japanese_on_keyboard_complaint():
    client = FakeClient([ChatCompletion("Пока можно отвечать латиницей — это нормально.")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    engine.fact_history.append(
        {
            "tool": "lookup_word",
            "query": "ao",
            "result": {
                "ok": True,
                "found": True,
                "preferred_reading": "あお",
                "meaning_ru": "синий",
            },
        }
    )

    result = engine.reply(
        "Он звучит как ao, я не могу писать на хирагане",
        persona_prompt="character",
        lesson_state={},
    )

    assert result.text == "Пока можно отвечать латиницей — это нормально."


def test_verified_bank_term_can_pass_gate_without_a_current_tool_call():
    client = FakeClient([ChatCompletion("Это знак [[ja]]あ[[/ja]].")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
        known_terms={"あ"},
    )

    result = engine.reply("Что означает этот знак?", persona_prompt="character", lesson_state={})

    assert result.text == "Это знак あ."
    assert result.japanese_fragments == ("あ",)


def test_correctly_answered_exercise_does_not_offer_check_answer_again_on_keyboard_complaint():
    tools = _available_tools(
        "Он звучит как ao, я не могу писать на хирагане",
        {
            "open_exercise": {"id": "vocab:ao:ex:reverse", "answer_mode": "kana_transcription"},
            "progress_facts": [{"exercise_id": "vocab:ao:ex:reverse", "outcome": "correct"}],
        },
        "conversation",
    )

    assert "check_answer" not in {item["function"]["name"] for item in tools}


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
        tool_handlers={
            "lookup_word": lambda **_kwargs: {
                "ok": True,
                "found": True,
                "reading": "ねこ",
                "related": "あか",
            }
        },
        validator=FakeValidator(),
    )
    result = engine.reply(
        "Как будет кот?",
        persona_prompt="character",
        lesson_state={},
    )

    assert result.regenerations == 1
    assert result.removed_phrases == ("でたらめ",)
    assert "でたらめ" not in result.text
    assert "あか" in result.text


def test_mixed_japanese_and_latin_script_is_rejected_as_one_fragment():
    client = FakeClient(
        [
            ChatCompletion("Проверенная запись: [[ja]]あо[[/ja]]."),
            ChatCompletion("Проверенная запись: [[ja]]あお[[/ja]]."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
        known_terms={"あお"},
    )

    result = engine.reply("Как будет синий?", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.text == "Проверенная запись: あお."
    assert result.japanese_fragments == ("あお",)


def test_unmarked_valid_japanese_is_marked_and_internal_or_unsupported_claims_removed():
    client = FakeClient(
        [
            ChatCompletion(
                "Правильно: あお. Ты уже освоил всю азбуку. "
                "Внутренний payload подтверждён. Продолжим с цветами."
            ),
            ChatCompletion("Пока можно отвечать латиницей: ao — это чтение [[ja]]あお[[/ja]]."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"lookup_word": lambda **_kwargs: {"reading": "あお"}},
        validator=FakeValidator(),
    )

    result = engine.reply("ao", persona_prompt="character", lesson_state={})

    assert result.text == "Пока можно отвечать латиницей: ao — это чтение あお."
    assert result.japanese_fragments == ("あお",)
    assert "payload" not in result.text
    assert "освоил" not in result.text


def test_unsupported_visual_and_exercise_claims_are_rewritten_then_removed_sentencewise():
    client = FakeClient(
        [
            ChatCompletion("Этот знак похож на латинскую букву. Давай попробуем написать его."),
            ChatCompletion(
                "Этот знак похож на каплю. Давай попробуем написать его. "
                "Можем спокойно продолжить разговор."
            ),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    result = engine.reply("Что это за знак?", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.text == "Можем спокойно продолжить разговор."
    assert len(result.removed_sentences) == 2


def test_unsupported_kana_shape_and_stroke_descriptions_are_rejected_without_visual_facts():
    assert _sentence_is_unsafe("У каждого знака всего по две-три черты.", {})
    assert _sentence_is_unsafe("Этот знак записывается маленькой дугой.", {})
    assert _sentence_is_unsafe("Знак состоит из двух горизонтальных линий.", {})
    assert _sentence_is_unsafe("На экране показан знак え.", {})
    assert _sentence_is_unsafe("Хочешь попробовать нарисовать этот знак?", {})


def test_correctness_claim_requires_a_check_in_the_current_turn():
    stale_state = {"progress_facts": [{"outcome": "correct", "exercise_id": "old"}]}
    current_state = {**stale_state, "answer_checked_this_turn": True}

    assert _sentence_is_unsafe("Ты правильно ответил.", stale_state)
    assert _sentence_is_unsafe("Чтение «i» верно.", stale_state)
    assert _sentence_is_unsafe("Ты правильно определил звук.", stale_state)
    assert not _sentence_is_unsafe("Ты правильно ответил.", current_state)


def test_inflected_kana_writing_question_activates_grounded_writing_guidance():
    client = FakeClient([ChatCompletion("Это знак あ. В этом задании назови его звук.")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
        known_terms={"あ"},
    )

    engine.reply(
        "А как это пишется?",
        persona_prompt="character",
        lesson_state={
            "open_exercise": {
                "unit_id": "kana:a",
                "answer_mode": "text",
                "prompt": "Какой звук передаёт этот знак?",
                "prompt_ja": "あ",
            }
        },
    )

    system = client.calls[0]["messages"][0]["content"]
    assert "Ученик спрашивает, как записать текущий знак" in system
    assert "Не предлагай рисовать знак" in system


def test_visual_description_requires_matching_structured_evidence():
    sentence = "Этот знак записывается маленькой дугой."

    assert not _sentence_is_unsafe(sentence, {"visual_facts": ["дуга"]})
    assert _sentence_is_unsafe(sentence, {"visual_facts": ["две горизонтальные линии"]})


def test_latest_word_fact_uses_tool_chronology_not_lookup_precedence():
    state = {
        "trusted_tool_facts": [
            {
                "tool": "lookup_word",
                "query": "синий",
                "result": {
                    "ok": True,
                    "found": True,
                    "preferred_reading": "あお",
                    "meaning_ru": "синий",
                },
            },
            {
                "tool": "check_answer",
                "query": "и",
                "result": {
                    "ok": True,
                    "outcome": "correct",
                    "correct_answer": "い",
                    "meaning_ru": "звук и",
                },
            },
        ]
    }

    assert _latest_word_fact(state) == {
        "found": True,
        "japanese": "い",
        "preferred_reading": "い",
        "meaning_ru": "звук и",
        "source": "checked_exercise_answer",
    }


def test_affirmative_to_open_ended_romaji_question_requests_clarification():
    client = FakeClient([ChatCompletion("Ты подтверждаешь, что хочешь продолжить с этим словом?")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"lookup_word": lambda **_kwargs: {"ok": True, "found": True}},
        validator=FakeValidator(),
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": "Давай вернёмся к словам: как ты пишешь «синий» латиницей?",
        }
    )

    result = engine.reply("да", persona_prompt="character", lesson_state={})

    assert result.text == "Ты подтверждаешь, что хочешь продолжить с этим словом?"
    assert result.tool_names == ()
    assert "lookup_word" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}


def test_affirmative_with_discourse_preface_authorizes_explicit_exercise_offer():
    previous = "Давай сделаем первый маленький шаг и попробуем просто назвать звук «а»."
    learner_text = "Хорошо... давай попробуем. Но я очень боюсь всё испортить."

    assert _next_exercise_is_authorized(
        learner_text, {"previous_teacher_reply": previous}, "conversation"
    )


def test_persisted_topic_does_not_authorize_next_exercise_after_a_pronunciation_offer():
    state = {
        "selected_topic": {"id": "topic:visual-art"},
        "previous_teacher_reply": "Хочешь попробовать сказать это слово вслух для себя?",
    }

    assert not _next_exercise_is_authorized("да", state, "conversation")
    assert "next_exercise" not in {
        tool["function"]["name"] for tool in _available_tools("да", state, "conversation")
    }


def test_unsourced_exercise_cannot_be_introduced_by_saying_name_the_sound():
    assert not _sentence_is_unsafe("Первое слово: синий.", {})
    assert _sentence_is_unsafe("Давай попробуем просто назвать звук «а».", {})
    assert _sentence_is_unsafe("Хорошо, следующее слово — え.", {})
    assert _sentence_is_unsafe(
        "Давай попробуем следующее слово: как по-японски называется красный?",
        {"open_exercise": {"exercise_id": "vocab:ao:ex:reverse"}},
    )
    assert _sentence_is_unsafe(
        "Это второй звук.", {"open_exercise": {"exercise_id": "kana:a:ex:sound"}}
    )
    assert _sentence_is_unsafe(
        "Ты готов попробовать назвать третий звук по порядку?",
        {"open_exercise": {"exercise_id": "kana:i:ex:sound"}},
    )
    assert _sentence_is_unsafe(
        "Следующий звук после «а» — это «и».",
        {"open_exercise": {"exercise_id": "kana:a:ex:sound"}},
    )
    assert _sentence_is_unsafe(
        "Следующее слово — красный.",
        {"open_exercise": {"exercise_id": "vocab:ao:ex:reverse"}},
    )
    assert not _sentence_is_unsafe(
        "Хочешь перейти к следующему слову?",
        {"open_exercise": {"exercise_id": "vocab:ao:ex:reverse"}},
    )
    assert not _sentence_is_unsafe(
        "Следующее слово: красный.",
        {"opened_exercise_this_turn": True, "open_exercise": {"exercise_id": "vocab:aka"}},
    )


def test_keyboard_constraint_does_not_authorize_another_exercise():
    client = FakeClient([ChatCompletion("Латиница подходит, можешь писать ao.")])
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )

    engine.reply(
        "Он звучит как ao, я не могу писать на хирагане",
        persona_prompt="character",
        lesson_state={"open_exercise": {"exercise_id": "vocab:ao:ex:reverse"}},
    )

    system = client.calls[0]["messages"][0]["content"]
    assert "не означает согласия перейти к новому слову" in system
    assert "для этого нужно отдельное ясное согласие" in system
    assert _sentence_is_unsafe("Скажи мне вслух, как звучит ao.", {})
    assert _sentence_is_unsafe("Попробуй произнести его мягко и коротко.", {})


def test_ambiguous_affirmative_requires_a_yes_no_clarification():
    issues = _postcheck_issues(
        "Ты хочешь потренировать ao или перейти к следующему упражнению?",
        {"affirm_without_question": True},
    )

    assert any("ответом «да» или «нет»" in issue for issue in issues)

    reassurance_with_a_yes_no_question = _postcheck_issues(
        "Пока можно отвечать латиницей или ромадзи. Хочешь перейти к следующему слову?",
        {"affirm_without_question": True},
    )
    assert not any(
        "ответом «да» или «нет»" in issue for issue in reassurance_with_a_yes_no_question
    )


def test_model_cannot_save_a_note_without_the_learners_explicit_request():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("save_note", {"text": "Learner likes jokes"}),)),
            ChatCompletion("Хорошо, продолжим."),
        ]
    )
    saved = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"save_note": lambda **kwargs: saved.append(kwargs) or {"saved": True}},
        validator=FakeValidator(),
    )

    result = engine.reply("Привет", persona_prompt="character", lesson_state={})

    assert saved == []
    assert result.tool_names == ("save_note",)
    assert result.text == "Хорошо, продолжим."


def test_word_lookup_does_not_authorize_unrelated_curriculum_claims():
    client = FakeClient(
        [
            ChatCompletion("Красный — [[ja]]あか[[/ja]]. Это один из первых звуков хираганы."),
            ChatCompletion("Красный по-японски — [[ja]]あか[[/ja]] (aka)."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "lookup_word": lambda **_kwargs: {
                "found": True,
                "preferred_reading": "あか",
                "dictionary_query": "red",
                "glosses": ["red"],
            }
        },
        validator=FakeValidator(),
    )

    result = engine.reply("Как будет красный?", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.text == "Красный по-японски — あか (aka)."
    assert "первых звуков" not in result.text


def test_repeated_teacher_reply_triggers_one_rewrite():
    repeated = "Давай продолжим изучать японский язык, и я помогу тебе разобраться."
    client = FakeClient(
        [ChatCompletion(repeated), ChatCompletion("Понял. Что именно сейчас хочется уточнить?")]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    engine.history.extend(
        [
            {"role": "assistant", "content": repeated},
            {"role": "user", "content": "Другой вопрос"},
            {"role": "assistant", "content": "Расскажи, что именно непонятно."},
        ]
    )

    result = engine.reply("да", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert result.text == "Понял. Что именно сейчас хочется уточнить?"
    assert "В предыдущем варианте ты повторил фразу" in client.calls[1]["messages"][-1]["content"]


def test_repeated_greeting_is_removed_even_when_it_is_a_short_sentence():
    client = FakeClient(
        [
            ChatCompletion("Привет! Рад знакомству. Давай продолжим."),
            ChatCompletion("Рад знакомству. Что хочешь разобрать дальше?"),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    engine.history.append({"role": "assistant", "content": "Привет! Рада знакомству."})

    result = engine.reply("Что будем делать?", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert "Привет!" not in result.text
    assert "знакомству" not in result.text


def test_yes_without_a_previous_question_must_be_answered_with_clarification():
    client = FakeClient(
        [
            ChatCompletion("Ответ: а."),
            ChatCompletion("Хорошо. Хочешь продолжить упражнение?"),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    engine.history.append(
        {"role": "assistant", "content": "Мы можем продолжить, когда будешь готов."}
    )

    result = engine.reply("да", persona_prompt="character", lesson_state={})

    assert result.regenerations == 1
    assert "Ответ: а" not in result.text
    assert "?" in result.text


def test_invalid_topic_number_is_explained_instead_of_silently_selecting_first():
    client = FakeClient(
        [
            ChatCompletion("Сейчас доступна только тема 1: хирагана. Выбери вариант звука цифрой."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **_kwargs: {
                "available": True,
                "prompt": "Выбери вариант звука цифрой.",
                "answer_mode": "choice",
                "choices": ["а", "и"],
            }
        },
        validator=FakeValidator(),
    )
    engine.history.append({"role": "assistant", "content": "1. Хирагана\nВыбери тему."})

    result = engine.reply(
        "2",
        persona_prompt="character",
        lesson_state={"available_topics": [{"id": "topic:hiragana", "title": "Хирагана"}]},
    )

    system = client.calls[0]["messages"][0]["content"]
    assert '"requested_number": 2' in system
    assert '"available_count": 1' in system
    assert "только тема 1" in result.text
    assert result.tool_names == ("next_exercise",)


def test_choice_exercise_cannot_be_rephrased_as_a_writing_task():
    client = FakeClient(
        [
            ChatCompletion("Выбери звук и попробуй написать его хираганой."),
            ChatCompletion("Выбери один вариант цифрой: 1) а; 2) и."),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    result = engine.reply(
        "Начнём упражнение",
        persona_prompt="character",
        lesson_state={"open_exercise": {"answer_mode": "choice"}},
    )

    assert result.regenerations == 1
    assert "написать" not in result.text
    assert "цифрой" in result.text


def test_offtopic_utterance_cannot_be_recorded_as_a_wrong_choice_answer():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("check_answer", {"text": "жест руки"}),)),
            ChatCompletion("Извини, это было не к месту. Вернёмся к заданию, когда будешь готов."),
        ]
    )
    checked = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"check_answer": lambda **kwargs: checked.append(kwargs) or {"ok": True}},
        validator=FakeValidator(),
    )

    result = engine.reply(
        "посмотрим на жест руки при чём тут",
        persona_prompt="character",
        lesson_state={"open_exercise": {"answer_mode": "choice", "choices": ["а", "и"]}},
    )

    assert checked == []
    assert result.tool_names == ("check_answer",)
    assert "check_answer" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}


def test_check_answer_is_not_offered_for_confusion_affirmation_or_keyboard_complaint():
    exercise = {"answer_mode": "kana_transcription"}
    for learner_text in (
        "Что?",
        "да",
        "Я не могу писать на хирагане",
        "посмотрим на жест руки при чём тут",
        "Да. А как писать «и»?",
    ):
        tools = _available_tools(learner_text, {"open_exercise": exercise}, "conversation")
        assert "check_answer" not in {tool["function"]["name"] for tool in tools}


def test_check_answer_is_offered_for_a_romaji_exercise_answer():
    tools = _available_tools(
        "ao",
        {"open_exercise": {"answer_mode": "kana_transcription"}},
        "conversation",
    )

    assert "check_answer" in {tool["function"]["name"] for tool in tools}


def test_bare_romaji_answer_is_checked_by_code_before_model_generation():
    client = FakeClient(
        [
            ChatCompletion(
                "Ты правильно ответил ao: это чтение [[ja]]あお[[/ja]]. "
                "Пока можно отвечать латиницей."
            )
        ]
    )
    checked = []

    def check_answer(text):
        checked.append(text)
        return {
            "ok": True,
            "outcome": "correct",
            "submitted_answer": text,
            "correct_answer": "あお",
            "exercise_id": "vocab:ao:ex:write",
        }

    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"check_answer": check_answer},
        validator=FakeValidator(),
    )

    result = engine.reply(
        "ao",
        persona_prompt="character",
        lesson_state={
            "open_exercise": {"id": "vocab:ao:ex:write", "answer_mode": "kana_transcription"}
        },
    )

    assert checked == ["ao"]
    assert result.tool_names == ("check_answer",)
    assert result.regenerations == 0
    assert "あお" in result.text
    assert "check_answer" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}
    assert any(
        message.get("tool_name") == "check_answer" for message in client.calls[0]["messages"]
    )


def test_short_attempt_with_uncertainty_question_mark_can_be_checked():
    state = {"open_exercise": {"answer_mode": "text"}}
    tools = _available_tools("А... А?", state, "conversation")

    assert _looks_like_answer_input("А... А?", state)
    assert "check_answer" in {tool["function"]["name"] for tool in tools}


def test_answer_with_explanation_request_is_checked_but_writing_question_is_not():
    state = {"open_exercise": {"answer_mode": "text"}}
    assert _looks_like_answer_input("А, ну... это «а»! Я думаю, это «а».", state)
    assert not _looks_like_answer_input("Да. А как писать «и»?", state)


def test_direct_question_is_not_mistaken_for_an_exercise_answer():
    state = {"open_exercise": {"answer_mode": "text"}}

    assert not _looks_like_answer_input("Какой звук?", state)


def test_unsupported_voice_prompts_are_rejected_but_question_acknowledgement_is_safe():
    assert not _sentence_is_unsafe("Ты правильно спросил(а).", {})
    assert _sentence_is_unsafe("Попробуй сказать вслух: «А». ", {})
    assert _sentence_is_unsafe("Я услышу твой голос через микрофон.", {})


def test_unprovided_visual_references_are_rejected():
    assert _sentence_is_unsafe("Этот знак может напоминать росток.", {})
    assert _sentence_is_unsafe("Посмотрите на изображение с тремя знаками.", {})


def test_next_exercise_is_not_offered_during_an_off_plan_word_lookup():
    tools = _available_tools("Как будет красный?", {}, "conversation")

    assert "lookup_word" in {tool["function"]["name"] for tool in tools}
    assert "next_exercise" not in {tool["function"]["name"] for tool in tools}


def test_affirmative_to_a_clear_next_step_question_authorizes_next_exercise():
    tools = _available_tools(
        "да",
        {"previous_teacher_reply": "Хочешь перейти к следующему упражнению?"},
        "conversation",
    )

    assert "next_exercise" in {tool["function"]["name"] for tool in tools}


def test_affirmative_to_a_question_with_alternatives_does_not_authorize_next_exercise():
    previous = "Хочешь продолжить упражнение или перейти к новой части?"
    assert not _affirmative_start("да", previous)
    assert not _next_exercise_is_authorized(
        "да", {"previous_teacher_reply": previous}, "conversation"
    )


def test_yes_to_trying_a_romaji_answer_does_not_authorize_a_different_exercise():
    previous = "Можешь попробовать написать его латиницей (например: aka)?"

    assert not _affirmative_start("да", previous)
    assert not _next_exercise_is_authorized(
        "да", {"previous_teacher_reply": previous}, "conversation"
    )


def test_yes_to_trying_the_next_word_authorizes_the_next_exercise():
    previous = "Хочешь попробовать следующее слово, продолжая отвечать латиницей?"

    assert _affirmative_start("да", previous)
    assert _next_exercise_is_authorized("да", {"previous_teacher_reply": previous}, "conversation")


def test_yes_to_a_clear_invitation_without_a_question_mark_authorizes_next_exercise():
    previous = "Если ты готов, давай попробуем следующее слово из темы «Цвета и рисунок»."

    assert _affirmative_start("да", previous)
    assert _next_exercise_is_authorized("да", {"previous_teacher_reply": previous}, "conversation")


def test_yes_to_trying_another_word_authorizes_next_exercise():
    previous = "Хочешь попробовать другое слово из списка цветов?"

    assert _affirmative_start("да", previous)
    assert _next_exercise_is_authorized("да", {"previous_teacher_reply": previous}, "conversation")


def test_yes_to_a_mixed_offer_and_content_question_does_not_open_an_exercise():
    previous = "Давай попробуем следующее слово. Как переводится красный цвет?"

    assert not _affirmative_start("да", previous)
    assert not _next_exercise_is_authorized(
        "да", {"previous_teacher_reply": previous}, "conversation"
    )


def test_yes_after_keyboard_alternatives_is_ambiguous_and_cannot_advance():
    state = {
        "previous_teacher_reply": "Хочешь обсудить этот цвет или попробовать другое слово?",
        "affirm_after_known_preference": True,
    }

    assert not _next_exercise_is_authorized("да", state, "conversation")


def test_yes_to_open_ended_question_about_how_to_continue_does_not_open_exercise():
    previous = "Как тебе продолжить работу со словом «синий»?"
    state = {"previous_teacher_reply": previous}

    assert not _affirmative_start("да", previous)
    assert not _next_exercise_is_authorized("да", state, "conversation")


def test_yes_to_first_sound_offer_authorizes_exercise_but_word_lookup_offer_does_not():
    first_sound_offer = "Хочешь, попробуем узнать первый звук «а»?"
    ready_to_learn_first_sound = "Готов узнать о самом первом звуке?"
    word_lookup_offer = "Хочешь узнать слово «красный»?"

    assert _affirmative_start("да, попробуем", first_sound_offer)
    assert _affirmative_start("да", ready_to_learn_first_sound)
    assert not _affirmative_start("да", word_lookup_offer)


def test_yes_after_keyboard_alternatives_does_not_advance_without_a_new_learning_item():
    state = {
        "previous_teacher_reply": "Хочешь отвечать латиницей или хираганой?",
        "affirm_after_known_preference": True,
    }

    assert not _next_exercise_is_authorized("да", state, "conversation")


def test_repeated_introduction_after_objection_is_unsafe():
    assert _sentence_is_unsafe(
        "Приятно познакомиться! Я — твой спокойный сэнсэй по японскому языку.",
        {"recent_teacher_replies": ["Привет! Я твой преподаватель японского языка."]},
    )


def test_yes_to_a_content_question_uses_lookup_instead_of_repeating_the_question():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("lookup_word", {"ru_or_ja": "красный"}),)),
            ChatCompletion(
                "Красный по-японски — [[ja]]あか[[/ja]] (aka). Латиница подойдёт и для этого слова."
            ),
        ]
    )
    looked_up = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "lookup_word": lambda **kwargs: (
                looked_up.append(kwargs)
                or {
                    "ok": True,
                    "found": True,
                    "query": "красный",
                    "dictionary_query": "red",
                    "preferred_reading": "あか",
                    "meaning_ru": "красный",
                    "source": "test_fixture",
                }
            )
        },
        validator=FakeValidator(),
    )
    engine.history.append({"role": "assistant", "content": "Как называется красный цвет?"})

    result = engine.reply("да", persona_prompt="character", lesson_state={})

    assert looked_up == [{"ru_or_ja": "красный"}]
    assert result.tool_names == ("lookup_word",)
    assert "あか" in result.text
    assert result.regenerations == 0


def test_kana_writing_question_uses_open_exercise_sign_without_inventing_stroke_order():
    client = FakeClient(
        [
            ChatCompletion(
                "В этом упражнении нужно распознать звук; сам знак записан как "
                "[[ja]]い[[/ja]]. Сейчас достаточно ответить «и»."
            )
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    state = {
        "open_exercise": {
            "id": "kana:i:ex:sound",
            "unit_id": "kana:i",
            "answer_mode": "text",
            "prompt": "Какой звук передаёт этот знак?",
            "prompt_ja": "い",
            "response_instructions": "Попроси ответить обычным текстом.",
        }
    }

    result = engine.reply(
        "А как их правильно писать?", persona_prompt="character", lesson_state=state
    )

    system = client.calls[0]["messages"][0]["content"]
    assert "не будешь угадывать штрихи" in system.casefold()
    assert "い" in result.text
    assert result.regenerations == 0


def test_yes_to_an_explicit_next_step_offer_without_question_mark_is_authorized():
    previous = "Если ты готов, давай попробуем следующее слово из этой темы."

    assert _affirmative_start("да", previous)
    assert _next_exercise_is_authorized("да", {"previous_teacher_reply": previous}, "conversation")


def test_yes_to_a_statement_without_a_clear_next_step_is_not_authorized():
    previous = "Хорошо, мы продолжаем работать со словом красный."

    assert not _affirmative_start("да", previous)
    assert not _next_exercise_is_authorized(
        "да", {"previous_teacher_reply": previous}, "conversation"
    )


def test_yes_with_followup_question_still_authorizes_the_offered_exercise():
    tools = _available_tools(
        "Да. А это будет сложно?",
        {"previous_teacher_reply": "Хочешь попробовать первый звук хираганы?"},
        "conversation",
    )

    assert "next_exercise" in {tool["function"]["name"] for tool in tools}


def test_natural_trying_to_start_phrase_authorizes_the_offered_first_exercise():
    previous = "Готов попробовать назвать первый звук текстом?"
    learner_text = "Ну, давай попробую... А как он звучит?"

    assert _affirmative_start(learner_text, previous)
    assert _next_exercise_is_authorized(
        learner_text, {"previous_teacher_reply": previous}, "conversation"
    )


def test_affirmative_start_retry_calls_next_exercise_instead_of_repeating_greeting():
    client = FakeClient(
        [
            ChatCompletion("Я сэнсэй, рад познакомиться."),
            ChatCompletion("Не переживай, это короткое задание. Выбери вариант звука цифрой."),
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "available": True,
                    "prompt": "Выбери вариант звука цифрой.",
                    "answer_mode": "choice",
                    "choices": ["а", "и"],
                }
            )
        },
        validator=FakeValidator(),
    )
    previous = "Хочешь попробовать первый звук хираганы?"
    engine.history.append({"role": "assistant", "content": previous})

    result = engine.reply(
        "Да. А это будет сложно?",
        persona_prompt="character",
        lesson_state={"previous_teacher_reply": previous},
    )

    assert result.regenerations == 1
    assert opened == [{}]
    assert result.tool_names == ("next_exercise",)
    assert "короткое задание" in result.text


def test_keyboard_complaint_with_embedded_romaji_still_allows_answer_check():
    tools = _available_tools(
        "Он звучит как ao, я не могу писать на хирагане",
        {"open_exercise": {"answer_mode": "kana_transcription"}},
        "conversation",
    )

    assert "check_answer" in {tool["function"]["name"] for tool in tools}


def test_offering_an_exercise_as_a_question_is_not_treated_as_an_unsourced_task():
    client = FakeClient(
        [
            ChatCompletion(
                "Пока можно отвечать латиницей. "
                "Ты хочешь попробовать написать его или просто обсудить?"
            )
        ]
    )
    engine = ConversationEngine(
        client, model="test-model", tool_handlers={}, validator=FakeValidator()
    )

    result = engine.reply(
        "ao",
        persona_prompt="character",
        lesson_state={"romanized_input": "ao", "romaji_reassurance": True},
    )

    assert "попробовать написать" in result.text


def test_invalid_topic_number_must_be_explained():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {}),)),
            ChatCompletion(
                "Сейчас доступна только тема 1 — первые звуки хираганы. "
                "Какой звук передаёт этот знак?"
            ),
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "available": True,
                    "prompt": "Выбери звук для あ.",
                    "answer_mode": "choice",
                    "choices": ["а", "и"],
                }
            )
        },
        validator=FakeValidator(),
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": "Доступна одна тема:\n1. Первые звуки хираганы\nВыбери номер.",
        }
    )

    result = engine.reply(
        "2",
        persona_prompt="character",
        lesson_state={"available_topics": [{"id": "topic:kana", "title": "Первые звуки хираганы"}]},
    )

    assert opened == [{"topic_id": "topic:kana"}]
    assert "только тема 1" in result.text


def test_selected_topic_opens_exercise_before_model_and_retries_presentation_if_needed():
    client = FakeClient(
        [
            ChatCompletion("Давай назови слово для цвета."),
            ChatCompletion("Ты выбрал цвета. Запиши синий по-японски. Можно ответить ромадзи."),
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "available": True,
                    "prompt": "Запиши по-японски: синий цвет.",
                    "answer_mode": "kana_transcription",
                    "response_instructions": "Разреши ромадзи.",
                }
            )
        },
        validator=FakeValidator(),
    )
    engine.history.append({"role": "assistant", "content": "1. Хирагана\n2. Цвета\nВыбери тему."})

    result = engine.reply(
        "2",
        persona_prompt="character",
        lesson_state={
            "available_topics": [
                {"id": "topic:kana", "title": "Хирагана"},
                {"id": "topic:colors", "title": "Цвета"},
            ]
        },
    )

    assert result.regenerations == 1
    assert result.tool_names == ("next_exercise",)
    assert opened == [{"topic_id": "topic:colors"}]
    assert "Запиши синий" in result.text
    assert any(message.get("role") == "tool" for message in client.calls[0]["messages"])


def test_numbered_topic_selection_with_followup_question_still_opens_the_topic():
    client = FakeClient(
        [
            ChatCompletion(
                "Это первые звуки хираганы. Сейчас упражнение: знак あ. Какой звук он передаёт?"
            )
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "ok": True,
                    "available": True,
                    "exercise_id": "kana:a:ex:sound",
                    "topic_id": "topic:hiragana-sounds",
                    "unit_id": "kana:a",
                    "prompt": "Какой звук передаёт этот знак?",
                    "prompt_ja": "あ",
                    "answer_mode": "text",
                    "response_instructions": "Попроси ответить обычным текстом.",
                }
            )
        },
        validator=FakeValidator(),
        known_terms={"あ"},
    )
    engine.history.append(
        {"role": "assistant", "content": "1. Первые звуки хираганы\nКакую тему выберешь?"}
    )

    result = engine.reply(
        "1. А это сложно?",
        persona_prompt="character",
        lesson_state={
            "available_topics": [{"id": "topic:hiragana-sounds", "title": "Первые звуки хираганы"}]
        },
    )

    assert opened == [{"topic_id": "topic:hiragana-sounds"}]
    assert result.tool_names == ("next_exercise",)
    assert "Какой звук" in result.text


def test_natural_topic_selection_by_ordinal_and_title_opens_exercise():
    client = FakeClient([ChatCompletion("Начнём с упражнения: знак あ. Какой звук он передаёт?")])
    opened = []
    topics = [
        {"id": "topic:hiragana-sounds", "title": "Первые звуки хираганы"},
        {"id": "topic:colors", "title": "Цвета и рисунок"},
        {"id": "topic:grammar", "title": "Частицы: тема и фокус предложения"},
    ]
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "ok": True,
                    "available": True,
                    "exercise_id": "kana:a:ex:sound",
                    "topic_id": "topic:hiragana-sounds",
                    "unit_id": "kana:a",
                    "prompt": "Какой звук передаёт этот знак?",
                    "prompt_ja": "あ",
                    "answer_mode": "text",
                    "response_instructions": "Ответь обычным текстом.",
                }
            )
        },
        validator=FakeValidator(),
        known_terms={"あ"},
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": (
                "Темы на выбор:\n1. Первые звуки хираганы\n2. Цвета и рисунок\n"
                "3. Частицы: тема и фокус предложения\nКакую тему выберешь?"
            ),
        }
    )

    result = engine.reply(
        "Я хочу первую тему — хирагану. Как это будет?",
        persona_prompt="character",
        lesson_state={"available_topics": topics},
    )

    assert opened == [{"topic_id": "topic:hiragana-sounds"}]
    assert result.tool_names == ("next_exercise",)
    assert "Какой звук" in result.text


def test_natural_topic_selection_after_single_topic_clarification_opens_exercise():
    client = FakeClient([ChatCompletion("Упражнение: знак あ. Какой звук он передаёт?")])
    opened = []
    topic = {"id": "topic:hiragana-sounds", "title": "Первые звуки хираганы"}
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "ok": True,
                    "available": True,
                    "exercise_id": "kana:a:ex:sound",
                    "topic_id": "topic:hiragana-sounds",
                    "unit_id": "kana:a",
                    "prompt": "Какой звук передаёт этот знак?",
                    "prompt_ja": "あ",
                    "answer_mode": "text",
                    "response_instructions": "Ответь обычным текстом.",
                }
            )
        },
        validator=FakeValidator(),
        known_terms={"あ"},
    )
    engine.history.append(
        {"role": "assistant", "content": "Доступна только одна тема — «Первые звуки хираганы»."}
    )

    result = engine.reply(
        "Тогда хочу первую тему.",
        persona_prompt="character",
        lesson_state={"available_topics": [topic]},
    )

    assert opened == [{"topic_id": "topic:hiragana-sounds"}]
    assert result.tool_names == ("next_exercise",)


def test_question_about_topic_does_not_count_as_topic_selection():
    topic = {"id": "topic:hiragana-sounds", "title": "Первые звуки хираганы"}
    menu = "Темы на выбор:\n1. Первые звуки хираганы\nКакую тему выберешь?"

    assert _topic_selection_from_text("Хирагана сложная?", menu, [topic]) is None
    assert _topic_selection_from_text("Хирагана", menu, [topic]) == topic
    assert _topic_selection_from_text("Первая? Да. Окей.", menu, [topic]) == topic
    assert _topic_selection_from_text("Первая тема сложная?", menu, [topic]) is None


def test_clear_yes_auto_opens_the_authorized_exercise_before_model_generation():
    client = FakeClient([ChatCompletion("Отлично. Вот задание: какой звук передаёт あ?")])
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "ok": True,
                    "available": True,
                    "exercise_id": "kana:a:ex:sound",
                    "topic_id": "topic:hiragana-sounds",
                    "prompt": "Какой звук передаёт этот знак?",
                    "prompt_ja": "あ",
                    "answer_mode": "text",
                    "teacher_reference": {"accepted_answers": ["а"]},
                }
            )
        },
        validator=FakeValidator(),
        known_terms={"あ"},
    )
    previous = "Хочешь попробовать первое упражнение?"
    engine.history.append({"role": "assistant", "content": previous})

    result = engine.reply(
        "Да. Давай попробуем.",
        persona_prompt="character",
        lesson_state={"previous_teacher_reply": previous},
    )

    assert opened == [{}]
    assert result.tool_names == ("next_exercise",)
    assert result.sources[0] == "tool"
    assert "Какой звук передаёт этот знак?" in client.calls[0]["messages"][-1]["content"]
    system = client.calls[0]["messages"][0]["content"]
    assert "Упражнение уже открыто" in system
    assert "Не вызывай next_exercise повторно" in system


def test_unavailable_next_exercise_after_clear_yes_is_explained_without_safety_error():
    client = FakeClient(
        [ChatCompletion("Пока следующего упражнения нет. Можем ещё раз разобрать этот звук.")]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"next_exercise": lambda **_kwargs: {"ok": True, "available": False}},
        validator=FakeValidator(),
    )
    previous = "Хочешь перейти к следующему упражнению?"
    engine.history.append({"role": "assistant", "content": previous})

    result = engine.reply(
        "Да, давай.",
        persona_prompt="character",
        lesson_state={"previous_teacher_reply": previous},
    )

    assert result.tool_names == ("next_exercise",)
    assert "следующего упражнения нет" in result.text
    assert "выдумывай задание" in client.calls[0]["messages"][0]["content"]


def test_unavailable_exercise_postcheck_accepts_natural_exhaustion_wording():
    issues = _postcheck_issues(
        "На сегодня все доступные упражнения закончились. Можем повторить этот звук.",
        {"exercise_open_unavailable_this_turn": True},
    )

    assert not any("следующего упражнения сейчас нет" in issue for issue in issues)


def test_next_exercise_requires_explicit_start_in_conversation_mode():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {}),)),
            ChatCompletion("Хорошо, можем начать, когда будешь готов."),
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: opened.append(kwargs) or {"available": True}
        },
        validator=FakeValidator(),
    )

    result = engine.reply(
        "ao", persona_prompt="character", lesson_state={"default_topic_id": "topic:colors"}
    )

    assert opened == []
    assert result.tool_names == ("next_exercise",)


def test_affirmative_to_start_offer_authorizes_topic_scoped_exercise():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {}),)),
            ChatCompletion("Запиши синий по-японски. Можно ответить ромадзи."),
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "available": True,
                    "prompt": "Запиши по-японски: синий цвет.",
                    "answer_mode": "kana_transcription",
                    "response_instructions": "Разреши ромадзи.",
                }
            )
        },
        validator=FakeValidator(),
    )
    engine.history.append({"role": "assistant", "content": "Хочешь начать урок по цветам?"})

    engine.reply(
        "да", persona_prompt="character", lesson_state={"default_topic_id": "topic:colors"}
    )

    assert opened == [{"topic_id": "topic:colors"}]


def test_affirmative_to_offer_of_another_word_opens_next_exercise():
    client = FakeClient(
        [ChatCompletion("Запиши по-японски: красный цвет. Можно ответить ромадзи.")]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: (
                opened.append(kwargs)
                or {
                    "ok": True,
                    "available": True,
                    "exercise_id": "vocab:aka:ex:reverse",
                    "prompt": "Запиши по-японски: красный цвет.",
                    "answer_mode": "kana_transcription",
                    "response_instructions": "Можно ответить ромадзи.",
                }
            )
        },
        validator=FakeValidator(),
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": "Хочешь попробовать другое слово из списка цветов?",
        }
    )

    result = engine.reply(
        "да", persona_prompt="character", lesson_state={"default_topic_id": "topic:colors"}
    )

    assert opened == [{"topic_id": "topic:colors"}]
    assert result.text == "Запиши по-японски: красный цвет. Можно ответить ромадзи."


def test_model_must_present_the_exercise_returned_by_next_exercise():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {}),)),
            ChatCompletion("Хорошо, тема выбрана. Ты готов?"),
            ChatCompletion("Запиши «синий» по-японски. Можно ответить ромадзи."),
        ]
    )
    exercise = {
        "ok": True,
        "available": True,
        "exercise_id": "vocab:ao:ex:reverse",
        "unit_id": "vocab:ao",
        "prompt": "Запиши по-японски: синий цвет.",
        "answer_mode": "kana_transcription",
        "response_instructions": "Разреши хирагану, ромадзи или русскую транскрипцию.",
        "choices": [],
    }
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"next_exercise": lambda **_kwargs: exercise},
        validator=FakeValidator(),
    )

    result = engine.reply(
        "Начни тему цветов",
        persona_prompt="character",
        lesson_state={"default_topic_id": "topic:colors"},
    )

    assert result.regenerations == 1
    assert "синий" in result.text
    assert '"Запиши по-японски: синий цвет."' in client.calls[1]["messages"][0]["content"]
    assert (
        "Разреши хирагану, ромадзи или русскую транскрипцию."
        in client.calls[1]["messages"][0]["content"]
    )


def test_exercise_prompt_presence_accepts_a_japanese_only_prompt():
    assert _exercise_prompt_present(
        "Сейчас новое слово: え. Твоя задача — напиши его значение обычным текстом.",
        {"prompt": "え", "answer_mode": "meaning"},
    )


def test_numeric_topic_selection_overrides_a_model_suggested_topic_id():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {"topic_id": "topic:hiragana"}),)),
            ChatCompletion("Запиши синий по-японски. Можно ответить ромадзи."),
        ]
    )
    opened = []
    exercise = {
        "available": True,
        "prompt": "Запиши по-японски: синий цвет.",
        "answer_mode": "kana_transcription",
        "response_instructions": "Разреши ромадзи.",
    }
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"next_exercise": lambda **kwargs: opened.append(kwargs) or exercise},
        validator=FakeValidator(),
    )
    engine.history.append(
        {"role": "assistant", "content": "1. Хирагана\n2. Цвета\nКакую тему выберешь?"}
    )

    engine.reply(
        "2",
        persona_prompt="character",
        lesson_state={
            "available_topics": [
                {"id": "topic:hiragana", "title": "Хирагана"},
                {"id": "topic:colors", "title": "Цвета"},
            ],
            "default_topic_id": "topic:hiragana",
        },
    )

    assert opened == [{"topic_id": "topic:colors"}]


def test_selected_topic_persists_and_overrides_model_topic_on_later_exercise_calls():
    client = FakeClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {"topic_id": "topic:hiragana"}),)),
            ChatCompletion("Первое задание: выбери вариант звука цифрой. Хочешь продолжить?"),
            ChatCompletion("", (ToolCall("next_exercise", {"topic_id": "topic:hiragana"}),)),
            ChatCompletion("Следующее задание: выбери вариант звука цифрой."),
        ]
    )
    opened: list[str | None] = []

    def next_exercise(topic_id=None):
        opened.append(topic_id)
        return {
            "ok": True,
            "available": True,
            "exercise_id": f"{topic_id}:exercise:{len(opened)}",
            "topic_id": topic_id,
            "prompt": "Выбери вариант звука цифрой.",
            "answer_mode": "choice",
            "choices": ["синий", "красный"],
            "response_instructions": "Выбери вариант цифрой.",
        }

    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={"next_exercise": next_exercise},
        validator=FakeValidator(),
    )
    engine.history.append(
        {
            "role": "assistant",
            "content": "1. Первые звуки хираганы\n2. Цвета и рисунок",
        }
    )
    topics = [
        {"id": "topic:hiragana", "title": "Первые звуки хираганы"},
        {"id": "topic:colors", "title": "Цвета и рисунок"},
    ]

    engine.reply("2", persona_prompt="character", lesson_state={"available_topics": topics})
    second = engine.reply(
        "да", persona_prompt="character", lesson_state={"available_topics": topics}
    )

    assert opened == ["topic:colors", "topic:colors"]
    assert second.text == "Следующее задание: выбери вариант звука цифрой."


def test_number_does_not_select_topic_unless_previous_teacher_message_offered_a_menu():
    client = FakeClient(
        [
            ChatCompletion(
                "Ты имеешь в виду номер темы? Вот доступные варианты: 1. Хирагана; 2. Цвета."
            )
        ]
    )
    opened = []
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={
            "next_exercise": lambda **kwargs: opened.append(kwargs) or {"available": True}
        },
        validator=FakeValidator(),
    )

    engine.reply(
        "2",
        persona_prompt="character",
        lesson_state={
            "available_topics": [
                {"id": "topic:hiragana", "title": "Хирагана"},
                {"id": "topic:colors", "title": "Цвета"},
            ]
        },
    )

    assert opened == []
    assert "number_without_topic_menu" in client.calls[0]["messages"][0]["content"]


def test_initial_turn_retries_until_all_available_topics_are_listed():
    client = FakeClient(
        [
            ChatCompletion("Привет! Давай начнём с первых звуков хираганы."),
            ChatCompletion(
                "Привет! Выбери тему:\n1. Частицы\n"
                "2. Цвета и рисунок\n3. Первые звуки хираганы\nКакую тему выберешь?"
            ),
        ]
    )
    engine = ConversationEngine(
        client, model="test-model", tool_handlers={}, validator=FakeValidator()
    )

    result = engine.reply(
        None,
        persona_prompt="character",
        lesson_state={
            "available_topics": [
                {"id": "topic:hiragana", "title": "Первые звуки хираганы"},
                {"id": "topic:colors", "title": "Цвета и рисунок"},
                {"id": "topic:grammar", "title": "Частицы"},
            ]
        },
    )

    assert result.regenerations == 1
    assert result.text.index("1. Первые звуки хираганы") < result.text.index("2. Цвета и рисунок")
    assert result.text.index("2. Цвета и рисунок") < result.text.index("3. Частицы")
    assert "2. Цвета и рисунок" in result.text
    assert "3. Частицы" in result.text
    assert "Это первое сообщение беседы" in client.calls[0]["messages"][0]["content"]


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


def test_available_topics_are_given_to_model_in_a_fixed_numbered_order():
    engine = ConversationEngine(
        FakeClient([]), model="test-model", tool_handlers={}, validator=FakeValidator()
    )

    messages = engine._messages(
        "character",
        {
            "available_topics": [
                {"id": "topic:hiragana", "title": "Первые звуки хираганы"},
                {"id": "topic:colors", "title": "Цвета и рисунок"},
                {"id": "topic:grammar", "title": "Частицы"},
            ]
        },
        "",
        "conversation",
    )

    system = messages[0]["content"]
    assert "1. Первые звуки хираганы" in system
    assert "2. Цвета и рисунок" in system
    assert "3. Частицы" in system


def test_short_near_duplicate_question_is_not_treated_as_an_identical_repeat():
    assert not _is_repeated_sentence("Готов попробовать?", ["Готов попробовать следующее задание?"])
    assert _is_repeated_sentence("Готов попробовать?", ["Готов попробовать?"])


def test_confusion_turn_instructs_model_to_rephrase_instead_of_repeating():
    engine = ConversationEngine(
        FakeClient([]), model="test-model", tool_handlers={}, validator=FakeValidator()
    )
    messages = engine._messages("character", {"confusion_this_turn": True}, "", "conversation")

    system = messages[0]["content"]
    assert "Объясни ту же мысль проще и другими словами" in system
    assert "не повторяй прошлый ответ" in system


def test_keyboard_complaint_prompt_focuses_on_input_method_not_repeating_vocabulary():
    engine = ConversationEngine(
        FakeClient([]), model="test-model", tool_handlers={}, validator=FakeValidator()
    )
    messages = engine._messages("character", {"romaji_reassurance": True}, "", "conversation")

    system = messages[0]["content"]
    assert "Его вопрос сейчас о клавиатуре" in system
    assert "не повторяй перевод" in system


def test_attempted_answer_and_kana_writing_question_have_distinct_instructions():
    engine = ConversationEngine(
        FakeClient([]), model="test-model", tool_handlers={}, validator=FakeValidator()
    )
    messages = engine._messages(
        "character",
        {
            "answer_attempt_this_turn": True,
            "kana_writing_question_this_turn": True,
            "open_exercise": {"prompt_ja": "い"},
        },
        "",
        "conversation",
    )
    system = messages[0]["content"]
    assert "До похвалы или оценки вызови check_answer" in system
    assert "Покажи точное значение prompt_ja" in system


def test_confirmed_romaji_answer_prompt_includes_the_verified_kana_and_allowed_input_mode():
    engine = ConversationEngine(
        FakeClient([]), model="test-model", tool_handlers={}, validator=FakeValidator()
    )
    messages = engine._messages(
        "character",
        {
            "romanized_input": "ao",
            "trusted_tool_facts": [
                {
                    "tool": "check_answer",
                    "result": {
                        "outcome": "correct",
                        "correct_answer": "あお",
                        "submitted_answer": "ao",
                    },
                }
            ],
        },
        "",
        "conversation",
    )

    system = messages[0]["content"]
    assert "покажи проверенную запись あお" in system
    assert "пока можно отвечать латиницей/ромадзи" in system


def test_off_topic_objection_prompts_a_brief_apology_without_invented_explanations():
    client = FakeClient([ChatCompletion("Извини, это было не к месту. Вернёмся к заданию.")])
    engine = ConversationEngine(
        client, model="test-model", tool_handlers={}, validator=FakeValidator()
    )
    engine.reply("При чём тут жест руки?", persona_prompt="character", lesson_state={})

    system = client.calls[0]["messages"][0]["content"]
    assert "не представляйся заново" in system
    assert "жест тут ни при чём" in system


def test_confusion_retry_explicitly_requests_a_new_explanation():
    client = FakeClient(
        [
            ChatCompletion("Пока можно отвечать латиницей. Хочешь попробовать следующее слово?"),
            ChatCompletion(
                "Я имею в виду, что сейчас можно писать ao латинскими буквами; японская "
                "клавиатура пока не нужна. Какая часть осталась непонятной?"
            ),
        ]
    )
    engine = ConversationEngine(
        client,
        model="test-model",
        tool_handlers={},
        validator=FakeValidator(),
    )
    previous = "Пока можно отвечать латиницей. Хочешь попробовать следующее слово?"
    engine.history.append({"role": "assistant", "content": previous})

    result = engine.reply(
        "Что?",
        persona_prompt="character",
        lesson_state={
            "previous_teacher_reply": previous,
            "recent_teacher_replies": [previous],
        },
    )

    assert result.regenerations == 1
    assert "японская клавиатура пока не нужна" in result.text
    assert "Ученик сказал «Что?»" in client.calls[1]["messages"][-1]["content"]


def test_unavailable_voice_interactions_are_blocked_but_textual_reassurance_is_allowed():
    assert _sentence_is_unsafe("Хочешь услышать следующий пример вслух?", {})
    assert _sentence_is_unsafe("Послушай аудио и повтори за мной.", {})
    assert not _sentence_is_unsafe("Пока можно отвечать латиницей.", {})


def test_factual_confirmation_is_not_mistaken_for_a_claim_about_learner_progress():
    assert not _sentence_is_unsafe("Да, верно, звук именно такой: «а».", {})
    assert _sentence_is_unsafe("Ты верно написал ao.", {})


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
