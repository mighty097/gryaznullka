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
            exercise_id="kana:a:write",
            skill="write",
            prompt="Запиши あ",
            answer="あ",
            outcome="correct",
            schedule_rating=3,
        )
        learner.finish_session(session_id)
        with learner.connection:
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


def test_retired_unit_is_not_taught_as_new_but_existing_due_card_remains_reviewable(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    unit_path = source / "a.yaml"
    _write_unit(unit_path, "kana:a", "あ", 10)
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            initial_plan = engine.plan_lesson(level="A0", include_drafts=True)
            assert initial_plan is not None and len(initial_plan.new_units) == 1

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
        )
        learner.finish_session(session_id)
        with learner.connection:
            learner.connection.execute(
                "UPDATE cards SET due = ? WHERE content_id = ?",
                ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(), "kana:a"),
            )
        database.close()

        # Retirement is a content publication, not a learner-history migration.
        unit_path.write_text(
            unit_path.read_text(encoding="utf-8").replace(
                "  publication_status: draft_unverified\n",
                "  publication_status: draft_unverified\n  retired: true\n",
            ),
            encoding="utf-8",
        )
        build_content(tmp_path / "levels", content_db)

        database = Database(tmp_path / "learner.sqlite")
        learner = LearnerStore(database)
        assert learner.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
        assert learner.connection.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 1
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            plan = engine.plan_lesson(level="A0", include_drafts=True)

        assert plan is not None
        assert len(plan.reviews) == 1
        assert plan.reviews[0].unit["id"] == "kana:a"
        assert plan.new_units == ()
    finally:
        database.close()


def test_due_review_rotates_between_multiple_mastery_eligible_variants(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_balanced_unit(source / "a.yaml", "kana:a", "あ", 10)
    unit_text = (source / "a.yaml").read_text(encoding="utf-8")
    old_variant = (
        "  - id: kana:a:ex:recall\n"
        "    kind: identify_kana\n"
        "    prompt_ru: Назови знак.\n"
        "    accept: [あ]"
    )
    new_variants = (
        "  - id: kana:a:ex:recall\n"
        "    kind: kana_to_sound_ru\n"
        "    skill: recognize\n"
        "    prompt_ja: あ\n"
        "    prompt_ru: Назови звук другой формулировкой.\n"
        "    accept: [а]\n"
        "  - id: kana:a:ex:recall-2\n"
        "    kind: kana_to_sound_ru\n"
        "    skill: recognize\n"
        "    prompt_ja: あ\n"
        "    prompt_ru: Назови гласный, который обозначает знак.\n"
        "    accept: [а]"
    )
    unit_text = unit_text.replace(old_variant, new_variants)
    (source / "a.yaml").write_text(unit_text, encoding="utf-8")
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id="kana:a:ex:recognize",
            skill="recognize",
            prompt="Назови звук",
            answer="а",
            outcome="correct",
            schedule_rating=3,
        )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            card = learner.get_card("kana:a", "recognize")
            assert card is not None
            first = engine._selection_for_card(card, include_drafts=True)
            repeated = engine._selection_for_card(card, include_drafts=True)
            assert first is not None and first.exercise["id"] in {
                "kana:a:ex:recall",
                "kana:a:ex:recall-2",
            }
            assert repeated is not None and repeated.exercise["id"] == first.exercise["id"]
            assert first.exercise["mastery_eligible"] is True
            assert first.exercise["schedule_eligible"] is True

            learner.record_attempt(
                session_id=session_id,
                content_id="kana:a",
                exercise_id=first.exercise["id"],
                skill="recognize",
                prompt=first.exercise["prompt_ru"],
                answer="а",
                outcome="correct",
                schedule_rating=3,
            )
            card = learner.get_card("kana:a", "recognize")
            assert card is not None
            second = engine._selection_for_card(card, include_drafts=True)
            assert second is not None
            assert second.exercise["id"] in {"kana:a:ex:recall", "kana:a:ex:recall-2"}
            assert second.exercise["id"] != first.exercise["id"]

            learner.record_attempt(
                session_id=session_id,
                content_id="kana:a",
                exercise_id=second.exercise["id"],
                skill="recognize",
                prompt=second.exercise["prompt_ru"],
                answer="а",
                outcome="correct",
                schedule_rating=3,
            )
            card = learner.get_card("kana:a", "recognize")
            assert card is not None
            tied = engine._selection_for_card(card, include_drafts=True)
            tied_again = engine._selection_for_card(card, include_drafts=True)
            assert tied is not None and tied_again is not None
            assert tied.exercise["id"] == tied_again.exercise["id"]
            assert tied.exercise["id"] != second.exercise["id"]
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
            exercise_id="kana:a:write",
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
                exercise_id="kana:a:recognize",
                skill="recognize",
                prompt="Какой звук?",
                answer="а",
                outcome="correct",
                schedule_rating=3,
            )
            selection = engine.next_activity(level="A0", include_drafts=True)
            assert selection is not None
            assert selection.unit["id"] == "kana:a"
            assert selection.exercise["id"] == "kana:a:write-copy"
            learner.record_attempt(
                session_id=session_id,
                content_id="kana:a",
                exercise_id="kana:a:write-copy",
                skill="write",
                prompt="Перепиши あ",
                answer="あ",
                outcome="correct",
                schedule_rating=3,
            )
            assert not engine._unit_completed("kana:a")
            assert engine.next_activity(level="A0", include_drafts=True) is None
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
        assert first_round_skills == ["write", "recognize", "write"]
        assert [len(item.exercises) for item in plan.new_units] == [2, 1, 1]
        assert plan.new_units[0].exercises[1]["kind"] == "kana_to_sound_ru"
        assert all(
            exercise["kind"] != "identify_kana"
            for selection in plan.new_units
            for exercise in selection.exercises
        )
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


