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

    assert len(cases["good"]) >= 30
    assert len(cases["bad"]) >= 23

    for case in cases["good"]:
        result = validator.validate(
            case["text"], max_new_terms=case.get("max_new_terms", cases["max_new_terms"])
        )
        assert result.accepted, f"{case['id']} unexpectedly rejected: {result.issues}"

    for case in cases["bad"]:
        result = validator.validate(
            case["text"], max_new_terms=case.get("max_new_terms", cases["max_new_terms"])
        )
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


def test_grammatical_but_unstudied_sentence_is_not_labelled_as_grammatically_wrong(validator):
    result = validator.validate(
        "学校で勉強します。",
        known_terms={"学校", "で", "勉強", "する", "ます"},
        max_new_terms=0,
    )

    assert result.accepted, result.issues
    assert result.grammar_status == "unclassified"
    assert result.curriculum_status == "known_terms_only"


def test_validator_separates_known_grammar_errors_from_unverified_grammar(validator):
    invalid = validator.validate("食べるます", max_new_terms=10)
    invalid_polite_copula = validator.validate("食べませんです", max_new_terms=10)
    unknown_lexeme = validator.validate("ぴょろぴょろ", max_new_terms=10)

    assert not invalid.accepted
    assert invalid.grammar_status == "known_error"
    assert not invalid_polite_copula.accepted
    assert invalid_polite_copula.grammar_status == "known_error"
    assert any(
        issue.startswith("nonstandard_polite_verb_copula:")
        for issue in invalid_polite_copula.issues
    )
    assert invalid_polite_copula.grammar_pattern_ids == ["grammar:polite-verb-copula"]
    assert invalid.grammar_pattern_ids == ["grammar:invalid-masu-attachment"]
    assert unknown_lexeme.grammar_status == "insufficient_confidence"
    assert unknown_lexeme.curriculum_status == "lexically_unverified"


def test_nonstandard_polite_verb_copula_is_rejected_with_sentence_punctuation(validator):
    result = validator.validate("食べませんです。", max_new_terms=10)

    assert not result.accepted
    assert result.grammar_status == "known_error"
    assert result.grammar_pattern_ids == ["grammar:polite-verb-copula"]


@pytest.mark.parametrize(
    "text",
    [
        "学校を行きます。",
        "学校で行きます。",
        "東京で住んでいます。",
        "学校に勉強します。",
        "この本は高いじゃないです。",
        "私の食べます。",
        "私は昨日行きます。",
    ],
)
def test_uncovered_sentence_grammar_is_not_claimed_as_verified_or_rejected(validator, text):
    result = validator.validate(text, max_new_terms=99)

    assert result.accepted, result.issues
    assert result.grammar_status == (
        "insufficient_confidence"
        if result.warnings or result.grammar_pattern_ids
        else "unclassified"
    )


def test_catalogued_i_adjective_na_attributive_is_a_known_error(validator):
    result = validator.validate("大きいな犬です。", max_new_terms=99)

    assert not result.accepted
    assert result.grammar_status == "known_error"
    assert result.grammar_pattern_ids == ["grammar:i-adjective-na-attributive"]
    assert any(issue.startswith("invalid_i_adjective_na_attributive:") for issue in result.issues)


@pytest.mark.parametrize(
    ("text", "pattern_id"),
    [
        ("私はは学生です。", "grammar:repeated-particle"),
        ("学校にへ行きます。", "grammar:incompatible-case-particle-sequence"),
        ("魚を好きです。", "grammar:invalid-wo-stative-predicate"),
        ("友達を会います。", "grammar:invalid-wo-verb-frame"),
    ],
)
def test_known_particle_errors_have_stable_catalogue_ids(validator, text, pattern_id):
    result = validator.validate(text, max_new_terms=99)

    assert not result.accepted
    assert result.grammar_status == "known_error"
    assert result.grammar_pattern_ids == [pattern_id]


@pytest.mark.parametrize(
    ("text", "pattern_id"),
    [
        ("学校を行きます。", "grammar:case-wo-iku"),
        ("学校で行きます。", "grammar:case-de-iku"),
        ("東京で住んでいます。", "grammar:case-de-sumu"),
        ("学校に勉強します。", "grammar:case-ni-benkyou"),
        ("この本は高いじゃないです。", "grammar:i-adjective-ja-nai"),
        ("私の食べます。", "grammar:no-before-verb"),
        ("私は昨日行きます。", "grammar:past-time-present"),
    ],
)
def test_context_sensitive_audit_examples_are_identified_without_false_rejection(
    validator, text, pattern_id
):
    result = validator.validate(text, max_new_terms=99)

    assert result.accepted, result.issues
    assert result.grammar_status == "insufficient_confidence"
    assert result.grammar_pattern_ids == [pattern_id]


