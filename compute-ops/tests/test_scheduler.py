"""Synthetic, offline scheduler contracts. No cluster, account or host captures."""

import importlib.util
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS / "scheduler.py"
STAMP = "2026-12-10T22:00:00+00:00"
sys.path.insert(0, str(SCRIPTS))


def module():
    assert SCRIPT.is_file(), "scheduler implementation is missing"
    spec = importlib.util.spec_from_file_location("scheduler_under_test", SCRIPT)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def request(kind="jobs", backend="slurm", selected=("71_2", "72")):
    return dict(kind=kind, backend=backend, cluster="synthetic", selection={
        {"jobs": "ids", "queues": "queues", "gpus": "nodes"}[kind]: list(selected)
    })


def captured(req=None, outputs=None):
    req = req or request()
    outputs = outputs or [("squeue", "71_2|PENDING|batch|Priority\n72|RUNNING|batch|None\n")]
    return {**req, "observed_at": STAMP, "commands": [
        dict(source=source, returncode=0, stdout=stdout, stderr="", error=None)
        for source, stdout in outputs
    ]}


def parsed(req=None, outputs=None):
    req = req or request()
    return module().normalize(captured(req, outputs), req)


def test_normalized_contract_exact_job_ids_native_states_and_time():
    result = parsed()
    assert set(result) == {"kind", "backend", "cluster", "observed_at", "complete", "rows", "errors"}
    assert result["observed_at"] == STAMP and result["complete"] is True
    assert result["errors"] == []
    assert result["rows"] == [
        dict(job_id="71_2", status="PENDING", queue="batch", reason="Priority"),
        dict(job_id="72", status="RUNNING", queue="batch", reason="None"),
    ]


def test_missing_and_unknown_jobs_are_not_completed():
    result = parsed(outputs=[("squeue", "71_2|FUTURE_STATE|batch|future\n")])
    assert result["complete"] is False and result["errors"]
    assert result["rows"][0]["status"] == "FUTURE_STATE"
    assert result["rows"][1]["job_id"] == "72"
    assert result["rows"][1]["status"] is None
    assert "not observed" in result["rows"][1]["reason"]


@pytest.mark.parametrize("output", [
    "71|RUNNING|batch|None\n", "71_[2-9]|PENDING|batch|Priority\n",
    "71_2|RUNNING|batch\n", "71_2|RUNNING|batch|None\n71_2|RUNNING|batch|None\n",
    "71_2|-|batch|None\n", "malformed\n", "\x1b[0m71_2|RUNNING|batch|None\n",
])
def test_malformed_unselected_duplicate_or_compressed_jobs_are_incomplete(output):
    result = parsed(outputs=[("squeue", output)])
    assert not result["complete"] and result["errors"]
    assert len(result["rows"]) == 2


@pytest.mark.parametrize("change", [
    {"returncode": 1}, {"stderr": "scheduler unavailable"},
    {"returncode": None, "error": "timeout"}, {"error": "output limit"},
])
def test_query_failure_is_not_an_empty_success(change):
    req = request()
    envelope = captured(req, [("squeue", "")])
    envelope["commands"][0].update(change)
    result = module().normalize(envelope, req)
    assert not result["complete"] and result["errors"]
    assert all(row["status"] is None for row in result["rows"])


def test_lsf_native_array_index_is_not_replaced_by_parent_or_job_name():
    req = request(backend="lsf", selected=("81[3]", "82"))
    result = parsed(req, [("bjobs", "JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n"
                          "81|3|RUN|batch|-\n82|0|PSUSP|batch|Job held\n")])
    assert result["complete"]
    assert [r["job_id"] for r in result["rows"]] == ["81[3]", "82"]
    assert result["rows"][0] == dict(job_id="81[3]", status="RUN", queue="batch", reason=None)
    bad = parsed(req, [("bjobs", "JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n"
                       "81[3]|4|RUN|batch|-\n")])
    assert not bad["complete"]


def test_lsf_known_three_column_capture_keeps_absent_queue_unknown():
    req = request(backend="lsf", selected=("81[3]",))
    result = parsed(req, [("bjobs", "JOBID|STAT|JOB_NAME\n81[3]|RUN|synthetic|name[3]\n")])
    assert result["complete"] and result["rows"][0]["queue"] is None
    assert result["rows"][0] == dict(job_id="81[3]", status="RUN", queue=None, reason=None)
    missing = parsed(req, [("bjobs", "JOBID|STAT|JOB_NAME\n81|RUN|synthetic[3]\n")])
    assert not missing["complete"] and missing["rows"][0]["status"] is None


def test_lsf_empty_diagnostic_does_not_prove_selected_job_completion():
    req = request(backend="lsf", selected=("81",))
    result = parsed(req, [("bjobs", "No unfinished job found\n")])
    assert not result["complete"] and result["rows"][0]["status"] is None


