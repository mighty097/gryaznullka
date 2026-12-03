from __future__ import annotations

import sqlite3

from japanese_sensei.cli import main
from japanese_sensei.content_builder import build_content


def _content_database(tmp_path):
    root = tmp_path / "levels"
    source = root / "a0"
    source.mkdir(parents=True)
    (source / "kana-a.yaml").write_text(
        """id: kana:a
type: kana
level: A0
title_ru: Хирагана あ
explanation_ru: Первый знак.
headword: あ
meaning_ru: звук а
kana: あ
tts: あ
module:
  id: a0-vowels
  title_ru: Гласные
  level_rank: 0
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: あ
    kana: あ
    tts: あ
    ru: Знак хираганы для звука а.
    checked: {cloud: false, native: false}
exercises:
  - kind: sound_ru_to_kana
    prompt_ru: Запиши знак хираганы для звука «а».
    accept: [あ]
  - kind: kana_to_sound_ru
    prompt_ja: あ
    prompt_ru: Какой звук передаёт этот знак?
    accept: [а]
  - kind: identify_kana
    prompt_ru: Назови знак хираганы для звука «а».
    accept: [あ]
  - kind: copy_kana
    prompt_ru: Перепиши знак, который обозначает звук «а».
    accept: [あ]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    database = tmp_path / "content.sqlite"
    build_content(root, database)
    return database


def _two_unit_content_database(tmp_path):
    root = tmp_path / "levels"
    source = root / "a0"
    source.mkdir(parents=True)
    for unit_id, kana, sound, position in (
        ("kana:a", "あ", "а", 10),
        ("kana:i", "い", "и", 20),
    ):
        (source / f"{kana}.yaml").write_text(
            f"""id: {unit_id}
type: kana
level: A0
title_ru: Знак {kana}
explanation_ru: Учебный знак.
headword: {kana}
meaning_ru: звук {sound}
kana: {kana}
tts: {kana}
module:
  id: a0-vowels
  title_ru: Гласные
  level_rank: 0
  sequence: 10
  position: {position}
prerequisites: []
patterns:
  - ja: {kana}
    kana: {kana}
    tts: {kana}
    ru: Знак.
    checked: {{cloud: false, native: false}}
exercises:
  - id: {unit_id}:ex:recognize
    kind: kana_to_sound_ru
    prompt_ja: {kana}
    prompt_ru: Назови звук.
    accept: [{sound}]
  - id: {unit_id}:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [{kana}]
  - id: {unit_id}:ex:recall
    kind: identify_kana
    prompt_ru: Назови знак.
    accept: [{kana}]
  - id: {unit_id}:ex:copy
    kind: copy_kana
    prompt_ru: Перепиши знак.
    accept: [{kana}]
metadata:
  publication_status: draft_unverified
""",
            encoding="utf-8",
        )
    database = tmp_path / "content.sqlite"
    build_content(root, database)
    return database


def _error_review_content_database(tmp_path):
    root = tmp_path / "levels"
    source = root / "a0"
    source.mkdir(parents=True)
    (source / "kana-a.yaml").write_text(
        """id: kana:a
type: kana
level: A0
title_ru: Знак あ
explanation_ru: Учебный знак.
headword: あ
meaning_ru: звук а
kana: あ
tts: あ
module:
  id: a0-kana
  title_ru: Хирагана
  level_rank: 0
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: あ
    kana: あ
    tts: あ
    ru: Знак.
    checked: {cloud: false, native: false}
common_mistakes:
  - wrong: Путает звучание знака.
    why_ru: Вспомни, какой звук обозначает знак あ.
    tag: reading
  - wrong: Записывает другой знак.
    why_ru: Сверь форму знака с образцом あ.
    tag: script
exercises:
  - id: kana:a:ex:read
    kind: kana_to_sound_ru
    prompt_ja: あ
    prompt_ru: Назови звук.
    accept: [а]
  - id: kana:a:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [あ]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    database = tmp_path / "content.sqlite"
    build_content(root, database)
    return database


def test_lesson_hides_unverified_content_by_default(tmp_path):
    content_db = _content_database(tmp_path)
    output: list[str] = []

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(tmp_path / "learner.sqlite"),
        ],
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("нет доступных опубликованных материалов" in line for line in output)
    assert not any("Хирагана あ" in line for line in output)


