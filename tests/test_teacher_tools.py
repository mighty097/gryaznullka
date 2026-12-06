from __future__ import annotations

import json

from japanese_sensei.dictionary import DictionaryRepository, build_dictionary
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.teacher.tools import LearningTools


class FakeLearner:
    def __init__(self, *, due_cards=None, successful_exercises=None):
        self.attempts = []
        self.notes = []
        self.due_cards = due_cards
        self.successful_exercises = set(successful_exercises or ())

    def record_attempt(self, **kwargs):
        self.attempts.append(kwargs)

    def list_due_cards(self, *, limit):
        assert limit in {50, 100}
        if self.due_cards is not None:
            return self.due_cards
        return [{"content_id": "vocab:ao", "skill": "recall", "due": "soon"}]

    def has_successful_exercise(self, content_id, exercise_id, skill):
        return (content_id, exercise_id, skill) in self.successful_exercises

    def add_memory_note(self, **kwargs):
        self.notes.append(kwargs)
        return {"id": "note-1"}


def _unit():
    return {
        "unit_id": "vocab:ao",
        "unit_status": "machine_verified",
        "phrase_status": "machine_verified",
        "unit_type": "vocabulary",
        "title_ru": "あお — синий",
        "meaning_ru": "синий",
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


def test_next_exercise_and_romaji_answer_are_checked_and_recorded():
    learner = FakeLearner()
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[_unit()],
    )

    exercise = tools.next_exercise()
    result = tools.check_answer("ao")
    duplicate = tools.check_answer("ao")

    assert exercise["available"] is True
    assert exercise["answer_mode"] == "kana_transcription"
    assert result["outcome"] == "correct"
    assert result["correct_answer"] == "あお"
    assert tools.active_exercise_completed is True
    assert learner.attempts[0]["answer"] == "ao"
    assert learner.attempts[0]["schedule_rating"] == 3
    assert learner.attempts[0]["mastery_eligible"] is True
    assert duplicate["checked"] is False
    assert len(learner.attempts) == 1


def test_unverified_units_are_never_offered_as_exercises():
    learner = FakeLearner()
    unit = {**_unit(), "phrase_status": "draft_unverified"}
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[unit],
    )

    assert tools.next_exercise() == {
        "ok": False,
        "available": False,
        "message": "Нет следующего доступного упражнения.",
    }


def test_unknown_kana_does_not_expose_writing_exercises():
    learner = FakeLearner()
    kana_unit = {
        **_unit(),
        "unit_id": "kana:a",
        "unit_type": "kana",
        "_unit_known": False,
        "exercises": [
            {
                "id": "kana:a:ex:recognize",
                "kind": "choose_sound",
                "skill": "recognize",
                "answer_mode": "choice",
                "prompt_ru": "Выбери звучание.",
                "choices": ["а", "и"],
                "accept": ["а"],
                "mastery_eligible": True,
            },
            {
                "id": "kana:a:ex:write",
                "kind": "sound_ru_to_kana",
                "skill": "write",
                "answer_mode": "kana_transcription",
                "prompt_ru": "Запиши хирагану.",
                "accept": ["あ"],
                "mastery_eligible": True,
            },
        ],
    }
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[kana_unit],
    )

    exercise = tools.next_exercise()

    assert exercise["exercise_id"] == "kana:a:ex:recognize"
    assert exercise["teacher_reference"]["accepted_answers"] == ["а"]
    assert tools.next_exercise()["available"] is False


def test_due_cards_and_save_note_use_learner_store():
    learner = FakeLearner()
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[],
    )

    due = tools.due_cards()
    saved = tools.save_note("Ученик предпочитает короткие объяснения.")

    assert due["count"] == 1
    assert due["cards"][0]["content_id"] == "vocab:ao"
    assert saved["saved"] is True
    assert learner.notes[0]["source_session_id"] == "session-1"


def test_save_note_rejects_empty_or_oversized_input():
    learner = FakeLearner()
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[],
    )

    assert tools.save_note(" ")["saved"] is False
    assert tools.save_note("x" * 401)["saved"] is False
    assert learner.notes == []


def test_lookup_word_finds_red_in_jmdict_and_recast_passes_gate(tmp_path):
    source = tmp_path / "jmdict.json"
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "languages": ["eng"],
                "dictDate": "2026-12-01",
                "words": [
                    {
                        "id": "1",
                        "kanji": [{"common": True, "text": "赤", "tags": []}],
                        "kana": [
                            {
                                "common": True,
                                "text": "あか",
                                "tags": [],
                                "appliesToKanji": ["*"],
                            }
                        ],
                        "sense": [
                            {
                                "partOfSpeech": ["n"],
                                "gloss": [
                                    {"lang": "eng", "gender": None, "type": None, "text": "red"}
                                ],
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    dictionary_path = tmp_path / "dictionary.sqlite"
    build_dictionary(source, dictionary_path)
    learner = FakeLearner()
    with DictionaryRepository(dictionary_path) as dictionary:
        tools = LearningTools(
            learner,
            session_id="session-1",
            validator=JapaneseValidator(dictionary),
            verified_bank=[],
        )

        lookup = tools.lookup_word("красный")
        recast = tools.recast("あか")

    assert lookup["found"] is True
    assert lookup["preferred_reading"] == "あか"
    assert lookup["glosses"] == ["red"]
    assert recast["verified"] is True


def test_lookup_word_uses_verified_course_meaning_even_before_topic_prerequisites():
    learner = FakeLearner()
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[],
        lookup_bank=[
            {
                "unit_id": "vocab:ao",
                "headword": "あお",
                "kana": "あお",
                "meaning_ru": "синий",
                "title_ru": "あお — синий",
            }
        ],
    )

    result = tools.lookup_word("ao")

    assert result == {
        "ok": True,
        "found": True,
        "japanese": "あお",
        "meaning_ru": "синий",
        "source": "verified_course_content",
    }


def test_next_exercise_skips_successful_non_due_exercises():
    learner = FakeLearner(
        due_cards=[],
        successful_exercises={("vocab:ao", "vocab:ao:ex:write", "write")},
    )
    tools = LearningTools(
        learner,
        session_id="session-1",
        validator=None,
        verified_bank=[_unit()],
    )

    result = tools.next_exercise()

    assert result["available"] is False


def test_next_exercise_is_scoped_to_the_selected_topic():
    kana_unit = {
        "unit_id": "kana:a",
        "title_ru": "あ",
        "unit_status": "machine_verified",
        "phrase_status": "machine_verified",
        "prerequisites": [],
        "exercises": [
            {
                "id": "kana:a:ex:sound",
                "kind": "recognize",
                "prompt_ru": "Выбери звучание знака",
                "accept": ["а"],
                "skill": "recognize",
                "mastery_eligible": True,
            }
        ],
    }
    tools = LearningTools(
        FakeLearner(due_cards=[]),
        session_id="session-1",
        validator=None,
        verified_bank=[_unit(), kana_unit],
        topic_units={"topic:colors": ["vocab:ao"], "topic:hiragana": ["kana:a"]},
        selected_topic_id="topic:colors",
    )

    color = tools.next_exercise()
    kana = tools.next_exercise("topic:hiragana")

    assert color["unit_id"] == "vocab:ao"
    assert kana["unit_id"] == "kana:a"
