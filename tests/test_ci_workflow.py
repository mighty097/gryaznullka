from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import yaml
from tools import download_dictionary
from tools.pytest_no_skips import has_skips

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_ci_uses_locked_dependencies_and_supported_python_matrix() -> None:
    workflow = yaml.load(
        (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )

    assert workflow["on"] == {"push": "", "pull_request": ""}
    job = workflow["jobs"]["test"]
    checkout = job["steps"][0]
    assert checkout["with"]["fetch-depth"] == "0"
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    commands = "\n".join(step.get("run", "") for step in job["steps"] if isinstance(step, dict))
    assert 'version: "0.13.10"' in (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(
        encoding="utf-8"
    )
    assert "uv sync --frozen --extra dev --no-install-project" in commands
    assert "uv pip install --no-build-isolation --no-deps -e ." in commands
    assert "tools/download_dictionary.py" not in commands
    assert "tools/build_dictionary.py" not in commands
    assert "tools/build_content.py" not in commands
    assert "source-only tests" in "\n".join(
        step.get("name", "") for step in job["steps"] if isinstance(step, dict)
    )
    assert "python -m pytest -p tools.pytest_no_skips -q -rs" in commands
    for withheld_test_module in (
        "tests/test_a0_content.py",
        "tests/test_learning_journey_integration.py",
        "tests/test_benchmark.py",
        "tests/test_validator_eval.py",
        "tests/test_grammar_catalog.py",
    ):
        assert f"--ignore={withheld_test_module}" in commands
    for catalogue_dependent_test in (
        "tests/test_lesson_runner.py::test_runner_introduces_linked_grammar_and_records_grammar_card_separately",
        "tests/test_model_gateway.py::test_model_sentence_with_catalogued_noun_copula_is_labeled_as_limited_check",
        "tests/test_model_gateway.py::test_feedback_correction_confidence_uses_catalogued_noun_copula",
    ):
        assert f"--deselect={catalogue_dependent_test}" in commands
    assert "ruff check src tests tools" in commands
    assert "ruff format --check src tests tools" in commands
    assert "python -m compileall -q src tests tools" in commands
    whitespace_exclusion = ":(exclude)licenses/EDRDG-GENERAL-DICTIONARY-LICENCE.html"
    assert (
        f"git diff --check \"$PR_BASE_SHA...$HEAD_SHA\" -- . '{whitespace_exclusion}'" in commands
    )
    assert f"git diff --check \"$BEFORE_SHA...$HEAD_SHA\" -- . '{whitespace_exclusion}'" in commands
    assert f"git show --check --oneline \"$HEAD_SHA\" -- . '{whitespace_exclusion}'" in commands


def test_locked_build_backend_and_python_requirements_are_consistent() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((PROJECT_ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert project["project"]["requires-python"] == lock["requires-python"] == ">=3.11"
    assert project["build-system"]["requires"] == ["setuptools==84.2.1"]
    assert "setuptools==84.2.1" in project["project"]["optional-dependencies"]["dev"]

    packages = {package["name"]: package for package in lock["package"]}
    assert packages["setuptools"]["version"] == "84.2.1"
    assert packages["japanese-sensei-core"]["version"] == project["project"]["version"]
    for package in ("fsrs", "fugashi", "pyyaml", "unidic-lite", "pytest", "ruff"):
        assert package in packages


def test_jmdict_checksum_is_consistent_across_downloader_attribution_and_local_data() -> None:
    checksum = download_dictionary.SOURCE_SHA256
    assert re.fullmatch(r"[0-9a-f]{64}", checksum)
    attribution = (PROJECT_ROOT / "ATTRIBUTION.md").read_text(encoding="utf-8")
    assert checksum in attribution

    archive = PROJECT_ROOT / "data/dictionaries/JMdict-current.json.tgz"
    if archive.exists():
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        assert digest == checksum

    manifest = archive.with_suffix(archive.suffix + ".manifest.json")
    if manifest.exists():
        manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
        assert manifest_data["sha256"] == checksum
        assert manifest_data["downloaded_sha256"] == checksum


def test_ci_skip_guard_detects_skipped_reports() -> None:
    assert not has_skips([])
    assert has_skips([object()])


def test_publication_notes_explain_withheld_content_and_source_only_ci() -> None:
    notes = (PROJECT_ROOT / "PUBLICATION_NOTES.md").read_text(encoding="utf-8")
    assert "content/levels/a0/*.yaml" in notes
    assert "eval/" in notes
    assert "docs/SPEC.md" in notes
    assert "source-only" in notes
