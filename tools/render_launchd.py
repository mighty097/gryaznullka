"""Render the user-independent launchd backup template for this installation."""

from __future__ import annotations

import argparse
import fcntl
import os
import plistlib
from pathlib import Path
from tempfile import mkstemp
from xml.sax.saxutils import escape

from japanese_sensei.paths import default_data_dir


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sensei-executable",
        type=Path,
        default=project_root / ".venv/bin/sensei",
        help="Path to the installed sensei executable.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=default_data_dir(project_root),
        help="Directory containing learner.sqlite and backups/.",
    )
    parser.add_argument(
        "--project-root", type=Path, default=project_root, help="Project working directory."
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=Path.home() / "Library/Logs",
        help="Directory for launchd stdout and stderr logs.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path.home() / "Library/LaunchAgents/com.japanese-sensei.backup.plist",
        help="Destination launch agent plist.",
    )
    args = parser.parse_args(argv)

    executable = args.sensei_executable.expanduser().resolve()
    if not executable.is_file() or not os.access(executable, os.X_OK):
        parser.error(f"sensei executable does not exist or is not executable: {executable}")
    configured_project_root = args.project_root.expanduser().resolve()
    if not configured_project_root.is_dir():
        parser.error(
            f"project root does not exist or is not a directory: {configured_project_root}"
        )
    values = {
        "@SENSEI_EXECUTABLE@": str(executable),
        "@LEARNER_DB@": str((args.data_dir / "learner.sqlite").expanduser().resolve()),
        "@BACKUP_DIR@": str((args.data_dir / "backups").expanduser().resolve()),
        "@PROJECT_ROOT@": str(configured_project_root),
        "@LOG_DIR@": str(args.log_dir.expanduser().resolve()),
    }
    template = (project_root / "launchd" / "com.japanese-sensei.backup.plist.in").read_text(
        encoding="utf-8"
    )
    for placeholder, value in values.items():
        template = template.replace(placeholder, escape(value))
    rendered = plistlib.loads(template.encode("utf-8"))
    output = args.output.expanduser().resolve()
    template_path = (project_root / "launchd" / "com.japanese-sensei.backup.plist.in").resolve()
    if output == template_path:
        parser.error("output must not overwrite the source LaunchAgent template")
    output.parent.mkdir(parents=True, exist_ok=True)
    log_dir = args.log_dir.expanduser().resolve()
    log_dir.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(output.parent, os.O_RDONLY)
    temporary: Path | None = None
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        for stale in output.parent.glob(f".{output.name}.sensei-tmp-*"):
            if stale.is_file():
                stale.unlink()
        descriptor, temporary_name = mkstemp(
            prefix=f".{output.name}.sensei-tmp-", dir=output.parent
        )
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as stream:
            plistlib.dump(rendered, stream, fmt=plistlib.FMT_XML, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        temporary = None
        try:
            os.fsync(directory_fd)
        except OSError as exc:
            raise OSError(
                f"LaunchAgent was published at {output}, but directory fsync failed: {exc}"
            ) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        fcntl.flock(directory_fd, fcntl.LOCK_UN)
        os.close(directory_fd)
    print(f"LaunchAgent written: {output}")
    print(f"Learner database: {values['@LEARNER_DB@']}")
    print("Load it with: launchctl bootstrap gui/$(id -u) " + str(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
