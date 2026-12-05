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
