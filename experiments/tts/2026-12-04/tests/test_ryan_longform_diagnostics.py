from __future__ import annotations

import json
import math
import wave
from array import array
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]


def test_ryan_tail_token_count_and_eos_budget_are_reproducible() -> None:
    benchmark = json.loads(
        (EXPERIMENT / "reports/qwen06b-longform-serena-ryan-2026-12-05.json").read_text(
            encoding="utf-8"
        )
    )
    diagnostics = json.loads(
        (EXPERIMENT / "reports/qwen06b-longform-diagnostics-followup-2026-12-05.json").read_text(
            encoding="utf-8"
        )
    )
    rows = {
        row["speaker"]: row
        for row in benchmark["rows"]
        if row["phrase_id"] == "understanding" and row["repeat_index"] == 1
    }
    settings = benchmark["settings"]
    assert settings["max_tokens"] == 512
    assert settings["streaming_interval"] == 0.25
    chunk_size = int(settings["streaming_interval"] * 12.5)
    assert chunk_size == 3

    expected = {"serena": (134400, 70, 24), "ryan": (407040, 212, 71)}
    audio_root = EXPERIMENT / "audio/qwen06b-longform-serena-ryan"
    for speaker, (expected_frames, expected_tokens, expected_chunks) in expected.items():
        row = rows[speaker]
        audio_path = audio_root / Path(row["wav"]).name
        with wave.open(str(audio_path), "rb") as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getframerate() == 24000
            frames = wav.getnframes()
        assert frames == expected_frames
        assert frames % 1920 == 0
        token_count = frames // 1920
        assert token_count == expected_tokens
        assert math.ceil(token_count / chunk_size) == expected_chunks
        assert row["chunk_count"] == expected_chunks
        assert token_count < settings["max_tokens"]

    assessment = diagnostics["streaming_generator_followup"]["eos_and_token_budget_assessment"]
    assert assessment["benchmark_max_tokens"] == settings["max_tokens"]
    assert assessment["pcm_frames_per_codec_token"] == 1920
    assert assessment["termination"].startswith(
        "The inspected mlx-audio 0.6.9 generation loop exits on codec EOS"
    )


def test_ryan_active_tail_boundary_is_reproducible_from_pcm() -> None:
    audio_path = EXPERIMENT / "audio/qwen06b-longform-serena-ryan/understanding_ryan_r1.wav"
    with wave.open(str(audio_path), "rb") as wav:
        sample_rate = wav.getframerate()
        samples = array("h")
        samples.frombytes(wav.readframes(wav.getnframes()))

    window = sample_rate // 20  # 50 ms
    rms = [
        math.sqrt(sum(value * value for value in samples[start : start + window]) / window) / 32768
        for start in range(0, len(samples), window)
    ]
    active = [index for index, value in enumerate(rms) if value >= 0.001]
    assert active
    assert (active[-1] + 1) * 0.05 == 16.5
    assert rms[active[-1] + 1] < 0.001
    assert len(samples) / sample_rate == 16.96
