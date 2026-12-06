"""Validate YAML-authored curriculum content and build a read-only SQLite artifact."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.error_tags import ERROR_TAGS
from japanese_sensei.grammar_catalog import load_grammar_catalog
from japanese_sensei.japanese_validator import JapaneseValidator, strip_furigana
from japanese_sensei.skills import skill_for_exercise

CONTENT_SCHEMA_VERSION = 3
_SUPPORTED_PREVIOUS_CONTENT_SCHEMA_VERSIONS = {2}
SUPPORTED_LEVELS = {"A0", "A1", "A2", "B1", "N5", "N4", "N3", "N2"}
UNIT_TYPES = {"kana", "vocabulary", "kanji", "grammar", "expression"}
PRACTICE_ONLY_EXERCISE_KINDS = {
    "choose_meaning",
    "choose_kana",
    "choose_context",
    "choose_sound",
    "identify_kana",
    "copy_kana",
}
ROOT_REQUIRED = {
    "id",
    "type",
    "level",
    "title_ru",
    "explanation_ru",
    "module",
    "patterns",
    "exercises",
}
ROOT_ALLOWED = ROOT_REQUIRED | {
    "prerequisites",
    "headword",
    "meaning_ru",
    "kana",
    "tts",
    "common_mistakes",
    "source",
    "metadata",
}
MODULE_REQUIRED = {"id", "title_ru", "level_rank", "sequence", "position"}
MODULE_ALLOWED = MODULE_REQUIRED | {"description_ru"}
PATTERN_REQUIRED = {"ja", "kana", "tts", "ru", "checked"}
PATTERN_ALLOWED = PATTERN_REQUIRED | {"grammar_pattern_id"}
MISTAKE_REQUIRED = {"wrong", "why_ru", "tag"}
MISTAKE_ALLOWED = MISTAKE_REQUIRED | {"match"}
EXERCISE_REQUIRED = {"kind", "accept"}
EXERCISE_ALLOWED = EXERCISE_REQUIRED | {
    "id",
    "skill",
    "prompt_ru",
    "prompt_ja",
    "hint_ru",
    "answer_mode",
    "accept_partial",
    "choices",
    "mastery_eligible",
    "schedule_eligible",
    "grammar_pattern_id",
}
SOURCE_ALLOWED = {"name", "ref", "license"}
CHECKED_REQUIRED = {"cloud", "native"}
CHECKED_ALLOWED = CHECKED_REQUIRED | {"machine"}
MACHINE_CHECKED_REQUIRED = {"status", "content_hash", "report", "date"}


class ContentBuildError(ValueError):
    """Raised when source content is invalid or cannot be built safely."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys instead of hiding them."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise ContentBuildError("YAML mapping keys must be scalar values") from exc
        if duplicate:
            raise ContentBuildError(f"Duplicate YAML key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


@dataclass(frozen=True, slots=True)
class _Module:
    id: str
    title_ru: str
    level: str
    level_rank: int
    sequence: int
    description_ru: str


@dataclass(frozen=True, slots=True)
class _Unit:
    source_path: Path
    data: dict[str, Any]
    module: _Module
    position: int
    prerequisites: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ContentBuildResult:
    destination: Path
    units: int
    modules: int
    patterns: int
    exercises: int
    content_sha256: str


_CONTENT_SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA user_version = 3;

CREATE TABLE content_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE curriculum_modules (
    id TEXT PRIMARY KEY,
    title_ru TEXT NOT NULL,
    level TEXT NOT NULL,
    level_rank INTEGER NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence >= 0),
    description_ru TEXT NOT NULL DEFAULT '',
    UNIQUE(level_rank, sequence)
);

