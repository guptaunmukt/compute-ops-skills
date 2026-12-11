"""Offline scheduler-to-record workflows, using synthetic identities and outputs."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_receipt import invoke, ok, put, show


SCHEDULER = Path(__file__).resolve().parents[1] / "scripts" / "scheduler.py"


def snapshot(tmp_path, backend, cluster, state):
    source = "squeue" if backend == "slurm" else "bjobs"
    output = (f"71|{state}|batch|None\n" if backend == "slurm" else
              f"JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n71|0|{state}|batch|-\n")
    capture = put(tmp_path, "capture.json", {
        "kind": "jobs", "backend": backend, "cluster": cluster,
        "selection": {"ids": ["71"]}, "observed_at": "2026-12-10T21:00:00Z",
        "commands": [{"source": source, "returncode": 0, "stdout": output,
                      "stderr": "", "error": None}],
    })
    return subprocess.run(
        [sys.executable, "-B", str(SCHEDULER), "jobs", "--backend", backend,
         "--cluster", cluster, "--ids", "71", "--input", str(capture), "--json"],
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": "", "PYTHONDONTWRITEBYTECODE": "1"},
    )


@pytest.mark.parametrize("backend,cluster,state", [
    ("slurm", "compute2", "RUNNING"), ("lsf", "compute1", "RUN"),
])
def test_query_observe_review_and_render_are_separate_steps(tmp_path, backend, cluster, state):
    experiment = tmp_path / "experiment.md"
    experiment.write_text("# Synthetic experiment\n")
    root = tmp_path / "record"
    request = put(tmp_path, "request.json", {
        "request_id": "check", "cluster": cluster, "members": ["seed-1"],
        "max_attempts": 1, "approval_ref": "approval:test-only",
        "workload_ref": "workload:synthetic", "experiment_ref": str(experiment),
    })
    ok(invoke(tmp_path, "init", root, request))
    ok(invoke(tmp_path, "reserve", root, "a1", "seed-1"))
    ok(invoke(tmp_path, "accept", root, "a1", "71"))
    before = (root / "receipt.json").read_bytes()
    queried = snapshot(tmp_path, backend, cluster, state)
    assert queried.returncode == 0, queried.stderr
    observed = json.loads(queried.stdout)
    assert observed["complete"] and observed["cluster"] == cluster
    assert observed["rows"][0]["job_id"] == "71"
    assert (root / "receipt.json").read_bytes() == before

    # The caller verifies the attempt binding; a query never writes a receipt.
    source = put(tmp_path, "observation.json", {
        "observed_at": observed["observed_at"], "status": observed["rows"][0]["status"],
        "eta": {"after_start_seconds": 3600, "basis": "Synthetic comparable job"},
    })
    ok(invoke(tmp_path, "observe", root, "a1", source))
    view = invoke(tmp_path, "ledger", root, "--timezone", "America/Chicago")
    assert view.returncode == 0, view.stderr
    assert "| No |" in view.stdout and "| Yes |" not in view.stdout
    assert state in view.stdout and "after start" in view.stdout
    assert f"]({experiment})" in view.stdout

    report = tmp_path / "review.md"
    report.write_text("# Post-run review\nExpected output was missing; failure diagnosed.\n")
    review = put(tmp_path, "review.json", {
        "request_id": "check", "attempt_id": "a1", "cluster": cluster, "job_id": "71",
        "review_id": "pass-1", "reviewed_at": "2026-12-10T22:00:00Z", "report_ref": str(report),
    })
    assert invoke(tmp_path, "review", root, "a1", review).returncode != 0
    ok(invoke(tmp_path, "resolve", root, "a1", "failed", str(report)))
    ok(invoke(tmp_path, "review", root, "a1", review))
    destination = tmp_path / "ledger.md"
    saved = invoke(tmp_path, "ledger", root, "--output", destination)
    assert saved.returncode == 0, saved.stderr
    assert destination.read_text() == saved.stdout
    assert "| Yes |" in saved.stdout
    assert hashlib.sha256(report.read_bytes()).hexdigest() in saved.stdout
    assert show(tmp_path, root)["request"]["max_attempts"] == 1
    remaining = invoke(tmp_path, "ledger", root, "--needs-review")
    assert remaining.returncode == 0 and "seed-1" not in remaining.stdout


def test_terminal_scheduler_poll_is_not_a_post_run_review(tmp_path):
    queried = snapshot(tmp_path, "slurm", "compute2", "COMPLETED")
    assert queried.returncode == 0
    result = json.loads(queried.stdout)
    assert result["rows"][0]["status"] == "COMPLETED"
    assert not any("analyzed" in key or "review" in key for key in result)
    assert not list(tmp_path.glob("**/receipt.json"))
