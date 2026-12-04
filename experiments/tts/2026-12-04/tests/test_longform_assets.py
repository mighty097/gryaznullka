from __future__ import annotations

import json
import wave
from pathlib import Path

from tools.audit_qwen06b_longform import audit

EXPERIMENT = Path(__file__).resolve().parents[1]


def test_longform_blind_page_has_complete_blind_pairs_and_valid_audio() -> None:
    report = json.loads(
        (EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json").read_text()
    )
    key = json.loads((EXPERIMENT / "reports/qwen06b-longform-audition-key.json").read_text())
    page = (EXPERIMENT / "ui/qwen06b-longform-audition.html").read_text()
    assert len(report["phrases"]) == 16
    assert len(report["rows"]) == 38
    assert len(key["items"]) == 16
    assert page.count("data-rating='") == 32
    assert "localStorage.setItem" in page
    assert "qwen06b-longform-ratings.csv" in page
    assert "Сравнивайте A и B" in page
    assert "Вариант A" in page and "Вариант B" in page
    a_speakers = [
        next(clip["speaker"] for clip in item["clips"] if clip["label"] == "A")
        for item in key["items"]
    ]
    assert a_speakers.count("serena") == 8
    assert a_speakers.count("ryan") == 8

    audio_root = EXPERIMENT / "audio/qwen06b-longform-serena-ryan"
    for item in key["items"]:
        assert {clip["label"] for clip in item["clips"]} == {"A", "B"}
        assert {Path(clip["audio"]).name.split("_")[-2] for clip in item["clips"]} == {
            "serena",
            "ryan",
        }
        for clip in item["clips"]:
            audio_path = audio_root / Path(clip["audio"]).name
            with wave.open(str(audio_path), "rb") as wav:
                assert wav.getnchannels() == 1
                assert wav.getsampwidth() == 2
                assert wav.getframerate() == 24000
                assert wav.getnframes() > 0


def test_longform_integrity_audit_matches_page_key_csv_and_all_wavs() -> None:
    result = audit()
    assert result["summary"] == {
        "phrases": 16,
        "primary_blind_clips": 32,
        "benchmark_wavs": 38,
        "A_serena": 8,
        "A_ryan": 8,
        "repeat_pairs": 6,
        "repeat_pairs_byte_identical": 6,
        "asr_rejected_rows": 4,
    }
    assert len(result["files"]) == 38
    assert all(len(item["sha256"]) == 64 for item in result["files"])


def test_low_level_player_cancels_queued_pcm_and_validates_stream() -> None:
    page = (EXPERIMENT / "ui/qwen_stream_player.html").read_text()
    assert "function stopPlayback()" in page
    assert "source.stop()" in page
    assert "streamReader.cancel()" in page
    assert "Очередь PCM очищена" in page
    assert "event.frames * event.channels * 2" in page
    assert "MAX_QUEUED_SECONDS" in page
    assert "Поток закрыт без события done" in page


def test_ryan_longform_tail_diagnostic_tracks_incremental_generator_evidence() -> None:
    benchmark = json.loads(
        (EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json").read_text()
    )
    followup = json.loads(
        (EXPERIMENT / "reports/qwen06b-longform-diagnostics-followup-2026-12-05.json").read_text()
    )
    rows = {row["speaker"]: row for row in benchmark["rows"] if row["phrase_id"] == "understanding"}
    assert rows["serena"]["chunk_count"] == 24
    assert rows["ryan"]["chunk_count"] == 71
    assert rows["serena"]["audio_seconds"] == 5.6
    assert rows["ryan"]["audio_seconds"] == 16.96
    generator = followup["streaming_generator_followup"]
    assert generator["inspected_runtime"]["version"] == "0.6.9"
    assert any("only NEW codes" in item for item in generator["source_semantics"])
    assert "without listening" in generator["human_assessment"]
