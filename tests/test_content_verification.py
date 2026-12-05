from __future__ import annotations

import ast
import shutil
from pathlib import Path

import pytest
import yaml

from japanese_sensei.content_builder import ContentBuildError, build_content, load_content
from japanese_sensei.content_verification import verify_content, write_report

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTENT_ROOT = PROJECT_ROOT / "content" / "levels"
DICTIONARY = PROJECT_ROOT / "data" / "dictionaries" / "jmdict.sqlite"


def test_a0_verification_report_covers_all_units_and_phrases():
    report = verify_content(CONTENT_ROOT, DICTIONARY, apply_status=False)
    summary = report["summary"]
    assert summary["units_total"] == 20
    assert summary["units_machine_verified"] == 20
    assert summary["phrases_total"] == 20
    assert summary["phrases_machine_verified"] == 20
    assert report["failure_histogram"] == {}


def test_machine_status_hash_is_invalidated_by_content_edit_and_can_be_reverified(tmp_path):
    copied_root = tmp_path / "levels"
    shutil.copytree(CONTENT_ROOT, copied_root)
    report = verify_content(copied_root, DICTIONARY, apply_status=True)
    write_report(report, tmp_path / "verification_report.json")
    build_content(copied_root, tmp_path / "content.sqlite", DICTIONARY)

    unit_path = copied_root / "a0" / "vocab-ai.yaml"
    raw = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    raw["patterns"][0]["ru"] = "Авторская формулировка изменилась."
    unit_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")

    with pytest.raises(ContentBuildError, match="machine verification is stale"):
        build_content(copied_root, tmp_path / "stale.sqlite", DICTIONARY)

    refreshed = verify_content(copied_root, DICTIONARY, apply_status=True)
    assert refreshed["summary"]["units_machine_verified"] == 20
    build_content(copied_root, tmp_path / "refreshed.sqlite", DICTIONARY)


def test_machine_verifier_has_no_code_path_that_sets_native_verified_or_native_true():
    python_files = [
        *PROJECT_ROOT.joinpath("src").rglob("*.py"),
        *PROJECT_ROOT.joinpath("tools").rglob("*.py"),
    ]
    for path in python_files:
        source = path.read_text(encoding="utf-8")
        assert "native_verified" not in source
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=False):
                    if isinstance(key, ast.Constant) and key.value == "native":
                        assert not (isinstance(value, ast.Constant) and value.value is True), path
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
                        if target.slice.value == "native":
                            assert not (
                                isinstance(node.value, ast.Constant) and node.value.value is True
                            ), path


def test_content_builder_refuses_machine_verified_unit_without_phrase_stamps(tmp_path):
    copied_root = tmp_path / "levels"
    shutil.copytree(CONTENT_ROOT, copied_root)
    unit_path = copied_root / "a0" / "kana-a.yaml"
    raw = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
    raw["patterns"][0]["checked"].pop("machine")
    unit_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ContentBuildError, match="machine_verified content requires every pattern"):
        load_content(copied_root)


def test_negative_control_rejects_ten_independently_corrupted_units(tmp_path):
    corruptions = [
        (
            "unknown_jmdict_word",
            "vocab:ike",
            lambda pattern: pattern.update(ja="ぴょるぴょる", kana="ぴょるぴょる"),
            "word_not_in_jmdict:",
        ),
        (
            "unknown_unidic_token",
            "vocab:ue",
            lambda pattern: pattern.update(ja="ゔゔゔ", kana="ゔゔゔ"),
            "unidic_unknown_token:",
        ),
        (
            "incorrect_kana_reading",
            "vocab:ao",
            lambda pattern: pattern.update(kana="あおい"),
            "unidic_reading_mismatch",
        ),
        (
            "mixed_polite_and_plain_forms",
            "vocab:kao",
            lambda pattern: pattern.update(ja="かおだです。", kana="かおだです。"),
            "mixed_polite_and_plain_forms",
        ),
        (
            "nonexistent_grammar_id",
            "vocab:kao",
            lambda pattern: pattern.update(grammar_pattern_id="grammar:not-real"),
            "schema_rejection",
        ),
        (
            "empty_translation",
            "vocab:ai",
            lambda pattern: pattern.update(ru=""),
            "schema_rejection",
        ),
        (
            "japanese_script_in_translation",
            "vocab:e",
            lambda pattern: pattern.update(ru="рисунок 絵"),
            "japanese_script_in_russian_translation",
        ),
        (
            "phrase_over_level_length",
            "vocab:ki",
            lambda pattern: pattern.update(kana="あ" * 21),
            "phrase_exceeds_level_length",
        ),
        (
            "validator_detects_adjacent_particles",
            "vocab:koe",
            lambda pattern: pattern.update(
                ja="わたしはが学生です。", kana="わたしはがくせいです。"
            ),
            "validator:adjacent_wa_ga_particles",
        ),
        (
            "grammar_detection_mismatch",
            "vocab:kao",
            lambda pattern: pattern.update(ja="かお", kana="かお"),
            "grammar_ids_do_not_match_catalog",
        ),
    ]

    rejected: list[str] = []
    for name, unit_id, corrupt, expected_reason in corruptions:
        case_root = tmp_path / name / "levels"
        shutil.copytree(CONTENT_ROOT, case_root)
        unit_path = next(
            path
            for path in case_root.glob("a0/*.yaml")
            if yaml.safe_load(path.read_text(encoding="utf-8"))["id"] == unit_id
        )
        raw = yaml.safe_load(unit_path.read_text(encoding="utf-8"))
        corrupt(raw["patterns"][0])
        unit_path.write_text(
            yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )

        try:
            report = verify_content(case_root, DICTIONARY, apply_status=False)
        except ContentBuildError:
            assert expected_reason == "schema_rejection", name
            rejected.append(name)
            continue

        result = next(unit for unit in report["units"] if unit["id"] == unit_id)
        assert result["status"] == "draft_unverified", (
            f"negative control escaped verification: {name}"
        )
        reasons = result["reasons"] + [
            reason for pattern in result["patterns"] for reason in pattern["reasons"]
        ]
        assert any(expected_reason in reason for reason in reasons), (name, reasons)
        rejected.append(name)

    assert len(rejected) == 10
    assert set(rejected) == {case[0] for case in corruptions}
