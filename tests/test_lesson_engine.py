from __future__ import annotations

from datetime import UTC, datetime, timedelta

from japanese_sensei import Database, LearnerStore
from japanese_sensei.content_builder import build_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.lesson_engine import ContentCurriculumEngine


def _write_unit(
    path, unit_id, headword, position, prerequisites=None, module_id="a0-kana", sequence=10
):
    path.write_text(
        f"""id: {unit_id}
type: kana
level: A0
title_ru: Знак {headword}
explanation_ru: Учебный знак.
headword: {headword}
meaning_ru: звук
kana: {headword}
tts: {headword}
module:
  id: {module_id}
  title_ru: Хирагана
  level_rank: 0
  sequence: {sequence}
  position: {position}
prerequisites: {prerequisites or []}
patterns:
  - ja: {headword}
    kana: {headword}
    tts: {headword}
    ru: Знак.
    checked: {{cloud: false, native: false}}
exercises:
  - id: {unit_id}:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [{headword}]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )


def _write_balanced_unit(path, unit_id, headword, position):
    path.write_text(
        f"""id: {unit_id}
type: kana
level: A0
title_ru: Знак {headword}
explanation_ru: Учебный знак.
headword: {headword}
meaning_ru: звук
kana: {headword}
tts: {headword}
module:
  id: a0-kana
  title_ru: Хирагана
  level_rank: 0
  sequence: 10
  position: {position}
prerequisites: []
patterns:
  - ja: {headword}
    kana: {headword}
    tts: {headword}
    ru: Знак.
    checked: {{cloud: false, native: false}}
exercises:
  - id: {unit_id}:ex:recognize
    kind: kana_to_sound_ru
    prompt_ja: {headword}
    prompt_ru: Назови звук.
    accept: [а]
  - id: {unit_id}:ex:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [{headword}]
  - id: {unit_id}:ex:recall
    kind: identify_kana
    prompt_ru: Назови знак.
    accept: [{headword}]
  - id: {unit_id}:ex:copy
    kind: copy_kana
    prompt_ru: Перепиши знак.
    accept: [{headword}]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )


def test_due_fsrs_review_precedes_new_curriculum_content(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_unit(source / "a.yaml", "kana:a", "あ", 10)
    _write_unit(
        source / "i.yaml",
        "kana:i",
        "い",
        10,
        ["kana:a"],
        module_id="a0-kana-next",
        sequence=20,
    )
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            skill="write",
            prompt="Запиши あ",
            answer="あ",
            outcome="correct",
            schedule_rating=3,
        )
        learner.finish_session(session_id)
        learner.connection.execute(
            "UPDATE cards SET due = ? WHERE content_id = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), "kana:a"),
        )
        with ContentRepository(content_db) as content:
            selection = ContentCurriculumEngine(content, learner).next_activity(
                level="A0", include_drafts=True
            )

        assert selection is not None
        assert selection.mode == "review"
        assert selection.unit["id"] == "kana:a"
        assert selection.card_id is not None
    finally:
        database.close()


