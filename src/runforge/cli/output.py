"""Human-readable CLI summaries, discovery listings, and progress messages."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from runforge.execution.discovery import DiscoveryResult
from runforge.execution.onstart import Interrupted
from runforge.execution.retry import RetryOutcome, RetryResult
from runforge.execution.staleness import describe_staleness
from runforge.execution.worker import WorkerProgressEvent, WorkerResult
from runforge.infrastructure.duration import format_duration
from runforge.infrastructure.git import GitOperationError, GitRepository
from runforge.planning.matrix_mapping import MatrixMapping, load_matrix_mapping
from runforge.planning.planner import PlanRequest
from runforge.schemas.directory_source import DirectorySnapshotSource, VerifiedDirectorySource
from runforge.schemas.experiment import ExperimentCommand, ExperimentConfiguration
from runforge.schemas.source import GitSource


_DISCOVERY_STATES = ("created", "init", "inprogress", "completed", "failed")


def print_matrix_mapping(mapping: MatrixMapping) -> None:
    """Print one row per matrix directory with one column per parameter."""
    headers = ("index", "dir_name", *mapping.parameters)
    rows = tuple(
        (
            f"{row.index:04d}",
            row.dir_name,
            *(matrix_value_text(row.parameters.get(name)) for name in mapping.parameters),
        )
        for row in mapping.rows
    )
    print("Matrix configuration mapping:")
    if not rows:
        print("  no matrix rows recorded")
        return
    # max() over a single list keeps an empty column set from degenerating.
    widths = [max([len(header), *(len(row[column]) for row in rows)]) for column, header in enumerate(headers)]
    print(" | ".join(header.ljust(widths[column]) for column, header in enumerate(headers)))
    print("-+-".join("-" * width for width in widths))
    for row in rows:
        print(" | ".join(value.ljust(widths[column]) for column, value in enumerate(row)))


def print_discovery(result: DiscoveryResult, *, stale_cutoff: datetime | None = None) -> None:
    """Print discovered experiments, diagnostics, and lifecycle totals.

    ``stale_cutoff`` is opt-in: when ``None`` (the default), output is
    byte-for-byte identical to a plain scan -- no claim file is even read.
    When given, an ``inprogress`` experiment whose ``started_at`` predates it
    gets one additional indented hint line, and the summary gains a trailing
    stale count.
    """
    print(f"Experiments discovered under: {result.root}")
    stale_count = 0
    if result.experiments:
        for experiment in result.experiments:
            print(
                f"{experiment.status.state} | attempt={experiment.status.attempt} "
                f"| name={experiment.configuration.name} | source={_source_identity_text(experiment.configuration)} "
                f"| held={str(experiment.held).lower()} | path={experiment.path}"
            )
            if stale_cutoff is None:
                continue
            hint = describe_staleness(experiment, stale_cutoff)
            if hint is not None:
                stale_count += 1
                print(
                    f"  stale: inprogress for {format_duration(hint.elapsed_seconds)}, "
                    f"started {hint.started_at} — {hint.verdict}"
                )
    else:
        print("No experiments found.")

    sys.stdout.flush()
    for diagnostic in result.diagnostics:
        print(f"invalid | path={diagnostic.path} | error={diagnostic.message}", file=sys.stderr, flush=True)

    counts = Counter(experiment.status.state for experiment in result.experiments)
    print("Summary:")
    for state in _DISCOVERY_STATES:
        print(f"  {state}: {counts[state]}")
    print(f"  invalid: {len(result.diagnostics)}")
    if stale_cutoff is not None:
        print(f"  stale: {stale_count}")


def _source_identity_text(configuration: ExperimentConfiguration) -> str:
    """Render one persisted source's identity for discovery listings."""
    source = configuration.source
    if isinstance(source, GitSource):
        return f"{source.branch}@{source.commit[:8]}"
    if isinstance(source, VerifiedDirectorySource):
        return f"verified@{source.tree_digest[:8]}"
    if isinstance(source, DirectorySnapshotSource):
        return f"snapshot@{source.tree_digest[:8]}"
    raise AssertionError(f"Unsupported discovery source type: {type(source).__name__}")