def test_lsf_queue_counts_are_task_slots_and_unavailable_is_not_zero():
    req = request("queues", "lsf", ("batch", "empty"))
    result = parsed(req, [("bqueues", "QUEUE_NAME|STATUS|NJOBS|PEND|RUN|SUSP\n"
                          "batch|Open:Active|12|4|8|-\nempty|Closed:Inactive|0|0|0|0\n")])
    assert not result["complete"]
    assert result["rows"][0] == dict(queue="batch", status="Open:Active", unit="task_slots",
                                     njobs=12, pend=4, run=8, susp=None)
    assert result["rows"][1]["njobs"] == 0


def test_slurm_queue_counts_jobs_and_deduplicates_partition_state_rows():
    req = request("queues", "slurm", ("batch", "empty"))
    result = parsed(req, [("sinfo", "batch|up\nbatch|up\nempty|down\n"),
                          ("squeue", "71_2|PENDING|batch|Priority\n72|RUNNING|batch|None\n")])
    assert result["complete"]
    assert result["rows"][0] == dict(queue="batch", status="up", unit="jobs", jobs_total=2,
                                     jobs_by_state={"PENDING": 1, "RUNNING": 1})
    assert result["rows"][1]["jobs_total"] == 0
    failed = captured(req, [("sinfo", "batch|up\nempty|down\n"), ("squeue", "")])
    failed["commands"][1]["returncode"] = 1
    result = module().normalize(failed, req)
    assert not result["complete"]
    assert all(r["jobs_total"] is None for r in result["rows"])


LSF_GPUS = ("HOST_NAME GPU_ID MODEL MUSED MRSV NJOBS RUN SUSP RSV\n"
            "node-a 0 SyntheticGPU 128M 0M 2 0 1 1\n"
            "       1 SyntheticGPU - 0M 0 0 0 0\n")
SLURM_GPU = ("NodeName=node-a Arch=x86_64 Gres=gpu:synthetic:2,mps:200 "
             "State=MIXED+DRAIN Partitions=batch,other "
             "GresUsed=gpu:synthetic:1(IDX:0),mps:50(IDX:0) Reason=synthetic note\n")


@pytest.mark.parametrize("header", ["GPU_ID", "ID"])
def test_lsf_per_device_gpu_rows_keep_reservations_memory_and_continuations(header):
    req = request("gpus", "lsf", ("node-a",))
    result = parsed(req, [("bhosts", LSF_GPUS.replace("GPU_ID", header))])
    assert not result["complete"]  # One native memory field is unavailable.
    first, second = result["rows"]
    assert (first["node"], first["gpu_id"]) == ("node-a", "0")
    assert (second["node"], second["gpu_id"]) == ("node-a", "1")
    assert first["run"] == 0 and first["rsv"] == 1 and first["susp"] == 1
    assert first["mused"] == "128M" and second["mused"] is None
    assert first["unit"] == "jobs_per_reported_device"
    assert first["eligibility"] is None and "free" not in first


def test_lsf_gpu_identity_is_deduplicated_but_conflicts_are_rejected():
    req = request("gpus", "lsf", ("node-a",))
    line = "node-a 0 SyntheticGPU 0M 0M 0 0 0 0\n"
    header = LSF_GPUS.splitlines()[0] + "\n"
    result = parsed(req, [("bhosts", header + line * 2)])
    assert result["complete"] and len(result["rows"]) == 1
    bad = parsed(req, [("bhosts", header + line + line.replace("0M 0M", "1M 0M"))])
    assert not bad["complete"] and bad["errors"]


@pytest.mark.parametrize("output", [
    "HOST_NAME GPU_ID MODEL MUSED MRSV NJOBS RUN SUSP RSV\n  0 SyntheticGPU 0M 0M 0 0 0 0\n",
    "HOST_NAME GPU_ID MODEL MUSED MRSV NJOBS RUN SUSP RSV\nnode-a 0 MIG shape unknown\n",
    "HOST_NAME GPU_ID MODEL MUSED MRSV NJOBS RUN SUSP RSV\n",
])
def test_lsf_gpu_unsupported_or_missing_node_is_not_zero_devices(output):
    result = parsed(request("gpus", "lsf", ("node-a",)), [("bhosts", output)])
    assert not result["complete"] and result["errors"]


def test_slurm_gres_is_native_not_physical_capacity_or_eligibility():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", SLURM_GPU + SLURM_GPU)])
    assert result["complete"] and len(result["rows"]) == 1
    row = result["rows"][0]
    assert row["partitions"] == ["batch", "other"]
    assert row["gres"] == "gpu:synthetic:2,mps:200"
    assert row["gres_used"] == "gpu:synthetic:1(IDX:0),mps:50(IDX:0)"
    assert row["unit"] == "native_gres" and row["eligibility"] is None
    assert not {"free", "total", "allocated"} & row.keys()


