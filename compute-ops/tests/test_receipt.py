"""Offline CLI contract tests; every mutable fixture lives below tmp_path."""

import errno
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "receipt.py"
REQUEST = {
    "request_id": "request-1",
    "cluster": "compute1",
    "members": ["one", "two"],
    "max_attempts": 3,
    "approval_ref": "approval:reviewed-envelope",
    "workload_ref": "workload:revision-1",
}


def invoke(tmp_path, *args):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *map(str, args)],
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )


def ok(result):
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return json.loads(result.stdout)


def error(result):
    assert result.returncode != 0, result.stdout
    assert result.stdout == ""
    payload = json.loads(result.stderr)
    assert payload["ok"] is False
    assert payload["error"]
    assert len(result.stderr) < 512
    return payload["error"]


def put(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def initialize(tmp_path, **changes):
    request = {**REQUEST, **changes}
    root = tmp_path / "receipt"
    result = ok(invoke(tmp_path, "init", root, put(tmp_path, "request.json", request)))
    assert result["attempts_used"] == 0
    assert result["remaining"] == request["max_attempts"]
    return root


def show(tmp_path, root):
    return ok(invoke(tmp_path, "show", root))


def reserve(tmp_path, root, attempt="a1", member="one", *extra):
    return ok(invoke(tmp_path, "reserve", root, attempt, member, *extra))


def observe(tmp_path, root, timestamp, status="running", **extra):
    path = put(tmp_path, "observation.json", {
        "observed_at": timestamp, "status": status, **extra,
    })
    return invoke(tmp_path, "observe", root, "a1", path)


def contend(tmp_path, commands):
    # Each independent CLI starts behind its own pipe gate, released as a batch.
    launcher = "import os,sys; sys.stdin.readline(); os.execv(sys.executable,[sys.executable,'-B',*sys.argv[1:]])"
    children = [subprocess.Popen(
        [sys.executable, "-B", "-c", launcher, str(SCRIPT), *map(str, command)],
        cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    ) for command in commands]
    try:
        for child in children:
            child.stdin.write("go\n")
            child.stdin.flush()
        results = []
        for child in children:
            stdout, stderr = child.communicate(timeout=15)
            results.append(subprocess.CompletedProcess(child.args, child.returncode, stdout, stderr))
        return results
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait()


def test_init_and_show_exact_small_record(tmp_path):
    root = initialize(tmp_path, resources_ref="resources:approved-profile")
    record = show(tmp_path, root)
    assert record == {
        "version": 1,
        "request": {**REQUEST, "resources_ref": "resources:approved-profile"},
        "attempts": [],
    }
    assert json.loads((root / "receipt.json").read_text()) == record
    assert [path.name for path in root.iterdir()] == ["receipt.json"]


def test_reservation_counts_uncertain_and_preserves_envelope(tmp_path):
    root = initialize(tmp_path, max_attempts=2)
    result = reserve(tmp_path, root)
    assert result["attempts_used"] == 1 and result["remaining"] == 1
    assert len(json.dumps(result)) < 256 and "request" not in result
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "reserve", root, "a2", "one"))
    error(invoke(tmp_path, "reserve", root, "a1", "two"))
    error(invoke(tmp_path, "reserve", root, "a2", "one", "--retry-of", "a1"))
    assert (root / "receipt.json").read_bytes() == before
    reserve(tmp_path, root, "a2", "two")
    record = show(tmp_path, root)
    assert record["request"] == {**REQUEST, "max_attempts": 2}
    assert record["attempts"][0] == {
        "attempt_id": "a1", "member": "one", "retry_of": None,
        "job_id": None, "resolution": None, "observation": None,
    }


def test_accept_is_immutable_and_idempotent(tmp_path):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123[7]"))
    before = (root / "receipt.json").read_bytes()
    ok(invoke(tmp_path, "accept", root, "a1", "123[7]"))
    error(invoke(tmp_path, "accept", root, "a1", "124[7]"))
    assert (root / "receipt.json").read_bytes() == before


