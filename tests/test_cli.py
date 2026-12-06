from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from japanese_sensei.cli import default_data_dir, main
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
common_mistakes:
  - wrong: Путает звук знака.
    why_ru: Сверь звук с образцом.
    tag: reading
    match: [и, о]
patterns:
  - ja: あ
    kana: あ
    tts: あ
    ru: Знак хираганы для звука а.
    checked: {cloud: false, native: false}
exercises:
  - id: kana:a:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак хираганы для звука «а».
    accept: [あ]
  - id: kana:a:ex:recognize
    kind: kana_to_sound_ru
    prompt_ja: あ
    prompt_ru: Какой звук передаёт этот знак?
    accept: [а]
  - id: kana:a:ex:identify
    kind: identify_kana
    prompt_ru: Назови знак хираганы для звука «а».
    accept: [あ]
  - id: kana:a:ex:copy
    kind: copy_kana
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
  id: {"a0-vowels" if unit_id == "kana:a" else "a0-vowels-next"}
  title_ru: Гласные
  level_rank: 0
  sequence: {10 if unit_id == "kana:a" else 20}
  position: {position}
prerequisites: {["kana:a"] if unit_id == "kana:i" else []}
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


def _seed_all_kana_a_exercises(learner, session_id):
    for exercise_id, skill, answer in (
        ("kana:a:ex:write", "write", "あ"),
        ("kana:a:ex:recognize", "recognize", "а"),
        ("kana:a:ex:identify", "recall", "あ"),
        ("kana:a:ex:copy", "write", "あ"),
    ):
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id=exercise_id,
            skill=skill,
            prompt="Задание",
            answer=answer,
            outcome="correct",
            schedule_rating=3,
        )


def _promote_cards_to_spaced_review(learner, content_id):
    now = datetime.now(UTC)
    cards = learner.connection.execute(
        "SELECT * FROM cards WHERE content_id = ? ORDER BY id", (content_id,)
    ).fetchall()
    for card in cards:
        payload = json.loads(card["fsrs_json"])
        payload["card"].update(
            state=2,
            due=(now + timedelta(days=2)).isoformat(),
            last_review=now.isoformat(),
        )
        attempt_id = learner.connection.execute(
            "SELECT id FROM attempts WHERE card_id = ? ORDER BY id DESC LIMIT 1",
            (card["id"],),
        ).fetchone()["id"]
        with learner.connection:
            learner.connection.execute(
                "UPDATE cards SET fsrs_json = ? WHERE id = ?",
                (json.dumps(payload), card["id"]),
            )
            learner.connection.execute(
                "UPDATE reviews SET reviewed_at = ? WHERE card_id = ?",
                ((now - timedelta(days=2)).isoformat(), card["id"]),
            )
            learner.connection.execute(
                """INSERT INTO reviews(card_id, attempt_id, rating, reviewed_at)
                   VALUES (?, ?, 3, ?)""",
                (card["id"], attempt_id, now.isoformat()),
            )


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


def test_content_reader_exposes_derived_kana_answer_mode(tmp_path):
    from japanese_sensei.content_reader import ContentRepository

    content_db = _content_database(tmp_path)
    with ContentRepository(content_db) as content:
        exercises = content.list_exercises("kana:a")
    write_exercise = next(item for item in exercises if item["kind"] == "sound_ru_to_kana")
    assert write_exercise["answer_mode"] == "kana_transcription"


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
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 3
    finally:
        connection.close()


def test_wrong_answer_retry_is_not_treated_as_unassisted_success(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []
    answers = iter(["и", "а", "あ", "あ", "あ"])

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
    assert any("не повторяем это задание сразу" in line.casefold() for line in output)
    assert not any("Допустимый ответ: あ" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE outcome = 'correct'"
            ).fetchone()[0]
            == 4
        )
        assert connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0] == 1
        assert connection.execute("SELECT tag FROM mistakes").fetchone()[0] == "reading"
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 3
        delayed = connection.execute(
            """SELECT outcome, hint_level, revealed FROM attempts
               WHERE content_id = 'kana:a' AND exercise_id = 'kana:a:ex:write'
               ORDER BY id DESC LIMIT 1"""
        ).fetchone()
        assert delayed == ("correct", 1, 0)
    finally:
        connection.close()


