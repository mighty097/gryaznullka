from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from japanese_sensei.dictionary import DictionaryRepository, build_dictionary
from japanese_sensei.japanese_validator import JapaneseValidator


def _entry(entry_id, form, reading, gloss="meaning"):
    return {
        "id": str(entry_id),
        "kanji": [{"common": True, "text": form, "tags": []}] if form != reading else [],
        "kana": [{"common": True, "text": reading, "tags": [], "appliesToKanji": ["*"]}],
        "sense": [
            {
                "partOfSpeech": ["n"],
                "gloss": [{"lang": "eng", "gender": None, "type": None, "text": gloss}],
            }
        ],
    }


def _build_test_dictionary(tmp_path, entries):
    source = tmp_path / "source.json"
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "languages": ["all"],
                "dictDate": "2026-12-01",
                "words": entries,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    destination = tmp_path / "jmdict.sqlite"
    result = build_dictionary(source, destination)
    assert result["entries"] == len(entries)
    return destination


def test_dictionary_build_recovers_abandoned_temp_after_process_termination(tmp_path):
    source = tmp_path / "source.json"
    source.write_text(
        json.dumps(
            {
                "version": "test",
                "languages": ["eng"],
                "dictDate": "2026-12-01",
                "words": [_entry(1, "学生", "がくせい", "student")],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    destination = tmp_path / "jmdict.sqlite"
    build_dictionary(source, destination)
    before = destination.read_bytes()
    project_root = Path(__file__).resolve().parents[1]
    script = """
import os
import japanese_sensei.dictionary as dictionary
dictionary.os.replace = lambda *_args: os._exit(74)
dictionary.build_dictionary(os.environ['SENSEI_TEST_SOURCE'], os.environ['SENSEI_TEST_DESTINATION'])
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

    assert process.returncode == 74
    assert destination.read_bytes() == before
    assert len(list(tmp_path.glob(f".{destination.name}.*.tmp"))) == 1

    build_dictionary(source, destination)
    assert not list(tmp_path.glob(f".{destination.name}.*.tmp"))
    with DictionaryRepository(destination) as dictionary:
        assert dictionary.glosses_for("学生") == ["student"]


def test_dictionary_build_preserves_readings_and_english_glosses(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "学生", "がくせい", "student")])

    with DictionaryRepository(database) as dictionary:
        assert dictionary.readings_for("学生") == {"がくせい"}
        assert dictionary.common_readings_for("学生") == {"がくせい"}
        assert dictionary.forms_for("学生") == {"学生", "がくせい"}
        assert dictionary.glosses_for("学生") == ["student"]
        assert dictionary.metadata()["dictionary_date"] == "2026-12-01"
        assert dictionary.connection.execute("PRAGMA query_only").fetchone()[0] == 1
        query_plan = dictionary.connection.execute(
            """EXPLAIN QUERY PLAN
               SELECT DISTINCT related.form FROM lexical_forms AS source
               JOIN lexical_forms AS related ON related.entry_id = source.entry_id
               WHERE source.form = ?""",
            ("学生",),
        ).fetchall()
        assert any("idx_lexical_forms_entry_id" in row["detail"] for row in query_plan)


def test_dictionary_lookup_caches_return_independent_sets(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "学生", "がくせい", "student")])

    with DictionaryRepository(database) as dictionary:
        forms = dictionary.forms_for("学生")
        forms.add("無関係")
        readings = dictionary.readings_for("学生")
        readings.add("まちがい")

        assert dictionary.forms_for("学生") == {"学生", "がくせい"}
        assert dictionary.readings_for("学生") == {"がくせい"}


def test_dictionary_can_check_one_exact_entry_without_mixing_homonyms(tmp_path):
    database = _build_test_dictionary(
        tmp_path,
        [_entry(1, "家", "いえ", "house"), _entry(2, "言え", "いえ", "say (imperative)")],
    )

    with DictionaryRepository(database) as dictionary:
        assert dictionary.entry_has_form("1", "いえ", "いえ")
        assert dictionary.entry_glosses("1") == ["house"]
        assert dictionary.entry_glosses("2") == ["say (imperative)"]
        assert not dictionary.entry_has_form("2", "家", "いえ")


def test_dictionary_does_not_import_separately_licensed_translation_glosses(tmp_path):
    entry = _entry(1, "学生", "がくせい", "student")
    entry["sense"][0]["gloss"].append(
        {"lang": "rus", "gender": None, "type": None, "text": "студент"}
    )
    database = _build_test_dictionary(tmp_path, [entry])

    with DictionaryRepository(database) as dictionary:
        assert dictionary.glosses_for("学生", "eng") == ["student"]
        assert dictionary.glosses_for("学生", "rus") == []


def test_validator_accepts_dictionary_reading_and_particle_tts(tmp_path):
    entries = [
        _entry(1, "私", "わたくし"),
        _entry(2, "は", "は"),
        _entry(3, "学生", "がくせい"),
        _entry(4, "です", "です"),
        _entry(5, "はい", "はい"),
    ]
    database = _build_test_dictionary(tmp_path, entries)

    with DictionaryRepository(database) as dictionary:
        validator = JapaneseValidator(dictionary)
        result = validator.validate(
            "私は学生です。", known_terms={"私", "は", "学生", "です"}, max_new_terms=0
        )
        assert result.accepted, result.issues
        assert result.tts == ""
        assert result.diagnostic_reading == "わたくしわがくせいです"

        greeting = validator.validate("はい", known_terms={"はい"}, max_new_terms=0)
        assert greeting.accepted, greeting.issues
        assert greeting.tts == ""
        assert greeting.diagnostic_reading == "はい"


def test_validator_rejects_dictionary_reading_mismatch(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "学生", "がっこう")])

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary).validate("学生", known_terms={"学生"})

    assert not result.accepted
    assert any(issue.startswith("reading_mismatch:学生:") for issue in result.issues)


def test_validator_checks_a0_furigana_against_dictionary_readings(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "学生", "がくせい")])

    with DictionaryRepository(database) as dictionary:
        validator = JapaneseValidator(dictionary)
        valid = validator.validate(
            "学生（がくせい）",
            known_terms={"がくせい"},
            max_new_terms=0,
            require_furigana=True,
        )
        missing = validator.validate(
            "学生", known_terms={"学生"}, max_new_terms=0, require_furigana=True
        )
        mismatch = validator.validate(
            "学生（がっこう）", known_terms=set(), max_new_terms=1, require_furigana=True
        )

    assert valid.accepted, valid.issues
    assert not missing.accepted
    assert any(issue.startswith("missing_furigana:") for issue in missing.issues)
    assert not mismatch.accepted
    assert any(issue.startswith("furigana_reading_mismatch:") for issue in mismatch.issues)


def test_validator_enforces_i_plus_one(tmp_path):
    database = _build_test_dictionary(
        tmp_path,
        [_entry(1, "学生", "がくせい"), _entry(2, "先生", "せんせい")],
    )

    with DictionaryRepository(database) as dictionary:
        validator = JapaneseValidator(dictionary)
        result = validator.validate("学生先生", known_terms={"学生"}, max_new_terms=0)

    assert not result.accepted
    assert "i_plus_one_exceeded:1:0" in result.issues


def test_validator_rejects_words_missing_from_dictionary(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "学生", "がくせい")])

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary).validate("先生", known_terms=set())

    assert not result.accepted
    assert "unknown_word:先生" in result.issues


def test_validator_prefers_exact_surface_for_ambiguous_mecab_analysis(tmp_path):
    database = _build_test_dictionary(tmp_path, [_entry(1, "いけ", "いけ", "пруд")])

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary).validate("いけ", known_terms={"いけ"})

    assert result.accepted, result.issues
    assert result.tokens[0].lemma == "いけ"
    assert result.tokens[0].reading == "いけ"


def test_validator_accepts_known_isolated_hiragana_even_if_unidic_omits_it(tmp_path):
    database = _build_test_dictionary(tmp_path, [])

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary).validate("あ", known_terms={"あ"})

    assert result.accepted, result.issues
    assert result.tts == ""
    assert result.diagnostic_reading == "あ"


def test_validator_marks_unlisted_compound_reading_unverified_for_unique_jmdict_meaning(
    tmp_path,
):
    entry = _entry(1, "新語人", "しんごじん", "person associated with a new word")
    entry["kana"].append(
        {"common": False, "text": "しんごびと", "tags": [], "appliesToKanji": ["*"]}
    )
    database = _build_test_dictionary(tmp_path, [entry])

    class CompoundTagger:
        def __call__(self, _text):
            return [
                SimpleNamespace(
                    surface="新語",
                    feature=SimpleNamespace(
                        pos1="名詞", kana="シンゴ", orthBase="新語", cForm="", cType=""
                    ),
                ),
                SimpleNamespace(
                    surface="人",
                    feature=SimpleNamespace(
                        pos1="接尾辞", kana="ニン", orthBase="人", cForm="", cType=""
                    ),
                ),
            ]

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary, tagger=CompoundTagger()).validate(
            "新語人", max_new_terms=1
        )

    assert result.accepted, result.issues
    assert result.warnings == ["reading_unverified:新語人:しんごにん"]
    assert result.tokens[0].reading == ""


def test_validator_does_not_use_compound_reading_fallback_for_homographs(tmp_path):
    first = _entry(1, "新語人", "しんごじん", "person associated with a new word")
    first["kana"].append(
        {"common": False, "text": "しんごびと", "tags": [], "appliesToKanji": ["*"]}
    )
    second = _entry(2, "新語人", "しんごにん", "a different lexical meaning")
    second["kana"][0]["common"] = False
    database = _build_test_dictionary(tmp_path, [first, second])

    class CompoundTagger:
        def __call__(self, _text):
            return [
                SimpleNamespace(
                    surface="新語",
                    feature=SimpleNamespace(
                        pos1="名詞", kana="シンゴ", orthBase="新語", cForm="", cType=""
                    ),
                ),
                SimpleNamespace(
                    surface="人",
                    feature=SimpleNamespace(
                        pos1="接尾辞", kana="ニャ", orthBase="人", cForm="", cType=""
                    ),
                ),
            ]

    with DictionaryRepository(database) as dictionary:
        result = JapaneseValidator(dictionary, tagger=CompoundTagger()).validate(
            "新語人", max_new_terms=1
        )

    assert not result.accepted
    assert any(issue.startswith("reading_mismatch:新語人:") for issue in result.issues)