@pytest.mark.parametrize("verdict", ["failed", "rejected"])
def test_retry_requires_latest_explicit_resolved_predecessor_and_never_refunds(tmp_path, verdict):
    root = initialize(tmp_path, max_attempts=3)
    reserve(tmp_path, root)
    if verdict == "failed":
        ok(invoke(tmp_path, "accept", root, "a1", "123"))
    ok(invoke(tmp_path, "resolve", root, "a1", verdict, "evidence:first"))
    error(invoke(tmp_path, "reserve", root, "a2", "one"))
    error(invoke(tmp_path, "reserve", root, "a2", "two", "--retry-of", "a1"))
    reserve(tmp_path, root, "a2", "one", "--retry-of", "a1")
    ok(invoke(tmp_path, "accept", root, "a2", "124"))
    ok(invoke(tmp_path, "resolve", root, "a2", "failed", "evidence:second"))
    error(invoke(tmp_path, "reserve", root, "a3", "one", "--retry-of", "a1"))
    reserve(tmp_path, root, "a3", "one", "--retry-of", "a2")
    ok(invoke(tmp_path, "resolve", root, "a3", "rejected", "evidence:third"))
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "reserve", root, "a4", "one", "--retry-of", "a3"))
    error(invoke(tmp_path, "reserve", root, "a4", "two"))
    error(invoke(tmp_path, "reserve", root, "a3", "one", "--retry-of", "a3"))
    assert (root / "receipt.json").read_bytes() == before
    assert len(show(tmp_path, root)["attempts"]) == 3


def test_success_and_resolution_cannot_be_rewritten_for_replay(tmp_path):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "10"))
    ok(invoke(tmp_path, "resolve", root, "a1", "success", "evidence:artifacts-and-finalization"))
    before = (root / "receipt.json").read_bytes()
    ok(invoke(tmp_path, "resolve", root, "a1", "success", "evidence:artifacts-and-finalization"))
    ok(invoke(tmp_path, "accept", root, "a1", "10"))
    for args in [
        ("resolve", root, "a1", "failed", "evidence:replacement"),
        ("resolve", root, "a1", "success", "evidence:replacement"),
        ("reserve", root, "a2", "one"),
        ("reserve", root, "a2", "one", "--retry-of", "a1"),
        ("reserve", root, "a1", "two"),
    ]:
        error(invoke(tmp_path, *args))
    assert (root / "receipt.json").read_bytes() == before


def test_rejected_cannot_acquire_an_accepted_identity(tmp_path):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "resolve", root, "a1", "rejected", "evidence:no-submission"))
    error(invoke(tmp_path, "accept", root, "a1", "123"))
    reserve(tmp_path, root, "a2", "two")
    ok(invoke(tmp_path, "accept", root, "a2", "124"))
    error(invoke(tmp_path, "resolve", root, "a2", "rejected", "evidence:contradiction"))


@pytest.mark.parametrize("verdict", ["success", "failed"])
def test_uncertain_reservation_cannot_resolve_as_an_accepted_job_or_unlock_retry(tmp_path, verdict):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "resolve", root, "a1", verdict, "evidence:generic-label"))
    assert (root / "receipt.json").read_bytes() == before
    error(invoke(tmp_path, "reserve", root, "a2", "one", "--retry-of", "a1"))
    assert len(show(tmp_path, root)["attempts"]) == 1
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    ok(invoke(tmp_path, "resolve", root, "a1", verdict, "evidence:verified-outcome"))


def test_observation_is_not_authority_or_success_and_stale_is_ignored(tmp_path):
    root = initialize(tmp_path, max_attempts=1)
    reserve(tmp_path, root)
    assert ok(observe(tmp_path, root, "2026-12-09T14:00:00-06:00", "exit 0"))["updated"] is True
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    before = (root / "receipt.json").read_bytes()
    assert ok(observe(tmp_path, root, "2026-12-09T19:59:59Z", "unknown"))["updated"] is False
    assert ok(observe(tmp_path, root, "2026-12-09T20:00:00+00:00", "success"))["updated"] is False
    assert (root / "receipt.json").read_bytes() == before
    record = show(tmp_path, root)
    assert record["attempts"][0]["job_id"] == "123"
    assert record["attempts"][0]["resolution"] is None
    assert record["request"] == {**REQUEST, "max_attempts": 1}
    error(invoke(tmp_path, "reserve", root, "a2", "one", "--retry-of", "a1"))
    error(invoke(tmp_path, "reserve", root, "a2", "two"))
    assert ok(observe(tmp_path, root, "2026-12-09T20:00:01Z", "done", evidence_ref="evidence:poll"))["updated"] is True
    assert show(tmp_path, root)["attempts"][0]["resolution"] is None


