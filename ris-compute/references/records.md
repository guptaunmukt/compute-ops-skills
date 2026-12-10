# Job Attempt Records

Use existing project records if they meet the need. Otherwise,
[receipt.py](../scripts/receipt.py) provides a small standard-library helper.
It records attempts but never submits, retries, cancels or monitors jobs, executes
referenced code, or checks scheduler/application results. It needs Python 3.10+
and a tested POSIX filesystem; local tests do not establish remote durability.
An `approval_ref` points to approval evidence; the helper does not verify it.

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
opens them. `resources_ref` is optional. The helper rejects extra fields; do not
include credentials. Member and attempt IDs must be short, safe identifiers.
Records have JSON size limits and support at most 256 members/attempts. Larger campaigns need
an appropriate project record system; do not split one approval to evade the limit.

```bash
python3 receipt.py init "$RUN_RECORD" "$REQUEST_JSON"
python3 receipt.py reserve "$RUN_RECORD" attempt-a case-a
# Only after reserve succeeds and the separate launch checks pass: submit ONCE.
python3 receipt.py accept "$RUN_RECORD" attempt-a "$ACCEPTED_JOB_ID"
python3 receipt.py show "$RUN_RECORD" --attempt attempt-a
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
python3 receipt.py resolve "$RUN_RECORD" attempt-a failed "$EVIDENCE"
# Only if the existing envelope permits another attempt:
python3 receipt.py reserve "$RUN_RECORD" attempt-b case-a --retry-of attempt-a
```

Recording success or failure requires an accepted job ID; use `rejected` only
for an unaccepted submission. The evidence reference must be verified separately.
Only a member's latest failed or rejected attempt permits an explicit retry,
within the original limit. Successful and uncertain members cannot be replayed.
Accepted IDs and resolutions cannot change. Repeating the same acceptance is safe
and leaves the record unchanged.

Observation input is `{"observed_at":"2026-01-01T12:00:00+00:00","status":"RUNNING"}`,
optionally with `evidence_ref`. Use actual observed time, not this example.
`observe ROOT ATTEMPT FILE` ignores older/equal timestamps and updates only the
observation, not approval, the accepted ID or consumed allowance. `show` is
read-only and creates no per-poll file. Repeat `--attempt ID` to read several
selected attempts together without unrelated campaign records. With no selection,
`show` returns the full record; reserve that for inspecting the whole record.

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
