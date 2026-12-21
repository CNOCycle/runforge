"""Tests for the RunForge command-line interface."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from runforge.cli import main
from runforge.cli.output import print_worker_progress, print_worker_summary
from runforge.execution.worker import WorkerProgressEvent, WorkerResult
from runforge.infrastructure.json_store import load_json_object, save_json_object
from runforge.planning.planner import PlanRequest, plan_experiment
from runforge.schemas.experiment import ExperimentCommand, ExperimentConfiguration, ExperimentStatus
from tests.support import create_git_repository, git, planned_path


CLI_ERROR_EXIT = 2
MATRIX_PLAN_COUNT = 4
CURRENT_HEAD_MATRIX_PLAN_COUNT = 2


def _repository(tmp_path: Path) -> Path:
    return create_git_repository(tmp_path / "repository", {"train.py": "print('planned command ran')\n"})


def test_cli_plans_and_runs_one_explicit_experiment(tmp_path, capsys):
    repository = _repository(tmp_path)
    environment_file = tmp_path / "environment.env"
    environment_file.write_text("RUN_MODE=ablation\n", encoding="utf-8")

    assert (
        main(
            [
                "plan",
                "--name",
                "cli",
                "--out-dir",
                str(tmp_path / "reports"),
                "--source-path",
                str(repository),
                "--env-file",
                str(environment_file),
                "--",
                sys.executable,
                "train.py",
            ]
        )
        == 0
    )
    experiment = planned_path(capsys.readouterr().out)

    assert experiment.is_dir()
    assert main(["run", "--stream-output", str(experiment)]) == 0
    output = capsys.readouterr().out
    assert re.search(
        rf"^\[\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}:\d{{2}}:\d{{2}}\.\d{{3}}Z\] Preparing experiment \[1/1\]: "
        rf"{re.escape(str(experiment))}$",
        output,
        re.MULTILINE,
    )
    assert f"Executing command [1/1]: {shlex.quote(sys.executable)} train.py" in output
    assert "  output mode: streaming and logging" in output
    assert "planned command ran" in output
    assert re.search(
        rf"^\[\d{{4}}-\d{{2}}-\d{{2}}T[^]]+Z\] Experiment completed with exit code 0 \[1/1\]: "
        rf"{re.escape(str(experiment))}$",
        output,
        re.MULTILINE,
    )


def test_cli_rejects_missing_command(capsys):
    assert main(["plan"]) == CLI_ERROR_EXIT
    assert "No command provided" in capsys.readouterr().err


def test_cli_formats_untracked_warnings_without_python_source_lines(tmp_path, capsys):
    repository = _repository(tmp_path)
    (repository / "b").write_text("untracked\n", encoding="utf-8")

    assert (
        main(
            [
                "plan",
                "--out-dir",
                str(tmp_path / "reports"),
                "--source-path",
                str(repository),
                "--",
                sys.executable,
                "train.py",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()

    assert captured.err.splitlines() == [
        "warning: Planned Git source has untracked files that are not included in git.patch:",
        "  b",
    ]
    assert "return plan_experiment(" not in captured.err


def test_cli_plans_an_explicit_pinned_git_source(tmp_path, capsys):
    repository = _repository(tmp_path)
    pinned_commit = git(repository, "rev-parse", "HEAD")
    train = repository / "train.py"
    train.write_text("print('advanced checkout')\n", encoding="utf-8")
    git(repository, "add", "train.py")
    git(repository, "commit", "-m", "advance checkout")

    assert (
        main(
            [
                "plan",
                "--source-mode",
                "pinned-git",
                "--commit",
                pinned_commit,
                "--source-path",
                str(repository),
                "--out-dir",
                str(tmp_path / "reports"),
                "--",
                sys.executable,
                "train.py",
            ]
        )
        == 0
    )
    experiment = planned_path(capsys.readouterr().out)
    configuration = ExperimentConfiguration.from_dict(load_json_object(experiment / "config.json"))

    assert configuration.source.commit == pinned_commit
    assert configuration.source.branch == "pinned"


def test_cli_creates_a_pinned_cartesian_matrix(tmp_path, capsys):
    repository = _repository(tmp_path)
    matrix_file = tmp_path / "matrix.json"
    save_json_object(
        matrix_file,
        {"SEED": [1, 2], "LR": [0.1, 0.01]},
    )

    assert (
        main(
            [
                "plan",
                "--matrix",
                str(matrix_file),
                "--source-mode",
                "pinned-git",
                "--commit",
                "HEAD",
                "--source-path",
                str(repository),
                "--out-dir",
                str(tmp_path / "reports"),
                "--",
                sys.executable,
                "train.py",
                "--lr={LR}",
                "--seed={SEED}",
            ]
        )
        == 0
    )
    full_output = capsys.readouterr().out
    assert "RunForge plan effective arguments:" in full_output
    assert f"  matrix file: {matrix_file}" in full_output
    assert "  matrix combinations: 4" in full_output
    assert "  source mode: pinned-git" in full_output
    assert "  commit/ref: HEAD" in full_output
    output = full_output.splitlines()
    summary_index = output.index(f"Experiment plans created ({MATRIX_PLAN_COUNT}):")
    experiments = tuple(Path(line.strip()) for line in output[summary_index + 1 :])
    assert len(experiments) == MATRIX_PLAN_COUNT
    configurations = [
        ExperimentConfiguration.from_dict(load_json_object(experiment / "config.json")) for experiment in experiments
    ]
    assert [configuration.parameters for configuration in configurations] == [
        {"LR": 0.1, "SEED": 1},
        {"LR": 0.1, "SEED": 2},
        {"LR": 0.01, "SEED": 1},
        {"LR": 0.01, "SEED": 2},
    ]
    assert all(experiment.is_dir() for experiment in experiments)


def test_cli_creates_a_current_head_cartesian_matrix(tmp_path, capsys):
    repository = _repository(tmp_path)
    matrix_file = tmp_path / "matrix.json"
    save_json_object(matrix_file, {"SEED": [1, 2]})
    pinned_commit = git(repository, "rev-parse", "HEAD")

    assert (
        main(
            [
                "plan",
                "--matrix",
                str(matrix_file),
                "--source-path",
                str(repository),
                "--out-dir",
                str(tmp_path / "reports"),
                "--",
                sys.executable,
                "train.py",
                "--seed={SEED}",
            ]
        )
        == 0
    )
    full_output = capsys.readouterr().out
    assert "  source mode: current-head" in full_output
    assert "  commit/ref: not set" in full_output
    output = full_output.splitlines()
    summary_index = output.index(f"Experiment plans created ({CURRENT_HEAD_MATRIX_PLAN_COUNT}):")
    experiments = tuple(Path(line.strip()) for line in output[summary_index + 1 :])
    assert len(experiments) == CURRENT_HEAD_MATRIX_PLAN_COUNT
    configurations = [
        ExperimentConfiguration.from_dict(load_json_object(experiment / "config.json")) for experiment in experiments
    ]
    assert {configuration.source.commit for configuration in configurations} == {pinned_commit}


def test_cli_launches_a_new_experiment_immediately(tmp_path, capsys):
    repository = _repository(tmp_path)

    assert (
        main(
            [
                "launch",
                "--stream-output",
                "--name",
                "immediate",
                "--out-dir",
                str(tmp_path / "reports"),
                "--source-path",
                str(repository),
                "--",
                sys.executable,
                "train.py",
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    experiment = planned_path(output)
    assert "RunForge launch effective arguments:" in output
    assert "  stream output: enabled" in output
    assert re.search(
        rf"^\[\d{{4}}-\d{{2}}-\d{{2}}T[^]]+Z\] Preparing experiment \[1/1\]: "
        rf"{re.escape(str(experiment))}$",
        output,
        re.MULTILINE,
    )
    assert f"Executing command [1/1]: {shlex.quote(sys.executable)} train.py" in output
    assert "planned command ran" in output
    assert re.search(
        rf"^\[\d{{4}}-\d{{2}}-\d{{2}}T[^]]+Z\] Experiment completed with exit code 0 \[1/1\]: "
        rf"{re.escape(str(experiment))}$",
        output,
        re.MULTILINE,
    )
    status = ExperimentStatus.from_dict(load_json_object(experiment / "status.json"))

    assert status.state == "completed"
    assert (experiment / "stdout.log").read_text(encoding="utf-8") == "planned command ran\n"


def test_cli_renders_worker_warning_events_to_stderr(tmp_path, capsys):
    repository = create_git_repository(tmp_path / "repository-warning", {"train.py": "print('done')\n"})
    experiment = plan_experiment(
        PlanRequest(
            name="warning",
            command=ExperimentCommand.argv((sys.executable, "train.py")),
            source_path=repository,
            output_root=tmp_path / "reports",
        )
    )
    event = WorkerProgressEvent(
        phase="warning",
        experiment=experiment,
        stdout_log=experiment / "stdout.log",
        stderr_log=experiment / "stderr.log",
        stream_output=False,
        error="Could not release claim: metadata unavailable",
    )

    print_worker_progress(event)

    warning_output = capsys.readouterr().err
    assert re.search(
        rf"^\[\d{{4}}-\d{{2}}-\d{{2}}T[^]]+Z\] warning: "
        rf"Could not release claim: metadata unavailable: {re.escape(str(experiment))}$",
        warning_output,
        re.MULTILINE,
    )


def test_worker_cli_prints_effective_arguments_progress_and_summary(tmp_path, capsys):
    repository = create_git_repository(tmp_path / "repository", {"train.py": "print('worker output', flush=True)\n"})
    reports = tmp_path / "reports"
    plan_experiment(
        PlanRequest(
            name="worker-cli",
            command=ExperimentCommand.argv((sys.executable, "train.py")),
            source_path=repository,
            output_root=reports,
        )
    )

    assert main(["run", str(reports), "--max-tasks", "1"]) == 0

    output = capsys.readouterr().out
    assert "RunForge run effective arguments:" in output
    assert f"  paths: {reports.resolve()}" in output
    assert "  max tasks: 1" in output
    assert "  stream output: disabled" in output
    assert re.search(r"Preparing experiment \[1/1\]:", output)
    assert f"Executing command [1/1]: {shlex.quote(sys.executable)} train.py" in output
    assert "Experiment completed with exit code 0 [1/1]:" in output
    assert "Execution summary:" in output
    assert "  candidates: 1" in output
    assert "  selected: 1" in output
    assert "  completed: 1" in output
    assert "  failed: 0" in output
    assert "  skipped: 0" in output
    assert "    non-runnable: 0" in output
    assert "    claim contention: 0" in output
    assert "    stale after claim: 0" in output
    assert "  deferred: 0" in output
    assert "  invalid: 0" in output


@pytest.mark.parametrize(
    ("command", "ordered_lines"),
    [
        (
            "run",
            (
                "RunForge run effective arguments:",
                "  max tasks: unlimited",
                "warning: missing status.json",
                "Preparing experiment",
                "Execution summary:",
            ),
        ),
        (
            "discover",
            (
                "RunForge discover effective arguments:",
                "Experiments discovered under:",
                "name=valid",
                "invalid |",
                "Summary:",
            ),
        ),
    ],
)
def test_redirected_output_keeps_command_order(tmp_path, command, ordered_lines):
    repository = _repository(tmp_path)
    reports = tmp_path / "reports"
    for name in ("valid", "invalid"):
        experiment = plan_experiment(
            PlanRequest(
                name=name,
                command=ExperimentCommand.argv((sys.executable, "train.py")),
                source_path=repository,
                output_root=reports,
            )
        )
        if name == "invalid":
            (experiment / "status.json").unlink()

    environment = dict(os.environ)
    environment.pop("PYTHONUNBUFFERED", None)
    result = subprocess.run(
        [sys.executable, "-m", "runforge", command, str(reports)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=environment,
        text=True,
        check=False,
    )

    assert result.returncode == CLI_ERROR_EXIT
    positions = [result.stdout.index(line) for line in ordered_lines]
    assert positions == sorted(positions), result.stdout


def test_worker_summary_lists_held_experiments_under_skipped(tmp_path, capsys):
    result = WorkerResult(
        root=tmp_path,
        candidates=5,
        selected=0,
        completed=0,
        failed=0,
        not_runnable=1,
        claim_contended=0,
        stale_skipped=0,
        deferred=0,
        invalid=0,
        held=2,
    )

    print_worker_summary(result)

    output = capsys.readouterr().out
    assert "  skipped: 3" in output
    assert "    held: 2" in output
    assert "\n  held:" not in output


def _plan_worker_experiment(tmp_path: Path, reports: Path, name: str, script: str) -> Path:
    repository = create_git_repository(tmp_path / f"repository-{name}", {"train.py": script})
    return plan_experiment(
        PlanRequest(
            name=name,
            command=ExperimentCommand.argv((sys.executable, "train.py")),
            source_path=repository,
            output_root=reports,
        )
    )


def test_worker_cli_returns_one_when_a_selected_command_fails(tmp_path, capsys):
    reports = tmp_path / "reports"
    _plan_worker_experiment(tmp_path, reports, "failing", "raise SystemExit(7)\n")

    assert main(["run", str(reports)]) == 1

    output = capsys.readouterr().out
    assert re.search(r"^\[\d{4}-\d{2}-\d{2}T[^]]+Z\]   completed: 0$", output, re.MULTILINE)
    assert re.search(r"^\[\d{4}-\d{2}-\d{2}T[^]]+Z\]   failed: 1$", output, re.MULTILINE)
    assert "  invalid: 0" in output


def test_worker_cli_reports_invalid_metadata_ahead_of_a_failed_command(tmp_path, capsys):
    reports = tmp_path / "reports"
    _plan_worker_experiment(tmp_path, reports, "failing", "raise SystemExit(7)\n")
    broken = _plan_worker_experiment(tmp_path, reports, "broken", "print('never runs')\n")
    (broken / "config.json").write_text("{ not json\n", encoding="utf-8")

    # Invalid metadata outranks a failed command: 2 means the scan itself is untrustworthy,
    # so a caller testing for 1 must not conclude that every candidate was inspected.
    assert main(["run", str(reports)]) == CLI_ERROR_EXIT

    output = capsys.readouterr().out
    assert re.search(r"^\[\d{4}-\d{2}-\d{2}T[^]]+Z\]   failed: 1$", output, re.MULTILINE)
    assert "  invalid: 1" in output


def test_matrix_cli_reports_created_plans_when_the_mapping_cannot_be_saved(tmp_path, capsys, monkeypatch):
    repository = _repository(tmp_path)
    matrix_file = tmp_path / "matrix.json"
    save_json_object(matrix_file, {"SEED": [1, 2]})

    def fail_write(path, value):
        raise OSError("No space left on device")

    monkeypatch.setattr("runforge.planning.matrix_mapping.save_json_object", fail_write)

    # The plans are published and runnable, so the command must still succeed
    # and must still tell the user where they are.
    assert (
        main(
            [
                "plan",
                "--matrix",
                str(matrix_file),
                "--source-path",
                str(repository),
                "--out-dir",
                str(tmp_path / "reports"),
                "--",
                sys.executable,
                "train.py",
                "--seed={SEED}",
            ]
        )
        == 0
    )

    captured = capsys.readouterr()
    assert "warning: Could not record the matrix mapping" in captured.err
    assert f"Experiment plans created ({CURRENT_HEAD_MATRIX_PLAN_COUNT}):" in captured.out
    created = [line.strip() for line in captured.out.splitlines() if line.startswith("  /")]
    assert len(created) == CURRENT_HEAD_MATRIX_PLAN_COUNT
    assert all(Path(path).is_dir() for path in created)
