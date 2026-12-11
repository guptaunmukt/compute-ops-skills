# Job Attempt Records

Use existing project records if they meet the need. Otherwise,
[receipt.py](../scripts/receipt.py) provides a small standard-library helper.
It records attempts but never submits, retries, cancels or monitors jobs, executes
referenced code, or checks scheduler/application results. It needs Python 3.10+
and a tested POSIX filesystem; local tests do not establish remote durability.
An `approval_ref` points to approval evidence; the helper does not verify it.

In the commands below, set `SKILL_ROOT` to the installed directory containing
`SKILL.md`. Use absolute project paths for `RUN_RECORD` and input files so the
examples work from any working directory. This does not change the stored
reference conventions described below.

## Record Owners

Keep each kind of evidence with its existing owner:

| Fact | Source |
| --- | --- |
| Permitted work and attempt/resource limits | Explicit user approval and the selected project profile |
| Submission identity or uncertainty | The attempt record and retained scheduler response |
| Allocation and observed state | The scheduler response, with cluster and observation time |
| Application outcome, artifact validity and transfer result | The workload's completion record and destination verifier |
| Whether an accepted, resolved attempt has a saved post-run review | Bound review metadata in its receipt, pointing to the saved report and digest |
| Latest status or project locator | A dated view pointing to the sources above; it grants no authority |

Pick one canonical writable record for each fact. Other copies are dated snapshots,
not independently spendable approvals. Conflicting copies require reconciliation;
do not merge ledgers by file modification time. Hash-equal inputs do not make two
intended replicates the same attempt. Put action/resource details in the existing
approval or workload profile; do not add unsupported fields to the helper's JSON.

## Create The Record

Create the record beneath an existing verified parent, outside output mirrors.
Do not create another root to reset a consumed attempt limit or duplicate a request.

```json
{
  "request_id": "cpu-check",
  "cluster": "compute2",
  "members": ["case-a"],
  "max_attempts": 1,
  "approval_ref": "approved-envelope.md",
  "workload_ref": "compute/cpu-profile.yaml"
}
```

The references point to the saved approval and workload profile; the helper never
opens them. `resources_ref` and `experiment_ref` are optional bounded text references
(1..1024 printable characters, not whitespace-only). The ledger displays
`experiment_ref`, falling back to `workload_ref`; neither grants execution authority.
The helper rejects extra fields; do not
include credentials. Member and attempt IDs must be short, safe identifiers.
Records have JSON size limits and support at most 256 members/attempts. Larger campaigns need
an appropriate project record system; do not split one approval to evade the limit.

```bash
python3 "$SKILL_ROOT/scripts/receipt.py" init "$RUN_RECORD" "$REQUEST_JSON"
python3 "$SKILL_ROOT/scripts/receipt.py" reserve "$RUN_RECORD" attempt-a case-a
# Only after reserve succeeds and the separate launch checks pass: submit ONCE.
python3 "$SKILL_ROOT/scripts/receipt.py" accept "$RUN_RECORD" attempt-a "$ACCEPTED_JOB_ID"
python3 "$SKILL_ROOT/scripts/receipt.py" show "$RUN_RECORD" --attempt attempt-a
```

The root must be new; the helper creates `receipt.json` there and refuses to
replace an existing root. Every attempt counts toward the limit, including rejected
and uncertain submissions. Duplicate attempt IDs are refused. After a timeout,
inspect the record and look up the scheduler label or remote receipt before
attempting anything again. The launcher must attach
a unique correlation label to scheduler metadata before submission; the helper
does not do that for it.

## Resolve And Observe

Once the outcome is independently established, record it with an evidence path:

```bash
python3 "$SKILL_ROOT/scripts/receipt.py" resolve "$RUN_RECORD" attempt-a failed "$EVIDENCE"
# Only if the existing envelope permits another attempt:
python3 "$SKILL_ROOT/scripts/receipt.py" reserve "$RUN_RECORD" attempt-b case-a --retry-of attempt-a
```

Recording success or failure requires an accepted job ID; use `rejected` only
for an unaccepted submission. The evidence reference must be verified separately.
Only a member's latest failed or rejected attempt permits an explicit retry,
within the original limit. Successful and uncertain members cannot be replayed.
Accepted IDs and resolutions cannot change. Repeating the same acceptance is safe
and leaves the record unchanged.

Observation input is `{"observed_at":"2026-01-01T12:00:00+00:00","status":"RUNNING"}`,
optionally with `evidence_ref` and `eta`. Use actual observed time, not this example.
`observe ROOT ATTEMPT FILE` ignores older/equal timestamps and updates only the
observation, not approval, the accepted ID, reviews or consumed allowance. `show` is
read-only and creates no per-poll file. Repeat `--attempt ID` to read several
selected attempts together without unrelated campaign records. With no selection,
`show` returns the full record; reserve that for inspecting the whole record.

`eta` is absent/null for unknown, or exactly one of these objects:

```json
{"finish_at":"2026-12-10T22:00:00Z","finish_by":"2026-12-10T23:00:00Z","basis":"Measured throughput, including final transfer"}
```

```json
{"after_start_seconds":3600,"basis":"Comparable completed job, including startup and finalization"}
```

`finish_by` is optional; all dates must be offset-aware and ranges ordered.
Conditional durations are positive integer seconds, never booleans; there is no
arbitrary one-year ceiling.
`basis` is nonempty printable text up to 1024 characters. Mixed or extra fields
are refused by the shared [display helper](../scripts/display.py). Conditional
runtime remains explicitly **after start**; neither wall-time limits nor file
modification times supply an estimate. Older/equal observations cannot replace an
existing ETA. An accepted job without an observation has unknown scheduler state,
not an inferred pending state. Recording `DONE` is not local outcome resolution.

## Register A Review

Save a post-run interpretation or failure diagnosis before registering it:

```bash
python3 "$SKILL_ROOT/scripts/receipt.py" review "$RUN_RECORD" attempt-a "$REVIEW_JSON"
```

The review JSON has exactly these seven fields; this example is synthetic:

```json
{
  "request_id": "cpu-check",
  "attempt_id": "attempt-a",
  "cluster": "compute2",
  "job_id": "123[7]",
  "review_id": "diagnosis-1",
  "reviewed_at": "2026-12-10T21:00:00Z",
  "report_ref": "reports/diagnosis-1.md"
}
```

All four binding fields must exactly match the selected request and attempt,
including an individual array-element job ID. The job must already be accepted
and locally resolved as `success` or `failed`. An unresolved job, an unaccepted or
rejected attempt, or a terminal-looking status poll cannot qualify. `review_id`
uses the same safe 1..64-character identifier grammar as attempt IDs and is unique
throughout this request. `reviewed_at` must be an aware ISO8601 timestamp.

Unlike other references, `report_ref` must name an existing local regular file.
Relative report paths are relative to the review JSON's parent, not the invocation
directory. The JSON and report paths reject symlinks in any component and `..`
traversal; use explicit non-aliased paths. JSON input is bounded to 16 KiB. Reports
are 1 byte through 1 MiB and must contain at least one non-whitespace byte. Missing,
empty, oversized or nonregular reports are refused without changing the receipt.
The report is read and SHA-256 hashed before adding metadata; changes detected
during the read are refused. Keep the saved report stable while registering it.

Record version remains 1. Existing simple records need no migration. Only reviewed
attempts acquire a `reviews` list. Each entry contains the seven input fields,
with an absolute `report_ref`, plus `report_sha256` (64 lowercase hex characters)
and `report_bytes` (integer byte count). Report bodies are never stored. At most
16 reviews are allowed per attempt, subject also to the existing 1 MiB receipt
limit. Extra passes use new review IDs and small metadata entries; preferably keep
each saved report version at its own immutable path.

An identical review-ID repeat is a no-write success with `updated: false`; the
helper still checks and hashes the report. Changing the content, path, timestamp
or binding under that ID is refused. A new entry returns `updated: true`. The
receipt's existing lock, atomic replacement and uncertain-write barrier apply;
reviews neither consume nor refund attempts and cannot rewrite admission,
acceptance, resolution or observations.

**Analyzed** is derived from at least one structurally valid, exactly bound stored
review. There is no writable analyzed checkbox. Failure diagnosis counts;
scientific success, polling, report rendering and status labels do not. The helper
checks the saved artifact and binding, not the quality or truth of its conclusions.
`show` and `ledger` validate stored review metadata, but do not reopen or rehash
reports: the digest identifies the bytes registered at that time, not a guarantee
that a link's current content still matches. Retain the original report bytes.

## Render A Ledger

```bash
python3 "$SKILL_ROOT/scripts/receipt.py" ledger "$RUN_RECORD" "$OTHER_RECORD" --timezone America/Chicago
python3 "$SKILL_ROOT/scripts/receipt.py" ledger "$RUN_RECORD" --needs-review
python3 "$SKILL_ROOT/scripts/receipt.py" ledger "$RUN_RECORD" --output "$GENERATED_LEDGER_MD"
```

The caller selects explicit, existing roots. Each receipt is read once, with no
recursive discovery, scheduler call, polling loop, lock or mandatory output file.
Missing/empty roots fail without creating directories. Duplicate root identities
are refused; do not select independent copies of one canonical authority.
Roots reject symlink components and parent traversal. UTC is the default display
zone; `--timezone` selects an IANA zone and is validated even for an empty view.