def test_interactive_draft_lesson_records_attempt_and_fsrs_review(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []
    answers = iter(["あ", "а", "あ", "あ"])

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("ЧЕРНОВИК, НЕ ПРОВЕРЕНО" in line for line in output)
    assert "Верно." in output
    connection = sqlite3.connect(learner_db)
    try:
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 4
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 3
        assert connection.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 3
    finally:
        connection.close()


def test_wrong_answer_gets_one_correction_and_retry_can_unlock_next_unit(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []
    answers = iter(["い", "あ", "а", "あ", "あ"])

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Допустимый ответ: あ" in line for line in output)
    assert any("Записал успешную попытку" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE outcome = 'correct'"
            ).fetchone()[0]
            == 4
        )
        assert connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 3
        retry_rating = connection.execute(
            """SELECT reviews.rating FROM reviews
               JOIN cards ON cards.id = reviews.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'"""
        ).fetchone()[0]
        assert retry_rating == 2
    finally:
        connection.close()


def test_due_review_is_scheduled_once_from_final_retry_answer(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        exercise_id="kana:a:ex:write",
        skill="write",
        prompt="Запиши знак",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    learner.finish_session(session_id)
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = 'kana:a' AND skill = 'write'",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    database.close()

    output: list[str] = []
    answers = iter(["い", "あ"])
    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    connection = sqlite3.connect(learner_db)
    try:
        ratings = connection.execute(
            """SELECT rating FROM reviews
               JOIN cards ON cards.id = reviews.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'
               ORDER BY reviews.id"""
        ).fetchall()
        assert [row[0] for row in ratings] == [3, 2]
        outcomes = connection.execute(
            """SELECT outcome FROM attempts
               JOIN cards ON cards.id = attempts.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'
               ORDER BY attempts.id"""
        ).fetchall()
        assert [row[0] for row in outcomes] == ["correct", "incorrect", "correct"]
    finally:
        connection.close()


def test_due_review_correct_first_answer_records_one_good_review(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        exercise_id="kana:a:ex:write",
        skill="write",
        prompt="Запиши знак",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    learner.finish_session(session_id)
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = 'kana:a' AND skill = 'write'",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    database.close()

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: "あ",
        output_fn=lambda _: None,
    )

    assert exit_code == 0
    connection = sqlite3.connect(learner_db)
    try:
        ratings = connection.execute(
            """SELECT rating FROM reviews
               JOIN cards ON cards.id = reviews.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'
               ORDER BY reviews.id"""
        ).fetchall()
        assert [row[0] for row in ratings] == [3, 3]
    finally:
        connection.close()


def test_due_review_incorrect_retry_records_one_again_review(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        exercise_id="kana:a:ex:write",
        skill="write",
        prompt="Запиши знак",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    learner.finish_session(session_id)
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = 'kana:a' AND skill = 'write'",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    database.close()

    answers = iter(["い", "う"])
    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=lambda _: None,
    )

    assert exit_code == 0
    connection = sqlite3.connect(learner_db)
    try:
        ratings = connection.execute(
            """SELECT rating FROM reviews
               JOIN cards ON cards.id = reviews.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'
               ORDER BY reviews.id"""
        ).fetchall()
        assert [row[0] for row in ratings] == [3, 1]
    finally:
        connection.close()


def test_three_due_cards_are_a_warmup_before_a_new_unit(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _two_unit_content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    for skill, answer in (("recognize", "а"), ("write", "あ"), ("recall", "あ")):
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            skill=skill,
            prompt="Повторение",
            answer=answer,
            outcome="correct",
            schedule_rating=3,
        )
    learner.finish_session(session_id)
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = 'kana:a'",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    database.close()

    output: list[str] = []
    answers = iter(["а", "あ", "あ", "wrong", "и", "い", "い", "い"])
    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("карточки разминки: 3" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 11
        summary = connection.execute(
            """SELECT summary FROM learning_sessions WHERE session_type = 'lesson'
               ORDER BY started_at DESC LIMIT 1"""
        ).fetchone()[0]
        assert "units=kana:i" in summary
        assert "reviews=1,2,3" in summary
        assert "exercises=4" in summary
        memory_note = connection.execute(
            """SELECT content, source_session_id FROM memory_notes
               ORDER BY created_at DESC LIMIT 1"""
        ).fetchone()
        assert memory_note is not None
        assert (
            memory_note[1]
            == connection.execute(
                """SELECT id FROM learning_sessions
               WHERE session_type = 'lesson' ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()[0]
        )
        assert "Попыток: 8; верно: 7; с ошибкой: 1." in memory_note[0]
        assert "Слабое место: reading; ошибок с этим тегом: 1." in memory_note[0]
    finally:
        connection.close()


def test_review_errors_cli_repeats_two_top_tags_without_fsrs_scheduling(tmp_path):
    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _error_review_content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    for tag, exercise_id, skill in (
        ("reading", "kana:a:ex:read", "recognize"),
        ("script", "kana:a:ex:write", "write"),
        ("reading", "kana:a:ex:read", "recognize"),
    ):
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id=exercise_id,
            skill=skill,
            prompt="Проверка",
            answer="неверно",
            outcome="incorrect",
            mistake_tag=tag,
            mistake_detail="Ошибка в упражнении.",
        )
    learner.finish_session(session_id)
    database.close()

    output: list[str] = []
    answers = iter(["а", "あ"])
    exit_code = main(
        [
            "review-errors",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("РАЗБОР ОШИБКИ: reading" in line for line in output)
    assert any("РАЗБОР ОШИБКИ: script" in line for line in output)
    assert any("Вспомни, какой звук обозначает знак あ." in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 5
        assert connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0] == 3
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
        summary = connection.execute(
            """SELECT summary FROM learning_sessions
               ORDER BY started_at DESC LIMIT 1"""
        ).fetchone()[0]
        assert summary == "error_review:tags=reading,script;exercises=2"
    finally:
        connection.close()


def test_profile_and_memory_note_commands(tmp_path):
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []

    assert (
        main(
            [
                "profile",
                "set",
                "--learner-db",
                str(learner_db),
                "--name",
                "Тестовый ученик",
                "--goal",
                "JLPT N2",
                "--preferences-json",
                '{"lesson_length":"short"}',
            ],
            output_fn=output.append,
        )
        == 0
    )
    assert (
        main(
            ["profile", "show", "--learner-db", str(learner_db)],
            output_fn=output.append,
        )
        == 0
    )
    assert (
        main(
            [
                "note",
                "add",
                "--learner-db",
                str(learner_db),
                "--category",
                "teaching_strategy",
                "--title",
                "Темп хираганы",
                "--content",
                "Объяснять по одному новому факту.",
                "--importance",
                "5",
                "--tag",
                "A0",
            ],
            output_fn=output.append,
        )
        == 0
    )
    assert (
        main(
            [
                "note",
                "search",
                "--learner-db",
                str(learner_db),
                "--query",
                "хираганы",
            ],
            output_fn=output.append,
        )
        == 0
    )

    assert any("Профиль сохранён" in line for line in output)
    assert any("Тестовый ученик" in line for line in output)
    assert any("JLPT N2" in line for line in output)
    assert any('"lesson_length": "short"' in line for line in output)
    assert any("Заметка сохранена" in line for line in output)
    assert any("Темп хираганы" in line for line in output)


def test_lesson_uses_profile_level_when_cli_level_is_not_supplied(tmp_path):
    from japanese_sensei import Database, LearnerStore

    source = tmp_path / "levels" / "n5"
    source.mkdir(parents=True)
    (source / "n5-marker.yaml").write_text(
        """id: n5:marker
type: kana
level: N5
title_ru: Маркер уровня N5
explanation_ru: Проверка выбора уровня из профиля.
headword: あ
meaning_ru: знак
kana: あ
tts: あ
module:
  id: n5-module
  title_ru: N5
  level_rank: 4
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: あ
    kana: あ
    tts: あ
    ru: Знак.
    checked: {cloud: false, native: false}
exercises:
  - id: n5:marker:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [あ]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)
    learner_db = tmp_path / "learner.sqlite"
    learner = LearnerStore(Database(learner_db))
    learner.update_profile(current_level="N5")
    learner.close()

    output: list[str] = []
    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=lambda _: "あ",
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Маркер уровня N5" in line for line in output)
