from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from tools.run_model_benchmark import evaluate_validator_output

from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator


@pytest.fixture(scope="module")
def validator():
    project_root = Path(__file__).resolve().parents[1]
    database = project_root / "data/dictionaries/jmdict.sqlite"
    if not database.is_file():
        pytest.skip("Build the local JMdict database to run the real-dictionary regression set")
    repository = DictionaryRepository(database)
    yield JapaneseValidator(repository)
    repository.close()


def test_validator_v1_regression_set(validator):
    project_root = Path(__file__).resolve().parents[1]
    cases = yaml.safe_load((project_root / "eval/validator_v1.yaml").read_text(encoding="utf-8"))

    assert len(cases["good"]) == 20
    assert len(cases["bad"]) == 20

    for case in cases["good"]:
        result = validator.validate(case["text"], max_new_terms=cases["max_new_terms"])
        assert result.accepted, f"{case['id']} unexpectedly rejected: {result.issues}"

    for case in cases["bad"]:
        result = validator.validate(case["text"], max_new_terms=cases["max_new_terms"])
        assert not result.accepted, f"{case['id']} unexpectedly accepted"
        assert any(issue.startswith(case["expected_issue"]) for issue in result.issues), (
            case["id"],
            result.issues,
        )


@pytest.mark.parametrize(
    ("text", "known_terms"),
    [
        ("食べます", {"食べる", "ます"}),
        ("飲みます", {"飲む", "ます"}),
        ("行きます", {"行く", "ます"}),
        ("見ます", {"見る", "ます"}),
        ("します", {"する", "ます"}),
        ("来ます", {"来る", "ます"}),
        ("食べない", {"食べる", "ない"}),
    ],
)
def test_validator_accepts_inflected_forms_from_known_dictionary_lemmas(
    validator, text, known_terms
):
    result = validator.validate(text, known_terms=known_terms, max_new_terms=0)
    assert result.accepted, result.issues


def test_validator_counts_polite_auxiliary_as_one_new_grammar_fact(validator):
    accepted = validator.validate("食べます", known_terms={"食べる"}, max_new_terms=1)
    rejected = validator.validate("食べます", known_terms={"食べる"}, max_new_terms=0)

    assert accepted.accepted, accepted.issues
    assert not rejected.accepted
    assert "i_plus_one_exceeded:1:0" in rejected.issues


@pytest.mark.parametrize(
    ("text", "known_terms"),
    [
        ("たべます", {"食べる"}),
        ("いきます", {"行く"}),
        ("みます", {"見る"}),
        ("きます", {"来る"}),
        ("たべない", {"食べる"}),
    ],
)
def test_validator_recognizes_kana_inflections_of_known_kanji_lemmas(validator, text, known_terms):
    result = validator.validate(text, known_terms=known_terms, max_new_terms=1)
    assert result.accepted, result.issues


def test_validator_accepts_particle_sentence_when_all_grammar_is_known(validator):
    result = validator.validate(
        "私は学生です。",
        known_terms={"私", "は", "学生", "です"},
        max_new_terms=0,
    )
    assert result.accepted, result.issues
    assert result.tts.endswith("わがくせいです")


def test_validator_merges_kana_noun_segments_into_dictionary_words(validator):
    result = validator.validate(
        "わたしはがくせいです。",
        known_terms={"わたし", "は", "がくせい", "です"},
        max_new_terms=0,
    )
    assert result.accepted, result.issues
    assert any(token.lemma == "がくせい" for token in result.tokens)


def test_model_benchmark_conjugation_examples_pass_i_plus_one_validator(validator):
    project_root = Path(__file__).resolve().parents[1]
    cases = yaml.safe_load((project_root / "eval/benchmark_v1_5.yaml").read_text(encoding="utf-8"))
    conjugations = [case for case in cases["cases"] if case["category"] == "conjugation"]

    assert len(conjugations) == 25
    for case in conjugations:
        pattern = case["unit"]["patterns"][0]
        result = validator.validate(
            pattern["ja"],
            known_terms=set(case["known_terms"]),
            max_new_terms=1,
        )
        assert result.accepted, f"{case['id']}: {result.issues}"


def test_model_benchmark_readings_match_jmdict(validator):
    project_root = Path(__file__).resolve().parents[1]
    cases = yaml.safe_load((project_root / "eval/benchmark_v1_5.yaml").read_text(encoding="utf-8"))
    readings = [case for case in cases["cases"] if case["category"] == "readings"]

    assert len(readings) == 20
    for case in readings:
        unit = case["unit"]
        assert unit["kana"] in validator.dictionary.readings_for(unit["headword"]), case["id"]


