"""Create a 30-clip local recording manifest from the exact A0 bank."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
SOURCE = EXPERIMENT / "reports/a0-tts-asr-comparison.json"
MIXED = [
    ("Скажи: あ", "あ"),
    ("Повтори: か", "か"),
    ("Слово あお", "あお"),
    ("Слово いえ", "いえ"),
    ("Теперь いけ", "いけ"),
    ("Это かお", "かお"),
    ("Повтори きく", "きく"),
    ("Скажи こえ", "こえ"),
    ("Слово うえ", "うえ"),
    ("Я говорю: あい", "あい"),
]


def main() -> int:
    source_rows = json.loads(SOURCE.read_text(encoding="utf-8"))["a0_content"]["rows"]
    scenarios = []
    for index, row in enumerate(source_rows, 1):
        scenarios.append(
            {
                "id": f"novice_{index:02d}_{Path(row['source']).stem}",
                "audio_path": f"audio/user-recorded/{index:02d}.wav",
                "recording_prompt": row["text"],
                "reference_full": row["text"],
                "reference_ja": row["text"],
                "recording_mode": "japanese_only",
                "recording_pass": "a0_bank",
                "input_kind": "user_recorded_required",
                "status": "awaiting_user_recording",
            }
        )
    for offset, (prompt, japanese) in enumerate(MIXED, len(scenarios) + 1):
        scenarios.append(
            {
                "id": f"novice_{offset:02d}_ru_ja_mixed",
                "audio_path": f"audio/user-recorded/{offset:02d}.wav",
                "recording_prompt": prompt,
                "reference_full": prompt,
                "reference_ja": japanese,
                "recording_mode": "ru_ja_mixed",
                "recording_pass": "code_switch",
                "input_kind": "user_recorded_required",
                "status": "awaiting_user_recording",
            }
        )
    path = EXPERIMENT / "scenarios/novice-asr-30-template.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "recordings_required": 30,
                "unique_japanese_targets": 20,
                "mixed_language_targets": 10,
                "audio_format_recommendation": (
                    "WAV PCM16 mono; 16 kHz preferred; resampling is supported"
                ),
                "privacy": (
                    "Do not commit files from audio/user-recorded/ or the completed local manifest."
                ),
                "scenarios": scenarios,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Created {len(scenarios)} recording slots: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
