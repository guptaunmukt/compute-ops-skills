# Queries And Tables

`scripts/scheduler.py` makes bounded, read-only scheduler observations. Python
3.10+ and a POSIX client are required; there are no Python runtime dependencies
outside the standard library. It never submits, cancels, requeues, polls, retries,
discovers accounts or nodes, writes captures, or updates receipts.

## Routine Queries

Use explicit job IDs, queues or nodes from the current project. Ask for missing
scope rather than listing the whole cluster. Run the helper on the intended
client, or add `--host` with an already verified SSH alias. For example, substituting
the project's backend, scheduler cluster and selections:

```bash
python3 scripts/scheduler.py jobs --backend slurm --cluster "$CLUSTER" --ids "$JOB_ID"
python3 scripts/scheduler.py queues --backend lsf --cluster "$CLUSTER" --queues "$QUEUE"
python3 scripts/scheduler.py gpus --backend slurm --cluster "$CLUSTER" --nodes "$NODE"
```

Paths above are relative to the installed skill. Add `--timezone America/Chicago`
or the user's timezone. Present the returned tables inline with their observation
time. Exit 1 means incomplete evidence, including unsupported native formats,
not a healthy empty queue; exit 2 means invalid arguments/captures or rendering
failures. No retries run automatically. Unknown job state is not completion, and
idle-looking GPU counters are not schedulable capacity.

The query cannot infer finish time. Use measured progress or comparable runs to
add a stated ETA basis; otherwise keep Unknown. A pending job needs a separate
queue-start estimate or conditional runtime after dispatch. Walltime is a cutoff.
Submission replies also need experiment/seed from the project's records.

