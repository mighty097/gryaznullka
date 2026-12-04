"""Build the local JMdict SQLite database from a jmdict-simplified JSON export."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from japanese_sensei.dictionary import DictionaryBuildError, build_dictionary


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Build the local JMdict SQLite database.")
    parser.add_argument(
        "--source",
        type=Path,
        default=project_root / "data/dictionaries/JMdict-current.json.tgz",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "data/dictionaries/jmdict.sqlite",
    )
    args = parser.parse_args(argv)
    try:
        result = build_dictionary(args.source, args.output)
    except KeyboardInterrupt:
        print(
            "Dictionary build interrupted; the previously published database is retained.",
            file=sys.stderr,
        )
        return 130
    except (DictionaryBuildError, OSError, ValueError) as exc:
        print(f"Dictionary build failed: {exc}", file=sys.stderr)
        return 2
    print(
        "JMdict database built: "
        f"{result['entries']} entries, {result['lexical_forms']} lexical forms, "
        f"{result['glosses']} English glosses; data date {result['dictionary_date']}\n"
        f"Source release: {result['source_release']}\n"
        f"Source SHA-256: {result['source_sha256']}\n"
        f"Output: {result['destination']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
