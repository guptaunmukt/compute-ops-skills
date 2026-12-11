#!/usr/bin/env python3
"""Local records only, never execution authority or scheduler/application truth.

init ROOT REQUEST.json; reserve ROOT ATTEMPT MEMBER [--retry-of OLD];
accept ROOT ATTEMPT JOB_ID; resolve ROOT ATTEMPT {success,failed,rejected} EVIDENCE;
observe ROOT ATTEMPT OBSERVATION.json; show ROOT [--attempt ID]...
review ROOT ATTEMPT REVIEW.json; ledger ROOT [ROOT...] [--needs-review]
[--timezone ZONE] [--output FILE].
Request: request_id, cluster, members, max_attempts, approval_ref, workload_ref;
optional resources_ref, experiment_ref. Observation: observed_at (aware ISO 8601),
status; optional evidence_ref, eta. Only review report references are opened,
never executed. Ledger output is derived, not another record authority.
Trusted local parent/owners required. Atomic replacement and file/directory fsync
are not power-loss or distributed-filesystem guarantees. Never break locks live.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid

import display


INPUT_LIMIT, RECORD_LIMIT = 16384, 1048576
REPORT_LIMIT, REVIEW_LIMIT = 1048576, 16
LEDGER_ROOT_LIMIT, LEDGER_INPUT_LIMIT, LEDGER_ROW_LIMIT = 32, 4194304, 256
LEDGER_OUTPUT_LIMIT = 65536
LEDGER_MARKER = "<!-- compute-ops ledger v1 -->\n"
REQUEST_FIELDS = "request_id cluster members max_attempts approval_ref workload_ref"
ATTEMPT_FIELDS = "attempt_id member retry_of job_id resolution observation"
REVIEW_FIELDS = "request_id attempt_id cluster job_id review_id reviewed_at report_ref"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(value, required, optional=""):
    required, optional = set(required.split()), set(optional.split())
    require(type(value) is dict and required <= value.keys() <= required | optional,
            "invalid or missing fields")


def text(value, limit=1024):
    require(isinstance(value, str) and 0 < len(value) <= limit
            and value.strip() and value.isprintable(), "invalid bounded text/reference")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value),
            "invalid safe identifier")


def job_id(value):
    text(value, 128)
    require(not any(c.isspace() for c in value), "job ID cannot contain whitespace")


def request(value):
    fields(value, REQUEST_FIELDS, "resources_ref experiment_ref")
    identifier(value["request_id"])
    require(value["cluster"] in ("compute1", "compute2"), "invalid cluster")
    members = value["members"]
    require(type(members) is list and 1 <= len(members) <= 256, "invalid member list")
    for member in members:
        identifier(member)
    require(len(set(members)) == len(members), "duplicate members")
    require(type(value["max_attempts"]) is int and 1 <= value["max_attempts"] <= 256,
            "max_attempts must be an integer in 1..256")
    for key in ("approval_ref", "workload_ref", "resources_ref", "experiment_ref"):
        if key in value:
            text(value[key])


def observation(value):
    fields(value, "observed_at status", "evidence_ref eta")
    text(value["status"])
    if "evidence_ref" in value:
        text(value["evidence_ref"])
    display.eta_text(value.get("eta"))
    text(value["observed_at"], 64)
    timestamp = datetime.fromisoformat(value["observed_at"].replace("Z", "+00:00"))
    require(timestamp.utcoffset() is not None, "observation timestamp must be offset-aware")
    return timestamp.astimezone(timezone.utc)


def unique_object(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate JSON keys")
    return value


def read_json(path, limit=INPUT_LIMIT, directory=None, budget=None):
    if budget is not None:
        require(budget[0] > 0, "ledger input byte limit exceeded")
        limit = min(limit, budget[0])
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, dir_fd=directory), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "JSON input must be a regular file")
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "JSON byte limit exceeded")
    if budget is not None:
        budget[0] -= len(raw)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=lambda _: require(False, "non-finite JSON number"))


def validate(record):
    fields(record, "version request attempts")
    require(type(record["version"]) is int and record["version"] == 1, "unsupported record version")
    request(record["request"])
    attempts = record["attempts"]
    require(type(attempts) is list and len(attempts) <= record["request"]["max_attempts"],
            "invalid attempt list or exceeded cap")
    seen, latest, review_ids = set(), {}, set()
    for attempt in attempts:
        fields(attempt, ATTEMPT_FIELDS, "reviews")
        identifier(attempt["attempt_id"])
        identifier(attempt["member"])
        require(attempt["attempt_id"] not in seen, "duplicate attempt")
        require(attempt["member"] in record["request"]["members"], "unknown member")
        previous = latest.get(attempt["member"])
        retry_allowed(previous, attempt["retry_of"])
        if attempt["job_id"] is not None:
            job_id(attempt["job_id"])
        if attempt["resolution"] is not None:
            fields(attempt["resolution"], "status evidence_ref")
            resolution(attempt, attempt["resolution"]["status"], attempt["resolution"]["evidence_ref"])
        if attempt["observation"] is not None:
            observation(attempt["observation"])
        reviews = attempt.get("reviews", [])
        require(type(reviews) is list and len(reviews) <= REVIEW_LIMIT, "review count limit exceeded")
        for value in reviews:
            review(value, record["request"], attempt, stored=True)
            require(value["review_id"] not in review_ids, "duplicate review ID")
            review_ids.add(value["review_id"])
        seen.add(attempt["attempt_id"])
        latest[attempt["member"]] = attempt


def retry_allowed(previous, retry_of):
    if previous is None:
        require(retry_of is None, "retry predecessor missing for member")
    else:
        require(retry_of == previous["attempt_id"] and previous["resolution"] is not None
                and previous["resolution"]["status"] in ("failed", "rejected"),
                "member requires explicit retry of latest failed/rejected attempt")


def resolution(attempt, status, evidence):
    require(status in ("success", "failed", "rejected"), "invalid resolution")
    text(evidence)
    require((status == "rejected") == (attempt["job_id"] is None),
            "success/failed require accepted job ID; rejected requires no accepted ID")


def reviewable(attempt):
    return (attempt["job_id"] is not None and attempt["resolution"] is not None
            and attempt["resolution"]["status"] in ("success", "failed"))


def review(value, request_value, attempt, stored=False):
    fields(value, REVIEW_FIELDS + (" report_sha256 report_bytes" if stored else ""))
    require(reviewable(attempt), "review requires an accepted, resolved success/failed job")
    for key, expected in (("request_id", request_value["request_id"]),
                          ("attempt_id", attempt["attempt_id"]),
                          ("cluster", request_value["cluster"]), ("job_id", attempt["job_id"])):
        require(value[key] == expected, "review binding does not match " + key)
    identifier(value["review_id"])
    display.timestamp(value["reviewed_at"])
    text(value["report_ref"])
    if stored:
        require(Path(value["report_ref"]).is_absolute(), "stored report reference must be absolute")
        require(isinstance(value["report_sha256"], str)
                and re.fullmatch(r"[0-9a-f]{64}", value["report_sha256"]), "invalid report SHA-256")
        require(type(value["report_bytes"]) is int and 0 < value["report_bytes"] <= REPORT_LIMIT,
                "invalid report byte count")


def local_path(value):
    path = Path(value)
    require(".." not in path.parts and not str(path).startswith("//"),
            "local paths cannot contain parent traversal or aliases")
    return path if path.is_absolute() else Path.cwd() / path


@contextmanager
def local_directory(path, outside_receipts=False, protected_roots=()):
    """Walk only named ancestors, holding descriptors and refusing symlinks."""
    path = local_path(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", flags)
    try:
        for part in (None, *path.parts[1:]):
            if part is not None:
                child = os.open(part, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            if outside_receipts:
                info = os.fstat(directory)
                require((info.st_dev, info.st_ino) not in protected_roots,
                        "ledger output must be outside receipt roots")
                try:
                    os.stat("receipt.json", dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("ledger output must be outside receipt roots")
        yield directory
    finally:
        os.close(directory)


def file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def hash_report(path):
    with local_directory(path.parent) as directory:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=directory), "rb") as stream:
            before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode), "report must be a regular file")
            require(0 < before.st_size <= REPORT_LIMIT, "report must be nonempty and within byte limit")
            raw = stream.read(REPORT_LIMIT + 1)
            require(raw.strip() and len(raw) <= REPORT_LIMIT, "report must be nonempty and within byte limit")
            after = os.fstat(stream.fileno())
            named = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            require(file_identity(before) == file_identity(after) == file_identity(named),
                    "report changed while hashing")
    return hashlib.sha256(raw).hexdigest(), len(raw)


def register_review(args, record, attempt):
    source = local_path(args.source)
    with local_directory(source.parent) as directory:
        value = read_json(source.name, directory=directory)
    review(value, record["request"], attempt)
    path = Path(value["report_ref"])
    path = local_path(path if path.is_absolute() else source.parent / path)
    value["report_ref"] = str(path)
    text(value["report_ref"])
    value["report_sha256"], value["report_bytes"] = hash_report(path)
    for other in record["attempts"]:
        for previous in other.get("reviews", []):
            if previous["review_id"] == value["review_id"]:
                require(previous == value, "review ID is immutable")
                return False
    require(len(attempt.get("reviews", [])) < REVIEW_LIMIT, "review count limit exceeded")
    attempt.setdefault("reviews", []).append(value)
    return True


def mutate(args, record):
    attempts = record["attempts"]
    identifier(args.attempt)
    if args.command == "reserve":
        identifier(args.member)
        require(args.member in record["request"]["members"], "unknown member")
        require(not any(a["attempt_id"] == args.attempt for a in attempts), "duplicate attempt")
        require(len(attempts) < record["request"]["max_attempts"], "attempt cap exhausted")
        previous = next((a for a in reversed(attempts) if a["member"] == args.member), None)
        retry_allowed(previous, args.retry_of)
        attempts.append(dict(attempt_id=args.attempt, member=args.member, retry_of=args.retry_of,
                             job_id=None, resolution=None, observation=None))
        return True
    attempt = next((a for a in attempts if a["attempt_id"] == args.attempt), None)
    require(attempt is not None, "unknown attempt")
    if args.command == "accept":
        job_id(args.job_id)
        if attempt["job_id"] == args.job_id:
            return False
        require(attempt["job_id"] is None and attempt["resolution"] is None, "accepted identity is immutable or attempt resolved")
        attempt["job_id"] = args.job_id
    elif args.command == "resolve":
        resolution(attempt, args.status, args.evidence)
        value = dict(status=args.status, evidence_ref=args.evidence)
        require(attempt["resolution"] in (None, value), "resolution is immutable")
        if attempt["resolution"] == value:
            return False
        attempt["resolution"] = value
    elif args.command == "review":
        return register_review(args, record, attempt)
    else:
        value = read_json(args.source)
        timestamp = observation(value)
        if attempt["observation"] is not None and timestamp <= observation(attempt["observation"]):
            return False
        attempt["observation"] = value
    return True


class UncertainWrite(OSError):
    """Published mutation whose synchronization did not finish."""


def reference_cell(label, reference):
    # Existing opaque/relative references have no recorded filesystem base.
    if ((reference.startswith("/") and not reference.startswith("//"))
            or re.match(r"https?://", reference, re.IGNORECASE)):
        return label, reference
    return reference if label == reference else f"{label} ({reference})"


def ledger_view(args):
    require(1 <= len(args.roots) <= LEDGER_ROOT_LIMIT, "ledger root count limit exceeded")
    # Validate the zone even for an empty selection or an all-unknown ETA column.
    display.timestamp("2000-01-01T00:00:00Z", args.timezone)
    budget, seen, rows, reports, protected = [LEDGER_INPUT_LIMIT], set(), [], [], set()
    attempt_count = review_count = 0
    for root in args.roots:
        receipt_ref = str(local_path(root) / "receipt.json")
        receipt_link = (receipt_ref, receipt_ref)
        with local_directory(root) as directory:
            info = os.fstat(directory)
            identity = (info.st_dev, info.st_ino)
            require(identity not in seen, "duplicate ledger root")
            seen.add(identity)
            require(budget[0] > 0, "ledger input byte limit exceeded")
            record = read_json("receipt.json", RECORD_LIMIT, directory, budget=budget)
        validate(record)
        attempt_count += len(record["attempts"])
        review_count += sum(len(a.get("reviews", [])) for a in record["attempts"])
        require(attempt_count <= LEDGER_ROW_LIMIT and review_count <= LEDGER_ROW_LIMIT,
                "ledger aggregate row limit exceeded; narrow root selection")
        request_value = record["request"]
        experiment = request_value.get("experiment_ref", request_value["workload_ref"])
        for attempt in record["attempts"]:
            reviews = attempt.get("reviews", [])
            protected.update(value["report_ref"] for value in reviews)
            if args.needs_review and (reviews or not reviewable(attempt)):
                continue
            observed = attempt["observation"]
            observation_text = ("Observed " + display.timestamp(observed["observed_at"], args.timezone)
                                + ": " + observed["status"]) if observed else "Not observed"
            resolved = attempt["resolution"]
            rows.append([receipt_link, reference_cell(experiment, experiment), request_value["request_id"], attempt["member"],
                         request_value["cluster"], attempt["job_id"], attempt["attempt_id"], observation_text,
                         reference_cell("Local resolution: " + resolved["status"], resolved["evidence_ref"]) if resolved else "Unresolved",
                         display.eta_text(observed.get("eta") if observed else None, args.timezone),
                         "Yes" if reviews else "No"])
            for value in reviews:
                reports.append([receipt_link, request_value["request_id"], request_value["cluster"], attempt["job_id"],
                                attempt["attempt_id"], value["review_id"],
                                display.timestamp(value["reviewed_at"], args.timezone),
                                (value["report_ref"], value["report_ref"]), value["report_sha256"]])
    result = LEDGER_MARKER + "# Job Attempt Ledger\n\nDerived view only; not approval or scheduler truth. Analyzed means a saved post-run review, not scientific validation.\n\n"
    result += display.table(["Receipt", "Experiment", "Request", "Member", "Cluster", "Job", "Attempt",
                             "Latest observation", "Local resolution", "Expected finish", "Analyzed"], rows)
    if reports:
        result += "\n## Saved Reviews\n\n" + display.table(
            ["Receipt", "Request", "Cluster", "Job", "Attempt", "Review", "Reviewed", "Report", "Saved SHA-256"], reports)
    require(len(result.encode("utf-8")) <= LEDGER_OUTPUT_LIMIT, "ledger output byte limit exceeded")
    if args.output:
        write_ledger(local_path(args.output), result, protected, seen)
    return result


def ledger_target(directory, name):
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid(),
            "ledger output must be an owned regular file, not an alias")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        require(file_identity(os.fstat(stream.fileno())) == file_identity(info), "ledger output changed")
        raw = stream.read(LEDGER_OUTPUT_LIMIT + 1)
        require(raw.startswith(LEDGER_MARKER.encode()) and len(raw) <= LEDGER_OUTPUT_LIMIT,
                "refusing to replace an unmarked or oversized ledger output")
        require(file_identity(os.fstat(stream.fileno())) == file_identity(info), "ledger output changed")
    return file_identity(info)


def write_ledger(path, value, protected, protected_roots):
    require(path.suffix.lower() == ".md" and str(path) not in protected,
            "ledger output must be Markdown outside protected report metadata")
    with local_directory(path.parent, outside_receipts=True, protected_roots=protected_roots) as directory:
        previous = ledger_target(directory, path.name)
        if previous is not None:
            for reference in protected:
                report = local_path(reference)
                try:
                    with local_directory(report.parent) as report_directory:
                        info = os.stat(report.name, dir_fd=report_directory, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                require((info.st_dev, info.st_ino) != previous[:2],
                        "ledger output aliases protected report metadata")
        temporary = ".ledger-" + uuid.uuid4().hex + ".tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
        published, owns_temporary = False, True
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(value.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
                require(ledger_target(directory, path.name) == previous, "ledger output changed before publication")
                if previous is None:
                    # A first publication must not replace a concurrent unowned file.
                    os.link(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    published = True
                    os.unlink(temporary, dir_fd=directory)
                    owns_temporary = False
                else:
                    os.replace(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory)
                    published, owns_temporary = True, False
            os.fsync(directory)
        except OSError as exc:
            if published:
                raise UncertainWrite("published ledger uncertain; receipt authority unchanged") from exc
            raise
        finally:
            if owns_temporary and not published:
                os.unlink(temporary, dir_fd=directory)


def replace_record(directory, record):
    raw = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    require(len(raw) <= RECORD_LIMIT, "record byte limit exceeded")
    temporary = ".receipt-" + uuid.uuid4().hex + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
    published = False
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.replace(temporary, "receipt.json", src_dir_fd=directory, dst_dir_fd=directory)
            published = True  # A sync failure must not roll back or refund this record.
            os.fsync(stream.fileno())
        os.fsync(directory)
    except OSError as exc:
        if published:
            raise UncertainWrite("published mutation uncertain; lock retained; reconcile before mutation") from exc
        raise
    finally:
        if not published:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    try:
        parser = Parser(description=__doc__)
        commands = parser.add_subparsers(dest="command", required=True)
        for name, operands in {
            "init": "source", "reserve": "attempt member", "accept": "attempt job_id",
            "resolve": "attempt status evidence", "observe": "attempt source", "show": "",
            "review": "attempt source",
        }.items():
            command = commands.add_parser(name)
            for operand in ("root " + operands).split():
                command.add_argument(operand)
            if name == "reserve":
                command.add_argument("--retry-of")
            if name == "show":
                command.add_argument("--attempt", action="append")
        command = commands.add_parser("ledger")
        command.add_argument("roots", nargs="+")
        command.add_argument("--timezone", default="UTC")
        command.add_argument("--needs-review", action="store_true")
        command.add_argument("--output")
        args = parser.parse_args(argv)
        if args.command == "ledger":
            print(ledger_view(args), end="")
            return 0
        root = Path(args.root)  # Drop trailing slashes without resolving symlinks.
        if args.command == "init":
            value = read_json(args.source)
            request(value)
            os.mkdir(root, 0o700)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if args.command == "show":
                record = read_json("receipt.json", RECORD_LIMIT, directory)
                validate(record)
                if args.attempt:
                    require(len(args.attempt) == len(set(args.attempt)), "duplicate selected attempt")
                    attempts = {a["attempt_id"]: a for a in record["attempts"]}
                    require(all(name in attempts for name in args.attempt), "unknown selected attempt")
                    used = len(record["attempts"])
                    record = dict(request_id=record["request"]["request_id"],
                                  cluster=record["request"]["cluster"],
                                  attempts=[attempts[name] for name in args.attempt],
                                  attempts_used=used, remaining=record["request"]["max_attempts"] - used)
                print(json.dumps(record, ensure_ascii=False))
                return 0
            try:
                os.mkdir(".lock", 0o700, dir_fd=directory)
            except FileExistsError:
                raise ValueError("busy: .lock exists; never automatically broken") from None
            release = True
            try:
                if args.command == "init":
                    record, changed = dict(version=1, request=value, attempts=[]), True
                else:
                    record = read_json("receipt.json", RECORD_LIMIT, directory)
                    validate(record)
                    changed = mutate(args, record)
                if changed:
                    replace_record(directory, record)
                used = len(record["attempts"])
                result = dict(ok=True, command=args.command, attempts_used=used,
                              remaining=record["request"]["max_attempts"] - used)
                if args.command in ("observe", "review"):
                    result["updated"] = changed
            except UncertainWrite:
                release = False
                raise
            finally:
                if release:
                    os.rmdir(".lock", dir_fd=directory)
        finally:
            os.close(directory)
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        result = dict(ok=False, error=str(exc)[:180])
        if isinstance(exc, UncertainWrite):
            result["uncertain"] = True
        print(json.dumps(result), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
