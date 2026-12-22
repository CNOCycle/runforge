# Workers, holds, and recovery

## Before starting again after a restart

After a Docker restart, host reboot, or killed job, inspect the previous work
before starting another runner. The report root holds durable experiments and,
while a Git or directory-snapshot command runs, its temporary workdir.
Verified-directory commands run in the original source directory. Keep reports
and any checkpoints on persistent storage if they must survive container
replacement.

run and launch automatically check existing inprogress or claimed
experiments found in their initial selection, before starting any new attempt.
Each claim is assessed from local evidence:

| Assessment | Meaning | Startup output |
| --- | --- | --- |
| active | The claim's HOSTNAME:PID runs on this host and started before the claim. | Nothing: a concurrent worker is normal. |
| stale | The process exited (including an unreaped zombie), its PID is gone, or the PID was reused by a process started after the claim. | Owner, any workdir present, and the forced-retry command to run after confirmation. |
| unknown | Another host, a custom RUNFORGE_CLAIM_OWNER, a missing or unreadable claim, or a running PID whose start time cannot be read. | Owner and any workdir present. A running PID gets a ps check instead of a retry command. |

Process start times come from Linux /proc; elsewhere a running PID is unknown.
The report does not clear claims, change status, retry work, or block unrelated
runnable experiments. Stale means the recorded worker process is gone; a child
it started may still run, so confirm both before recovery. These are
observations, not a guarantee about activity when execution acquires its claim.

Startup reuses the initial report scan. For each affected record it also reports
a `.workspace/` workdir left inside the experiment. Use the explicit checks below
for experiments outside the selected paths.

```bash
runforge discover "$REPORT_ROOT"
runforge discover "$REPORT_ROOT" --older-than 6h
```

The first scan includes recently interrupted work too. The second adds age
and local process hints to old inprogress records; it does not filter the list
or establish that they expired. An interruption can happen before a workdir
exists or after it is removed, so a missing `.workspace/` says nothing about
whether the old process stopped. A present one may also belong to a currently
running worker.

Use the state and ownership evidence to select the next action:

| Recorded situation | Action |
| --- | --- |
| created or init, without a claim | Execute with run. |
| inprogress, or any remaining claim | Identify the old owner and confirm both worker and child stopped before recovery. Leave live or uncertain work alone. |
| failed, without a claim | Retry normally when another attempt is wanted. |
| completed | Keep the result; run and retry skip it. |
| held | Release the scheduling hold before attempting execution or retry. Release does not clear a claim. |
| Invalid metadata | Read the diagnostic and preserve the record/history while investigating; force does not repair invalid metadata. |

Ordinary run continues unrelated runnable plans and skips inprogress or claimed
work. A successful exit can therefore leave interrupted experiments unfinished.
Inspect the summary and discover again after recovery.

When you press Ctrl+C, the worker waits for the command to exit before it
releases the claim, so the command can save its work. The experiment stays
inprogress. Press Ctrl+C again to kill the process RunForge started. Processes
started by a shell script or launcher may keep running, so check for them before
retrying. Press it again if two quick presses have no effect. With
`--stream-output`, the worker also waits while a launched program keeps its
output open.

### Identify the owner of an interrupted experiment

The experiment's claim records who held it and since when:

```bash
python3 -m json.tool "$EXPERIMENT/claim/owner.json"
```

Its owner is HOSTNAME:PID unless RUNFORGE_CLAIM_OWNER was set. Owner or PID
alone does not prove the process is gone: PIDs can be reused, and a child the
worker started may outlive it.

For Docker or a job scheduler, use its container/job history to establish that
the old execution stopped. A PID absent from the current container does not
establish that a process on another host or PID namespace stopped. For future
runs, RUNFORGE_CLAIM_OWNER can record a container execution or scheduler job ID
that you can trace externally.

### Restart confirmed interrupted experiments

Once both the former worker and child are confirmed stopped, name each affected
experiment explicitly:

```bash
runforge retry --force "$EXPERIMENT"
runforge retry --force "$EXPERIMENT_A" "$EXPERIMENT_B"
```

This recovers failed or inprogress experiments, clears any previous claim, and
archives their previous attempt, prepares artifacts, and publishes `init` without
starting the command. Forced root-wide
recovery is refused; runforge retry --force must receive experiment directories.
For an interrupted created/init record that still has a claim, forced retry is
not supported: it skips that state without clearing the claim. Preserve the
record and investigate that claim separately; do not label it failed just to
make retry accept it.

