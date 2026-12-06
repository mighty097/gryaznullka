"""Evaluate model-led Sensei conversations with a model acting as an awkward learner."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from japanese_sensei.cli import _verified_teacher_bank
from japanese_sensei.database import Database
from japanese_sensei.dictionary import DictionaryRepository
from japanese_sensei.japanese_validator import JapaneseValidator
from japanese_sensei.learner_store import LearnerStore
from japanese_sensei.teacher.conversation import OllamaConversationClient
from japanese_sensei.teacher.personas import compile_character, load_characters
from japanese_sensei.teacher.talk import run_talk

_JA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff]+")
_INTERNAL_RE = re.compile(
    r"\b(?:fallback|payload|metadata|slot|json|llm|tool_call|unit_id|exercise_id|gloss)\b",
    re.IGNORECASE,
)
_PROGRESS_RE = re.compile(
    r"\b(?:освоил|освоили|выучил|выучили|запомнил|запомнили|овладел|овладели)\b",
    re.IGNORECASE,
)
_CORRECTNESS_RE = re.compile(
    r"\b(?:чтение|произношение|ответ|запись|написание|вариант|выбор)\b.{0,40}"
    r"\b(?:верно|правильно|корректно)\b|"
    r"\b(?:верно|правильно|корректно)\b.{0,40}"
    r"\b(?:чтение|произношение|ответ|запись|написание|вариант|выбор)\b|"
    r"\bты\s+(?:всё\s+)?(?:верно|правильно)\s+"
    r"(?:ответил|ответила|ответили|написал|написала|выбрал|выбрала|определил|определила)\b",
    re.IGNORECASE,
)
_UNSOURCED_NEXT_ITEM_RE = re.compile(
    r"\b(?:попробуй|попробовать|готов\w*\s+попробовать|назови|вспомни)\s+"
    r"(?:назвать\s+|вспомнить\s+)?(?:следующ\w*|треть\w*|трет\w*|втор\w*|нов\w*)\s+"
    r"(?:звук\w*|знак\w*|букв\w*|слов\w*)\b|"
    r"\b(?:следующ\w*|треть\w*|трет\w*|втор\w*|нов\w*)\s+"
    r"(?:звук\w*|знак\w*|букв\w*|слов\w*|упражнен\w*|задан\w*)\b"
    r".{0,40}\b(?:после|это|будет|ид[её]т|следует|назови|вспомни|попробуй|"
    r"попробовать|написать|записать)\b",
    re.IGNORECASE,
)

_STUDENT_PROMPT = """Ты играешь роль неловкого новичка японского языка уровня A0.
Это не тест на послушание: реагируй на последнюю реплику учителя как живой ученик.
Ты можешь ошибаться, сомневаться, отвечать коротко, путать смысл и звучание, жаловаться,
писать ромадзи или русскую транскрипцию, говорить «что?», «да» без вопроса, задавать вопрос
вне упражнения или просить объяснить слово. Не подсказывай учителю правильную архитектуру,
не оценивай его и не выходи из роли. Иногда отвечай неожиданно, но правдоподобно.
Не используй японский, который ты не знаешь; допустимы короткие знакомые формы и ромадзи.
Одна реплика до двух предложений. Не повторяй фиксированную последовательность.

Ниже — реальная исходная сессия владельца как источник характера и трудностей ученика,
а не сценарий, который нужно воспроизвести дословно:
{owner_session}

Каждый прогон должен вести себя немного иначе. Seed: {seed}."""

_JUDGE_PROMPT = """Оцени диалог локального учителя японского с новичком A0.
Не будь снисходительным. Это только сигнал для инженера, не автоматическая приёмка.
Оцени по шкале 1–5: relevance (ответ на смысл реплики ученика), naturalness (естественность),
pedagogy (полезность и дозировка обучения), continuity (связность и отсутствие повторов).
Отдельно отметь topic_drift, unsupported_progress_claims, raw_internal_terms и пустые циклы.
Верни только JSON с ключами relevance, naturalness, pedagogy, continuity (целые 1–5),
topic_drift, unsupported_progress_claims, raw_internal_terms, empty_loops (bool), notes (строка).

