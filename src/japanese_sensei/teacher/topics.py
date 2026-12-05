"""Deterministic topic selection over the verified A0/A1 content bank."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.grammar_catalog import load_grammar_catalog

_LEVEL_RANK = {"A0": 0, "A1": 1}
_PARTICLE_SIGNALS = {"particle", "particles", "は/が", "はが", "ga/wa", "wa/ga"}


@dataclass(frozen=True, slots=True)
class TopicProposal:
    id: str
    title_ru: str
    unit_ids: tuple[str, ...]
    grammar_ids: tuple[str, ...]
    min_level: str
    interest_tags: tuple[str, ...]
    score: int
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_topics(path: str | Path | None = None) -> list[dict[str, Any]]:
    topics_path = (
        Path(path).expanduser().resolve()
        if path is not None
        else Path(__file__).resolve().parents[3] / "content" / "teacher" / "topics.yaml"
    )
    raw = yaml.safe_load(topics_path.read_text(encoding="utf-8"))
    if (
        not isinstance(raw, dict)
        or raw.get("version") != 1
        or not isinstance(raw.get("topics"), list)
    ):
        raise ValueError(f"Invalid topic catalogue: {topics_path}")
    grammar_ids = {item.id for item in load_grammar_catalog()}
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for index, item in enumerate(raw["topics"]):
        if not isinstance(item, dict):
            raise ValueError(f"Topic #{index + 1} must be a mapping")
        required = {"id", "title_ru", "unit_ids", "grammar_ids", "min_level", "interest_tags"}
        if set(item) != required:
            raise ValueError(
                f"Topic #{index + 1} fields mismatch: missing={sorted(required - set(item))}, "
                f"unknown={sorted(set(item) - required)}"
            )
        topic_id = item["id"]
        if not isinstance(topic_id, str) or not topic_id.startswith("topic:") or topic_id in seen:
            raise ValueError(f"Topic #{index + 1} has an invalid or duplicate ID")
        seen.add(topic_id)
        if not isinstance(item["title_ru"], str) or not item["title_ru"].strip():
            raise ValueError(f"Topic {topic_id} needs a Russian title")
        if item["min_level"] not in _LEVEL_RANK:
            raise ValueError(f"Topic {topic_id} has an unsupported minimum level")
        for field in ("unit_ids", "grammar_ids", "interest_tags"):
            values = item[field]
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value for value in values
            ):
                raise ValueError(f"Topic {topic_id}.{field} must be a string list")
            if len(values) != len(set(values)):
                raise ValueError(f"Topic {topic_id}.{field} contains duplicates")
        unknown_grammar = set(item["grammar_ids"]) - grammar_ids
        if unknown_grammar:
            raise ValueError(
                f"Topic {topic_id} references unknown grammar IDs: {sorted(unknown_grammar)}"
            )
        if not item["unit_ids"] and not item["grammar_ids"]:
            raise ValueError(f"Topic {topic_id} must reference units or grammar IDs")
        result.append(item)
    return result


def propose_topics(
    learner_state: dict[str, Any],
    *,
    k: int = 3,
    topics: list[dict[str, Any]] | None = None,
) -> list[TopicProposal]:
    """Rank only topics supported by verified units, with reproducible seeded ties."""
    if k < 1:
        raise ValueError("k must be at least one")
    catalogue = topics if topics is not None else load_topics()
    level = str(learner_state.get("level", "A0")).upper()
    if level not in _LEVEL_RANK:
        raise ValueError(f"Unsupported learner level for topic planning: {level}")
    available_units = set(learner_state.get("available_unit_ids", ()))
    known_units = set(learner_state.get("known_unit_ids", ()))
    due_ids = set(learner_state.get("due_ids", ()))
    weak_spots = {str(item).strip().casefold() for item in learner_state.get("weak_spots", ())}
    weak_grammar_ids = set(learner_state.get("weak_grammar_ids", ()))
    interests = {str(item).strip().casefold() for item in learner_state.get("interest_tags", ())}
    recent = set(learner_state.get("recent_topic_ids", ()))
    seed = int(learner_state.get("seed", 1))
    ranked: list[TopicProposal] = []

    for topic in catalogue:
        if topic["id"] in recent or _LEVEL_RANK[topic["min_level"]] > _LEVEL_RANK[level]:
            continue
        unit_ids = tuple(topic["unit_ids"])
        if not set(unit_ids).issubset(available_units):
            continue
        new_units = set(unit_ids) - known_units
        if len(new_units) > 2:
            continue

        grammar_ids = tuple(topic["grammar_ids"])
        reasons: list[str] = []
        score = 2  # current level is within the declared level range
        if set(unit_ids) & due_ids or set(grammar_ids) & due_ids:
            score += 10
            reasons.append("due_review")
        particle_weakness = bool(weak_spots & _PARTICLE_SIGNALS) or any(
            "particle" in item or "は/が" in item for item in weak_spots
        )
        if set(grammar_ids) & weak_grammar_ids or (
            particle_weakness and any("particle" in item or "wa-ga" in item for item in grammar_ids)
        ):
            score += 30
            reasons.append("weak_grammar")
        matching_interests = interests & {tag.casefold() for tag in topic["interest_tags"]}
        if matching_interests:
            score += 4 * len(matching_interests)
            reasons.append("learner_interest")
        if not unit_ids:
            reasons.append("grammar_discussion_only")
        ranked.append(
            TopicProposal(
                id=topic["id"],
                title_ru=topic["title_ru"],
                unit_ids=unit_ids,
                grammar_ids=grammar_ids,
                min_level=topic["min_level"],
                interest_tags=tuple(topic["interest_tags"]),
                score=score,
                reasons=tuple(reasons),
            )
        )

    random.Random(seed).shuffle(ranked)
    ranked.sort(key=lambda proposal: proposal.score, reverse=True)
    return ranked[:k]