def test_unscheduled_attempt_does_not_create_a_phantom_due_card(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_balanced_unit(source / "a.yaml", "kana:a", "あ", 10)
    yaml_path = source / "a.yaml"
    yaml_path.write_text(
        yaml_path.read_text(encoding="utf-8").replace(
            "    kind: copy_kana\n", "    kind: copy_kana\n    mastery_eligible: false\n"
        ),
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
            exercise_id="kana:a:ex:write",
            skill="write",
            prompt="Запиши знак.",
            answer="い",
            outcome="incorrect",
            duration_ms=2_000,
        )
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id="kana:a:ex:write",
            skill="write",
            prompt="Запиши знак.",
            answer="あ",
            outcome="correct",
            hint_level=1,
            duration_ms=1_000,
        )
        with ContentRepository(content_db) as content:
            plan = ContentCurriculumEngine(content, learner).plan_lesson(
                level="A0", include_drafts=True, max_new_units=1, max_exercises=4
            )

        assert plan is not None
        assert plan.reviews == ()
        assert learner.list_due_cards() == []
        assert learner.get_progress_summary()["due_cards"] == 0
    finally:
        database.close()


def test_due_card_from_practice_only_copy_uses_the_mastery_eligible_exercise(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_balanced_unit(source / "a.yaml", "kana:a", "あ", 10)
    yaml_path = source / "a.yaml"
    yaml_text = yaml_path.read_text(encoding="utf-8").replace(
        "    kind: copy_kana\n", "    kind: copy_kana\n    mastery_eligible: false\n"
    )
    yaml_path.write_text(yaml_text, encoding="utf-8")
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id="kana:a:ex:copy",
            skill="write",
            prompt="Перепиши знак.",
            answer="あ",
            outcome="correct",
            schedule_rating=None,
            mastery_eligible=False,
        )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            selection = engine._selection_for_card(
                learner.get_card("kana:a", "write"), include_drafts=True
            )
            assert selection is not None
            assert selection.exercise["id"] == "kana:a:ex:write"
            assert not engine._unit_completed("kana:a")
    finally:
        database.close()


