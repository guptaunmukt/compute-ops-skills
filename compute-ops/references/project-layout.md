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

These are example locations, not a required file list. Point to an existing test
record rather than creating another `qualification.json` when one already works.
Resolve paths from the declared project or route root, not the shell's current
directory. Add remote/storage paths only when needed. Keep defaults in
the existing launcher or configuration, and read YAML as data rather than shell code.

## Storage

Map only the locations used by the selected run. For each, identify its owner,
writer, required visibility, retention and verification method. Keep the source
and date of capacity or policy observations; a path alone establishes none of them.

| Role | Contract |
| --- | --- |
| Inputs and archives | Preserve originals; reuse their verified identities and locations |
| Active output | One admitted run owns writes; fresh runs get a new directory; resume has a separate ownership check |
| Retained results and records | Name the destination and the reader that verifies the result; keep records and analyses outside deleting mirrors |
| Scratch and caches | Disposable only within the owned scope; record where recoverable data are saved and what can be lost |

Check the intended filesystem and resolved parent before creating output. A
missing mount must not become a local directory with the same path. A path visible
on a login node is not proof that every allocated node can read it. Reuse the
launcher's existing checks; unresolved required access blocks the write, not a
read-only job-status request.

Check relevant free bytes, inode/quota limits and peak space when staged and final
copies coexist. Missing optional quota telemetry is unknown, not an automatic
reason to change resources or install tools. Do not copy another site's retention
period or capacity thresholds. Retained, backed up, immutable and verified mean
different things.

For each transfer, identify source, destination, direction and deletion scope,
including path aliases. Keep receipts, analyses, unrelated runs and archives out
of deletion-capable destinations. Copy success does not grant cleanup permission;
deletion needs an approved disposable-path scope. A failed transfer must not
delete the last recoverable copy under our control.

Final copying protects neither against node loss nor a force-kill before it runs.
Record the existing checkpoint/sync mechanism and last retained recovery point,
or the possible loss interval. Growing-file copies are provisional snapshots.
Verify a stable, attempt-matched output generation at the destination with the
project's existing roster/reader. Keep application, artifact and transfer results
separate, including when a failed diagnostic produces valid files. If those
guarantees are insufficient, report the gap rather than add a sync service or
promise recovery. Scratch retention after a site purge is not under our control.

## Records And Handoff

Keep generic templates with the skills and project adaptations with their project.
Record each adaptation's owner, source and test command. Review template updates
before applying them. Read only the selected profile.

For each test, record the image/build, launcher/profile, runtime/hardware, mode,
limits, evidence and date. Keep current access and scheduler observations separate
from reusable test results. Date the latest status and link it to its source;
do not create a new document for every poll.

Keep one authoritative location for each mutable fact; see
[record ownership](records.md#record-owners). The locator and latest summary point
to approval, attempt, scheduler and artifact evidence instead of duplicating it.
Keep prior approvals, uncertain submissions, failures and material decisions.
Only the authorized record owner persists a newly observed material event;
queries remain read-only, and unchanged polls need no new history file.

A handoff identifies the selected run/attempt, current operator, approval and
remaining allowance, record locations, output writer, unresolved facts and next
permitted action. Refer to existing records rather than copying a campaign's
history. Missing access or conflicting records call for a specific question and
a read-only stop, not a new ledger, guessed approval or broad storage search.

## Publication

A file being eligible for Git does not mean it is approved for publication.
`.gitignore` neither removes tracked files nor filters Docker contexts, archives
or uploads. List the files to export. Keep secrets out of path maps, command history,
images and model context; inspect only the environment fields needed. Follow the
project's Git approval rules and keep private audit history out of shared skills.

Sources: [Git ignore semantics](https://git-scm.com/docs/gitignore),
[Docker contexts](https://docs.docker.com/build/concepts/context/),
[RIS storage policy](https://washu.atlassian.net/wiki/spaces/RUD/pages/3403317300/Data%2BStorage%2BPlatform%2BPolicies).
