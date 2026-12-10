---
name: ris-compute
description: Use when preparing, submitting, checking, or recovering jobs on WashU RIS Compute1 or Compute2. Applies across projects; scientific interpretation alone is outside its scope.
---

# RIS Compute

Use the project's existing launcher and current site policy. Check its retained
test results before production use. The bundled templates have local tests, but
each cluster and application needs its own execution evidence.

## Choose The Task

- **Job status:** use supplied IDs or existing receipts. Read only the selected
  backend's status section: [Compute1](references/compute1.md) or
  [Compute2](references/compute2.md). Make one bulk query per backend and read only
  enough progress to estimate the finish time. Skip setup, source audits, rehashing
  and rebuilds.
- **New or repeated run:** use the supplied project location, then
  `.internal/compute/project.yaml` if present. If missing, inspect project instructions
  and established deployment locations once; ask rather than crawl unrelated storage.
  Follow [project layout](references/project-layout.md) only when setup is needed.
- **Compatibility:** use `ris-compatibility` for the requirement in question.
- **Container changes:** use `ris-containers`.
- **Unexplained failure:** use `ris-job-diagnostics`; ordinary queue priority is not
  a failure. One operator coordinates changes; reviewers report their findings.

## Before Running

Confirm workload, platform, aggregate resource/attempt limits, retry policy and
expected outputs. Existing approval covers only the agreed work; ask before
expanding it. A skill invocation or configuration file does not grant permission.
Do not silently change task, sensors, model, precision, platform or runtime.

Reuse applicable test results when only a seed or unrelated documentation changes.
Check current access, resources, mounts and output ownership. Resolve differences
between the expected and allocated environment before running the workload.

Check how the actual launcher retries, affects sibling jobs, exits, copies results
and cleans up. Resume must exclude other writers. Tests of a generic template
do not cover another wrapper; decline changes whose safety is unknown.

Keep existing receipts. If a small records mechanism is absent, see
[records](references/records.md). Record each attempted and accepted job. Count
uncertain submissions against the attempt limit until resolved; an empty
accounting lookup does not establish rejection. Continuing other batch members
requires their own approval and available capacity.

## Reporting

Report the job ID, state, observation time and estimated finish, with timezone and
the basis for the estimate. Separate queue delay from remaining runtime, startup
and final copy. Walltime is a cutoff. If ETA is unknown, identify the first useful
progress milestone.

Distinguish allocation, application completion, artifact validity and diagnostic
verdict. Keep failed evidence; no archive cleanup or publication without approval.
When access fails, date the last observation and say what is unknown. Do not retry
automatically, poll indefinitely or promise background follow-up. Local mocks and
incomplete checks cannot substitute for required tests on the cluster.