def test_catalogue_distinguishes_out_of_course_unstudied_and_mastered_patterns(validator):
    outside = validator.validate("食べます", max_new_terms=99, course_level_rank=0)
    unstudied = validator.validate("食べます", max_new_terms=99, course_level_rank=10)
    studied = validator.validate(
        "食べます",
        max_new_terms=99,
        course_level_rank=10,
        grammar_progress={"grammar:polite-verb-masu": {"recall", "write"}},
    )

    assert outside.accepted and outside.grammar_status == "outside_course"
    assert unstudied.accepted and unstudied.grammar_status == "correct_unstudied"
    assert studied.accepted and studied.grammar_status == "known_and_studied"
    assert outside.grammar_pattern_ids == ["grammar:polite-verb-masu"]


def test_a0_noun_copula_status_uses_independent_grammar_progress(validator):
    unstudied = validator.validate("かおです。", max_new_terms=2, course_level_rank=0)
    studied = validator.validate(
        "かおです。",
        max_new_terms=2,
        course_level_rank=0,
        grammar_progress={"grammar:noun-copula-desu": {"recognize", "write"}},
    )
    assert unstudied.accepted and unstudied.grammar_status == "correct_unstudied"
    assert unstudied.grammar_pattern_ids == ["grammar:noun-copula-desu"]
    assert studied.accepted and studied.grammar_status == "known_and_studied"


def test_catalogue_only_recognizes_exact_minimal_noun_copula_templates(validator):
    simple = validator.validate("学生です", max_new_terms=99, course_level_rank=10)
    question = validator.validate("学生ですか", max_new_terms=99, course_level_rank=10)
    contextual = validator.validate("学校で勉強します。", max_new_terms=99, course_level_rank=10)

    assert simple.grammar_status == "correct_unstudied"
    assert simple.grammar_pattern_ids == ["grammar:noun-copula-desu"]
    assert question.grammar_status == "correct_unstudied"
    assert question.grammar_pattern_ids == ["grammar:noun-copula-question-ka"]
    assert contextual.grammar_status == "unclassified"
    assert contextual.grammar_pattern_ids == []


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
    assert result.tts == ""
    assert result.diagnostic_reading.endswith("わがくせいです")


@pytest.mark.parametrize(
    "text",
    [
        "これはペンです。",
        "これはペンですか。",
        "コーヒーを飲みます。",
        "テレビを見ます。",
        "私はパンを食べます。",
        "これはカメラです。",
        "バスで行きます。",
        "ホテルです。",
        "タクシーです。",
        "レストランです。",
    ],
)
def test_validator_accepts_katakana_words_in_sentences(validator, text):
    result = validator.validate(text, known_terms=set(), max_new_terms=99)
    assert result.accepted, result.issues


@pytest.mark.parametrize("text", ["これはペヌです。", "コーヒイを飲みます。", "テレビイを見ます。"])
def test_validator_rejects_unknown_katakana_words(validator, text):
    result = validator.validate(text, known_terms=set(), max_new_terms=99)
    assert not result.accepted
    assert any(issue.startswith("unknown_word:") for issue in result.issues)


@pytest.mark.parametrize(
    "text", ["日本人", "中国人", "外国人", "今日", "明日", "大人", "一人", "二人"]
)
def test_validator_handles_common_compound_readings(validator, text):
    result = validator.validate(text, known_terms=set(), max_new_terms=99)
    assert result.accepted, result.issues
    if text == "日本人":
        assert result.warnings == ["reading_unverified:日本人:にっぽんにん"]
        assert result.tokens[0].reading == ""
        assert result.tts == ""


@pytest.mark.parametrize("text", ["今日学校へ行きます。", "私は学生です。", "明日学校へ行きます。"])
def test_ambiguous_kanji_readings_remain_accepted_but_are_not_reported_as_verified(validator, text):
    result = validator.validate(text, max_new_terms=99)

    assert result.accepted, result.issues
    assert result.grammar_status == "insufficient_confidence"
    assert any(warning.startswith("reading_ambiguous:") for warning in result.warnings)
    assert all(
        token.reading == "" for token in result.tokens if token.surface in {"今日", "私", "明日"}
    )


def test_furigana_can_disambiguate_a_lexical_reading(validator):
    result = validator.validate("今日（きょう）学校へ行きます。", max_new_terms=99)

    assert result.accepted, result.issues
    assert not any(warning.startswith("reading_ambiguous:今日") for warning in result.warnings)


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
    assert result.tts == ""
    assert result.diagnostic_reading.startswith("くじに")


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
    assert result.tts == ""
    assert result.diagnostic_reading == expected_tts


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


@pytest.mark.parametrize("text", ["わたしはが学生です。", "わたしがは学生です。"])
def test_validator_classifies_only_immediately_adjacent_wa_ga_particle_pair(text, validator):
    result = validator.validate(text, max_new_terms=20)

    assert not result.accepted
    assert any(issue.startswith("adjacent_wa_ga_particles:") for issue in result.issues)
    assert "grammar:adjacent-wa-ga-particles" in result.grammar_pattern_ids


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
