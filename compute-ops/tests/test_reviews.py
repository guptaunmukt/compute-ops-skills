"""Synthetic local receipts/reports only; no scheduler or network actions."""

import hashlib
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from test_receipt import (
    REQUEST, error as receipt_error, helper, initialize, invoke, observe, ok, put, reserve, show,
)


def error(result):
    message = receipt_error(result)
    assert "invalid choice" not in message, "the intended command must perform validation"
    return message


def terminal(tmp_path, status="failed", **request):
    root = initialize(tmp_path, **request)
    reserve(tmp_path, root)
    ok(invoke(tmp_path, "accept", root, "a1", "123[7]"))
    ok(invoke(tmp_path, "resolve", root, "a1", status, "evidence:verified-finalization"))
    return root


def review_input(tmp_path, **changes):
    report = tmp_path / "report.md"
    if not report.exists():
        report.write_text("# Diagnosis\nSaved failure diagnosis with output evidence.\n", encoding="utf-8")
    return put(tmp_path, "review.json", {
        "request_id": REQUEST["request_id"], "attempt_id": "a1", "cluster": "compute1",
        "job_id": "123[7]", "review_id": "review-1", "reviewed_at": "2026-12-10T21:00:00Z",
        "report_ref": str(report), **changes,
    })


def register(tmp_path, root, **changes):
    return invoke(tmp_path, "review", root, "a1", review_input(tmp_path, **changes))


def ledger(tmp_path, *args):
    result = invoke(tmp_path, "ledger", *args)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout.startswith("<!-- compute-ops ledger v1 -->\n")
    return result.stdout


@pytest.mark.parametrize("outcome", ["failed", "success"])
def test_review_registers_saved_hash_metadata_without_changing_authority(tmp_path, outcome):
    root = terminal(tmp_path, outcome)
    before = show(tmp_path, root)
    result = ok(register(tmp_path, root))
    assert result == {"ok": True, "command": "review", "attempts_used": 1, "remaining": 2, "updated": True}
    record = show(tmp_path, root)
    attempt = record["attempts"][0]
    assert {key: value for key, value in attempt.items() if key != "reviews"} == before["attempts"][0]
    assert record["request"] == before["request"]
    assert "analyzed" not in attempt
    report = tmp_path / "report.md"
    assert attempt["reviews"] == [{
        **json.loads((tmp_path / "review.json").read_text()),
        "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
        "report_bytes": report.stat().st_size,
    }]
    assert "Saved failure diagnosis" not in (root / "receipt.json").read_text()
    assert "| Yes |" in ledger(tmp_path, root)
    assert f"]({report})" in ledger(tmp_path, root)


def test_review_idempotence_rehashes_and_rejects_changed_content_or_metadata(tmp_path):
    root = terminal(tmp_path)
    ok(register(tmp_path, root))
    before, before_stat = (root / "receipt.json").read_bytes(), (root / "receipt.json").stat()
    assert not ok(register(tmp_path, root))["updated"]
    assert (root / "receipt.json").stat().st_ino == before_stat.st_ino
    error(register(tmp_path, root, reviewed_at="2026-12-10T22:00:00Z"))
    (tmp_path / "report.md").write_text("different report")
    error(register(tmp_path, root))
    (tmp_path / "report.md").write_text("")
    error(register(tmp_path, root))
    assert (root / "receipt.json").read_bytes() == before
    assert not (root / ".lock").exists()


def test_extra_review_passes_are_bounded_metadata_and_id_scope_is_whole_request(tmp_path):
    root = terminal(tmp_path)
    ok(register(tmp_path, root))
    reserve(tmp_path, root, "a2", "one", "--retry-of", "a1")
    ok(invoke(tmp_path, "accept", root, "a2", "124[7]"))
    ok(invoke(tmp_path, "resolve", root, "a2", "failed", "evidence:second"))
    source = review_input(tmp_path, attempt_id="a2", job_id="124[7]")
    error(invoke(tmp_path, "review", root, "a2", source))
    for index in range(2, 17):
        ok(register(tmp_path, root, review_id=f"review-{index}"))
    before = (root / "receipt.json").read_bytes()
    assert not ok(register(tmp_path, root, review_id="review-16"))["updated"]
    error(register(tmp_path, root, review_id="review-17"))
    assert (root / "receipt.json").read_bytes() == before
    assert len(show(tmp_path, root)["attempts"][0]["reviews"]) == 16
    assert len(before) < 16384
    view = ledger(tmp_path, root)
    assert "review-1" in view and "review-16" in view
    assert "| No |" in view and "| Yes |" in view


