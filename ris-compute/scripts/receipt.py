#!/usr/bin/env python3
"""Local records only, never execution authority or scheduler/application truth.

init ROOT REQUEST.json; reserve ROOT ATTEMPT MEMBER [--retry-of OLD];
accept ROOT ATTEMPT JOB_ID; resolve ROOT ATTEMPT {success,failed,rejected} EVIDENCE;
observe ROOT ATTEMPT OBSERVATION.json; show ROOT [--attempt ID]...
Request: request_id, cluster, members, max_attempts, approval_ref, workload_ref;
optional resources_ref. Observation: observed_at (aware ISO 8601), status;
optional evidence_ref. References are opaque locators, never opened or executed.
Trusted local parent/owners required. Atomic replacement and file/directory fsync
are not power-loss or distributed-filesystem guarantees. Never break locks live.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid


INPUT_LIMIT, RECORD_LIMIT = 16384, 1048576
REQUEST_FIELDS = "request_id cluster members max_attempts approval_ref workload_ref"
ATTEMPT_FIELDS = "attempt_id member retry_of job_id resolution observation"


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
    fields(value, REQUEST_FIELDS, "resources_ref")
    identifier(value["request_id"])
    require(value["cluster"] in ("compute1", "compute2"), "invalid cluster")
    members = value["members"]
    require(type(members) is list and 1 <= len(members) <= 256, "invalid member list")
    for member in members:
        identifier(member)
    require(len(set(members)) == len(members), "duplicate members")
    require(type(value["max_attempts"]) is int and 1 <= value["max_attempts"] <= 256,
            "max_attempts must be an integer in 1..256")
    for key in ("approval_ref", "workload_ref", "resources_ref"):
        if key in value:
            text(value[key])


def observation(value):
    fields(value, "observed_at status", "evidence_ref")
    text(value["status"])
    if "evidence_ref" in value:
        text(value["evidence_ref"])
    text(value["observed_at"], 64)
    timestamp = datetime.fromisoformat(value["observed_at"].replace("Z", "+00:00"))
    require(timestamp.utcoffset() is not None, "observation timestamp must be offset-aware")
    return timestamp.astimezone(timezone.utc)


def unique_object(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate JSON keys")
    return value


def read_json(path, limit=INPUT_LIMIT, directory=None):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, dir_fd=directory), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "JSON input must be a regular file")
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "JSON byte limit exceeded")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=lambda _: require(False, "non-finite JSON number"))


def validate(record):
    fields(record, "version request attempts")
    require(type(record["version"]) is int and record["version"] == 1, "unsupported record version")
    request(record["request"])
    attempts = record["attempts"]
    require(type(attempts) is list and len(attempts) <= record["request"]["max_attempts"],
            "invalid attempt list or exceeded cap")
    seen, latest = set(), {}
    for attempt in attempts:
        fields(attempt, ATTEMPT_FIELDS)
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
    else:
        value = read_json(args.source)
        timestamp = observation(value)
        if attempt["observation"] is not None and timestamp <= observation(attempt["observation"]):
            return False
        attempt["observation"] = value
    return True


class UncertainWrite(OSError):
    """Published mutation whose synchronization did not finish."""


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
        }.items():
            command = commands.add_parser(name)
            for operand in ("root " + operands).split():
                command.add_argument(operand)
            if name == "reserve":
                command.add_argument("--retry-of")
            if name == "show":
                command.add_argument("--attempt", action="append")
        args = parser.parse_args(argv)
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
                if args.command == "observe":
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