@pytest.mark.parametrize("field,value", [
    ("request_id", "../escape"), ("request_id", ""), ("request_id", "x" * 65),
    ("cluster", "other"), ("cluster", True),
    ("members", []), ("members", "one"), ("members", ["one", "one"]),
    ("members", ["../bad"]), ("members", ["bad/name"]), ("members", [True]),
    ("members", ["."]), ("members", ["a\nb"]), ("members", ["caf\u00e9"]),
    ("members", [f"m{i}" for i in range(257)]),
    ("max_attempts", 0), ("max_attempts", -1), ("max_attempts", True),
    ("max_attempts", 1.5), ("max_attempts", "2"), ("max_attempts", 257),
    ("approval_ref", ""), ("approval_ref", "   "), ("approval_ref", None),
    ("approval_ref", "x" * 1025), ("workload_ref", {}), ("workload_ref", "a\nb"),
    ("resources_ref", {}), ("resources_ref", ""), ("resources", {"cpus": 2}),
    ("surprise", "no"),
])
def test_invalid_request_has_no_filesystem_side_effects(tmp_path, field, value):
    root = tmp_path / "receipt"
    source = put(tmp_path, "request.json", {**REQUEST, field: value})
    error(invoke(tmp_path, "init", root, source))
    assert not root.exists()


@pytest.mark.parametrize("field", list(REQUEST))
def test_missing_request_fields_rejected(tmp_path, field):
    request = {key: value for key, value in REQUEST.items() if key != field}
    error(invoke(tmp_path, "init", tmp_path / "receipt", put(tmp_path, "request.json", request)))
    assert not (tmp_path / "receipt").exists()


@pytest.mark.parametrize("raw", [
    "{", "[]", "null", '{"request_id":"x","request_id":"y"}',
    '{"x":NaN}', '{"x":Infinity}', "[" * 2000 + "]" * 2000,
    " " * 16385, b"\xff",
], ids=["syntax", "array", "null", "duplicate-key", "nan", "infinity", "deep", "oversized", "encoding"])
def test_malformed_or_unbounded_input_rejected(tmp_path, raw):
    source = tmp_path / "request.json"
    source.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    error(invoke(tmp_path, "init", tmp_path / "receipt", source))
    assert not (tmp_path / "receipt").exists()


@pytest.mark.parametrize("change", [
    {"observed_at": "2026-12-09T12:00:00"}, {"observed_at": "2026-12-09"},
    {"observed_at": "yesterday"}, {"observed_at": "2026-02-30T12:00:00Z"},
    {"observed_at": 7}, {"status": ""}, {"status": 0}, {"status": "x" * 1025},
    {"evidence_ref": ""}, {"job_id": "overwrite"}, {"max_attempts": 100},
    {"approval_ref": "replacement"}, {"resolution": {"status": "success"}},
])
def test_invalid_observations_cannot_modify_record(tmp_path, change):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    before = (root / "receipt.json").read_bytes()
    payload = {"observed_at": "2026-12-09T20:00:00Z", "status": "running", **change}
    error(invoke(tmp_path, "observe", root, "a1", put(tmp_path, "observe.json", payload)))
    assert (root / "receipt.json").read_bytes() == before


@pytest.mark.parametrize("args", [
    ("reserve", "../bad", "one"), ("reserve", "a2", "missing"),
    ("reserve", "a2", "two", "--retry-of", "missing"),
    ("accept", "a1", ""), ("accept", "a1", "a b"), ("accept", "a1", "x" * 129),
    ("resolve", "a1", "success", ""), ("resolve", "a1", "failed", "  "),
    ("resolve", "a1", "rejected", ""),
    ("resolve", "a1", "failed", "x" * 1025), ("resolve", "a1", "unknown", "evidence:x"),
    ("accept", "missing", "123"), ("resolve", "missing", "failed", "evidence:x"),
])
def test_invalid_mutations_leave_record_unchanged(tmp_path, args):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, args[0], root, *args[1:]))
    assert (root / "receipt.json").read_bytes() == before
    assert not (root / ".lock").exists()


