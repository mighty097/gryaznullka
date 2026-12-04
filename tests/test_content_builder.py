from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
import yaml

from japanese_sensei.content_builder import ContentBuildError, build_content, load_content
from japanese_sensei.content_reader import ContentRepository
from japanese_sensei.dictionary import build_dictionary

LEVEL_RANKS = {"A0": 0, "A1": 1, "A2": 2, "B1": 3, "N5": 4, "N4": 5, "N3": 6, "N2": 7}


def _unit(
    unit_id: str,
    unit_type: str,
    title: str,
    module_id: str,
    sequence: int,
    position: int,
    *,
    prerequisites: list[str] | None = None,
    level: str = "A0",
) -> dict:
    return {
        "id": unit_id,
        "type": unit_type,
        "level": level,
        "title_ru": title,
        "explanation_ru": f"Пояснение: {title}.",
        "module": {
            "id": module_id,
            "title_ru": module_id,
            "level_rank": LEVEL_RANKS[level],
            "sequence": sequence,
            "position": position,
            "description_ru": "Учебный модуль.",
        },
        "prerequisites": prerequisites or [],
        "patterns": [
            {
                "ja": "私は学生です。",
                "kana": "わたしはがくせいです。",
                "tts": "わたしわがくせいです。",
                "ru": "Я студент.",
                "checked": {"cloud": True, "native": False},
            }
        ],
        "common_mistakes": [
            {
                "wrong": "Выбирает неверный перевод.",
                "why_ru": "Сверь значение с переводом в учебной единице.",
                "tag": "vocab-confusion",
            }
        ],
        "exercises": [
            {
                "kind": "translate_ru_ja",
                "prompt_ru": "Я студент.",
                "accept": ["私は学生です。", "わたしはがくせいです。"],
            }
        ],
        "source": {"name": "fixture", "ref": "", "license": "project-authored"},
        "metadata": {"fixture": True},
    }


def _write(root: Path, filename: str, data: dict, folder: str = "a0") -> Path:
    directory = root / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _valid_sources(root: Path) -> Path:
    source = root / "content" / "levels"
    _write(
        source,
        "vocab-watashi.yaml",
        _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10),
    )
    _write(
        source,
        "vocab-gakusei.yaml",
        _unit("vocab:gakusei", "vocabulary", "Студент", "a0-words", 10, 20),
    )
    _write(
        source,
        "gram-wa-desu.yaml",
        _unit(
            "gram:wa-desu",
            "grammar",
            "X は Y です",
            "a0-sentences",
            20,
            10,
            prerequisites=["vocab:watashi", "vocab:gakusei"],
        ),
    )
    return source