def test_slurm_overlapping_partition_nodes_merge_only_compatible_identity():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", SLURM_GPU.replace("batch,other", "batch") +
                           SLURM_GPU.replace("batch,other", "other"))])
    assert result["complete"] and len(result["rows"]) == 1
    assert result["rows"][0]["partitions"] == ["batch", "other"]
    conflict = parsed(req, [("scontrol", SLURM_GPU + SLURM_GPU.replace("State=MIXED", "State=DOWN"))])
    assert not conflict["complete"]


def test_slurm_missing_gres_usage_and_malformed_key_value_do_not_mean_idle():
    req = request("gpus", "slurm", ("node-a",))
    for output in [SLURM_GPU.replace("GresUsed=", "Other="), SLURM_GPU + "broken\n",
                   SLURM_GPU.replace("State=MIXED+DRAIN", "State=IDLE State=DOWN")]:
        assert not parsed(req, [("scontrol", output)])["complete"]


@pytest.mark.parametrize("req", [
    request(selected=()), request(selected=("71", "71")), request(selected=("71_[1-4]",)),
    request(selected=("0",)), request(selected=("71;touch bad",)),
    request(backend="lsf", selected=("71[1-4]",)), request("gpus", "lsf", ("all",)),
    request("queues", "slurm", ("*",)), request("queues", "slurm", ("-x",)),
    {**request(), "cluster": "all"}, {**request(), "cluster": "site;uname"},
    {**request(), "cluster": "a,b"}, {**request(), "selection": {"nodes": ["node-a"]}},
])
def test_ambiguous_unbounded_or_injected_selectors_are_rejected(req):
    with pytest.raises(ValueError):
        module().command_plan(req)


def test_fixed_native_allowlist_and_array_contracts():
    sc = module()
    assert sc.command_plan(request())[0] == ("squeue", [
        "squeue", "--clusters=synthetic", "--noheader", "--array", "--states=all",
        "--format=%i|%T|%P|%r", "--jobs=71_2,72"])
    assert sc.command_plan(request(backend="lsf", selected=("81[3]",)))[0] == ("bjobs", [
        "bjobs", "-a", "-o", "jobid:128 jobindex stat queue pend_reason delimiter='|'", "81[3]"])
    assert sc.command_plan(request("queues", "lsf", ("batch",)))[0] == ("bqueues", [
        "bqueues", "-o", "queue_name status njobs pend run susp delimiter='|'", "batch"])
    assert sc.command_plan(request("gpus", "lsf", ("node-a",)))[0] == ("bhosts", [
        "bhosts", "-gpu", "-w", "node-a"])
    assert sc.command_plan(request("gpus", "slurm", ("node-a",)))[0] == ("scontrol", [
        "scontrol", "--clusters=synthetic", "--details", "--oneliner", "show", "nodes", "node-a"])


@pytest.mark.parametrize("host", ["-oProxyCommand=x", "host;id", "user@host", "host name", "host\n", "$(id)", "ssh://host"])
def test_ssh_host_injection_rejected_before_start(host, monkeypatch):
    sc = module()
    monkeypatch.setattr(sc.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not start"))
    with pytest.raises(ValueError):
        sc.query(request(), host=host)


def test_ssh_has_strict_checks_and_single_quoted_remote_argv(monkeypatch):
    sc = module()
    calls = []

    def fake(argv, **kw):
        calls.append((argv, kw))
        return dict(returncode=0, stdout="JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n81|3|RUN|batch|-\n",
                    stderr="", error=None)

    monkeypatch.setattr(sc, "capture_process", fake)
    sc.query(request(backend="lsf", selected=("81[3]",)), host="verified-synthetic-alias")
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv[0] == "ssh" and "BatchMode=yes" in argv and "StrictHostKeyChecking=yes" in argv
    assert "ConnectTimeout=10" in argv and "ConnectionAttempts=1" in argv
    assert "PermitLocalCommand=no" in argv and "ClearAllForwardings=yes" in argv
    assert argv[-2] == "verified-synthetic-alias"
    remote = shlex.split(argv[-1])
    assert remote[-1] == "81[3]" and remote[-2] == "jobid:128 jobindex stat queue pend_reason delimiter='|'"
    assert "LC_ALL=C" in remote and "TZ=UTC" in remote


@pytest.mark.parametrize("change", [
    {"observed_at": "2026-12-10T22:00:00"}, {"cluster": "wrong"}, {"backend": "lsf"},
    {"selection": {"ids": ["71_2"]}}, {"commands": []}, {"commands": [{"source": "sbatch"}]},
])
def test_capture_binding_timestamp_and_commands_are_validated(change):
    with pytest.raises(ValueError):
        module().normalize({**captured(), **change}, request())


def test_table_uses_shared_escaping_unknown_eta_and_timezone():
    sc = module()
    result = parsed(outputs=[("squeue", "71_2|PENDING|batch|unsafe|<x>[link]\n72|RUNNING|batch|None\n")])
    value = sc.render(result, timezone="America/Chicago")
    assert "| Job | State | Queue | Expected finish |" in value
    assert "2026-12-10 16:00 CST" in value
    assert "Unknown" in value and "&lt;x&gt;" in value and "\\|" in value
    assert "<x>" not in value
    with pytest.raises(ValueError):
        sc.render(result, timezone="Invalid/Zone")


def cli(tmp_path, *args, env=None):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                          cwd=tmp_path, env=env or {**os.environ, "PATH": ""},
                          capture_output=True, text=True, timeout=5)


