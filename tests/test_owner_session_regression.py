from __future__ import annotations

import json
import re
import sqlite3

import pytest

from japanese_sensei.cli import main


def test_owner_session_transcript_is_a_real_talk_regression(tmp_path):
    fixture = (
        __import__("pathlib").Path(__file__).resolve().parents[1]
        / "eval"
        / "fixtures"
        / "owner_session_2026-12-06.txt"
    )
    transcript = fixture.read_text(encoding="utf-8")
    assert "Он звучит как ao, я не могу писать на хирогане" in transcript

    # Exact learner inputs from the captured session, including the up-arrow and Ctrl-C.
    inputs = iter(
        [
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
        ]
    )
    output: list[str] = []

    def read_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration:
            raise KeyboardInterrupt from None

    exit_code = main(
        ["talk", "--fake-llm", "--seed", "1", "--learner-db", str(tmp_path / "learner.sqlite")],
        input_fn=read_input,
        output_fn=output.append,
    )

    assert exit_code == 130
    teacher_replies = [line[4:] for line in output if line.startswith("RU> ")]
    joined = "\n".join(teacher_replies)
    assert "Базовый глосс" not in joined
    assert "（этот знак）" not in joined
    assert "жест руки" not in joined
    assert "Сейчас доступна только тема 1" in joined
    assert "Продолжим шаг за шагом" not in joined
    assert "Остановимся на одном примере" not in joined
    assert "Сейчас важнее понять основу" not in joined
    assert not any("Цвета" in reply or "Цвет" in reply for reply in teacher_replies)
    assert not any(
        re.sub(r"\s+", " ", left).casefold() == re.sub(r"\s+", " ", right).casefold()
        for left, right in zip(teacher_replies, teacher_replies[1:], strict=False)
    )
    connection = sqlite3.connect(tmp_path / "learner.sqlite")
    try:
        moves = [
            row[0] for row in connection.execute("SELECT move FROM dialog_turns ORDER BY turn_idx")
        ]
        attempts = connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    finally:
        connection.close()
    assert {"ADAPT_INPUT", "CLARIFY", "RETURN_TO_TASK", "SHOW_ANSWER", "START_EXERCISE"}.issubset(
        moves
    )
    assert attempts == 1  # only the actual answer "ao" is recorded; navigation is ignored


@pytest.mark.parametrize("learner_reply", ["да", "Что?"])
def test_ten_repeated_meta_replies_trigger_progress_or_clean_finish(tmp_path, learner_reply):
    inputs = iter(["1", *([learner_reply] * 10)])
    learner_db = tmp_path / f"learner-{len(learner_reply)}.sqlite"
    output: list[str] = []

    def read_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration as exc:
            raise KeyboardInterrupt from exc

    exit_code = main(
        ["talk", "--fake-llm", "--seed", "1", "--learner-db", str(learner_db)],
        input_fn=read_input,
        output_fn=output.append,
    )
    assert exit_code == 130
    connection = sqlite3.connect(learner_db)
    try:
        rows = connection.execute(
            "SELECT move, segments_json FROM dialog_turns ORDER BY turn_idx"
        ).fetchall()
        moves = [row[0] for row in rows]
        russian_replies = [
            segment["text"]
            for _, segments_json in rows
            for segment in json.loads(segments_json)
            if segment.get("lang") == "ru"
        ]
    finally:
        connection.close()
    assert any(move in {"SHOW_ANSWER", "START_EXERCISE", "WRAP_UP"} for move in moves[2:])
    normalized = [re.sub(r"\s+", " ", reply).casefold() for reply in russian_replies]
    assert not any(left == right for left, right in zip(normalized, normalized[1:], strict=False))