@pytest.mark.parametrize("changes", [
    {"request_id": "other"}, {"attempt_id": "a2"}, {"cluster": "compute2"},
    {"job_id": "123"}, {"job_id": "123[8]"}, {"review_id": "../bad"},
    {"reviewed_at": "2026-12-10T21:00:00"}, {"reviewed_at": None},
    {"analyzed": True}, {"report_sha256": "0" * 64}, {"report_body": "analysis"},
])
def test_review_rejects_wrong_binding_or_unsupported_fields_without_mutation(tmp_path, changes):
    root = terminal(tmp_path)
    before = (root / "receipt.json").read_bytes()
    error(register(tmp_path, root, **changes))
    assert (root / "receipt.json").read_bytes() == before
    assert not (root / ".lock").exists()


@pytest.mark.parametrize("state", ["unaccepted", "accepted", "poll-done", "rejected"])
def test_review_requires_accepted_locally_resolved_terminal_attempt(tmp_path, state):
    root = initialize(tmp_path)
    reserve(tmp_path, root)
    if state in ("accepted", "poll-done"):
        ok(invoke(tmp_path, "accept", root, "a1", "123[7]"))
    if state == "poll-done":
        ok(observe(tmp_path, root, "2026-12-10T20:00:00Z", "DONE"))
    if state == "rejected":
        ok(invoke(tmp_path, "resolve", root, "a1", "rejected", "evidence:not-submitted"))
    before = (root / "receipt.json").read_bytes()
    error(register(tmp_path, root))
    assert (root / "receipt.json").read_bytes() == before
    assert "| No |" in ledger(tmp_path, root)


@pytest.mark.parametrize("kind", ["missing", "empty", "whitespace", "oversized", "directory", "fifo", "symlink", "parent-symlink"])
def test_review_rejects_unusable_report_before_record_write(tmp_path, kind):
    root = terminal(tmp_path)
    report = tmp_path / "bad-report"
    if kind in ("empty", "whitespace", "oversized"):
        report.write_bytes({"empty": b"", "whitespace": b" \n", "oversized": b"x" * 1048577}[kind])
    elif kind == "directory":
        report.mkdir()
    elif kind == "fifo":
        os.mkfifo(report)
    elif kind == "symlink":
        target = tmp_path / "real-report"
        target.write_text("report")
        report.symlink_to(target)
    elif kind == "parent-symlink":
        folder = tmp_path / "real-reports"
        folder.mkdir()
        (folder / "report.md").write_text("report")
        report.symlink_to(folder, target_is_directory=True)
        report /= "report.md"
    before = (root / "receipt.json").read_bytes()
    error(register(tmp_path, root, report_ref=str(report)))
    assert (root / "receipt.json").read_bytes() == before
    assert not (root / ".lock").exists()


@pytest.mark.parametrize("kind", ["symlink", "fifo"])
def test_review_input_itself_cannot_be_symlink_or_nonregular(tmp_path, kind):
    root = terminal(tmp_path)
    source = tmp_path / "bad-input"
    if kind == "symlink":
        source.symlink_to(review_input(tmp_path))
    else:
        os.mkfifo(source)
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "review", root, "a1", source))
    assert (root / "receipt.json").read_bytes() == before


def test_relative_report_is_resolved_against_input_file_not_invocation_directory(tmp_path):
    root = terminal(tmp_path)
    folder = tmp_path / "reviews"
    folder.mkdir()
    source = review_input(folder, report_ref="report.md")
    ok(invoke(tmp_path, "review", root, "a1", source))
    assert show(tmp_path, root)["attempts"][0]["reviews"][0]["report_ref"] == str(folder / "report.md")


