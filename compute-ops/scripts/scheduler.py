"""Bounded read-only scheduler observations; no accounting or completion inference."""

import argparse
from datetime import datetime, timezone as datetime_timezone
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import signal
import stat
import subprocess
import sys
import time

import display


MAX_BYTES = 262144
MAX_CAPTURE_BYTES = 2097152
MAX_SECONDS = 15
MAX_SELECTION = 128
MAX_NATIVE_ROWS = 4096
MAX_ROWS = 256
MAX_OUTPUT_BYTES = 65536
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
JOB = {
    "slurm": re.compile(r"[1-9][0-9]{0,19}(?:_[0-9]{1,10})?\Z"),
    "lsf": re.compile(r"[1-9][0-9]{0,19}(?:\[[1-9][0-9]{0,9}\])?\Z"),
}
STATE = re.compile(r"[A-Za-z][A-Za-z0-9_+*?~-]{0,63}\Z")
SELECTION_KEY = {"jobs": "ids", "queues": "queues", "gpus": "nodes"}
# Remote env cannot be inspected without an extra query. Remove documented CLI
# controls explicitly; retain authentication and scheduler installation settings.
QUERY_ENV = (
    "SLURM_CLUSTERS", "SQUEUE_ACCOUNT", "SQUEUE_ALL", "SQUEUE_ARRAY",
    "SQUEUE_NAMES", "SQUEUE_FEDERATION", "SQUEUE_FORMAT", "SQUEUE_FORMAT2",
    "SQUEUE_LICENSES", "SQUEUE_LOCAL", "SQUEUE_PARTITION", "SQUEUE_PRIORITY",
    "SQUEUE_QOS", "SQUEUE_SIBLING", "SQUEUE_SORT", "SQUEUE_STATES", "SQUEUE_USERS",
    "SINFO_ALL", "SINFO_FEDERATION", "SINFO_FORMAT", "SINFO_LOCAL",
    "SINFO_PARTITION", "SINFO_SORT", "SCONTROL_FEDERATION", "SCONTROL_FUTURE",
)


def _name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value) or value.lower() in {"all", "none"}:
        raise ValueError("expected one explicit name, not a wildcard, option or discovery selector")
    return value


def _validate_request(request):
    if not isinstance(request, dict) or set(request) != {"kind", "backend", "cluster", "selection"}:
        raise ValueError("invalid query request")
    kind, backend = request["kind"], request["backend"]
    if kind not in SELECTION_KEY or backend not in JOB:
        raise ValueError("unsupported query kind or backend")
    _name(request["cluster"])
    selection = request["selection"]
    key = SELECTION_KEY[kind]
    if not isinstance(selection, dict) or set(selection) != {key}:
        raise ValueError("query requires only its explicit selector")
    values = selection[key]
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_SELECTION:
        raise ValueError("select between 1 and 128 exact identities")
    for value in values:
        if kind == "jobs":
            if not isinstance(value, str) or not JOB[backend].fullmatch(value):
                raise ValueError("unsupported job ID; use an exact job or single array element")
        else:
            _name(value)
    if len(set(values)) != len(values):
        raise ValueError("duplicate selectors")
    return values


def command_plan(request):
    """Return only fixed, explicit read-only argv. No caller-supplied command."""
    values = _validate_request(request)
    kind, backend = request["kind"], request["backend"]
    if backend == "lsf":
        if kind == "jobs":
            return [("bjobs", ["bjobs", "-a", "-o",
                                "jobid:128 jobindex stat queue pend_reason delimiter='|'", *values])]
        if kind == "queues":
            return [("bqueues", ["bqueues", "-o",
                                  "queue_name status njobs pend run susp delimiter='|'", *values])]
        return [("bhosts", ["bhosts", "-gpu", "-w", *values])]
    cluster = "--clusters=" + request["cluster"]
    jobs = ["squeue", cluster, "--noheader", "--array", "--states=all", "--format=%i|%T|%P|%r"]
    if kind == "jobs":
        return [("squeue", jobs + ["--jobs=" + ",".join(values)])]
    if kind == "queues":
        partitions = "--partition=" + ",".join(values)
        return [("sinfo", ["sinfo", cluster, "--noheader", "--format=%R|%a", partitions]),
                ("squeue", jobs + [partitions])]
    return [("scontrol", ["scontrol", cluster, "--details", "--oneliner", "show", "nodes", ",".join(values)])]