def test_due_review_error_without_two_following_tasks_is_not_retried_immediately(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    _seed_all_kana_a_exercises(learner, session_id)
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
        input_fn=lambda _: next(answers, "あ"),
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
        assert [row[0] for row in ratings] == [3, 3, 1]
        outcomes = connection.execute(
            """SELECT outcome FROM attempts
               JOIN cards ON cards.id = attempts.card_id
               WHERE cards.content_id = 'kana:a' AND cards.skill = 'write'
               ORDER BY attempts.id"""
        ).fetchall()
        assert [row[0] for row in outcomes] == ["correct", "correct", "incorrect"]
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE hint_level > 0 OR revealed = 1"
            ).fetchone()[0]
            == 1
        )
        summary = connection.execute(
            "SELECT summary FROM learning_sessions ORDER BY rowid DESC LIMIT 1"
        ).fetchone()[0]
        assert "deferred_pending=1;deferred_next=fsrs" in summary
    finally:
        connection.close()


def test_due_review_fast_correct_first_answer_records_easy_review(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    _seed_all_kana_a_exercises(learner, session_id)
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
        assert [row[0] for row in ratings] == [3, 3, 4]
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
    _seed_all_kana_a_exercises(learner, session_id)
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
        input_fn=lambda _: next(answers, "あ"),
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
        assert [row[0] for row in ratings] == [3, 3, 1]
    finally:
        connection.close()


def test_unknown_answer_schedules_again_without_creating_a_mistake(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []

    def answer(_prompt):
        if not hasattr(answer, "called"):
            answer.called = True
            return "не знаю"
        raise EOFError

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=answer,
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("не записано как ошибка" in line for line in output)
    assert any("Ввод завершён" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0] == 0
        assert connection.execute("SELECT rating FROM reviews").fetchone()[0] == 1
    finally:
        connection.close()


def test_today_runs_bounded_topic_lesson_and_persists_one_session(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []
    answers = iter(["1", "знаю только звук а", "あ", "а", "всё понятно", "あ"])

    exit_code = main(
        [
            "today",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
            "--fake-llm",
            "--seed",
            "5",
            "--minutes",
            "10",
        ],
        input_fn=lambda _prompt: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Выбери тему на сегодня" in line for line in output)
    assert any("Что тебе уже знакомо" in line for line in output)
    assert any("Итог урока" in line for line in output)
    assert any("Цель дня: 3 коротких упражнения" in line for line in output)
    assert any("Карточек FSRS к повторению сейчас: 0" in line for line in output)
    assert any("Прогресс дневной цели: 3/3 упражнений" in line for line in output)
    assert any("Цель дня выполнена" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        session = connection.execute(
            "SELECT id, session_type, ended_at, summary, model_provider, model_name "
            "FROM learning_sessions"
        ).fetchone()
        assert session is not None
        assert session[1] == "lesson"
        assert session[2]
        assert "exercises=3" in session[3]
        assert session[4:] == ("fake", "fake-llm")
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE session_id = ?", (session[0],)
            ).fetchone()[0]
            == 3
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM dialog_turns WHERE session_id = ?", (session[0],)
            ).fetchone()[0]
            >= 3
        )
    finally:
        connection.close()


def test_talk_loads_headwords_for_existing_learner_cards(tmp_path):
    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    _seed_all_kana_a_exercises(learner, session_id)
    learner.finish_session(session_id)
    learner.close()

    output: list[str] = []
    exit_code = main(
        [
            "talk",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--fake-llm",
        ],
        input_fn=lambda _prompt: "/выход",
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Сессия сохранена" in line for line in output)
    assert not any("Ошибка беседы" in line for line in output)


def test_today_runs_three_due_fsrs_cards_without_new_units(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _two_unit_content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    seed_session = learner.start_session()
    seed_attempts = (
        ("kana:a", "kana:a:ex:recognize", "recognize", "а"),
        ("kana:a", "kana:a:ex:write", "write", "あ"),
        ("kana:i", "kana:i:ex:write", "write", "い"),
    )
    for content_id, exercise_id, skill, answer in seed_attempts:
        learner.record_attempt(
            session_id=seed_session,
            content_id=content_id,
            exercise_id=exercise_id,
            skill=skill,
            prompt="Начальное повторение",
            answer=answer,
            outcome="correct",
            schedule_rating=3,
        )
    for content_id in ("kana:a", "kana:i"):
        _promote_cards_to_spaced_review(learner, content_id)
    now = datetime.now(UTC)
    for index, (content_id, _exercise_id, skill, _answer) in enumerate(seed_attempts):
        due = (now - timedelta(minutes=5 - index)).isoformat()
        with learner.connection:
            learner.connection.execute(
                "UPDATE cards SET due = ? WHERE content_id = ? AND skill = ?",
                (due, content_id, skill),
            )
    learner.finish_session(seed_session)
    database.close()

    output: list[str] = []
    answers = iter(["1", "знаю гласные", "а", "あ", "понятно", "い"])
    exit_code = main(
        [
            "today",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
            "--fake-llm",
            "--seed",
            "5",
            "--minutes",
            "10",
        ],
        input_fn=lambda _prompt: next(answers),
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("Карточек FSRS к повторению сейчас: 3" in line for line in output)
    assert any("Прогресс дневной цели: 3/3 упражнений" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        session = connection.execute(
            "SELECT id, summary FROM learning_sessions "
            "WHERE session_type = 'lesson' ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        assert session is not None
        assert "reviews=1,2,3" in session[1]
        assert "exercises=3" in session[1]
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM attempts WHERE session_id = ?", (session[0],)
            ).fetchone()[0]
            == 3
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM dialog_turns WHERE session_id = ?", (session[0],)
            ).fetchone()[0]
            >= 3
        )
    finally:
        connection.close()


def test_exit_command_finishes_session_without_traceback(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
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
        input_fn=lambda _: "/выход",
        output_fn=output.append,
    )

    assert exit_code == 0
    assert any("по команде /выход" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        session = connection.execute(
            "SELECT ended_at FROM learning_sessions ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        assert session is not None and session[0]
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    finally:
        connection.close()


def test_keyboard_interrupt_finishes_session_without_traceback(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []

    def interrupt(_prompt: str) -> str:
        raise KeyboardInterrupt

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
            "--preview-drafts",
        ],
        input_fn=interrupt,
        output_fn=output.append,
    )

    assert exit_code == 130
    assert any("Сессия прервана" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        session = connection.execute(
            "SELECT ended_at FROM learning_sessions ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        assert session is not None and session[0]
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
    finally:
        connection.close()


def test_status_command_reports_learning_progress(tmp_path):
    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    learner_db = tmp_path / "learner.sqlite"
    learner = LearnerStore(Database(learner_db))
    session_id = learner.start_session()
    learner.record_attempt(
        session_id=session_id,
        content_id="kana:a",
        skill="write",
        prompt="Запиши знак",
        answer="あ",
        outcome="correct",
        schedule_rating=3,
    )
    learner.close()
    output: list[str] = []

    exit_code = main(["status", "--learner-db", str(learner_db)], output_fn=output.append)

    assert exit_code == 0
    assert output == ["Карточки: 1; к повторению: 0; попытки: 1; повторения: 1; ошибки: 0."]


def test_default_data_directory_is_stable_across_working_directories(tmp_path, monkeypatch):
    monkeypatch.delenv("SENSEI_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    project_root = tmp_path / "project"
    project_root.mkdir()
    home = tmp_path / "home"
    project_data = project_root / "data"
    assert default_data_dir(project_root, platform="darwin", home=home) == (
        home / "Library" / "Application Support" / "Japanese Sensei"
    )

    project_data.mkdir()
    (project_data / "learner.sqlite").touch()
    assert default_data_dir(project_root, platform="darwin", home=home) == project_data

    custom_home = tmp_path / "sensei-data"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))
    assert default_data_dir(project_root, platform="darwin", home=home) == custom_home


def test_relative_sensei_home_is_anchored_to_project_not_working_directory(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    project_root.mkdir()
    monkeypatch.setenv("SENSEI_HOME", "local-sensei-data")

    monkeypatch.chdir(tmp_path)
    first = default_data_dir(project_root)
    other_cwd = tmp_path / "other-working-directory"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)
    second = default_data_dir(project_root)

    assert first == second == project_root / "local-sensei-data"


def test_new_macos_install_uses_application_support(tmp_path, monkeypatch):
    from japanese_sensei.paths import default_data_dir

    monkeypatch.delenv("SENSEI_HOME", raising=False)
    project_root = tmp_path / "project"
    home = tmp_path / "home"
    assert default_data_dir(project_root, platform="darwin", home=home) == (
        home / "Library" / "Application Support" / "Japanese Sensei"
    )


def test_macos_keeps_existing_project_data_without_automatic_migration(tmp_path, monkeypatch):
    from japanese_sensei.paths import default_data_dir

    monkeypatch.delenv("SENSEI_HOME", raising=False)
    project_root = tmp_path / "project"
    learner_db = project_root / "data" / "learner.sqlite"
    learner_db.parent.mkdir(parents=True)
    learner_db.write_bytes(b"existing-user-data")
    home = tmp_path / "home"

    assert default_data_dir(project_root, platform="darwin", home=home) == (project_root / "data")
    assert learner_db.read_bytes() == b"existing-user-data"


def test_macos_sensei_home_override_takes_precedence_over_legacy_detection(tmp_path, monkeypatch):
    from japanese_sensei.paths import default_data_dir

    project_root = tmp_path / "project"
    (project_root / "data").mkdir(parents=True)
    (project_root / "data" / "learner.sqlite").write_bytes(b"legacy")
    custom_home = tmp_path / "custom-data"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))

    assert default_data_dir(project_root, platform="darwin", home=tmp_path) == custom_home


def test_init_creates_the_configured_data_directory(tmp_path, monkeypatch):
    custom_home = tmp_path / "sensei-data"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))
    output: list[str] = []

    assert main(["init"], output_fn=output.append) == 0
    assert custom_home.is_dir()
    assert (custom_home / "learner.sqlite").is_file()
    assert any(str(custom_home / "learner.sqlite") in line for line in output)


def test_init_is_safe_to_repeat_after_a_successful_first_run(tmp_path, monkeypatch):
    custom_home = tmp_path / "sensei-data"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))

    assert main(["init"], output_fn=lambda _: None) == 0
    assert main(["init"], output_fn=lambda _: None) == 0

    connection = sqlite3.connect(custom_home / "learner.sqlite")
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 12
        assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 12
    finally:
        connection.close()


