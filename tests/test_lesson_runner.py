from __future__ import annotations

from types import SimpleNamespace

import pytest

from japanese_sensei import Database, LearnerStore
from japanese_sensei.lesson_engine import LessonSelection
from japanese_sensei.lesson_runner import (
    LessonRunner,
    _hint_for_level,
    _ordered_choices,
    classify_mistake_tag,
    evaluate_answer,
    evaluate_answer_outcome,
)
from japanese_sensei.model_gateway import ModelFeedback


@pytest.mark.parametrize(
    ("answer", "accepted", "expected"),
    [
        ("a", ["а"], True),
        ("СИНИЙ", ["синий цвет"], False),
        ("синий", ["синий цвет"], False),
        ("«ки»", ["ки"], True),
        ("зеленый", ["зелёный"], True),
        ("カ", ["か"], False),
    ],
)
def test_answer_normalization_handles_safe_variants(answer, accepted, expected):
    assert evaluate_answer(answer, accepted) is expected


@pytest.mark.parametrize(
    ("answer", "accepted", "expected"),
    [
        ("a", ["а"], True),
        ("синий", ["синий цвет"], False),
        ("зеленый", ["зелёный"], True),
        ("«ки»", ["ки"], True),
        ("Синий  цвет.", ["синий цвет"], True),
        ("картина", ["рисунок", "картина"], True),
        ("синий", ["синий цвет"], False),
        ("голубой", ["синий цвет", "голубой цвет"], False),
        ("синий оттенок", ["синий цвет"], False),
        ("カ", ["か"], False),
    ],
)
def test_d10_audit_answer_normalization_matrix(answer, accepted, expected):
    assert evaluate_answer(answer, accepted) is expected


def test_partial_accepts_are_explicit_and_exact():
    accepted = ["синий цвет", "голубой цвет", "синий"]
    partial = ["цвет"]
    assert evaluate_answer("синий", accepted, accept_partial=partial)
    assert not evaluate_answer("синий оттенок", accepted, accept_partial=partial)
    assert evaluate_answer_outcome("синий", accepted, accept_partial=partial) == "correct"
    assert evaluate_answer_outcome("цвет", accepted, accept_partial=partial) == "partial"
    assert (
        evaluate_answer_outcome("синий цвет", ["синий цвет"], accept_partial=["синий"]) == "correct"
    )


@pytest.mark.parametrize(
    ("answer", "accepted", "partial", "expected"),
    [
        ("синий", ["синий цвет", "синий"], ["цвет"], "correct"),
        ("синий цвет", ["синий цвет", "синий"], ["цвет"], "correct"),
        ("синий оттенок", ["синий цвет", "синий"], ["цвет"], "incorrect"),
        ("цвет", ["синий цвет", "синий"], ["цвет"], "partial"),
        ("ГОЛУБОЙ ЦВЕТ!", ["голубой цвет", "синий"], ["цвет"], "correct"),
    ],
)
def test_partial_answer_contract_has_five_explicit_cases(answer, accepted, partial, expected):
    assert evaluate_answer_outcome(answer, accepted, accept_partial=partial) == expected


def test_first_hint_uses_a_semantic_category_instead_of_a_vague_prompt():
    hint = _hint_for_level(
        {
            "kind": "ja_to_ru",
            "hint_ru": "Вспомни значение слова; пока оно записано только хираганой.",
        },
        1,
        {"type": "vocabulary", "meaning_ru": "слушать; слышать"},
    )
    assert hint == "Это действие, связанное с восприятием звуков."


def test_hint_ladder_uses_a_machine_verified_two_choice_without_unverified_japanese():
    level_one = _hint_for_level(
        {"kind": "ja_to_ru", "hint_ru": "Вспомни значение слова かお."},
        1,
        {"type": "vocabulary", "meaning_ru": "лицо"},
    )
    level_two = _hint_for_level(
        {"kind": "sound_ru_to_kana", "accept": ["あ"]},
        2,
        {
            "type": "kana",
            "meaning_ru": "звук а",
            "metadata": {"publication_status": "machine_verified"},
        },
        verified_distractor="い",
    )

    assert level_one == "Сначала определи категорию: это часть тела."
    assert level_two == "Подсказка 2: выбери между «あ» и «い»."


