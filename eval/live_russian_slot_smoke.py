from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from japanese_sensei.cli import main


def run(model: str, sensei_home: Path, output_path: Path, utterances: tuple[str, ...]) -> int:
    events: list[str] = []
    learner_index = 0

    def read_input(_prompt: str) -> str:
        nonlocal learner_index
        if learner_index < len(utterances):
            value = utterances[learner_index]
            learner_index += 1
            events.append(f"УЧЕНИК> {value}")
            return value
        events.append("УЧЕНИК> ^C")
        raise KeyboardInterrupt

    def output(line: str) -> None:
        events.append(f"УЧИТЕЛЬ> {line}")

    source_audit: list[str] = []
    with tempfile.TemporaryDirectory(prefix=f"sensei-slot-{model.replace(':', '-')}-") as tmp:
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
                source_audit.append(
                    f"turn={turn_idx} move={move} "
                    + ",".join(
                        f"{item.get('source')}:{item.get('status')}"
                        for item in segments
                        if item.get("lang") == "ru"
                    )
                )
        finally:
            connection.close()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        f"# Live Russian slot smoke — {model}\n\n"
        + "\n".join(events)
        + "\n\n## Source audit\n\n"
        + "\n".join(f"- `{line}`" for line in source_audit)
        + f"\n\nExit code: `{exit_code}`. Temporary learner DB deleted.\n",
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
    parser.add_argument("--utterance", action="append")
    args = parser.parse_args()
    utterances = tuple(args.utterance or ("не понимаю", "не понимаю"))
    return run(args.model, args.sensei_home, args.output, utterances)


if __name__ == "__main__":
    raise SystemExit(main_cli())