def print_planning_arguments(
    arguments: argparse.Namespace,
    request: PlanRequest,
    *,
    extra: tuple[tuple[str, str], ...] = (),
) -> None:
    """Print effective arguments for plan, launch, or matrix."""
    rows = [
        ("name", request.name),
        ("output root", _effective_output_root(request)),
        ("source path", path_text(request.source_path)),
        ("source mode", arguments.source_mode),
        ("commit/ref", request.source.commit if request.source is not None else "not set"),
        ("patch", _optional_path_text(request.source.patch if request.source is not None else None)),
        ("environment file", _optional_path_text(arguments.env_file)),
        ("environment keys", _keys_text(request.environment)),
        ("input tree", _optional_path_text(arguments.input_tree)),
        ("planned inputs", str(len(request.inputs))),
        ("command mode", request.command.mode),
        ("shell mode", boolean_text(request.command.mode == "shell")),
        ("command", command_text(request.command)),
    ]
    if hasattr(arguments, "stream_output"):
        rows.append(("stream output", boolean_text(arguments.stream_output)))
    rows.extend(extra)
    print_effective_arguments(arguments.command_name, rows)


def print_mapping_arguments(arguments: argparse.Namespace) -> None:
    """Print the effective artifact path for read-only mapping inspection."""
    print_effective_arguments("mapping", [("artifact", path_text(arguments.artifact))])


def print_matrix_mapping_file(path: Path) -> None:
    """Load and render one persisted matrix mapping artifact."""
    mapping = load_matrix_mapping(path)
    print(f"Matrix identity: {mapping.matrix_id}")
    print_matrix_mapping(mapping)


def print_onstart_warning() -> None:
    """Warn that onstart forces retries, which is only safe on one machine."""
    print(
        "warning: runforge onstart force-retries every experiment under PATH that is still inprogress.",
        file=sys.stderr,
    )
    print(
        "warning: Use it only on a single machine that has just started, while no other machine works on this "
        "report root. Preparing an experiment that is still running can race its old worker and child; RunForge "
        "cannot prove they stopped.",
        file=sys.stderr,
    )
    print(
        "warning: Your program must be resumable. RunForge restarts the recorded command and restores the previous "
        "artifacts to RUNFORGE_ARTIFACT_DIR, but does not resume the process.",
        file=sys.stderr,
    )


def print_onstart_plan(root: Path, found: Interrupted) -> None:
    """List what onstart is about to restart and what it leaves for inspection."""
    print(f"Interrupted experiments to restart under {root}: {len(found.restart)}")
    for path in found.restart:
        print(f"  {path}")
    print_onstart_left_unchanged(found)


def print_onstart_left_unchanged(found: Interrupted) -> None:
    """List experiments onstart does not touch, so they stay visible after the run."""
    for path in found.held:
        print(f"  held, left inprogress (remove its schedule.json, then run onstart again): {path}")
    for path in found.unstarted_claimed:
        print(f"  claimed but never started; needs inspection, left unchanged: {path}")


def print_worker_summary(result: WorkerResult, *, label: str = "Worker") -> None:
    """Print the counts from one finite shared-worker invocation."""
    _worker_print(f"{label} summary:")
    _worker_print(f"  candidates: {result.candidates}")
    _worker_print(f"  selected: {result.selected}")
    _worker_print(f"  completed: {result.completed}")
    _worker_print(f"  failed: {result.failed}")
    _worker_print(f"  skipped: {result.skipped}")
    _worker_print(f"    non-runnable: {result.not_runnable}")
    _worker_print(f"    claim contention: {result.claim_contended}")
    _worker_print(f"    stale after claim: {result.stale_skipped}")
    _worker_print(f"    held: {result.held}")
    _worker_print(f"  deferred: {result.deferred}")
    _worker_print(f"  invalid: {result.invalid}")


def print_retry_outcome(outcome: RetryOutcome) -> None:
    """Report preparation separately from command execution."""
    if outcome.forced:
        _worker_print(
            f"warning: Forced retry cannot prove that the previous worker has stopped: {outcome.experiment}",
            file=sys.stderr,
        )
    if outcome.outcome == "prepared":
        _worker_print(f"Prepared for run: {outcome.experiment}")
    elif outcome.outcome == "invalid":
        _worker_print(f"error: {outcome.message}: {outcome.experiment}", file=sys.stderr)
    else:
        _worker_print(f"Skipped ({outcome.outcome}): {outcome.experiment}: {outcome.message}")


