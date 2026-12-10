# Job Failure Checks

Start with the row for the phase that failed, the job record and a short log
extract. Read more only to answer a specific unresolved question. Never print
secrets or full environment dumps into the conversation.

| Phase | What to check | Avoid |
| --- | --- | --- |
| Access | Resolved host, bounded SSH result, trust/auth/network distinction | Disable host-key verification, replace keys or alter another VPN |
| Submission | Original response, attempted member, exact correlation and timestamp | Assume timeout means rejection and resubmit |
| Pending | Actual reason, eligibility, requested resources and site limits | Treat every priority wait as broken or change GPU/queue silently |
| Runtime discovery | Actual executable/version on allocation, module/path result | Freeze a dead private installation path forever or choose newest blindly |
| Container entry | Entrypoint, argv, mounts, working directory, exit status | Rebuild dependencies for a wrong entrypoint/path |
| Library/GPU | Actual device work, driver/userspace versions, specific error | Compare Mac/emulated and native Linux costs or infer graphics from CUDA |
| Application | Required startup/step/output evidence, task config identity | Call wrapper exit zero scientific success; change task to pass |
| Data/output | Exact artifact roster/schema, partial writes and output ownership | Merge experiments, resume by loose filename glob, or overwrite originals |
| Finalization | Application/copy/cleanup outcomes independently | Hide copy failure, delete the only recoverable data, or mirror into archives |

## Common Traps

- A script copied to Slurm spool cannot find sibling files using that spool path.
  Use the explicitly recorded deployed source location, tested from arbitrary cwd.
- Shared temporary/cache paths can contain another job's files/permissions. Use
  private owned paths; cleanup must not expand to the shared parent or archives.
- Shell word splitting can destroy JSON/paths. Preserve argv arrays and execute
  positionals; never `eval` recovered commands or interpolate untrusted output.
- Array parent and element identities differ. A timeout or runtime-bounce handler
  may mutate siblings even if the final requeue names an element. Test the full path.
- A bare version label can hide different installed extension/library builds.
  A helper can return zero when it cannot query versions; preserve unknown rather
  than turn it into compatibility evidence.
- A no-run/preview option can still access a scheduler or filesystem. Inspect and
  fixture-test side effects before treating it as an offline operation.
- Application teardown can lose buffered output or mask failure. Verify the
  outer process code and retained final receipt through the actual route.
- Diagnostic disagreement with valid artifacts is different from missing data.
  Preserve the nonzero result and evidence; do not automatically retry for a PASS.

## Recovery Bounds

Set a lookup/time limit before investigating an uncertain submission. Account for
the scheduler's retention period and where receipts are kept. Save acceptance and
terminal evidence outside scratch while it is available. If history has expired
without a receipt, report the unresolved job identity or ownership. Do not promise
that it can be recovered or refund its reserved attempt allowance.

For a diagnosed failure, save the source/image/runtime, phase, error, diagnosis and
next check. Reuse that record unless a relevant condition changes; an identical
failure does not need another full audit.

Retries and cancellation must stay within the approved work. If a launcher lacks
safe retry, ownership or finalization handling, propose a small correction or
leave the operation unverified. These checks are guidance, not an implementation
of those protections.
