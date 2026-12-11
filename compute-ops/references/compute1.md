# Compute1: LSF And The RIS Docker Wrapper

Use the section needed for the task. Commands depend on the project's scripts
and installed wrapper. Account, queue, image, GPU, memory and time limits must
come from the approved request, not defaults inferred from these notes.

## Status

Use the [routine query helper](reporting.md#routine-queries) with backend `lsf`
and the supplied IDs together. It covers live/recent `bjobs` observations, not
historical accounting. The cluster label must match the verified client/SSH route.

For expired IDs, use retained attempt evidence or the project's tested accounting
reader for a bounded selected-ID lookup. If neither is available, report the
history gap; do not invent a parser, assume retention, or infer rejection/completion
from an empty lookup. A finished application's output and an unknown scheduler
state can coexist. Queue-start estimates are provisional; walltime is not an ETA.

## Admission And Submission

Check the selected queue with `bqueues -w "$QUEUE"` and preserve its exit code.
A visible queue does not prove account eligibility or available resources.
Query only relevant capabilities; never infer a GPU model from the cluster name.

Use the maintained launcher and its helpers together. Inspect what its preview
actually does: a `--no-run` flag can still query LSF. Do not execute it as an
offline test until its side effects are known. Explicitly bound batch expansion.

The RIS wrapper has its own syntax; do not pass arbitrary `docker run` options.
Check the image's entrypoint and required probes. Map input/source read-only where supported,
outputs writable, and set the container working directory explicitly. Preserve
GPU visibility and graphics settings according to the tested project setup;
blindly inheriting or deleting host variables can both break it. Inspect selected
fields, never dump shell startup files or the full environment.

For a new project the [payload template](../assets/compute1-job.bsub) runs inside
an allocation; it does not submit one. `RIS_WORK_DIR` and `RIS_OUTPUT_DIR` are
container paths. Make the template, inputs and output parent visible through
reviewed mounts. Pass the chosen image, entrypoint, resources, account, queue and
payload command through the existing submitter. Check the entrypoint and probes
against the command rather than relying on the image tag. GPU flags must reflect current
LSF/site syntax; do not invent a literal GPU model named `any`.

## Recovery And Output

Retain each raw `bsub` response and accepted ID, together with the pre-submission
correlation label and exact output/receipt locator. Use a unique per-attempt job
label compatible with site limits. Before investigating an uncertain submission,
verify that the label can be queried and a saved receipt survives accounting expiry.
An SSH timeout can occur after acceptance. Empty or multiple matches remain
unresolved. Never resubmit the entire batch or cancel accepted members implicitly.

Exclusive creation of a fresh output directory does not establish safe resume.
Before resuming or running a deleting mirror, check other live writers and how
the launcher enforces ownership. Application failure, final-copy failure and cleanup failure
must not become success. Preserve recovery data if final copy fails. Keep audit
receipts outside any owned deleting mirror; archives are never that mirror target.

Sources: [RIS wrapper variables](https://washu.atlassian.net/wiki/spaces/RUD/pages/1704984661/Docker%2BWrapper%2BEnvironment%2BVariables),
[RIS execution examples](https://washu.atlassian.net/wiki/spaces/RUD/pages/1705182249).