def test_v1_5_feedback_corrections_pass_dictionary_and_i_plus_one_validation(validator):
    project_root = Path(__file__).resolve().parents[1]
    benchmark = yaml.safe_load(
        (project_root / "eval/benchmark_v1_5.yaml").read_text(encoding="utf-8")
    )
    feedback_cases = [case for case in benchmark["cases"] if case["task_type"] == "feedback"]

    for case in feedback_cases:
        for correction in case["allowed_corrections"]:
            result = validator.validate(
                correction,
                known_terms=set(case.get("known_terms", [])),
                max_new_terms=0,
                require_furigana=case["level"] == "A0",
            )
            assert result.accepted, f"{case['id']} correction {correction!r}: {result.issues}"


def test_validator_prefers_unambiguous_jmdict_reading_over_unidic_compound_reading(validator):
    result = validator.validate(
        "九時に起きます。",
        known_terms={"くじ", "に", "おきる", "ます"},
        max_new_terms=0,
    )

    assert result.accepted, result.issues
    assert result.tts.startswith("くじに")


def test_validator_accepts_all_authored_particle_benchmark_examples(validator):
    project_root = Path(__file__).resolve().parents[1]
    benchmark = yaml.safe_load(
        (project_root / "eval/benchmark_v1_5.yaml").read_text(encoding="utf-8")
    )
    cases = [case for case in benchmark["cases"] if case["category"] == "particles"]

    assert len(cases) == 25

    for case in cases:
        pattern = case["unit"]["patterns"][0]
        result = validator.validate(
            pattern["ja"], known_terms=set(case["known_terms"]), max_new_terms=1
        )
        assert result.accepted, f"{case['id']}: {result.issues}"


def test_v1_5_i_plus_one_benchmark_cases_match_the_real_validator(validator):
    project_root = Path(__file__).resolve().parents[1]
    benchmark = yaml.safe_load(
        (project_root / "eval/benchmark_v1_5.yaml").read_text(encoding="utf-8")
    )
    cases = [case for case in benchmark["cases"] if case["category"] == "i_plus_one"]

    assert len(cases) == 15
    for case in cases:
        result = validator.validate(
            case["text"],
            known_terms=set(case["known_terms"]),
            max_new_terms=case["max_new_terms"],
        )
        output = {
            "accepted": result.accepted,
            "issues": result.issues,
            "new_terms": sorted({token.lemma for token in result.tokens if not token.known}),
        }
        checks = evaluate_validator_output(case["expected"], output)
        assert all(checks.values()), (case["id"], checks, output)


@pytest.mark.parametrize(
    "text",
    [
        "食べるます",
        "行くます",
        "食べるない",
        "食べるたい",
        "食べるられる",
        "食べるさせる",
        "行きさせる",
        "食べるている",
        "食べるば",
        "食べるです",
    ],
)
def test_validator_rejects_verb_auxiliary_combinations_with_wrong_conjugation(text, validator):
    result = validator.validate(text, max_new_terms=10)

    assert not result.accepted
    assert any(
        issue.startswith(
            (
                "invalid_masu_attachment:",
                "invalid_nai_attachment:",
                "invalid_tai_attachment:",
                "invalid_passive_attachment:",
                "invalid_causative_attachment:",
                "invalid_te_attachment:",
                "invalid_ba_attachment:",
                "nonstandard_verb_copula:",
            )
        )
        for issue in result.issues
    )


@pytest.mark.parametrize("text", ["食べたです", "学生だったです"])
def test_validator_rejects_plain_past_followed_by_desu(text, validator):
    result = validator.validate(text, max_new_terms=10)

    assert not result.accepted
    assert any(issue.startswith("nonstandard_past_copula:") for issue in result.issues)


@pytest.mark.parametrize("text", ["高くです", "おいしくです"])
def test_validator_rejects_i_adjective_continuative_directly_before_desu(text, validator):
    result = validator.validate(text, max_new_terms=10)

    assert not result.accepted
    assert any(issue.startswith("invalid_adjective_copula:") for issue in result.issues)


def test_validator_rejects_i_adjective_past_formed_with_desu_ta(validator):
    result = validator.validate("高いでした", max_new_terms=10)

    assert not result.accepted
    assert any(issue.startswith("invalid_i_adjective_past_copula:") for issue in result.issues)


