from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.teacher.explanations import explanation_facts, load_explanations


def test_explanation_cards_cover_core_a0_a1_points_without_internal_language():
    cards = load_explanations()
    ids = {card["id"] for card in cards}
    assert len(cards) >= 10
    assert any("wa-ga" in card_id for card_id in ids)
    assert any("counters" in card_id for card_id in ids)
    assert all(card["reviewed"] == "machine" for card in cards)
    assert all(len(card["explanation_ru"]) >= 30 for card in cards)
    for card in cards:
        lowered = card["explanation_ru"].casefold()
        assert not any(
            phrase in lowered
            for phrase in ("каталог", "проверенный курс", "проверенных машиной", "fallback", "слот")
        )


def test_wa_ga_question_resolves_to_a_human_explanation():
    facts = explanation_facts("почему は и が разные?", load_explanations())
    assert len(facts) == 1
    assert "тему высказывания" in facts[0]
    assert "выделяет, кто" in facts[0]


def test_every_authored_japanese_explanation_example_passes_gate():
    dictionary_path = (
        Path(__file__).resolve().parents[1] / "data" / "dictionaries" / "jmdict.sqlite"
    )
    known_terms = {"かお", "かおです。", "あ", "あお", "いえ", "こえ"}
    with DictionaryRepository(dictionary_path) as dictionary:
        cards = load_explanations(
            validator=JapaneseValidator(dictionary),
            known_terms=known_terms,
        )
    assert cards


def test_invalid_japanese_explanation_example_fails_closed(tmp_path):
    card = {
        "id": "grammar:bad-example",
        "title_ru": "Неверный пример",
        "level": "A0",
        "reviewed": "machine",
        "keywords": ["пример"],
        "explanation_ru": "Это достаточно длинное объяснение для проверки карточки.",
        "examples": [
            {
                "ja": "未知の文です。",
                "grammar_ids": ["grammar:noun-copula-desu"],
                "unit_id": "teacher:test",
                "allowed_terms": ["未知", "の", "文", "です"],
            }
        ],
    }
    (tmp_path / "bad.yaml").write_text(
        yaml.safe_dump({"version": 1, **card}, allow_unicode=True), encoding="utf-8"
    )
    dictionary_path = (
        Path(__file__).resolve().parents[1] / "data" / "dictionaries" / "jmdict.sqlite"
    )
    with DictionaryRepository(dictionary_path) as dictionary:
        with pytest.raises(ValueError, match="Unverified Japanese term|failed gate"):
            load_explanations(
                tmp_path,
                validator=JapaneseValidator(dictionary),
                known_terms=set(),
            )
