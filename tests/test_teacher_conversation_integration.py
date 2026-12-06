from __future__ import annotations

from japanese_sensei.database import Database
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.teacher.conversation import ChatCompletion, ToolCall
from japanese_sensei.teacher.talk import run_talk


class FakeValidator:
    dictionary = type("Dictionary", (), {"contains": staticmethod(lambda _term: True)})()

    def validate(self, text: str, **_kwargs):
        return type(
            "Result",
            (),
            {
                "accepted": True,
                "issues": [],
                "tokens": [],
                "warnings": [],
                "grammar_pattern_ids": [],
                "grammar_status": "unclassified",
                "diagnostic_reading": "",
                "curriculum_status": "lexically_verified",
            },
        )()


class FakeConversationClient:
    def __init__(self, completions=None):
        self.completions = list(
            completions
            or [
                ChatCompletion(
                    "Привет! Доступна тема:\n1. Первое слово: синий\nВыбери номер, и начнём."
                ),
                ChatCompletion("", (ToolCall("next_exercise", {}),)),
                ChatCompletion("Запиши синий по-японски. Можно ответить ромадзи."),
                ChatCompletion("", (ToolCall("check_answer", {"text": "ao"}),)),
                ChatCompletion(
                    "Ты прав: ao — ромадзи для [[ja]]あお[[/ja]], это «синий». "
                    "Пока можешь отвечать латиницей."
                ),
            ]
        )
        self.calls = []

    def chat(self, model, messages, tools, *, temperature=0.7):
        self.calls.append((model, messages, tools, temperature))
        return self.completions.pop(0)


def test_sensei_talk_uses_conversation_model_and_learning_tools(tmp_path):
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    client = FakeConversationClient()
    output = []
    inputs = iter(
        [
            "Начни упражнение по цветам",
            "Он звучит как ao, я не могу писать на хирагане",
        ]
    )

    def input_fn(_prompt):
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    unit = {
        "unit_id": "vocab:ao",
        "unit_type": "vocabulary",
        "title_ru": "あお — синий",
        "meaning_ru": "синий",
        "unit_status": "machine_verified",
        "phrase_status": "machine_verified",
        "prerequisites": [],
        "exercises": [
            {
                "id": "vocab:ao:ex:write",
                "kind": "ru_to_ja",
                "skill": "write",
                "prompt_ru": "Запиши синий по-японски.",
                "answer_mode": "kana_transcription",
                "accept": ["あお"],
                "accept_partial": [],
                "mastery_eligible": True,
                "schedule_eligible": True,
            }
        ],
    }

    try:
        result = run_talk(
            learner,
            input_fn=input_fn,
            output_fn=output.append,
            fake_llm=False,
            model="test-model",
            validator=FakeValidator(),
            verified_bank=[unit],
            topic_catalog=[
                {
                    "id": "topic:blue",
                    "title_ru": "Первое слово: синий",
                    "unit_ids": ["vocab:ao"],
                    "grammar_ids": [],
                    "min_level": "A0",
                    "interest_tags": [],
                }
            ],
            conversation_client=client,
        )
        attempts = learner.connection.execute(
            "SELECT answer, outcome, checked_by FROM attempts"
        ).fetchall()
        dialog_turns = learner.list_dialog_turns(result.session_id)
    finally:
        learner.close()

    assert result.turns == 3, result.turn_metrics
    assert [tuple(row) for row in attempts] == [("ao", "correct", "code")]
    assert len(dialog_turns) == 3
    assert any("ao — ромадзи для あお" in line for line in output)
    assert dialog_turns[2]["segments"][-1] == {
        "lang": "ja",
        "text": "あお",
        "source": "gated_ja",
        "status": "ok",
    }
    assert all(call[0] == "test-model" for call in client.calls)


def test_sensei_today_uses_the_same_conversation_engine_in_lesson_mode(tmp_path):
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    client = FakeConversationClient(
        [
            ChatCompletion("", (ToolCall("next_exercise", {}),)),
            ChatCompletion(
                "Сейчас нет доступного упражнения для уровня A0. "
                "Вернёмся к уроку, когда материалы появятся."
            ),
        ]
    )
    output = []

    def input_fn(_prompt):
        raise EOFError

    try:
        result = run_talk(
            learner,
            input_fn=input_fn,
            output_fn=output.append,
            fake_llm=False,
            model="test-model",
            verified_bank=[],
            topic_catalog=[],
            conversation_client=client,
            mode="lesson",
            lesson_minutes=12,
        )
        session = learner.connection.execute(
            "SELECT session_type FROM learning_sessions WHERE id = ?", (result.session_id,)
        ).fetchone()
    finally:
        learner.close()

    assert tuple(session) == ("lesson",)
    assert result.turns == 1
    system_prompt = client.calls[0][1][0]["content"]
    assert "Веди запланированный короткий урок" in system_prompt
    assert "exercise_target" in system_prompt


def test_terminal_navigation_key_is_not_sent_to_the_teacher(tmp_path):
    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    client = FakeConversationClient([ChatCompletion("Привет! Выбери тему, и начнём.")])
    inputs = iter(["[UP]"])

    def input_fn(_prompt):
        try:
            return next(inputs)
        except StopIteration as exc:
            raise EOFError from exc

    try:
        result = run_talk(
            learner,
            input_fn=input_fn,
            output_fn=lambda _line: None,
            fake_llm=False,
            model="test-model",
            verified_bank=[],
            topic_catalog=[],
            conversation_client=client,
        )
    finally:
        learner.close()

    assert result.turns == 1
    assert len(client.calls) == 1
