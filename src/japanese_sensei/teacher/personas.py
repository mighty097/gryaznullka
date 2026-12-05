"""Validated, user-selectable teacher characters compiled into safe runtime controls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

AXES = ("warmth", "humor", "strictness", "verbosity", "patience", "teasing")
_CHARACTER_DIR = Path(__file__).resolve().parents[3] / "content" / "teacher" / "characters"
_BASE_MIX = {
    "A0": {"ru": 0.85, "ja": 0.15},
    "A1": {"ru": 0.75, "ja": 0.25},
    "A2": {"ru": 0.65, "ja": 0.35},
    "B1": {"ru": 0.55, "ja": 0.45},
    "N5": {"ru": 0.75, "ja": 0.25},
    "N4": {"ru": 0.65, "ja": 0.35},
    "N3": {"ru": 0.55, "ja": 0.45},
    "N2": {"ru": 0.45, "ja": 0.55},
}


def load_characters(directory: str | Path | None = None) -> dict[str, dict[str, Any]]:
    root = Path(directory).expanduser().resolve() if directory else _CHARACTER_DIR
    result: dict[str, dict[str, Any]] = {}
    for path in sorted(root.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ValueError(f"Unsupported teacher character: {path}")
        character_id = raw.get("id")
        if not isinstance(character_id, str) or not character_id or character_id in result:
            raise ValueError(f"Invalid or duplicate character ID in {path}")
        if not isinstance(raw.get("name"), str) or not raw["name"].strip():
            raise ValueError(f"Character {character_id} needs a name")
        axes = raw.get("axes")
        if not isinstance(axes, dict) or set(axes) != set(AXES):
            raise ValueError(f"Character {character_id} must define exactly {AXES}")
        if any(type(value) is not int or not 0 <= value <= 4 for value in axes.values()):
            raise ValueError(f"Character {character_id} axes must be integers from 0 to 4")
        if raw.get("address_form") not in {"ты", "вы"}:
            raise ValueError(f"Character {character_id} address_form must be ты or вы")
        examples = raw.get("examples")
        if not isinstance(examples, list) or not 5 <= len(examples) <= 8:
            raise ValueError(f"Character {character_id} needs 5–8 style examples")
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("context"), str)
            or not item["context"].strip()
            or not isinstance(item.get("style"), str)
            or not item["style"].strip()
            for item in examples
        ):
            raise ValueError(f"Character {character_id} has an invalid style example")
        forbidden = raw.get("forbidden")
        if (
            not isinstance(forbidden, list)
            or not forbidden
            or any(not isinstance(item, str) or not item.strip() for item in forbidden)
        ):
            raise ValueError(f"Character {character_id} needs style prohibitions")
        result[character_id] = raw
    if len(result) < 4:
        raise ValueError("At least four teacher characters are required")
    return result


def compile_character(
    character: dict[str, Any],
    *,
    tuning: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compile style into prompt text and bounded numeric policy settings."""
    axes = dict(character["axes"])
    for axis, value in (tuning or {}).items():
        if axis not in AXES or type(value) is not int or not 0 <= value <= 4:
            raise ValueError(f"Invalid character tuning: {axis}={value}")
        axes[axis] = value
    verbosity_shift = (axes["verbosity"] - 2) * 0.025
    language_mix = {
        level: {
            "ru": round(min(0.95, max(0.2, ratio["ru"] + verbosity_shift)), 3),
            "ja": round(max(0.05, 1 - min(0.95, max(0.2, ratio["ru"] + verbosity_shift))), 3),
        }
        for level, ratio in _BASE_MIX.items()
    }
    humor_cooldown = 10_000 if axes["humor"] == 0 else max(8, 20 - axes["humor"] * 3)
    prompt_lines = [
        f"Характер: {character['name']}. Обращение к ученику: на «{character['address_form']}».",
        "Оси характера (0–4): " + ", ".join(f"{key}={value}" for key, value in axes.items()) + ".",
        "Стиль: " + "; ".join(item["style"] for item in character["examples"]),
        "Запреты стиля: " + "; ".join(character["forbidden"]),
    ]
    return {
        "id": character["id"],
        "name": character["name"],
        "axes": axes,
        "address_form": character["address_form"],
        "character_prompt": "\n".join(prompt_lines),
        "tone": [character["name"], *[item["style"] for item in character["examples"][:2]]],
        "language_mix": language_mix,
        "humor_cooldown_turns": humor_cooldown,
        "humor_enabled": axes["humor"] > 0,
        "correction_style": "recast_only" if axes["strictness"] >= 3 else "recast_then_explain",
        "question_pause_turns": max(0, axes["patience"] - 1),
        "verbosity": axes["verbosity"],
        "teasing": axes["teasing"],
        "warmth": axes["warmth"],
    }
