# Compute2: Slurm And Containers

Keep the project's tested Apptainer or Pyxis/Enroot setup. Their flags,
environment handling and image formats differ. Confirm the queue, account,
runtime path and GPU selection for the current request.

## Status

Use the [routine query helper](reporting.md#routine-queries) with backend `slurm`
and the supplied IDs together. Supply the site's verified Slurm cluster name.
It queries controller-visible jobs, not historical accounting.

Finished IDs may be absent. Use retained attempt evidence or the project's tested
accounting reader for a bounded selected-ID lookup, even when the live query is
empty. Without that reader/evidence, keep scheduler history unknown rather than
invent a parser or claim completion. Preserve individual array identities; parent,
batch and extern rows are not substitutes. A scheduler start estimate alone cannot
give a finish time; use runtime evidence and the user's timezone.

## Admission And Payload

Check the selected partition, account and required features. `sinfo` output and
modules on a login node do not verify the allocated node's driver, runtime or
filesystem. Check the actual allocation before running.

Resolve the container runtime through a verified explicit path or supported
module/PATH route and record the selected version. Do not freeze a private Spack
installation path forever or silently choose an arbitrary newer runtime. Native
compatibility testing belongs in an allocation, not on a login node.

The [Apptainer payload](../assets/compute2-apptainer-job.sbatch) is a thin starter.
Supply explicit resources/account/partition at submission, a verified
`RIS_APPTAINER`, `RIS_IMAGE`, `RIS_WORK_DIR`, new `RIS_OUTPUT_DIR`, and `RIS_GPU=0`
or `1`. Its arguments after `--` are the in-container command; use its documented
mount paths, not host paths guessed from an earlier project. It never requeues.
Use an existing tested project wrapper instead where one is available.

Use private owned temporary directories rather than binding shared `/tmp` as the
container's writable cache. Keep source/resources read-only and output writable.
Slurm executes a spool copy of the batch script: do not derive input paths from
`dirname "$0"`. Pass the work directory explicitly or use the reviewed `--chdir`
contract, and test the adapter from a copied script outside that directory.
Use the runtime's explicit `--home` mapping: Apptainer 1.3 rejects
`APPTAINERENV_HOME`, even when a permissive test mock would accept it.
Default HOME, cwd, hostfs and environment binds can expose unintended files or
settings. Test the actual command and preserve required GPU/library variables.
Inspect installed packages rather than relying on a SIF label. RIS also documents
Pyxis/Enroot, but an Apptainer test does not verify that setup.

## Recovery

Capture the raw `sbatch --parsable` response and its return code immediately.
Use a queryable per-attempt job name/comment or existing project correlation field,
and retain a remote acceptance receipt outside disposable scratch. Accounting can
lag or expire; establish local/site retention assumptions rather than assume them.

Only an explicitly authorized element may be retried/requeued. For arrays, a bare
parent ID can affect siblings; inspect the actual launcher's timeout/requeue and
exclusion-update paths, including automatic behavior. `--no-requeue` is not proof
that an arbitrary wrapper cannot mutate other jobs.

Limit recovery lookups and count uncertain attempts until resolved. A diagnostic
can deliberately exit nonzero while retaining valid artifacts. Read its stage
records and expected outputs rather than relying on scheduler state alone.
Capture evidence while retained accounting is available; otherwise hand off the
unresolved identity without replay or indefinite polling.

Sources: [Slurm sbatch](https://slurm.schedmd.com/sbatch.html),
[RIS Apptainer](https://washu.atlassian.net/wiki/spaces/RUD/pages/2276884485),
[RIS Pyxis/Enroot](https://washu.atlassian.net/wiki/spaces/RUD/pages/2341994642/Containers%2Bwith%2BSLURM%2BJobs%2BPyxis%2BEnroot%2BIntegration).