def capture_process(argv, *, timeout=MAX_SECONDS, max_bytes=MAX_BYTES, env=None):
    """Drain both pipes under one deadline/byte budget, then reap the local group."""
    if not 0 < timeout <= MAX_SECONDS or type(max_bytes) is not int or not 0 < max_bytes <= MAX_BYTES:
        raise ValueError("invalid process bounds")
    deadline = time.monotonic() + timeout
    output = {"stdout": bytearray(), "stderr": bytearray()}
    result = dict(returncode=None, stdout="", stderr="", error=None)
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env, start_new_session=True)
    except OSError as exc:
        result["error"] = "cannot execute query: " + str(exc)[:512]
        return result
    size = 0
    try:
        with selectors.DefaultSelector() as reader:
            for name in output:
                stream = getattr(process, name)
                os.set_blocking(stream.fileno(), False)
                reader.register(stream, selectors.EVENT_READ, name)
            while reader.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result["error"] = "query timeout"
                    break
                for key, _ in reader.select(remaining):
                    chunk = os.read(key.fd, min(65536, max_bytes - size + 1))
                    if not chunk:
                        reader.unregister(key.fileobj)
                        continue
                    keep = min(len(chunk), max_bytes - size)
                    output[key.data].extend(chunk[:keep])
                    size += keep
                    if keep != len(chunk):
                        result["error"] = "combined stdout/stderr output limit exceeded"
                        break
                if result["error"]:
                    break
            if not result["error"]:
                try:
                    result["returncode"] = process.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    result["error"] = "query timeout"
    except OSError as exc:
        result["error"] = "query I/O failure: " + str(exc)[:512]
    finally:
        for name, data in output.items():
            try:
                result[name] = data.decode("utf-8")
            except UnicodeDecodeError:
                result["error"] = result["error"] or "query output is not UTF-8"
        # Failed parents can leave descendants alive even after all pipes close.
        if (result["error"] or result["returncode"] != 0 or result["stderr"].strip()
                or process.poll() is None):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.stdout.close()
        process.stderr.close()
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            result["error"] = result["error"] or "query cleanup timeout"
    return result


def query(request, *, host=None):
    """Make one bounded query plan, with no retry or implicit discovery."""
    plan = command_plan(request)
    if host is not None:
        _name(host)
    environment = {k: v for k, v in os.environ.items()
                   if k not in QUERY_ENV and not k.startswith(("SQUEUE_", "SINFO_", "SCONTROL_"))}
    environment.update(LC_ALL="C", TZ="UTC")
    envelope = {**request, "observed_at": datetime.now(datetime_timezone.utc).isoformat(), "commands": []}
    deadline, remaining_bytes = time.monotonic() + MAX_SECONDS, MAX_BYTES
    failed = False
    for source, native in plan:
        argv = native
        if host:
            remote = ["env"]
            for variable in QUERY_ENV:
                remote.extend(["-u", variable])
            remote.extend(["LC_ALL=C", "TZ=UTC", *native])
            argv = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                    "-o", "ConnectTimeout=10", "-o", "ConnectionAttempts=1",
                    "-o", "PermitLocalCommand=no", "-o", "ClearAllForwardings=yes",
                    "-o", "ControlMaster=no", "-o", "ControlPath=none", "--", host, shlex.join(remote)]
        remaining_seconds = deadline - time.monotonic()
        if failed or remaining_seconds <= 0 or remaining_bytes <= 0:
            observation = dict(returncode=None, stdout="", stderr="", error="query plan stopped after failure or limit")
        else:
            observation = capture_process(argv, timeout=remaining_seconds, max_bytes=remaining_bytes, env=environment)
        envelope["commands"].append({"source": source, **observation})
        remaining_bytes -= len(observation["stdout"].encode()) + len(observation["stderr"].encode())
        failed = bool(observation["error"] or observation["returncode"] != 0 or observation["stderr"].strip())
    return normalize(envelope, request)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate capture JSON key")
        result[key] = value
    return result


def _bad_constant(value):
    raise ValueError("non-finite capture JSON value")