def test_unclassified_mistake_is_localized_in_session_recap(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:unknown",
        exercise_id="kana:unknown:write",
        skill="write",
        prompt="Запиши знак.",
        answer="неизвестный ответ",
        outcome="incorrect",
        mistake_tag="unclassified",
        mistake_detail="Причина не определена.",
        schedule_rating=1,
    )
    learner.finish_session(session_id)

    class NoNextLesson:
        def plan_lesson(self, **_kwargs):
            return None

    output: list[str] = []
    runner = LessonRunner(NoNextLesson(), learner, output_fn=output.append)
    try:
        runner._save_lesson_recap(
            session_id,
            level="A0",
            include_drafts=False,
            new_units=0,
            exercises=1,
            warmup_cards=0,
        )
        recap = " ".join(output)
        assert "причина пока не определена" in recap
        assert "unclassified" not in recap
    finally:
        learner.close()
    assert (
        evaluate_answer_outcome("синий оттенок", ["синий цвет", "синий"], accept_partial=["цвет"])
        == "incorrect"
    )


def test_second_hint_offers_two_distinct_verified_options():
    hint = _hint_for_level(
        {"kind": "kana_to_sound_ru", "accept": ["а"], "choices": []},
        2,
        {"type": "kana", "meaning_ru": "звук а", "common_mistakes": [{"match": ["а"]}]},
        verified_distractor="и",
    )
    assert hint == "Подсказка 2: выбери между «а» и «и»."