def test_cli_readback_is_zero_network_and_preserves_time(tmp_path):
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(captured()), encoding="utf-8")
    result = cli(tmp_path, "jobs", "--backend", "slurm", "--cluster", "synthetic",
                 "--ids", "71_2,72", "--input", path, "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["observed_at"] == STAMP
    assert result.stderr == ""


def test_cli_incomplete_emits_normalized_json_and_nonzero_exit(tmp_path):
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(captured(outputs=[("squeue", "")])), encoding="utf-8")
    result = cli(tmp_path, "jobs", "--backend", "slurm", "--cluster", "synthetic",
                 "--ids", "71_2", "72", "--input", path, "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["complete"] is False


@pytest.mark.parametrize("body", ['{"kind":"jobs","kind":"gpus"}', '{"a":NaN}', '[', '[]'])
def test_capture_rejects_malformed_duplicate_nonfinite_json(tmp_path, body):
    path = tmp_path / "bad.json"
    path.write_text(body)
    with pytest.raises(ValueError):
        module().read_capture(path)


def test_capture_rejects_symlink_fifo_and_oversize(tmp_path):
    sc = module()
    path = tmp_path / "big.json"
    path.write_bytes(b" " * (sc.MAX_CAPTURE_BYTES + 1))
    link = tmp_path / "link"
    link.symlink_to(path)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for target in (path, link, fifo):
        with pytest.raises(ValueError):
            sc.read_capture(target)


def fake_executable(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    path.chmod(0o700)
    return path


def test_actual_local_fake_scheduler_has_fixed_locale_and_no_ambient_filters(tmp_path, monkeypatch):
    fake_executable(tmp_path, "squeue", "import os, sys\n"
                    "assert os.environ['LC_ALL']=='C' and os.environ['TZ']=='UTC'\n"
                    "assert 'SQUEUE_USERS' not in os.environ\n"
                    "assert '--jobs=71_2,72' in sys.argv\n"
                    "print('71_2|PENDING|batch|Priority\\n72|RUNNING|batch|None')\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SQUEUE_USERS", "unwanted-filter")
    result = module().query(request())
    assert result["complete"] and result["rows"][1]["status"] == "RUNNING"
    assert result["observed_at"] != STAMP


def test_actual_process_size_is_bounded_during_both_pipes(tmp_path):
    sc = module()
    fake = fake_executable(tmp_path, "synthetic", "import os, time\n"
                           "os.write(1, b'x'*700)\nos.write(2, b'y'*700)\ntime.sleep(5)\n")
    start = time.monotonic()
    result = sc.capture_process([str(fake)], timeout=1, max_bytes=1024)
    assert time.monotonic() - start < 2
    assert "limit" in result["error"]
    assert len(result["stdout"].encode()) + len(result["stderr"].encode()) <= 1024


def test_actual_process_timeout_covers_inherited_pipes_and_no_output(tmp_path):
    sc = module()
    fake = fake_executable(tmp_path, "synthetic", "import os, time\n"
                           "if os.fork() == 0: time.sleep(5)\n")
    start = time.monotonic()
    result = sc.capture_process([str(fake)], timeout=0.15, max_bytes=1024)
    assert time.monotonic() - start < 2
    assert "timeout" in result["error"]


def test_missing_executable_nonzero_exit_and_invalid_utf8_are_not_success(tmp_path):
    sc = module()
    result = sc.capture_process([str(tmp_path / "missing")], timeout=1, max_bytes=1024)
    assert result["error"] and result["returncode"] is None
    fake = fake_executable(tmp_path, "synthetic", "import os\nos.write(1,b'\\xff')\n")
    assert sc.capture_process([str(fake)], timeout=1, max_bytes=1024)["error"]


def test_query_never_retries_failed_command(monkeypatch):
    sc = module()
    calls = []

    def failed(argv, **kw):
        calls.append(argv)
        return dict(returncode=1, stdout="", stderr="denied", error=None)

    monkeypatch.setattr(sc, "capture_process", failed)
    result = sc.query(request())
    assert len(calls) == 1 and result["complete"] is False


@pytest.mark.parametrize("text_field", ["Reason", "Comment", "Extra", "KV"])
def test_free_text_cannot_supply_missing_scontrol_fields(text_field):
    req = request("gpus", "slurm", ("node-a",))
    native = ("NodeName=node-a State=IDLE Partitions=batch Gres=gpu:synthetic:2 "
              f"{text_field}=synthetic note GresUsed=gpu:synthetic:0\n")
    result = parsed(req, [("scontrol", native)])
    assert not result["complete"] and result["rows"][0]["gres_used"] is None


def test_legitimate_free_text_after_complete_node_does_not_change_resources():
    req = request("gpus", "slurm", ("node-a",))
    native = SLURM_GPU.replace("Reason=synthetic note", "Reason=do not trust GresUsed=gpu:0")
    result = parsed(req, [("scontrol", native)])
    assert result["complete"]
    assert result["rows"][0]["gres_used"] == "gpu:synthetic:1(IDX:0),mps:50(IDX:0)"


def test_unavailable_node_partitions_remain_unknown_not_empty():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", SLURM_GPU.replace("Partitions=batch,other", "Partitions=-"))])
    assert not result["complete"]
    assert result["rows"][0]["partitions"] is None
    assert "Unknown" in module().render(result)


@pytest.mark.parametrize("returncode,error", [(0, None), (1, None), (None, "query timeout")])
def test_unobserved_node_partitions_remain_unknown(returncode, error):
    req = request("gpus", "slurm", ("node-a",))
    envelope = captured(req, [("scontrol", "")])
    envelope["commands"][0].update(returncode=returncode, error=error)
    result = module().normalize(envelope, req)
    assert not result["complete"] and result["errors"]
    assert result["rows"] == [dict(node="node-a", status=None, partitions=None,
                                   gres=None, gres_used=None, unit="native_gres", eligibility=None)]


def test_unobserved_node_partition_cell_renders_unknown():
    sc = module()
    req = request("gpus", "slurm", ("node-a",))
    envelope = captured(req, [("scontrol", "")])
    envelope["commands"][0]["returncode"] = 1
    rendered = sc.render(sc.normalize(envelope, req))
    assert "| node-a | Unknown | Unknown | Unknown | Unknown | native\\_gres | Unknown |" in rendered


def test_explicitly_empty_node_partitions_remain_empty():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", SLURM_GPU.replace("Partitions=batch,other", "Partitions=(null)"))])
    assert result["complete"] and result["rows"][0]["partitions"] == []
    assert "| node-a | MIXED+DRAIN |  |" in module().render(result)


def test_gpu_noncanonical_numeric_aliases_are_rejected_not_counted_twice():
    req = request("gpus", "lsf", ("node-a",))
    native = LSF_GPUS.splitlines()[0] + "\nnode-a 0 SyntheticGPU 0M 0M 0 0 0 0\n"
    native += "node-a 00 SyntheticGPU 0M 0M 0 0 0 0\n"
    assert not parsed(req, [("bhosts", native)])["complete"]


def test_capture_is_utf8_not_auto_detected_utf16(tmp_path):
    path = tmp_path / "utf16.json"
    path.write_bytes(json.dumps(captured()).encode("utf-16"))
    with pytest.raises(ValueError):
        module().read_capture(path)


def test_actual_read_error_is_normalized_and_process_is_reaped(tmp_path, monkeypatch):
    sc = module()
    fake = fake_executable(tmp_path, "synthetic", "import os,time\nos.write(1,b'x')\ntime.sleep(5)\n")
    original_popen, original_read = sc.subprocess.Popen, sc.os.read
    children = []

    def start(*args, **kwargs):
        child = original_popen(*args, **kwargs)
        children.append(child)
        return child

    def broken_read(fd, count):
        if children and fd in (children[0].stdout.fileno(), children[0].stderr.fileno()):
            raise OSError("synthetic read error")
        return original_read(fd, count)

    monkeypatch.setattr(sc.subprocess, "Popen", start)
    monkeypatch.setattr(sc.os, "read", broken_read)
    result = sc.capture_process([str(fake)], timeout=1, max_bytes=1024)
    assert "I/O" in result["error"] and children[0].poll() is not None


def test_remote_environment_cannot_select_future_nodes(monkeypatch):
    sc = module()
    commands = []

    def fake(argv, **kwargs):
        commands.append(argv)
        return dict(returncode=0, stdout="", stderr="", error=None)

    monkeypatch.setattr(sc, "capture_process", fake)
    sc.query(request("queues", "slurm", ("batch",)), host="verified-synthetic-alias")
    assert "SCONTROL_FUTURE" in shlex.split(commands[0][-1])


def test_total_report_limit_includes_metadata_and_reason_notes(tmp_path):
    req = request(selected=tuple(str(i) for i in range(100, 228)))
    output = "".join(f"{job}|RUNNING|batch|{'x' * 470}\n" for job in req["selection"]["ids"])
    envelope = captured(req, [("squeue", output)])
    sc = module()
    result = sc.normalize(envelope, req)
    assert result["complete"]
    with pytest.raises(ValueError, match="total report output limit"):
        sc.render(result)
    path = tmp_path / "large.json"
    path.write_text(json.dumps(envelope))
    result = cli(tmp_path, "jobs", "--backend", "slurm", "--cluster", "synthetic",
                 "--ids", ",".join(req["selection"]["ids"]), "--input", path, "--json")
    assert result.returncode == 2 and not result.stdout and "limit" in result.stderr


def test_query_shared_time_and_bytes_budget_for_two_native_commands(monkeypatch):
    sc = module()
    calls = []

    def fake(argv, **kwargs):
        calls.append(kwargs)
        return dict(returncode=0, stdout="batch|up\n" if argv[0] == "sinfo" else "", stderr="", error=None)

    ticks = iter([100, 100.25, 102])
    monkeypatch.setattr(sc.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(sc, "capture_process", fake)
    result = sc.query(request("queues", "slurm", ("batch",)))
    assert result["complete"]
    assert calls[0]["timeout"] == 14.75 and calls[1]["timeout"] == 13
    assert calls[1]["max_bytes"] == sc.MAX_BYTES - len("batch|up\n")


def test_query_stops_second_command_after_first_failure(monkeypatch):
    sc = module()
    calls = []

    def fake(argv, **kwargs):
        calls.append(argv)
        return dict(returncode=7, stdout="", stderr="synthetic failure", error=None)

    monkeypatch.setattr(sc, "capture_process", fake)
    assert not sc.query(request("queues", "slurm", ("batch",)))["complete"]
    assert len(calls) == 1


@pytest.mark.parametrize("body", ["import time\ntime.sleep(5)\n",
                                 "import os,time\nos.close(1)\nos.close(2)\ntime.sleep(5)\n"])
def test_actual_timeout_also_covers_silence_and_closed_pipes(tmp_path, body):
    fake = fake_executable(tmp_path, "synthetic", body)
    start = time.monotonic()
    result = module().capture_process([str(fake)], timeout=0.15, max_bytes=1024)
    assert time.monotonic() - start < 2 and "timeout" in result["error"]


def test_exact_output_budget_is_success_and_nonzero_exit_preserved(tmp_path):
    sc = module()
    fake = fake_executable(tmp_path, "synthetic", "import os,sys\nos.write(1,b'x'*512)\n"
                           "os.write(2,b'y'*512)\nsys.exit(7)\n")
    result = sc.capture_process([str(fake)], timeout=1, max_bytes=1024)
    assert result["error"] is None and result["returncode"] == 7
    assert len(result["stdout"]) + len(result["stderr"]) == 1024


@pytest.mark.parametrize("backend,status", [("slurm", "COMPLETING"), ("slurm", "COMPLETED"),
                                           ("slurm", "RUNNING"), ("lsf", "UNKWN"), ("lsf", "DONE")])
def test_native_status_is_not_a_resolution_or_inferred_success(backend, status):
    req = request(backend=backend, selected=("71",))
    source, output = ("squeue", f"71|{status}|batch|None\n") if backend == "slurm" else (
        "bjobs", f"JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n71|0|{status}|batch|-\n")
    result = parsed(req, [(source, output)])
    assert result["complete"] and result["rows"][0]["status"] == status
    assert "resolution" not in result["rows"][0]


@pytest.mark.parametrize("kind,backend,outputs", [
    ("jobs", "lsf", [("bjobs", "JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n71|0|RUN|batch|-\n")]),
    ("queues", "lsf", [("bqueues", "QUEUE_NAME|STATUS|NJOBS|PEND|RUN|SUSP\nbatch|Open:Active|8|0|8|0\n")]),
    ("queues", "slurm", [("sinfo", "batch|up\n"), ("squeue", "")]),
    ("gpus", "lsf", [("bhosts", LSF_GPUS.replace("GPU -", "GPU 0M"))]),
    ("gpus", "slurm", [("scontrol", SLURM_GPU)]),
])
def test_actual_fake_native_paths_and_tables(tmp_path, kind, backend, outputs):
    selected = {"jobs": ["71"], "queues": ["batch"], "gpus": ["node-a"]}[kind]
    req = request(kind, backend, tuple(selected))
    for source, output in outputs:
        fake_executable(tmp_path, source, f"import sys\nsys.stdout.write({output!r})\n")
    result = cli(tmp_path, kind, "--backend", backend, "--cluster", "synthetic",
                 "--" + next(iter(req["selection"])), *selected,
                 env={**os.environ, "PATH": str(tmp_path)})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "| Backend | Cluster | Observed | Complete |" in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("fields", [("queues", "jobs"), ("nodes", "queues"), ("ids", "gpus")])
def test_cli_rejects_wrong_selector_and_offline_host_without_processes(tmp_path, fields):
    selector, kind = fields
    result = cli(tmp_path, kind, "--backend", "slurm", "--cluster", "synthetic", "--" + selector, "71")
    assert result.returncode == 2 and not result.stdout


def test_explicit_offline_input_never_spawns_any_child(tmp_path, monkeypatch, capsys):
    sc = module()
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(captured()))
    monkeypatch.setattr(sc.subprocess, "Popen", lambda *a, **kw: pytest.fail("offline must not spawn"))
    argv = ["jobs", "--backend", "slurm", "--cluster", "synthetic", "--ids", "71_2,72", "--input", str(path)]
    assert sc.main(argv + ["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["complete"]
    assert sc.main(argv + ["--host", "verified-synthetic-alias"]) == 2
    assert not capsys.readouterr().out


def test_captured_native_budget_and_native_row_limits_are_enforced():
    sc = module()
    req = request()
    envelope = captured(outputs=[("squeue", " " * (sc.MAX_BYTES + 1))])
    with pytest.raises(ValueError, match="limit"):
        sc.normalize(envelope, req)
    result = parsed(outputs=[("squeue", "71_2|RUNNING|batch|None\n" * (sc.MAX_NATIVE_ROWS + 1))])
    assert not result["complete"] and "limit" in result["errors"][0]


def test_complete_slurm_zero_gres_remains_a_native_value_not_physical_zero():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", "NodeName=node-a State=IDLE Partitions=(null) Gres=(null) GresUsed=(null)\n")])
    assert result["complete"] and result["rows"][0]["gres_used"] == "(null)"
    assert result["rows"][0]["eligibility"] is None


def test_slurm_queue_extra_columns_are_not_a_native_state():
    req = request("queues", "slurm", ("batch",))
    result = parsed(req, [("sinfo", "batch|up|unexpected\n"), ("squeue", "")])
    assert not result["complete"] and result["rows"][0]["jobs_total"] is None


def test_scontrol_malformed_state_cannot_appear_complete():
    req = request("gpus", "slurm", ("node-a",))
    result = parsed(req, [("scontrol", SLURM_GPU.replace("State=MIXED+DRAIN", "State=IDLE stray data"))])
    assert not result["complete"]


def test_docs_define_the_exact_capture_schema_and_limits():
    document = (SCRIPTS.parent / "references" / "reporting.md").read_text()
    for token in ("observed_at", "commands", "selection", "returncode", "stdout", "stderr",
                  "2 MiB", "256 KiB", "64 KiB", "15 seconds", "jobs_per_reported_device",
                  "jobid:128 jobindex stat queue pend_reason", "synthetic", "GresUsed", "JOBINDEX"):
        assert token in document


def test_cli_bounds_diagnostics_before_argparse_echoes_an_oversize_argument(capsys):
    sc = module()
    try:
        code = sc.main(["jobs", "--backend", "x" * 70000, "--cluster", "synthetic", "--ids", "71"])
    except SystemExit as exc:
        code = exc.code
    output = capsys.readouterr()
    assert code == 2 and not output.out
    assert len(output.err.encode()) <= sc.MAX_OUTPUT_BYTES


def test_documented_synthetic_capture_is_executable_offline():
    import re

    document = (SCRIPTS.parent / "references" / "reporting.md").read_text()
    envelope = json.loads(re.search(r"```json\n(.*?)\n```", document, re.S)[1])
    assert module().normalize(envelope, request())["complete"]


@pytest.mark.parametrize("returncode,stderr", [(7, ""), (0, "synthetic warning\n")])
def test_failed_exit_or_stderr_kills_child_that_closed_pipes(tmp_path, returncode, stderr):
    marker = tmp_path / "survived"
    fake = fake_executable(tmp_path, "synthetic", "import os,sys,time\n"
                           "ready_r,ready_w=os.pipe()\n"
                           "child=os.fork()\n"
                           "if child == 0:\n"
                           "    os.close(ready_r)\n"
                           "    os.close(1)\n"
                           "    os.close(2)\n"
                           "    os.write(ready_w,b'ready')\n"
                           "    os.close(ready_w)\n"
                           "    time.sleep(0.4)\n"
                           "    with open(sys.argv[1],'w') as out: out.write('survived')\n"
                           "    time.sleep(3)\n"
                           "    os._exit(0)\n"
                           "os.close(ready_w)\nos.read(ready_r,5)\nos.close(ready_r)\n"
                           "print(os.getpid(),flush=True)\n"
                           f"sys.stderr.write({stderr!r})\nsys.exit({returncode})\n")
    result = module().capture_process([str(fake), str(marker)], timeout=0.25, max_bytes=128)
    group = int(result["stdout"].strip())
    try:
        assert result["returncode"] == returncode and result["stderr"] == stderr
        assert result["error"] is None
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.02)
        assert not marker.exists(), "failed query left its closed-pipe descendant running"
    finally:
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize("control", ["\x1b[2J\r", "\n", "\t", "\x00", "\x7f", "\u202e"])
def test_nonprintable_argv_is_rejected_before_argparse(control, monkeypatch, capsys):
    sc = module()
    monkeypatch.setattr(sc.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not start a child"))
    monkeypatch.setattr(sc.argparse.ArgumentParser, "parse_args",
                        lambda *a, **kw: pytest.fail("nonprintable argv reached argparse"))
    assert sc.main(["jobs", "--backend", "slurm", "--cluster", "synthetic", "--ids", "71",
                    "--unknown=" + control + "FORGED"]) == 2
    output = capsys.readouterr()
    assert not output.out and len(output.err.encode()) < 1024
    assert all(c.isprintable() for c in output.err.rstrip("\n"))
    assert json.loads(output.err)["error"]


@pytest.mark.parametrize("backend,status", [("slurm", "RUNNING"), ("lsf", "RUN")])
@pytest.mark.parametrize("queue", ["-", "N/A", ""])
def test_nonlegacy_missing_queue_keeps_status_but_is_incomplete(tmp_path, backend, status, queue):
    req = request(backend=backend, selected=("71",))
    source, native = ("squeue", f"71|{status}|{queue}|None\n") if backend == "slurm" else (
        "bjobs", f"JOBID|JOBINDEX|STAT|QUEUE|PEND_REASON\n71|0|{status}|{queue}|-\n")
    envelope = captured(req, [(source, native)])
    result = module().normalize(envelope, req)
    assert not result["complete"] and result["errors"]
    assert result["rows"] == [dict(job_id="71", status=status, queue=None,
                                   reason="None" if backend == "slurm" else None)]
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(envelope))
    output = cli(tmp_path, "jobs", "--backend", backend, "--cluster", "synthetic",
                 "--ids", "71", "--input", path, "--json")
    assert output.returncode == 1 and output.stderr == ""
    assert json.loads(output.stdout) == result


@pytest.mark.parametrize("stamp", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"])
def test_extreme_capture_timestamp_has_controlled_offline_cli_error(tmp_path, stamp):
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps({**captured(), "observed_at": stamp}))
    result = cli(tmp_path, "jobs", "--backend", "slurm", "--cluster", "synthetic",
                 "--ids", "71_2,72", "--input", path, "--json")
    assert result.returncode == 2 and result.stdout == ""
    assert len(result.stderr.encode()) < 1024 and "Traceback" not in result.stderr
    assert json.loads(result.stderr)["error"]


def test_legacy_offline_cli_emits_only_the_four_stable_job_fields(tmp_path):
    req = request(backend="lsf", selected=("81[3]",))
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(captured(req, [("bjobs", "JOBID|STAT|JOB_NAME\n81[3]|RUN|synthetic|name[3]\n")])))
    output = cli(tmp_path, "jobs", "--backend", "lsf", "--cluster", "synthetic",
                 "--ids", "81[3]", "--input", path, "--json")
    assert output.returncode == 0 and output.stderr == ""
    result = json.loads(output.stdout)
    assert result["complete"] and result["errors"] == []
    assert result["rows"] == [dict(job_id="81[3]", status="RUN", queue=None, reason=None)]


def test_routine_query_exit_text_matches_unsupported_native_format(tmp_path):
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(captured(outputs=[("squeue", "unsupported native output\n")])))
    output = cli(tmp_path, "jobs", "--backend", "slurm", "--cluster", "synthetic",
                 "--ids", "71_2,72", "--input", path, "--json")
    assert output.returncode == 1 and output.stderr == ""
    assert json.loads(output.stdout)["complete"] is False
    document = (SCRIPTS.parent / "references" / "reporting.md").read_text()
    routine = " ".join(document.split("## Routine Queries\n", 1)[1].split("\n## ", 1)[0].split())
    assert "Exit 1 means incomplete evidence, including unsupported native formats" in routine
    assert "exit 2 means invalid arguments/captures or rendering failures" in routine
    assert "[ledger](records.md#render-a-ledger)" in routine


def test_documentation_keeps_one_normalized_job_schema_for_legacy_inputs():
    document = (SCRIPTS.parent / "references" / "reporting.md").read_text()
    assert "adds `job_name`" not in document
    assert "Legacy input uses the same four-field jobs row" in document
