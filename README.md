# Compute Ops Skills

Agent skills for running containerized jobs on **WashU RIS Compute1 and Compute2**:
LSF and Docker on Compute1; Slurm and Apptainer on Compute2.

The skills use your project's existing launch scripts to submit and track jobs,
check compatibility, and investigate failures. Detailed checks live in separate
references, so a status request need not trigger a full project audit.

This is an independent project, not an official WashU RIS tool.

## Skills

| Skill | Use it for |
| --- | --- |
| [ris-compute](ris-compute/SKILL.md) | Project setup, job submission, attempt records, status and finish estimates |
| [ris-compatibility](ris-compatibility/SKILL.md) | Checking CPU, CUDA, simulator and rendering requirements |
| [ris-containers](ris-containers/SKILL.md) | Reviewing container recipes, build inputs and installed software |
| [ris-job-diagnostics](ris-job-diagnostics/SKILL.md) | Diagnosing access, scheduling, launch, application and output failures |

Support is currently specific to RIS. Using another cluster requires adapting
the scheduler, storage, container and account settings.

## Installation

For Codex, ask `$skill-installer` to install the four top-level `ris-*` folders
from a reviewed revision of this repository. Install them together: the skills
refer to one another, and the tests cover the collection.

For a manual installation from a local checkout, the current Codex user-level
location is `$HOME/.agents/skills`. Check your host's configured location first
if you already have these skills installed elsewhere; do not install duplicate
copies with the same names. From this repository root:

```bash
(
  set -eu
  destination="$HOME/.agents/skills"
  for skill in ris-compute ris-compatibility ris-containers ris-job-diagnostics; do
    if [ -e "$destination/$skill" ] || [ -L "$destination/$skill" ]; then
      printf 'Already installed: %s. Review the existing copy before updating.\n' "$skill" >&2
      exit 1
    fi
  done
  mkdir -p "$destination"
  for skill in ris-compute ris-compatibility ris-containers ris-job-diagnostics; do
    cp -R "$skill" "$destination/$skill"
  done
)
```

You still need to configure SSH, cluster access and your container environment.
See the [Codex skill documentation](https://learn.chatgpt.com/docs/build-skills)
for installation details. Other hosts may use different paths and invocation syntax.

## Usage

Example requests in Codex:

```text
Use $ris-compute to check these Compute2 job IDs and estimate their finish times.
Use $ris-compatibility to assess this workload for Compute1 before proposing a test.
Use $ris-containers to inspect this Dockerfile and its build context without building.
Use $ris-job-diagnostics to diagnose this failed job from its receipt and logs.
```

Include the cluster, project launcher and configuration, job IDs or record paths,
and what you want done. Accounts, queues, credentials, images, data and resource
limits come from your project. Check the current
[RIS documentation](https://washu.atlassian.net/wiki/spaces/RUD/overview) for site
policy; backend references link to the relevant pages.

## Helpers

- [receipt.py](ris-compute/scripts/receipt.py) records job attempts in local JSON
  files. It does not submit jobs, verify approval, enforce global resource limits
  or prevent concurrent application writers.
- [Compute1 payload](ris-compute/assets/compute1-job.bsub) and
  [Compute2 payload](ris-compute/assets/compute2-apptainer-job.sbatch) run commands
  inside approved allocations. They do not submit jobs or replace an existing
  project launcher.
- [CPU probe](ris-compatibility/assets/cpu-smoke.py) and
  [CUDA probe](ris-compatibility/assets/gpu-smoke.py) check small computations.
  They do not test your full application or renderer. The CUDA probe needs a
  suitable PyTorch/CUDA runtime and refuses CPU fallback.
- [Derivative container recipe](ris-containers/assets/derivative/Dockerfile)
  adds one reviewed payload to a pinned base image supplied by the caller.

Read each helper's usage and constraints before adapting it. The Python helpers
use Python 3.10+; receipt operations require a trusted POSIX filesystem. The job
templates use Bash. Instructions and templates are not a security sandbox or a
substitute for site access controls.

## Tests

The tests run receipt operations, CPU calculations and shell payloads in temporary
directories. Container, scheduler and CUDA calls use mocks or structural checks.
Once dependencies are installed, testing needs **no cluster credentials, Docker
daemon, GPU, simulator or network access**.

From the repository root on a POSIX system with Python 3.10+ and Bash:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m pytest
```

The GitHub Actions workflow runs this suite on Linux with Python 3.10 and 3.14.
Passing these tests does not verify cluster execution, simulation, rendering,
remote filesystem durability or scientific results. Test those with the actual
project setup and keep the results.

Keep project data, credentials, job receipts and private notes outside this
repository. Copy templates into a project when needed, and review updates rather
than overwriting a working adaptation.
