from __future__ import annotations

from pathlib import Path

from japanese_sensei.content_builder import build_content, load_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.grammar_catalog import load_grammar_catalog
from japanese_sensei.teacher.talk import _choose_topic, _is_topic_decline
from japanese_sensei.teacher.topics import load_topics, propose_topics

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _available_units() -> set[str]:
    return {
        unit.data["id"]
        for unit in load_content(PROJECT_ROOT / "content" / "levels")
        if unit.data["metadata"].get("publication_status") == "machine_verified"
    }


def test_topic_catalog_references_only_existing_content_db_units_and_grammar_ids(tmp_path):
    topics = load_topics()
    content_db = tmp_path / "content.sqlite"
    build_content(
        PROJECT_ROOT / "content" / "levels",
        content_db,
        PROJECT_ROOT / "data" / "dictionaries" / "jmdict.sqlite",
    )
    grammar_ids = {item.id for item in load_grammar_catalog()}
    assert len(topics) == 12
    with ContentRepository(content_db) as content:
        assert all(
            content.get_unit(unit_id) is not None
            for topic in topics
            for unit_id in topic["unit_ids"]
        )
    assert all(set(topic["grammar_ids"]).issubset(grammar_ids) for topic in topics)


def test_particle_weakness_prioritizes_ha_ga_topic_in_first_or_second_position():
    proposals = propose_topics(
        {
            "level": "A0",
            "available_unit_ids": _available_units(),
            "weak_spots": ["は/が"],
            "seed": 3,
        },
        k=3,
    )
    assert proposals[0].id == "topic:ha-ga-particles"
    assert "grammar:wa-ga-topic-marker" in proposals[0].grammar_ids


def test_topic_selection_respects_due_cards_interests_level_and_i_plus_one():
    topics = load_topics()
    proposals = propose_topics(
        {
            "level": "A0",
            "available_unit_ids": _available_units(),
            "known_unit_ids": ["vocab:ao"],
            "due_ids": ["vocab:ie"],
            "interest_tags": ["home", "daily-life"],
            "seed": 5,
        },
        k=12,
        topics=topics,
    )
    home = next(item for item in proposals if item.id == "topic:home-space")
    assert "due_review" in home.reasons
    assert "learner_interest" in home.reasons
    assert all(len(set(item.unit_ids) - {"vocab:ao"}) <= 2 for item in proposals)
    assert all(item.min_level == "A0" for item in proposals)


def test_recent_topics_are_not_repeated_and_seeded_ties_are_reproducible():
    state = {
        "level": "A0",
        "available_unit_ids": _available_units(),
        "recent_topic_ids": ["topic:visual-art", "topic:home-space", "topic:nature"],
        "seed": 17,
    }
    first = propose_topics(state, k=5)
    second = propose_topics(state, k=5)
    assert [item.id for item in first] == [item.id for item in second]
    assert not {item.id for item in first} & set(state["recent_topic_ids"])
    assert len({item.id for item in first}) == len(first)


def test_learner_can_select_topic_by_number_or_words_and_decline_to_next():
    proposals = [
        item.as_dict()
        for item in propose_topics(
            {"level": "A0", "available_unit_ids": _available_units(), "seed": 3},
            k=8,
        )
    ]
    assert _choose_topic("2", proposals, proposals[0]) == proposals[1]
    voice = next((item for item in proposals if "Голос" in item["title_ru"]), None)
    if voice is not None:
        assert _choose_topic("хочу про голос", proposals, proposals[0]) == voice
    assert _is_topic_decline("другая тема")
    assert _choose_topic("другая тема", proposals, proposals[0]) is None