def print_retry_summary(result: RetryResult) -> None:
    """Success counts preparations, never completed experiment commands."""
    _worker_print("Retry preparation summary:")
    _worker_print(f"  prepared: {result.prepared}")
    _worker_print(f"  skipped: {result.skipped}")
    for reason in ("non-runnable", "held", "claimed", "stale"):
        _worker_print(f"    {reason}: {sum(item.outcome == reason for item in result.outcomes)}")
    _worker_print(f"  invalid: {result.invalid}")
    _worker_print(f"  force overrides: {result.forced}")


def print_worker_progress(event: WorkerProgressEvent) -> None:
    """Print one worker lifecycle event without changing worker behavior."""
    task = f" [{event.task_index}/{event.task_total}]" if event.task_index is not None else ""
    if event.phase == "preparing":
        _worker_print(f"Preparing experiment{task}: {event.experiment}")
        return
    if event.phase == "executing":
        if event.environment_keys is not None:
            _worker_print(f"  environment keys: {', '.join(event.environment_keys) or 'none'}")
        if event.artifact_directory is not None:
            _worker_print(f"  artifact directory: {event.artifact_directory}")
        if event.attempt is not None:
            _worker_print(f"  attempt: {event.attempt}")
        command = command_text(event.command) if event.command is not None else "not available"
        _worker_print(f"Executing command{task}: {command}")
        if event.stream_output:
            _worker_print("  output mode: streaming and logging")
        else:
            _worker_print(f"  stdout log: {event.stdout_log}")
            _worker_print(f"  stderr log: {event.stderr_log}")
        return
    if event.phase == "completed":
        _worker_print(f"Experiment completed with exit code {event.exit_code}{task}: {event.experiment}")
        return
    if event.phase in {"warning", "recovery"}:
        # A multi-line recovery block already names its experiment path.
        location = "" if event.phase == "recovery" else f": {event.experiment}"
        _worker_print(f"warning: {event.error}{location}", file=sys.stderr)
        return
    if event.exit_code is not None:
        message = f"Experiment failed with exit code {event.exit_code}{task}: {event.experiment}"
    else:
        message = f"Experiment failed{task}: {event.experiment}: {event.error}"
    _worker_print(message, file=sys.stderr)


def matrix_value_text(value: object) -> str:
    """Render one matrix value so a string stays distinguishable from a number."""
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def command_text(command: ExperimentCommand) -> str:
    """Render a recorded command for human-readable console output."""
    if command.mode == "shell":
        return command.script or ""
    return shlex.join(command.arguments)


def path_text(path: Path) -> str:
    """Return an expanded absolute path for console summaries.

    A path that cannot be resolved, such as a symbolic link loop, is shown
    unresolved; the command's own validation reports the problem.
    """
    expanded = Path(path).expanduser()
    try:
        return str(expanded.resolve())
    except (OSError, RuntimeError):
        return str(expanded.absolute())


def boolean_text(value: bool) -> str:
    """Render a boolean option consistently in effective summaries."""
    return "enabled" if value else "disabled"


def print_effective_arguments(
    subcommand: str,
    rows: Sequence[tuple[str, str]],
) -> None:
    print(f"RunForge {subcommand} effective arguments:")
    for label, value in rows:
        print(f"  {label}: {value}")
    sys.stdout.flush()


def _worker_print(message: str, *, file: object | None = None) -> None:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    print(f"[{timestamp}] {message}", file=sys.stdout if file is None else file, flush=True)


def _effective_output_root(request: PlanRequest) -> str:
    if request.output_root is not None:
        return path_text(request.output_root)
    source_path = request.source.repository if request.source is not None else request.source_path
    try:
        return str(GitRepository.locate(source_path).root / "reports")
    except GitOperationError:
        return "not resolved (SOURCE_REPOSITORY/reports)"


def _optional_path_text(path: Path | None) -> str:
    return path_text(path) if path is not None else "not set"


def _keys_text(values: Mapping[str, object]) -> str:
    keys = sorted(values)
    return ", ".join(keys) if keys else "none"
