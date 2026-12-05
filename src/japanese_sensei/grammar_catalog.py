"""Versioned YAML catalogue for conservative grammar recognition."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True, slots=True)
class GrammarPattern:
    id: str
    level: str
    level_rank: int
    classification: str
    matcher: str
    title_ru: str
    unit_id: str | None
    required_skills: tuple[str, ...]
    notes_ru: str
    issue_prefixes: tuple[str, ...] = ()


_CLASSIFICATIONS = {"supported", "known_error", "context_sensitive"}
_MATCHERS = {
    "none",
    "polite_verb",
    "noun_copula",
    "copula_question",
    "i_adjective_na_noun",
    "case_wo_iku",
    "case_de_iku",
    "case_de_sumu",
    "case_ni_benkyou",
    "i_adjective_ja_nai",
    "no_before_verb",
    "past_time_present",
    "polite_verb_copula",
    "stative_ga",
}
_SKILLS = {"recognize", "recall", "listen", "speak", "write"}


def load_grammar_catalog(path: str | Path | None = None) -> tuple[GrammarPattern, ...]:
    """Load stable, explicit grammar pattern IDs; unknown matcher names fail closed."""
    if path is None:
        path = Path(__file__).resolve().parents[2] / "content" / "grammar" / "catalog.yaml"
    catalog_path = Path(path).expanduser().resolve()
    if not catalog_path.is_file():
        return ()
    try:
        raw: Any = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot load grammar catalogue {catalog_path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError(f"Unsupported grammar catalogue format: {catalog_path}")
    rows = raw.get("patterns")
    if not isinstance(rows, list):
        raise ValueError("Grammar catalogue 'patterns' must be a list")
    result: list[GrammarPattern] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"Grammar pattern #{index + 1} must be a mapping")
        required = {
            "id",
            "level",
            "level_rank",
            "classification",
            "matcher",
            "title_ru",
            "unit_id",
            "required_skills",
            "notes_ru",
        }
        allowed = required | {"issue_prefixes"}
        if not required.issubset(row) or set(row) - allowed:
            raise ValueError(
                f"Grammar pattern #{index + 1} fields mismatch: "
                f"missing={sorted(required - set(row))}, unknown={sorted(set(row) - allowed)}"
            )
        pattern_id = row["id"]
        if not isinstance(pattern_id, str) or not pattern_id.startswith("grammar:"):
            raise ValueError(f"Grammar pattern #{index + 1} has an invalid stable id")
        if pattern_id in seen:
            raise ValueError(f"Duplicate grammar pattern id: {pattern_id}")
        seen.add(pattern_id)
        if row["classification"] not in _CLASSIFICATIONS:
            raise ValueError(f"Unsupported classification for {pattern_id}")
        if row["matcher"] not in _MATCHERS:
            raise ValueError(f"Unsupported matcher for {pattern_id}")
        if isinstance(row["level_rank"], bool) or not isinstance(row["level_rank"], int):
            raise ValueError(f"level_rank must be an integer for {pattern_id}")
        skills = row["required_skills"]
        if not isinstance(skills, list) or any(skill not in _SKILLS for skill in skills):
            raise ValueError(f"required_skills is invalid for {pattern_id}")
        if len(skills) != len(set(skills)):
            raise ValueError(f"required_skills contains duplicates for {pattern_id}")
        issue_prefixes = row.get("issue_prefixes", [])
        if not isinstance(issue_prefixes, list) or any(
            not isinstance(prefix, str) or not prefix for prefix in issue_prefixes
        ):
            raise ValueError(f"issue_prefixes is invalid for {pattern_id}")
        if len(issue_prefixes) != len(set(issue_prefixes)):
            raise ValueError(f"issue_prefixes contains duplicates for {pattern_id}")
        if issue_prefixes and row["classification"] != "known_error":
            raise ValueError(f"Only known_error patterns may declare issue_prefixes: {pattern_id}")
        if row["classification"] == "supported" and not skills:
            raise ValueError(f"Supported grammar pattern {pattern_id} needs mastery skills")
        if row["classification"] != "supported" and skills:
            raise ValueError(f"Non-curriculum pattern {pattern_id} cannot require mastery skills")
        unit_id = row["unit_id"]
        if unit_id is not None and (not isinstance(unit_id, str) or not unit_id.strip()):
            raise ValueError(f"unit_id must be null or a non-empty string for {pattern_id}")
        for field in ("level", "title_ru", "notes_ru"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"{field} must be non-empty for {pattern_id}")
        result.append(
            GrammarPattern(
                id=pattern_id,
                level=row["level"],
                level_rank=row["level_rank"],
                classification=row["classification"],
                matcher=row["matcher"],
                title_ru=row["title_ru"],
                unit_id=unit_id,
                required_skills=tuple(skills),
                notes_ru=row["notes_ru"],
                issue_prefixes=tuple(issue_prefixes),
            )
        )
    return tuple(result)