def test_init_never_overwrites_or_makes_parent_directories(tmp_path):
    root = initialize(tmp_path)
    source = tmp_path / "request.json"
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "init", root, source))
    assert (root / "receipt.json").read_bytes() == before
    empty = tmp_path / "empty"
    empty.mkdir()
    error(invoke(tmp_path, "init", empty, source))
    assert list(empty.iterdir()) == []
    output = tmp_path / "output"
    output.write_text("do not overwrite")
    error(invoke(tmp_path, "init", output, source))
    assert output.read_text() == "do not overwrite"
    error(invoke(tmp_path, "init", tmp_path / "missing" / "receipt", source))
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("target", ["root", "state", "dangling-state"])
def test_symlinks_are_rejected_without_touching_target(tmp_path, target):
    root = initialize(tmp_path)
    state = root / "receipt.json"
    original = state.read_bytes()
    if target == "root":
        alias = tmp_path / "alias"
        alias.symlink_to(root, target_is_directory=True)
        error(invoke(tmp_path, "init", alias, tmp_path / "request.json"))
        root_arg = str(alias) + "/"
    else:
        outside = tmp_path / "outside.json"
        state.rename(outside)
        state.symlink_to(outside if target == "state" else tmp_path / "absent.json")
        root_arg = root
    error(invoke(tmp_path, "show", root_arg))
    error(invoke(tmp_path, "reserve", root_arg, "a1", "one"))
    retained = state if target == "root" else outside
    assert retained.read_bytes() == original
    assert not (root / ".lock").exists()


@pytest.mark.parametrize("kind", ["directory", "file", "symlink"])
def test_busy_or_stale_lock_is_never_broken_and_readers_are_lockfree(tmp_path, kind):
    root = initialize(tmp_path)
    lock = root / ".lock"
    if kind == "directory":
        lock.mkdir()
    elif kind == "file":
        lock.write_text("stale is not permission")
    else:
        lock.symlink_to(tmp_path / "absent")
    before = (root / "receipt.json").read_bytes()
    assert "busy" in error(invoke(tmp_path, "reserve", root, "a1", "one")).lower()
    assert show(tmp_path, root)["attempts"] == []
    assert lock.exists() or lock.is_symlink()
    assert (root / "receipt.json").read_bytes() == before


@pytest.mark.parametrize("raw", ["{", "{}", "[]", '{"version":99}', " " * (1048576 + 1)],
                         ids=["syntax", "empty", "array", "version", "oversized"])
def test_corrupt_or_oversized_state_fails_closed(tmp_path, raw):
    root = initialize(tmp_path)
    state = root / "receipt.json"
    state.write_text(raw)
    error(invoke(tmp_path, "show", root))
    error(invoke(tmp_path, "reserve", root, "a1", "one"))
    assert state.read_text() == raw
    assert not (root / ".lock").exists()


def test_nonregular_input_does_not_block(tmp_path):
    fifo = tmp_path / "request.fifo"
    os.mkfifo(fifo)
    error(invoke(tmp_path, "init", tmp_path / "receipt", fifo))
    assert not (tmp_path / "receipt").exists()


@pytest.mark.parametrize("race", ["cap", "member", "attempt"])
def test_competing_subprocess_reservations_have_exactly_one_winner(tmp_path, race):
    root = initialize(tmp_path, members=[f"m{i}" for i in range(8)], max_attempts=1 if race == "cap" else 8)
    commands = [("reserve", root, "same" if race == "attempt" else f"a{i}", "m0" if race == "member" else f"m{i}") for i in range(8)]
    results = contend(tmp_path, commands)
    assert sum(result.returncode == 0 for result in results) == 1
    for result in results:
        (ok if result.returncode == 0 else error)(result)
    assert len(show(tmp_path, root)["attempts"]) == 1
    assert not (root / ".lock").exists()


def test_competing_initializers_have_exactly_one_winner(tmp_path):
    root = tmp_path / "receipt"
    source = put(tmp_path, "request.json", REQUEST)
    results = contend(tmp_path, [("init", root, source)] * 8)
    assert sum(result.returncode == 0 for result in results) == 1
    for result in results:
        (ok if result.returncode == 0 else error)(result)
    assert show(tmp_path, root)["request"] == REQUEST


