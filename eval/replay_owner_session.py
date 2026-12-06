from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from japanese_sensei.cli import _verified_teacher_bank
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.skills import skill_for_exercise
from japanese_sensei.teacher.personas import compile_character, load_characters
from japanese_sensei.teacher.talk import run_talk
from japanese_sensei.teacher.topics import load_topics

OWNER_INPUTS = (
    "2",
    "ao",
    "Он звучит как ao, я не могу писать на хирогане",
    "Что?",
    "посмотрим на жест руки при чем тут",
    "да",
    "да",
    "q",
    "как будет красный",
    "\x1b[A",
)


def _seed_owner_prerequisites(learner: LearnerStore, project_root: Path) -> None:
    """Seed only the kana and word-meaning prerequisites needed by the owner's replay."""
    bank, _known_terms = _verified_teacher_bank(project_root / "content" / "levels")
    wanted = {
        ("kana:a", "kana:a:ex:write"),
        ("kana:a", "kana:a:ex:sound"),
        ("kana:o", "kana:o:ex:write"),
        ("kana:o", "kana:o:ex:sound"),
        ("kana:e", "kana:e:ex:sound"),
        ("vocab:ao", "vocab:ao:ex:meaning"),
    }
    exercises = {
        (str(unit["unit_id"]), str(exercise["id"])): (unit, exercise)
        for unit in bank
        for exercise in unit.get("exercises", ())
        if (str(unit["unit_id"]), str(exercise.get("id", ""))) in wanted
    }
    if set(exercises) != wanted:
        raise RuntimeError(f"Owner replay prerequisites missing: {sorted(wanted - set(exercises))}")
    session_id = learner.start_session("lesson", focus="owner-session-prerequisites")
    for (unit_id, exercise_id), (_unit, exercise) in exercises.items():
        answer = str(exercise["accept"][0])
        learner.record_attempt(
            session_id=session_id,
            content_id=unit_id,
            exercise_id=exercise_id,
            skill=str(exercise.get("skill") or skill_for_exercise(exercise)),
            prompt=str(exercise.get("prompt_ru") or exercise.get("prompt_ja") or "Prerequisite"),
            answer=answer,
            outcome="correct",
            schedule_rating=3 if exercise.get("schedule_eligible", True) else None,
            mastery_eligible=bool(exercise.get("mastery_eligible", True)),
        )
    learner.finish_session(session_id, summary="owner-session-prerequisites")


def replay(model: str, sensei_home: Path, output_path: Path) -> int:
    events: list[str] = []
    source_audit: list[str] = []
    index = 0

    def read_input(_prompt: str) -> str:
        nonlocal index
        if index >= len(OWNER_INPUTS):
            raise EOFError
        value = OWNER_INPUTS[index]
        index += 1
        events.append("УЧЕНИК> [UP]" if value == "\x1b[A" else f"УЧЕНИК> {value}")
        return "[UP]" if value == "\x1b[A" else value

    def output(line: str) -> None:
        events.append(f"УЧИТЕЛЬ> {line}")

    with tempfile.TemporaryDirectory(prefix=f"sensei-owner-{model.replace(':', '-')}-") as tmp:
        learner_db = Path(tmp) / "learner.sqlite"
        project_root = Path(__file__).resolve().parents[1]
        verified_bank, known_terms = _verified_teacher_bank(project_root / "content" / "levels")
        seed_database = Database(learner_db)
        seed_learner = LearnerStore(seed_database)
        try:
            _seed_owner_prerequisites(seed_learner, project_root)
        finally:
            seed_learner.close()
            seed_database.close()
        database = Database(learner_db)
        learner = LearnerStore(database)
        dictionary = DictionaryRepository(sensei_home / "dictionaries" / "jmdict.sqlite")
        owner_topics = [
            topic
            for topic in load_topics()
            if topic["id"] in {"topic:hiragana-sounds", "topic:visual-art", "topic:ha-ga-particles"}
        ]
        try:
            result = run_talk(
                learner,
                input_fn=read_input,
                output_fn=output,
                seed=4,
                fake_llm=False,
                model=model,
                persona=compile_character(load_characters()["calm-sensei"]),
                validator=JapaneseValidator(dictionary),
                known_terms=known_terms,
                verified_bank=verified_bank,
                topic_catalog=owner_topics,
            )
        finally:
            learner.close()
            database.close()
            dictionary.close()
        connection = sqlite3.connect(learner_db)
        try:
            for turn_idx, move, segments_json in connection.execute(
                "SELECT turn_idx, move, segments_json FROM dialog_turns ORDER BY turn_idx"
            ):
                segments = json.loads(segments_json)
                russian_sources = [
                    f"{item.get('source')}:{item.get('status')}"
                    for item in segments
                    if item.get("lang") == "ru"
                ]
                source_audit.append(
                    f"turn={turn_idx} move={move} ru_source={','.join(russian_sources) or 'none'}"
                )
        finally:
            connection.close()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        f"# Owner session replay — {model}\n\n"
        + "\n".join(events)
        + "\n\n## Per-turn source and tool audit\n\n"
        + "\n".join(f"- `{line}`" for line in source_audit)
        + "\n\n## Full turn metrics\n\n```json\n"
        + json.dumps(list(result.turn_metrics), ensure_ascii=False, indent=2)
        + "\n```\n\n"
        + f"Teacher turns: `{result.turns}`. Learner DB: temporary test database, "
        "deleted after run.\n",
        encoding="utf-8",
    )
    print("\n".join(events))
    print(f"\nturns={result.turns}; transcript={output_path}")
    return 0


def main_cli() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--sensei-home",
        type=Path,
        default=Path(os.environ.get("SENSEI_HOME", "~/Projects/japanese-sensei/data")).expanduser(),
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not (args.sensei_home / "content.sqlite").is_file():
        parser.error(f"content database not found under {args.sensei_home}")
    return replay(args.model, args.sensei_home, args.output)


if __name__ == "__main__":
    raise SystemExit(main_cli())
