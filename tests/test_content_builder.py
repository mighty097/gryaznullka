from __future__ import annotations

import json
import sqlite3
from pathlib import Path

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
    with ContentRepository(destination) as content:
        modules = content.list_modules()
        assert [module["id"] for module in modules] == ["a0-words", "a0-sentences"]
        unit = content.get_unit("gram:wa-desu")
        assert unit is not None
        assert unit["prerequisites"] == ["vocab:watashi", "vocab:gakusei"]
        assert unit["patterns"][0]["tts"] == "わたしわがくせいです。"
        assert unit["patterns"][0]["checked"] == {"cloud": True, "native": False}
        assert unit["common_mistakes"][0]["tag"] == "vocab-confusion"
        assert unit["exercises"][0]["accept"] == ["私は学生です。", "わたしはがくせいです。"]


def test_content_build_rejects_unsupported_common_mistake_tag(tmp_path: Path) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["common_mistakes"][0]["tag"] = "copula-with-masu"
    _write(source, "vocab-watashi.yaml", unit)

    with pytest.raises(ContentBuildError, match="not a supported error tag"):
        load_content(source)


def test_content_build_requires_a_matching_exercise_for_each_common_mistake_tag(
    tmp_path: Path,
) -> None:
    source = tmp_path / "content" / "levels"
    unit = _unit("vocab:watashi", "vocabulary", "Я", "a0-words", 10, 10)
    unit["common_mistakes"][0]["tag"] = "reading"
    _write(source, "vocab-watashi.yaml", unit)

    with pytest.raises(ContentBuildError, match="no exercise with a matching error tag"):
        load_content(source)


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