def test_default_status_does_not_silently_create_an_empty_database(tmp_path, monkeypatch):
    custom_home = tmp_path / "not-initialized"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))
    output: list[str] = []

    assert main(["status"], output_fn=output.append) == 2
    assert not (custom_home / "learner.sqlite").exists()
    assert any("sensei init" in line for line in output)


def test_build_command_uses_the_configured_data_directory(tmp_path, monkeypatch):
    import subprocess

    from japanese_sensei import cli

    custom_home = tmp_path / "sensei-data"
    monkeypatch.setenv("SENSEI_HOME", str(custom_home))
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="step ok\n", stderr="")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    output: list[str] = []

    assert main(["build"], output_fn=output.append) == 0
    assert len(calls) == 3
    assert str(custom_home / "dictionaries" / "JMdict-current.json.tgz") in calls[0]
    assert str(custom_home / "dictionaries" / "jmdict.sqlite") in calls[1]
    assert str(custom_home / "content.sqlite") in calls[2]
    assert output == ["step ok", "step ok", "step ok"]


def test_three_due_cards_are_a_warmup_before_a_new_unit(tmp_path):
    from datetime import UTC, datetime, timedelta

    from japanese_sensei.database import Database
    from japanese_sensei.learner_store import LearnerStore

    content_db = _two_unit_content_database(tmp_path)
    learner_db = tmp_path / "learner.sqlite"
    database = Database(learner_db)
    learner = LearnerStore(database)
    session_id = learner.start_session()
    for exercise_id, skill, answer in (
        ("kana:a:ex:recognize", "recognize", "а"),
        ("kana:a:ex:write", "write", "あ"),
        ("kana:a:ex:recall", "recall", "あ"),
        ("kana:a:ex:copy", "write", "あ"),
    ):
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id=exercise_id,
            skill=skill,
            prompt="Повторение",
            answer=answer,
            outcome="correct",
            schedule_rating=3,
        )
    _promote_cards_to_spaced_review(learner, "kana:a")
    learner.finish_session(session_id)
    with learner.connection:
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = 'kana:a'",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    database.close()

    output: list[str] = []
    answers = iter(["а", "あ", "и", "い", "い", "い"])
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
    assert any("карточки разминки: 2" in line for line in output)
    connection = sqlite3.connect(learner_db)
    try:
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 10
        summary = connection.execute(
            """SELECT summary FROM learning_sessions WHERE session_type = 'lesson'
               ORDER BY started_at DESC LIMIT 1"""
        ).fetchone()[0]
        assert "units=kana:i" in summary
        assert "reviews=1,2" in summary
        assert "exercises=6" in summary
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
        assert "Попыток: 6; самостоятельно верно: 4;" in memory_note[0]
        assert "Что получилось: самостоятельно верно 4 из 6" in memory_note[0]
        assert "с ошибкой: 0." in memory_note[0]
        assert "Слабое место: ошибок не зафиксировано." in memory_note[0]
        assert "Что повторить завтра: карточки, назначенные FSRS." in memory_note[0]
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
    assert any("РАЗБОР ОШИБКИ: чтение" in line for line in output)
    assert any("РАЗБОР ОШИБКИ: письмо и знаки" in line for line in output)
    assert any("Ты ответил: неверно" in line for line in output)
    assert any("Похоже на частую путаницу: Путает звучание знака." in line for line in output)
    assert any("Вспомни, какой звук обозначает знак あ." in line for line in output)
    assert not any("unclassified" in line.casefold() for line in output)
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