Both tables include an absolute `receipt.json` backlink identifying the source
root. Attempt and review identities are qualified by that source: independent
projects may legitimately reuse request, attempt, review and native job IDs.
The `--needs-review` filter still applies independently to each source's attempts.
The main Markdown table includes experiment/workload references, request, member,
cluster, exact job and attempt identities, dated observations, explicitly labeled
local resolutions, ETA and Analyzed Yes/No. Missing native observations read
`Not observed`; missing jobs/ETAs read `Unknown`. No resolution date is invented.
The saved-review table includes each review ID, review time, report link and saved
digest. For clickable experiment/workload/evidence backlinks, callers must supply
explicit absolute POSIX filesystem paths or HTTP(S) URLs. Relative paths, opaque
locators and protocol-relative `//host/path` references remain literal text; the
helper cannot invent their source base. It does not normalize or rewrite existing
inputs or add reference-base fields. Rendering also applies the shared escaping
and safe-link rules, so unsafe URL forms remain literal rather than clickable.

Receipt backlinks are computed from the explicitly selected roots; registered
report paths are already absolute. Once the same roots are selected, stdout has
no cwd-relative link base: changing the invocation directory or `--output` parent
does not retarget its references. As with any CLI path, a relative ROOT argument
still selects a directory relative to the invocation cwd. Rendering does not
change the receipt or confer authority.

`--needs-review` includes only accepted, locally resolved success/failed attempts
with no reviews. It excludes active/uncertain jobs and rejected submissions rather
than implying that they are ready for post-run review. Reviews of earlier attempts
never qualify a retry.

Aggregate work is bounded before later roots are loaded: at most 32 roots, 4 MiB
of receipt input (with a one-byte overflow probe), 256 attempts and 256 review
entries across the selected roots. Counts include rows excluded by
`--needs-review`. Each receipt retains its 1 MiB limit. Combined rendered output
is limited to 64 KiB. Exceeding any bound fails visibly with no partial output;
narrow the explicit selection instead of silently truncating the ledger.

`--output` is optional; stdout still receives the same Markdown. The destination
must be a `.md` file under an existing trusted parent, outside receipt roots and
protected report paths. A new file is published atomically without clobbering an
existing name. Replacement is allowed only for an owned, singly linked regular
file beginning with the exact marker `<!-- compute-ops ledger v1 -->` followed by
a newline. Symlinks (including parent components), hardlink aliases, unmarked
files, receipt metadata and registered report aliases are refused. The output
parent is not created. Selected root identities remain protected even if their
receipt is moved after the read; ancestor receipt checks also protect other roots
without discovering descendants.

Output bytes are synchronized before atomic publication, and the target identity
is rechecked before replacement. This still requires trusted directory owners;
it is not a defense against hostile concurrent renames or a distributed lease.
A post-publication sync failure reports uncertainty without changing any receipt
authority. The generated file is disposable: it is never read as a source of
approvals, resolutions, observations or review state. Never manually add its marker
to a report or user-authored document to make that document replaceable.

There is no bulk `refresh` command. `observe` remains the explicit per-attempt
observation update by a caller that has independently verified the binding to the
recorded attempt. Native scheduler IDs can be reused: matching cluster and job ID
in a fresh query does not authenticate an older run or its observations. Read-only
query tables may report the requested current IDs, but do not establish historical
attempt identity. No query or observation can mutate resolution, analysis/reviews,
approval or attempt allowance. These commands do not add a correlation framework,
submit jobs, or run native scheduler queries.

## Locks And I/O Failures

Updates take a short exclusive `.lock`. An existing lock, including a stale one,
blocks the update and is never automatically broken. Records are atomically
replaced and synchronized. If synchronization fails after publication, the helper
retains the lock and reports uncertainty; it does not refund the attempt. Preserve
incomplete records after I/O failure and investigate before retrying.

This relies on trusted owners using one canonical record location. Alternate roots
or privileged edits can bypass it. Do not edit live records or infer distributed
locking or power-loss guarantees from local tests.

The lock covers metadata updates, not application output. The launcher must handle
exclusive resume/writers, resource and concurrency limits, internal requeues and
retention after finalization failure. Receipt tests do not verify those behaviors.

## Resume And Handoff

One operator controls mutations to a shared approval/record; read-only observers
need no mutation lock. This still permits approved jobs in distinct output
directories. On transfer, record the successor, stopped prior mutations and any
in-flight or uncertain actions. An absent operator or empty scheduler query does
not establish that the previous writer stopped. Do not break a stale-looking lock
or take over automatically.

A resume needs a fresh admitted attempt and separate logs. In-place continuation
also needs compatible checkpoint/configuration and confirmed exclusion of every
previous writer, including final-copy workers. Verify the checkpoint is usable
before replacing scratch, and preserve any last recoverable copy. If the launcher cannot establish
that exclusion, do not resume in place. A separately approved checkpoint-as-input
run may use a fresh directory; it does not reopen an archive or refund old attempts.

Keep admission and attempt identity outside job-local scratch. Normal completion,
interruption and node loss have different recovery limits. Use the storage and
verification rules in [project layout](project-layout.md#storage); the receipt
helper supplies neither a workload-lifetime lease nor a backup system.
