---
name: compute-ops
description: Use when preparing, submitting, checking or reviewing HPC jobs, finish estimates, queues, GPU availability or container compatibility on WashU RIS Compute1/Compute2, including follow-ups about known jobs. Not for scientific interpretation alone.
---

# Compute Ops

Handle ordinary requests; users need not name this skill. Use the current project,
cluster and job context. If "check now" could refer to several projects or batches,
ask which one. Keep existing project launchers and records.

## Route The Request

Read only the linked sections needed, not whole references or project histories.
Helper schemas and internals are for implementation or query-format diagnosis.

| Request | Procedure |
| --- | --- |
| Job status or finish estimate | [Routine queries](references/reporting.md#routine-queries); selected backend's Status section: [Compute1](references/compute1.md#status), [Compute2](references/compute2.md#status) |
| Queue or GPU availability | [Routine queries](references/reporting.md#routine-queries); no allocation |
| New submission | Existing launcher, [project setup](references/project-layout.md) if missing, then [records](references/records.md) |
| Failed or finished run | [Diagnostics](references/diagnostics.md), then save the post-run review and register it in [records](references/records.md) |
| Finished runs not yet reviewed | [Filter the ledger](references/records.md#render-a-ledger); do not automatically resubmit or analyze |
| Workload/platform suitability | [Compatibility](references/compatibility.md) and only the relevant workload reference |
| Container recipe or runtime issue | [Containers](references/containers.md); no job setup merely to inspect a Dockerfile |

Known IDs need no onboarding, storage inventory, source rehash or image rebuild.
For new work, use a supplied locator or `.internal/compute/project.yaml`; inspect
known project locations once, then ask rather than crawl storage.

## Execute Within Scope

Before new or changed execution, confirm the workload, platform, total
resource/attempt limits, retry policy and expected outputs. Read-only queries do
not require an execution budget. Existing approval covers only agreed work.
Do not change task, model, sensors, precision or runtime to make a check pass.
No automatic retries,
cancellation, migration, indefinite polling or promised background monitoring.

Reuse applicable evidence; check current access, mounts, allocation and output
ownership before writes. A metadata lock is not a running-job lease. Resolve
uncertain submissions before replay; keep their allowance consumed. Scientific
analysis belongs to the project's analysis tools.

## Report And Record

After every submission, present an inline table of every attempted job: cluster/ID,
experiment or seed, native state and expected finish with timezone. Show uncertain
acceptance explicitly. Use progress or comparable runs for estimates, never the
walltime cutoff. If queue start is unknown, show runtime after dispatch or Unknown.

Use deterministic helpers for scheduler parsing and tables; do not hand-interpret
raw output as a substitute. Include observation time and stale/query-failure labels.
Reported free GPUs do not guarantee eligibility or workload compatibility.

Keep project records outside the skill and deleting mirrors. Update observations
only through the record owner. Analyzed means a saved post-run review was registered;
failure diagnosis counts, polling does not. Save the report before registering it.
Keep scheduler, application, artifact, transfer and review outcomes separate.

Unrelated plotting or scientific interpretation should not start HPC operations.