def test_unit_is_not_complete_until_each_required_skill_has_a_success(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "a.yaml").write_text(
        """id: kana:a
type: kana
level: A0
title_ru: Знак あ
explanation_ru: Знак.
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
exercises:
  - id: kana:a:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [あ]
  - id: kana:a:recognize
    kind: kana_to_sound_ru
    prompt_ja: あ
    prompt_ru: Назови звук.
    accept: [а]
  - id: kana:a:write-copy
    kind: copy_kana
    prompt_ru: Перепиши знак.
    accept: [あ]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    (source / "i.yaml").write_text(
        """id: kana:i
type: kana
level: A0
title_ru: Знак い
explanation_ru: Следующий знак.
headword: い
meaning_ru: звук и
kana: い
tts: い
module:
  id: a0-kana-next
  title_ru: Следующая хирагана
  level_rank: 0
  sequence: 20
  position: 10
prerequisites: [kana:a]
patterns:
  - ja: い
    kana: い
    tts: い
    ru: Знак.
    checked: {cloud: false, native: false}
exercises:
  - id: kana:i:write
    kind: sound_ru_to_kana
    prompt_ru: Запиши знак.
    accept: [い]
metadata:
  publication_status: draft_unverified
""",
        encoding="utf-8",
    )
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            skill="write",
            prompt="Запиши あ",
            answer="あ",
            outcome="correct",
            schedule_rating=3,
        )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            selection = engine.next_activity(level="A0", include_drafts=True)
            assert selection is not None
            assert selection.unit["id"] == "kana:a"
            assert selection.skill == "recognize"

            learner.record_attempt(
                session_id=session_id,
                content_id="kana:a",
                skill="recognize",
                prompt="Какой звук?",
                answer="а",
                outcome="correct",
                schedule_rating=3,
            )
            selection = engine.next_activity(level="A0", include_drafts=True)
            assert selection is not None
            assert selection.unit["id"] == "kana:i"
    finally:
        database.close()


def test_lesson_plan_balances_units_and_prioritizes_weak_skills(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_balanced_unit(source / "a.yaml", "kana:a", "あ", 10)
    _write_balanced_unit(source / "i.yaml", "kana:i", "い", 20)
    _write_balanced_unit(source / "u.yaml", "kana:u", "う", 30)
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        for skill, outcomes in {
            "write": ["incorrect", "incorrect", "correct"],
            "recognize": ["correct", "correct", "correct"],
            "recall": ["correct", "correct", "correct"],
        }.items():
            for outcome in outcomes:
                learner.record_attempt(
                    session_id=session_id,
                    content_id=f"history:{skill}",
                    skill=skill,
                    prompt="Проверка навыка",
                    answer="ответ",
                    outcome=outcome,
                )

        with ContentRepository(content_db) as content:
            plan = ContentCurriculumEngine(content, learner).plan_lesson(
                level="A0", include_drafts=True, max_new_units=3, max_exercises=4
            )

        assert plan is not None
        assert len(plan.reviews) == 0
        assert [item.unit["id"] for item in plan.new_units] == ["kana:a", "kana:i", "kana:u"]
        assert sum(len(item.exercises) for item in plan.new_units) == 4
        first_round_skills = [item.skill for item in plan.new_units]
        assert first_round_skills == ["write", "recognize", "recall"]
        assert [len(item.exercises) for item in plan.new_units] == [2, 1, 1]
        assert plan.new_units[0].exercises[1]["kind"] == "kana_to_sound_ru"
    finally:
        database.close()


def test_lesson_plan_places_three_due_cards_before_new_material(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_balanced_unit(source / "a.yaml", "kana:a", "あ", 10)
    _write_balanced_unit(source / "i.yaml", "kana:i", "い", 20)
    _write_balanced_unit(source / "u.yaml", "kana:u", "う", 30)
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        for unit_id, kana in (("kana:a", "あ"), ("kana:i", "い"), ("kana:u", "う")):
            learner.record_attempt(
                session_id=session_id,
                content_id=unit_id,
                skill="recognize",
                prompt=f"Назови звук {kana}",
                answer="а",
                outcome="correct",
                schedule_rating=3,
            )
        learner.connection.execute(
            "UPDATE cards SET due = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )

        with ContentRepository(content_db) as content:
            plan = ContentCurriculumEngine(content, learner).plan_lesson(
                level="A0", include_drafts=True, max_new_units=1, max_exercises=4
            )

        assert plan is not None
        assert [item.unit["id"] for item in plan.reviews] == ["kana:a", "kana:i", "kana:u"]
        assert [item.unit["id"] for item in plan.new_units] == ["kana:a"]
        assert len(plan.new_units[0].exercises) == 3
    finally:
        database.close()


def test_error_review_selects_two_most_frequent_tags_with_content_explanations(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "a.yaml").write_text(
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
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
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

        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            hidden = engine.plan_error_review(level="A0", include_drafts=False)
            plan = engine.plan_error_review(level="A0", include_drafts=True)

        assert hidden == ()
        assert [item.tag for item in plan] == ["reading", "script"]
        assert [item.mistake_count for item in plan] == [2, 1]
        assert [item.exercise["id"] for item in plan] == [
            "kana:a:ex:read",
            "kana:a:ex:write",
        ]
        assert plan[0].explanation_ru == "Вспомни, какой звук обозначает знак あ."
        assert plan[1].explanation_ru == "Сверь форму знака с образцом あ."
    finally:
        database.close()