def test_status_reports_corrupt_learner_database_without_traceback(tmp_path):
    learner_db = tmp_path / "corrupt.sqlite"
    learner_db.write_text("not a SQLite database", encoding="utf-8")
    output: list[str] = []

    exit_code = main(
        ["status", "--learner-db", str(learner_db)],
        output_fn=output.append,
    )

    assert exit_code == 2
    assert len(output) == 1
    assert output[0].startswith("Ошибка:")
    assert "not a database" in output[0]


def test_status_reports_unusable_learner_path_without_traceback(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("blocking file", encoding="utf-8")
    output: list[str] = []

    exit_code = main(
        ["status", "--learner-db", str(blocker / "learner.sqlite")],
        output_fn=output.append,
    )

    assert exit_code == 2
    assert len(output) == 1
    assert output[0].startswith("Ошибка:")
    assert "File exists" in output[0]


def test_lesson_reports_corrupt_learner_database_without_traceback(tmp_path):
    content_db = _content_database(tmp_path)
    learner_db = tmp_path / "corrupt.sqlite"
    learner_db.write_text("not a SQLite database", encoding="utf-8")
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
        output_fn=output.append,
    )

    assert exit_code == 2
    assert len(output) == 1
    assert output[0].startswith("Ошибка:")
    assert "not a database" in output[0]