CREATE TABLE content_units (
    id TEXT PRIMARY KEY,
    unit_type TEXT NOT NULL CHECK (
        unit_type IN ('kana', 'vocabulary', 'kanji', 'grammar', 'expression')
    ),
    level TEXT NOT NULL,
    title_ru TEXT NOT NULL,
    explanation_ru TEXT NOT NULL,
    headword TEXT NOT NULL DEFAULT '',
    meaning_ru TEXT NOT NULL DEFAULT '',
    kana TEXT NOT NULL DEFAULT '',
    tts TEXT NOT NULL DEFAULT '',
    module_id TEXT NOT NULL REFERENCES curriculum_modules(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL CHECK (position >= 0),
    source_name TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    source_license TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    payload_json TEXT NOT NULL,
    UNIQUE(module_id, position)
);
CREATE INDEX idx_content_units_level ON content_units(level, module_id, position);
CREATE INDEX idx_content_units_type ON content_units(unit_type, level);

CREATE TABLE unit_prerequisites (
    unit_id TEXT NOT NULL REFERENCES content_units(id) ON DELETE RESTRICT,
    prerequisite_id TEXT NOT NULL REFERENCES content_units(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL CHECK (position >= 0),
    PRIMARY KEY (unit_id, prerequisite_id),
    CHECK (unit_id <> prerequisite_id)
);

CREATE TABLE content_patterns (
    unit_id TEXT NOT NULL REFERENCES content_units(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    ja TEXT NOT NULL,
    kana TEXT NOT NULL,
    tts TEXT NOT NULL,
    ru TEXT NOT NULL,
    checked_json TEXT NOT NULL,
    grammar_pattern_id TEXT,
    PRIMARY KEY (unit_id, position)
);

CREATE TABLE common_mistakes (
    unit_id TEXT NOT NULL REFERENCES content_units(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    wrong TEXT NOT NULL,
    why_ru TEXT NOT NULL,
    tag TEXT NOT NULL,
    match_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (unit_id, position)
);

CREATE TABLE exercises (
    id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL REFERENCES content_units(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    kind TEXT NOT NULL,
    prompt_ru TEXT NOT NULL DEFAULT '',
    prompt_ja TEXT NOT NULL DEFAULT '',
    hint_ru TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL,
    UNIQUE(unit_id, position)
);
CREATE INDEX idx_exercises_unit ON exercises(unit_id, position);

CREATE TABLE exercise_accepts (
    exercise_id TEXT NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    answer TEXT NOT NULL,
    PRIMARY KEY (exercise_id, position),
    UNIQUE(exercise_id, answer)
);
"""


_JAPANESE_SEGMENT_RE = re.compile(
    r"[ぁ-ゖァ-ヺー\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff々]+"
    r"(?:（[ぁ-ゖ]+）[ぁ-ゖ]*)?[。、「」『』？！・]*"
)


def _error(path: Path, message: str) -> ContentBuildError:
    return ContentBuildError(f"{path}: {message}")


def _mapping(value: Any, path: Path, field: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _error(path, f"'{field}' must be a YAML mapping")
    unknown = set(value) - allowed
    if unknown:
        raise _error(path, f"unknown field(s) in '{field}': {', '.join(sorted(map(str, unknown)))}")
    return value


def _contains_japanese(value: str) -> bool:
    return any(
        0x3040 <= ord(character) <= 0x30FF
        or 0x31F0 <= ord(character) <= 0x31FF
        or 0x3400 <= ord(character) <= 0x9FFF
        or 0xF900 <= ord(character) <= 0xFAFF
        for character in value
    )


def _required_keys(value: dict[str, Any], required: set[str], path: Path, field: str) -> None:
    missing = required - set(value)
    if missing:
        raise _error(path, f"missing field(s) in '{field}': {', '.join(sorted(missing))}")


def _text(value: Any, path: Path, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise _error(path, f"'{field}' must be a string")
    normalized = value.strip()
    if not normalized and not allow_empty:
        raise _error(path, f"'{field}' cannot be empty")
    return normalized


def _nonnegative_int(value: Any, path: Path, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _error(path, f"'{field}' must be a non-negative integer")
    return value


def _string_list(value: Any, path: Path, field: str, *, nonempty: bool) -> list[str]:
    if not isinstance(value, list):
        raise _error(path, f"'{field}' must be a list")
    if nonempty and not value:
        raise _error(path, f"'{field}' must not be empty; at least one item is required")
    result: list[str] = []
    for index, item in enumerate(value):
        result.append(_text(item, path, f"{field}[{index}]"))
    if len(result) != len(set(result)):
        raise _error(path, f"'{field}' cannot contain duplicate values")
    return result


def _accepted_answers(
    value: Any, path: Path, field: str, *, nonempty: bool
) -> tuple[list[str], bool]:
    """Flatten canonical answers and their explicitly authored variants.

    The canonical `text` remains first so CLI feedback has a stable preferred
    answer; variants are exact alternatives, never fuzzy matches.
    """
    if not isinstance(value, list):
        raise _error(path, f"'{field}' must be a list")
    answers: list[str] = []
    has_structured_variant = False
    for index, item in enumerate(value):
        item_field = f"{field}[{index}]"
        if isinstance(item, str):
            answers.append(_text(item, path, item_field))
            continue
        answer = _mapping(item, path, item_field, {"text", "variants"})
        _required_keys(answer, {"text"}, path, item_field)
        canonical = _text(answer["text"], path, f"{item_field}.text")
        variants = _string_list(
            answer.get("variants", []),
            path,
            f"{item_field}.variants",
            nonempty=False,
        )
        if variants:
            has_structured_variant = True
        answers.extend([canonical, *variants])
    if len(answers) != len(set(answers)):
        raise _error(path, f"'{field}' cannot contain duplicate values or variants")
    if nonempty and not answers:
        raise _error(path, f"'{field}' must not be empty; at least one item is required")
    return answers, has_structured_variant


def _json_value(value: Any, path: Path, field: str) -> Any:
    """Reject YAML values that cannot be represented predictably as JSON."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _error(path, f"'{field}' cannot contain NaN or infinity")
        return value
    if isinstance(value, list):
        return [_json_value(item, path, f"{field}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _error(path, f"'{field}' mapping keys must be strings")
            result[key] = _json_value(item, path, f"{field}.{key}")
        return result
    raise _error(path, f"'{field}' contains unsupported YAML value type {type(value).__name__}")


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = yaml.load(stream, Loader=_UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError, ContentBuildError) as exc:
        raise _error(path, str(exc)) from exc
    if not isinstance(data, dict):
        raise _error(path, "YAML document must contain one mapping at its root")
    return data


def _normalize_unit(path: Path, source_root: Path) -> _Unit:
    raw = _mapping(_load_yaml(path), path, "root", ROOT_ALLOWED)
    _required_keys(raw, ROOT_REQUIRED, path, "root")

    unit_id = _text(raw["id"], path, "id")
    unit_type = _text(raw["type"], path, "type")
    if unit_type not in UNIT_TYPES:
        raise _error(path, f"unsupported unit type '{unit_type}'")

    level = _text(raw["level"], path, "level").upper()
    if level not in SUPPORTED_LEVELS:
        allowed_levels = ", ".join(sorted(SUPPORTED_LEVELS))
        raise _error(path, f"unsupported level '{level}'; allowed: {allowed_levels}")

    title_ru = _text(raw["title_ru"], path, "title_ru")
    explanation_ru = _text(raw["explanation_ru"], path, "explanation_ru")

    module_data = _mapping(raw["module"], path, "module", MODULE_ALLOWED)
    _required_keys(module_data, MODULE_REQUIRED, path, "module")
    module_id = _text(module_data["id"], path, "module.id")
    module_title = _text(module_data["title_ru"], path, "module.title_ru")
    level_rank = _nonnegative_int(module_data["level_rank"], path, "module.level_rank")
    sequence = _nonnegative_int(module_data["sequence"], path, "module.sequence")
    position = _nonnegative_int(module_data["position"], path, "module.position")
    description = _text(
        module_data.get("description_ru", ""),
        path,
        "module.description_ru",
        allow_empty=True,
    )
    module = _Module(
        id=module_id,
        title_ru=module_title,
        level=level,
        level_rank=level_rank,
        sequence=sequence,
        description_ru=description,
    )

    prerequisites = tuple(
        _string_list(raw.get("prerequisites", []), path, "prerequisites", nonempty=False)
    )

    patterns_raw = raw["patterns"]
    if not isinstance(patterns_raw, list) or not patterns_raw:
        raise _error(path, "'patterns' must contain at least one example")
    patterns: list[dict[str, Any]] = []
    for index, item in enumerate(patterns_raw):
        pattern = _mapping(item, path, f"patterns[{index}]", PATTERN_ALLOWED)
        _required_keys(pattern, PATTERN_REQUIRED, path, f"patterns[{index}]")
        checked = _mapping(pattern["checked"], path, f"patterns[{index}].checked", CHECKED_ALLOWED)
        _required_keys(checked, CHECKED_REQUIRED, path, f"patterns[{index}].checked")
        for reviewer in CHECKED_REQUIRED:
            if not isinstance(checked[reviewer], bool):
                raise _error(
                    path,
                    f"'patterns[{index}].checked.{reviewer}' must be true or false",
                )
        machine_check = checked.get("machine")
        if machine_check is not None:
            machine_check = _mapping(
                machine_check,
                path,
                f"patterns[{index}].checked.machine",
                MACHINE_CHECKED_REQUIRED,
            )
            _required_keys(
                machine_check,
                MACHINE_CHECKED_REQUIRED,
                path,
                f"patterns[{index}].checked.machine",
            )
            if machine_check["status"] not in {"draft_unverified", "machine_verified"}:
                raise _error(path, f"patterns[{index}].checked.machine.status is invalid")
            if not re.fullmatch(r"[0-9a-f]{64}", str(machine_check["content_hash"])):
                raise _error(path, f"patterns[{index}].checked.machine.content_hash is invalid")
            for field in ("report", "date"):
                _text(machine_check[field], path, f"patterns[{index}].checked.machine.{field}")
        grammar_pattern_id = pattern.get("grammar_pattern_id")
        if grammar_pattern_id is not None:
            grammar_pattern_id = _text(
                grammar_pattern_id, path, f"patterns[{index}].grammar_pattern_id"
            )
            grammar_pattern = next(
                (item for item in load_grammar_catalog() if item.id == grammar_pattern_id), None
            )
            if (
                grammar_pattern is None
                or grammar_pattern.classification != "supported"
                or grammar_pattern.unit_id != unit_id
            ):
                raise _error(
                    path,
                    f"patterns[{index}].grammar_pattern_id must reference a supported "
                    "pattern linked to this curriculum unit",
                )
        patterns.append(
            {
                "ja": _text(pattern["ja"], path, f"patterns[{index}].ja"),
                "kana": _text(pattern["kana"], path, f"patterns[{index}].kana"),
                "tts": _text(pattern["tts"], path, f"patterns[{index}].tts"),
                "ru": _text(pattern["ru"], path, f"patterns[{index}].ru"),
                "checked": {
                    **{reviewer: checked[reviewer] for reviewer in sorted(CHECKED_REQUIRED)},
                    **({"machine": machine_check} if machine_check is not None else {}),
                },
                "grammar_pattern_id": grammar_pattern_id,
            }
        )

    mistakes_raw = raw.get("common_mistakes", [])
    if not isinstance(mistakes_raw, list):
        raise _error(path, "'common_mistakes' must be a list")
    mistakes: list[dict[str, Any]] = []
    for index, item in enumerate(mistakes_raw):
        mistake = _mapping(item, path, f"common_mistakes[{index}]", MISTAKE_ALLOWED)
        _required_keys(mistake, MISTAKE_REQUIRED, path, f"common_mistakes[{index}]")
        match = _string_list(
            mistake.get("match", []),
            path,
            f"common_mistakes[{index}].match",
            nonempty=False,
        )
        mistakes.append(
            {
                "wrong": _text(mistake["wrong"], path, f"common_mistakes[{index}].wrong"),
                "why_ru": _text(mistake["why_ru"], path, f"common_mistakes[{index}].why_ru"),
                "tag": _text(mistake["tag"], path, f"common_mistakes[{index}].tag"),
                "match": match,
            }
        )

    exercises_raw = raw["exercises"]
    if not isinstance(exercises_raw, list) or not exercises_raw:
        raise _error(path, "'exercises' must contain at least one exercise")
    exercises: list[dict[str, Any]] = []
    for index, item in enumerate(exercises_raw):
        exercise = _mapping(item, path, f"exercises[{index}]", EXERCISE_ALLOWED)
        _required_keys(exercise, EXERCISE_REQUIRED, path, f"exercises[{index}]")
        prompt_ru = _text(
            exercise.get("prompt_ru", ""),
            path,
            f"exercises[{index}].prompt_ru",
            allow_empty=True,
        )
        prompt_ja = _text(
            exercise.get("prompt_ja", ""),
            path,
            f"exercises[{index}].prompt_ja",
            allow_empty=True,
        )
        if not prompt_ru and not prompt_ja:
            raise _error(
                path,
                f"exercises[{index}] must provide either 'prompt_ru' or 'prompt_ja'",
            )
        exercise_kind = _text(exercise["kind"], path, f"exercises[{index}].kind")
        declared_skill = _text(
            exercise.get("skill", ""),
            path,
            f"exercises[{index}].skill",
            allow_empty=True,
        )
        try:
            exercise_skill = skill_for_exercise(
                {"kind": exercise_kind, "skill": declared_skill or None}
            )
        except ValueError as exc:
            raise _error(path, f"exercises[{index}].skill: {exc}") from exc
        accepts, has_structured_variant = _accepted_answers(
            exercise["accept"],
            path,
            f"exercises[{index}].accept",
            nonempty=exercise_kind != "free_text",
        )
        accept_partial = _string_list(
            exercise.get("accept_partial", []),
            path,
            f"exercises[{index}].accept_partial",
            nonempty=False,
        )
        choice_kinds = {
            "choose_meaning",
            "choose_kana",
            "choose_context",
            "choose_sound",
        }
        choice_kinds_with_optional_options = choice_kinds | {"identify_kana"}
        choices = _string_list(
            exercise.get("choices", []),
            path,
            f"exercises[{index}].choices",
            nonempty=exercise_kind in choice_kinds,
        )
        if exercise_kind in choice_kinds_with_optional_options and choices:
            if has_structured_variant:
                raise _error(
                    path,
                    f"exercises[{index}].accept variants are not supported for choice exercises; "
                    "every accepted choice must be displayed",
                )
            if not 2 <= len(choices) <= 4:
                raise _error(path, f"exercises[{index}].choices must contain 2–4 options")
            if len(set(choices)) != len(choices):
                raise _error(path, f"exercises[{index}].choices must not contain duplicates")
            if not set(accepts).issubset(choices):
                raise _error(
                    path,
                    f"exercises[{index}].accept must match one of the displayed choices",
                )
        elif choices:
            raise _error(path, f"exercises[{index}].choices is not valid for {exercise_kind}")
        mastery_eligible = exercise.get(
            "mastery_eligible", exercise_kind not in PRACTICE_ONLY_EXERCISE_KINDS
        )
        if not isinstance(mastery_eligible, bool):
            raise _error(path, f"exercises[{index}].mastery_eligible must be a boolean")
        if exercise_kind in PRACTICE_ONLY_EXERCISE_KINDS and mastery_eligible:
            raise _error(
                path,
                f"exercises[{index}] kind {exercise_kind} cannot establish independent mastery",
            )
        default_schedule_eligible = mastery_eligible
        schedule_eligible = exercise.get("schedule_eligible", default_schedule_eligible)
        if not isinstance(schedule_eligible, bool):
            raise _error(path, f"exercises[{index}].schedule_eligible must be a boolean")
        if exercise_kind in PRACTICE_ONLY_EXERCISE_KINDS and schedule_eligible:
            raise _error(
                path,
                f"exercises[{index}] kind {exercise_kind} is practice-only and cannot "
                "receive an FSRS rating",
            )
        if mastery_eligible and not schedule_eligible:
            raise _error(
                path,
                f"exercises[{index}] mastery_eligible requires schedule_eligible",
            )
        exercise_id = _text(
            exercise.get("id", f"{unit_id}:ex:{index + 1}"),
            path,
            f"exercises[{index}].id",
        )
        answer_mode = exercise.get("answer_mode")
        if answer_mode is None:
            answer_mode = (
                "kana_transcription"
                if any(_contains_japanese(answer) for answer in accepts)
                and exercise_kind not in choice_kinds
                else "choice"
                if choices
                else "text"
            )
        if answer_mode not in {"text", "choice", "kana_transcription"}:
            raise _error(
                path,
                f"exercises[{index}].answer_mode must be text, choice or kana_transcription",
            )
        if answer_mode == "choice" and not choices:
            raise _error(path, f"exercises[{index}].answer_mode=choice requires choices")
        grammar_pattern_id = exercise.get("grammar_pattern_id")
        if grammar_pattern_id is not None:
            grammar_pattern_id = _text(
                grammar_pattern_id, path, f"exercises[{index}].grammar_pattern_id"
            )
            grammar_pattern = next(
                (item for item in load_grammar_catalog() if item.id == grammar_pattern_id), None
            )
            if (
                grammar_pattern is None
                or grammar_pattern.classification != "supported"
                or grammar_pattern.unit_id != unit_id
            ):
                raise _error(
                    path,
                    f"exercises[{index}].grammar_pattern_id must reference a supported "
                    "pattern linked to this curriculum unit",
                )
            if exercise_skill not in grammar_pattern.required_skills:
                raise _error(
                    path,
                    f"exercises[{index}].skill is not required by {grammar_pattern_id}",
                )
            if not mastery_eligible or not schedule_eligible:
                raise _error(
                    path,
                    f"exercises[{index}] linked to grammar must be independently mastery- and "
                    "schedule-eligible",
                )
        exercises.append(
            {
                "id": exercise_id,
                "kind": exercise_kind,
                "skill": exercise_skill,
                "prompt_ru": prompt_ru,
                "prompt_ja": prompt_ja,
                "hint_ru": _text(
                    exercise.get("hint_ru", ""),
                    path,
                    f"exercises[{index}].hint_ru",
                    allow_empty=True,
                ),
                "accept": accepts,
                "accept_partial": accept_partial,
                "choices": choices,
                "mastery_eligible": mastery_eligible,
                "schedule_eligible": schedule_eligible,
                "grammar_pattern_id": grammar_pattern_id,
            }
        )
        if "answer_mode" in exercise:
            exercises[-1]["answer_mode"] = answer_mode

    for index, mistake in enumerate(mistakes):
        if mistake["tag"] not in ERROR_TAGS:
            raise _error(
                path,
                f"common_mistakes[{index}].tag is not a supported error tag: {mistake['tag']}",
            )

    source = _mapping(raw.get("source", {}), path, "source", SOURCE_ALLOWED)
    normalized_source = {
        key: _text(source.get(key, ""), path, f"source.{key}", allow_empty=True)
        for key in sorted(SOURCE_ALLOWED)
    }
    metadata = raw.get("metadata", {})
    if not isinstance(metadata, dict):
        raise _error(path, "'metadata' must be a mapping")
    metadata = _json_value(metadata, path, "metadata")
    if "retired" in metadata and not isinstance(metadata["retired"], bool):
        raise _error(path, "metadata.retired must be a boolean")
    publication_status = metadata.get("publication_status", "draft_unverified")
    if not isinstance(publication_status, str) or publication_status not in {
        "draft_unverified",
        "machine_verified",
        "published",
    }:
        raise _error(
            path,
            "metadata.publication_status must be 'draft_unverified', "
            "'machine_verified' or 'published'",
        )
    machine_verification = metadata.get("machine_verification")
    if machine_verification is not None:
        machine_verification = _mapping(
            machine_verification,
            path,
            "metadata.machine_verification",
            MACHINE_CHECKED_REQUIRED,
        )
        _required_keys(
            machine_verification, MACHINE_CHECKED_REQUIRED, path, "metadata.machine_verification"
        )
        if machine_verification["status"] not in {"draft_unverified", "machine_verified"}:
            raise _error(path, "metadata.machine_verification.status is invalid")
        if not re.fullmatch(r"[0-9a-f]{64}", str(machine_verification["content_hash"])):
            raise _error(path, "metadata.machine_verification.content_hash is invalid")
        for field in ("report", "date"):
            _text(machine_verification[field], path, f"metadata.machine_verification.{field}")
    if publication_status == "machine_verified":
        if machine_verification is None or machine_verification["status"] != "machine_verified":
            raise _error(path, "machine_verified content requires metadata.machine_verification")
        if not all(
            pattern["checked"].get("machine", {}).get("status") == "machine_verified"
            and pattern["checked"]["machine"].get("content_hash")
            == machine_verification["content_hash"]
            for pattern in patterns
        ):
            raise _error(path, "machine_verified content requires every pattern machine_verified")
    if publication_status == "published" and not all(
        pattern["checked"]["native"] for pattern in patterns
    ):
        raise _error(
            path,
            "published content requires native review for every curriculum pattern",
        )

    normalized = {
        "id": unit_id,
        "type": unit_type,
        "level": level,
        "title_ru": title_ru,
        "explanation_ru": explanation_ru,
        "headword": _text(raw.get("headword", ""), path, "headword", allow_empty=True),
        "meaning_ru": _text(raw.get("meaning_ru", ""), path, "meaning_ru", allow_empty=True),
        "kana": _text(raw.get("kana", ""), path, "kana", allow_empty=True),
        "tts": _text(raw.get("tts", ""), path, "tts", allow_empty=True),
        "module": {
            "id": module.id,
            "title_ru": module.title_ru,
            "level_rank": module.level_rank,
            "sequence": module.sequence,
            "position": position,
            "description_ru": module.description_ru,
        },
        "prerequisites": list(prerequisites),
        "patterns": patterns,
        "common_mistakes": mistakes,
        "exercises": exercises,
        "source": normalized_source,
        "metadata": metadata,
    }

    relative_path = path.relative_to(source_root)
    if len(relative_path.parts) != 2:
        raise _error(path, "expected content/<level>/<unit>.yaml (one level directory)")
    folder_level = relative_path.parts[0].upper()
    if folder_level != level:
        raise _error(path, f"folder level '{folder_level}' does not match unit level '{level}'")

    return _Unit(
        source_path=path,
        data=normalized,
        module=module,
        position=position,
        prerequisites=prerequisites,
    )


def load_content(source_root: str | Path) -> list[_Unit]:
    """Load and validate every YAML unit, including cross-file curriculum rules."""
    root = Path(source_root).expanduser().resolve()
    if not root.is_dir():
        raise ContentBuildError(f"Content directory does not exist: {root}")

    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in {".yaml", ".yml"}
    )
    if not files:
        raise ContentBuildError(f"No YAML content files found under: {root}")

    units = [_normalize_unit(path, root) for path in files]
    ids: dict[str, _Unit] = {}
    modules: dict[str, _Module] = {}
    module_positions: set[tuple[str, int]] = set()
    module_sequences: set[tuple[int, int]] = set()
    level_ranks: dict[str, int] = {}
    exercise_ids: set[str] = set()

    for unit in units:
        unit_id = unit.data["id"]
        if unit_id in ids:
            raise _error(unit.source_path, f"duplicate content unit id '{unit_id}'")
        ids[unit_id] = unit

        previous_module = modules.get(unit.module.id)
        if previous_module is not None and previous_module != unit.module:
            raise _error(
                unit.source_path,
                f"module '{unit.module.id}' has inconsistent metadata across unit files",
            )
        modules[unit.module.id] = unit.module
        previous_rank = level_ranks.get(unit.module.level)
        if previous_rank is not None and previous_rank != unit.module.level_rank:
            raise _error(
                unit.source_path,
                f"level '{unit.module.level}' has inconsistent level_rank values",
            )
        level_ranks[unit.module.level] = unit.module.level_rank

        module_position = (unit.module.id, unit.position)
        if module_position in module_positions:
            raise _error(
                unit.source_path,
                f"duplicate position {unit.position} in module '{unit.module.id}'",
            )
        module_positions.add(module_position)

        module_sequence = (unit.module.level_rank, unit.module.sequence)
        if previous_module is None and module_sequence in module_sequences:
            other_module = next(
                candidate
                for candidate in modules.values()
                if candidate.level_rank == unit.module.level_rank
                and candidate.sequence == unit.module.sequence
                and candidate.id != unit.module.id
            )
            raise _error(
                unit.source_path,
                f"module sequence {unit.module.sequence} at level_rank {unit.module.level_rank} "
                f"is already used by '{other_module.id}'",
            )
        module_sequences.add(module_sequence)

        for exercise in unit.data["exercises"]:
            exercise_id = exercise["id"]
            if exercise_id in exercise_ids:
                raise _error(unit.source_path, f"duplicate exercise id '{exercise_id}'")
            exercise_ids.add(exercise_id)

    for unit in units:
        unit_order = (unit.module.level_rank, unit.module.sequence)
        for prerequisite_id in unit.prerequisites:
            prerequisite = ids.get(prerequisite_id)
            if prerequisite is None:
                raise _error(
                    unit.source_path,
                    f"unknown prerequisite '{prerequisite_id}'",
                )
            prerequisite_order = (
                prerequisite.module.level_rank,
                prerequisite.module.sequence,
            )
            if prerequisite_order >= unit_order:
                raise _error(
                    unit.source_path,
                    f"prerequisite '{prerequisite_id}' must be introduced in an earlier module",
                )
            if prerequisite.data["metadata"].get("retired", False) and not unit.data[
                "metadata"
            ].get("retired", False):
                raise _error(
                    unit.source_path,
                    f"active unit cannot depend on retired prerequisite '{prerequisite_id}'",
                )

    canonical_root = Path(__file__).resolve().parents[2] / "content" / "levels"
    if root == canonical_root:
        catalogue = load_grammar_catalog()
        for grammar_pattern in catalogue:
            if grammar_pattern.unit_id is None:
                continue
            linked_unit = ids.get(grammar_pattern.unit_id)
            if linked_unit is None:
                raise _error(
                    units[0].source_path,
                    f"grammar pattern {grammar_pattern.id} links to missing unit "
                    f"{grammar_pattern.unit_id}",
                )
            if grammar_pattern.classification != "supported":
                raise _error(
                    linked_unit.source_path,
                    f"only supported grammar patterns may link to curriculum units: "
                    f"{grammar_pattern.id}",
                )
            if grammar_pattern.level_rank != linked_unit.module.level_rank:
                raise _error(
                    linked_unit.source_path,
                    f"grammar pattern {grammar_pattern.id} level rank does not match its unit",
                )
            linked_exercises = [
                exercise
                for exercise in linked_unit.data["exercises"]
                if exercise.get("grammar_pattern_id") == grammar_pattern.id
            ]
            linked_patterns = [
                pattern
                for pattern in linked_unit.data["patterns"]
                if pattern.get("grammar_pattern_id") == grammar_pattern.id
            ]
            if not linked_patterns:
                raise _error(
                    linked_unit.source_path,
                    f"grammar pattern {grammar_pattern.id} is missing a linked curriculum pattern",
                )
            linked_skills = {exercise["skill"] for exercise in linked_exercises}
            missing_skills = set(grammar_pattern.required_skills) - linked_skills
            if missing_skills:
                raise _error(
                    linked_unit.source_path,
                    f"grammar pattern {grammar_pattern.id} is missing linked exercises for skills: "
                    + ", ".join(sorted(missing_skills)),
                )

    return sorted(
        units,
        key=lambda unit: (
            unit.module.level_rank,
            unit.module.sequence,
            unit.position,
            unit.data["id"],
        ),
    )


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def machine_content_hash(unit_data: dict[str, Any]) -> str:
    """Hash authored unit content while excluding the verifier's own status stamp."""
    value = json.loads(_json_dumps(unit_data))
    metadata = value.get("metadata", {})
    metadata.pop("machine_verification", None)
    metadata.pop("publication_status", None)
    for pattern in value.get("patterns", []):
        pattern.get("checked", {}).pop("machine", None)
    return hashlib.sha256(_json_dumps(value).encode("utf-8")).hexdigest()


def _content_digest(units: list[_Unit]) -> str:
    """Hash the normalized curriculum, independent of filesystem location/order."""
    manifest = [
        {
            "unit": unit.data,
            "module": {
                "id": unit.module.id,
                "title_ru": unit.module.title_ru,
                "level": unit.module.level,
                "level_rank": unit.module.level_rank,
                "sequence": unit.module.sequence,
                "description_ru": unit.module.description_ru,
            },
            "position": unit.position,
            "prerequisites": list(unit.prerequisites),
        }
        for unit in units
    ]
    return hashlib.sha256(_json_dumps(manifest).encode("utf-8")).hexdigest()


def _existing_content_unit_ids(destination: Path) -> set[str]:
    """Read the previous artifact so learner-referenced IDs cannot disappear."""
    if not destination.is_file():
        return set()
    uri = f"{destination.as_uri()}?mode=ro"
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(uri, uri=True)
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in {
            CONTENT_SCHEMA_VERSION,
            *_SUPPORTED_PREVIOUS_CONTENT_SCHEMA_VERSIONS,
        }:
            raise ContentBuildError(
                "Cannot safely replace existing content database with unsupported schema "
                f"{version}; supported versions are "
                f"{sorted(_SUPPORTED_PREVIOUS_CONTENT_SCHEMA_VERSIONS | {CONTENT_SCHEMA_VERSION})}"
            )
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "content_units" not in tables:
            raise ContentBuildError(
                "Cannot safely replace existing database without content_units; move it aside "
                "only after verifying its contents"
            )
        unit_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(content_units)").fetchall()
        }
        if "id" not in unit_columns:
            raise ContentBuildError(
                "Cannot safely replace existing content database without content_units.id"
            )
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ContentBuildError(f"Cannot safely replace corrupt content database: {integrity}")
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise ContentBuildError(
                "Cannot safely replace content database with foreign-key violations: "
                f"{[tuple(row) for row in foreign_key_errors[:5]]}"
            )
        return {
            str(row[0]) for row in connection.execute("SELECT id FROM content_units").fetchall()
        }
    except sqlite3.Error as exc:
        raise ContentBuildError(
            f"Cannot inspect existing content database before replacement: {exc}"
        ) from exc
    finally:
        if connection is not None:
            connection.close()


def _cleanup_interrupted_builds(destination: Path) -> None:
    """Remove only this builder's abandoned temp DBs while holding its directory lock."""
    prefix = f".{destination.name}."
    for candidate in destination.parent.glob(f"{prefix}*.tmp"):
        candidate.unlink(missing_ok=True)
        for suffix in ("-journal", "-wal", "-shm"):
            Path(f"{candidate}{suffix}").unlink(missing_ok=True)


def _fsync_directory(directory: Path) -> None:
    """Persist a completed rename where the platform supports directory fsync."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_database(units: list[_Unit], destination: Path) -> ContentBuildResult:
    modules = {unit.module.id: unit.module for unit in units}
    content_sha256 = _content_digest(units)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_handle = tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent, delete=False
    )
    temp_path = Path(temp_handle.name)
    temp_handle.close()

    pattern_count = 0
    exercise_count = 0
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(temp_path)
        connection.row_factory = sqlite3.Row
        connection.executescript(_CONTENT_SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        built_at = datetime.now(UTC).isoformat(timespec="seconds")
        metadata = {
            "content_schema_version": str(CONTENT_SCHEMA_VERSION),
            "built_at": built_at,
            "unit_count": str(len(units)),
            "module_count": str(len(modules)),
            "source": "yaml",
            "content_sha256": content_sha256,
        }
        connection.executemany(
            "INSERT INTO content_meta(key, value) VALUES (?, ?)",
            sorted(metadata.items()),
        )
        connection.executemany(
            """INSERT INTO curriculum_modules (
                id, title_ru, level, level_rank, sequence, description_ru
            ) VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (
                    module.id,
                    module.title_ru,
                    module.level,
                    module.level_rank,
                    module.sequence,
                    module.description_ru,
                )
                for module in sorted(
                    modules.values(), key=lambda item: (item.level_rank, item.sequence, item.id)
                )
            ],
        )

        for unit in units:
            data = unit.data
            source = data["source"]
            connection.execute(
                """INSERT INTO content_units (
                    id, unit_type, level, title_ru, explanation_ru, headword, meaning_ru,
                    kana, tts, module_id, position, source_name, source_ref,
                    source_license, metadata_json, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data["id"],
                    data["type"],
                    data["level"],
                    data["title_ru"],
                    data["explanation_ru"],
                    data["headword"],
                    data["meaning_ru"],
                    data["kana"],
                    data["tts"],
                    unit.module.id,
                    unit.position,
                    source["name"],
                    source["ref"],
                    source["license"],
                    _json_dumps(data["metadata"]),
                    _json_dumps(data),
                ),
            )

        for unit in units:
            data = unit.data
            connection.executemany(
                """INSERT INTO unit_prerequisites(unit_id, prerequisite_id, position)
                   VALUES (?, ?, ?)""",
                [
                    (data["id"], prerequisite_id, index)
                    for index, prerequisite_id in enumerate(unit.prerequisites)
                ],
            )
            connection.executemany(
                """INSERT INTO content_patterns(
                    unit_id, position, ja, kana, tts, ru, checked_json, grammar_pattern_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        data["id"],
                        index,
                        pattern["ja"],
                        pattern["kana"],
                        pattern["tts"],
                        pattern["ru"],
                        _json_dumps(pattern["checked"]),
                        pattern["grammar_pattern_id"],
                    )
                    for index, pattern in enumerate(data["patterns"])
                ],
            )
            pattern_count += len(data["patterns"])

            connection.executemany(
                """INSERT INTO common_mistakes(
                    unit_id, position, wrong, why_ru, tag, match_json
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (
                        data["id"],
                        index,
                        mistake["wrong"],
                        mistake["why_ru"],
                        mistake["tag"],
                        _json_dumps(mistake["match"]),
                    )
                    for index, mistake in enumerate(data["common_mistakes"])
                ],
            )

            for index, exercise in enumerate(data["exercises"]):
                connection.execute(
                    """INSERT INTO exercises(
                        id, unit_id, position, kind, prompt_ru, prompt_ja, hint_ru, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        exercise["id"],
                        data["id"],
                        index,
                        exercise["kind"],
                        exercise["prompt_ru"],
                        exercise["prompt_ja"],
                        exercise["hint_ru"],
                        _json_dumps(exercise),
                    ),
                )
                connection.executemany(
                    "INSERT INTO exercise_accepts(exercise_id, position, answer) VALUES (?, ?, ?)",
                    [
                        (exercise["id"], answer_index, answer)
                        for answer_index, answer in enumerate(exercise["accept"])
                    ],
                )
                exercise_count += 1

        connection.commit()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ContentBuildError(f"SQLite integrity check failed: {integrity}")
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_errors:
            raise ContentBuildError(
                "SQLite foreign-key check failed before publication: "
                f"{[tuple(row) for row in foreign_key_errors[:5]]}"
            )
        connection.close()
        connection = None
        with temp_path.open("rb") as artifact:
            os.fsync(artifact.fileno())
        os.replace(temp_path, destination)
        try:
            _fsync_directory(destination.parent)
        except OSError as exc:
            raise ContentBuildError(
                "Content database was published, but syncing its parent directory failed; "
                f"durability after sudden power loss is uncertain: {exc}"
            ) from exc
    except BaseException:
        if connection is not None:
            connection.rollback()
            connection.close()
        temp_path.unlink(missing_ok=True)
        for suffix in ("-journal", "-wal", "-shm"):
            Path(f"{temp_path}{suffix}").unlink(missing_ok=True)
        raise

    return ContentBuildResult(
        destination=destination,
        units=len(units),
        modules=len(modules),
        patterns=pattern_count,
        exercises=exercise_count,
        content_sha256=content_sha256,
    )


def _validate_japanese_content(units: list[_Unit], dictionary_path: str | Path) -> None:
    units_by_id = {unit.data["id"]: unit.data for unit in units}
    with DictionaryRepository(dictionary_path) as dictionary:
        validator = JapaneseValidator(dictionary)
        for unit in units:
            data = unit.data
            if data["type"] == "kanji":
                continue
            metadata = data["metadata"]
            entry_id = metadata.get("jmdict_entry_id")
            expected_glosses = metadata.get("jmdict_glosses")
            if entry_id is not None:
                if not isinstance(entry_id, str) or not entry_id.isdigit():
                    raise _error(
                        unit.source_path, "metadata.jmdict_entry_id must be a numeric string"
                    )
                if (
                    not isinstance(expected_glosses, list)
                    or not expected_glosses
                    or any(
                        not isinstance(item, str) or not item.strip() for item in expected_glosses
                    )
                ):
                    raise _error(
                        unit.source_path,
                        "metadata.jmdict_glosses must be a non-empty list of strings",
                    )
                reading = data["kana"] or data["headword"]
                if not dictionary.entry_has_form(entry_id, data["headword"], reading):
                    raise _error(
                        unit.source_path,
                        f"JMdict entry {entry_id} does not contain "
                        f"{data['headword']!r} with reading {reading!r}",
                    )
                entry_glosses = dictionary.entry_glosses(entry_id)
                missing_glosses = [
                    expected
                    for expected in expected_glosses
                    if not any(expected.casefold() in actual.casefold() for actual in entry_glosses)
                ]
                if missing_glosses:
                    raise _error(
                        unit.source_path,
                        f"JMdict entry {entry_id} is missing expected English gloss(es): "
                        + ", ".join(missing_glosses),
                    )
            elif expected_glosses is not None:
                raise _error(
                    unit.source_path,
                    "metadata.jmdict_glosses requires metadata.jmdict_entry_id",
                )
            known_terms: set[str] = set()
            for prerequisite_id in unit.prerequisites:
                prerequisite = units_by_id[prerequisite_id]
                known_terms.update(
                    value
                    for value in (
                        prerequisite["headword"],
                        prerequisite["kana"],
                        prerequisite["tts"],
                    )
                    if value
                )
                known_terms.update(
                    strip_furigana(value)
                    for value in (
                        prerequisite["headword"],
                        prerequisite["kana"],
                        prerequisite["tts"],
                    )
                    if value
                )
                for prerequisite_pattern in prerequisite["patterns"]:
                    known_terms.update(
                        value
                        for value in (
                            prerequisite_pattern["ja"],
                            prerequisite_pattern["kana"],
                        )
                        if value
                    )
                    known_terms.update(
                        strip_furigana(value)
                        for value in (prerequisite_pattern["ja"], prerequisite_pattern["kana"])
                        if value
                    )
            if data["type"] == "kana" and data["headword"]:
                known_terms.add(data["headword"])

            japanese_fields = (
                ([("headword", data["headword"])] if data["headword"] else [])
                + ([("kana", data["kana"])] if data["kana"] else [])
                + ([("tts", data["tts"])] if data["tts"] else [])
                + (
                    [
                        (f"patterns[{index}].ja", pattern["ja"])
                        for index, pattern in enumerate(data["patterns"])
                    ]
                    + [
                        (f"patterns[{index}].kana", pattern["kana"])
                        for index, pattern in enumerate(data["patterns"])
                    ]
                    + [
                        (f"patterns[{index}].tts", pattern["tts"])
                        for index, pattern in enumerate(data["patterns"])
                    ]
                )
            )
            japanese_fields.extend(
                (f"exercises[{index}].prompt_ja", exercise["prompt_ja"])
                for index, exercise in enumerate(data["exercises"])
                if exercise["prompt_ja"]
            )
            for field_name in ("title_ru", "explanation_ru", "meaning_ru"):
                value = data[field_name]
                if value and _contains_japanese(value):
                    japanese_fields.extend(
                        (f"{field_name}[{segment_index}]", segment)
                        for segment_index, segment in enumerate(_JAPANESE_SEGMENT_RE.findall(value))
                    )
            for index, mistake in enumerate(data["common_mistakes"]):
                for field_name in ("wrong", "why_ru"):
                    value = mistake[field_name]
                    if value and _contains_japanese(value):
                        japanese_fields.extend(
                            (
                                f"common_mistakes[{index}].{field_name}[{segment_index}]",
                                segment,
                            )
                            for segment_index, segment in enumerate(
                                _JAPANESE_SEGMENT_RE.findall(value)
                            )
                        )
                for match_index, match in enumerate(mistake["match"]):
                    if _contains_japanese(match):
                        japanese_fields.extend(
                            (
                                f"common_mistakes[{index}].match[{match_index}][{segment_index}]",
                                segment,
                            )
                            for segment_index, segment in enumerate(
                                _JAPANESE_SEGMENT_RE.findall(match)
                            )
                        )
            for index, exercise in enumerate(data["exercises"]):
                for field_name in ("prompt_ru", "hint_ru"):
                    value = exercise[field_name]
                    if value and _contains_japanese(value):
                        japanese_fields.extend(
                            (
                                f"exercises[{index}].{field_name}[{segment_index}]",
                                segment,
                            )
                            for segment_index, segment in enumerate(
                                _JAPANESE_SEGMENT_RE.findall(value)
                            )
                        )
                for option_index, option in enumerate(exercise["choices"]):
                    if _contains_japanese(option):
                        japanese_fields.append(
                            (f"exercises[{index}].choices[{option_index}]", option)
                        )
            japanese_fields.extend(
                (f"exercises[{index}].accept[{answer_index}]", answer)
                for index, exercise in enumerate(data["exercises"])
                for answer_index, answer in enumerate(exercise["accept"])
                if _contains_japanese(answer)
            )
            japanese_fields.extend(
                (f"exercises[{index}].accept_partial[{answer_index}]", answer)
                for index, exercise in enumerate(data["exercises"])
                for answer_index, answer in enumerate(exercise["accept_partial"])
                if _contains_japanese(answer)
            )
            for field_name, japanese_text in japanese_fields:
                exercise_known_terms = known_terms
                if (
                    field_name.startswith(("patterns[", "exercises[", "explanation_ru"))
                    and data["headword"]
                ):
                    exercise_known_terms = known_terms | {data["headword"]}
                result = validator.validate(
                    japanese_text,
                    known_terms=exercise_known_terms,
                    max_new_terms=(
                        99
                        if ".prompt_ru" in field_name
                        or ".hint_ru" in field_name
                        or ".choices[" in field_name
                        else 1
                    ),
                    require_furigana=data["level"] == "A0",
                )
                if not result.accepted:
                    raise _error(
                        unit.source_path,
                        f"Japanese validation failed in {field_name}: {'; '.join(result.issues)}",
                    )


def build_content(
    source_root: str | Path,
    destination: str | Path,
    dictionary_path: str | Path | None = None,
) -> ContentBuildResult:
    """Build a fresh SQLite content artifact atomically from validated YAML files."""
    units = load_content(source_root)
    for unit in units:
        metadata = unit.data["metadata"]
        if metadata.get("publication_status") != "machine_verified":
            continue
        verification = metadata.get("machine_verification", {})
        actual_hash = machine_content_hash(unit.data)
        if verification.get("content_hash") != actual_hash:
            raise ContentBuildError(
                f"machine verification is stale for {unit.data['id']}; "
                "run tools/verify_content.py --check before building"
            )
    output_path = Path(destination).expanduser().resolve()
    has_dictionary_references = any(
        unit.data["metadata"].get("jmdict_entry_id") is not None for unit in units
    )
    if has_dictionary_references and dictionary_path is None:
        raise ContentBuildError(
            "A JMdict database is required to build content with explicit "
            "metadata.jmdict_entry_id references"
        )
    if dictionary_path is not None:
        _validate_japanese_content(units, dictionary_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # flock on the destination directory serializes builders across processes
    # without creating a lock-file artifact that could survive a crash.
    directory_fd = os.open(output_path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        _cleanup_interrupted_builds(output_path)
        previous_ids = _existing_content_unit_ids(output_path)
        current_ids = {unit.data["id"] for unit in units}
        removed_ids = sorted(previous_ids - current_ids)
        if removed_ids:
            raise ContentBuildError(
                "Content IDs cannot be deleted because learner cards reference them: "
                + ", ".join(removed_ids)
                + ". Keep each YAML unit and mark metadata.retired: true instead."
            )
        return _write_database(units, output_path)
    finally:
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_UN)
        finally:
            os.close(directory_fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Japanese Sensei YAML content and build content.sqlite."
    )
    project_root = Path(__file__).resolve().parents[2]
    parser.add_argument(
        "--source",
        type=Path,
        default=project_root / "content" / "levels",
        help="Directory containing one YAML file per unit under level folders.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "data" / "content.sqlite",
        help="Path for the generated SQLite content database.",
    )
    parser.add_argument(
        "--dictionary",
        type=Path,
        default=project_root / "data" / "dictionaries" / "jmdict.sqlite",
        help="Read-only JMdict SQLite database used to validate Japanese text.",
    )
    args = parser.parse_args(argv)
    try:
        result = build_content(args.source, args.output, args.dictionary)
    except KeyboardInterrupt:
        print(
            "Content build interrupted; the previously published database is retained.",
            file=sys.stderr,
        )
        return 130
    except (ContentBuildError, OSError, sqlite3.Error) as exc:
        print(f"Content build failed: {exc}", file=sys.stderr)
        return 2

    print(
        "Content database built: "
        f"{result.units} units, {result.modules} modules, "
        f"{result.patterns} patterns, {result.exercises} exercises\n"
        f"Content SHA-256: {result.content_sha256}\n"
        f"Output: {result.destination}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
