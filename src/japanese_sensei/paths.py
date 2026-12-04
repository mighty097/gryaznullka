"""Stable application data-directory selection."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _contains_existing_data(data_dir: Path) -> bool:
    """Keep an existing project-local installation in place; never split its profile."""
    known_files = (
        data_dir / "learner.sqlite",
        data_dir / "content.sqlite",
        data_dir / "dictionaries" / "jmdict.sqlite",
    )
    if any(path.is_file() for path in known_files):
        return True
    backup_dir = data_dir / "backups"
    return backup_dir.is_dir() and any(
        path.is_file() and path.suffix in {".sqlite", ".sqlite3"} for path in backup_dir.iterdir()
    )


def default_data_dir(
    project_root: Path | None = None,
    *,
    platform: str | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve stable storage, retaining legacy project data on macOS.

    ``SENSEI_HOME`` always wins. New macOS installations use Application Support.
    Existing project-local databases/dictionaries/backups stay in place until the
    owner explicitly migrates them. Other platforms keep the project ``data`` dir.
    """
    root = (project_root or Path(__file__).resolve().parents[2]).expanduser().resolve()
    configured = os.environ.get("SENSEI_HOME")
    if configured:
        configured_path = Path(configured).expanduser()
        if not configured_path.is_absolute():
            configured_path = root / configured_path
        return configured_path.resolve()

    project_data = root / "data"
    current_platform = sys.platform if platform is None else platform
    if current_platform == "darwin":
        if _contains_existing_data(project_data):
            return project_data
        user_home = (home or Path.home()).expanduser().resolve()
        return user_home / "Library" / "Application Support" / "Japanese Sensei"
    return project_data
