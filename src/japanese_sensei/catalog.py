"""Starter kana curriculum authored for the Japanese Sensei project.

This module contains only the basic modern gojuon rows for hiragana and
katakana. Voiced sounds, contracted sounds, sokuon, and long-vowel rules are
intentionally reserved for a later curriculum milestone.
"""

from __future__ import annotations

from dataclasses import dataclass

from japanese_sensei.models import (
    CurriculumModule,
    CurriculumModuleUnit,
    LearningUnit,
)
from japanese_sensei.store import LearningStore


@dataclass(frozen=True, slots=True)
class KanaItem:
    character: str
    romaji: str


@dataclass(frozen=True, slots=True)
class KanaRow:
    key: str
    title: str
    objective: str
    items: tuple[KanaItem, ...]


@dataclass(frozen=True, slots=True)
class SeedResult:
    units_added: int
    modules_added: int
    links_added: int
    units_existing: int
    modules_existing: int
    links_existing: int


def _row(
    key: str,
    title: str,
    objective: str,
    characters: str,
    romaji: tuple[str, ...],
) -> KanaRow:
    return KanaRow(
        key=key,
        title=title,
        objective=objective,
        items=tuple(
            KanaItem(character, reading)
            for character, reading in zip(characters, romaji, strict=True)
        ),
    )


_ROWS: tuple[KanaRow, ...] = (
    _row(
        "vowels",
        "Гласные",
        "Различать и читать пять базовых гласных знаков.",
        "あいうえお",
        ("a", "i", "u", "e", "o"),
    ),
    _row(
        "k",
        "Ряд K",
        "Читать слоги ряда K.",
        "かきくけこ",
        ("ka", "ki", "ku", "ke", "ko"),
    ),
    _row(
        "s",
        "Ряд S",
        "Читать слоги ряда S, включая сочетание shi.",
        "さしすせそ",
        ("sa", "shi", "su", "se", "so"),
    ),
    _row(
        "t",
        "Ряд T",
        "Читать слоги ряда T, включая chi и tsu.",
        "たちつてと",
        ("ta", "chi", "tsu", "te", "to"),
    ),
    _row(
        "n",
        "Ряд N",
        "Читать слоги ряда N.",
        "なにぬねの",
        ("na", "ni", "nu", "ne", "no"),
    ),
    _row(
        "h",
        "Ряд H",
        "Читать слоги ряда H, включая звук fu.",
        "はひふへほ",
        ("ha", "hi", "fu", "he", "ho"),
    ),
    _row(
        "m",
        "Ряд M",
        "Читать слоги ряда M.",
        "まみむめも",
        ("ma", "mi", "mu", "me", "mo"),
    ),
    _row(
        "y",
        "Ряд Y",
        "Читать три базовых слога ряда Y.",
        "やゆよ",
        ("ya", "yu", "yo"),
    ),
    _row(
        "r",
        "Ряд R",
        "Читать слоги ряда R.",
        "らりるれろ",
        ("ra", "ri", "ru", "re", "ro"),
    ),
    _row(
        "w-n",
        "Ряд W и отдельный знак N",
        "Читать わ, を и отдельный носовой знак ん.",
        "わをん",
        ("wa", "wo", "n"),
    ),
)

_SCRIPTS = (
    ("hiragana", "Хирагана"),
    ("katakana", "Катакана"),
)

_KATAKANA_ROWS = (
    "アイウエオ",
    "カキクケコ",
    "サシスセソ",
    "タチツテト",
    "ナニヌネノ",
    "ハヒフヘホ",
    "マミムメモ",
    "ヤユヨ",
    "ラリルレロ",
    "ワヲン",
)


def _script_rows(script: str) -> tuple[KanaRow, ...]:
    if script == "hiragana":
        return _ROWS
    if script == "katakana":
        return tuple(
            KanaRow(
                key=row.key,
                title=row.title,
                objective=row.objective,
                items=tuple(
                    KanaItem(character, item.romaji)
                    for character, item in zip(characters, row.items, strict=True)
                ),
            )
            for row, characters in zip(_ROWS, _KATAKANA_ROWS, strict=True)
        )
    raise ValueError(f"Unsupported kana script: {script}")


