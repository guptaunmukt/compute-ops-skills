# Compute Ops Skills

One agent skill for running containerized jobs on **WashU RIS Compute1 and Compute2**:
LSF and Docker on Compute1; Slurm and Apptainer on Compute2.

Use ordinary requests to submit and track jobs, check resources, or investigate
failures. The skill uses your project's existing launch scripts and loads the
relevant guidance as needed. A status request should not trigger a project audit.

This is an independent project, not an official WashU RIS tool.

## What It Handles

| Request | Guidance |
| --- | --- |
| Job status, queues and GPUs | [Deterministic queries and inline tables](compute-ops/references/reporting.md) |
| Submissions and review history | [Job records and the project ledger](compute-ops/references/records.md) |
| CPU, CUDA, simulator or rendering suitability | [Compatibility](compute-ops/references/compatibility.md) |
| Container recipes and installed software | [Containers](compute-ops/references/containers.md) |
| Failed or incomplete runs | [Diagnostics](compute-ops/references/diagnostics.md) |

Support is currently specific to RIS. Using another cluster requires adapting
the scheduler, storage, container and account settings.

## Installation

For Codex, ask `$skill-installer` to install the `compute-ops` folder from a
reviewed revision of this repository. It is the only discoverable skill;
compatibility, containers and diagnostics are internal references, not separate
installations.

For a manual installation from a local checkout, the current Codex user-level
location is `$HOME/.agents/skills`. Check your host's configured location first
if you already have this skill installed elsewhere; do not install duplicate
copies with the same names. From this repository root, set `reviewed_ref` to the
commit or tag whose contents you reviewed. The archive uses that revision, not
dirty edits, ignored files or untracked files from your working directory:

```bash
(
  set -euo pipefail
  reviewed_ref="<reviewed-commit-or-tag>"
  destination="$HOME/.agents/skills"
  for skill in compute-ops ris-compute ris-compatibility ris-containers ris-job-diagnostics; do
    if [ -e "$destination/$skill" ] || [ -L "$destination/$skill" ]; then
      printf 'Existing registration: %s. Review and retire it before installing the replacement.\n' "$skill" >&2
      exit 1
    fi
  done
  mkdir -p "$destination"
  git archive --format=tar -- "$reviewed_ref" compute-ops | tar -xf - -C "$destination"
)
```

You still need to configure SSH, cluster access and your container environment.
See the [Codex skill documentation](https://learn.chatgpt.com/docs/build-skills)
for installation details. Other hosts may use different paths and invocation syntax.

When upgrading from the four `ris-*` skills, preserve any local edits and retire
those registrations after checking the replacement. Keep backups outside the
host's skill-discovery directories. Do not move or delete project job records.

## Usage

No skill name is needed in these requests:

```text
How are those jobs doing, and when should they finish?
Are any H100 GPUs available on Compute2?
Which finished runs have not been reviewed yet?
Why did this run fail?
Will this container work on Compute1? Don't build or submit anything.
```

Include the cluster, project launcher and configuration, job IDs or record paths,
and what you want done. Accounts, queues, credentials, images, data and resource
limits come from your project. Check the current
[RIS documentation](https://washu.atlassian.net/wiki/spaces/RUD/overview) for site
policy; backend references link to the relevant pages.

## Reports And Records

Submission replies include an inline job table with experiment/seed, state and
expected finish. Scheduler queries use deterministic helpers, with timestamps,
explicit unknowns and query-failure reporting. Free resources are not a guarantee
that a job is eligible to start.

Keep the ledger in the project, not inside this installed skill. Its Markdown
view is generated from canonical attempt records, including experiment links and
saved review references. **Analyzed** means a saved post-run review was registered
for that exact attempt. Failed-run diagnosis counts; a status poll, successful
exit or scientific claim does not. Additional reviews preserve earlier references.

## Helpers

- [receipt.py](compute-ops/scripts/receipt.py) records job attempts and reviews in local JSON
  files. It does not submit jobs, verify approval, enforce global resource limits
  or prevent concurrent application writers.
- [scheduler.py](compute-ops/scripts/scheduler.py) queries jobs, queues and GPUs
  read-only, or parses explicit saved captures. It renders tables or JSON; it does
  not mutate jobs or records.
- [Compute1 payload](compute-ops/assets/compute1-job.bsub) and
  [Compute2 payload](compute-ops/assets/compute2-apptainer-job.sbatch) run commands
  inside approved allocations. They do not submit jobs or replace an existing
  project launcher.
- [CPU probe](compute-ops/assets/cpu-smoke.py) and
  [CUDA probe](compute-ops/assets/gpu-smoke.py) check small computations.
  They do not test your full application or renderer. The CUDA probe needs a
  suitable PyTorch/CUDA runtime and refuses CPU fallback.
- [Derivative container recipe](compute-ops/assets/derivative/Dockerfile)
  adds one reviewed payload to a pinned base image supplied by the caller.

Read each helper's usage and constraints before adapting it. The Python helpers
use Python 3.10+; receipt operations require a trusted POSIX filesystem. The job
templates use Bash. Instructions and templates are not a security sandbox or a
substitute for site access controls.

## Payload Scope

The two starter payloads support non-interactive batch jobs. Terminal stdin (TTY)
is rejected before output creation; file/pipe input remains supported. This does
not restrict rendering, log inspection, or existing project-specific launchers.

They forward INT/TERM to their direct child and wait before finalization. Once
the child has exited, INT/TERM do not interrupt status/cleanup finalization.
Handling of descendants depends on the workload/container runtime; force-kills
cannot guarantee finalization. Check scheduler and artifact outcomes separately,
and qualify the selected native launch route before relying on it.

TODO: interactive terminal support, only when a project needs it. Prefer reusing
an existing, tested interactive launcher rather than expanding these templates.

## Tests

The tests run receipt operations, CPU calculations and shell payloads in temporary
directories. Container, scheduler and CUDA calls use mocks or structural checks.
The manual-installation tests also use local Git objects, without commits or refs.
Once dependencies are installed, testing needs **no cluster credentials, Docker
daemon, GPU, simulator or network access**.

From the repository root on a POSIX system with Python 3.10+, Bash and Git:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m pytest
```

The GitHub Actions workflow runs this suite on Linux with Python 3.10 and 3.14.
Passing these tests does not verify live scheduler formats, cluster execution, simulation, rendering,
remote filesystem durability or scientific results. Test those with the actual
project setup and keep the results.

Keep project data, credentials, job receipts and private notes outside this
repository. Copy templates into a project when needed, and review updates rather
than overwriting a working adaptation.
