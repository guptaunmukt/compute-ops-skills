---
name: ris-compatibility
description: Use when assessing or testing a project's suitability for WashU Compute1 or Compute2, especially after changes to images, hardware, drivers, sensors, rendering, scale, or launch contracts.
---

# RIS Compatibility

Assess the selected platform against the actual workload. A compatibility question
does not require setting up job management.

## Check Existing Evidence

Read the supplied requirements and previous test results. Use only the relevant reference:
[CPU](references/cpu.md), [GPU](references/gpu.md), [Unity](references/unity.md),
[IsaacLab](references/isaaclab.md), or [rendering](references/rendering.md).
Distinguish vendor support from a successful test. Report verified,
supported-but-untested, incompatible, unknown, not-required and explicitly bypassed
checks separately. A zero exit code alone does not verify the result.

Test results apply to a particular image, application, launcher, mount/environment
setup, runtime, driver, GPU, mode, sensors, scale and expected output. Check what changed:

- Same setup with a new seed or unrelated documentation: reuse the results.
- Same digest under a different tag or location: verify the image and its new location.
- New image, relevant launcher/environment/mount, mode or larger scale: test the
  affected claim, not every backend/workload.
- Changed actual allocation: reconcile before application execution.

Match saved results by immutable identity, not a tag, path or timestamp. Still
check current access, mounts, ownership and resources. Containers cannot supply
missing host-driver or hardware features. Missing evidence means unknown, not
incompatible.

## Test Only What Is Missing

Use existing tested project checks where possible. The [CPU](assets/cpu-smoke.py)
and [GPU](assets/gpu-smoke.py) probes check basic computation, not simulation,
rendering or scientific results. Read their `--help`; both require a new output
file. Running them on a cluster still needs allocation approval. Local mocks and
Mac emulation do not establish native Linux/GPU behavior.

Specify what needs testing, the command and inputs, expected outputs, resources,
attempt limit and conditional finish estimate. Use existing approval where it
covers the test; obtain missing approval before running. Keep heavy work off login
nodes. Do not change task, observations, model, precision or platform to force PASS.

Use `ris-containers` for an identified image problem. Otherwise report the result
and what remains untested. Keep failed results and stop repeating tests that add
no information. If a required cluster test cannot run, report the blockage rather
than declaring the setup verified. The full setup is verified only when every
required native check has passed.