@pytest.mark.parametrize("text", ["きれいくない", "静かくない", "元気くない"])
def test_validator_rejects_na_adjective_with_i_adjective_negative_ending(text, validator):
    result = validator.validate(text, max_new_terms=10)

    assert not result.accepted


@pytest.mark.parametrize(
    "text",
    [
        "食べます",
        "食べません",
        "食べました",
        "食べない",
        "行きませんでした",
        "食べたい",
        "食べられる",
        "食べさせる",
        "行かせる",
        "食べている",
        "食べれば",
        "食べなかった",
        "学生でした",
        "高いです",
        "高くないです",
        "高くありません",
        "高かったです",
        "高くなかったです",
        "高くて",
        "高ければ",
        "きれいです",
        "きれいじゃない",
        "きれいではない",
        "きれいだった",
        "静かです",
        "静かじゃない",
        "静かではありません",
        "静かだった",
    ],
)
def test_validator_accepts_common_valid_verb_conjugations(text, validator):
    result = validator.validate(text, max_new_terms=10)

    assert result.accepted, result.issues


@pytest.mark.parametrize(
    ("text", "expected_tts"),
    [("食べる（たべる）", "たべる"), ("食（た）べる", "たべる"), ("食（た）べます", "たべます")],
)
def test_validator_accepts_full_word_and_kanji_only_furigana_with_okurigana(
    text, expected_tts, validator
):
    result = validator.validate(text, max_new_terms=10, require_furigana=True)

    assert result.accepted, result.issues
    assert result.tts == expected_tts


def test_validator_rejects_incorrect_full_word_furigana(validator):
    result = validator.validate("食べる（ねこ）", max_new_terms=10, require_furigana=True)

    assert not result.accepted
    assert any(issue.startswith("furigana_reading_mismatch:") for issue in result.issues)


def test_validator_i_plus_one_counts_distinct_new_lexical_items_not_repetitions(validator):
    result = validator.validate(
        "りんごを食べる。りんごを食べる。",
        known_terms={"を", "食べる"},
        max_new_terms=1,
    )

    assert result.accepted, result.issues
    assert {token.lemma for token in result.tokens if not token.known} == {"りんご"}


def test_validator_i_plus_one_rejects_more_than_one_new_lexical_item(validator):
    result = validator.validate(
        "りんごを食べる。水を飲む。",
        known_terms={"を"},
        max_new_terms=1,
    )

    assert not result.accepted
    assert any(issue.startswith("i_plus_one_exceeded:") for issue in result.issues)


@pytest.mark.parametrize("text", ["私はは学生です。", "学校にに行きます。", "水をを飲みます。"])
def test_validator_rejects_immediately_repeated_core_particles(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert not result.accepted
    assert any(issue.startswith("repeated_particle:") for issue in result.issues)


@pytest.mark.parametrize("text", ["東京にへ行きます。", "東京へに行きます。"])
def test_validator_rejects_incompatible_adjacent_direction_particles(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert not result.accepted
    assert any(issue.startswith("incompatible_case_particle_sequence:") for issue in result.issues)


@pytest.mark.parametrize("text", ["猫を好きです。", "魚を嫌いです。", "日本語を上手です。"])
def test_validator_rejects_object_particle_before_stative_predicate_copula(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert not result.accepted
    assert any(issue.startswith("invalid_wo_stative_predicate:") for issue in result.issues)


@pytest.mark.parametrize("text", ["友達を会う。", "電車を乗る。", "部屋を入る。"])
def test_validator_rejects_wo_with_selected_non_object_verbs(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert not result.accepted
    assert any(issue.startswith("invalid_wo_verb_frame:") for issue in result.issues)


@pytest.mark.parametrize(
    "text",
    [
        "東京には行きます。",
        "学校では勉強します。",
        "友達との会話です。",
        "日本語の勉強です。",
        "公園を歩きます。",
        "道を歩きます。",
        "友達に会います。",
        "友達と会います。",
        "電車に乗ります。",
        "部屋に入ります。",
        "学校へ入ります。",
        "猫が好きです。",
        "猫を好きになります。",
        "日本語が上手です。",
        "日本語を上手に話します。",
        "友達にへんなことを言います。",
    ],
)
def test_validator_keeps_valid_particle_stacking_and_predicate_exceptions(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert result.accepted, result.issues
