"""Fail a CI pytest session when any test is skipped."""

from __future__ import annotations

from typing import Any


def has_skips(reports: list[Any]) -> bool:
    """Return whether pytest recorded one or more skipped test reports."""
    return bool(reports)


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    """Turn an otherwise successful run into a failure if tests were skipped."""
    terminal_reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if terminal_reporter is None:
        return
    skipped = terminal_reporter.stats.get("skipped", [])
    if has_skips(skipped):
        session.exitstatus = 1
        terminal_reporter.write_sep(
            "=", f"CI forbids skipped tests; found {len(skipped)} skipped test(s)"
        )