def test_lockfree_reader_never_sees_partial_writes_from_real_writer_process(tmp_path):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    code = """
import json, pathlib, subprocess, sys
script, root, source = sys.argv[1:]
for i in range(30):
    pathlib.Path(source).write_text(json.dumps({"observed_at": f"2026-12-09T20:00:{i:02d}Z", "status": "x" * 1024}))
    result = subprocess.run([sys.executable, "-B", script, "observe", root, "a1", source], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
print("30 updates")
"""
    child = subprocess.Popen(
        [sys.executable, "-B", "-c", code, str(SCRIPT), str(root), str(tmp_path / "observe.json")],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    reads = 0
    observed = set()
    deadline = time.monotonic() + 20
    try:
        while child.poll() is None:
            assert time.monotonic() < deadline, "writer timed out"
            record = json.loads((root / "receipt.json").read_bytes())
            assert record["request"] == REQUEST
            assert len(record["attempts"]) == 1
            assert record["attempts"][0]["job_id"] == "123"
            latest = record["attempts"][0]["observation"]
            if latest:
                observed.add(latest["observed_at"])
            reads += 1
        stdout, stderr = child.communicate(timeout=5)
        assert child.returncode == 0, stderr
        assert stdout == "30 updates\n"
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    assert reads > 30
    assert len(observed) > 1
    assert show(tmp_path, root)["attempts"][0]["observation"]["observed_at"] == "2026-12-09T20:00:29Z"
    assert sorted(path.name for path in root.iterdir()) == ["receipt.json"]


def test_unknown_cli_and_missing_arguments_are_short_json_errors(tmp_path):
    error(invoke(tmp_path, "submit"))
    error(invoke(tmp_path, "reserve"))


def test_reference_text_is_never_executed(tmp_path):
    marker = tmp_path / "must-not-exist"
    root = initialize(tmp_path, workload_ref=f"$(touch {marker})")
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    ok(invoke(tmp_path, "resolve", root, "a1", "failed", f"$(touch {marker})"))
    assert not marker.exists()


@pytest.fixture
def helper(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("receipt_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("symlink", [False, True])
def test_exclusive_temporary_collision_never_deletes_unowned_file(tmp_path, monkeypatch, capsys, helper, symlink):
    root = initialize(tmp_path)
    before = (root / "receipt.json").read_bytes()
    collision = root / ".receipt-collision.tmp"
    if symlink:
        target = tmp_path / "untouched"
        target.write_text("retain")
        collision.symlink_to(target)
    else:
        collision.write_text("retain")
    monkeypatch.setattr(helper.uuid, "uuid4", lambda: SimpleNamespace(hex="collision"))
    assert helper.main(["reserve", str(root), "a1", "one"]) == 2
    assert collision.exists(), "failed exclusive creation must not unlink a pre-existing path"
    assert collision.read_text() == "retain"
    assert collision.is_symlink() == symlink
    assert (root / "receipt.json").read_bytes() == before
    assert not (root / ".lock").exists()
    assert json.loads(capsys.readouterr().err)["ok"] is False


def test_atomic_replace_failure_preserves_prior_record_and_releases_owned_lock(tmp_path, monkeypatch, capsys, helper):
    root = initialize(tmp_path)
    before = (root / "receipt.json").read_bytes()

    def fail_replace(*args, **kwargs):
        raise OSError("injected rename failure")

    monkeypatch.setattr(helper.os, "replace", fail_replace)
    assert helper.main(["reserve", str(root), "a1", "one"]) == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False
    assert (root / "receipt.json").read_bytes() == before
    assert [path.name for path in root.iterdir()] == ["receipt.json"]


def test_actual_overlapping_writer_is_busy_while_readers_remain_lockfree(tmp_path):
    root = initialize(tmp_path)
    ready = tmp_path / "writer-ready"
    code = """
import importlib.util, pathlib, sys
sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent))
spec = importlib.util.spec_from_file_location("receipt", sys.argv[1])
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
original = helper.mutate
def held_mutation(args, record):
    pathlib.Path(sys.argv[3]).write_text("lock held")
    sys.stdin.readline()
    return original(args, record)
helper.mutate = held_mutation
raise SystemExit(helper.main(["reserve", sys.argv[2], "held", "one"]))
"""
    child = subprocess.Popen(
        [sys.executable, "-B", "-c", code, str(SCRIPT), str(root), str(ready)],
        cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert child.poll() is None, child.communicate()
            assert time.monotonic() < deadline
            time.sleep(0.005)
        assert (root / ".lock").is_dir()
        assert "busy" in error(invoke(tmp_path, "reserve", root, "competing", "two"))
        assert show(tmp_path, root)["attempts"] == []
        stdout, stderr = child.communicate("release\n", timeout=10)
        assert child.returncode == 0, stderr
        assert json.loads(stdout)["attempts_used"] == 1
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    assert show(tmp_path, root)["attempts"][0]["attempt_id"] == "held"
    assert not (root / ".lock").exists()


@pytest.mark.parametrize("kind", [
    "bool-version", "attempts-object", "over-cap", "duplicate", "unknown-member",
    "missing-identity", "missing-predecessor", "accepted-rejected", "empty-evidence",
    "naive-observation", "successful-predecessor", "unresolved-predecessor",
    "unaccepted-success", "unaccepted-failed",
])
def test_semantically_corrupt_record_fails_closed(tmp_path, kind):
    root = initialize(tmp_path, max_attempts=1 if kind == "over-cap" else 3)
    reserve(tmp_path, root)
    record = show(tmp_path, root)
    attempt = record["attempts"][0]
    if kind == "bool-version":
        record["version"] = True
    elif kind == "attempts-object":
        record["attempts"] = {}
    elif kind in ("over-cap", "duplicate"):
        record["attempts"].append(dict(attempt))
    elif kind == "unknown-member":
        attempt["member"] = "not-requested"
    elif kind == "missing-identity":
        del attempt["job_id"]
    elif kind == "missing-predecessor":
        attempt["retry_of"] = "nonexistent"
    elif kind == "accepted-rejected":
        attempt.update(job_id="123", resolution={"status": "rejected", "evidence_ref": "evidence:x"})
    elif kind == "empty-evidence":
        attempt["resolution"] = {"status": "failed", "evidence_ref": ""}
    elif kind == "naive-observation":
        attempt["observation"] = {"observed_at": "2026-12-09T20:00:00", "status": "unknown"}
    elif kind.startswith("unaccepted-"):
        attempt["resolution"] = {"status": kind.split("-")[1], "evidence_ref": "evidence:generic-label"}
    else:
        retry = {**attempt, "attempt_id": "a2", "retry_of": "a1"}
        if kind == "successful-predecessor":
            attempt["job_id"] = "123"
            attempt["resolution"] = {"status": "success", "evidence_ref": "evidence:success"}
        record["attempts"].append(retry)
    state = root / "receipt.json"
    state.write_text(json.dumps(record))
    before = state.read_bytes()
    error(invoke(tmp_path, "show", root))
    error(invoke(tmp_path, "reserve", root, "later", "two"))
    assert state.read_bytes() == before
    assert not (root / ".lock").exists()


def test_compute2_and_positive_limits_are_supported(tmp_path):
    root = initialize(tmp_path, cluster="compute2", max_attempts=256,
                      members=[f"m{i}" for i in range(256)])
    assert reserve(tmp_path, root, "last-member", "m255")["remaining"] == 255


@pytest.mark.parametrize("failure", ["file", "directory"])
def test_fsync_failure_retains_published_attempt_and_lock_without_refund(tmp_path, monkeypatch, capsys, helper, failure):
    root = initialize(tmp_path, max_attempts=1)
    original = helper.os.fsync
    calls = []

    def sync(descriptor):
        kind = "directory" if helper.stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file"
        calls.append(kind)
        if kind == failure:
            raise OSError("injected fsync failure")
        original(descriptor)

    monkeypatch.setattr(helper.os, "fsync", sync)
    assert helper.main(["reserve", str(root), "a1", "one"]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert json.loads(output.err)["uncertain"] is True
    assert calls == (["file"] if failure == "file" else ["file", "directory"])
    assert (root / ".lock").is_dir()
    record = show(tmp_path, root)
    assert len(record["attempts"]) == 1
    assert record["attempts"][0]["attempt_id"] == "a1"
    assert record["request"]["max_attempts"] == 1
    assert "busy" in error(invoke(tmp_path, "reserve", root, "a2", "two"))
    assert "busy" in error(invoke(tmp_path, "reserve", root, "a1", "one"))
    assert sorted(path.name for path in root.iterdir()) == [".lock", "receipt.json"]


def test_optional_experiment_and_eta_preserve_request_and_stale_observation(tmp_path):
    root = initialize(tmp_path, experiment_ref="experiments/choice.md")
    reserve(tmp_path, root)
    estimate = {"finish_at": "2026-12-10T22:00:00Z", "basis": "measured throughput"}
    assert ok(observe(tmp_path, root, "2026-12-10T20:00:00Z", "RUN", eta=estimate))["updated"]
    before = (root / "receipt.json").read_bytes()
    assert not ok(observe(tmp_path, root, "2026-12-10T19:00:00Z", "DONE", eta=None))["updated"]
    assert not ok(observe(tmp_path, root, "2026-12-10T20:00:00Z", "DONE", eta=None))["updated"]
    assert (root / "receipt.json").read_bytes() == before
    record = show(tmp_path, root)
    assert record["request"]["experiment_ref"] == "experiments/choice.md"
    assert record["attempts"][0]["observation"]["eta"] == estimate
    assert record["attempts"][0]["resolution"] is None


@pytest.mark.parametrize("estimate", [
    {}, {"finish_at": "2026-12-10T22:00:00", "basis": "measured"},
    {"finish_at": "2026-12-10T22:00:00Z", "basis": ""},
    {"finish_at": "2026-12-10T22:00:00Z", "finish_by": "2026-12-10T21:00:00Z", "basis": "measured"},
    {"after_start_seconds": True, "basis": "measured"},
    {"after_start_seconds": 0, "basis": "measured"},
    {"after_start_seconds": 1, "finish_at": "2026-12-10T22:00:00Z", "basis": "measured"},
    {"after_start_seconds": 1, "walltime": 5, "basis": "measured"},
])
def test_invalid_eta_never_changes_receipt(tmp_path, estimate):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    before = (root / "receipt.json").read_bytes()
    error(observe(tmp_path, root, "2026-12-10T20:00:00Z", eta=estimate))
    assert (root / "receipt.json").read_bytes() == before


@pytest.mark.parametrize("reference", [None, "", " ", "x" * 1025, "x\ny", {}])
def test_invalid_experiment_reference_cannot_create_root(tmp_path, reference):
    root = tmp_path / "receipt"
    source = put(tmp_path, "request.json", {**REQUEST, "experiment_ref": reference})
    error(invoke(tmp_path, "init", root, source))
    assert not root.exists()


@pytest.mark.parametrize("failure", ["file", "directory"])
def test_coupled_fsync_and_temp_unlink_fault_cannot_mask_uncertainty_or_release_barrier(tmp_path, monkeypatch, capsys, helper, failure):
    root = initialize(tmp_path, max_attempts=2)
    original_sync, original_unlink = helper.os.fsync, helper.os.unlink
    unlink_calls = []

    def sync(descriptor):
        kind = "directory" if helper.stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file"
        if kind == failure:
            raise OSError(errno.EIO, "injected fsync failure")
        original_sync(descriptor)

    def unlink(path, *args, **kwargs):
        if str(path).startswith(".receipt-"):
            unlink_calls.append(path)
            raise OSError(errno.EIO, "injected temporary unlink failure")
        return original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as faults:
        faults.setattr(helper.os, "fsync", sync)
        faults.setattr(helper.os, "unlink", unlink)
        assert helper.main(["reserve", str(root), "a1", "one"]) == 2
    output = capsys.readouterr()
    first_error = json.loads(output.err)
    first_record = show(tmp_path, root)
    lock_retained = (root / ".lock").is_dir()
    second = invoke(tmp_path, "reserve", root, "a2", "two")
    assert first_error.get("uncertain") is True, {
        "first_error": first_error, "lock_retained": lock_retained,
        "second_exit": second.returncode, "second_stdout": second.stdout,
    }
    assert output.out == ""
    assert "published mutation uncertain" in first_error["error"]
    assert lock_retained
    assert unlink_calls == []
    assert [a["attempt_id"] for a in first_record["attempts"]] == ["a1"]
    assert "busy" in error(second)
    assert show(tmp_path, root) == first_record


@pytest.mark.parametrize("symlink", [False, True])
def test_published_temp_name_replacement_is_not_owned_cleanup(tmp_path, monkeypatch, capsys, helper, symlink):
    root = initialize(tmp_path)
    replacement = root / ".receipt-reused.tmp"
    target = tmp_path / "unowned-target"
    target.write_text("retain replacement")
    original = helper.os.replace

    def publish_and_reuse(source, destination, *args, **kwargs):
        original(source, destination, *args, **kwargs)
        if symlink:
            replacement.symlink_to(target)
        else:
            replacement.write_text("retain replacement")

    monkeypatch.setattr(helper.uuid, "uuid4", lambda: SimpleNamespace(hex="reused"))
    monkeypatch.setattr(helper.os, "replace", publish_and_reuse)
    assert helper.main(["reserve", str(root), "a1", "one"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out)["attempts_used"] == 1
    assert replacement.exists(), "publication ended ownership of the old temporary name"
    assert replacement.read_text() == target.read_text() == "retain replacement"
    assert replacement.is_symlink() == symlink
    assert not (root / ".lock").exists()
    assert len(show(tmp_path, root)["attempts"]) == 1


def test_changed_operations_sync_file_and_directory_once_but_readers_and_noops_do_not(tmp_path, monkeypatch, capsys, helper):
    root = tmp_path / "receipt"
    source = put(tmp_path, "request.json", REQUEST)
    snapshot = put(tmp_path, "observation.json", {"observed_at": "2026-12-09T20:00:00Z", "status": "done"})
    original = helper.os.fsync
    calls = []

    def sync(descriptor):
        calls.append("directory" if helper.stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file")
        original(descriptor)

    monkeypatch.setattr(helper.os, "fsync", sync)
    changes = [
        ["init", str(root), str(source)], ["reserve", str(root), "a1", "one"],
        ["accept", str(root), "a1", "123"],
        ["resolve", str(root), "a1", "success", "evidence:verified"],
        ["observe", str(root), "a1", str(snapshot)],
    ]
    for command in changes:
        calls.clear()
        assert helper.main(command) == 0
        assert calls == ["file", "directory"]
    for command in [*changes[2:], ["show", str(root)]]:
        calls.clear()
        assert helper.main(command) == 0
        assert calls == []
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("selected", [["a2"], ["a3", "a1"]])
def test_show_attempt_selection_is_compact_but_counts_the_whole_campaign(tmp_path, selected):
    root = initialize(tmp_path, max_attempts=4, approval_ref="approval:" + "a" * 1000,
                      workload_ref="workload:" + "w" * 1000, resources_ref="resources:" + "r" * 1000)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123"))
    ok(invoke(tmp_path, "resolve", root, "a1", "failed", "evidence:verified-failure"))
    reserve(tmp_path, root, "a2", "one", "--retry-of", "a1")
    ok(invoke(tmp_path, "accept", root, "a2", "124"))
    reserve(tmp_path, root, "a3", "two")
    full = show(tmp_path, root)
    flags = [argument for attempt in selected for argument in ("--attempt", attempt)]
    result = invoke(tmp_path, "show", root, *flags)
    assert ok(result) == {
        "request_id": REQUEST["request_id"], "cluster": REQUEST["cluster"],
        "attempts": [next(a for a in full["attempts"] if a["attempt_id"] == name) for name in selected],
        "attempts_used": 3, "remaining": 1,
    }
    assert len(result.stdout) < 1000
    for field in ("approval_ref", "workload_ref", "resources_ref", "members", "max_attempts"):
        assert field not in result.stdout
    assert show(tmp_path, root) == full


@pytest.mark.parametrize("selected,reason", [
    (["a1", "missing"], "unknown"), (["missing", "a1"], "unknown"),
    (["a1", "a1"], "duplicate"), (["missing", "missing"], "duplicate"),
])
def test_show_attempt_selection_rejects_unknown_or_duplicate_ids_without_partial_output(tmp_path, selected, reason):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    (root / ".lock").mkdir()
    before = (root / "receipt.json").read_bytes()
    flags = [argument for attempt in selected for argument in ("--attempt", attempt)]
    assert reason in error(invoke(tmp_path, "show", root, *flags)).lower()
    assert (root / "receipt.json").read_bytes() == before
    assert sorted(path.name for path in root.iterdir()) == [".lock", "receipt.json"]


def test_show_attempt_selection_reads_once_and_never_locks_or_writes(tmp_path, monkeypatch, capsys, helper):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    reserve(tmp_path, root, "a2", "two")
    (root / ".lock").mkdir()
    state = root / "receipt.json"
    before, before_stat = state.read_bytes(), state.stat()
    original_read, original_open = helper.read_json, helper.os.open
    reads = []

    def read(*args, **kwargs):
        reads.append(args[0])
        return original_read(*args, **kwargs)

    def open_readonly(path, flags, *args, **kwargs):
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        return original_open(path, flags, *args, **kwargs)

    def mutation_forbidden(*args, **kwargs):
        pytest.fail("selected show must not lock, write, replace, remove, or sync")

    monkeypatch.setattr(helper, "read_json", read)
    monkeypatch.setattr(helper.os, "open", open_readonly)
    for name in ("mkdir", "rmdir", "replace", "unlink", "fsync"):
        monkeypatch.setattr(helper.os, name, mutation_forbidden)
    assert helper.main(["show", str(root), "--attempt", "a2", "--attempt", "a1"]) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert [a["attempt_id"] for a in json.loads(output.out)["attempts"]] == ["a2", "a1"]
    assert reads == ["receipt.json"]
    assert state.read_bytes() == before
    assert (state.stat().st_ino, state.stat().st_mtime_ns) == (before_stat.st_ino, before_stat.st_mtime_ns)
    assert sorted(path.name for path in root.iterdir()) == [".lock", "receipt.json"]