After checking the preparation summary, use run to execute the prepared work:

```bash
runforge run --stream-output "$EXPERIMENT_A" "$EXPERIMENT_B"
```

Run starts the recorded command as a new attempt. For Git and snapshot sources
it deletes any `.workspace/` left by an interrupted run and builds a fresh one;
the old workdir is never reused. Verified-directory sources execute in the
original directory. Copy anything needed out of a leftover workdir before run;
retry itself does not remove it or launch a process.

Ordinary retry moves saved outputs into attempt-NNNN and prepares empty
artifacts. To retain checkpoints at their usual paths, use
[retry --reuse-artifacts](#reuse-artifacts-for-application-checkpoint-recovery).
It combines with force after the same independent ownership check. The command
must already support checkpoint loading.

### Bulk recovery and cluster handoff

Save the affected experiment paths before clearing the failed node's claim
metadata. Verify through the cluster scheduler/host evidence that both its old
workers and children stopped. On the recovery machine, prepare the complete
selection in one command:

```bash
runforge retry --force --reuse-artifacts "$EXPERIMENT_A" "$EXPERIMENT_B" "$EXPERIMENT_C"
```

Retry never waits for a task to finish executing before preparing another. Each
success becomes runnable as soon as its preparation claim is released. Ordinary
retry prepares empty artifacts; omit reuse for a fresh start. Force still accepts
only experiment directories, including multiple leaves from a quoted pattern;
it rejects a report-root argument before modifying any task.

Inspect the summary and any errors before starting a worker. Exit 0 means
preparation or skips, not task completion; exit 2 means at least one error and
successful earlier preparations remain queued. On the destination node, with the
same report storage available, consume the chosen selection:

```bash
runforge run --stream-output "$EXPERIMENT_A" "$EXPERIMENT_B" "$EXPERIMENT_C"
```

The persisted runnable experiment records form the queue. Run needs no force or
reuse flag: preparation already made those decisions. The default worker
executes sequentially; multiple workers can consume the same selection through
claims. A running invocation may not revisit a task it already attempted or
contended, so start a new destination worker for recovery.

Requeueing does not reserve tasks for a node. Existing workers scanning the same
report root may consume them while retry is still preparing the batch. Stop or
otherwise control competing workers when exclusive destination placement is
required. This workflow does not add automatic owner selection, node affinity,
remote launch, or a cluster queue service.

Retry is preparation-only now. Update scripts that expected immediate execution
to check its result and invoke run explicitly, and move retry streaming options
to run. Retrying an already-prepared init experiment skips it without replacing
its artifacts or creating another archive, even when flags differ.

## Interruptible machines

An interruptible machine, such as a discounted rental node, can be stopped at
any time and started again later. `runforge onstart` is the entry point to run
each time such a machine starts, once the plans are published. It first prepares all eligible
experiments the interruption cut off, then executes prepared and other runnable
plans through the ordinary path-ordered queue:

```bash
runforge onstart --single-node "$REPORT_ROOT"
```

> **Warning: your program must be resumable.** RunForge restarts the recorded
> command as a new attempt and copies the previous attempt's artifacts back to
> `RUNFORGE_ARTIFACT_DIR`. It does not resume the process. A program that does
> not load its own checkpoint from that directory starts over, and everything
> since its last checkpoint is lost.

> **Warning: one machine only.** The restarts are forced, which is only safe
> when nothing else is running the interrupted experiments. Use a single
> `onstart` entry point per machine. On a cluster or any
> report root shared with other machines, use the checks in
> [Before starting again after a restart](#before-starting-again-after-a-restart)
> instead.

### What happens to an interrupted task

An experiment records its progress in its own files, so an interruption leaves
a trace that `onstart` can read.

1. **While it runs**, the experiment is `inprogress` and its `claim/` directory
   names the worker that owns it.
2. **When the machine is cut off**, the worker and your program are killed
   without a chance to update anything. After the restart the experiment still
   says `inprogress` and still has its claim, but no process is behind either.
   The status is stale. RunForge cannot tell from the files alone that the
   worker is gone, and `run` skips claimed work, so the experiment would stay
   stuck while the rest of the queue continues.
3. **`runforge onstart` resets it.** Because you confirmed with `--single-node`
   that the machine has just started, it treats every `inprogress` experiment
   as stale, unless the experiment is held: a scheduling hold takes precedence,
   so it is listed and left alone until its hold is removed. For each one it clears
   the claim, archives the interrupted attempt
   (status, logs, and artifacts) under `attempt-NNNN`, copies the archived
   artifacts back to `RUNFORGE_ARTIFACT_DIR`, and publishes init. All preparations
   finish before onstart begins ordinary execution of the report root, with the
   same recorded commands and configurations.
4. **Your program continues the task.** It finds its checkpoint in
   `RUNFORGE_ARTIFACT_DIR` and picks up from there. RunForge started the
   command again; carrying on from the checkpoint is the program's job.

Discovery shows the difference:

```text
inprogress | attempt=1 | name=ablation | ... | path=/workspace/reports/main/01234567_ablation_0000
completed  | attempt=2 | name=ablation | ... | path=/workspace/reports/main/01234567_ablation_0000
```

The first line is what `runforge discover` reports after the restart and
before `onstart`; the second is the same experiment after it. The interrupted
attempt stays available as `attempt-0001` inside the experiment directory.

The lock, exit codes, and what the command leaves alone are in the
[CLI reference](../reference/cli.md#onstart).

## Inspect published work

```bash
runforge discover "$REPORT_ROOT"
runforge discover "$REPORT_ROOT" --older-than 6h
runforge discover "$REPORT_ROOT" --started-before 2026-08-01T00:00:00Z
```

Discovery is read-only. It reports lifecycle, attempt, source, scheduling hold,
and path. Experiments are leaves: captured inputs, artifacts, source snapshots,
and retry archives beneath them are never discovered as additional experiments.
Hidden publication staging directories and directory symlinks are excluded.
A generic config.json alone does not hide plans below its directory. Damaged
RunForge metadata is reported as invalid; it is never executed.

Staleness flags are mutually exclusive hints based on start time, not automatic
recovery. Local host/PID evidence cannot establish liveness across machines or
PID namespaces. On Linux, a PID reused by a process started after the claim is
reported as dead. The hint does not change a claim or status.

## Select experiments with patterns

`discover`, `run`, `retry` and `schedule` accept quoted wildcard patterns wherever
they accept an experiment or report-root path. For example, to preview and then run
every baseline experiment at any depth under a report root:

```bash
runforge discover "$REPORT_ROOT/**/*baseline*"
runforge run "$REPORT_ROOT/**/*baseline*"
runforge retry "$REPORT_ROOT/**/*baseline*"
```

Check the discovery output to confirm the intended experiments before running or
changing anything. Patterns use `*`, `?`, `[...]`, and `**`, not regexes, and apply
to paths rather than recorded experiment names. `*` matches within one directory
level; `**` matches any number of levels, including none, so
`"$REPORT_ROOT/**/*baseline*"` also finds baseline plans in each branch directory.
To restrict the branch, name it: `"$REPORT_ROOT/main/*baseline*"`. Limits: a pattern
may contain at most one `**` (more is an error), and only directories match.
Matching follows the rules of `runforge discover`: it never enters hidden directories
or symbolic links, and it stops at an experiment, even a damaged one, so artifacts
inside are not scanned. The leading directories of a pattern that exist are used as
written, even when their names contain `[` or `*`, so
`"/data/reports [2026]/**/*baseline*"` stays inside that directory. After the first
wildcard, `*`, `?`, and `[` in a directory name are pattern syntax; there is no
escape character. A directory that cannot be read stops the command with an error
before it acts.

Quote the pattern. RunForge then expands it itself and ignores matching
non-directory files, such as matrix mapping JSON. An unquoted pattern is expanded by
the shell first, and a mapping file it passes as an explicit path makes the command
fail without changes; unquoted `**` also needs `shopt -s globstar` in Bash. If you
must leave a pattern unquoted, end it with `/`, such as
`$REPORT_ROOT/main/*baseline*/`, to limit shell matches to directories. Existing
literal paths take precedence even when their names contain wildcard characters. An
unmatched pattern reports an error and nothing runs or changes. `run` and `retry`
still require an experiment under every matched directory, so use patterns that
match experiments or report roots that contain them. Shells differ in how they handle
an unquoted pattern that has no matches.

`retry --force` accepts patterns and keeps its own rule that every path must be an
experiment directory, so a pattern that also matches a report root is refused as a
whole. Use it only after confirming that the old worker and child stopped. `run`
expands a pattern once when it starts; an experiment published later is found only
under a matched report root.

## Execute available work

```bash
runforge run "$REPORT_ROOT"
runforge run "$REPORT_ROOT" --max-tasks 2 --stream-output
```

Selection consumes a path-ordered queue. When that queue is exhausted, the same
process discovers again and consumes newly published eligible plans. No scan runs
while an experiment is executing. It exits when a refill has no unvisited
eligible work, or its successful-completion quota is reached. It does not poll,
wait for future publications after becoming idle, or run as a daemon.

Only report-root selections refill; a pattern counts as the directories it matched.
Explicit experiment leaves, including a new plan executed by launch, finish
without another discovery scan. Mixed
selections refill the report roots while retaining invocation-wide task counts.

Claims decide ownership across multiple processes. Each task is claimed
immediately before processing; status and scheduling metadata are reread under
that ownership. Claimed plans are skipped without consuming a completion slot.
Plans already attempted or contended during the invocation are not repeatedly
requeued. Failed experiments require explicit retry and are never automatically
reissued on refill.

--max-tasks bounds successful completions across all refills, not attempts.
Failures and contention do not consume the completion quota. A worker can
therefore attempt more than N experiments before completing N.

## Hold and release pending work

```bash
runforge schedule --hold "$EXPERIMENT"
runforge schedule --release "$EXPERIMENT"
```

To select multiple experiment directories, pass their paths together:

```bash
runforge schedule --hold "$EXPERIMENT1" "$EXPERIMENT2"
runforge schedule --release "$EXPERIMENT1" "$EXPERIMENT2"
```

Quoted wildcard patterns select paths here as well; see
[select experiments with patterns](#select-experiments-with-patterns). `schedule`
skips matched directories that contain no experiments, and exits 2 before changing
any hold if no experiments are found at all.

```bash
runforge discover "$REPORT_ROOT"
runforge schedule --hold "$REPORT_ROOT/**/*baseline*"
runforge schedule --release "$REPORT_ROOT/**/*baseline*"
```

Holds are separate scheduling metadata in schedule.json; execution status,
immutable configuration, attempts, logs, and artifacts remain unchanged. An
absent schedule file means not held. Invalid scheduling metadata prevents
selection and appears as invalid metadata. Priority controls are deferred.

A successful hold prevents future execution. Hold/release acquire the same claim
as execution, so an active claim is rejected. Release removes a scheduling hold;
it never removes an execution claim. Running tasks finish normally.

A plan held after queue creation is skipped at its execution boundary. A held
plan released while other tasks run can become eligible on the next refill.
An all-held or all-contended queue exits without a rescan busy loop.

The schedule command accepts multiple experiment/report-root paths or patterns. It
preflights discovery, deduplicates targets, and reports each successful edit.
Busy-target errors return 2; edits already successfully applied to other targets remain.

Hold/release can replace a malformed schedule.json under the same claim guard.
They still require valid config.json and status.json. Bulk edits continue on
valid experiments and report damaged metadata or busy targets with exit 2;
one bad record does not block every valid experiment. Ordinary discovery and
execution continue to reject malformed scheduling controls until repaired.

## One specified plan

```bash
runforge run "$EXPERIMENT"
```

run accepts experiment or report-root paths, unions overlapping selections, and treats each experiment as a leaf. Completed, held, failed, or already-claimed plans are reported as skips. Exit 0 does not assert that every target completed.

## Read outcomes

The batch summary counts unique discovered candidates, selected attempts,
successful completions, failures, non-runnable plans, claim contention,
stale-after-claim skips, held plans, quota-deferred candidates, and invalid
metadata. Held work is distinct from quota deferral. Counts reflect observed
selection state; reaching the quota does not force a final discovery pass.

Each worker progress line starts with its UTC time in milliseconds, such as
`[2026-12-21T09:30:00.123Z]`.

Batch exit codes are 0 for no selected failure (including only skips), 1 for a
selected failure, and 2 for invalid metadata or CLI/domain errors. Invalid
metadata takes precedence over command failure. Individual child codes are
stored in status.json. An execution failure does not discard durable results
from other experiments.

If a discovery root disappears or becomes unreadable during queue refill, the
worker warns, stops refilling, and prints its accumulated summary with exit 2.
Already completed work remains completed and is not reissued.

## Interrupted runs and explicit retry

A killed process can leave a `.workspace/` workdir, inprogress status, and a
claim behind. RunForge cannot resume the process or workdir, and does not infer abandonment
from age. First independently establish that the worker and child processes
have stopped, using the recorded host/owner and external process or job evidence.
RUNFORGE_CLAIM_OWNER can identify a scheduler job when host:PID is insufficient.

```bash
runforge retry "$EXPERIMENT"
runforge retry --force "$EXPERIMENT"
```

Retry archives previous status as status.snapshot.json and moves logs/artifacts
into attempt-NNNN before publishing init for another attempt. Archive errors abort without
silently losing history. Retry preparation errors count as invalid work (exit 2),
without executing a command. Run executes the same immutable configuration later;
checkpoints are application-specific, not automatically selected by RunForge.
A held experiment must be released before retrying.

Force is an operator-confirmed escape hatch for interrupted or claimed work;
it cannot prove that a former process stopped. Never force a live experiment.

Retry can select failed plans under multiple roots. Force is refused unless
every supplied path, after any pattern is expanded, is itself an experiment directory. Completed and
other ineligible states are skipped; failed attempts are retried once per
invocation, not repeatedly until they succeed.

A claimed failed experiment named explicitly is skipped with its recorded owner
and force-recovery guidance. The skip still returns 0; it does not prove another attempt
was prepared or executed. Confirm that the old worker and child stopped before using --force.

## Reuse artifacts for application checkpoint recovery

Use ordinary retry for fresh artifacts, or opt in to copying the immediately
preceding attempt's full artifact tree to the unchanged current artifact path:

```bash
runforge retry "$EXPERIMENT"
runforge retry --reuse-artifacts "$EXPERIMENT"
runforge retry --reuse-artifacts "$REPORT_ROOT"
```

The root form retries each eligible failed experiment using its own previous
artifacts. Only run the example that matches your intended retry, then use run
after checking preparation results. Reuse remains
subject to holds, claims, and eligible states. For a confirmed interrupted worker,
both flags are needed to override ownership and reuse its outputs:

```bash
# Only after confirming that the old worker AND child stopped:
runforge retry --force --reuse-artifacts "$EXPERIMENT"
```

The immutable recorded command and configuration are unchanged. The application
must already enable checkpoint loading from RUNFORGE_ARTIFACT_DIR (or its
recorded artifact-path argument). RunForge does not add resume flags, select a
checkpoint format, verify restored progress, or reuse the old workdir.
An empty artifact directory is valid to copy; it does not establish that a
checkpoint exists or that any progress was resumed.

Previous status, stdout/stderr logs, and original artifacts stay in attempt-NNNN.
The new attempt gets separate current logs and independent copied files: updating
them cannot modify the archive. Copying needs roughly one extra artifact tree's
worth of disk space; elapsed time depends on bytes, file count, and storage
throughput. No performance measurements are promised. The whole tree is copied,
including files unrelated to checkpoints. Regular files and directories are
supported; symbolic links and special files are rejected. Missing artifacts are
a preparation error. Ordinary retry prepares fresh artifacts.

Preparation checks and copies the tree in a hidden .attempt-NNNN.tmp-* directory
before moving old outputs. It publishes only a complete seed, then resets status
to init. Caught copy/status-reset errors roll back without starting a command or
incrementing the attempt; the batch reports invalid work with exit 2. If rollback
also fails, the error names the locations to preserve and inspect.

An abrupt termination can bypass rollback. A leftover staging directory for the
same attempt or an already-existing attempt archive blocks another retry with a
diagnostic. First confirm all prior workers and children stopped and preserve a
backup of the experiment and reported staging/archive paths. Inspect
status.snapshot.json, logs, and the original artifacts there before restoring a
consistent prior layout. The hidden .artifacts-seed is a working copy and may be
partial; preserve the original artifact tree as the recovery source. Do not
delete archives to bypass a collision or mark a partial seed runnable by editing
status. There is no automatic interrupted-preparation repair or guarantee of
power-loss atomicity.

## Temporary workdir

Git and directory-snapshot executions build their workdir at `.workspace/`
inside the experiment directory and remove it when the command exits, whether
it succeeded or failed. Git workdirs are deregistered from the source
repository rather than merely deleted. An execution that finds a leftover
`.workspace/` (from a killed worker, or deleted by hand without deregistering)
deletes it while holding the experiment's claim and builds a fresh one; a
symbolic link there is removed without following it. A Git worktree left
locked with `git worktree lock` is treated as a deliberate hold: the execution
fails, naming the path, and leaves the directory and lock untouched. Inspect
it, run `git worktree unlock PATH` in the source repository, then prepare with
retry and execute with run.
A command that deletes its own workdir, or a worktree creation that Git
registers before failing (such as a failing `post-checkout` hook), is still
removed and deregistered afterwards.
Experiment report directories, saved logs/artifacts, and immutable source
records are untouched.