def _small_dictionary(path: Path) -> Path:
    source = path / "jmdict.json"
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "dictDate": "test",
                "languages": ["all"],
                "words": [
                    {
                        "id": "1",
                        "kanji": [],
                        "kana": [
                            {
                                "text": "ねこ",
                                "common": True,
                                "tags": [],
                                "appliesToKanji": ["*"],
                            }
                        ],
                        "sense": [
                            {
                                "partOfSpeech": ["n"],
                                "gloss": [{"lang": "eng", "text": "cat"}],
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    destination = path / "jmdict.sqlite"
    build_dictionary(source, destination)
    return destination


def test_builds_normalized_content_database_and_reader_can_retrieve_it(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"

    result = build_content(source, destination)

    assert (result.units, result.modules, result.patterns, result.exercises) == (3, 2, 3, 3)
    assert len(result.content_sha256) == 64
    with ContentRepository(destination) as content:
        assert content.get_metadata()["content_sha256"] == result.content_sha256
        modules = content.list_modules()
        assert [module["id"] for module in modules] == ["a0-words", "a0-sentences"]
        unit = content.get_unit("gram:wa-desu")
        assert unit is not None
        assert unit["prerequisites"] == ["vocab:watashi", "vocab:gakusei"]
        assert unit["patterns"][0]["tts"] == "わたしわがくせいです。"
        assert unit["patterns"][0]["checked"] == {"cloud": True, "native": False}
        assert unit["common_mistakes"][0]["tag"] == "vocab-confusion"
        assert unit["exercises"][0]["accept"] == ["私は学生です。", "わたしはがくせいです。"]
        assert unit["exercises"][0]["skill"] == "recall"
        assert unit["exercises"][0]["choices"] == []


def test_content_hash_is_stable_for_same_curriculum_and_changes_with_content(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    first = build_content(source, tmp_path / "first.sqlite")
    second = build_content(source, tmp_path / "second.sqlite")
    relocated_source = _valid_sources(tmp_path / "relocated")
    relocated = build_content(relocated_source, tmp_path / "relocated.sqlite")

    assert first.content_sha256 == second.content_sha256
    assert relocated.content_sha256 == first.content_sha256

    unit_path = source / "a0" / "vocab-watashi.yaml"
    unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    unit["explanation_ru"] = "Изменённое авторское объяснение."
    _write(source, "vocab-watashi.yaml", unit)
    changed = build_content(source, tmp_path / "changed.sqlite")

    assert changed.content_sha256 != first.content_sha256


def test_rebuild_cannot_delete_existing_content_ids_but_can_retire_them(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    extra = _unit("vocab:extra", "vocabulary", "Дополнительное слово", "a0-words", 10, 30)
    _write(source, "vocab-extra.yaml", extra)
    destination = tmp_path / "content.sqlite"
    build_content(source, destination)
    before = destination.read_bytes()

    (source / "a0" / "vocab-extra.yaml").unlink()
    with pytest.raises(ContentBuildError, match="Content IDs cannot be deleted.*vocab:extra"):
        build_content(source, destination)
    assert destination.read_bytes() == before

    extra["metadata"]["retired"] = True
    _write(source, "vocab-extra.yaml", extra)
    build_content(source, destination)
    with ContentRepository(destination) as content:
        retired = content.get_unit("vocab:extra")
    assert retired is not None
    assert retired["metadata"]["retired"] is True


def test_active_unit_cannot_depend_on_retired_prerequisite(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    prerequisite_path = source / "a0" / "vocab-watashi.yaml"
    prerequisite = yaml.safe_load(prerequisite_path.read_text(encoding="utf-8"))
    prerequisite["metadata"]["retired"] = True
    _write(source, "vocab-watashi.yaml", prerequisite)

    with pytest.raises(
        ContentBuildError, match="active unit cannot depend on retired prerequisite"
    ):
        build_content(source, tmp_path / "content.sqlite")


def test_rebuild_refuses_to_replace_existing_content_database_with_foreign_key_errors(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "content.sqlite"
    build_content(source, destination)

    connection = sqlite3.connect(destination)
    try:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("DELETE FROM curriculum_modules WHERE id = 'a0-words'")
        connection.commit()
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        connection.close()
    corrupt_bytes = destination.read_bytes()

    with pytest.raises(ContentBuildError, match="foreign-key violations"):
        build_content(source, destination)

    assert destination.read_bytes() == corrupt_bytes


def test_choice_exercise_persists_declared_skill_and_display_options(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["exercises"] = [
        {
            "kind": "choose_meaning",
            "skill": "recognize",
            "prompt_ja": "ねこ",
            "prompt_ru": "Выбери значение.",
            "choices": ["кот", "дом", "дерево"],
            "accept": ["кот"],
        }
    ]
    _write(source, "vocab-watashi.yaml", unit)
    destination = tmp_path / "content.sqlite"

    build_content(source, destination)

    with ContentRepository(destination) as content:
        exercise = content.get_unit("vocab:watashi")["exercises"][0]
    assert exercise["skill"] == "recognize"
    assert exercise["choices"] == ["кот", "дом", "дерево"]
    assert exercise["accept"] == ["кот"]
    assert exercise["mastery_eligible"] is False
    assert exercise["schedule_eligible"] is False


def test_copy_exercise_defaults_to_practice_only_and_unscheduled(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("kana:a", "kana", "あ", "a0-kana", 10, 10)
    unit["exercises"] = [{"kind": "copy_kana", "prompt_ja": "あ", "accept": ["あ"]}]
    _write(source, "kana-a.yaml", unit)
    destination = tmp_path / "content.sqlite"

    build_content(source, destination)

    with ContentRepository(destination) as content:
        exercise = content.get_unit("kana:a")["exercises"][0]
    assert exercise["mastery_eligible"] is False
    assert exercise["schedule_eligible"] is False


def test_choice_exercise_cannot_be_marked_mastery_eligible(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["exercises"] = [
        {
            "kind": "choose_meaning",
            "mastery_eligible": True,
            "prompt_ru": "Выбери значение.",
            "choices": ["кот", "дом"],
            "accept": ["кот"],
        }
    ]
    _write(source, "vocab-neko.yaml", unit)

    with pytest.raises(ContentBuildError, match="cannot establish independent mastery"):
        build_content(source, tmp_path / "content.sqlite")


def test_practice_only_choice_cannot_receive_an_fsrs_rating(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["exercises"] = [
        {
            "kind": "choose_context",
            "skill": "recognize",
            "mastery_eligible": False,
            "schedule_eligible": True,
            "prompt_ru": "Выбери категорию.",
            "choices": ["животное", "растение"],
            "accept": ["животное"],
        }
    ]
    _write(source, "vocab-neko.yaml", unit)

    with pytest.raises(ContentBuildError, match="cannot receive an FSRS rating"):
        build_content(source, tmp_path / "content.sqlite")


def test_builder_rejects_unknown_explicit_exercise_skill(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["exercises"][0]["skill"] = "memory"
    _write(source, "vocab-watashi.yaml", unit)

    with pytest.raises(ContentBuildError, match="Unsupported learner skill"):
        load_content(source)


def test_builder_rejects_published_unit_without_native_review(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:unreviewed", "vocabulary", "Черновик", "a0-words", 10, 10)
    unit["metadata"]["publication_status"] = "published"
    _write(source, "unreviewed.yaml", unit)

    with pytest.raises(ContentBuildError, match="requires native review"):
        build_content(source, tmp_path / "content.sqlite")


def test_builder_accepts_published_unit_after_each_pattern_has_native_review(
    tmp_path: Path,
) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:reviewed", "vocabulary", "Проверено", "a0-words", 10, 10)
    unit["metadata"]["publication_status"] = "published"
    unit["patterns"][0]["checked"]["native"] = True
    _write(source, "reviewed.yaml", unit)

    result = build_content(source, tmp_path / "content.sqlite")

    assert result.units == 1


@pytest.mark.parametrize("publication_status", ["approved-ish", {"status": "published"}])
def test_builder_rejects_unknown_publication_status(tmp_path: Path, publication_status) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:bad-status", "vocabulary", "Статус", "a0-words", 10, 10)
    unit["metadata"]["publication_status"] = publication_status
    _write(source, "bad-status.yaml", unit)

    with pytest.raises(ContentBuildError, match="publication_status"):
        load_content(source)


def test_content_build_rejects_unsupported_common_mistake_tag(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["common_mistakes"][0]["tag"] = "copula-with-masu"
    _write(source, "vocab-watashi.yaml", unit)

    with pytest.raises(ContentBuildError, match="not a supported error tag"):
        load_content(source)


def test_content_build_keeps_mistake_tags_independent_from_exercise_kind(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["common_mistakes"][0]["tag"] = "reading"
    unit["common_mistakes"][0]["match"] = ["я"]
    _write(source, "vocab-watashi.yaml", unit)

    database = tmp_path / "content.sqlite"
    result = build_content(source, database)
    assert result.units == 1
    from japanese_sensei.content_reader import ContentRepository

    with ContentRepository(database) as content:
        unit = content.get_unit("vocab:watashi")
        assert unit is not None
        assert unit["common_mistakes"][0]["match"] == ["я"]


def test_content_build_runs_dictionary_validation_when_configured(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["patterns"][0].update(ja="ねこ", kana="ねこ", tts="ねこ")
    unit["exercises"][0].update(prompt_ja="ねこ")
    unit["exercises"][0]["accept"] = ["ねこ"]
    _write(source, "vocab-neko.yaml", unit)
    dictionary = _small_dictionary(tmp_path)

    result = build_content(source, tmp_path / "content.sqlite", dictionary)

    assert result.units == 1


def test_content_build_rejects_japanese_text_missing_from_dictionary(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["patterns"][0].update(ja="ぴゃぴゅ", kana="ぴゃぴゅ", tts="ぴゃぴゅ")
    unit["exercises"][0].update(prompt_ja="ぴゃぴゅ")
    _write(source, "vocab-neko.yaml", unit)
    dictionary = _small_dictionary(tmp_path)

    with pytest.raises(ContentBuildError, match="Japanese validation failed"):
        build_content(source, tmp_path / "content.sqlite", dictionary)


def test_content_build_also_validates_grammar_examples(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("grammar:bad-example", "grammar", "Грамматика", "a0-grammar", 10, 10)
    unit["patterns"][0].update(ja="ぴゃぴゅ", kana="ぴゃぴゅ", tts="ぴゃぴゅ")
    unit["exercises"][0].update(prompt_ja="ぴゃぴゅ")
    _write(source, "grammar-bad.yaml", unit)
    dictionary = _small_dictionary(tmp_path)

    with pytest.raises(ContentBuildError, match="Japanese validation failed"):
        build_content(source, tmp_path / "content.sqlite", dictionary)


def test_free_text_exercise_may_delegate_evaluation_to_model(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["exercises"][0]["kind"] = "free_text"
    unit["exercises"][0]["accept"] = []
    _write(source, "vocab-neko.yaml", unit)

    result = build_content(source, tmp_path / "content.sqlite")
    assert result.exercises == 1


def test_code_checked_exercise_still_requires_accepted_answers(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кот", "a0-words", 10, 10)
    unit["exercises"][0]["accept"] = []
    _write(source, "vocab-neko.yaml", unit)

    with pytest.raises(ContentBuildError, match="must not be empty"):
        build_content(source, tmp_path / "content.sqlite")


def test_content_repository_is_read_only(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "content.sqlite"
    build_content(source, destination)

    with ContentRepository(destination) as content:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            content.connection.execute("DELETE FROM content_units")


def test_builder_rejects_unknown_prerequisite(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    _write(
        source,
        "gram.yaml",
        _unit(
            "gram:wa-desu",
            "grammar",
            "X は Y です",
            "a0-sentences",
            20,
            10,
            prerequisites=["vocab:missing"],
        ),
    )

    with pytest.raises(ContentBuildError, match="unknown prerequisite"):
        load_content(source)


def test_builder_requires_prerequisite_in_earlier_module(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    _write(source, "first.yaml", _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10))
    _write(
        source,
        "second.yaml",
        _unit(
            "gram:wa-desu",
            "grammar",
            "Связка",
            "a0-words",
            10,
            20,
            prerequisites=["vocab:watashi"],
        ),
    )

    with pytest.raises(ContentBuildError, match="earlier module"):
        load_content(source)


def test_builder_rejects_prerequisite_from_later_module(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    _write(source, "later.yaml", _unit("vocab:watashi", "vocabulary", "Я", "a0-later", 20, 10))
    _write(
        source,
        "earlier.yaml",
        _unit(
            "gram:wa-desu",
            "grammar",
            "Связка",
            "a0-earlier",
            10,
            10,
            prerequisites=["vocab:watashi"],
        ),
    )

    with pytest.raises(ContentBuildError, match="earlier module"):
        load_content(source)


def test_builder_rejects_inconsistent_metadata_for_same_module(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    first = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    second = _unit("vocab:gakusei", "vocabulary", "Студент", "a0-words", 11, 20)
    _write(source, "first.yaml", first)
    _write(source, "second.yaml", second)

    with pytest.raises(ContentBuildError, match="inconsistent metadata"):
        load_content(source)


def test_prerequisite_can_cross_levels_using_explicit_level_rank(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    _write(
        source,
        "vocab-watashi.yaml",
        _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10),
    )
    _write(
        source,
        "gram-wa-desu.yaml",
        _unit(
            "gram:wa-desu",
            "grammar",
            "Связка",
            "n5-sentences",
            10,
            10,
            prerequisites=["vocab:watashi"],
            level="N5",
        ),
        folder="n5",
    )

    units = load_content(source)

    assert [unit.data["id"] for unit in units] == ["vocab:watashi", "gram:wa-desu"]


def test_level_rank_must_be_consistent_for_each_level(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    first = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    second = _unit("vocab:gakusei", "vocabulary", "Студент", "a0-nouns", 20, 10)
    second["module"]["level_rank"] = 1
    _write(source, "first.yaml", first)
    _write(source, "second.yaml", second)

    with pytest.raises(ContentBuildError, match="inconsistent level_rank"):
        load_content(source)


def test_builder_rejects_duplicate_module_sequence(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    _write(source, "first.yaml", _unit("vocab:watashi", "vocabulary", "Я", "a0-first", 10, 10))
    _write(
        source,
        "second.yaml",
        _unit("vocab:gakusei", "vocabulary", "Студент", "a0-second", 10, 10),
    )

    with pytest.raises(ContentBuildError, match="already used"):
        load_content(source)


def test_builder_rejects_duplicate_yaml_keys(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels" / "a0"
    source.mkdir(parents=True)
    (source / "broken.yaml").write_text("id: vocab:watashi\nid: vocab:other\n", encoding="utf-8")

    with pytest.raises(ContentBuildError, match="Duplicate YAML key"):
        load_content(source.parent)


def test_builder_rejects_unreviewed_pattern_shape_and_empty_accept_list(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["patterns"][0]["checked"]["cloud"] = "yes"
    _write(source, "bad-checked.yaml", unit)
    with pytest.raises(ContentBuildError, match="must be true or false"):
        load_content(source)

    unit["patterns"][0]["checked"]["cloud"] = True
    unit["exercises"][0]["accept"] = []
    _write(source, "bad-checked.yaml", unit)
    with pytest.raises(ContentBuildError, match="at least one item"):
        load_content(source)


def test_builder_flattens_authored_accept_variants_and_preserves_canonical_first(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    unit_path = source / "a0" / "vocab-watashi.yaml"
    unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    unit["exercises"][0]["accept"] = [
        {"text": "я студент", "variants": ["я учащийся", "я — студент"]},
        "わたしはがくせいです。",
    ]
    unit_path.write_text(
        yaml.safe_dump(unit, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    loaded = load_content(source)
    expected_answers = [
        "я студент",
        "я учащийся",
        "я — студент",
        "わたしはがくせいです。",
    ]
    assert loaded[0].data["exercises"][0]["accept"] == expected_answers

    database = tmp_path / "content.sqlite"
    build_content(source, database)
    with ContentRepository(database) as repository:
        exercise = repository.list_exercises("vocab:watashi")[0]
    assert exercise["accept"] == expected_answers


def test_builder_rejects_structured_variants_for_choice_exercises(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    unit_path = source / "a0" / "vocab-watashi.yaml"
    unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    unit["exercises"][0].update(
        {
            "kind": "choose_meaning",
            "choices": ["я студент", "дом"],
            "accept": [{"text": "я студент", "variants": ["учащийся"]}],
        }
    )
    unit_path.write_text(
        yaml.safe_dump(unit, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    with pytest.raises(ContentBuildError, match="not supported for choice exercises"):
        load_content(source)


def test_failed_rebuild_does_not_replace_previous_database(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    build_content(source, destination)
    before = destination.read_bytes()

    invalid_file = source / "a0" / "broken.yaml"
    invalid_file.write_text("id: vocab:broken\n", encoding="utf-8")
    with pytest.raises(ContentBuildError):
        build_content(source, destination)

    assert destination.read_bytes() == before


def test_replace_failure_preserves_published_database_and_cleans_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import japanese_sensei.content_builder as builder

    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    build_content(source, destination)
    before = destination.read_bytes()

    def fail_replace(_source: Path, _destination: Path) -> None:
        raise OSError("simulated publication rename failure")

    monkeypatch.setattr(builder.os, "replace", fail_replace)
    with pytest.raises(OSError, match="publication rename failure"):
        build_content(source, destination)

    assert destination.read_bytes() == before
    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        assert repository.get_metadata()["content_schema_version"] == "3"


def test_directory_fsync_failure_reports_that_new_database_is_already_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import japanese_sensei.content_builder as builder

    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    initial = build_content(source, destination)
    unit_path = source / "a0" / "vocab-watashi.yaml"
    unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    unit["explanation_ru"] = "Публикация уже выполнена."
    _write(source, "vocab-watashi.yaml", unit)

    def fail_directory_sync(_directory: Path) -> None:
        raise OSError("simulated directory fsync failure")

    monkeypatch.setattr(builder, "_fsync_directory", fail_directory_sync)
    with pytest.raises(ContentBuildError, match="was published.*directory failed"):
        build_content(source, destination)

    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        unit = repository.get_unit("vocab:watashi")
        assert unit is not None
        assert unit["explanation_ru"] == "Публикация уже выполнена."
        assert repository.get_metadata()["content_sha256"] != initial.content_sha256


def test_next_build_recovers_temp_artifact_left_by_process_termination(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    initial = build_content(source, destination)
    before = destination.read_bytes()
    project_root = Path(__file__).resolve().parents[1]
    script = """
import os
import japanese_sensei.content_builder as builder
builder.os.replace = lambda *_args: os._exit(73)
builder.build_content(os.environ['SENSEI_TEST_SOURCE'], os.environ['SENSEI_TEST_DESTINATION'])
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(project_root / "src")
    environment["SENSEI_TEST_SOURCE"] = str(source)
    environment["SENSEI_TEST_DESTINATION"] = str(destination)
    process = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert process.returncode == 73
    assert destination.read_bytes() == before
    abandoned = list(destination.parent.glob(f".{destination.name}.*.tmp"))
    assert len(abandoned) == 1

    rebuilt = build_content(source, destination)
    assert rebuilt.content_sha256 == initial.content_sha256
    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        unit_count = repository.connection.execute("SELECT COUNT(*) FROM content_units").fetchone()[
            0
        ]
        assert unit_count == initial.units


def test_process_termination_after_atomic_replace_leaves_complete_new_database(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    build_content(source, destination)
    unit_path = source / "a0" / "vocab-watashi.yaml"
    unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    unit["explanation_ru"] = "Новая версия после атомарной публикации."
    _write(source, "vocab-watashi.yaml", unit)
    project_root = Path(__file__).resolve().parents[1]
    script = """
import os
import japanese_sensei.content_builder as builder
replace = os.replace
def replace_then_exit(source, destination):
    replace(source, destination)
    os._exit(75)
builder.os.replace = replace_then_exit
builder.build_content(os.environ['SENSEI_TEST_SOURCE'], os.environ['SENSEI_TEST_DESTINATION'])
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(project_root / "src")
    environment["SENSEI_TEST_SOURCE"] = str(source)
    environment["SENSEI_TEST_DESTINATION"] = str(destination)
    process = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert process.returncode == 75
    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        unit = repository.get_unit("vocab:watashi")
        assert unit is not None
        assert unit["explanation_ru"] == "Новая версия после атомарной публикации."


def test_concurrent_builders_publish_complete_serialized_artifacts(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    barrier = Barrier(2)

    def build_once() -> str:
        barrier.wait(timeout=5)
        return build_content(source, destination).content_sha256

    with ThreadPoolExecutor(max_workers=2) as executor:
        hashes = list(executor.map(lambda _index: build_once(), range(2)))

    assert hashes[0] == hashes[1]
    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        unit_count = repository.connection.execute("SELECT COUNT(*) FROM content_units").fetchone()[
            0
        ]
        assert unit_count == 3


def test_separate_builder_processes_serialize_on_the_destination_directory(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    project_root = Path(__file__).resolve().parents[1]
    script = """
import os
import time
import japanese_sensei.content_builder as builder
load = builder.load_content
def delayed_load(source):
    time.sleep(0.15)
    return load(source)
builder.load_content = delayed_load
builder.build_content(os.environ['SENSEI_TEST_SOURCE'], os.environ['SENSEI_TEST_DESTINATION'])
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(project_root / "src")
    environment["SENSEI_TEST_SOURCE"] = str(source)
    environment["SENSEI_TEST_DESTINATION"] = str(destination)
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=project_root,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    results = [process.communicate(timeout=10) + (process.returncode,) for process in processes]

    assert [result[2] for result in results] == [0, 0], results
    assert not list(destination.parent.glob(f".{destination.name}.*.tmp"))
    with ContentRepository(destination) as repository:
        unit_count = repository.connection.execute("SELECT COUNT(*) FROM content_units").fetchone()[
            0
        ]
        assert unit_count == 3


def test_open_reader_keeps_consistent_old_snapshot_across_content_publication(
    tmp_path: Path,
) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "data" / "content.sqlite"
    build_content(source, destination)
    old_reader = ContentRepository(destination)
    try:
        unit_path = source / "a0" / "vocab-watashi.yaml"
        unit = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
        unit["explanation_ru"] = "Опубликована новая версия."
        _write(source, "vocab-watashi.yaml", unit)
        build_content(source, destination)

        old_unit = old_reader.get_unit("vocab:watashi")
        assert old_unit is not None
        assert old_unit["explanation_ru"] != "Опубликована новая версия."
        with ContentRepository(destination) as new_reader:
            new_unit = new_reader.get_unit("vocab:watashi")
            assert new_unit is not None
            assert new_unit["explanation_ru"] == "Опубликована новая версия."
    finally:
        old_reader.close()


def test_builder_rebuilds_known_v2_content_schema_and_preserves_unit_ids(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "content-v2.sqlite"
    initial = build_content(source, destination)
    connection = sqlite3.connect(destination)
    try:
        connection.execute("ALTER TABLE content_patterns DROP COLUMN grammar_pattern_id")
        connection.execute(
            "UPDATE content_meta SET value = '2' WHERE key = 'content_schema_version'"
        )
        connection.execute("PRAGMA user_version = 2")
        connection.commit()
        previous_ids = {
            row[0] for row in connection.execute("SELECT id FROM content_units").fetchall()
        }
    finally:
        connection.close()

    rebuilt = build_content(source, destination)

    assert rebuilt.units == initial.units
    assert rebuilt.content_sha256 == initial.content_sha256
    with ContentRepository(destination) as repository:
        assert repository.get_metadata()["content_schema_version"] == "3"
        assert repository.get_metadata()["content_sha256"] == initial.content_sha256
        current_ids = {
            row[0] for row in repository.connection.execute("SELECT id FROM content_units")
        }
        assert current_ids == previous_ids
        assert "grammar_pattern_id" in {
            row[1] for row in repository.connection.execute("PRAGMA table_info(content_patterns)")
        }


def test_content_reader_rejects_stale_v2_schema(tmp_path: Path) -> None:
    destination = tmp_path / "stale-v2-content.sqlite"
    connection = sqlite3.connect(destination)
    try:
        connection.execute("PRAGMA user_version = 2")
        connection.execute("CREATE TABLE content_units (id TEXT PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="Unsupported content database schema"):
        ContentRepository(destination)


def test_content_reader_rejects_v3_database_with_missing_required_column(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "malformed-v3.sqlite"
    build_content(source, destination)
    connection = sqlite3.connect(destination)
    try:
        connection.execute("ALTER TABLE content_patterns DROP COLUMN grammar_pattern_id")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="content_patterns is missing required columns"):
        ContentRepository(destination)


def test_content_reader_rejects_foreign_key_violations(tmp_path: Path) -> None:
    source = _valid_sources(tmp_path)
    destination = tmp_path / "foreign-key-violation.sqlite"
    build_content(source, destination)
    connection = sqlite3.connect(destination)
    try:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("DELETE FROM content_units WHERE id = 'vocab:watashi'")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="foreign-key violations"):
        ContentRepository(destination)


def test_content_reader_rejects_corrupt_database(tmp_path: Path) -> None:
    destination = tmp_path / "corrupt-content.sqlite"
    destination.write_text("not a SQLite database", encoding="utf-8")

    with pytest.raises(sqlite3.DatabaseError, match="not a database"):
        ContentRepository(destination)


def test_content_reader_rejects_incomplete_schema(tmp_path: Path) -> None:
    from japanese_sensei.content_builder import CONTENT_SCHEMA_VERSION

    destination = tmp_path / "incomplete-content.sqlite"
    connection = sqlite3.connect(destination)
    try:
        connection.execute(f"PRAGMA user_version = {CONTENT_SCHEMA_VERSION}")
        connection.execute("CREATE TABLE content_units (id TEXT PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="missing required tables"):
        ContentRepository(destination)


def test_explicit_jmdict_reference_requires_exact_entry_form_and_gloss(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:neko", "vocabulary", "Кошка", "a0-words", 10, 10)
    unit.update(
        {
            "headword": "ねこ",
            "meaning_ru": "кошка",
            "kana": "ねこ",
            "tts": "ねこ",
            "patterns": [
                {
                    "ja": "ねこ",
                    "kana": "ねこ",
                    "tts": "ねこ",
                    "ru": "кошка",
                    "checked": {"cloud": False, "native": False},
                }
            ],
            "exercises": [{"kind": "ja_to_ru", "prompt_ja": "ねこ", "accept": ["кошка"]}],
            "metadata": {
                "publication_status": "draft_unverified",
                "jmdict_entry_id": "1",
                "jmdict_glosses": ["cat"],
            },
        }
    )
    _write(source, "vocab-neko.yaml", unit)
    destination = tmp_path / "content.sqlite"
    dictionary = _small_dictionary(tmp_path)

    with pytest.raises(ContentBuildError, match="JMdict database is required"):
        build_content(source, destination)

    result = build_content(source, destination, dictionary)
    assert result.units == 1

    unit["metadata"]["jmdict_glosses"] = ["dog"]
    _write(source, "vocab-neko.yaml", unit)
    with pytest.raises(ContentBuildError, match="missing expected English gloss"):
        build_content(source, destination, dictionary)