def test_due_card_is_skipped_when_content_has_no_schedule_eligible_variant(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "a.yaml").write_text(
        """id: kana:a
type: kana
level: A0
title_ru: Знак あ
explanation_ru: Копирование знака.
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
    ru: Знак あ.
    checked: {cloud: false, native: false}
exercises:
  - id: kana:a:ex:copy
    kind: copy_kana
    skill: write
    prompt_ja: あ
    prompt_ru: Перепиши знак.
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
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id="kana:a:ex:copy",
            skill="write",
            prompt="Перепиши знак.",
            answer="あ",
            outcome="correct",
            schedule_rating=None,
            mastery_eligible=False,
        )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            selection = engine._selection_for_card(
                learner.get_card("kana:a", "write"), include_drafts=True
            )
        assert selection is None
    finally:
        database.close()


def test_due_recognition_card_never_uses_practice_only_choice_for_fsrs(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "neko.yaml").write_text(
        """id: vocab:neko
type: vocabulary
level: A0
title_ru: Кот
explanation_ru: Слово «кот».
headword: ねこ
meaning_ru: кот
kana: ねこ
tts: ねこ
module:
  id: a0-vocab
  title_ru: Слова
  level_rank: 0
  sequence: 10
  position: 10
prerequisites: []
patterns:
  - ja: ねこ
    kana: ねこ
    tts: ねこ
    ru: Кот.
    checked: {cloud: false, native: false}
exercises:
  - id: vocab:neko:ex:meaning
    kind: ja_to_ru
    skill: recognize
    prompt_ja: ねこ
    prompt_ru: Назови значение.
    accept: [кот]
  - id: vocab:neko:ex:choice
    kind: choose_meaning
    skill: recognize
    mastery_eligible: false
    schedule_eligible: false
    prompt_ja: ねこ
    prompt_ru: Выбери значение.
    choices: [кот, дом]
    accept: [кот]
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
            content_id="vocab:neko",
            exercise_id="vocab:neko:ex:meaning",
            skill="recognize",
            prompt="Назови значение.",
            answer="кот",
            outcome="correct",
            schedule_rating=3,
        )
        with ContentRepository(content_db) as content:
            engine = ContentCurriculumEngine(content, learner)
            selection = engine._selection_for_card(
                learner.get_card("vocab:neko", "recognize"), include_drafts=True
            )
            assert selection is not None
            assert selection.exercise["id"] == "vocab:neko:ex:meaning"
            assert selection.exercise["schedule_eligible"] is True
            assert selection.exercise["mastery_eligible"] is True
            choice = next(
                item for item in selection.unit["exercises"] if item["id"].endswith(":choice")
            )
            assert choice["schedule_eligible"] is False
            assert choice["mastery_eligible"] is False
            assert not engine._unit_completed("vocab:neko")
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
        assert all(item.learner_answer == "неверно" for item in plan)
        assert [item.exercise["id"] for item in plan] == [
            "kana:a:ex:read",
            "kana:a:ex:write",
        ]
        assert plan[0].explanation_ru == "Вспомни, какой звук обозначает знак あ."
        assert plan[1].explanation_ru == "Сверь форму знака с образцом あ."
    finally:
        database.close()


def test_error_review_includes_unclassified_answers_without_inventing_a_specific_mistake(tmp_path):
    source = tmp_path / "levels" / "a0"
    source.mkdir(parents=True)
    _write_unit(source / "a.yaml", "kana:a", "あ", 10)
    content_db = tmp_path / "content.sqlite"
    build_content(tmp_path / "levels", content_db)

    database = Database(tmp_path / "learner.sqlite")
    learner = LearnerStore(database)
    try:
        session_id = learner.start_session()
        learner.record_attempt(
            session_id=session_id,
            content_id="kana:a",
            exercise_id="kana:a:ex:write",
            skill="write",
            prompt="Запиши знак.",
            answer="неизвестный ответ",
            outcome="incorrect",
            mistake_tag="unclassified",
            mistake_detail="Не совпало с точным вариантом.",
        )
        with ContentRepository(content_db) as content:
            plan = ContentCurriculumEngine(content, learner).plan_error_review(
                level="A0", include_drafts=True
            )

        assert len(plan) == 1
        assert plan[0].tag == "unclassified"
        assert "не удалось отнести" in plan[0].wrong
        assert "сравним ответ с материалом" in plan[0].explanation_ru
        assert plan[0].learner_answer == "неизвестный ответ"
    finally:
        database.close()
