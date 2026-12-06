from __future__ import annotations

import re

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

    # Same learner inputs as the captured session; terminal escape sequences and
    # Ctrl-C are represented by a clean exit so the test can inspect persisted turns.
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
            "/выход",
        ]
    )
    output: list[str] = []

    def read_input(_prompt: str) -> str:
        try:
            return next(inputs)
        except StopIteration:
            return "/выход"

    exit_code = main(
        ["talk", "--fake-llm", "--seed", "1", "--learner-db", str(tmp_path / "learner.sqlite")],
        input_fn=read_input,
        output_fn=output.append,
    )

    assert exit_code == 0
    teacher_replies = [line[4:] for line in output if line.startswith("RU> ")]
    joined = "\n".join(teacher_replies)
    assert "Базовый глосс" not in joined
    assert "（этот знак）" not in joined
    assert "жест руки" not in joined
    assert not any("Цвета" in reply or "Цвет" in reply for reply in teacher_replies)
    assert not any(
        re.sub(r"\s+", " ", left).casefold() == re.sub(r"\s+", " ", right).casefold()
        for left, right in zip(teacher_replies, teacher_replies[1:], strict=False)
    )