For saved project observations and estimates, use the
[ledger](records.md#render-a-ledger). Queries never mutate it. Consult the sections
below only for changed syntax, capture ingestion, native-format failures or helper
development; routine checks do not need the full schema.

## CLI And Scope

```text
python3 scripts/scheduler.py jobs --backend slurm --cluster synthetic --ids 71_2 72
python3 scripts/scheduler.py queues --backend lsf --cluster synthetic --queues batch
python3 scripts/scheduler.py gpus --backend slurm --cluster synthetic --nodes node-a
python3 scripts/scheduler.py jobs --backend slurm --cluster synthetic --ids 71_2,72 --input capture.json --json
```

These names and IDs are **synthetic**, not runnable site examples. Each command
requires its matching selector: `jobs --ids`, `queues --queues`, `gpus --nodes`.
Selections accept space-separated or comma-separated values, with 1-128 distinct
explicit identities. No default all-cluster query, ranges, host groups, wildcards,
job-name searches, steps or heterogeneous-job selectors are supported. Array IDs
are `71_2` for Slurm and `'71[2]'` for LSF; quote shell brackets. IDs are retained
exactly, not matched through a parent or a job name. Numeric job IDs have 1-20
digits; indices have at most 10 digits. Names are at most 128 ASCII letters,
digits, dots, underscores or hyphens, starting with a letter or digit; `all` and
`none` are refused. An invalid selection is rejected before any child starts.

Run on the intended client, or pass `--host verified-cluster-alias`. The caller
must verify that alias's identity, route, scheduler setup and cluster beforehand;
the helper does not inspect private SSH configuration or establish that mapping.
Host arguments are single names, not `user@host`, URLs, options or shell commands.
SSH uses `-T`, `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ConnectTimeout=10`,
`ConnectionAttempts=1`, `PermitLocalCommand=no`, `ClearAllForwardings=yes`,
`ControlMaster=no`, and `ControlPath=none`. Existing known-host trust is required;
there is no host-key acceptance prompt, trust bypass, or host-key file override.
Validated remote argv is quoted with `shlex.join`, after `env -u` removes known
query controls and sets `LC_ALL=C TZ=UTC`. Local execution uses argv without a
shell and the same locale/timezone. Scheduler installation/authentication settings
remain intact. The client tools and SSH configuration must themselves be trusted.

Slurm receives the explicit cluster in `--clusters`. LSF's cluster is an
observation label for the caller-verified local/SSH context: the three supported
LSF commands do not provide a uniform explicit-cluster routing switch. A label
alone is not independent proof of cluster identity.

`--timezone` takes an IANA timezone, default UTC, for display only. `--json` emits
the normalized observation, not the raw capture format. Exit codes are `0` for a
complete supported observation, `1` for an incomplete observation (still emitted),
and `2` for invalid arguments, captures or render-size failures. On code 2 there is
no partial report; validation errors go to stderr. CLI syntax errors use argparse.

## Native Command Contract

The following is the entire native command allowlist. `<cluster>`, IDs, queue
names and node names are validated selections, not shell expansions. LSF list
arguments are separate argv entries; Slurm lists are comma-joined.

```text
LSF jobs:
bjobs -a -o "jobid:128 jobindex stat queue pend_reason delimiter='|'" <id> ...

LSF queues:
bqueues -o "queue_name status njobs pend run susp delimiter='|'" <queue> ...

LSF GPUs:
bhosts -gpu -w <node> ...

Slurm jobs:
squeue --clusters=<cluster> --noheader --array --states=all --format='%i|%T|%P|%r' --jobs=<ids>

Slurm queues, in this order:
sinfo --clusters=<cluster> --noheader --format='%R|%a' --partition=<queues>
squeue --clusters=<cluster> --noheader --array --states=all --format='%i|%T|%P|%r' --partition=<queues>

Slurm GPUs:
scontrol --clusters=<cluster> --details --oneliner show nodes <nodes>
```

LSF jobs require `JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON`. The separate index
preserves native array identity even if JOBID is only the parent. An already
bracketed JOBID must agree with JOBINDEX. Index `0` or `-` without brackets is
treated as a non-array ID. The explicitly supported older capture header
`JOBID|STAT|JOB_NAME` accepts but does not emit the name and leaves queue/reason
null; a name's array suffix never supplies identity. The final reason/name column
can contain literal pipes. Unknown native states stay visible. Field selection and array
indices follow [IBM's output-format reference](https://www.ibm.com/docs/en/spectrum-lsf/10.1.0?topic=information-customize-job-output).

Slurm uses `%i` and `--array` rather than compressed array ranges; `%T` retains
the native extended state and `%r` is a reason rather than `%R`'s state-dependent
node list. The job query asks for all controller-visible states, not just
pending/running jobs. See [squeue](https://slurm.schedmd.com/squeue.html).

## Capture And Normalized Contracts

`--input FILE` is strictly zero-network: no SSH, subprocess, scheduler, retry or
fallback runs. `--host` and `--input` cannot be combined. FILE must be a bounded
regular UTF-8 JSON file, not a symlink or FIFO. Duplicate JSON keys, non-finite
numbers, naive timestamps, unexpected fields and source/selection mismatches are
refused. Native captures have exactly these fields:

```json
{
  "kind": "jobs",
  "backend": "slurm",
  "cluster": "synthetic",
  "selection": {"ids": ["71_2", "72"]},
  "observed_at": "2026-12-10T22:00:00+00:00",
  "commands": [
    {
      "source": "squeue",
      "returncode": 0,
      "stdout": "71_2|PENDING|batch|Priority\n72|RUNNING|batch|None\n",
      "stderr": "",
      "error": null
    }
  ]
}
```

This example is synthetic. `selection` must equal the CLI's parsed selection,
including order; use `queues` or `nodes` instead of `ids` for those kinds. The
`commands` list contains exactly one entry per planned command in the order above.
Its source is the executable basename, never executable argv or a command to run.
Each entry has exactly `source`, `returncode` (integer, or null if not obtained),
`stdout`, `stderr` and `error` (null, or a nonempty execution-failure description).
Nonzero/null return codes, execution errors, or nonblank stderr make the
observation incomplete. A partial stdout cannot override command failure.

The normalized result has exactly:

```text
{kind, backend, cluster, observed_at, complete, rows, errors}
jobs rows: {job_id, status, queue, reason}
```

Legacy input uses the same four-field jobs row; its name is parsed but not emitted.
`status` is the native string, not a local resolution enum. Missing IDs receive
`status: null`, with an observation-gap reason and `complete: false`.
An empty successful job lookup is not DONE; it does
not establish rejection, deletion, failure or completion. This helper does not
query accounting. Conversely, a reported native terminal state is preserved, not
promoted to artifact validity, scientific success or a receipt's resolved outcome.

`complete` describes coverage of the requested identities and supported native
fields, not scheduler access rights or a consistent cluster-wide transaction.
Only the supported legacy jobs shape may omit queue without incompleteness.
A missing nonlegacy queue preserves the observed status but makes the observation
incomplete. A legitimately absent job reason does not itself mean incompleteness.
Queue/GPU missing fields produce incompleteness. An unknown *native state string*
is not a missing observation. Malformed, conflicting or unselected identities
fail the observation rather than silently dropping records. Output ordering is
deterministic from selection order, then per-node GPU ID. JSON object keys and
state summaries are sorted.

Live `observed_at` is the local UTC start of the one-shot query plan. The two
Slurm queue commands are sequential observations, not an atomic snapshot. Capture
readback preserves its recorded aware time, regardless of file mtime or host TZ.
Keep that time in replies. Only a complete, correctly bound normalized jobs
snapshot is suitable for a separately authorized receipt refresh.

## Queue And GPU Units

LSF queue rows are `{queue,status,njobs,pend,run,susp,unit}` with
`unit: "task_slots"`. Do not relabel these parallel-task counters as job counts.
`-` and `N/A` are null/unavailable, not zero; explicit numeric zero is retained.
The required header is `QUEUE_NAME|STATUS|NJOBS|PEND|RUN|SUSP`. See
[bqueues fields](https://www.ibm.com/docs/en/spectrum-lsf/10.1.0?topic=reference-bqueues)
and [parallel job slots](https://www.ibm.com/docs/en/spectrum-lsf/10.1.0?topic=information-viewing-available-queues-queue-status).

Slurm queue rows are `{queue,status,jobs_total,jobs_by_state,unit}` with
`unit: "jobs"`. Partition state comes from `%R|%a` in
[sinfo](https://slurm.schedmd.com/sinfo.html); consistent repeated partition rows
are deduplicated. Counts describe the controller-visible jobs returned by the
separate selected-partition squeue query, including any retained terminal states.
Each array element counts independently. A pending job listing multiple selected
partitions counts once in each, so these rows must not be summed as unique jobs.
If either query fails, counts are unknown, never a healthy zero-job queue.

LSF GPU rows expose `{node,gpu_id,model,mused,mrsv,njobs,run,susp,rsv,unit,eligibility}`
and optional `vendor`. Unit is `jobs_per_reported_device` for the four job counters;
memory strings retain their native suffixes without conversion. Supported headers
are `HOST_NAME GPU_ID MODEL MUSED MRSV NJOBS RUN SUSP RSV`, with `HOST`/`ID` aliases
and an optional final `VENDOR`. Blank host continuation rows inherit only the last
explicit host in that response. Device IDs are canonical nonnegative integers;
the `(node,gpu_id)` identity is deduplicated only for identical data. Conflicts,
wrapped/multi-token models, unknown columns and MIG-instance shapes are refused.
No rows for a selected node means unknown, not zero GPUs. See
[IBM's GPU command fields](https://www.ibm.com/docs/en/spectrum-lsf/10.1.0?topic=reference-bhosts),
[continuation-row example](https://community.ibm.com/community/user/blogs/michael-spriggs/2024/04/15/job-starvation-in-your-hpc-cluster)
and [older ID header](https://www.ibm.com/support/pages/gpu-jobs-affinity-requirement-pend-when-theres-gpu-available).

Slurm GPU rows expose `{node,status,partitions,gres,gres_used,unit,eligibility}`
with `unit: "native_gres"`. The detailed one-line node shape must contain
`NodeName`, `State`, `Partitions`, `Gres` and `GresUsed`. Trailing `Reason`,
`Comment`, `Extra` and `KV` free text cannot supply these structured fields.
No physical-device totals or total-minus-allocated subtraction is attempted.
Compatible repeated nodes merge their partition membership, not resource counts;
conflicting node state/resources make the observation incomplete. Native `(null)`
GRES strings are retained, not converted to physical zero. See
[scontrol's detailed fields](https://slurm.schedmd.com/scontrol.html) and
[GRES shared/MIG semantics](https://slurm.schedmd.com/gres.html).

Both GPU backends leave eligibility null. Zero RUN alone is not free capacity:
LSF reservations/suspensions, Slurm shared/MIG resources, node health, account
access, reservations, CPU, RAM and topology requirements remain distinct. IBM
also documents [the lack of a general maximum schedulable MIG-slot column](https://www.ibm.com/support/pages/ibm-spectrum-lsf-no-command-option-exists-display-maxgpuslot-maximum-schedulable-gpu-slots-including-mig-instances).

## Bounds And Remaining Compatibility

- One plan has a shared 15 seconds elapsed-time budget and 256 KiB combined
  stdout/stderr budget, enforced while draining both pipes. It stops after the
  first command failure or limit, without retry. Failed local query process groups
  (including nonzero exit or nonblank stderr) are terminated; the directly launched
  query process is reaped with at most 0.5 seconds additional cleanup per query.
  Killing SSH does not guarantee immediate cancellation of a remote read-only RPC.
- Capture files are limited to 2 MiB, with the same 256 KiB decoded combined native
  output budget. Native records are capped at 4096 lines, 16384 characters per
  line and 4096 per used field. Normalized rows/errors are limited to 256.
- The entire final report, including metadata, reason/error notes and GPU caveats,
  is limited to 64 KiB, for both Markdown and JSON. Shared table escaping protects
  Markdown/HTML/control syntax. Exceeding limits is an error, not silent truncation;
  diagnostic error snippets alone are bounded to 1024 characters. Narrow selection.
  CLI arguments are also limited to 512 tokens and 32 KiB of escaped text before
  argparse can echo them in diagnostics. Nonprintable arguments are rejected
  before argparse. Timestamp conversion overflow is a controlled CLI error (exit 2).
- These are source-backed format contracts tested with synthetic captures and
  local fake executables, not native site qualification. Older/custom LSF fields,
  site wrappers, differing GPU column shapes and missing detailed Slurm GresUsed
  remain explicit compatibility failures. No alternate commands are auto-probed.
- No `sacct`/`bhist`, accounting-retention reconciliation, SLUID, compressed array,
  heterogeneous-job or step identity support is claimed. In particular, Slurm
  accounting JobIDRaw is not substituted for a requested displayed array element.
- No cluster-wide discovery, scheduler eligibility prediction, free physical-GPU
  calculation, or maximum MIG-slot calculation is provided. Explicit node names
  are required for GPU queries; partition-to-node discovery is deliberately absent.

## Submission And Ledger Replies

After submission, use the existing launcher/receipt workflow, not this query
helper. Report job ID, observed scheduler state and estimated finish inline,
including timezone and basis. The default job table is `Job | State | Queue |
Expected finish`, with Unknown ETA; native walltime or start time alone is not
an estimate. State and finish time are not inferred from acceptance.

`receipt.py ledger` adds experiment/seed links and independently supplied,
evidence-backed ETA. Pending jobs may have runtime after dispatch instead of an
invented start date. Separate queue uncertainty, startup, remaining runtime and
finalization. An absent ETA remains Unknown until there is a measured or comparable
run basis. Polls do not constitute a saved post-run review.
