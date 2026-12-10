---
name: ris-containers
description: Use when inspecting, preparing, or repairing container recipes and runtime packaging for WashU Compute1/2 workloads. Routine job status does not need this skill.
---

# RIS Containers

Work on container images and runtimes, leaving scheduler policy and scientific
settings to the project. Reviewing a Dockerfile requires its build context and
the project's file-access rules, not a cluster allocation or job setup.

## Reuse Before Rebuild

Identify the recipe, image digest, entrypoint and payload. A tag alone does not
identify how an image was built or tested. Before changing it, determine whether
the problem is in its dependencies, launch arguments, environment, host driver,
runtime, mounts or application code.

Read the relevant section of [recipes](references/recipes.md). Prefer an existing
tested recipe or a small derivative over redesigning a working base.
The [derivative starter](assets/derivative/Dockerfile) and
[context allowlist](assets/derivative/.dockerignore) need reviewed inputs and
testing before use. Read their tests before adapting them.

List the files to export, keep private material separate, and preserve attribution.
Git ignores do not filter Docker contexts, archives, packages or metadata.
Keep credentials out of ARG/ENV, copied files and attestations; use appropriate
secret mechanisms when authorized. Do not dump credentials or shell environments.

## Make And Test The Change

Stay within the approved work. Reviewing files does not authorize a build, push,
dependency installation or live test. One approval can cover a defined build/test
batch; expanded work and publication need separate approval.

Test the shipped recipe, build context, entrypoint and probes. Check the installed
software and required native behavior before promoting an image; mounting
replacement code into it tests a different setup. Reuse unaffected test results.
Local mocks and emulation do not establish cluster GPU/graphics compatibility.

Use `ris-compatibility` for compatibility questions and `ris-job-diagnostics` for
unexplained execution failures. Report what changed, the result and the next check
needed. Ask before a broad redesign; do not silently change numerical or scientific
behavior, or publish private build records.
