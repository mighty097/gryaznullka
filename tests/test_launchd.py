from __future__ import annotations

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest


def test_launchd_template_renders_with_installation_specific_paths(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    executable = tmp_path / "venv" / "bin" / "sensei"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    data_dir = tmp_path / "data"
    log_dir = tmp_path / "logs"
    output = tmp_path / "LaunchAgents" / "com.japanese-sensei.backup.plist"

    result = subprocess.run(
        [
            sys.executable,
            str(project_root / "tools/render_launchd.py"),
            "--sensei-executable",
            str(executable),
            "--data-dir",
            str(data_dir),
            "--project-root",
            str(project_root),
            "--log-dir",
            str(log_dir),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    with output.open("rb") as stream:
        agent = plistlib.load(stream)
    assert agent["ProgramArguments"][0] == str(executable)
    assert str(data_dir / "learner.sqlite") in agent["ProgramArguments"]
    assert str(data_dir / "backups") in agent["ProgramArguments"]
    assert agent["WorkingDirectory"] == str(project_root)
    rendered = output.read_text(encoding="utf-8")
    assert "@PROJECT_ROOT@" not in rendered
    template = (project_root / "launchd/com.japanese-sensei.backup.plist.in").read_text(
        encoding="utf-8"
    )
    assert "/Users/" not in template


def test_launchd_renderer_escapes_xml_metacharacters_in_paths(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    executable = tmp_path / "venv" / "bin" / "sensei"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    data_dir = tmp_path / "data&archive<2026>"
    log_dir = tmp_path / "logs&archive<daily>"
    output = tmp_path / "LaunchAgents" / "com.japanese-sensei.backup.plist"

    result = subprocess.run(
        [
            sys.executable,
            str(project_root / "tools/render_launchd.py"),
            "--sensei-executable",
            str(executable),
            "--data-dir",
            str(data_dir),
            "--project-root",
            str(project_root),
            "--log-dir",
            str(log_dir),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    with output.open("rb") as stream:
        agent = plistlib.load(stream)
    assert str(data_dir / "learner.sqlite") in agent["ProgramArguments"]
    assert str(data_dir / "backups") in agent["ProgramArguments"]
    assert agent["StandardOutPath"] == str(log_dir / "com.japanese-sensei.backup.log")
    assert agent["StandardErrorPath"] == str(log_dir / "com.japanese-sensei.backup.error.log")
    assert log_dir.is_dir()


def test_launchd_renderer_rejects_non_executable_regular_file(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    executable = tmp_path / "sensei"
    executable.write_text("not executable", encoding="utf-8")
    executable.chmod(0o644)
    output = tmp_path / "LaunchAgents" / "com.japanese-sensei.backup.plist"

    result = subprocess.run(
        [
            sys.executable,
            str(project_root / "tools/render_launchd.py"),
            "--sensei-executable",
            str(executable),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "not executable" in result.stderr
    assert not output.exists()


def test_launchd_renderer_rejects_missing_working_directory(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    executable = tmp_path / "sensei"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)

    result = subprocess.run(
        [
            sys.executable,
            str(project_root / "tools/render_launchd.py"),
            "--sensei-executable",
            str(executable),
            "--project-root",
            str(tmp_path / "missing-project"),
            "--output",
            str(tmp_path / "agent.plist"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "project root does not exist" in result.stderr
    assert not (tmp_path / "agent.plist").exists()


def test_launchd_renderer_refuses_to_overwrite_its_source_template(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    template = project_root / "launchd" / "com.japanese-sensei.backup.plist.in"
    before = template.read_bytes()
    executable = tmp_path / "sensei"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)

    result = subprocess.run(
        [
            sys.executable,
            str(project_root / "tools/render_launchd.py"),
            "--sensei-executable",
            str(executable),
            "--output",
            str(template),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "must not overwrite the source LaunchAgent template" in result.stderr
    assert template.read_bytes() == before


def test_launchd_renderer_preserves_existing_plist_when_atomic_replace_fails(tmp_path, monkeypatch):
    from tools import render_launchd

    project_root = Path(__file__).resolve().parents[1]
    executable = tmp_path / "venv" / "bin" / "sensei"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    output = tmp_path / "LaunchAgents" / "com.japanese-sensei.backup.plist"
    output.parent.mkdir()
    output.write_bytes(b"previous valid plist")

    def fail_replace(_source, _destination):
        raise OSError("injected atomic replace failure")

    monkeypatch.setattr(render_launchd.os, "replace", fail_replace)
    with pytest.raises(OSError, match="injected atomic replace failure"):
        render_launchd.main(
            [
                "--sensei-executable",
                str(executable),
                "--project-root",
                str(project_root),
                "--output",
                str(output),
            ]
        )

    assert output.read_bytes() == b"previous valid plist"
    assert not list(output.parent.glob(".*.sensei-tmp-*"))
