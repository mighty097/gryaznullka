from __future__ import annotations

import os
import re
from pathlib import Path

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.teacher.explanations import explanation_facts, load_explanations
from japanese_sensei.teacher.talk import _gated_simple_recast, classify_learner_japanese

ROOT = Path(__file__).resolve().parents[1]
_INTERNAL = re.compile(
    r"каталог|проверенный курс|провер\w* машиной|\bслот\w*|\bfallback\w*",
    re.IGNORECASE,
)


def test_t4c_live_transcripts_have_no_internal_terms_in_russian_student_replies():
    paths = (
        ROOT / "eval/results/teacher_talk_live_10_t4c_calm_2026-12-05.md",
        ROOT / "eval/results/teacher_talk_live_10_t4c_friendly_2026-12-05.md",
        ROOT / "eval/results/teacher_talk_live_10_t4c_strict_2026-12-05.md",
        ROOT / "eval/results/teacher_talk_live_10_t4c_concise_2026-12-05.md",
    )
    assert all(path.is_file() for path in paths)
    shared_inputs = None
    for path in paths:
        transcript = path.read_text(encoding="utf-8")
        learner_inputs = [
            line.removeprefix("Ученик> ")
            for line in transcript.splitlines()
            if line.startswith("Ученик> ")
        ]
        assert len(learner_inputs) == 10
        if shared_inputs is None:
            shared_inputs = learner_inputs
        else:
            assert learner_inputs == shared_inputs
        learner_facing = [
            line.removeprefix("RU>").strip()
            for line in transcript.splitlines()
            if line.startswith("RU>")
        ]
        assert learner_facing
        assert not [line for line in learner_facing if _INTERNAL.search(line)]


def test_t4c_explanation_bank_has_thirteen_machine_reviewed_cards_and_wa_ga_answer():
    cards = load_explanations()
    assert len(cards) == 13
    assert all(card["reviewed"] == "machine" for card in cards)
    answer = explanation_facts("почему は и が разные?", cards)
    assert len(answer) == 1
    assert "тему высказывания" in answer[0]
    assert "выделяет, кто" in answer[0]


def test_t4c_live_recast_is_the_gated_corrected_form():
    for persona in ("calm", "friendly", "strict", "concise"):
        path = ROOT / f"eval/results/teacher_talk_live_10_t4c_{persona}_2026-12-05.md"
        transcript = path.read_text(encoding="utf-8")
        assert "Ученик> わたしはが学生です。" in transcript
        assert "JA> わたしは学生です。 (проверено машиной)" in transcript


def test_t4c_wa_ga_recast_passes_the_live_japanese_gate():
    data_dir = Path(os.environ.get("SENSEI_HOME", Path.home() / "Projects/japanese-sensei/data"))
    dictionary_path = Path(
        os.environ.get("SENSEI_DICTIONARY_DB", data_dir / "dictionaries/jmdict.sqlite")
    )
    known_terms = {"わたし", "は", "学生", "です"}
    with DictionaryRepository(dictionary_path) as dictionary:
        validator = JapaneseValidator(dictionary)
        analysis = classify_learner_japanese("わたしはが学生です。", validator, known_terms)
        result = _gated_simple_recast("わたしはが学生です。", analysis, validator, known_terms)
    assert result.get("verified_recast") == "わたしは学生です。"
    assert result.get("recast_status") == "machine_verified"
