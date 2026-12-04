"""Append previously unindexed research WAV files to the audio manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import wave
from datetime import datetime, timezone
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
AUDIO = EXPERIMENT / "audio"
MANIFEST = EXPERIMENT / "reports/audio-manifest.json"


def wav_metadata(path: Path) -> dict[str, int]:
    with wave.open(str(path), "rb") as wav:
        return {
            "sample_rate": wav.getframerate(),
            "channels": wav.getnchannels(),
            "sample_width_bytes": wav.getsampwidth(),
            "frames": wav.getnframes(),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    files = manifest.setdefault("files", [])
    known = {item["path"] for item in files}
    additions = []
    for path in sorted(AUDIO.rglob("*.wav")):
        if "user-recorded" in path.parts:
            continue
        relative = path.relative_to(EXPERIMENT).as_posix()
        if relative in known:
            continue
        data = path.read_bytes()
        if relative.startswith("audio/voice-loop-qwen/"):
            run_id = Path(relative).parts[2]
            note = f"Qwen3.5-4B voice-loop audio; run {run_id}"
        else:
            note = "Additional local TTS research WAV artifact"
        additions.append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "wav": wav_metadata(path),
                "note": note,
            }
        )
    if args.dry_run:
        print(f"Would add {len(additions)} WAV files")
        for item in additions:
            print(item["path"])
        return 0
    files.extend(additions)
    files.sort(key=lambda item: item["path"])
    manifest["count"] = len(files)
    manifest["generated_at"] = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - Python 3.10 env
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Added {len(additions)} WAV files; manifest now contains {len(files)} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