def test_lesson_refuses_to_use_one_file_for_content_and_learner_databases(tmp_path):
    database_path = _content_database(tmp_path)
    before = database_path.read_bytes()
    output: list[str] = []

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(database_path),
            "--learner-db",
            str(database_path),
        ],
        output_fn=output.append,
    )

    assert exit_code == 2
    assert len(output) == 1
    assert "должны быть разными файлами" in output[0]
    assert database_path.read_bytes() == before


def test_lesson_reports_stale_content_schema_without_modifying_it(tmp_path):
    content_db = tmp_path / "stale-content.sqlite"
    connection = sqlite3.connect(content_db)
    try:
        connection.execute("PRAGMA user_version = 2")
        connection.execute("CREATE TABLE content_units (id TEXT PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()
    before = content_db.read_bytes()
    learner_db = tmp_path / "learner.sqlite"
    output: list[str] = []

    exit_code = main(
        [
            "lesson",
            "--content-db",
            str(content_db),
            "--learner-db",
            str(learner_db),
        ],
        output_fn=output.append,
    )

    assert exit_code == 2
    assert len(output) == 1
    assert "Unsupported content database schema" in output[0]
    assert content_db.read_bytes() == before
    assert not learner_db.exists()


def test_init_reports_invalid_data_directory_without_traceback(tmp_path, monkeypatch):
    invalid_home = tmp_path / "not-a-directory"
    invalid_home.write_text("blocking file", encoding="utf-8")
    monkeypatch.setenv("SENSEI_HOME", str(invalid_home))
    output: list[str] = []

    exit_code = main(["init"], output_fn=output.append)

    assert exit_code == 2
    assert len(output) == 1
    assert output[0].startswith("Ошибка инициализации:")
    assert "File exists" in output[0]


def test_init_keyboard_interrupt_returns_130_without_traceback(tmp_path, monkeypatch):
    import japanese_sensei.cli as cli

    monkeypatch.setattr(cli, "default_data_dir", lambda: tmp_path / "data")

    def interrupt(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.Database, "initialize", interrupt)
    output: list[str] = []

    assert main(["init"], output_fn=output.append) == 130
    assert output == ["Инициализация прервана. Повторный запуск `sensei init` безопасен."]


def test_build_reports_subprocess_start_failure_without_traceback(tmp_path, monkeypatch):
    import japanese_sensei.cli as cli

    monkeypatch.setattr(cli, "default_data_dir", lambda: tmp_path / "data")

    def fail_to_start(*_args, **_kwargs):
        raise FileNotFoundError("test executable unavailable")

    monkeypatch.setattr(cli.subprocess, "run", fail_to_start)
    output: list[str] = []

    exit_code = main(["build"], output_fn=output.append)

    assert exit_code == 2
    assert output == ["Ошибка сборки: test executable unavailable"]


def test_build_keyboard_interrupt_returns_130_without_traceback(tmp_path, monkeypatch):
    import japanese_sensei.cli as cli

    monkeypatch.setattr(cli, "default_data_dir", lambda: tmp_path / "data")

    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.subprocess, "run", interrupt)
    output: list[str] = []

    exit_code = main(["build"], output_fn=output.append)

    assert exit_code == 130
    assert output == ["Сборка прервана. Проверьте состояние словаря и повторите команду."]
