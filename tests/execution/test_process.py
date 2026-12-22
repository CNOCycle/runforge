"""Tests for child-process behavior during execution."""

from __future__ import annotations

import sys
from pathlib import Path

from runforge import ExperimentCommand, PlanRequest, plan_experiment, run_experiment


def _plan(tmp_path: Path, files: dict[str, str], *arguments: str) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    for name, content in files.items():
        (source / name).write_text(content, encoding="utf-8")
    return plan_experiment(
        PlanRequest(
            name="process",
            command=ExperimentCommand(mode="argv", arguments=(sys.executable, *arguments)),
            source_path=source,
            output_root=tmp_path / "reports",
            directory_source_mode="verified-directory",
        )
    )


def test_verified_directory_with_a_local_import_can_run_again(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    experiment = _plan(tmp_path, {"helper.py": "X = 1\n", "main.py": "import helper\n"}, "main.py")
    assert run_experiment(experiment) == 0

    assert not list((tmp_path / "source").rglob("*.pyc"))