def read_capture(path):
    """Read a bounded regular JSON file without opening a FIFO or following a link."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CAPTURE_BYTES:
                raise ValueError("capture must be a bounded regular file")
            data = stream.read(MAX_CAPTURE_BYTES + 1)
        if len(data) > MAX_CAPTURE_BYTES:
            raise ValueError("capture file size limit exceeded")
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_bad_constant)
        if not isinstance(value, dict):
            raise ValueError("capture must be a JSON object")
        return value
    except (OSError, UnicodeError, RecursionError) as exc:
        raise ValueError("cannot read bounded UTF-8 capture") from exc


def _capture(envelope, request):
    plan = command_plan(request)
    if not isinstance(envelope, dict) or set(envelope) != set(request) | {"observed_at", "commands"}:
        raise ValueError("invalid capture envelope fields")
    if any(envelope[key] != request[key] for key in request):
        raise ValueError("capture does not match query identity and ordered selection")
    display.timestamp(envelope["observed_at"])
    commands = envelope["commands"]
    if not isinstance(commands, list) or len(commands) != len(plan):
        raise ValueError("capture requires exactly the planned command observations")
    size = 0
    for command, (source, _) in zip(commands, plan):
        if not isinstance(command, dict) or set(command) != {"source", "returncode", "stdout", "stderr", "error"}:
            raise ValueError("invalid captured command fields")
        if command["source"] != source:
            raise ValueError("captured command source is not the planned read-only query")
        code = command["returncode"]
        if code is not None and (type(code) is not int or not -255 <= code <= 255):
            raise ValueError("invalid captured return code")
        if command["error"] is not None and (not isinstance(command["error"], str) or not 0 < len(command["error"]) <= 1024):
            raise ValueError("invalid captured execution error")
        for key in ("stdout", "stderr"):
            if not isinstance(command[key], str):
                raise ValueError("captured output must be UTF-8 text")
            size += len(command[key].encode("utf-8"))
    if size > MAX_BYTES:
        raise ValueError("combined capture output limit exceeded")
    return commands


def _lines(text):
    if any(not c.isprintable() and c not in "\t\n\r" for c in text):
        raise ValueError("unsupported control bytes in native output")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > MAX_NATIVE_ROWS or any(len(line) > 16384 for line in lines):
        raise ValueError("native row/line limit exceeded; narrow selection")
    return lines


def _value(value):
    value = value.strip()
    if len(value) > 4096:
        raise ValueError("native field limit exceeded")
    return None if value in {"", "-", "N/A"} else value


def _count(value):
    value = _value(value)
    if value is None:
        return None
    if not re.fullmatch(r"[0-9]{1,15}", value):
        raise ValueError("expected a nonnegative native count or unavailable marker")
    return int(value)


def _parts(line, fields, *, free_tail=False):
    parts = [value.strip() for value in line.split("|", fields - 1 if free_tail else -1)]
    if len(parts) != fields:
        raise ValueError("unsupported native column shape")
    return parts


def _job_rows(text, backend):
    lines = _lines(text)
    if backend == "lsf":
        header = _parts(lines.pop(0), 5) if lines and lines[0].count("|") == 4 else (
            _parts(lines.pop(0), 3) if lines else [])
        if header not in [["JOBID", "JOBINDEX", "STAT", "QUEUE", "PEND_REASON"],
                          ["JOBID", "STAT", "JOB_NAME"]]:
            raise ValueError("unsupported bjobs header")
    legacy = backend == "lsf" and len(header) == 3
    rows = {}
    for line in lines:
        if backend == "slurm":
            job_id, status, queue, reason = _parts(line, 4, free_tail=True)
        elif legacy:
            job_id, status, name = _parts(line, 3, free_tail=True)
            queue, reason = "-", "-"
            _value(name)  # Validate legacy text without extending the row schema.
        else:
            job_id, index, status, queue, reason = _parts(line, 5, free_tail=True)
            if "[" in job_id:
                if index != job_id.split("[", 1)[1][:-1]:
                    raise ValueError("inconsistent LSF array identity")
            elif index not in {"0", "-"}:
                if not re.fullmatch(r"[1-9][0-9]{0,9}", index):
                    raise ValueError("unsupported LSF array index")
                job_id += "[" + index + "]"
        if not JOB[backend].fullmatch(job_id) or job_id in rows:
            raise ValueError("unsupported or duplicate native job identity")
        if not STATE.fullmatch(status):
            raise ValueError("native job state unavailable or malformed")
        if _value(queue) is not None:
            for partition in queue.split(","):
                _name(partition)
        rows[job_id] = dict(job_id=job_id, status=status, queue=_value(queue), reason=_value(reason))
    return rows, legacy


def _queue_rows(outputs, request):
    values = request["selection"]["queues"]
    rows = {}
    if request["backend"] == "lsf":
        lines = _lines(outputs["bqueues"])
        if not lines or _parts(lines.pop(0), 6) != ["QUEUE_NAME", "STATUS", "NJOBS", "PEND", "RUN", "SUSP"]:
            raise ValueError("unsupported bqueues header")
        for line in lines:
            name, status, *counts = _parts(line, 6)
            if name not in values or name in rows:
                raise ValueError("unselected or duplicate queue identity")
            rows[name] = dict(queue=name, status=_value(status), unit="task_slots",
                              **dict(zip(("njobs", "pend", "run", "susp"), map(_count, counts))))
    else:
        for line in _lines(outputs["sinfo"]):
            name, status = _parts(line, 2)
            if name not in values or (name in rows and rows[name]["status"] != _value(status)):
                raise ValueError("unselected or conflicting partition identity")
            rows[name] = dict(queue=name, status=_value(status), unit="jobs", jobs_total=0, jobs_by_state={})
        jobs, _ = _job_rows(outputs["squeue"], "slurm")
        for job in jobs.values():
            partitions = job["queue"].split(",") if job["queue"] else []
            selected = set(partitions) & set(values)
            if not selected or not selected <= rows.keys():
                raise ValueError("job partition missing from selected sinfo observation")
            for partition in selected:
                rows[partition]["jobs_total"] += 1
                counts = rows[partition]["jobs_by_state"]
                counts[job["status"]] = counts.get(job["status"], 0) + 1
    return rows


def _lsf_gpus(text, values):
    lines = _lines(text)
    header = lines.pop(0).split() if lines else []
    if (len(header) not in {9, 10} or header[0] not in {"HOST_NAME", "HOST"}
            or header[1] not in {"GPU_ID", "ID"}
            or header[2:9] != ["MODEL", "MUSED", "MRSV", "NJOBS", "RUN", "SUSP", "RSV"]
            or (len(header) == 10 and header[-1] != "VENDOR")):
        raise ValueError("unsupported bhosts -gpu header")
    rows, node = {}, None
    for line in lines:
        fields = line.split()
        if len(fields) == len(header):
            node = fields.pop(0)
        elif len(fields) != len(header) - 1 or node is None:
            raise ValueError("unsupported GPU row or orphan host continuation")
        if node not in values:
            raise ValueError("unselected GPU node")
        gpu_id, model, mused, mrsv, njobs, run, susp, rsv, *vendor = fields
        if not re.fullmatch(r"0|[1-9][0-9]{0,9}", gpu_id):
            raise ValueError("unsupported GPU identity; MIG instance rows are not physical devices")
        for memory in (mused, mrsv):
            if _value(memory) is not None and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[KMGTPE]?(?:B)?", memory):
                raise ValueError("unsupported GPU memory unit or row shape")
        row = dict(node=node, gpu_id=gpu_id, model=_value(model), mused=_value(mused), mrsv=_value(mrsv),
                   njobs=_count(njobs), run=_count(run), susp=_count(susp), rsv=_count(rsv),
                   unit="jobs_per_reported_device", eligibility=None)
        if vendor:
            row["vendor"] = _value(vendor[0])
        key = (node, gpu_id)
        if key in rows and rows[key] != row:
            raise ValueError("conflicting duplicate GPU identity")
        rows[key] = row
    return list(rows.values())


def _slurm_gpus(text, values):
    rows = {}
    for line in _lines(text):
        # These trailing free-text fields are not a source of structured values.
        line = re.split(r"\s(?:Reason|Comment|Extra|KV)=", line, maxsplit=1)[0]
        matches = list(re.finditer(r"(?:^|\s)([A-Za-z][A-Za-z0-9_]*)=", line))
        fields = {}
        if not matches or matches[0].start() != 0:
            raise ValueError("unsupported scontrol node record")
        for position, match in enumerate(matches):
            key = match[1]
            end = matches[position + 1].start() if position + 1 < len(matches) else len(line)
            if key in fields:
                raise ValueError("duplicate scontrol field")
            fields[key] = _value(line[match.end():end])
        if not {"NodeName", "State", "Partitions", "Gres", "GresUsed"} <= fields.keys():
            raise ValueError("scontrol node record lacks required detailed GRES fields")
        node = fields["NodeName"]
        if node not in values or not fields["State"] or not STATE.fullmatch(fields["State"]):
            raise ValueError("unselected node or unavailable node state")
        partitions = fields["Partitions"]
        partitions = None if partitions is None else ([] if partitions == "(null)" else partitions.split(","))
        for partition in partitions or []:
            _name(partition)
        row = dict(node=node, status=fields["State"], partitions=None if partitions is None else sorted(set(partitions)),
                   gres=fields["Gres"], gres_used=fields["GresUsed"], unit="native_gres", eligibility=None)
        if node in rows:
            if any(row[key] != rows[node][key] for key in row if key != "partitions"):
                raise ValueError("conflicting duplicate node identity")
            previous = rows[node]["partitions"]
            if partitions is None or previous is None:
                if partitions != previous:
                    raise ValueError("conflicting duplicate node partitions")
            else:
                row["partitions"] = sorted(set(partitions) | set(previous))
        rows[node] = row
    return list(rows.values())


def _missing(request, value):
    kind, backend = request["kind"], request["backend"]
    if kind == "jobs":
        return dict(job_id=value, status=None, queue=None, reason="not observed; completion/accounting unknown")
    if kind == "queues":
        if backend == "lsf":
            return dict(queue=value, status=None, njobs=None, pend=None, run=None, susp=None, unit="task_slots")
        return dict(queue=value, status=None, jobs_total=None, jobs_by_state=None, unit="jobs")
    if backend == "lsf":
        return dict(node=value, gpu_id=None, model=None, mused=None, mrsv=None, njobs=None, run=None,
                    susp=None, rsv=None, unit="jobs_per_reported_device", eligibility=None)
    return dict(node=value, status=None, partitions=None, gres=None, gres_used=None, unit="native_gres", eligibility=None)


def normalize(envelope, request):
    """Validate a bound capture and return the stable receipt-refresh envelope."""
    commands = _capture(envelope, request)
    values = _validate_request(request)
    result = {key: request[key] for key in ("kind", "backend", "cluster")}
    result.update(observed_at=envelope["observed_at"], complete=False, rows=[], errors=[])
    errors = result["errors"]
    for command in commands:
        if command["error"] or command["returncode"] != 0 or command["stderr"].strip():
            errors.append(f"{command['source']} query failed (exit {command['returncode']}): "
                          + (command["error"] or command["stderr"] or "nonzero/missing exit status")[:1024])
    fallback = [_missing(request, value) for value in values]
    if errors:
        result["rows"] = fallback
        return result
    outputs = {command["source"]: command["stdout"] for command in commands}
    kind, backend = request["kind"], request["backend"]
    try:
        if kind == "jobs":
            rows, legacy = _job_rows(outputs["bjobs" if backend == "lsf" else "squeue"], backend)
            if not rows.keys() <= set(values):
                raise ValueError("unselected job identity; parent/array substitution is not allowed")
            result["rows"] = [rows.get(value, _missing(request, value)) for value in values]
            for value in values:
                if value not in rows:
                    errors.append(f"job {value} not observed; no accounting or completion inference")
                elif not legacy and rows[value]["queue"] is None:
                    errors.append(f"job {value} has an unavailable queue")
        elif kind == "queues":
            rows = _queue_rows(outputs, request)
            result["rows"] = [rows.get(value, _missing(request, value)) for value in values]
            for row in result["rows"]:
                if any(value is None for value in row.values()):
                    errors.append(f"queue {row['queue']} has missing or unavailable fields")
        else:
            rows = (_lsf_gpus(outputs["bhosts"], values) if backend == "lsf"
                    else _slurm_gpus(outputs["scontrol"], values))
            for value in values:
                if not any(row["node"] == value for row in rows):
                    rows.append(_missing(request, value))
                    errors.append(f"node {value} not observed; GPU capacity unknown")
            for row in rows:
                if any(value is None for key, value in row.items() if key != "eligibility"):
                    errors.append(f"node {row['node']} has unavailable native GPU fields")
            result["rows"] = sorted(rows, key=lambda row: (values.index(row["node"]), row.get("gpu_id") or ""))
        if len(result["rows"]) > MAX_ROWS or len(errors) > MAX_ROWS:
            raise ValueError("normalized row/error limit exceeded; narrow selection")
    except ValueError as exc:
        result["rows"] = fallback
        result["errors"] = [str(exc)]
    result["complete"] = not result["errors"]
    return result


def render(result, timezone="UTC"):
    """Render one escaped Markdown observation, with a total 64 KiB output cap."""
    sections = [display.table(["Backend", "Cluster", "Observed", "Complete"], [[
        result["backend"], result["cluster"], display.timestamp(result["observed_at"], timezone),
        "Yes" if result["complete"] else "No"]])]
    rows, kind, backend = result["rows"], result["kind"], result["backend"]
    if kind == "jobs":
        sections.append(display.table(["Job", "State", "Queue", "Expected finish"], [
            [row["job_id"], row["status"], row["queue"], display.eta_text(None, timezone)] for row in rows]))
        reasons = [[row["job_id"], row["reason"]] for row in rows if row["reason"]]
        if reasons:
            sections.append(display.table(["Job", "Native reason / observation gap"], reasons))
    elif kind == "queues" and backend == "lsf":
        sections.append(display.table(["Queue", "State", "NJOBS", "PEND", "RUN", "SUSP", "Units"], [
            [row[key] for key in ("queue", "status", "njobs", "pend", "run", "susp", "unit")] for row in rows]))
    elif kind == "queues":
        sections.append(display.table(["Partition", "State", "Jobs", "Jobs by native state", "Units"], [
            [row["queue"], row["status"], row["jobs_total"],
             None if row["jobs_by_state"] is None else ", ".join(f"{k}: {v}" for k, v in sorted(row["jobs_by_state"].items())),
             row["unit"]] for row in rows]))
    elif backend == "lsf":
        sections.append(display.table(["Node", "GPU ID", "Model", "MUSED", "MRSV", "NJOBS", "RUN", "SUSP", "RSV", "Units", "Eligibility"], [
            [row[key] for key in ("node", "gpu_id", "model", "mused", "mrsv", "njobs", "run", "susp", "rsv", "unit", "eligibility")]
            for row in rows]))
    else:
        sections.append(display.table(["Node", "State", "Partitions", "GRES", "GRES used", "Units", "Eligibility"], [
            [row["node"], row["status"], None if row["partitions"] is None else ",".join(row["partitions"]),
             row["gres"], row["gres_used"], row["unit"], row["eligibility"]]
            for row in rows]))
    if kind == "gpus":
        sections.append("Native GPU observations are not free capacity or job eligibility. No physical/MIG/share totals are inferred.\n")
    if result["errors"]:
        sections.append(display.table(["Observation errors"], [[error] for error in result["errors"]]))
    output = "\n".join(sections)
    if len(output.encode("utf-8")) > MAX_OUTPUT_BYTES:
        raise ValueError("total report output limit exceeded; narrow selection")
    return output


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) > 512 or sum(len(repr(value).encode("utf-8")) + 1 for value in argv) > 32768:
        sys.stderr.write('{"error": "CLI argument size limit exceeded; narrow selection"}\n')
        return 2
    if any(not value.isprintable() for value in argv):
        sys.stderr.write('{"error": "CLI arguments must contain only printable characters"}\n')
        return 2
    parser = argparse.ArgumentParser(prog="scheduler.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("kind", choices=tuple(SELECTION_KEY))
    parser.add_argument("--backend", choices=tuple(JOB), required=True)
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--host", help="caller-verified SSH alias; existing known host key required")
    selection = parser.add_mutually_exclusive_group(required=True)
    for flag in ("ids", "queues", "nodes"):
        selection.add_argument("--" + flag, nargs="+")
    parser.add_argument("--timezone", default="UTC")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--input", type=Path, help="zero-network capture envelope readback")
    args = parser.parse_args(argv)
    try:
        display.timestamp("2000-01-01T00:00:00Z", args.timezone)
        supplied = {key: [part for value in getattr(args, key) for part in value.split(",")]
                    for key in ("ids", "queues", "nodes") if getattr(args, key) is not None}
        request = dict(kind=args.kind, backend=args.backend, cluster=args.cluster, selection=supplied)
        command_plan(request)
        if args.input and args.host:
            raise ValueError("--input and --host are mutually exclusive")
        result = normalize(read_capture(args.input), request) if args.input else query(request, host=args.host)
        output = json.dumps(result, ensure_ascii=True, sort_keys=True) + "\n" if args.json else render(result, args.timezone)
        if len(output.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise ValueError("total output limit exceeded; narrow selection")
        sys.stdout.write(output)
        return 0 if result["complete"] else 1
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        sys.stderr.write(json.dumps({"error": str(exc)[:512]}, ensure_ascii=True) + "\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
