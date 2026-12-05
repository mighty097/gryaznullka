#!/usr/bin/env python3
"""Run the fixed ten-turn teacher conversation against a temporary learner profile."""

from __future__ import annotations

import argparse
import re
import tempfile
from pathlib import Path
from typing import Any

from japanese_sensei.content_builder import load_content, machine_content_hash
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.paths import default_data_dir
from japanese_sensei.teacher.personas import compile_character, load_characters
from japanese_sensei.teacher.talk import run_talk
from japanese_sensei.teacher.topics import load_topics

INPUTS = (
    "わたしはが学生です。",
    "не понимаю",
    "2",
    "давай упражнение",
    "かおです。",
    "что значит かお?",
    "я слушаю",
    "почему は и が разные?",
    "спасибо",
    "пока",
)


def _verified_bank(root: Path) -> tuple[list[dict[str, Any]], set[str]]:
    bank: list[dict[str, Any]] = []
    known_terms: set[str] = set()
    for source_unit in load_content(root / "content" / "levels"):
        data = source_unit.data
        metadata = data["metadata"]
        machine = metadata.get("machine_verification", {})
        unit_hash = machine_content_hash(data)
        if (
            metadata.get("publication_status") != "machine_verified"
            or machine.get("status") != "machine_verified"
            or machine.get("content_hash") != unit_hash
        ):
            continue
        headword = data.get("headword")
        terms = {headword} if headword else set()
        known_terms.update(terms)
        for pattern in data["patterns"]:
            phrase_machine = pattern["checked"].get("machine", {})
            if (
                phrase_machine.get("status") != "machine_verified"
                or phrase_machine.get("content_hash") != unit_hash
            ):
                continue
            phrase_terms = terms | {
                value for value in (pattern.get("ja"), pattern.get("kana")) if value
            }
            bank.append(
                {
                    "unit_id": data["id"],
                    "unit_status": "machine_verified",
                    "phrase_status": "machine_verified",
                    "ja": pattern["ja"],
                    "grammar_pattern_id": pattern.get("grammar_pattern_id"),
                    "headword": data.get("headword", ""),
                    "kana": data.get("kana", ""),
                    "meaning_ru": data.get("meaning_ru", ""),
                    "explanation_ru": data.get("explanation_ru", ""),
                    "exercises": data.get("exercises", []),
                    "terms": sorted(phrase_terms),
                }
            )
            known_terms.update(phrase_terms)
    return bank, known_terms


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use the local Ollama model")
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument(
        "--persona",
        choices=tuple(load_characters()),
        default="calm-sensei",
        help="teacher character used for this acceptance run",
    )
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--dictionary-db", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval/results/teacher_talk_live_10_t4c_calm-sensei_2026-12-05.md"),
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    bank, known_terms = _verified_bank(root)
    dictionary_path = args.dictionary_db or default_data_dir() / "dictionaries/jmdict.sqlite"
    transcript = [
        "# Japanese Sensei — T4c fixed ten-input dialogue",
        "",
        f"Mode: {'live' if args.live else 'fake/offline'}; "
        f"model: {args.model if args.live else 'fake'}; persona: {args.persona}",
        "",
    ]
    input_index = 0

    def input_fn(_prompt: str) -> str:
        nonlocal input_index
        if input_index >= len(INPUTS):
            raise EOFError
        value = INPUTS[input_index]
        input_index += 1
        transcript.append(f"Ученик> {value}")
        return value

    def output_fn(value: str) -> None:
        transcript.append(value)

    with tempfile.TemporaryDirectory(prefix="sensei-t4c-eval-") as temporary:
        learner = LearnerStore(Database(Path(temporary) / "learner.sqlite"))
        dictionary = None
        try:
            validator = None
            if dictionary_path.is_file() and known_terms:
                dictionary = DictionaryRepository(dictionary_path)
                validator = JapaneseValidator(dictionary)
            result = run_talk(
                learner,
                input_fn=input_fn,
                output_fn=output_fn,
                fake_llm=not args.live,
                model=args.model,
                ollama_url=args.ollama_url,
                validator=validator,
                known_terms=known_terms,
                verified_bank=bank,
                persona=compile_character(load_characters()[args.persona]),
                topic_catalog=load_topics(root / "content" / "teacher" / "topics.yaml"),
            )
            transcript.extend(
                [
                    "",
                    f"Teacher turns: {result.turns}",
                    "Moves: " + ", ".join(str(item["move"]) for item in result.turn_metrics),
                    "Turn diagnostics:",
                ]
            )
            for item in result.turn_metrics:
                transcript.append(
                    "- "
                    f"turn={item['turn_index']} move={item['move']} "
                    f"exercise_id={item.get('exercise_id')} "
                    f"exercise_outcome={item.get('exercise_outcome')} "
                    f"exercise_answer={item.get('exercise_answer')} "
                    f"attempts={item.get('attempts', 0)} "
                    f"fallback_used={item.get('fallback_used', False)} "
                    f"slot_errors={item.get('slot_errors', [])}"
                )
            moves = [str(item["move"]) for item in result.turn_metrics]
            teacher_replies = [
                line.split("> ", 1)[1] for line in transcript if line.startswith(("RU> ", "JA> "))
            ]
            russian_replies = [
                line.split("> ", 1)[1] for line in transcript if line.startswith("RU> ")
            ]
            fallback_turns = sum(bool(item.get("fallback_used")) for item in result.turn_metrics)
            fallback_ratio = fallback_turns / max(1, len(result.turn_metrics))
            failures: list[str] = []
            if input_index != len(INPUTS):
                failures.append(f"expected_10_inputs_got_{input_index}")
            if "START_TOPIC" not in moves or "START_EXERCISE" not in moves:
                failures.append("topic_or_exercise_was_not_started")
            topic_exercises = [
                item.get("exercise_id")
                for item in result.turn_metrics
                if item["move"] in {"START_TOPIC", "START_EXERCISE"} and item.get("exercise_id")
            ]
            if len(topic_exercises) < 2 or len(set(topic_exercises[:2])) != 2:
                failures.append("topic_and_followup_exercise_not_distinct")
            exercise_answers = [
                item for item in result.turn_metrics if item["move"] == "EVALUATE_EXERCISE"
            ]
            if not exercise_answers or exercise_answers[0].get("exercise_answer") != "かおです。":
                failures.append("active_exercise_did_not_evaluate_かおです")
            if not exercise_answers or exercise_answers[0].get("exercise_outcome") != "incorrect":
                failures.append("exercise_answer_outcome_not_recorded")
            if not any("Первая подсказка:" in line for line in russian_replies):
                failures.append("first_exercise_hint_missing")
            if moves.count("ANSWER_QUESTION") < 2:
                failures.append("direct_questions_were_not_answered")
            answer_metrics = [
                item for item in result.turn_metrics if item["move"] == "ANSWER_QUESTION"
            ]
            if args.live and (
                len(answer_metrics) < 2
                or any(item.get("fallback_used", True) for item in answer_metrics[:2])
            ):
                failures.append("live_direct_question_answer_used_fallback")
            if "лицо" not in "\n".join(transcript):
                failures.append("word_meaning_fact_missing")
            grammar_answer = "\n".join(russian_replies).casefold()
            if "тему высказывания" not in grammar_answer or "выделяет" not in grammar_answer:
                failures.append("human_wa_ga_explanation_missing")
            if "JA> わたしは学生です。 (проверено машиной)" not in transcript:
                failures.append("gated_particle_recast_missing")
            internal_terms = (
                "каталог",
                "проверенный курс",
                "проверенных машиной",
                "fallback",
                "слот",
            )
            if any(term in line.casefold() for line in russian_replies for term in internal_terms):
                failures.append("internal_teacher_terminology_leaked")
            if any(
                re.search(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff]", line)
                for line in russian_replies
            ):
                failures.append("japanese_script_leaked_into_russian_reply")
            if russian_replies and any(
                term in russian_replies[-1].casefold()
                for term in (
                    "можешь писать",
                    "можешь читать",
                    "уже начал учить",
                    "уже начали учить",
                    "освоил",
                    "выучил",
                    "научился",
                )
            ):
                failures.append("wrap_up_claimed_unverified_learning_progress")
            if russian_replies and (
                "?" in russian_replies[-1]
                or any(
                    term in russian_replies[-1].casefold()
                    for term in ("попробуем", "произнес", "упражнение", "задание", "сделаем")
                )
            ):
                failures.append("wrap_up_started_new_activity_or_asked_question")
            if any("Ты>" in line for line in transcript):
                failures.append("input_prompt_artifact_present")
            for index, reply in enumerate(teacher_replies):
                if reply in teacher_replies[max(0, index - 8) : index]:
                    failures.append(f"reply_repeated_within_eight_turns:{index}")
                    break
            transcript.extend(
                [
                    "",
                    f"Fallback turns: {fallback_turns}/{len(result.turn_metrics)} "
                    f"({fallback_ratio:.1%}) — diagnostic only; target ≤ 40%",
                    "Acceptance: " + ("PASS" if not failures else "FAIL"),
                    "Acceptance failures: " + (", ".join(failures) if failures else "none"),
                ]
            )
        finally:
            if dictionary is not None:
                dictionary.close()
            learner.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(transcript) + "\n", encoding="utf-8")
    print("\n".join(transcript))
    print(f"\nTranscript saved: {args.output}")
    return 0 if "Acceptance: PASS" in transcript else 1


if __name__ == "__main__":
    raise SystemExit(main())