def test_poll_render_and_status_labels_cannot_create_analyzed_false_positive(tmp_path):
    root = terminal(tmp_path, workload_ref="experiments/fallback.md")
    assert "| No |" in ledger(tmp_path, root)
    assert "| experiments/fallback.md |" in ledger(tmp_path, root)
    assert "](experiments/fallback.md)" not in ledger(tmp_path, root)
    for status in ("DONE", "success", "analyzed", "reviewed"):
        ok(observe(tmp_path, root, f"2026-12-10T20:00:0{len(status)}Z", status))
        assert "| No |" in ledger(tmp_path, root)
        assert "| Yes |" not in ledger(tmp_path, root)
    before = (root / "receipt.json").read_bytes()
    error(observe(tmp_path, root, "2026-12-10T21:00:00Z", "DONE", analyzed=True))
    error(observe(tmp_path, root, "2026-12-10T21:00:00Z", "DONE", reviews=[]))
    assert (root / "receipt.json").read_bytes() == before
    assert "reviews" not in show(tmp_path, root)["attempts"][0]


def test_ledger_explicit_roots_dated_observation_eta_and_local_resolution(tmp_path):
    root = terminal(tmp_path, experiment_ref="experiments/choice.md")
    reserve(tmp_path, root, "a2", "two")
    ok(invoke(tmp_path, "accept", root, "a2", "456"))
    ok(observe(tmp_path, root, "2026-12-10T20:00:00Z", "RUNNING", eta={
        "finish_at": "2026-12-10T22:00:00Z", "finish_by": "2026-12-10T23:00:00Z", "basis": "measured rate",
    }))
    other = tmp_path / "other"
    other.mkdir()
    root2 = terminal(other, request_id="request-2", cluster="compute2")
    # Nested malformed receipts are not part of explicit root selection.
    (root / "nested").mkdir()
    (root / "nested" / "receipt.json").write_text("malformed")
    before = (root / "receipt.json").read_bytes()
    view = ledger(tmp_path, root, root2, "--timezone", "America/Chicago")
    assert "| experiments/choice.md |" in view
    assert "](experiments/choice.md)" not in view
    assert "2026-12-10 14:00 CST" in view and "RUNNING" in view
    assert "2026-12-10 16:00 CST to 2026-12-10 17:00 CST (measured rate)" in view
    assert "Local resolution: failed" in view
    assert "123\\[7\\]" in view and "456" in view and "a2" in view
    assert "compute1" in view and "compute2" in view and "request-2" in view
    assert "Not observed" in view and "Unknown" in view
    assert "PENDING" not in view and "PEND" not in view
    assert (root / "receipt.json").read_bytes() == before


def test_needs_review_filters_to_resolved_accepted_jobs_and_never_promotes_retry(tmp_path):
    root = terminal(tmp_path)
    ok(register(tmp_path, root))
    reserve(tmp_path, root, "a2", "one", "--retry-of", "a1")
    ok(invoke(tmp_path, "accept", root, "a2", "124[7]"))
    assert "| a1 |" not in ledger(tmp_path, root, "--needs-review")
    assert "| a2 |" not in ledger(tmp_path, root, "--needs-review")
    ok(invoke(tmp_path, "resolve", root, "a2", "failed", "evidence:retry-failed"))
    view = ledger(tmp_path, root, "--needs-review")
    assert "| a1 |" not in view and "| a2 |" in view and "| No |" in view
    assert "review-1" not in view


def test_ledger_stale_poll_preserves_review_and_estimate(tmp_path):
    root = terminal(tmp_path)
    ok(register(tmp_path, root))
    ok(observe(tmp_path, root, "2026-12-10T20:00:00Z", "DONE", eta={"after_start_seconds": 3600, "basis": "comparable run"}))
    before = (root / "receipt.json").read_bytes()
    assert not ok(observe(tmp_path, root, "2026-12-10T19:00:00Z", "RUN", eta=None))["updated"]
    view = ledger(tmp_path, root)
    assert "| Yes |" in view and "60 min after start (comparable run)" in view
    assert "DONE" in view and "RUN" not in view
    assert (root / "receipt.json").read_bytes() == before


