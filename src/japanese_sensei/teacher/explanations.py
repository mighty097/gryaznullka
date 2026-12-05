"""Small learner-facing grammar explanations with gated Japanese examples."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.teacher.protocol import gate_japanese

_ROOT = Path(__file__).resolve().parents[3] / "content" / "teacher" / "explanations"
_FUNCTION_WORDS = {"は", "が", "を", "に", "で", "の", "も", "か", "です", "ます"}


def load_explanations(
    directory: str | Path | None = None,
    *,
    validator: JapaneseValidator | None = None,
    known_terms: set[str] | None = None,
) -> list[dict[str, Any]]:
    root = Path(directory).expanduser().resolve() if directory else _ROOT
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in sorted(root.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version", 1) != 1:
            raise ValueError(f"Unsupported teacher explanation file: {path}")
        cards = raw.get("cards", [{key: value for key, value in raw.items() if key != "version"}])
        if not isinstance(cards, list):
            raise ValueError(f"Invalid explanation cards in {path}")
        for card in cards:
            if not isinstance(card, dict):
                raise ValueError(f"Invalid explanation card in {path}")
            required = {"id", "title_ru", "level", "reviewed", "keywords", "examples"}
            answer_field = "explanation_ru" if "explanation_ru" in card else "answer_ru"
            if set(card) not in {
                frozenset(required | {"explanation_ru"}),
                frozenset(required | {"answer_ru"}),
            }:
                raise ValueError(f"Explanation fields mismatch in {path}: fields={sorted(card)}")
            card_id = card["id"]
            if (
                not isinstance(card_id, str)
                or not card_id.startswith(("grammar:", "explanation:"))
                or card_id in seen
            ):
                raise ValueError(f"Invalid or duplicate explanation ID in {path}")
            seen.add(card_id)
            if card["reviewed"] != "machine":
                raise ValueError(f"Explanation {card_id} must declare reviewed: machine")
            if card["level"] not in {"A0", "A1"}:
                raise ValueError(f"Unsupported explanation level in {card_id}")
            if not isinstance(card["title_ru"], str) or not card["title_ru"].strip():
                raise ValueError(f"Explanation {card_id} needs a Russian title")
            if not isinstance(card[answer_field], str) or len(card[answer_field]) < 30:
                raise ValueError(f"Explanation {card_id} needs substantive Russian text")
            if not isinstance(card["keywords"], list) or not card["keywords"]:
                raise ValueError(f"Explanation {card_id} needs question keywords")
            if not isinstance(card["examples"], list):
                raise ValueError(f"Explanation {card_id}.examples must be a list")
            for example in card["examples"]:
                if (
                    not isinstance(example, dict)
                    or set(example)
                    not in {
                        frozenset({"ja", "grammar_ids", "unit_id"}),
                        frozenset({"ja", "grammar_ids", "unit_id", "allowed_terms"}),
                    }
                    or not isinstance(example["ja"], str)
                    or not isinstance(example["grammar_ids"], list)
                    or not example["grammar_ids"]
                    or not isinstance(example["unit_id"], str)
                ):
                    raise ValueError(f"Invalid Japanese example in {card_id}")
                if validator is not None:
                    example_terms = set(example.get("allowed_terms", known_terms or ()))
                    example_terms.update(_FUNCTION_WORDS)
                    if any(
                        not validator.dictionary.contains(term) and term not in _FUNCTION_WORDS
                        for term in example_terms
                    ):
                        raise ValueError(f"Unverified Japanese term in example for {card_id}")
                    gate = gate_japanese(
                        example["ja"],
                        {example["unit_id"]: example_terms},
                        set(example["grammar_ids"]),
                        validator=validator,
                    )
                    if not gate.accepted:
                        raise ValueError(
                            f"Japanese example failed gate in {card_id}: {gate.issues}"
                        )
            normalized = dict(card)
            normalized["explanation_ru"] = card[answer_field]
            result.append(normalized)
    return result


def explanation_facts(
    learner_input: str,
    cards: list[dict[str, Any]],
) -> tuple[str, ...]:
    text = learner_input.casefold()
    matches = [
        (len(str(keyword)), card)
        for card in cards
        for keyword in card["keywords"]
        if str(keyword).casefold() in text
    ]
    if not matches:
        return ()
    # Prefer the narrowest answer rather than returning a dump of related cards.
    matches.sort(key=lambda item: (-item[0], item[1]["id"]))
    return (matches[0][1]["explanation_ru"],)
