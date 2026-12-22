"""Tests for child-process behavior during execution."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from runforge import ExperimentCommand, PlanRequest, plan_experiment, run_experiment


SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src"

# Saves a checkpoint a moment after being interrupted, noting whether the claim still exists.
CHECKPOINTING_COMMAND = """
import os, pathlib, signal, sys, time
artifacts = pathlib.Path(os.environ["RUNFORGE_ARTIFACT_DIR"])

def save(*_):
    time.sleep(1)
    (artifacts / "checkpoint").write_text(str((artifacts.parent / "claim").is_dir()))
    sys.exit(0)

signal.signal(signal.SIGINT, save)
(artifacts / "ready").touch()
time.sleep(60)
"""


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


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals are required")
@pytest.mark.parametrize("stream_arguments", [(), ("--stream-output",)])
def test_interrupt_keeps_the_claim_until_the_command_has_saved_and_exited(tmp_path, stream_arguments):
    experiment = _plan(tmp_path, {"train.py": CHECKPOINTING_COMMAND}, "train.py")
    worker = subprocess.Popen(
        [sys.executable, "-m", "runforge", "run", str(experiment), *stream_arguments],
        env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while not (experiment / "artifacts" / "ready").exists():
            assert time.monotonic() < deadline, "command did not start"
            time.sleep(0.05)
        os.killpg(worker.pid, signal.SIGINT)
        worker.wait(timeout=30)
    finally:
        if worker.poll() is None:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()

    assert (experiment / "artifacts" / "checkpoint").read_text() == "True"
    assert not (experiment / "claim").exists()
