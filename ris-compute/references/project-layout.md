# Project Layout

If the cluster and job ID are known, check status without creating a project.
For setup, start with supplied paths and project instructions. Search likely
deployment locations once, then ask for any missing path.

New projects can keep reviewed recipes, jobs and tests in `compute/`, with private
paths, run records and staging in `.internal/compute/`. Use an existing layout
where one works. These folders are a convention, not a Docker or GitHub requirement;
create only what the project needs.

An optional `project.yaml` points to the files already used by the project:

```yaml
project: example
launchers:
  analysis: scripts/run_analysis.py
tests:
  launcher: tests/test_run_analysis.py
qualification: .internal/compute/qualification.json
```

Resolve project-relative paths from the chosen project root, not the shell's
current directory. Add remote/storage paths only when needed. Keep defaults in
the existing launcher or configuration, and read YAML as data rather than shell code.

Separate immutable inputs, owned active outputs, retained results and disposable
caches. Check that the intended remote filesystem is mounted before creating
directories; otherwise a write can silently go to local storage. Record staging
locations so cleanup does not require another search. Keep retained data outside
disposable scratch.

Keep generic templates with the skills and project adaptations with their project.
Record each adaptation's owner, source and test command. Review template updates
before applying them. Read only the selected profile.

For each test, record the image/build, launcher/profile, runtime/hardware, mode,
limits, evidence and date. Keep current access and scheduler observations separate
from reusable test results. Date the latest status and link it to its source;
do not create a new document for every poll.

A file being eligible for Git does not mean it is approved for publication.
`.gitignore` neither removes tracked files nor filters Docker contexts, archives
or uploads. List the files to export. Keep secrets out of path maps, command history,
images and model context; inspect only the environment fields needed. Follow the
project's Git approval rules and keep private audit history out of shared skills.

Sources: [Git ignore semantics](https://git-scm.com/docs/gitignore),
[Docker contexts](https://docs.docker.com/build/concepts/context/),
[RIS storage policy](https://washu.atlassian.net/wiki/spaces/RUD/pages/3403317300/Data%2BStorage%2BPlatform%2BPolicies).
