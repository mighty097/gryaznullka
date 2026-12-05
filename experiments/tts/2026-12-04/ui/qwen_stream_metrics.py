"""Small, dependency-free helpers for preserving Qwen stream metadata."""

from __future__ import annotations

import traceback


def codec_token_counts(parts: list[object]) -> list[int] | None:
    """Return exact per-part GenerationResult token counts when all are available."""
    counts: list[int] = []
    for part in parts:
        value = getattr(part, "token_count", None)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        counts.append(value)
    return counts


def exception_traceback(exc: BaseException) -> str:
    """Format the original worker exception for its private stderr log."""
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


def write_exception_traceback(exc: BaseException, stream: object) -> bool:
    """Best-effort traceback logging; diagnostics must not break the JSONL worker."""
    try:
        stream.write(exception_traceback(exc))  # type: ignore[attr-defined]
        stream.flush()  # type: ignore[attr-defined]
    except Exception:
        return False
    return True


def public_exception_message(exc: BaseException) -> str:
    """Return a browser-safe error without exception text that may contain local paths."""
    return f"{type(exc).__name__}: ошибка генерации; текст исключения скрыт"