def seed_basic_kana_catalog(store: LearningStore) -> SeedResult:
    """Insert the basic hiragana and katakana curriculum idempotently.

    Existing matching records are preserved, including learner state. If an
    existing ID has conflicting canonical content or curriculum placement,
    the function raises ValueError instead of silently overwriting it.
    """

    expected_units: dict[str, LearningUnit] = {}
    expected_modules: dict[str, CurriculumModule] = {}
    expected_links: dict[str, list[CurriculumModuleUnit]] = {}

    sequence = 0
    for script, script_title in _SCRIPTS:
        previous_unit_ids: tuple[str, ...] = ()
        for row in _script_rows(script):
            module_id = f"pre-n5.kana.{script}.{row.key}"
            unit_ids = tuple(f"kana.{script}.{item.character}" for item in row.items)
            module = CurriculumModule(
                id=module_id,
                title=f"{script_title}: {row.title}",
                level="pre_n5",
                sequence=sequence,
                description=row.objective,
                source_name="Japanese Sensei starter kana catalog",
                source_license="project-authored",
                objectives=[row.objective],
                metadata={
                    "published": True,
                    "script": script,
                    "catalog_version": "0.1.0",
                },
            )
            expected_modules[module_id] = module

            links: list[CurriculumModuleUnit] = []
            position = 0
            for unit_id in previous_unit_ids:
                links.append(
                    CurriculumModuleUnit(
                        module_id=module_id,
                        unit_id=unit_id,
                        position=position,
                        relation="prerequisite",
                    )
                )
                position += 1

            for item in row.items:
                unit_id = f"kana.{script}.{item.character}"
                expected_units[unit_id] = LearningUnit(
                    id=unit_id,
                    unit_type="kana",
                    surface=item.character,
                    reading=item.romaji,
                    level="pre_n5",
                    explanation=(f"Базовый знак {script_title.lower()}; чтение: {item.romaji}."),
                    source_name="Japanese Sensei starter kana catalog",
                    source_license="project-authored",
                    metadata={
                        "script": script,
                        "row": row.key,
                        "romaji": item.romaji,
                        "sound_class": "basic_gojuon",
                    },
                )
                links.append(
                    CurriculumModuleUnit(
                        module_id=module_id,
                        unit_id=unit_id,
                        position=position,
                        relation="introduces",
                    )
                )
                position += 1

            expected_links[module_id] = links
            previous_unit_ids = unit_ids
            sequence += 1

    units_added = units_existing = 0
    modules_added = modules_existing = 0
    links_added = links_existing = 0

    # Validate all existing records before making any changes.
    for unit_id, expected in expected_units.items():
        existing = store.get_learning_unit(unit_id)
        if existing is None:
            continue
        if (
            existing.unit_type != expected.unit_type
            or existing.surface != expected.surface
            or existing.reading != expected.reading
            or existing.level != expected.level
            or existing.explanation != expected.explanation
            or existing.source_name != expected.source_name
            or existing.source_ref != expected.source_ref
            or existing.source_license != expected.source_license
            or existing.metadata != expected.metadata
        ):
            raise ValueError(f"Existing learning unit conflicts with kana catalog: {unit_id}")

    existing_modules = {module.id: module for module in store.list_curriculum_modules()}
    existing_sequences = {
        (module.level, module.sequence): module.id for module in existing_modules.values()
    }
    for module_id, expected in expected_modules.items():
        conflicting_id = existing_sequences.get((expected.level, expected.sequence))
        if conflicting_id is not None and conflicting_id != module_id:
            raise ValueError(
                "Curriculum sequence is already occupied by another module: "
                f"{expected.level}/{expected.sequence} -> {conflicting_id}"
            )
        existing = existing_modules.get(module_id)
        if existing is None:
            continue
        if (
            existing.title != expected.title
            or existing.level != expected.level
            or existing.sequence != expected.sequence
            or existing.description != expected.description
            or existing.source_name != expected.source_name
            or existing.source_ref != expected.source_ref
            or existing.source_license != expected.source_license
            or existing.objectives != expected.objectives
            or existing.metadata != expected.metadata
        ):
            raise ValueError(f"Existing curriculum module conflicts with kana catalog: {module_id}")

    for module_id, links_for_module in expected_links.items():
        existing_links = {
            link.unit_id: link for link in store.list_curriculum_module_units(module_id)
        }
        expected_unit_ids = {link.unit_id for link in links_for_module}
        unexpected_unit_ids = set(existing_links) - expected_unit_ids
        if unexpected_unit_ids:
            unexpected = ", ".join(sorted(unexpected_unit_ids))
            raise ValueError(
                f"Existing module has unexpected kana catalog links: {module_id}: {unexpected}"
            )
        for expected in links_for_module:
            existing = existing_links.get(expected.unit_id)
            if existing is not None and (
                existing.position != expected.position or existing.relation != expected.relation
            ):
                raise ValueError(
                    "Existing curriculum link conflicts with kana catalog: "
                    f"{module_id} -> {expected.unit_id}"
                )

    # Insert canonical units first so all module links satisfy foreign keys.
    for unit_id, unit in expected_units.items():
        if store.get_learning_unit(unit_id) is None:
            store.add_learning_unit(unit)
            units_added += 1
        else:
            units_existing += 1

    for module_id, module in expected_modules.items():
        if module_id not in existing_modules:
            store.add_curriculum_module(module)
            modules_added += 1
        else:
            modules_existing += 1

        existing_links = {
            link.unit_id: link for link in store.list_curriculum_module_units(module_id)
        }
        for link in expected_links[module_id]:
            if link.unit_id not in existing_links:
                store.add_curriculum_module_unit(link)
                links_added += 1
            else:
                links_existing += 1

    return SeedResult(
        units_added=units_added,
        modules_added=modules_added,
        links_added=links_added,
        units_existing=units_existing,
        modules_existing=modules_existing,
        links_existing=links_existing,
    )
