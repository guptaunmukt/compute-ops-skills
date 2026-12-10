---
name: ris-job-diagnostics
description: Use when a WashU Compute1/2 job has unexplained access, scheduling, launch, execution, output or finalization failures, or uncertain submission. Normal priority waiting alone is not a fault.
---

# RIS Job Diagnostics

Start with the job or attempt record, where it failed, and the error message.
If the same failure has already been diagnosed, read that record before reopening
source, images or history. Skip project setup when the needed job details are known.

## Find The Cause

For a known submission interruption, use only
[Recovery Bounds](references/failure-modes.md#recovery-bounds).
For other unexplained failures, read the relevant row of
[failure modes](references/failure-modes.md). Query the selected IDs once, then
read short, redacted log extracts or existing summaries. Preserve exit codes and
separate infrastructure, application, artifact, diagnostic and finalization
outcomes. Some helpers return zero for unknown, not-required or bypassed checks;
read what the helper actually reports.

Separate queue contention from ineligible resources/account/queue. A missing
runtime is not automatically a bad image, and CUDA success is not graphics proof.
Do not change drivers, dependencies, observations or task settings speculatively.

## Recovery

Use the existing approval only for work it covers. Read-only diagnosis does not
authorize a new allocation, cancellation or retry, including requeues or changes
to sibling jobs made inside a launcher. Use `ris-containers` or `ris-compatibility`
for a specific question and return the findings to the current operator.

If submission status is uncertain, preserve accepted jobs and count the uncertain
attempt against the limit. Look for its saved receipt or unique scheduler label
within a stated lookup/time limit. Empty, delayed, expired or multiple matches
remain unknown. Never replay the batch. Other, unattempted members may proceed
only with approval, satisfied dependencies, ownership and available resources.

Before resuming or running a final copy that deletes files, exclude other writers
and check what the launcher retains on failure. Keep recovery evidence outside
mirrors; do not clean archived inputs or failed outputs. Do not break a stale lock
on intuition.

## Report The Result

State the next check and which possible causes it would distinguish. Stop when
repeating the same conditions adds no information. In the existing record, note
the cause or uncertainty, evidence path, attempted remedy and missing prerequisite.
Do not poll indefinitely, request the same approval repeatedly, retry automatically
or promise background monitoring. Unresolved work must remain marked incomplete.
