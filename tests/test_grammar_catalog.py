from __future__ import annotations

import pytest

from japanese_sensei.grammar_catalog import load_grammar_catalog


def test_grammar_catalog_has_stable_unique_ids_and_conservative_categories():
    patterns = load_grammar_catalog()
    ids = [pattern.id for pattern in patterns]

    assert patterns
    assert len(ids) == len(set(ids))
    assert all(pattern.id.startswith("grammar:") for pattern in patterns)
    assert {pattern.classification for pattern in patterns} == {
        "supported",
        "known_error",
        "context_sensitive",
    }
    assert {pattern.id: pattern.unit_id for pattern in patterns if pattern.unit_id is not None} == {
        "grammar:noun-copula-desu": "vocab:kao"
    }
    assert all(
        pattern.required_skills for pattern in patterns if pattern.classification == "supported"
    )
    assert all(
        pattern.classification == "known_error" or not pattern.issue_prefixes
        for pattern in patterns
    )


def test_grammar_catalog_fails_closed_on_unknown_matchers(tmp_path):
    path = tmp_path / "catalog.yaml"
    path.write_text(
        """version: 1
patterns:
  - id: grammar:bad
    level: N5
    level_rank: 10
    classification: supported
    matcher: llm_decides
    title_ru: Недопустимый шаблон
    unit_id: null
    required_skills: [recall]
    notes_ru: Модель не может быть источником языковой истины.
""",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unsupported matcher"):
        load_grammar_catalog(path)
