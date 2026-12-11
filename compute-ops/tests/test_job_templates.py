"""Execute the shipped payloads locally; never use a scheduler or container runtime."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import textwrap
import time

import pytest


ASSETS = Path(__file__).resolve().parents[1] / "assets"
TEMPLATES = ("compute1-job.bsub", "compute2-apptainer-job.sbatch")
SCHEDULER_IDS = {TEMPLATES[0]: "LSB_JOBID", TEMPLATES[1]: "SLURM_JOB_ID"}


def executable(path, source):
    # The shell trampoline preserves interpreter paths containing spaces or quotes.
    launcher = f"#!/bin/sh\n'''exec' {shlex.quote(sys.executable)} -B \"$0\" \"$@\"\n' '''\n"
    path.write_text(launcher + textwrap.dedent(source))
    path.chmod(0o700)
    return path


@pytest.mark.parametrize("name", ["python with spaces", "python with 'quotes'"])
def test_fixture_preserves_interpreter_path_and_arguments(tmp_path, monkeypatch, name):
    interpreter = tmp_path / name
    interpreter.symlink_to(sys.executable)
    monkeypatch.setattr(sys, "executable", str(interpreter))
    command = executable(tmp_path / "fixture command", """
        import json, sys
        print(json.dumps(sys.argv))
    """)
    arguments = [str(command), "one argument", "$literal"]
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == arguments


class Job:
    def __init__(self, root):
        self.root = root.resolve()
        self.work = self.root / "input source"
        self.parent = self.root / "results archive"
        self.tmp = self.root / "disposable parent"
        self.home = self.root / "existing home"
        self.bin = self.root / "fake bin"
        for directory in (self.work, self.parent, self.tmp, self.home, self.bin):
            directory.mkdir()
            (directory / "sentinel").write_text("must survive\n")
        self.output = self.parent / "new result"
        self.image = self.root / "chosen image.sif"
        self.image.write_text("fake SIF, not a real image\n")
        self.trace = self.root / "apptainer.json"
        self.guard = self.root / "forbidden-calls"
        guard = executable(self.bin / "guard", f"""
            import pathlib, sys
            with pathlib.Path({str(self.guard)!r}).open('a') as stream:
                stream.write(pathlib.Path(sys.argv[0]).name + '\\n')
            raise SystemExit(98)
        """)
        for name in ("bsub", "bkill", "brequeue", "bmod", "bstop", "bresume",
                     "sbatch", "srun", "scancel", "scontrol", "docker",
                     "podman", "apptainer", "singularity"):
            (self.bin / name).symlink_to(guard)
        self.child = executable(self.work / "record child", """
            import json, os, pathlib, signal, sys
            output = pathlib.Path(os.environ['RIS_OUTPUT_DIR'])
            record = {'argv': sys.argv[2:], 'cwd': os.getcwd(), 'env': dict(os.environ)}
            (output / 'child.json').write_text(json.dumps(record))
            with (output / 'attempts').open('a') as stream:
                stream.write('one\\n')
            print('child stdout', flush=True)
            print('child stderr', file=sys.stderr, flush=True)
            if '--break-status' in sys.argv[2:]:
                (output / 'exit-code').mkdir()
            if '--scratch-symlink' in sys.argv[2:]:
                scratch = pathlib.Path(os.environ['TMPDIR']).parent
                (scratch / 'archive-link').symlink_to(output.parent, target_is_directory=True)
            if '--signal' in sys.argv[2:]:
                os.kill(os.getpid(), signal.SIGTERM)
            raise SystemExit(int(sys.argv[1]))
        """)
        self.apptainer = executable(self.bin / "chosen apptainer", f"""
            import json, os, pathlib, subprocess, sys
            args = sys.argv[1:]
            snapshot = {{'argv': args, 'env': dict(os.environ), 'private': {{}}}}
            for key in ('HOME', 'TMPDIR', 'APPTAINER_CACHEDIR', 'APPTAINER_TMPDIR'):
                path = pathlib.Path(os.environ[key])
                snapshot['private'][key] = {{'path': str(path), 'mode': path.stat().st_mode & 0o777,
                                            'uid': path.stat().st_uid}}
            pathlib.Path({str(self.trace)!r}).write_text(json.dumps(snapshot))
            assert args[0] == 'exec'
            separator = args.index('--')
            assert pathlib.Path(args[separator + 1]).is_file()
            cwd = args[args.index('--pwd') + 1]
            # Emulate only the documented clean-env injection boundary, not containment.
            env = {{'PATH': '/usr/bin:/bin'}}
            env.update({{key[len('APPTAINERENV_'):]: value for key, value in os.environ.items()
                        if key.startswith('APPTAINERENV_') and key != 'APPTAINERENV_HOME'}})
            # Apptainer 1.3 rejects APPTAINERENV_HOME; --home selects HOME.
            env['HOME'] = (args[args.index('--home') + 1].split(':')[-1]
                           if '--home' in args else '/unmounted/default-home')
            result = subprocess.run(args[separator + 2:], cwd=cwd, env=env)
            raise SystemExit(result.returncode if result.returncode >= 0 else 128 - result.returncode)
        """)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home), "TMPDIR": str(self.tmp),
            "RIS_WORK_DIR": str(self.work), "RIS_OUTPUT_DIR": str(self.output),
            "RIS_IMAGE": str(self.image), "RIS_APPTAINER": str(self.apptainer),
            "LSB_JOBID": "1234", "SLURM_JOB_ID": "5678",
        }

    def command(self, status=0, args=()):
        return [str(self.child), str(status), *args]

    def run(self, template, *, argv=None, env=None, status=0, args=(), asset=None, stdin=None):
        asset = asset or ASSETS / template
        assert asset.is_file(), f"missing shipped template: {asset}"
        result = subprocess.run(
            ["/bin/bash", str(asset), *(argv if argv is not None else ["--", *self.command(status, args)])],
            cwd=self.root, env=self.env if env is None else env,
            capture_output=True, text=True, timeout=10, input=stdin,
        )
        assert not self.guard.exists(), self.guard.read_text() if self.guard.exists() else ""
        return result

    def assert_rejected(self, result):
        assert result.returncode != 0
        assert result.stderr.strip(), "preflight rejection must explain why"
        assert not self.trace.exists()
        assert not (self.output / "child.json").exists()

    def record(self):
        return json.loads((self.output / "child.json").read_text())

    def runtime(self):
        return json.loads(self.trace.read_text())


@pytest.fixture
def job(tmp_path):
    fixture = Job(tmp_path)
    yield fixture
    for directory in (fixture.work, fixture.parent, fixture.tmp, fixture.home, fixture.bin):
        assert (directory / "sentinel").read_text() == "must survive\n"
    assert not fixture.guard.exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_shipped_template_exists(template):
    assert (ASSETS / template).is_file(), f"missing shipped template: {template}"


@pytest.mark.parametrize("template", TEMPLATES)
def test_exact_argv_workdir_and_retained_result_contract(job, template):
    args = ["", "two words", "single'quote", 'double"quote', "*", "--flag=value",
            "$(touch injected)", "`touch injected-too`", "x;y", "a\nb", "\\", "\u03bb"]
    result = job.run(template, args=args)
    assert result.returncode == 0, result.stderr
    assert job.record()["argv"] == args
    assert job.record()["cwd"] == str(job.work)
    assert (job.output / "stdout.log").read_text() == "child stdout\n"
    assert (job.output / "stderr.log").read_text() == "child stderr\n"
    assert (job.output / "exit-code").read_text() == "0\n"
    assert (job.output / "attempts").read_text() == "one\n"
    assert not (job.work / "injected").exists()
    assert not (job.work / "injected-too").exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_payload_preserves_caller_stdin(job, template):
    reader = executable(job.work / "stdin child", "import sys; sys.stdout.write(sys.stdin.read())\n")
    payload = "two words\n$literal 'quoted'\n"
    result = job.run(template, argv=["--", str(reader)], stdin=payload)
    assert result.returncode == 0, result.stderr
    assert (job.output / "stdout.log").read_text() == payload
    assert (job.output / "stderr.log").read_text() == ""
    assert (job.output / "exit-code").read_text() == "0\n"


@pytest.mark.parametrize("template", TEMPLATES)
def test_tty_stdin_is_rejected_before_creating_output(job, template):
    master, slave = os.openpty()
    try:
        result = subprocess.run(
            ["/bin/bash", str(ASSETS / template), "--", *job.command()],
            cwd=job.root, env=job.env, stdin=slave,
            capture_output=True, text=True, timeout=10,
        )
    finally:
        os.close(slave)
        os.close(master)
    job.assert_rejected(result)
    assert "non-TTY" in result.stderr
    assert not job.output.exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_shell_metacharacters_in_paths_remain_literal(job, template):
    source = job.root / "input $(touch injected) ' \" ;"
    source.mkdir()
    command = source / "record child"
    shutil.copyfile(job.child, command)
    command.chmod(0o700)
    job.output = job.parent / "output $(touch injected) ' \" ;"
    env = {**job.env, "RIS_WORK_DIR": str(source), "RIS_OUTPUT_DIR": str(job.output)}
    result = job.run(template, env=env, argv=["--", str(command), "0"])
    assert result.returncode == 0, result.stderr
    assert job.record()["cwd"] == str(source)
    assert not (source / "injected").exists()
    assert not (job.root / "injected").exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_work_source_does_not_need_write_permission(job, template):
    original = {path.name: path.read_bytes() for path in job.work.iterdir()}
    job.work.chmod(0o500)
    try:
        assert job.run(template).returncode == 0
        assert {path.name: path.read_bytes() for path in job.work.iterdir()} == original
    finally:
        job.work.chmod(0o700)


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("value", [None, "", "not-an-allocation", "0"])
def test_allocation_marker_required(job, template, value):
    env = job.env.copy()
    if value is None:
        del env[SCHEDULER_IDS[template]]
    else:
        env[SCHEDULER_IDS[template]] = value
    job.assert_rejected(job.run(template, env=env))
    assert not job.output.exists()


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("argv", [[], ["--"], ["echo"], ["--help"],
                                     ["--account", "fake", "--", "echo"],
                                     ["--", ""], ["--", "-not-a-command"]])
def test_options_separator_and_empty_command_rejected(job, template, argv):
    job.assert_rejected(job.run(template, argv=argv))
    assert not job.output.exists()


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("key", ["RIS_WORK_DIR", "RIS_OUTPUT_DIR"])
def test_required_directories(job, template, key):
    env = job.env.copy()
    del env[key]
    job.assert_rejected(job.run(template, env=env))
    assert not job.output.exists()


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("case", ["missing-work", "file-work", "missing-parent",
                                     "existing-dir", "existing-file", "live-symlink",
                                     "dangling-symlink", "dot", "dotdot", "slash",
                                     "relative-work", "relative-output"])
def test_invalid_paths_never_launch_or_create_missing_parents(job, template, case):
    env = job.env.copy()
    if case == "missing-work":
        env["RIS_WORK_DIR"] = str(job.root / "not-mounted")
    elif case == "file-work":
        env["RIS_WORK_DIR"] = str(job.image)
    elif case == "missing-parent":
        env["RIS_OUTPUT_DIR"] = str(job.root / "unmounted" / "parent" / "leaf")
    elif case == "existing-dir":
        job.output.mkdir()
        (job.output / "archive").write_text("preserved")
    elif case == "existing-file":
        job.output.write_text("preserved")
    elif case == "live-symlink":
        job.output.symlink_to(job.home, target_is_directory=True)
    elif case == "dangling-symlink":
        job.output.symlink_to(job.root / "absent-target")
    elif case in ("dot", "dotdot", "slash"):
        env["RIS_OUTPUT_DIR"] = str(job.parent) + {"dot": "/.", "dotdot": "/..", "slash": "/"}[case]
    elif case == "relative-work":
        env["RIS_WORK_DIR"] = job.work.name
    else:
        env["RIS_OUTPUT_DIR"] = "relative-output"
    job.assert_rejected(job.run(template, env=env))
    assert not (job.root / "unmounted").exists()
    assert not (job.root / "not-mounted").exists()
    assert not (job.root / "absent-target").exists()
    if case == "existing-dir":
        assert list(job.output.iterdir()) == [job.output / "archive"]
        assert (job.output / "archive").read_text() == "preserved"
    elif case == "existing-file":
        assert job.output.read_text() == "preserved"
    elif "symlink" in case:
        assert job.output.is_symlink()


@pytest.mark.parametrize("template", TEMPLATES)
def test_lost_exclusive_output_claim_does_not_touch_winners_results(job, template):
    executable(job.bin / "mkdir", """
        import pathlib, sys
        output = pathlib.Path(sys.argv[-1])
        output.mkdir(mode=0o700)
        (output / 'other-writers-result').write_text('preserved')
        raise SystemExit(1)
    """)
    job.assert_rejected(job.run(template))
    assert list(job.output.iterdir()) == [job.output / "other-writers-result"]
    assert (job.output / "other-writers-result").read_text() == "preserved"


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("alias", ["direct", "work-alias", "parent-alias", "dotdot"])
def test_input_output_overlap_resolved_through_aliases(job, template, alias):
    env = job.env.copy()
    link = job.root / "input alias"
    link.symlink_to(job.work, target_is_directory=True)
    env["RIS_OUTPUT_DIR"] = str(job.work / "new-result")
    if alias == "work-alias":
        env["RIS_WORK_DIR"] = str(link)
    elif alias == "parent-alias":
        env["RIS_OUTPUT_DIR"] = str(link / "new-result")
    elif alias == "dotdot":
        env["RIS_OUTPUT_DIR"] = str(job.parent / ".." / job.work.name / "new-result")
    job.assert_rejected(job.run(template, env=env))
    assert not (job.work / "new-result").exists()


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("key", ["RIS_WORK_DIR", "RIS_OUTPUT_DIR"])
@pytest.mark.parametrize("delimiter", [":", ",", "\n", "\r"])
def test_unsafe_bind_delimiters_rejected(job, template, key, delimiter):
    env = job.env.copy()
    path = job.root / f"unsafe{delimiter}path"
    if key == "RIS_WORK_DIR":
        path.mkdir()
    env[key] = str(path)
    job.assert_rejected(job.run(template, env=env))
    assert not job.output.exists()
    if key == "RIS_OUTPUT_DIR":
        assert not path.exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_canonical_paths_are_also_checked_for_bind_delimiters(job, template):
    unsafe = job.root / "unsafe:target"
    unsafe.mkdir()
    link = job.root / "safe-looking-alias"
    link.symlink_to(unsafe, target_is_directory=True)
    env = {**job.env, "RIS_WORK_DIR": str(link)}
    job.assert_rejected(job.run(template, env=env))
    assert not job.output.exists()


@pytest.mark.parametrize("template", TEMPLATES)
def test_child_failure_is_single_attempt_and_never_success(job, template):
    result = job.run(template, status=23)
    assert result.returncode == 23
    assert (job.output / "exit-code").read_text() == "23\n"
    assert (job.output / "stdout.log").read_text() == "child stdout\n"
    assert "child stderr" in (job.output / "stderr.log").read_text()
    assert (job.output / "attempts").read_text() == "one\n"


@pytest.mark.parametrize("template", TEMPLATES)
def test_child_signal_is_not_success(job, template):
    result = job.run(template, args=["--signal"])
    assert result.returncode == 143
    assert (job.output / "exit-code").read_text() == "143\n"
    assert (job.output / "attempts").read_text() == "one\n"


def wait_for_child_marker(job, process, name):
    deadline = time.monotonic() + 3
    while not (job.output / name).exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.005)
    assert (job.output / name).exists(), f"direct child never published {name}"


@contextmanager
def signal_child(job, template, *, status=0, handled=True):
    # Compute2 observes the direct runtime PID, not mocked container grandchildren.
    child = executable(job.work / "signal child", f"""
        import json, os, pathlib, signal, sys, time
        output = pathlib.Path({str(job.output)!r})
        scratch = os.environ.get('APPTAINER_TMPDIR')
        state = {{'pid': os.getpid(), 'isatty': os.isatty(0),
                  'int_ignored': signal.getsignal(signal.SIGINT) == signal.SIG_IGN,
                  'scratch': scratch, 'signals': []}}
        (output / 'started.json').write_text(json.dumps(state))
        def received(signum, frame):
            state['signals'].append(signum)
            (output / ('signal-' + str(len(state['signals'])))).touch()
        if {handled!r}:
            signal.signal(signal.SIGINT, received)
            signal.signal(signal.SIGTERM, received)
        (output / 'ready').touch()
        try:
            while not (output / 'release').exists():
                time.sleep(0.005)
        finally:
            state['premature_exit_code'] = (output / 'exit-code').exists()
            state['scratch_present_at_exit'] = not scratch or pathlib.Path(scratch).is_dir()
            (output / 'stopped.json').write_text(json.dumps(state))
        raise SystemExit({status!r})
    """)
    env = {**job.env, "RIS_APPTAINER": str(child)}
    process = subprocess.Popen(
        ["/bin/bash", str(ASSETS / template), "--", str(child)], cwd=job.root, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        wait_for_child_marker(job, process, "ready")
        yield process
    finally:
        if job.output.is_dir():
            (job.output / "release").touch()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            started = job.output / "started.json"
            if started.exists():
                try:
                    os.kill(json.loads(started.read_text())["pid"], signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.kill()
            process.communicate(timeout=5)


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("status", [0, 23])
def test_wrapper_signals_wait_for_direct_child_and_retain_failure(job, template, signum, status):
    with signal_child(job, template, status=status) as process:
        started = json.loads((job.output / "started.json").read_text())
        assert not started["isatty"]
        assert not started["int_ignored"], "async launch must reset inherited ignored SIGINT"
        process.send_signal(signum)
        wait_for_child_marker(job, process, "signal-1")
        second = signal.SIGINT if signum == signal.SIGTERM else signal.SIGTERM
        process.send_signal(second)
        wait_for_child_marker(job, process, "signal-2")
        assert process.poll() is None, "finalization must wait for child exit, including repeated signals"
        assert not (job.output / "exit-code").exists()
        (job.output / "release").touch()
        process.communicate(timeout=5)
        assert process.returncode == 128 + signum
    stopped = json.loads((job.output / "stopped.json").read_text())
    assert stopped["signals"] == [signum, second]
    assert not stopped["premature_exit_code"]
    assert stopped["scratch_present_at_exit"]
    assert (job.output / "exit-code").read_text() == f"{128 + signum}\n"
    if template == TEMPLATES[1]:
        scratch = Path(started["scratch"]).parent
        assert scratch.is_dir(), "interrupted work retains scratch even if the child exits zero"
        log = (job.output / "stderr.log").read_text()
        assert "retain" in log.lower() and str(scratch) in log


@pytest.mark.parametrize("template", TEMPLATES)
def test_direct_child_default_sigint_is_not_ignored(job, template):
    with signal_child(job, template, handled=False) as process:
        started = json.loads((job.output / "started.json").read_text())
        assert not started["int_ignored"]
        process.send_signal(signal.SIGINT)
        process.communicate(timeout=3)
        assert process.returncode == 130
    assert (job.output / "exit-code").read_text() == "130\n"
    stopped = json.loads((job.output / "stopped.json").read_text())
    assert not stopped["premature_exit_code"]
    assert stopped["scratch_present_at_exit"]


@pytest.mark.parametrize("template", TEMPLATES)
def test_unlaunchable_child_retains_logs_and_nonzero_status(job, template):
    result = job.run(template, argv=["--", str(job.work / "missing-command")])
    assert result.returncode != 0
    assert int((job.output / "exit-code").read_text()) == result.returncode
    assert (job.output / "stdout.log").exists()
    assert (job.output / "stderr.log").read_text().strip()


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("status", [0, 17])
def test_status_write_failure_cannot_report_success(job, template, status):
    result = job.run(template, status=status, args=["--break-status"])
    assert result.returncode != 0
    if status:
        assert result.returncode == status
    assert (job.output / "child.json").exists()
    assert "exit-code" in (job.output / "stderr.log").read_text()
    if template == TEMPLATES[1]:
        scratch = Path(job.runtime()["env"]["HOME"]).parent
        assert scratch.is_dir(), "finalization failed: preserve recoverable scratch"
        log = (job.output / "stderr.log").read_text()
        assert "retain" in log.lower() and str(scratch) in log


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("status", [0, 17])
def test_finalizer_signal_does_not_mask_status_write_failure(job, template, signum, status):
    marker = job.root / "status-write-error-reached"
    hook = job.root / "finalizer-hook.bash"
    # Signal the wrapper at its real I/O-error diagnostic, not the active child.
    hook.write_text(textwrap.dedent(f"""
        printf() {{
            if [[ $1 == 'payload: cannot write exit-code; results retained at %s\\n' ]]; then
                builtin printf 'reached\\n' > {shlex.quote(str(marker))}
                kill -s {signum.name.removeprefix('SIG')} "$$"
            fi
            builtin printf "$@"
        }}
    """))
    result = job.run(template, status=status, args=["--break-status"],
                     env={**job.env, "BASH_ENV": str(hook)})
    assert marker.read_text() == "reached\n"
    assert result.returncode == (status or 1)
    assert (job.output / "exit-code").is_dir(), "failed publication must not overwrite the obstruction"
    assert "cannot write exit-code" in (job.output / "stderr.log").read_text()
    if template == TEMPLATES[1]:
        scratch = Path(job.runtime()["env"]["HOME"]).parent
        assert scratch.is_dir()
        log = (job.output / "stderr.log").read_text()
        assert "retain" in log.lower() and str(scratch) in log


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("command", ["exec", "eval"])
def test_command_is_external_not_a_wrapper_shell_builtin(job, template, command):
    args = ["/bin/false"] if command == "exec" else [f"touch '{job.root / 'injected'}'"]
    result = job.run(template, argv=["--", command, *args])
    assert result.returncode != 0
    assert not (job.root / "injected").exists()
    assert int((job.output / "exit-code").read_text()) == result.returncode


@pytest.mark.parametrize("token", ["RUN_LABEL=smoke", "=value", "NAME WITH SPACE=value"])
def test_compute1_assignment_only_is_not_a_successful_environment_dump(job, token):
    env = {**job.env, "REVIEW_SENTINEL": "synthetic-private-value"}
    result = job.run(TEMPLATES[0], argv=["--", token], env=env)
    assert result.returncode != 0
    assert not (job.output / "child.json").exists()
    assert "synthetic-private-value" not in (job.output / "stdout.log").read_text()
    assert int((job.output / "exit-code").read_text()) == result.returncode


def test_compute1_external_filename_containing_equals_is_not_an_assignment(job):
    command = job.work / "record=child"
    shutil.copyfile(job.child, command)
    command.chmod(0o700)
    result = job.run(TEMPLATES[0], argv=["--", str(command), "0", "argument=kept"])
    assert result.returncode == 0, result.stderr
    assert job.record()["argv"] == ["argument=kept"]


@pytest.mark.parametrize("template", TEMPLATES)
def test_template_is_relocatable_and_has_no_scheduler_directives(job, template):
    source = ASSETS / template
    assert source.is_file(), f"missing shipped template: {source}"
    assert not any(line.startswith(("#BSUB", "#SBATCH")) for line in source.read_text().splitlines())
    relocated = job.root / "portable starter"
    shutil.copyfile(source, relocated)
    assert job.run(template, asset=relocated).returncode == 0


def test_compute1_does_not_choose_container_mounts_or_create_scratch(job):
    result = job.run(TEMPLATES[0], env={**job.env, "RIS_IMAGE": "ignored", "RIS_APPTAINER": "ignored"})
    assert result.returncode == 0
    assert not job.trace.exists()
    assert list(job.tmp.iterdir()) == [job.tmp / "sentinel"]


@pytest.mark.parametrize("gpu", [None, "0", "1"])
def test_compute2_explicit_binds_private_environment_and_gpu(job, gpu):
    env = {**job.env, "APPTAINER_BIND": "/danger:/input:rw", "APPTAINER_BINDPATH": "/danger",
           "APPTAINERENV_SECRET": "poison", "SINGULARITYENV_SECRET": "poison",
           "APPTAINERENV_HOME": str(job.home), "APPTAINERENV_LD_PRELOAD": "poison",
           "LD_LIBRARY_PATH": "/poison", "PYTHONPATH": "/poison", "AWS_TEST_SECRET": "poison",
           "CUDA_VISIBLE_DEVICES": "1,3", "NVIDIA_VISIBLE_DEVICES": "GPU-test"}
    if gpu is not None:
        env["RIS_GPU"] = gpu
    assert job.run(TEMPLATES[1], env=env).returncode == 0
    runtime = job.runtime()
    argv = runtime["argv"]
    assert argv[0] == "exec"
    assert "--cleanenv" in argv and "--containall" in argv and "--no-home" not in argv
    assert "--no-eval" in argv, "the runtime must not shell-evaluate injected values or argv"
    assert ("--nv" in argv) == (gpu == "1")
    assert argv[argv.index("--") + 1:] == [str(job.image), *job.command()]
    binds = [argv[index + 1] for index, value in enumerate(argv) if value == "--bind"]
    assert f"{job.work}:{job.work}:ro" in binds
    assert f"{job.output}:{job.output}:rw" in binds
    assert len(binds) == 3
    runtime_env = runtime["env"]
    for key in ("APPTAINER_BIND", "APPTAINER_BINDPATH", "APPTAINERENV_SECRET",
                "SINGULARITYENV_SECRET", "APPTAINERENV_LD_PRELOAD",
                "LD_LIBRARY_PATH", "PYTHONPATH", "AWS_TEST_SECRET"):
        assert key not in runtime_env
        assert key not in job.record()["env"]
    scratch = Path(runtime_env["HOME"]).parent
    assert argv[argv.index("--home") + 1] == f"{scratch}/home:{scratch}/home"
    assert argv[argv.index("--no-mount") + 1] == "hostfs,bind-paths,cwd"
    assert "APPTAINERENV_HOME" not in runtime_env
    assert scratch.parent == job.tmp
    assert f"{scratch}:{scratch}:rw" in binds
    for entry in runtime["private"].values():
        assert Path(entry["path"]).parent == scratch
        assert entry["mode"] == 0o700
        assert entry["uid"] == os.getuid()
    for key in ("HOME", "TMPDIR"):
        assert job.record()["env"][key] == runtime_env[key]
    for key in ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES"):
        assert runtime_env[key] == env[key]
        assert job.record()["env"][key] == env[key]
    assert not scratch.exists()


@pytest.mark.parametrize("key,value", [
    ("RIS_GPU", "yes"), ("RIS_GPU", ""), ("RIS_GPU", "2"), ("RIS_GPU", "1 --bind /bad"),
    ("RIS_IMAGE", None), ("RIS_APPTAINER", None), ("RIS_IMAGE", "missing.sif"),
    ("RIS_IMAGE", "docker://unapproved"), ("RIS_APPTAINER", "apptainer"),
    ("TMPDIR", "missing-temp"), ("TMPDIR", ""),
])
def test_compute2_bad_settings_rejected_before_output_creation(job, key, value):
    env = job.env.copy()
    if value is None:
        del env[key]
    else:
        env[key] = value
    job.assert_rejected(job.run(TEMPLATES[1], env=env))
    assert not job.output.exists()


@pytest.mark.parametrize("case", ["missing-image", "directory-image", "missing-executable",
                                     "directory-executable", "non-executable", "missing-temp",
                                     "temp-in-work", "temp-alias-work"])
def test_compute2_missing_resources_and_unsafe_scratch(job, case):
    env = job.env.copy()
    if case == "missing-image":
        env["RIS_IMAGE"] = str(job.root / "missing.sif")
    elif case == "directory-image":
        env["RIS_IMAGE"] = str(job.work)
    elif case == "missing-executable":
        env["RIS_APPTAINER"] = str(job.root / "not-apptainer")
    elif case == "directory-executable":
        env["RIS_APPTAINER"] = str(job.work)
    elif case == "non-executable":
        env["RIS_APPTAINER"] = str(job.image)
    elif case == "missing-temp":
        env["TMPDIR"] = str(job.root / "unmounted-temp")
    elif case == "temp-in-work":
        env["TMPDIR"] = str(job.work)
    else:
        link = job.root / "scratch alias"
        link.symlink_to(job.work, target_is_directory=True)
        env["TMPDIR"] = str(link)
    job.assert_rejected(job.run(TEMPLATES[1], env=env))
    assert not job.output.exists()
    assert not (job.root / "unmounted-temp").exists()


@pytest.mark.parametrize("key", ["RIS_IMAGE", "TMPDIR"])
@pytest.mark.parametrize("delimiter", [":", ",", "\n", "\r"])
def test_compute2_unsafe_resource_paths(job, key, delimiter):
    path = job.root / f"unsafe{delimiter}resource.sif"
    if key == "RIS_IMAGE":
        path.write_text("fake SIF")
    else:
        path.mkdir()
    job.assert_rejected(job.run(TEMPLATES[1], env={**job.env, key: str(path)}))
    assert not job.output.exists()


def test_compute2_failure_retains_owned_scratch_with_explicit_reason(job):
    assert job.run(TEMPLATES[1], status=29).returncode == 29
    scratch = Path(job.runtime()["env"]["HOME"]).parent
    assert scratch.is_dir()
    log = (job.output / "stderr.log").read_text()
    assert "retain" in log.lower() and "29" in log and str(scratch) in log
    assert (job.output / "exit-code").read_text() == "29\n"


def test_compute2_cleanup_does_not_follow_symlinks_out_of_scratch(job):
    assert job.run(TEMPLATES[1], args=["--scratch-symlink"]).returncode == 0
    scratch = Path(job.runtime()["env"]["HOME"]).parent
    assert not scratch.exists()
    assert (job.output / "child.json").exists()
    assert (job.output / "exit-code").read_text() == "0\n"


def test_compute2_cleanup_failure_is_nonzero_and_retains_results(job):
    attempted = job.root / "rm-argv.json"
    executable(job.bin / "rm", f"""
        import json, pathlib, sys
        pathlib.Path({str(attempted)!r}).write_text(json.dumps(sys.argv[1:]))
        raise SystemExit(71)
    """)
    result = job.run(TEMPLATES[1])
    assert result.returncode != 0
    scratch = Path(job.runtime()["env"]["HOME"]).parent
    assert json.loads(attempted.read_text()) == ["-rf", "--", str(scratch)]
    assert scratch.exists()
    assert (job.output / "child.json").exists()
    assert int((job.output / "exit-code").read_text()) == result.returncode
    log = (job.output / "stderr.log").read_text()
    assert "cleanup" in log.lower() and "retain" in log.lower() and str(scratch) in log


@pytest.mark.parametrize("signum", [None, signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("cleanup_status", [0, 71])
def test_finalizer_signal_allows_cleanup_to_finish_consistently(job, signum, cleanup_status):
    marker = job.output / "cleanup-ready"
    release = job.output / "cleanup-release"
    executable(job.bin / "rm", f"""
        import pathlib, subprocess, sys, time
        assert sys.argv[1:3] == ['-rf', '--'] and len(sys.argv) == 4
        target = pathlib.Path(sys.argv[3]).resolve()
        assert target.parent == pathlib.Path({str(job.tmp)!r})
        assert target.name.startswith('ris-job.')
        pathlib.Path({str(marker)!r}).touch()
        deadline = time.monotonic() + 3
        while not pathlib.Path({str(release)!r}).exists() and time.monotonic() < deadline:
            time.sleep(0.005)
        if {cleanup_status}:
            raise SystemExit({cleanup_status})
        raise SystemExit(subprocess.run(['/bin/rm', *sys.argv[1:]]).returncode)
    """)
    process = subprocess.Popen(
        ["/bin/bash", str(ASSETS / TEMPLATES[1]), "--", *job.command()],
        cwd=job.root, env=job.env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        wait_for_child_marker(job, process, "cleanup-ready")
        assert (job.output / "exit-code").read_text() == "0\n"
        if signum is not None:
            process.send_signal(signum)
        release.touch()
        process.communicate(timeout=5)
        expected = 1 if cleanup_status else 0
        assert process.returncode == expected
        assert (job.output / "exit-code").read_text() == f"{expected}\n"
        scratch = Path(job.runtime()["env"]["HOME"]).parent
        assert scratch.exists() is bool(cleanup_status)
        if cleanup_status:
            log = (job.output / "stderr.log").read_text()
            assert "cleanup" in log.lower() and "retain" in log.lower() and str(scratch) in log
    finally:
        if job.output.is_dir():
            release.touch()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=5)


def test_compute2_scratch_allocation_failure_keeps_output_and_status(job):
    executable(job.bin / "mktemp", "raise SystemExit(72)\n")
    result = job.run(TEMPLATES[1])
    assert result.returncode != 0
    assert not job.trace.exists()
    assert int((job.output / "exit-code").read_text()) == result.returncode
    assert (job.output / "stdout.log").exists()
    assert (job.output / "stderr.log").read_text().strip()
    assert list(job.tmp.iterdir()) == [job.tmp / "sentinel"]
