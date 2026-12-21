"""Tests for read-only experiment discovery."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from runforge.execution.discovery import DiscoveryError, discover_experiments
from runforge.infrastructure.json_store import save_json_object
from runforge.schemas.experiment import ExperimentCommand, ExperimentConfiguration, ExperimentStatus
from runforge.schemas.source import GitSource


def _experiment(path: Path, *, state: str = "created", attempt: int = 0) -> None:
    path.mkdir(parents=True)
    configuration = ExperimentConfiguration(
        experiment_id=path.name,
        name=path.name,
        command=ExperimentCommand.argv(("python", "train.py")),
        environment={},
        source=GitSource(
            repository=path.parent.resolve(),
            commit="a" * 40,
            branch="main",
        ),
        created_at="2026-01-01T00:00:00+00:00",
    )
    status = ExperimentStatus(
        state=state,
        attempt=attempt,
        updated_at="2026-01-01T00:00:00+00:00",
    )
    save_json_object(path / "config.json", configuration.to_dict())
    save_json_object(path / "status.json", status.to_dict())


def test_discovery_returns_valid_experiments_in_resolved_path_order(tmp_path):
    root = tmp_path / "reports"
    second = root / "z-branch" / "second"
    first = root / "a-branch" / "first"
    _experiment(second, state="completed", attempt=1)
    _experiment(first)

    result = discover_experiments(root)

    assert result.root == root.resolve()
    assert [experiment.path for experiment in result.experiments] == [first.resolve(), second.resolve()]
    assert [experiment.status.state for experiment in result.experiments] == ["created", "completed"]
    assert result.diagnostics == ()


def test_discovery_ignores_in_flight_planning_staging_directories(tmp_path):
    root = tmp_path / "reports"
    published = root / "main" / "01234567_baseline_0000"
    # Planning writes config.json and status.json into this shape before renaming it
    # into place, so a discovered staging tree could be claimed and executed.
    staging = root / "main" / ".89abcdef_baseline_0001.tmp-deadbeefcafe"
    _experiment(published)
    _experiment(staging)

    result = discover_experiments(root)

    assert [experiment.path for experiment in result.experiments] == [published.resolve()]
    assert result.diagnostics == ()


def test_discovery_scans_a_report_root_that_is_itself_dot_prefixed(tmp_path):
    root = tmp_path / ".experiments"
    experiment = root / "main" / "01234567_baseline_0000"
    _experiment(experiment)

    result = discover_experiments(root)

    assert [record.path for record in result.experiments] == [experiment.resolve()]


def test_discovery_includes_the_root_when_it_is_an_experiment(tmp_path):
    experiment = tmp_path / "experiment"
    _experiment(experiment)

    result = discover_experiments(experiment)

    assert [record.path for record in result.experiments] == [experiment.resolve()]


def test_discovery_reports_invalid_candidates_and_keeps_valid_ones(tmp_path):
    root = tmp_path / "reports"
    valid = root / "valid"
    missing_status = root / "missing-status"
    invalid_configuration = root / "invalid-configuration"
    _experiment(valid)
    _experiment(missing_status)
    (missing_status / "status.json").unlink()
    invalid_configuration.mkdir()
    (invalid_configuration / "config.json").write_text("{broken\n", encoding="utf-8")
    (invalid_configuration / "status.json").write_text("{}\n", encoding="utf-8")
    (invalid_configuration / "cmd.sh").write_text("# generated command\n")

    result = discover_experiments(root)

    assert [experiment.path for experiment in result.experiments] == [valid.resolve()]
    assert [diagnostic.path for diagnostic in result.diagnostics] == [
        invalid_configuration.resolve(),
        missing_status.resolve(),
    ]
    assert "Could not read JSON object" in result.diagnostics[0].message
    assert result.diagnostics[1].message == "missing status.json"


def test_discovery_does_not_follow_directory_symlinks(tmp_path):
    root = tmp_path / "reports"
    root.mkdir()
    outside = tmp_path / "outside" / "experiment"
    _experiment(outside)
    (root / "linked").symlink_to(outside.parent, target_is_directory=True)

    result = discover_experiments(root)

    assert result.experiments == ()
    assert result.diagnostics == ()


def test_discovery_does_not_modify_experiment_metadata(tmp_path):
    experiment = tmp_path / "experiment"
    _experiment(experiment)
    before = {name: (experiment / name).read_bytes() for name in ("config.json", "status.json")}

    discover_experiments(tmp_path)

    assert {name: (experiment / name).read_bytes() for name in ("config.json", "status.json")} == before


@pytest.mark.parametrize(
    "root_kind, message",
    [
        ("missing", "Discovery root does not exist: {root}"),
        ("below a file", "Discovery root does not exist: {root}"),
        ("file", "Discovery root is not a directory: {root}"),
        ("symlink loop", "Discovery root cannot be resolved: {root}: "),
    ],
)
def test_discovery_rejects_an_invalid_root(tmp_path, root_kind, message):
    root = tmp_path / root_kind
    if root_kind == "file":
        root.write_text("not a directory\n", encoding="utf-8")
    elif root_kind == "below a file":
        (tmp_path / "file").write_text("not a directory\n", encoding="utf-8")
        root = tmp_path / "file" / "child"
    elif root_kind == "symlink loop":
        root.symlink_to(root)

    with pytest.raises(DiscoveryError) as raised:
        discover_experiments(root)
    assert str(raised.value).startswith(message.format(root=root))


@pytest.mark.skipif(os.geteuid() == 0, reason="root can search any directory")
def test_discovery_reports_a_root_below_an_unsearchable_directory_as_inaccessible(tmp_path):
    blocked = tmp_path / "blocked"
    root = blocked / "experiment"
    root.mkdir(parents=True)
    blocked.chmod(0)
    try:
        with pytest.raises(DiscoveryError) as raised:
            discover_experiments(root)
    finally:
        blocked.chmod(0o755)
    assert str(raised.value).startswith(f"Discovery root cannot be accessed: {root}: [Errno 13] Permission denied")


@pytest.mark.parametrize("payload", ["inputs", "artifacts", "source"])
def test_discovery_prunes_experiment_payloads(tmp_path, payload):
    experiment = tmp_path / "reports" / "experiment"
    _experiment(experiment)
    _experiment(experiment / payload / "nested-plan")
    (experiment / payload / "config.json").write_text("{}\n", encoding="utf-8")

    result = discover_experiments(tmp_path / "reports")

    assert [item.path for item in result.experiments] == [experiment.resolve()]
    assert result.diagnostics == ()


def test_discovery_ordinary_config_does_not_hide_descendant_plans(tmp_path):
    (tmp_path / "config.json").write_text("{}\n", encoding="utf-8")
    _experiment(tmp_path / "reports" / "experiment")

    result = discover_experiments(tmp_path)

    assert [item.path for item in result.experiments] == [(tmp_path / "reports" / "experiment").resolve()]
    assert result.diagnostics == ()


@pytest.mark.parametrize("filename", ["config.json", "status.json"])
def test_discovery_reports_malformed_standalone_metadata_without_hiding_descendants(tmp_path, filename):
    damaged = tmp_path / "damaged"
    damaged.mkdir()
    metadata = damaged / filename
    metadata.write_text("{broken\n")
    _experiment(damaged / "artifacts" / "nested-plan")

    result = discover_experiments(tmp_path)

    assert [item.path for item in result.experiments] == [(damaged / "artifacts" / "nested-plan").resolve()]
    assert [item.path for item in result.diagnostics] == [metadata.resolve()]
    assert metadata.read_text() == "{broken\n"


@pytest.mark.parametrize("signal", ["command", "kind"])
def test_discovery_still_prunes_a_damaged_experiment_with_independent_evidence(tmp_path, signal):
    damaged = tmp_path / "damaged"
    _experiment(damaged)
    (damaged / "config.json").write_text("{broken\n")
    if signal == "command":
        (damaged / "status.json").unlink()
        (damaged / "cmd.sh").write_text("# generated command\n")
    _experiment(damaged / "artifacts" / "nested-plan")

    result = discover_experiments(tmp_path)

    assert result.experiments == ()
    assert [item.path for item in result.diagnostics] == [damaged.resolve()]
