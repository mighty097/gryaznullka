from __future__ import annotations

from tools import benchmark_qwen06b_longform as benchmark


def test_longform_corpus_stays_within_clip_budget() -> None:
    assert len(benchmark.PHRASES) == 16
    assert sum(phrase["repeat"] * len(benchmark.SPEAKERS) for phrase in benchmark.PHRASES) == 38
    assert set(benchmark.SPEAKERS) == {"serena", "ryan"}


def test_longform_asr_normalization_ignores_japanese_punctuation() -> None:
    assert benchmark.normalize("今日は、いい天気ですね。") == benchmark.normalize(
        "今日はいい天気ですね"
    )


def test_longform_character_error_rate_handles_exact_and_partial_text() -> None:
    assert benchmark.character_error_rate("こんにちは", "こんにちは") == 0
    assert benchmark.character_error_rate("こんにちは", "こんばんは") > 0


def test_longform_orthographic_variants_are_explicit() -> None:
    expected = benchmark.normalize("明日は雨が降るでしょうか。傘を持って行ったほうがいいですか。")
    assert expected in {
        benchmark.normalize(value) for value in benchmark.ASR_ORTHOGRAPHIC_VARIANTS["weather"]
    }
