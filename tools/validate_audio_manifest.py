"""Validate research WAV manifest paths, byte sizes, hashes and WAV headers."""

from __future__ import annotations

import argparse
import hashlib
import json
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
DEFAULT_MANIFEST = EXPERIMENT / "reports/audio-manifest.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    files = manifest.get("files")
    if not isinstance(files, list) or manifest.get("count") != len(files):
        parser.error("manifest count does not match files array")
    seen: set[str] = set()
    errors = []
    for item in files:
        relative = item.get("path")
        if not isinstance(relative, str) or relative in seen:
            errors.append(f"invalid or duplicate path: {relative!r}")
            continue
        seen.add(relative)
        path = (EXPERIMENT / relative).resolve()
        if not path.is_relative_to(EXPERIMENT.resolve()):
            errors.append(f"path escapes experiment root: {relative}")
            continue
        if not path.is_file():
            errors.append(f"missing file: {relative}")
            continue
        data = path.read_bytes()
        if len(data) != item.get("bytes"):
            errors.append(f"byte-size mismatch: {relative}")
        if hashlib.sha256(data).hexdigest() != item.get("sha256"):
            errors.append(f"SHA256 mismatch: {relative}")
        if path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path), "rb") as wav:
                    actual = {
                        "sample_rate": wav.getframerate(),
                        "channels": wav.getnchannels(),
                        "sample_width_bytes": wav.getsampwidth(),
                        "frames": wav.getnframes(),
                    }
                expected = item.get("wav")
                if expected and actual != expected:
                    errors.append(f"WAV header mismatch: {relative}")
            except (wave.Error, EOFError) as exc:
                errors.append(f"invalid WAV {relative}: {exc}")
    if errors:
        print("FAIL: audio manifest validation")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"PASS: {len(files)} manifest entries; size, SHA256 and WAV headers valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