def test_second_failed_hint_reveals_answer_and_is_recorded(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    output: list[str] = []
    runner = LessonRunner(
        engine=None,
        learner=learner,
        input_fn=lambda _prompt: "ошибка",
        output_fn=output.append,
    )
    session_id = learner.start_session()
    exercise = {
        "id": "kana:a:ex:write",
        "kind": "sound_ru_to_kana",
        "prompt_ru": "Запиши знак для звука а.",
        "prompt_ja": "",
        "hint_ru": "Вспомни первый знак ряда.",
        "accept": ["あ"],
        "choices": [],
    }
    selection = LessonSelection(
        mode="deferred_review",
        unit={"id": "kana:a", "common_mistakes": []},
        exercise=exercise,
        skill="write",
    )
    try:
        needs_retry = runner._run_exercise(
            selection, session_id, exercise, 0, 0, prior_hint_level=2
        )
        attempt = learner.connection.execute(
            "SELECT outcome, hint_level, revealed FROM attempts ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert tuple(attempt) == ("incorrect", 2, 1)
        assert not needs_retry
        assert any("Ответ: あ." in line for line in output)
    finally:
        learner.close()


def test_partial_answer_is_not_recorded_as_correct_or_mastery(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    output: list[str] = []
    answers = iter(["цвет"])
    runner = LessonRunner(
        engine=None,
        learner=learner,
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )
    session_id = learner.start_session()
    exercise = {
        "id": "vocab:ao:ex:meaning",
        "kind": "ja_to_ru",
        "prompt_ru": "Назови полное значение.",
        "prompt_ja": "あお",
        "hint_ru": "Вспомни оба оттенка перевода.",
        "accept": ["синий цвет", "синий"],
        "accept_partial": ["цвет"],
    }
    selection = LessonSelection(
        mode="lesson",
        unit={"id": "vocab:ao", "common_mistakes": []},
        exercise=exercise,
        skill="recall",
    )
    try:
        needs_review = runner._run_exercise(selection, session_id, exercise, 1, 1)
        attempts = learner.connection.execute(
            "SELECT outcome, hint_level FROM attempts ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in attempts] == [("partial", 1)]
        assert learner.connection.execute("SELECT rating FROM reviews").fetchall()[0][0] == 2
        assert needs_review
        assert not learner.has_successful_skill("vocab:ao", "recall")
        performance = learner.get_session_performance(session_id)
        assert performance["partial"] == 1
        assert performance["assisted_correct"] == 0
        assert performance["incorrect"] == 0
        assert any("Частично верно" in line for line in output)
    finally:
        learner.close()


def test_practice_only_multiple_choice_does_not_update_fsrs_or_mastery(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    answers = iter(["дом"])
    runner = LessonRunner(
        engine=None, learner=learner, input_fn=lambda _: next(answers), output_fn=lambda _: None
    )
    session_id = learner.start_session()
    exercise = {
        "id": "vocab:neko:ex:choice",
        "kind": "choose_meaning",
        "skill": "recognize",
        "prompt_ru": "Выбери значение.",
        "prompt_ja": "ねこ",
        "hint_ru": "Это животное.",
        "choices": ["кот", "дом"],
        "accept": ["кот"],
        "accept_partial": [],
        "mastery_eligible": False,
        "schedule_eligible": False,
    }
    selection = LessonSelection(
        mode="lesson",
        unit={"id": "vocab:neko", "common_mistakes": []},
        exercise=exercise,
        skill="recognize",
    )
    try:
        runner._run_exercise(selection, session_id, exercise, 1, 1)
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
        assert not learner.has_successful_skill("vocab:neko", "recognize")
        assert (
            learner.connection.execute(
                "SELECT schedule_enabled FROM cards WHERE content_id = 'vocab:neko'"
            ).fetchone()[0]
            == 0
        )
        assert (
            learner.connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE mastery_eligible = 0"
            ).fetchone()[0]
            == 1
        )
    finally:
        learner.close()


def test_runner_enables_fsrs_when_an_independent_variant_follows_practice_only(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    answers = iter(["кот", "кот"])
    runner = LessonRunner(
        engine=None, learner=learner, input_fn=lambda _: next(answers), output_fn=lambda _: None
    )
    session_id = learner.start_session()
    unit = {"id": "vocab:fixture", "common_mistakes": []}
    practice = {
        "id": "vocab:fixture:choice",
        "kind": "choose_meaning",
        "skill": "recognize",
        "prompt_ru": "Выбери значение.",
        "prompt_ja": "ねこ",
        "choices": ["кот", "дом"],
        "accept": ["кот"],
        "mastery_eligible": False,
        "schedule_eligible": False,
    }
    independent = {
        "id": "vocab:fixture:recall",
        "kind": "ja_to_ru",
        "skill": "recognize",
        "prompt_ru": "Назови значение самостоятельно.",
        "prompt_ja": "ねこ",
        "accept": ["кот"],
        "mastery_eligible": True,
        "schedule_eligible": True,
    }
    try:
        runner._run_exercise(
            LessonSelection("lesson", unit, practice, "recognize"),
            session_id,
            practice,
            1,
            2,
        )
        assert learner.get_card("vocab:fixture", "recognize")["schedule_enabled"] == 0
        runner._run_exercise(
            LessonSelection("lesson", unit, independent, "recognize"),
            session_id,
            independent,
            2,
            2,
        )
        card = learner.get_card("vocab:fixture", "recognize")
        assert card is not None and card["schedule_enabled"] == 1
        assert [
            row["rating"]
            for row in learner.connection.execute("SELECT rating FROM reviews ORDER BY id")
        ] == [3]
    finally:
        learner.close()


def test_runner_introduces_linked_grammar_and_records_grammar_card_separately(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    exercise = {
        "id": "vocab:kao:ex:grammar-write",
        "kind": "ru_to_ja",
        "skill": "write",
        "grammar_pattern_id": "grammar:noun-copula-desu",
        "prompt_ru": "В ответ на вопрос «Что это?» скажи вежливо: «Лицо».",
        "prompt_ja": "",
        "hint_ru": "После существительного поставь です.",
        "accept": ["かおです。"],
        "mastery_eligible": True,
        "schedule_eligible": True,
    }
    unit = {
        "id": "vocab:kao",
        "title_ru": "Лицо",
        "headword": "かお",
        "kana": "かお",
        "meaning_ru": "лицо",
        "explanation_ru": "Именное высказывание с です.",
        "patterns": [],
        "prerequisites": [],
        "common_mistakes": [],
        "metadata": {"publication_status": "draft_unverified"},
    }
    selection = LessonSelection("lesson", unit, exercise, "write", exercises=(exercise,))
    plan = SimpleNamespace(reviews=(), new_units=(selection,))

    class Engine:
        calls = 0

        def plan_lesson(self, **_kwargs):
            self.calls += 1
            return plan if self.calls == 1 else None

    runner = LessonRunner(
        Engine(), learner, input_fn=lambda _: "かおです。", output_fn=lambda _: None
    )
    try:
        assert runner.run_once()
        assert learner.get_grammar_pattern_states() == {
            "grammar:noun-copula-desu": {"recognize": "introduced", "write": "introduced"}
        }
        attempt = learner.connection.execute(
            "SELECT content_id, exercise_id FROM attempts ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert tuple(attempt) == (
            "grammar:noun-copula-desu",
            "vocab:kao:ex:grammar-write",
        )
        assert learner.get_card("grammar:noun-copula-desu", "write") is not None
        assert learner.get_card("vocab:kao", "write") is None
    finally:
        learner.close()


def test_hepburn_is_accepted_only_when_exercise_allows_romaji():
    assert evaluate_answer("ka", ["か"], allow_romaji=True)
    assert evaluate_answer("a", ["а"], allow_romaji=True)
    assert evaluate_answer("ki", ["ки"], allow_romaji=True)
    assert evaluate_answer("ki", ["き"], allow_romaji=True)
    assert evaluate_answer("shi", ["し"], allow_romaji=True)
    assert evaluate_answer("tsu", ["つ"], allow_romaji=True)
    assert evaluate_answer("kyo", ["きょ"], allow_romaji=True)
    assert evaluate_answer("gakkou", ["がっこう"], allow_romaji=True)
    assert evaluate_answer("shin'you", ["しんよう"], allow_romaji=True)
    assert evaluate_answer("kyō", ["きょう"], allow_romaji=True)
    assert evaluate_answer("ki", ["ка"], allow_romaji=True) is False


def test_kana_transcription_accepts_latin_hepburn_and_cyrillic_approximations():
    for answer in ("あお", "ao", "ао"):
        assert evaluate_answer(answer, ["あお"], allow_romaji=True)
    assert evaluate_answer("shiawase", ["しあわせ"], allow_romaji=True)
    assert evaluate_answer("шиавасэ", ["しあわせ"], allow_romaji=True)
    assert not evaluate_answer("ka", ["か"])


@pytest.mark.parametrize(
    ("romaji", "kana"),
    [
        ("shin'you", "しんよう"),
        ("kan'i", "かんい"),
        ("gakkou", "がっこう"),
        ("Tōkyō", "とうきょう"),
        ("ryokō", "りょこう"),
        ("matcha", "まっちゃ"),
        ("konnichiwa", "こんにちは"),
        ("konbanwa", "こんばんは"),
    ],
)
def test_hepburn_long_vowels_apostrophes_and_gemination(romaji, kana):
    assert evaluate_answer(romaji, [kana], allow_romaji=True)


@pytest.mark.parametrize("romaji", ["konnnichiha", "kyaa!", "shii?", "abcxyz"])
def test_hepburn_rejects_unrecognized_or_punctuated_sequences(romaji):
    assert not evaluate_answer(romaji, ["こんにちは"], allow_romaji=True)


def test_mistake_classification_uses_explicit_answer_patterns_only():
    common_mistakes = [
        {"tag": "reading", "match": ["い", "お"]},
        {"tag": "script", "match": ["カタカナ"]},
    ]
    assert classify_mistake_tag(common_mistakes, "い") == "reading"
    assert classify_mistake_tag(common_mistakes, "カタカナ") == "script"
    assert classify_mistake_tag(common_mistakes, "неизвестный ответ") == "unclassified"
    assert classify_mistake_tag(common_mistakes, "это не дерево") == "unclassified"


def test_error_shows_hint_but_does_not_prompt_an_immediate_retry(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    output = []
    answers = iter(["неверно"])
    runner = LessonRunner(
        engine=None,
        learner=learner,
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )
    session_id = learner.start_session()
    selection = LessonSelection(
        mode="lesson",
        unit={"id": "kana:a"},
        exercise={
            "id": "kana:a:ex:write",
            "kind": "sound_ru_to_kana",
            "prompt_ru": "Запиши знак для звука а",
            "prompt_ja": "",
            "hint_ru": "Вспомни первый знак ряда.",
            "accept": ["あ"],
        },
        skill="write",
    )

    try:
        runner._run_exercise(selection, session_id, selection.exercise, 1, 1)
        attempts = learner.connection.execute(
            "SELECT outcome, hint_level, revealed, duration_ms FROM attempts ORDER BY id"
        ).fetchall()
        assert [(row["outcome"], row["hint_level"], row["revealed"]) for row in attempts] == [
            ("incorrect", 1, 0),
        ]
        assert all(row["duration_ms"] is not None for row in attempts)
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
        assert (
            learner.connection.execute("SELECT tag FROM mistakes ORDER BY id LIMIT 1").fetchone()[
                "tag"
            ]
            == "unclassified"
        )
        assert not learner.has_successful_skill("kana:a", "write")
        assert any("не повторяем это задание сразу" in line.casefold() for line in output)
    finally:
        learner.close()


def test_failed_exercise_returns_after_two_other_exercises_and_updates_fsrs_on_delayed_success(
    tmp_path,
):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    output: list[str] = []
    exercises = [
        {
            "id": f"kana:a:ex:{index}",
            "kind": "sound_ru_to_kana",
            "skill": "write",
            "prompt_ru": f"Запиши знак {index}.",
            "prompt_ja": "",
            "hint_ru": "Вспомни знак.",
            "accept": ["あ"],
            "accept_partial": [],
            "choices": [],
        }
        for index in range(4)
    ]
    unit = {
        "id": "kana:a",
        "metadata": {"publication_status": "published"},
        "title_ru": "Знак あ",
        "headword": "あ",
        "kana": "あ",
        "meaning_ru": "звук а",
        "explanation_ru": "Знак хираганы.",
        "patterns": [],
        "prerequisites": [],
        "common_mistakes": [],
    }
    selection = LessonSelection(
        mode="lesson", unit=unit, exercise=exercises[0], skill="write", exercises=tuple(exercises)
    )
    plan = SimpleNamespace(reviews=(), new_units=(selection,))

    class Engine:
        calls = 0

        def plan_lesson(self, **_kwargs):
            self.calls += 1
            return plan if self.calls == 1 else None

    answers = iter(["неверно", "あ", "あ", "あ", "あ"])
    runner = LessonRunner(
        Engine(), learner, input_fn=lambda _: next(answers), output_fn=output.append
    )
    try:
        assert runner.run_once()
        attempts = learner.connection.execute(
            "SELECT exercise_id, outcome, hint_level FROM attempts ORDER BY id"
        ).fetchall()
        assert len(attempts) == 5
        assert [row["exercise_id"] for row in attempts] == [
            exercises[0]["id"],
            exercises[1]["id"],
            exercises[2]["id"],
            exercises[0]["id"],
            exercises[3]["id"],
        ]
        assert [row["hint_level"] for row in attempts] == [1, 0, 0, 1, 0]
        reviews = learner.connection.execute("SELECT rating FROM reviews ORDER BY id").fetchall()
        assert [row["rating"] for row in reviews] == [1, 2]
        assert not learner.has_successful_skill("kana:a", "write")
        assert not learner.has_successful_exercise("kana:a", exercises[0]["id"], "write")
        performance = learner.get_session_performance(
            learner.connection.execute(
                "SELECT id FROM learning_sessions ORDER BY started_at DESC LIMIT 1"
            ).fetchone()[0]
        )
        assert performance["assisted_correct"] == 1
        deferred_position = next(
            index for index, line in enumerate(output) if "ОТЛОЖЕННОЕ ПОВТОРЕНИЕ" in line
        )
        second_other_task_position = max(
            index for index, line in enumerate(output) if "Задание 3/4" in line
        )
        fourth_task_position = max(
            index for index, line in enumerate(output) if "Задание 4/4" in line
        )
        assert deferred_position > second_other_task_position
        assert deferred_position < fourth_task_position
    finally:
        learner.close()


def test_failed_delayed_retry_advances_to_second_hint_without_revealing_answer(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    exercises = tuple(
        {
            "id": f"kana:a:ex:{index}",
            "kind": "sound_ru_to_kana",
            "skill": "write",
            "prompt_ru": "Запиши знак.",
            "prompt_ja": "",
            "hint_ru": "Вспомни первый знак.",
            "accept": ["あ"],
            "accept_partial": [],
            "choices": [],
            "mastery_eligible": True,
            "schedule_eligible": True,
        }
        for index in range(4)
    )
    unit = {
        "id": "kana:a",
        "title_ru": "Хирагана あ",
        "headword": "あ",
        "kana": "あ",
        "meaning_ru": "звук а",
        "explanation_ru": "Первый знак хираганы.",
        "patterns": [],
        "prerequisites": [],
        "common_mistakes": [],
        "metadata": {"publication_status": "published"},
    }
    selection = LessonSelection(
        mode="lesson", unit=unit, exercise=exercises[0], skill="write", exercises=exercises
    )
    plan = SimpleNamespace(reviews=(), new_units=(selection,))

    class Engine:
        calls = 0

        def plan_lesson(self, **_kwargs):
            self.calls += 1
            return plan if self.calls == 1 else None

    output: list[str] = []
    answers = iter(["ошибка", "あ", "あ", "ошибка", "あ"])
    runner = LessonRunner(
        Engine(), learner, input_fn=lambda _: next(answers), output_fn=output.append
    )
    try:
        assert runner.run_once()
        delayed = learner.connection.execute(
            """SELECT outcome, hint_level, revealed FROM attempts
               WHERE exercise_id = ? ORDER BY id DESC LIMIT 1""",
            (exercises[0]["id"],),
        ).fetchone()
        assert tuple(delayed) == ("incorrect", 2, 0)
        ratings = learner.connection.execute("SELECT rating FROM reviews ORDER BY id").fetchall()
        assert [row["rating"] for row in ratings] == [1, 1]
        assert not learner.has_successful_skill("kana:a", "write")
        assert any("Подсказка 2:" in line for line in output)
        assert not any("Ответ: あ" in line for line in output)
        summary = learner.connection.execute(
            "SELECT summary FROM learning_sessions ORDER BY started_at DESC LIMIT 1"
        ).fetchone()[0]
        assert "deferred_pending=1" in summary
    finally:
        learner.close()


def test_failed_due_review_is_deferred_until_after_new_practice(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    setup_session = learner.start_session()
    learner.record_attempt(
        session_id=setup_session,
        content_id="kana:a",
        exercise_id="kana:a:ex:write",
        skill="write",
        prompt="Запиши знак.",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    learner.record_attempt(
        session_id=setup_session,
        content_id="kana:e",
        exercise_id="kana:e:ex:write",
        skill="write",
        prompt="Запиши знак.",
        answer="え",
        outcome="correct",
        schedule_rating=3,
    )
    learner.finish_session(setup_session, summary="seed review card")
    card = learner.get_card("kana:a", "write")
    assert card is not None
    second_card = learner.get_card("kana:e", "write")
    assert second_card is not None

    review_exercise = {
        "id": "kana:a:ex:write",
        "kind": "sound_ru_to_kana",
        "skill": "write",
        "prompt_ru": "Запиши знак あ.",
        "prompt_ja": "",
        "hint_ru": "Вспомни первый гласный.",
        "accept": ["あ"],
        "accept_partial": [],
        "choices": [],
    }
    review_unit = {
        "id": "kana:a",
        "metadata": {"publication_status": "published"},
        "title_ru": "Знак あ",
        "headword": "あ",
        "kana": "あ",
        "meaning_ru": "звук а",
        "explanation_ru": "Знак хираганы.",
        "patterns": [],
        "prerequisites": [],
        "common_mistakes": [],
    }
    review = LessonSelection(
        mode="review",
        unit=review_unit,
        exercise=review_exercise,
        skill="write",
        exercises=(review_exercise,),
        card_id=card["id"],
    )
    second_review_exercise = {
        "id": "kana:e:ex:write",
        "kind": "sound_ru_to_kana",
        "skill": "write",
        "prompt_ru": "Запиши знак え.",
        "prompt_ja": "",
        "hint_ru": "",
        "accept": ["え"],
        "accept_partial": [],
        "choices": [],
    }
    second_review = LessonSelection(
        mode="review",
        unit={**review_unit, "id": "kana:e", "headword": "え", "kana": "え"},
        exercise=second_review_exercise,
        skill="write",
        exercises=(second_review_exercise,),
        card_id=second_card["id"],
    )
    new_exercises = tuple(
        {
            "id": f"kana:i:ex:{index}",
            "kind": "sound_ru_to_kana",
            "skill": "write",
            "prompt_ru": "Запиши знак い.",
            "prompt_ja": "",
            "hint_ru": "Вспомни второй гласный.",
            "accept": ["い"],
            "accept_partial": [],
            "choices": [],
        }
        for index in range(2)
    )
    new_unit = {
        "id": "kana:i",
        "metadata": {"publication_status": "published"},
        "title_ru": "Знак い",
        "headword": "い",
        "kana": "い",
        "meaning_ru": "звук и",
        "explanation_ru": "Следующий гласный знак.",
        "patterns": [],
        "prerequisites": [],
        "common_mistakes": [],
    }
    new_selection = LessonSelection(
        mode="lesson",
        unit=new_unit,
        exercise=new_exercises[0],
        skill="write",
        exercises=new_exercises,
    )
    plan = SimpleNamespace(reviews=(review, second_review), new_units=(new_selection,))

    class Engine:
        calls = 0

        def plan_lesson(self, **_kwargs):
            self.calls += 1
            return plan if self.calls == 1 else None

    output: list[str] = []
    answers = iter(["неверно", "え", "い", "い", "あ"])
    runner = LessonRunner(
        Engine(), learner, input_fn=lambda _: next(answers), output_fn=output.append
    )
    try:
        assert runner.run_once()
        attempts = learner.connection.execute(
            "SELECT exercise_id, outcome, hint_level FROM attempts "
            "WHERE session_id != ? ORDER BY id",
            (setup_session,),
        ).fetchall()
        assert [row["exercise_id"] for row in attempts] == [
            "kana:a:ex:write",
            "kana:e:ex:write",
            "kana:i:ex:0",
            "kana:i:ex:1",
            "kana:a:ex:write",
        ]
        assert [row["hint_level"] for row in attempts] == [1, 0, 0, 0, 1]
        deferred_position = next(
            index for index, line in enumerate(output) if "ОТЛОЖЕННОЕ ПОВТОРЕНИЕ" in line
        )
        last_new_task_position = max(
            index for index, line in enumerate(output) if "Задание 2/4" in line
        )
        assert deferred_position > last_new_task_position
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 6
    finally:
        learner.close()


def test_first_try_response_duration_is_recorded_in_fsrs_review(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    runner = LessonRunner(
        engine=None,
        learner=learner,
        input_fn=lambda _: "あ",
        output_fn=lambda _: None,
    )
    session_id = learner.start_session()
    selection = LessonSelection(
        mode="lesson",
        unit={"id": "kana:a"},
        exercise={
            "id": "kana:a:ex:write",
            "kind": "sound_ru_to_kana",
            "prompt_ru": "Запиши знак для звука а",
            "prompt_ja": "",
            "hint_ru": "",
            "accept": ["あ"],
        },
        skill="write",
    )

    try:
        runner._run_exercise(selection, session_id, selection.exercise, 1, 1)
        review = learner.connection.execute(
            "SELECT duration_ms, rating FROM reviews ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert review is not None and review["duration_ms"] is not None
        assert review["rating"] == 3
        attempt = learner.connection.execute(
            "SELECT duration_ms FROM attempts ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert attempt is not None and attempt["duration_ms"] is not None
    finally:
        learner.close()


@pytest.mark.parametrize(("elapsed_ms", "expected_rating"), [(2_000, 4), (3_000, 4), (5_000, 3)])
def test_fast_unassisted_due_review_uses_easy_but_slow_review_uses_good(
    tmp_path, monkeypatch, elapsed_ms, expected_rating
):
    import japanese_sensei.lesson_runner as runner_module

    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        exercise_id="kana:a:ex:write",
        skill="write",
        prompt="Запиши あ",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
        duration_ms=5_000,
        mastery_eligible=True,
    )
    learner.connection.execute(
        "UPDATE cards SET due = '2000-01-01T00:00:00+00:00' "
        "WHERE content_id IN ('kana:a', 'kana:e')"
    )
    learner.connection.commit()
    clock = iter((10.0, 10.0 + elapsed_ms / 1000))
    monkeypatch.setattr(runner_module.time, "perf_counter", lambda: next(clock))
    runner = LessonRunner(
        engine=None, learner=learner, input_fn=lambda _: "あ", output_fn=lambda _: None
    )
    exercise = {
        "id": "kana:a:ex:write",
        "kind": "sound_ru_to_kana",
        "prompt_ru": "Запиши знак для звука а",
        "prompt_ja": "",
        "hint_ru": "",
        "accept": ["あ"],
        "mastery_eligible": True,
        "schedule_eligible": True,
    }
    selection = LessonSelection(
        mode="review",
        unit={"id": "kana:a", "common_mistakes": []},
        exercise=exercise,
        skill="write",
        card_id=1,
    )

    try:
        runner._run_exercise(selection, session_id, exercise, 1, 1)
        review = learner.connection.execute(
            "SELECT duration_ms, rating FROM reviews ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert review["duration_ms"] == elapsed_ms
        assert review["rating"] == expected_rating
    finally:
        learner.close()


def test_model_judged_correct_answer_does_not_establish_verified_mastery(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    unit = {
        "id": "grammar:free-text",
        "level": "A0",
        "headword": "ねこ",
        "kana": "ねこ",
        "tts": "ねこ",
        "explanation_ru": "Слово из текущего урока.",
        "prerequisites": [],
        "patterns": [{"ja": "ねこ", "kana": "ねこ", "ru": "кот"}],
    }
    engine = SimpleNamespace(content=SimpleNamespace(get_unit=lambda _: unit))
    output: list[str] = []
    runner = LessonRunner(
        engine,
        learner,
        output_fn=output.append,
        model_gateway=object(),
        model_name="test-model",
    )
    runner._request_feedback = lambda *args: ModelFeedback(
        outcome="correct",
        tag=None,
        detail="model-judged",
        corrected_ja="",
        explanation_ru="Ответ принят предварительно.",
        attempts=1,
        fallback_used=False,
        metrics={},
    )
    session_id = learner.start_session()
    selection = LessonSelection(
        mode="lesson",
        unit=unit,
        exercise={
            "id": "grammar:free-text:ex:answer",
            "kind": "free_text",
            "prompt_ru": "Составь ответ.",
            "prompt_ja": "",
            "accept": [],
            "hint_ru": "",
        },
        skill="recall",
    )

    try:
        runner._run_free_text_exercise(
            selection,
            session_id,
            selection.exercise,
            "Составь ответ.",
            "ねこです",
            "recall",
            None,
            1_000,
        )
        attempt = learner.connection.execute(
            "SELECT outcome, checked_by FROM attempts ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert tuple(attempt) == ("correct", "model")
        assert learner.has_successful_exercise(
            "grammar:free-text", "grammar:free-text:ex:answer", "recall"
        )
        assert not learner.has_successful_skill("grammar:free-text", "recall")
        assert learner.get_recent_skill_performance() == {"recall": (0, 1)}
        performance = learner.get_session_performance(session_id)
        assert performance["correct"] == 0
        assert performance["model_correct"] == 1
        assert any("ОЦЕНКА МОДЕЛИ" in line for line in output)
    finally:
        learner.close()


def test_choice_exercise_displays_options_and_records_the_selected_number(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    output: list[str] = []
    session_id = learner.start_session()
    exercise_id = "vocab:neko:ex:choose-meaning"
    choices = ["дом", "кот", "дерево"]
    ordered_choices = _ordered_choices(choices, session_id, exercise_id)
    runner = LessonRunner(
        engine=None,
        learner=learner,
        input_fn=lambda _: str(ordered_choices.index("кот") + 1),
        output_fn=output.append,
    )
    unit = {"id": "vocab:neko"}
    exercise = {
        "id": exercise_id,
        "kind": "choose_meaning",
        "skill": "recognize",
        "prompt_ru": "Выбери значение.",
        "prompt_ja": "ねこ",
        "hint_ru": "",
        "choices": choices,
        "accept": ["кот"],
        "accept_partial": [],
    }
    selection = LessonSelection("lesson", unit, exercise, "recognize")

    try:
        runner._run_exercise(selection, session_id, exercise, 1, 1)
        displayed_choices = [line for line in output if line[:2] in {"1)", "2)", "3)"}]
        assert displayed_choices == [
            f"{index}) {choice}" for index, choice in enumerate(ordered_choices, start=1)
        ]
        attempt = learner.connection.execute(
            """SELECT a.answer, a.outcome, c.skill
               FROM attempts AS a JOIN cards AS c ON c.id = a.card_id
               ORDER BY a.id DESC LIMIT 1"""
        ).fetchone()
        assert tuple(attempt) == ("кот", "correct", "recognize")
    finally:
        learner.close()


def test_choice_order_is_stable_within_a_session_and_changes_between_sessions():
    choices = ["а", "и", "у"]
    first = _ordered_choices(choices, "session-one", "kana:a:identify")
    repeated = _ordered_choices(choices, "session-one", "kana:a:identify")
    permutations = {
        tuple(_ordered_choices(choices, f"session-{index}", "kana:a:identify"))
        for index in range(10)
    }

    assert first == repeated
    assert len(permutations) > 1
    assert sorted(first) == sorted(choices)


def test_model_context_contains_profile_memory_and_aggregated_learning_signals(tmp_path):
    learner = LearnerStore(Database(tmp_path / "learner.sqlite"))
    try:
        learner.update_profile(
            display_name="Тестовый ученик",
            current_level="A0",
            long_term_goal="JLPT N2",
            preferences={"reply_length": "short"},
        )
        learner.add_memory_note(
            category="teaching_strategy",
            title="Темп объяснений",
            content="Для слова がくせい объяснять по одному новому факту.",
            importance=5,
            tags=["A0", "pace"],
        )
        learner.ensure_card("vocab:student", "recognize")
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="vocab:student",
            skill="write",
            prompt="Запиши слово",
            answer="wrong answer",
            outcome="incorrect",
            mistake_tag="reading",
            mistake_detail="Kana reading mismatch",
        )

        runner = LessonRunner(engine=None, learner=learner)
        context = runner._learner_prompt_context({"headword": "がくせい", "title_ru": "Студент"})

        assert context["profile"]["display_name"] == "Тестовый ученик"
        assert context["profile"]["long_term_goal"] == "JLPT N2"
        assert context["due_card_skills"] == {"recognize": 1}
        assert context["recent_error_tags"] == [{"tag": "reading", "count": 1}]
        assert context["skill_performance"] == {"write": {"correct": 0, "total": 1}}
        assert context["memory_notes"][0]["title"] == "Темп объяснений"
        assert all("wrong answer" not in str(value) for value in context.values())
    finally:
        learner.close()
