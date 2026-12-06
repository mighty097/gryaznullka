from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from japanese_sensei.cli import main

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


def replay(model: str, sensei_home: Path, output_path: Path) -> int:
    events: list[str] = []
    source_audit: list[str] = []
    index = 0

    def read_input(_prompt: str) -> str:
        nonlocal index
        if index >= len(OWNER_INPUTS):
            events.append("УЧЕНИК> ^C")
            raise KeyboardInterrupt
        value = OWNER_INPUTS[index]
        index += 1
        events.append("УЧЕНИК> [UP]" if value == "\x1b[A" else f"УЧЕНИК> {value}")
        return value

    def output(line: str) -> None:
        events.append(f"УЧИТЕЛЬ> {line}")

    with tempfile.TemporaryDirectory(prefix=f"sensei-owner-{model.replace(':', '-')}-") as tmp:
        learner_db = Path(tmp) / "learner.sqlite"
        exit_code = main(
            [
                "talk",
                "--model",
                model,
                "--seed",
                "1",
                "--learner-db",
                str(learner_db),
                "--content-db",
                str(sensei_home / "content.sqlite"),
                "--dictionary-db",
                str(sensei_home / "dictionaries" / "jmdict.sqlite"),
            ],
            input_fn=read_input,
            output_fn=output,
        )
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
        + "\n\n## Russian slot source audit\n\n"
        + "\n".join(f"- `{line}`" for line in source_audit)
        + f"\n\nExit code: `{exit_code}`. Learner DB: temporary test database, "
        "deleted after run.\n",
        encoding="utf-8",
    )
    print("\n".join(events))
    print(f"\nexit_code={exit_code}; transcript={output_path}")
    return exit_code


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
