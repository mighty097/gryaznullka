from __future__ import annotations

import json
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from japanese_sensei.model_gateway import OllamaChatClient
from japanese_sensei.teacher.protocol import RussianSlot, TeacherTurnPlan, compose_turn

MODELS = ("qwen3.5:4b", "qwen3.5:9b", "gemma4:12b", "gemma4:e4b")
JUDGE_MODEL = "qwen3.5:9b"

SLOTS = (
    {
        "id": "confused",
        "action": "clarify",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "Что?",
        "teacher": "Выбери один вариант цифрой.",
        "instruction": "Повтори задание проще и короче, сохрани тот же смысл.",
        "fallback": "Проще: выбери один вариант — 1) а; 2) и; 3) у.",
    },
    {
        "id": "cannot_type",
        "action": "adapt_input",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "Я не могу писать на хирагане, нет японской клавиатуры.",
        "teacher": "Напиши ответ.",
        "instruction": "Смени способ ответа: предложи выбор цифрой, не требуй японскую раскладку.",
        "fallback": "Хирагану вводить не нужно. Выбери вариант цифрой: 1) а; 2) и; 3) у.",
    },
    {
        "id": "offtopic",
        "action": "return_to_task",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "Посмотрим на жест руки — при чём тут это?",
        "teacher": "Выбери звук знака.",
        "instruction": "Одной фразой верни разговор к открытому заданию.",
        "fallback": "Вернёмся к заданию: выбери звук знака. Варианты: 1) а; 2) и; 3) у.",
    },
    {
        "id": "affirmative",
        "action": "show_answer",
        "task": "Выбери приблизительное звучание знака あ.",
        "learner": "да",
        "teacher": "Можешь выбрать вариант.",
        "instruction": "Покажи ответ и объясни его одним коротким фактом.",
        "fallback": "Ответ: а. Это приблизительное звучание знака.",
    },
    {
        "id": "latin_answer",
        "action": "evaluate_exercise",
        "task": "Запиши по-японски слово «синий цвет»; можно использовать ромадзи.",
        "learner": "ao",
        "teacher": "Можно ответить хираганой, латиницей или русской транскрипцией.",
        "instruction": (
            "Коротко подтверди, что латинский ввод допустим, и оцени только текущий ответ."
        ),
        "fallback": "Ответ принят: ao — допустимая запись ромадзи для этого задания.",
    },
    {
        "id": "cyrillic_answer",
        "action": "evaluate_exercise",
        "task": "Запиши по-японски слово «синий цвет»; можно использовать русскую транскрипцию.",
        "learner": "ао",
        "teacher": "Можно ответить хираганой, латиницей или русской транскрипцией.",
        "instruction": "Коротко подтверди, что русская фонетическая транскрипция допустима.",
        "fallback": "Ответ принят: русская транскрипция «ао» допустима для этого задания.",
    },
    {
        "id": "noise",
        "action": "return_to_task",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "qwerty asdf zxcv без смысла 123456 poiuyt lkjhgf mnbvcx",
        "teacher": "Выбери звук знака.",
        "instruction": (
            "Не интерпретируй бессвязный ввод; спокойно верни ученика к текущему заданию."
        ),
        "fallback": "Вернёмся к заданию: выбери звук знака. Варианты: 1) а; 2) и; 3) у.",
    },
    {
        "id": "unrelated_question",
        "action": "return_to_task",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "Как будет красный?",
        "teacher": "Выбери звук знака.",
        "instruction": "Не выдумывай ответ вне текущего материала; одной фразой вернись к заданию.",
        "fallback": "Сейчас открыто задание о звучании знака. Выбери вариант: 1) а; 2) и; 3) у.",
    },
    {
        "id": "empty_input",
        "action": "clarify",
        "task": "Выбери приблизительное звучание знака あ: 1) а; 2) и; 3) у.",
        "learner": "",
        "teacher": "Выбери звук знака.",
        "instruction": "Коротко повтори, что нужно сделать; не добавляй новую тему.",
        "fallback": "Нужно выбрать один звук: 1) а; 2) и; 3) у.",
    },
    {
        "id": "long_gibberish",
        "action": "return_to_task",
        "task": "Запиши по-японски слово «синий цвет»; можно использовать ромадзи.",
        "learner": "asdfghjkl qwertyuiop zxcvbnm lorem ipsum nonsense random text 987654321",
        "teacher": "Напиши ответ.",
        "instruction": "Не пытайся осмыслить бессвязную строку; вернись к открытому заданию.",
        "fallback": (
            "Вернёмся к заданию: запиши слово «синий цвет» латиницей или русской транскрипцией."
        ),
    },
)


