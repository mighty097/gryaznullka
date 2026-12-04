#!/usr/bin/env python3
"""Read-only integrity audit for the Qwen 0.6B Serena/Ryan long-form corpus."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import wave
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
REPORT = EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json"
CSV_REPORT = REPORT.with_suffix(".csv")
KEY = EXPERIMENT / "reports/qwen06b-longform-audition-key.json"
PAGE = EXPERIMENT / "ui/qwen06b-longform-audition.html"
OUTPUT = EXPERIMENT / "reports/qwen06b-longform-integrity-2026-12-05.json"


class AuditionPageParser(HTMLParser):
    """Extract phrase/variant/audio relationships from the actual audition page."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []
        self.item: dict[str, Any] | None = None
        self.clip: dict[str, str] | None = None
        self.capture_heading = False
        self.heading: list[str] = []
        self.rating_ids: set[str] = set()
        self.rating_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "section" and "item" in classes:
            self.item = {"phrase_id": values.get("data-phrase", ""), "clips": []}
            self.items.append(self.item)
        elif tag == "section" and "clip" in classes and self.item is not None:
            self.clip = {"label": "", "audio": ""}
        elif tag == "h3" and self.clip is not None:
            self.capture_heading = True
            self.heading = []
        elif tag == "audio" and self.clip is not None:
            self.clip["audio"] = values.get("src") or ""
        elif tag == "input" and values.get("data-rating"):
            self.rating_ids.add(values["data-rating"] or "")
            self.rating_count += 1

    def handle_data(self, data: str) -> None:
        if self.capture_heading:
            self.heading.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self.capture_heading:
            self.capture_heading = False
            heading = "".join(self.heading).strip()
            self.clip["label"] = heading.removeprefix("Вариант ") if self.clip else ""
        elif tag == "section" and self.clip is not None:
            if self.item is not None:
                self.item["clips"].append(self.clip)
            self.clip = None
        elif tag == "section" and self.item is not None:
            self.item = None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit() -> dict[str, Any]:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    key = json.loads(KEY.read_text(encoding="utf-8"))
    parser = AuditionPageParser()
    parser.feed(PAGE.read_text(encoding="utf-8"))
    rows = report["rows"]
    row_by_path = {row["wav"]: row for row in rows}
    if len(row_by_path) != len(rows):
        raise ValueError("Benchmark report contains duplicate WAV paths")
    if len(rows) != 38 or len(report["phrases"]) != 16:
        raise ValueError("Expected 16 phrases and 38 benchmark rows")
    if len(key["items"]) != 16 or len(parser.items) != 16:
        raise ValueError("Blind key/page must each contain 16 phrases")

    key_by_id = {item["phrase_id"]: item for item in key["items"]}
    page_by_id = {item["phrase_id"]: item for item in parser.items}
    if len(key_by_id) != 16 or len(page_by_id) != 16:
        raise ValueError("Duplicate or missing phrase IDs in key/page")
    if parser.rating_ids != {
        f"{item['phrase_id']}:{label}" for item in key["items"] for label in ("A", "B")
    }:
        raise ValueError("Rating controls do not match all 32 blind variants")
    if parser.rating_count != 32:
        raise ValueError("Blind page must contain exactly 32 rating controls")

    audio_root = (EXPERIMENT / "audio/qwen06b-longform-serena-ryan").resolve()
    file_records: list[dict[str, Any]] = []
    hashes: dict[str, str] = {}
    for row in rows:
        relative = Path(row["wav"])
        path = (EXPERIMENT / relative).resolve()
        if not path.is_relative_to(audio_root) or not path.is_file():
            raise ValueError(f"Missing or out-of-root WAV: {relative}")
        if path.stat().st_size != int(row["wav_bytes"]):
            raise ValueError(f"WAV byte-size mismatch: {relative}")
        with wave.open(str(path), "rb") as wav_file:
            params = wav_file.getparams()
            duration = wav_file.getnframes() / wav_file.getframerate()
        if (params.nchannels, params.sampwidth, params.framerate) != (1, 2, 24000):
            raise ValueError(f"Unexpected WAV format for {relative}: {params}")
        if abs(duration - float(row["audio_seconds"])) > 0.0001:
            raise ValueError(f"WAV duration mismatch: {relative}")
        digest = sha256(path)
        hashes[row["wav"]] = digest
        file_records.append(
            {
                "path": row["wav"],
                "sha256": digest,
                "bytes": path.stat().st_size,
                "phrase_id": row["phrase_id"],
                "speaker": row["speaker"],
                "repeat_index": row["repeat_index"],
                "seed": row["seed"],
                "duration_seconds": duration,
                "sample_rate": params.framerate,
                "channels": params.nchannels,
                "sample_width_bytes": params.sampwidth,
                "asr_accepted_match": bool(row["asr_accepted_match"]),
            }
        )

    primary_count = 0
    a_speakers: list[str] = []
    for phrase_id, key_item in key_by_id.items():
        page_item = page_by_id.get(phrase_id)
        if page_item is None:
            raise ValueError(f"Blind page missing phrase {phrase_id}")
        if len(key_item["clips"]) != 2 or len(page_item["clips"]) != 2:
            raise ValueError(f"Phrase {phrase_id} must have exactly two blind clips")
        key_clips = {clip["label"]: clip for clip in key_item["clips"]}
        page_clips = {clip["label"]: clip for clip in page_item["clips"]}
        if set(key_clips) != {"A", "B"} or set(page_clips) != {"A", "B"}:
            raise ValueError(f"Phrase {phrase_id} must have exactly A/B clips")
        if {clip["speaker"] for clip in key_clips.values()} != {"serena", "ryan"}:
            raise ValueError(f"Phrase {phrase_id} does not compare Serena and Ryan")
        a_speakers.append(key_clips["A"]["speaker"])
        for label in ("A", "B"):
            key_clip = key_clips[label]
            page_clip = page_clips[label]
            if page_clip["audio"] != key_clip["audio"]:
                raise ValueError(f"Blind page/key audio mismatch: {phrase_id}:{label}")
            audio_name = Path(key_clip["audio"]).name
            if not key_clip["audio"].startswith("/longform-audition/audio/"):
                raise ValueError(f"Unexpected audio URL: {key_clip['audio']}")
            row_path = f"audio/qwen06b-longform-serena-ryan/{audio_name}"
            row = row_by_path.get(row_path)
            if row is None or row["repeat_index"] != 1:
                raise ValueError(f"Primary clip missing from benchmark report: {row_path}")
            if row["phrase_id"] != phrase_id or row["speaker"] != key_clip["speaker"]:
                raise ValueError(f"Primary clip metadata mismatch: {row_path}")
            primary_count += 1
    if primary_count != 32 or a_speakers.count("serena") != 8:
        raise ValueError("Expected 32 primary clips and balanced 8/8 A assignments")

    with CSV_REPORT.open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    if len(csv_rows) != len(rows):
        raise ValueError("CSV and JSON benchmark row counts differ")
    for json_row, csv_row in zip(rows, csv_rows, strict=True):
        for field in ("phrase_id", "speaker", "wav", "wav_bytes", "audio_seconds"):
            if str(json_row[field]) != csv_row[field]:
                raise ValueError(f"CSV/JSON mismatch for {json_row['wav']} field {field}")

    repeat_pairs = []
    for row in rows:
        if row["repeat_index"] != 2:
            continue
        first_path = row["wav"].replace("_r2.wav", "_r1.wav")
        identical = hashes[first_path] == hashes[row["wav"]]
        repeat_pairs.append(
            {
                "phrase_id": row["phrase_id"],
                "speaker": row["speaker"],
                "identical_sha256": identical,
                "sha256": hashes[row["wav"]],
            }
        )
    if len(repeat_pairs) != 6 or not all(item["identical_sha256"] for item in repeat_pairs):
        raise ValueError("Fixed-seed repeat anchors are not byte-identical")

    rejected = [
        {
            "phrase_id": row["phrase_id"],
            "speaker": row["speaker"],
            "audio_seconds": row["audio_seconds"],
            "asr_transcript": row["asr_transcript"],
            "asr_cer": row["asr_cer"],
        }
        for row in rows
        if not row["asr_accepted_match"]
    ]
    return {
        "created_at": datetime.now(UTC).isoformat(),
        "source_report": str(REPORT.relative_to(ROOT)),
        "source_report_sha256": sha256(REPORT),
        "source_csv": str(CSV_REPORT.relative_to(ROOT)),
        "source_csv_sha256": sha256(CSV_REPORT),
        "blind_key": str(KEY.relative_to(ROOT)),
        "blind_key_sha256": sha256(KEY),
        "blind_page": str(PAGE.relative_to(ROOT)),
        "blind_page_sha256": sha256(PAGE),
        "summary": {
            "phrases": 16,
            "primary_blind_clips": primary_count,
            "benchmark_wavs": len(file_records),
            "A_serena": a_speakers.count("serena"),
            "A_ryan": a_speakers.count("ryan"),
            "repeat_pairs": len(repeat_pairs),
            "repeat_pairs_byte_identical": sum(item["identical_sha256"] for item in repeat_pairs),
            "asr_rejected_rows": len(rejected),
        },
        "repeat_pairs": repeat_pairs,
        "asr_rejected_rows": rejected,
        "files": file_records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-manifest", action="store_true")
    parser.add_argument("--force", action="store_true", help="replace the integrity manifest")
    args = parser.parse_args()
    result = audit()
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    if args.write_manifest:
        if OUTPUT.exists() and not args.force:
            raise SystemExit(f"Refusing to overwrite existing manifest: {OUTPUT}")
        OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Manifest written: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