def test_ledger_is_read_once_lockfree_and_never_writes_by_default(tmp_path, monkeypatch, capsys, helper):
    root = terminal(tmp_path)
    (root / ".lock").mkdir()
    original_read, original_open = helper.read_json, helper.os.open
    reads = []

    def read(*args, **kwargs):
        reads.append(args[0])
        return original_read(*args, **kwargs)

    def readonly(path, flags, *args, **kwargs):
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        return original_open(path, flags, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("ledger cannot mutate receipt or create poll files")

    monkeypatch.setattr(helper, "read_json", read)
    monkeypatch.setattr(helper.os, "open", readonly)
    for name in ("mkdir", "rmdir", "replace", "unlink", "fsync"):
        monkeypatch.setattr(helper.os, name, forbidden)
    assert helper.main(["ledger", str(root)]) == 0
    assert capsys.readouterr().err == ""
    assert reads == ["receipt.json"]


@pytest.mark.parametrize("kind", ["missing", "empty", "duplicate", "symlink", "bad-timezone"])
def test_ledger_invalid_selection_has_no_partial_output_or_empty_root_creation(tmp_path, kind):
    root = terminal(tmp_path)
    selected = tmp_path / "selected"
    if kind == "empty":
        selected.mkdir()
    elif kind == "symlink":
        selected.symlink_to(root, target_is_directory=True)
    elif kind == "duplicate":
        selected = root
    output = tmp_path / "ledger.md"
    args = [root, selected] if kind != "bad-timezone" else [root, "--timezone", "not/a-zone"]
    error(invoke(tmp_path, "ledger", *args, "--output", output))
    assert not output.exists()
    if kind == "missing":
        assert not selected.exists()
    if kind == "empty":
        assert list(selected.iterdir()) == []


def test_ledger_output_atomic_owned_markdown_and_stable_receipts(tmp_path):
    root = terminal(tmp_path)
    output = tmp_path / "ledger.md"
    before = (root / "receipt.json").read_bytes()
    first = ledger(tmp_path, root, "--output", output)
    assert output.read_text() == first
    old_inode = output.stat().st_ino
    ok(register(tmp_path, root))
    second = ledger(tmp_path, root, "--output", output)
    assert output.read_text() == second and "| Yes |" in second
    assert output.stat().st_ino != old_inode
    assert before != (root / "receipt.json").read_bytes()
    assert [p.name for p in root.iterdir()] == ["receipt.json"]
    assert not list(tmp_path.glob(".ledger-*.tmp"))


@pytest.mark.parametrize("kind", [
    "unowned", "late-marker", "symlink", "dangling", "hardlink", "directory", "fifo",
    "inside-root", "receipt-metadata", "parent-symlink", "missing-parent", "other-receipt-root", "report",
])
def test_ledger_output_refuses_clobber_aliases_and_protected_metadata(tmp_path, kind):
    root = terminal(tmp_path)
    output = tmp_path / "view.md"
    target = tmp_path / "unrelated.md"
    marker = "<!-- compute-ops ledger v1 -->\n"
    target.write_text(marker + "keep unrelated bytes\n")
    if kind == "unowned":
        output.write_text("user text")
    elif kind == "late-marker":
        output.write_text("user text\n" + marker)
    elif kind in ("symlink", "dangling"):
        output.symlink_to(target if kind == "symlink" else tmp_path / "absent")
    elif kind == "hardlink":
        os.link(target, output)
    elif kind == "directory":
        output.mkdir()
    elif kind == "fifo":
        os.mkfifo(output)
    elif kind == "inside-root":
        output = root / "view.md"
    elif kind == "receipt-metadata":
        output = root / "receipt.json"
    elif kind == "parent-symlink":
        alias = tmp_path / "alias"
        alias.symlink_to(tmp_path, target_is_directory=True)
        output = alias / "other.md"
    elif kind == "missing-parent":
        output = tmp_path / "missing" / "view.md"
    elif kind == "other-receipt-root":
        folder = tmp_path / "other"
        folder.mkdir()
        output = initialize(folder) / "view.md"
    elif kind == "report":
        ok(register(tmp_path, root, report_ref=str(target)))
        output = target
    before = (root / "receipt.json").read_bytes()
    error(invoke(tmp_path, "ledger", root, "--output", output))
    assert target.read_text() == marker + "keep unrelated bytes\n"
    assert (root / "receipt.json").read_bytes() == before
    if kind in ("inside-root", "parent-symlink", "missing-parent", "other-receipt-root"):
        assert not output.exists()
    if kind == "unowned":
        assert output.read_text() == "user text"
    assert not list(tmp_path.glob(".ledger-*.tmp"))


@pytest.mark.parametrize("field,value", [
    ("attempt_id", "a2"), ("job_id", "123"), ("report_sha256", "not-a-hash"),
    ("report_bytes", 0), ("report_bytes", True), ("reviewed_at", "2026-12-10"),
])
def test_invalid_stored_review_fails_closed_not_analyzed_yes(tmp_path, field, value):
    root = terminal(tmp_path)
    ok(register(tmp_path, root))
    state = root / "receipt.json"
    record = json.loads(state.read_bytes())
    record["attempts"][0]["reviews"][0][field] = value
    state.write_text(json.dumps(record))
    before = state.read_bytes()
    error(invoke(tmp_path, "show", root))
    error(invoke(tmp_path, "ledger", root))
    error(register(tmp_path, root, review_id="review-2"))
    assert state.read_bytes() == before


def test_review_read_failure_and_atomic_failure_never_publish_or_change_budget(tmp_path, monkeypatch, capsys, helper):
    root = terminal(tmp_path)
    source = review_input(tmp_path)
    before = (root / "receipt.json").read_bytes()

    def fail_replace(*args, **kwargs):
        raise OSError("injected review rename failure")

    monkeypatch.setattr(helper.os, "replace", fail_replace)
    assert helper.main(["review", str(root), "a1", str(source)]) == 2
    assert "injected review rename failure" in capsys.readouterr().err
    assert (root / "receipt.json").read_bytes() == before
    assert [p.name for p in root.iterdir()] == ["receipt.json"]


def test_review_sync_failure_retains_published_review_and_lock(tmp_path, monkeypatch, capsys, helper):
    root = terminal(tmp_path)
    source = review_input(tmp_path)

    def fail_sync(*args, **kwargs):
        raise OSError("injected review fsync failure")

    monkeypatch.setattr(helper.os, "fsync", fail_sync)
    assert helper.main(["review", str(root), "a1", str(source)]) == 2
    assert json.loads(capsys.readouterr().err)["uncertain"] is True
    assert (root / ".lock").is_dir()
    assert len(show(tmp_path, root)["attempts"][0]["reviews"]) == 1
    assert "busy" in error(register(tmp_path, root))


@pytest.mark.parametrize("fault", ["replace", "fsync", "collision"])
def test_ledger_output_failures_preserve_authority_and_unowned_temporary(tmp_path, monkeypatch, capsys, helper, fault):
    root = terminal(tmp_path)
    output = tmp_path / "ledger.md"
    ledger(tmp_path, root, "--output", output)
    before = (root / "receipt.json").read_bytes()
    previous = output.read_bytes()
    collision = tmp_path / ".ledger-collision.tmp"
    if fault == "collision":
        collision.write_text("unowned temporary")
        monkeypatch.setattr(helper.uuid, "uuid4", lambda: SimpleNamespace(hex="collision"))
    else:
        def fail(*args, **kwargs):
            raise OSError("injected view failure")
        monkeypatch.setattr(helper.os, fault, fail)
    assert helper.main(["ledger", str(root), "--output", str(output)]) == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False
    assert (root / "receipt.json").read_bytes() == before
    assert output.read_bytes() == previous
    assert not (root / ".lock").exists()
    if fault == "collision":
        assert collision.read_text() == "unowned temporary"
    else:
        assert not list(tmp_path.glob(".ledger-*.tmp"))


@pytest.mark.parametrize("bound", ["roots", "bytes", "attempts", "reviews"])
def test_ledger_bounds_aggregate_work_before_reading_remainder(tmp_path, monkeypatch, capsys, helper, bound):
    roots = []
    for index in range(33 if bound == "roots" else 5):
        root = tmp_path / str(index)
        root.mkdir()
        record = {"version": 1, "request": {**REQUEST, "request_id": f"r{index}",
                  "members": [f"m{i}" for i in range(256)], "max_attempts": 256}, "attempts": []}
        if bound in ("attempts", "reviews"):
            for number in range(256 if bound == "attempts" else 9):
                attempt = {"attempt_id": f"a{number}", "member": f"m{number}", "retry_of": None,
                           "job_id": str(number), "resolution": {"status": "failed", "evidence_ref": "evidence:checked"},
                           "observation": None}
                if bound == "reviews":
                    attempt["reviews"] = [{
                        "request_id": f"r{index}", "attempt_id": f"a{number}", "cluster": "compute1",
                        "job_id": str(number), "review_id": f"r{number}-{r}", "reviewed_at": "2026-12-10T21:00:00Z",
                        "report_ref": str(tmp_path / "report.md"), "report_sha256": "a" * 64, "report_bytes": 10,
                    } for r in range(16)]
                record["attempts"].append(attempt)
        raw = json.dumps(record)
        (root / "receipt.json").write_text(raw.ljust(1048576) if bound == "bytes" else raw)
        roots.append(str(root))
    reads = []
    original = helper.read_json

    def read(*args, **kwargs):
        reads.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(helper, "read_json", read)
    assert helper.main(["ledger", *roots]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "limit" in json.loads(output.err)["error"]
    assert len(reads) == {"roots": 0, "bytes": 4, "attempts": 2, "reviews": 2}[bound]


@pytest.mark.parametrize("existing", [False, True])
def test_ledger_output_rechecks_target_before_publication(tmp_path, monkeypatch, capsys, helper, existing):
    root = terminal(tmp_path)
    output = tmp_path / "ledger.md"
    if existing:
        ledger(tmp_path, root, "--output", output)
    original_sync = helper.os.fsync

    def race(descriptor):
        original_sync(descriptor)
        replacement = tmp_path / "unowned-racer"
        replacement.write_text("concurrent unowned file")
        os.replace(replacement, output)

    monkeypatch.setattr(helper.os, "fsync", race)
    assert helper.main(["ledger", str(root), "--output", str(output)]) == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False
    assert output.read_text() == "concurrent unowned file"
    assert not list(tmp_path.glob(".ledger-*.tmp"))


def test_ledger_report_protection_uses_file_identity_not_only_spelling(tmp_path):
    root = terminal(tmp_path)
    report = tmp_path / "report.md"
    report.write_text("<!-- compute-ops ledger v1 -->\nSaved report, not a replaceable view\n")
    alias = tmp_path / "REPORT.md"
    if not alias.exists():
        pytest.skip("case-sensitive filesystem has no case alias")
    assert os.path.samefile(report, alias)
    ok(register(tmp_path, root))
    before = report.read_bytes()
    error(invoke(tmp_path, "ledger", root, "--output", alias))
    assert report.read_bytes() == before


def test_ledger_never_outputs_within_selected_root_after_receipt_disappears(tmp_path, monkeypatch, capsys, helper):
    root = terminal(tmp_path)
    output = root / "ledger.md"
    original = helper.read_json

    def read(*args, **kwargs):
        record = original(*args, **kwargs)
        (root / "receipt.json").rename(tmp_path / "moved-receipt.json")
        return record

    monkeypatch.setattr(helper, "read_json", read)
    assert helper.main(["ledger", str(root), "--output", str(output)]) == 2
    assert "outside receipt roots" in json.loads(capsys.readouterr().err)["error"]
    assert not output.exists()


@pytest.mark.parametrize("first_reviewed", [False, True])
def test_ledger_receipt_backlinks_disambiguate_colliding_project_ids(tmp_path, first_reviewed):
    projects = [tmp_path / "project-one", tmp_path / "project-two"]
    roots = []
    for index, project in enumerate(projects):
        project.mkdir()
        root = terminal(project, experiment_ref="experiment:shared-name")
        roots.append(root)
        if index == 1 or first_reviewed:
            ok(register(project, root))
    before = [(root / "receipt.json").read_bytes() for root in roots]
    main, reviews = ledger(tmp_path, *roots).split("## Saved Reviews")
    for section in (main, reviews):
        assert "| Receipt |" in section
    for index, root in enumerate(roots):
        backlink = f"]({root / 'receipt.json'})"
        main_rows = [line for line in main.splitlines() if backlink in line]
        review_rows = [line for line in reviews.splitlines() if backlink in line]
        reviewed = index == 1 or first_reviewed
        assert len(main_rows) == 1
        assert ("| Yes |" if reviewed else "| No |") in main_rows[0]
        assert len(review_rows) == int(reviewed)
        if reviewed:
            assert "| review-1 |" in review_rows[0]
            assert f"]({projects[index] / 'report.md'})" in review_rows[0]
    needed = ledger(tmp_path, *roots, "--needs-review")
    assert "## Saved Reviews" not in needed
    assert f"]({roots[1] / 'receipt.json'})" not in needed
    assert (f"]({roots[0] / 'receipt.json'})" in needed) is (not first_reviewed)
    assert [(root / "receipt.json").read_bytes() for root in roots] == before


@pytest.mark.parametrize("field", ["experiment_ref", "workload_ref"])
@pytest.mark.parametrize("reference,evidence", [
    ("experiments/choice.md", "evidence/finish.md"),
    ("experiment:choice", "evidence:finish"),
    ("//example.invalid/choice", "//example.invalid/finish"),
    ("./choice.md", "../finish.md"),
])
def test_ledger_ambiguous_references_stay_literal_across_directories(tmp_path, field, reference, evidence):
    project = tmp_path / "project"
    project.mkdir()
    root = initialize(project, **{field: reference})
    reserve(project, root)
    ok(invoke(project, "accept", root, "a1", "123[7]"))
    ok(invoke(project, "resolve", root, "a1", "failed", evidence))
    before = (root / "receipt.json").read_bytes()
    views = [tmp_path / "views-one", tmp_path / "views-two"]
    for folder in views:
        folder.mkdir()
    first = ledger(project, "receipt", "--output", views[0] / "ledger.md")
    second = ledger(views[1], root, "--output", views[1] / "ledger.md")
    assert first == second == (views[0] / "ledger.md").read_text() == (views[1] / "ledger.md").read_text()
    assert f"| {reference} |" in first
    assert f"| Local resolution: failed ({evidence}) |" in first
    assert [unquote(link) for link in re.findall(r"\]\(([^)]*)\)", first)] == [str(root / "receipt.json")]
    assert (root / "receipt.json").read_bytes() == before
    assert show(project, root)["request"][field] == reference
    assert show(project, root)["attempts"][0]["resolution"]["evidence_ref"] == evidence


@pytest.mark.parametrize("field", ["experiment_ref", "workload_ref"])
@pytest.mark.parametrize("kind,authority", [
    ("absolute", None), ("http", "example.invalid"), ("https", "example.invalid"),
    ("http", "[::1]"), ("https", "[2001:db8::1]:8443"),
])
def test_ledger_explicit_reference_links_are_project_specific_and_cwd_independent(tmp_path, field, kind, authority):
    roots, expected, before = [], [], []
    for project_name in ("project-one", "project-two"):
        project = tmp_path / project_name
        project.mkdir()
        if kind == "absolute":
            reference, evidence = str(project / "experiment.md"), str(project / "evidence.md")
        else:
            reference = f"{kind}://{authority}/{project_name}/experiment?view=run#result"
            evidence = f"{kind}://{authority}/{project_name}/evidence?view=run#result"
        root = initialize(project, **{field: reference})
        reserve(project, root)
        ok(invoke(project, "accept", root, "a1", "123[7]"))
        ok(invoke(project, "resolve", root, "a1", "failed", evidence))
        roots.append(root)
        expected.extend([str(root / "receipt.json"), reference, evidence])
        before.append((root / "receipt.json").read_bytes())
    views = [tmp_path / "views-one", tmp_path / "views-two"]
    for folder in views:
        folder.mkdir()
    first = ledger(views[0], *roots, "--output", views[0] / "ledger.md")
    second = ledger(views[1], *roots, "--output", views[1] / "ledger.md")
    assert first == second == (views[0] / "ledger.md").read_text() == (views[1] / "ledger.md").read_text()
    destinations = re.findall(r"\]\(([^)]*)\)", first)
    assert [unquote(link) for link in destinations] == expected
    for reference in expected:
        if reference.startswith(("http://", "https://")):
            assert reference in destinations
    assert [(root / "receipt.json").read_bytes() for root in roots] == before
