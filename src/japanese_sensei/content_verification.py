"""Deterministic, local-only verification for authored curriculum content."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml
from fugashi import Tagger

from japanese_sensei.content_builder import load_content, machine_content_hash
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator

_JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]")
_PUNCTUATION_RE = re.compile(r"[\s\u3000、。，．・！？!?…]+")
_SMALL_KANA = set("ぁぃぅぇぉゃゅょゎゕっァィゥェォャュョヮヵッ")
_MAX_MORA_BY_LEVEL = {"A0": 20, "A1": 35}
_REPORT_PATH = "content/verification_report.json"


def unit_content_hash(unit: dict[str, Any]) -> str:
    return machine_content_hash(unit)


def _normalise_reading(value: str) -> str:
    return _PUNCTUATION_RE.sub("", value)


def _mora_count(value: str) -> int:
    return sum(character not in _SMALL_KANA for character in value if not character.isspace())


def _politeness_mixed(tokens: list[Any], tagger: Tagger, text: str) -> bool:
    polite = False
    plain = False
    for token in tagger(text):
        feature = token.feature
        surface = token.surface
        ctype = str(getattr(feature, "cType", "") or "")
        if ctype in {"助動詞-デス", "助動詞-マス"} or surface in {
            "です",
            "ます",
            "でした",
            "ません",
        }:
            polite = True
        if ctype == "助動詞-ダ" or surface in {"だ", "だった", "じゃない", "ではない"}:
            plain = True
        if str(getattr(feature, "pos1", "")) == "動詞" and str(
            getattr(feature, "cForm", "")
        ).startswith("終止形"):
            plain = True
    return polite and plain


def _verify_pattern(
    unit: dict[str, Any],
    pattern: dict[str, Any],
    validator: JapaneseValidator,
    dictionary: DictionaryRepository,
    tagger: Tagger,
) -> dict[str, Any]:
    reasons: list[str] = []
    text = pattern["ja"]
    unknown_tokens = [token.surface for token in tagger(text) if getattr(token, "is_unk", False)]
    reasons.extend(f"unidic_unknown_token:{surface}" for surface in unknown_tokens)
    if not pattern.get("ru", "").strip():
        reasons.append("empty_russian_translation")
    if _JAPANESE_RE.search(pattern.get("ru", "")):
        reasons.append("japanese_script_in_russian_translation")
    if _mora_count(pattern.get("kana", "")) > _MAX_MORA_BY_LEVEL.get(unit["level"], 35):
        reasons.append("phrase_exceeds_level_length")

    expected_grammar = pattern.get("grammar_pattern_id")
    grammar_catalog = {item.id: item for item in validator.grammar_catalog}
    if expected_grammar is not None:
        grammar = grammar_catalog.get(expected_grammar)
        if (
            grammar is None
            or grammar.classification != "supported"
            or grammar.unit_id != unit["id"]
        ):
            reasons.append("grammar_id_not_linked_to_catalog")

    result = validator.validate(text, known_terms=set(), max_new_terms=99)
    if result.issues:
        reasons.extend(f"validator:{issue.split(':', 1)[0]}" for issue in result.issues)
    for token in result.tokens:
        if unit["type"] == "kana" and token.pos == "kana":
            continue
        if not dictionary.contains(token.surface) and not dictionary.contains(token.lemma):
            reasons.append(f"word_not_in_jmdict:{token.surface}")

    actual_reading = "".join(token.reading for token in result.tokens)
    expected_reading = _normalise_reading(pattern["kana"])
    actual_reading = _normalise_reading(actual_reading)
    if actual_reading != expected_reading:
        reasons.append("unidic_reading_mismatch")

    actual_grammar = sorted(result.grammar_pattern_ids)
    expected_grammar_ids = sorted([expected_grammar] if expected_grammar else [])
    if actual_grammar != expected_grammar_ids:
        reasons.append("grammar_ids_do_not_match_catalog")
    if _politeness_mixed(result.tokens, tagger, text):
        reasons.append("mixed_polite_and_plain_forms")

    return {
        "ja": text,
        "status": "machine_verified" if not reasons else "draft_unverified",
        "reasons": sorted(set(reasons)),
        "checks": {
            "unidic_unknown_tokens": not unknown_tokens,
            "validator": not result.issues,
            "jmdict": not any(reason.startswith("word_not_in_jmdict:") for reason in reasons),
            "unidic_reading": actual_reading == expected_reading,
            "grammar_ids": actual_grammar == expected_grammar_ids,
            "politeness": not _politeness_mixed(result.tokens, tagger, text),
            "length": _mora_count(pattern.get("kana", ""))
            <= _MAX_MORA_BY_LEVEL.get(unit["level"], 35),
            "russian_translation": bool(pattern.get("ru", "").strip())
            and not _JAPANESE_RE.search(pattern.get("ru", "")),
        },
        "unidic_reading": actual_reading,
        "grammar_pattern_ids": actual_grammar,
    }


def _stamp_yaml(path: Path, unit_result: dict[str, Any], report_date: str) -> None:
    unit_hash = unit_result["content_hash"]
    status = unit_result["status"]
    raw_text = path.read_text(encoding="utf-8")
    pattern_results = unit_result["patterns"]
    stamp_blocks = iter(pattern_results)

    raw_text = re.sub(
        r"(?m)^([ \t]{4})machine:\n(?:^[ \t]{6}[^\n]*\n)+",
        "",
        raw_text,
    )
    raw_text = re.sub(
        r"(?m)^[ \t]{2}machine_verification:\n(?:^[ \t]{4}[^\n]*\n)+",
        "",
        raw_text,
    )
    raw_text = re.sub(r"\n{4,}", "\n\n\n", raw_text)

    def replace_pattern(match: re.Match[str]) -> str:
        block = next(stamp_blocks)
        indent = match.group("indent")
        return (
            match.group(0)
            + "\n"
            + f"{indent}machine:\n"
            + f"{indent}  status: {block['status']}\n"
            + f"{indent}  content_hash: {unit_hash}\n"
            + f"{indent}  report: {_REPORT_PATH}\n"
            + f'{indent}  date: "{report_date}"\n'
        )

    raw_text = re.sub(
        r"(?m)^(?P<indent>[ \t]*)native: (?:true|false)[ \t]*$",
        replace_pattern,
        raw_text,
    )
    raw_text = re.sub(
        r"(?m)^([ \t]{2}publication_status:)[ \t]*[^\n]+$",
        rf"\1 {status}",
        raw_text,
    )
    if "publication_status:" not in raw_text:
        raise ValueError(f"Missing metadata.publication_status in {path}")
    metadata_block = (
        "  machine_verification:\n"
        f"    status: {status}\n"
        f"    content_hash: {unit_hash}\n"
        f"    report: {_REPORT_PATH}\n"
        f'    date: "{report_date}"\n'
    )
    raw_text = re.sub(
        r"(?m)^([ \t]{2}publication_status: [^\n]+\n)",
        lambda match: match.group(1) + metadata_block,
        raw_text,
        count=1,
    )
    path.write_text(raw_text, encoding="utf-8")
    updated = yaml.safe_load(path.read_text(encoding="utf-8"))
    if updated.get("metadata", {}).get("publication_status") != status:
        raise ValueError(f"Could not persist verification status for {path}")


def verify_content(
    source_root: str | Path,
    dictionary_path: str | Path,
    *,
    apply_status: bool = True,
) -> dict[str, Any]:
    root = Path(source_root).expanduser().resolve()
    units = load_content(root)
    report_date = date.today().isoformat()
    results: list[dict[str, Any]] = []
    failure_histogram: Counter[str] = Counter()
    with DictionaryRepository(dictionary_path) as dictionary:
        validator = JapaneseValidator(dictionary)
        tagger = Tagger()
        for unit in units:
            if unit.data["level"] not in {"A0", "A1"}:
                continue
            data = unit.data
            unit_reasons: list[str] = []
            if not data.get("meaning_ru", "").strip():
                unit_reasons.append("empty_russian_translation")
            if _JAPANESE_RE.search(data.get("meaning_ru", "")):
                unit_reasons.append("japanese_script_in_russian_translation")
            pattern_results = [
                _verify_pattern(data, pattern, validator, dictionary, tagger)
                for pattern in data["patterns"]
            ]
            for pattern_result in pattern_results:
                failure_histogram.update(pattern_result["reasons"])
            status = (
                "machine_verified"
                if not unit_reasons
                and pattern_results
                and all(pattern["status"] == "machine_verified" for pattern in pattern_results)
                else "draft_unverified"
            )
            failure_histogram.update(unit_reasons)
            results.append(
                {
                    "id": data["id"],
                    "type": data["type"],
                    "level": data["level"],
                    "status": status,
                    "content_hash": unit_content_hash(data),
                    "reasons": sorted(set(unit_reasons)),
                    "patterns": pattern_results,
                }
            )

    if apply_status:
        by_id = {unit.data["id"]: unit.source_path for unit in units}
        for result in results:
            _stamp_yaml(by_id[result["id"]], result, report_date)

    unit_count = len(results)
    verified_units = sum(result["status"] == "machine_verified" for result in results)
    phrase_count = sum(len(result["patterns"]) for result in results)
    verified_phrases = sum(
        pattern["status"] == "machine_verified"
        for result in results
        for pattern in result["patterns"]
    )
    return {
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "dictionary": str(Path(dictionary_path).expanduser().resolve()),
        "checks": [
            "content_builder_schema_and_references",
            "fugashi_unidic_unknown_tokens",
            "jmdict_word_lookup",
            "grammar_catalog_id_match",
            "unidic_reading_match",
            "polite_plain_form_consistency",
            "level_phrase_length",
            "russian_translation_nonempty_and_no_japanese",
            "japanese_validator_issues",
        ],
        "summary": {
            "units_total": unit_count,
            "units_machine_verified": verified_units,
            "units_draft_unverified": unit_count - verified_units,
            "phrases_total": phrase_count,
            "phrases_machine_verified": verified_phrases,
            "phrases_draft_unverified": phrase_count - verified_phrases,
            "unit_pass_rate": verified_units / unit_count if unit_count else 0.0,
            "phrase_pass_rate": verified_phrases / phrase_count if phrase_count else 0.0,
        },
        "failure_histogram": dict(sorted(failure_histogram.items())),
        "units": results,
    }


def write_report(report: dict[str, Any], path: str | Path) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
