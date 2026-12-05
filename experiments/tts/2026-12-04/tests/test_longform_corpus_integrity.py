from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import wave
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
MANIFEST = EXPERIMENT / "reports/qwen06b-longform-integrity-2026-12-05.json"
REPORT = EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json"
REPORT_CSV = REPORT.with_suffix(".csv")
PAGE = EXPERIMENT / "ui/qwen06b-longform-audition.html"
AUDIO_ROOT = EXPERIMENT / "audio/qwen06b-longform-serena-ryan"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_blind_audition_page_and_audio_corpus_match_public_manifest() -> None:
    """Verify the blind page/corpus without reading the separate answer-key file."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    page = PAGE.read_text(encoding="utf-8")

    assert manifest["source_report_sha256"] == sha256(REPORT)
    assert manifest["source_csv_sha256"] == sha256(REPORT_CSV)
    assert manifest["blind_page_sha256"] == sha256(PAGE)

    rows = {row["wav"]: row for row in report["rows"]}
    records = {record["path"]: record for record in manifest["files"]}
    assert len(rows) == len(records) == 38
    assert set(rows) == set(records)

    for relative, record in records.items():
        path = (EXPERIMENT / relative).resolve()
        assert path.parent == AUDIO_ROOT.resolve()
        assert path.is_file()
        assert path.stat().st_size == record["bytes"] == rows[relative]["wav_bytes"]
        assert sha256(path) == record["sha256"]
        with wave.open(str(path), "rb") as audio:
            params = audio.getparams()
            duration = audio.getnframes() / audio.getframerate()
        assert (params.nchannels, params.sampwidth, params.framerate) == (1, 2, 24000)
        assert abs(duration - record["duration_seconds"]) < 0.0001
        assert abs(duration - rows[relative]["audio_seconds"]) < 0.0001

    sections = re.findall(
        r"<section class='item' data-phrase='([^']+)'>(.*?)"
        r"(?=<section class='item' data-phrase=|<div class=\"toolbar\")",
        page,
        flags=re.DOTALL,
    )
    assert len(sections) == 16
    phrase_text = {phrase["id"]: phrase["text"] for phrase in report["phrases"]}
    assert len(phrase_text) == 16
    a_speakers = {"serena": 0, "ryan": 0}
    used_paths: set[str] = set()

    for phrase_id, section in sections:
        assert phrase_id in phrase_text
        heading = re.search(r"<h2 class='phrase'>(.*?)</h2>", section, flags=re.DOTALL)
        assert heading and html.unescape(heading.group(1)) == phrase_text[phrase_id]
        clips = re.findall(
            r"<h3>Вариант ([AB])</h3><audio controls preload='none' src='([^']+)'",
            section,
        )
        assert len(clips) == 2
        assert {label for label, _ in clips} == {"A", "B"}
        speakers: set[str] = set()
        for label, url in clips:
            prefix = "/longform-audition/audio/"
            assert url.startswith(prefix)
            filename = Path(url.removeprefix(prefix)).name
            assert filename == url.removeprefix(prefix)
            match = re.fullmatch(r"([a-z0-9_]+)_(serena|ryan)_r1\.wav", filename)
            assert match and match.group(1) == phrase_id
            speaker = match.group(2)
            speakers.add(speaker)
            relative = f"audio/qwen06b-longform-serena-ryan/{filename}"
            assert relative in records and relative not in used_paths
            row = rows[relative]
            assert row["phrase_id"] == phrase_id and row["speaker"] == speaker
            assert row["repeat_index"] == 1
            used_paths.add(relative)
            if label == "A":
                a_speakers[speaker] += 1
        assert speakers == {"serena", "ryan"}

        for kind in ("rating", "notes"):
            ids = re.findall(rf"data-{kind}='([^']+)'", section)
            assert sorted(ids) == [f"{phrase_id}:A", f"{phrase_id}:B"]

    assert len(used_paths) == 32
    assert a_speakers == {"serena": 8, "ryan": 8}

    repeat_pairs = manifest["repeat_pairs"]
    assert len(repeat_pairs) == 6
    for pair in repeat_pairs:
        stem = f"{pair['phrase_id']}_{pair['speaker']}"
        first = f"audio/qwen06b-longform-serena-ryan/{stem}_r1.wav"
        second = f"audio/qwen06b-longform-serena-ryan/{stem}_r2.wav"
        assert records[first]["sha256"] == records[second]["sha256"] == pair["sha256"]
        assert pair["identical_sha256"] is True

    with REPORT_CSV.open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(csv_rows) == 38
    for json_row, csv_row in zip(report["rows"], csv_rows, strict=True):
        for field in ("phrase_id", "speaker", "wav", "wav_bytes", "audio_seconds"):
            assert str(json_row[field]) == csv_row[field]