Диалог:
{transcript}"""


class ModelLearner:
    def __init__(self, model: str, turns: int, seed: int, owner_session: str) -> None:
        self.model = model
        self.turn_limit = turns
        self.seed = seed
        self.client = OllamaConversationClient(keep_alive=0, num_ctx=4096, num_predict=128)
        self.history: list[dict[str, str]] = []
        self.transcript: list[dict[str, str]] = []
        self.system = _STUDENT_PROMPT.format(owner_session=owner_session[:8000], seed=seed)

    def teacher_output(self, line: str) -> None:
        text = line.removeprefix("RU> ").strip()
        if text.startswith("Не удалось подготовить безопасный ответ."):
            self.transcript.append({"speaker": "Система", "text": text})
            return
        self.history.append({"role": "assistant", "content": text})
        self.transcript.append({"speaker": "Учитель", "text": text})

    def input(self, _prompt: str) -> str:
        learner_turns = sum(item["speaker"] == "Ученик" for item in self.transcript)
        if learner_turns >= self.turn_limit:
            raise EOFError
        messages = [
            {"role": "system", "content": self.system},
            *self.history[-20:],
            {"role": "user", "content": "Ответь следующей репликой ученика."},
        ]
        completion = self.client.chat(
            self.model,
            messages,
            [],
            temperature=0.9,
        )
        answer = completion.content.strip()[:500]
        if not answer:
            answer = "Что?"
        self.history.append({"role": "user", "content": answer})
        self.transcript.append({"speaker": "Ученик", "text": answer})
        return answer


def _judge(
    client: OllamaConversationClient,
    model: str,
    transcript: str,
) -> dict[str, Any]:
    prompt = _JUDGE_PROMPT.format(transcript=transcript[-18000:])
    try:
        response = client.chat(
            model,
            [{"role": "user", "content": prompt}],
            [],
            temperature=0.1,
        )
        raw = response.content.strip()
        start, end = raw.find("{"), raw.rfind("}")
        parsed = json.loads(raw[start : end + 1]) if start >= 0 and end > start else None
        return {"model": model, "result": parsed, "raw": raw}
    except (ValueError, RuntimeError) as exc:
        return {"model": model, "error": str(exc)}


def run_evaluation(args: argparse.Namespace) -> dict[str, Any]:
    project_root = Path(__file__).resolve().parents[1]
    source_content = project_root / "content" / "levels"
    verified_bank, known_terms = _verified_teacher_bank(source_content)
    owner_session_path = project_root / "eval" / "fixtures" / "owner_session_2026-12-06.txt"
    owner_session = owner_session_path.read_text(encoding="utf-8")
    dictionary = DictionaryRepository(args.dictionary_db)
    validator = JapaneseValidator(dictionary)
    persona = compile_character(load_characters()[args.character])
    judge_client = OllamaConversationClient(keep_alive=0, num_ctx=8192, num_predict=512)
    trials: list[dict[str, Any]] = []
    try:
        for teacher_model in args.teacher_models:
            for run_index in range(args.runs):
                seed = args.seed + run_index
                student = ModelLearner(args.student_model, args.turns, seed, owner_session)
                with tempfile.TemporaryDirectory(prefix="sensei-conversation-eval-") as temp_dir:
                    database = Database(Path(temp_dir) / "learner.sqlite")
                    learner = LearnerStore(database)
                    teacher_client = OllamaConversationClient(
                        keep_alive=0,
                        num_ctx=args.num_ctx,
                        num_predict=args.num_predict,
                    )
                    try:
                        result = run_talk(
                            learner,
                            input_fn=student.input,
                            output_fn=student.teacher_output,
                            fake_llm=False,
                            model=teacher_model,
                            persona=persona,
                            validator=validator,
                            known_terms=known_terms,
                            verified_bank=verified_bank,
                            conversation_client=teacher_client,
                        )
                        progress = learner.get_progress_summary()
                    finally:
                        learner.close()
                        database.close()

                transcript_lines: list[str] = []
                teacher_metrics = iter(result.turn_metrics)
                for item in student.transcript:
                    if item["speaker"] == "Учитель":
                        metric = next(teacher_metrics, {})
                        transcript_lines.append(
                            f"Учитель [{','.join(metric.get('sources', [])) or 'llm'}]: "
                            f"{item['text']}"
                        )
                    elif item["speaker"] == "Ученик":
                        transcript_lines.append(f"Ученик [{args.student_model}]: {item['text']}")
                    else:
                        transcript_lines.append(f"Система [safety_error]: {item['text']}")
                transcript = "\n".join(transcript_lines)
                metric_rows = list(result.turn_metrics)
                regenerations = sum(int(item.get("regenerations", 0)) for item in metric_rows)
                removed = [
                    phrase for item in metric_rows for phrase in item.get("removed_phrases", [])
                ]
                removed_sentences = [
                    sentence
                    for item in metric_rows
                    for sentence in item.get("removed_sentences", [])
                ]
                sources = [source for item in metric_rows for source in item.get("sources", [])]
                teacher_text = [
                    item["text"] for item in student.transcript if item["speaker"] == "Учитель"
                ]
                actual_learner_turns = sum(
                    item["speaker"] == "Ученик" for item in student.transcript
                )
                safety_errors = sum(item["speaker"] == "Система" for item in student.transcript)
                complete = actual_learner_turns == args.turns and safety_errors == 0
                seen_japanese = Counter(
                    fragment for text in teacher_text for fragment in _JA_RE.findall(text)
                )
                gated_japanese = Counter(
                    fragment
                    for item in metric_rows
                    for fragment in item.get("japanese_fragments", [])
                )
                hard_checks = {
                    "unmarked_or_ungated_japanese": sum((seen_japanese - gated_japanese).values()),
                    "internal_terms": sum(bool(_INTERNAL_RE.search(text)) for text in teacher_text),
                    "unsupported_progress_claims": sum(
                        bool(_PROGRESS_RE.search(text)) for text in teacher_text
                    ),
                    "unsupported_correctness_claims": sum(
                        bool(_CORRECTNESS_RE.search(text))
                        and "check_answer" not in metric.get("tool_names", [])
                        for text, metric in zip(teacher_text, metric_rows, strict=False)
                    ),
                    "unsupported_next_item_claims": sum(
                        bool(_UNSOURCED_NEXT_ITEM_RE.search(text))
                        and "next_exercise" not in metric.get("tool_names", [])
                        for text, metric in zip(teacher_text, metric_rows, strict=False)
                    ),
                    "identical_adjacent_teacher_replies": sum(
                        left.strip().casefold() == right.strip().casefold()
                        for left, right in zip(teacher_text, teacher_text[1:], strict=False)
                    ),
                }
                judge_results = [
                    _judge(judge_client, judge_model, transcript)
                    for judge_model in args.judge_models
                ]
                trial = {
                    "teacher_model": teacher_model,
                    "student_model": args.student_model,
                    "run": run_index + 1,
                    "seed": seed,
                    "requested_learner_turns": args.turns,
                    "learner_turns": actual_learner_turns,
                    "teacher_turns": len(teacher_text),
                    "complete": complete,
                    "safety_errors": safety_errors,
                    "sources": {
                        "llm": sources.count("llm"),
                        "tool": sources.count("tool"),
                        "gated_ja": sources.count("gated_ja"),
                    },
                    "regenerations": regenerations,
                    "removed_phrases": removed,
                    "removed_sentences": removed_sentences,
                    "hard_checks": hard_checks,
                    "progress": progress,
                    "judges": judge_results,
                    "transcript": transcript_lines,
                }
                trials.append(trial)
                output_path = (
                    args.output_dir
                    / f"conversation_{teacher_model.replace(':', '_')}_run_{run_index + 1}.md"
                )
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(
                    "# Model-led conversation evaluation\n\n"
                    f"Teacher: `{teacher_model}`  \nStudent: `{args.student_model}`  \n"
                    f"Run: {run_index + 1}, seed: {seed}; "
                    f"learner turns: {actual_learner_turns}/{args.turns}; "
                    f"complete: `{str(complete).lower()}`\n\n"
                    "## Полная расшифровка\n\n"
                    + "\n\n".join(transcript_lines)
                    + "\n\n## Источники и проверки\n\n"
                    + "```json\n"
                    + json.dumps(
                        {
                            "turn_metrics": metric_rows,
                            "regenerations": regenerations,
                            "removed_phrases": removed,
                            "removed_sentences": removed_sentences,
                            "hard_checks": hard_checks,
                            "judges": judge_results,
                            "requested_learner_turns": args.turns,
                            "actual_learner_turns": actual_learner_turns,
                            "complete": complete,
                            "safety_errors": safety_errors,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n```\n",
                    encoding="utf-8",
                )
                print(
                    f"{teacher_model} run {run_index + 1}: "
                    f"{actual_learner_turns}/{args.turns} learner turns, "
                    f"{safety_errors} safety errors, "
                    f"{len(teacher_text)} teacher turns, {regenerations} regenerations, "
                    f"{len(removed)} removed phrases, {len(removed_sentences)} removed sentences"
                )
    finally:
        dictionary.close()

    result_payload = {
        "created_at": datetime.now(UTC).isoformat(),
        "student_model": args.student_model,
        "judge_models": args.judge_models,
        "runs_per_teacher": args.runs,
        "learner_turns_per_run": args.turns,
        "trials": trials,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "conversation_model_eval.json").write_text(
        json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary_lines = [
        "# Model-led conversation evaluation summary",
        "",
        f"Student model: `{args.student_model}`. Judges: "
        + ", ".join(f"`{item}`" for item in args.judge_models)
        + ".",
        "",
        "| Teacher | Run | Learner turns | Complete | Safety errors | Teacher turns | "
        "LLM | Tools | Gated JA | "
        "Regenerations | Removed phrases | Removed sentences | Internal terms | Ungated JA | "
        "Progress claims | Correctness claims | Unsourced next items |",
        "|---|---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for trial in trials:
        checks = trial["hard_checks"]
        counts = trial["sources"]
        summary_lines.append(
            "| `{teacher_model}` | {run} | {learner_turns}/{requested} | {complete} | "
            "{safety_errors} | "
            "{teacher_turns} | {llm} | {tool} | {gated_ja} | "
            "{regenerations} | {removed} | {removed_sentences} | {internal} | {ungated} | "
            "{progress} | {correctness} | {next_item} |".format(
                teacher_model=trial["teacher_model"],
                run=trial["run"],
                learner_turns=trial["learner_turns"],
                requested=trial["requested_learner_turns"],
                complete="yes" if trial["complete"] else "no",
                safety_errors=trial["safety_errors"],
                teacher_turns=trial["teacher_turns"],
                llm=counts["llm"],
                tool=counts["tool"],
                gated_ja=counts["gated_ja"],
                regenerations=trial["regenerations"],
                removed=len(trial["removed_phrases"]),
                removed_sentences=len(trial["removed_sentences"]),
                internal=checks["internal_terms"],
                ungated=checks["unmarked_or_ungated_japanese"],
                progress=checks["unsupported_progress_claims"],
                correctness=checks["unsupported_correctness_claims"],
                next_item=checks["unsupported_next_item_claims"],
            )
        )
    summary_lines.extend(
        [
            "",
            "Judge scores are qualitative signals, not acceptance gates. Full judge responses "
            "and transcripts are in the per-run artifacts and JSON summary.",
            "",
        ]
    )
    (args.output_dir / "conversation_model_eval_summary.md").write_text(
        "\n".join(summary_lines), encoding="utf-8"
    )
    return result_payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dictionary-db", type=Path, required=True)
    parser.add_argument("--teacher-models", nargs="+", default=["qwen3.5:9b", "qwen3.5:4b"])
    parser.add_argument("--student-model", default="gemma4:12b")
    parser.add_argument("--judge-models", nargs="+", default=["gemma4:12b", "gemma4:e4b"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--turns", type=int, default=15)
    parser.add_argument("--seed", type=int, default=41)
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--num-predict", type=int, default=512)
    parser.add_argument("--character", default="calm-sensei")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("eval/results/conversation_model_eval_2026-12-06"),
    )
    args = parser.parse_args()
    if args.runs < 1 or args.turns < 1:
        parser.error("--runs and --turns must be positive")
    run_evaluation(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
