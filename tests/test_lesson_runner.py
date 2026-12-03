from __future__ import annotations

from japanese_sensei import Database, LearnerStore
from japanese_sensei.lesson_runner import LessonRunner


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
        assert context["due_card_skills"] == {"recognize": 1, "write": 1}
        assert context["recent_error_tags"] == [{"tag": "reading", "count": 1}]
        assert context["skill_performance"] == {"write": {"correct": 0, "total": 1}}
        assert context["memory_notes"][0]["title"] == "Темп объяснений"
        assert all("wrong answer" not in str(value) for value in context.values())
    finally:
        learner.close()