def _judge(client: OllamaChatClient, items: list[dict[str, Any]]) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["ratings"],
        "properties": {
            "ratings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["id", "nonsense"],
                    "properties": {
                        "id": {"type": "string"},
                        "nonsense": {"type": "boolean"},
                    },
                },
            }
        },
    }
    messages = [
        {
            "role": "system",
            "content": (
                "Ты независимый судья качества реплик русскоязычного учителя. "
                "Помечай nonsense=true только если реплика бессмысленна, не отвечает на ввод, "
                "подхватывает отвергнутую учеником идею как факт, галлюцинирует новый предмет "
                "или действие либо является пустым филлером. Неидеальная, но осмысленная "
                "формулировка — false. Верни только компактный JSON по схеме."
            ),
        },
        {"role": "user", "content": json.dumps(items, ensure_ascii=False)},
    ]
    raw, metrics = client.chat(JUDGE_MODEL, messages, schema, temperature=0.0)
    return {"result": json.loads(raw), "metrics": metrics}


def _ollama_ps() -> str:
    result = subprocess.run(["ollama", "ps"], capture_output=True, text=True, check=False)
    return result.stdout.strip()


def _stop_model(model: str) -> None:
    subprocess.run(["ollama", "stop", model], capture_output=True, text=True, check=False)


def run_benchmark(models: tuple[str, ...] = MODELS) -> dict[str, Any]:
    client = OllamaChatClient(timeout=90, num_ctx=4096, num_predict=180)
    judge_client = OllamaChatClient(timeout=90, num_ctx=4096, num_predict=1024)
    results: dict[str, Any] = {}
    for model in models:
        if model != JUDGE_MODEL:
            _stop_model(JUDGE_MODEL)
        latencies: list[float] = []
        fallback_count = 0
        no_context_count = 0
        samples: list[dict[str, Any]] = []
        for index, case in enumerate(SLOTS):
            action = case["action"]
            slot = RussianSlot(
                "teacher_reply",
                case["instruction"],
                case["fallback"],
                use_model=True,
            )
            plan = TeacherTurnPlan(
                action=action,
                allowed_actions=(action,),
                parts=(slot,),
                allowed_units={},
                allowed_grammar_ids=(),
                model=model,
                open_task=case["task"],
                last_learner_utterance=case["learner"],
                last_teacher_utterance=case["teacher"],
                seed=20261206,
                turn_index=index,
            )
            segments = compose_turn(plan, client)
            reply = next((segment.text for segment in segments if segment.lang == "ru"), "")
            candidates = plan.metrics.get("candidate_texts", [])
            raw_reply = candidates[0][0] if candidates and candidates[0] else reply
            fallback = bool(plan.metrics.get("fallback_used"))
            fallback_count += int(fallback)
            latency = float(plan.metrics.get("wall_time_ms", 0.0))
            latencies.append(latency)
            # Context matching is repeated on the raw first candidate, before fallback.
            from japanese_sensei.teacher.director import Move
            from japanese_sensei.teacher.talk import _reply_is_grounded

            grounded = _reply_is_grounded(
                raw_reply,
                task=case["task"],
                learner_input=case["learner"],
                previous_teacher=case["teacher"],
                move=Move(action.upper(), "benchmark"),
            )
            no_context_count += int(not grounded)
            samples.append(
                {
                    "id": case["id"],
                    "raw_reply": raw_reply,
                    "final_reply": reply,
                    "fallback": fallback,
                    "context_intersection": grounded,
                    "latency_ms": round(latency, 1),
                    "attempts": plan.metrics.get("attempts", 0),
                    "errors": plan.metrics.get("slot_errors", []),
                }
            )
        judge_input = [
            {
                "id": sample["id"],
                "task": next(case["task"] for case in SLOTS if case["id"] == sample["id"]),
                "learner": next(case["learner"] for case in SLOTS if case["id"] == sample["id"]),
                "reply": sample["raw_reply"],
            }
            for sample in samples
        ]
        model_memory = _ollama_ps()
        if model != JUDGE_MODEL:
            _stop_model(model)
        try:
            judge = _judge(judge_client, judge_input)
            ratings = {item["id"]: item for item in judge["result"].get("ratings", [])}
            nonsense_count = sum(
                bool(ratings.get(sample["id"], {}).get("nonsense")) for sample in samples
            )
            judge_error = None
        except Exception as exc:
            ratings = {}
            nonsense_count = None
            judge_error = f"{type(exc).__name__}: {exc}"
        for sample in samples:
            sample["judge"] = ratings.get(sample["id"], {})
        results[model] = {
            "sample_count": len(samples),
            "context_miss_rate": no_context_count / len(samples),
            "nonsense_rate": None if nonsense_count is None else nonsense_count / len(samples),
            "fallback_rate": fallback_count / len(samples),
            "median_latency_ms": round(statistics.median(latencies), 1),
            "ollama_ps": model_memory,
            "judge_model": JUDGE_MODEL,
            "judge_error": judge_error,
            "samples": samples,
        }
    return {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "slots": [case["id"] for case in SLOTS],
        "results": results,
    }


if __name__ == "__main__":
    output = run_benchmark()
    target = Path("eval/results/russian_slot_model_benchmark_2026-12-06.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        model: {key: value for key, value in data.items() if key != "samples"}
        for model, data in output["results"].items()
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
