"""Offline checks of the shipped recipe's deliberately narrow instruction/rule set.

This is not a Docker engine or native image test. RUN checks execute locally;
the single COPY/ENTRYPOINT is rebased into a temporary directory. The ignore
oracle supports only literal paths, **, and literal-prefix/** with ordered
negation and parent matching. Unsupported syntax fails rather than guessing.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest


RECIPE = Path(__file__).resolve().parents[1] / "assets" / "derivative"
CPU_SMOKE = RECIPE.parents[2] / "ris-compatibility" / "assets" / "cpu-smoke.py"
PINNED_BASE = "example.invalid/reviewed-python@sha256:" + "a" * 64
ALLOWED = {"Dockerfile", ".dockerignore", "payload/probe.py"}
SENTINELS = {
    ".env", ".git/config", ".internal/private.md", ".aws/credentials",
    "id_rsa", "README.md", "unrelated/probe.py", "payload/.env",
    "payload/private.key", "payload/unreviewed.py", "payload/probe.py.bak",
    "payload/nested/secret.txt", "payload/.git/config",
}


def recipe_instructions(root=RECIPE):
    path = root / "Dockerfile"
    assert path.is_file(), "missing shipped Dockerfile"
    lines = [line.strip() for line in path.read_text().splitlines()]
    return [tuple(line.split(None, 1)) for line in lines if line and not line.startswith("#")]


def ignore_rules(root=RECIPE):
    path = root / ".dockerignore"
    assert path.is_file(), "missing shipped .dockerignore"
    return [line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")]


def selected_files(root, rules):
    # Deliberately not a general dockerignore implementation.
    for rule in rules:
        pattern = rule.removeprefix("!").strip("/")
        literal = pattern.removesuffix("/**") if pattern != "**" else ""
        assert not any(char in literal for char in "*?[]\\"), "unsupported ignore syntax"
        assert pattern and ".." not in pattern.split("/"), "unsafe ignore syntax"
    selected = set()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        included = True
        for rule in rules:
            pattern = rule.removeprefix("!").strip("/")
            prefix = pattern.removesuffix("/**")
            if pattern == "**" or relative == pattern or relative.startswith(prefix + "/"):
                included = rule.startswith("!")
        if included:
            selected.add(relative)
    return selected


@pytest.fixture
def context(tmp_path):
    root = tmp_path / "reviewed context"
    root.mkdir()
    for relative in sorted(ALLOWED | SENTINELS):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"sentinel: {relative}\n")
    return root


def run_local_shell(command, root, base=PINNED_BASE):
    return subprocess.run(
        ["/bin/sh", "-c", command], cwd=root,
        env={"BASE_IMAGE": base, "PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath,
             "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=10, check=False,
    )


def test_recipe_is_thin_pinned_base_and_one_explicit_payload():
    instructions = recipe_instructions()
    assert [item[0] for item in instructions] == [
        "ARG", "FROM", "ARG", "RUN", "COPY", "RUN", "ENTRYPOINT", "CMD",
    ]
    assert instructions[:3] == [("ARG", "BASE_IMAGE"), ("FROM", "${BASE_IMAGE}"), ("ARG", "BASE_IMAGE")]
    assert json.loads(instructions[4][1]) == ["payload/probe.py", "/opt/ris-payload/probe.py"]
    assert instructions[5][1] == "test -f /opt/ris-payload/probe.py && test -s /opt/ris-payload/probe.py"
    assert json.loads(instructions[6][1]) == ["python3", "-B", "/opt/ris-payload/probe.py"]
    assert json.loads(instructions[7][1]) == []
    guard_argv = shlex.split(instructions[3][1])
    assert guard_argv[:2] == ["python3", "-c"]
    assert guard_argv[-1] == "${BASE_IMAGE}"
    assert len(guard_argv) == 4
    # No downloads, upgrades, credentials, copied repository or platform settings.
    text = (RECIPE / "Dockerfile").read_text()
    for forbidden in ["apt-get", "pip install", "curl", "wget", "ADD ", "COPY .", "/Users/", "/storage/", "--mount=type=secret"]:
        assert forbidden not in text
    assert "payload/probe.py" in text and "adapt" in text.lower()


@pytest.mark.parametrize("base", [
    "", "python:latest", "python:3.12", "sha256:" + "a" * 64,
    "example.invalid/base@sha256:" + "a" * 63,
    "example.invalid/base@sha256:" + "a" * 65,
    "example.invalid/base@sha256:" + "g" * 64,
    "example.invalid/base@sha512:" + "a" * 64,
    "example.invalid/base@sha256:" + "a" * 64 + "\n",
    "example.invalid/base other@sha256:" + "a" * 64,
])
def test_shipped_digest_guard_rejects_unpinned_or_malformed_base(base, tmp_path):
    command = recipe_instructions()[3][1]
    process = run_local_shell(command, tmp_path, base)
    assert process.returncode != 0
    assert "BASE_IMAGE" in process.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("base", [PINNED_BASE, "example.invalid/base:reviewed@sha256:" + "0123456789abcdef" * 4])
def test_shipped_digest_guard_accepts_full_sha256_pin(base, tmp_path):
    process = run_local_shell(recipe_instructions()[3][1], tmp_path, base)
    assert process.returncode == 0, process.stderr
    assert list(tmp_path.iterdir()) == []


def test_deny_by_default_context_includes_only_reviewed_leaf(context):
    rules = ignore_rules()
    assert rules[0] == "**"
    assert selected_files(context, rules) == ALLOWED
    assert selected_files(context, rules).isdisjoint(SENTINELS)


@pytest.mark.parametrize("mutation", ["root-secret", "payload-secret", "no-root-deny", "no-payload-deny"])
def test_context_oracle_detects_explicit_leakage_mutants(mutation, context):
    rules = ignore_rules()
    if mutation == "root-secret":
        rules.append("!.env")
        expected_leak = ".env"
    elif mutation == "payload-secret":
        rules.append("!payload/unreviewed.py")
        expected_leak = "payload/unreviewed.py"
    elif mutation == "no-root-deny":
        rules.remove("**")
        expected_leak = ".aws/credentials"
    else:
        rules.remove("payload/**")
        expected_leak = "payload/private.key"
    included = selected_files(context, rules)
    assert expected_leak in included
    with pytest.raises(AssertionError):
        assert included == ALLOWED


def test_unsupported_ignore_globs_fail_closed(context):
    rules = ignore_rules()
    with pytest.raises(AssertionError, match="unsupported ignore syntax"):
        selected_files(context, [*rules, "!payload/*.py"])


def test_payload_allowlist_does_not_open_a_same_named_directory(context):
    payload = context / "payload/probe.py"
    payload.unlink()
    payload.mkdir()
    (payload / "private.key").write_text("must not enter context\n")
    assert selected_files(context, ignore_rules()) == ALLOWED - {"payload/probe.py"}


def test_payload_guard_rejects_a_directory_even_when_nonempty(tmp_path):
    instructions = recipe_instructions()
    source, destination = json.loads(instructions[4][1])
    payload = tmp_path / source
    payload.mkdir(parents=True)
    (payload / "__main__.py").write_text("raise SystemExit(0)\n")
    command = instructions[5][1].replace(destination, shlex.quote(str(payload)))
    assert run_local_shell(command, tmp_path).returncode != 0


@pytest.mark.parametrize("missing", ["directory", "file", "empty-file"])
def test_missing_or_empty_payload_cannot_be_an_empty_success(missing, tmp_path):
    instructions = recipe_instructions()
    source, destination = json.loads(instructions[4][1])
    payload = tmp_path / source
    if missing != "directory":
        payload.parent.mkdir()
    if missing == "empty-file":
        payload.touch()
        command = instructions[5][1].replace(destination, shlex.quote(str(payload)))
        assert run_local_shell(command, tmp_path).returncode != 0
    else:
        assert source not in selected_files(tmp_path, ignore_rules())
        with pytest.raises(FileNotFoundError):
            shutil.copyfile(payload, tmp_path / "installed-probe.py")


def test_relocated_recipe_copy_and_entrypoint_contract_offline(context, tmp_path):
    assert CPU_SMOKE.is_file(), "missing shipped example payload"
    shutil.copyfile(RECIPE / "Dockerfile", context / "Dockerfile")
    shutil.copyfile(RECIPE / ".dockerignore", context / ".dockerignore")
    instructions = recipe_instructions(context)
    source, destination = json.loads(instructions[4][1])
    shutil.copyfile(CPU_SMOKE, context / source)
    assert selected_files(context, ignore_rules(context)) == ALLOWED
    staged = tmp_path / "local copy target"
    staged.mkdir()
    local_payload = staged / Path(destination).name
    shutil.copyfile(context / source, local_payload)
    command = instructions[5][1].replace(destination, shlex.quote(str(local_payload)))
    assert run_local_shell(command, staged).returncode == 0
    argv = json.loads(instructions[6][1])
    argv[0] = sys.executable
    argv[-1] = str(local_payload)
    output = staged / "report.json"
    process = subprocess.run(
        [*argv, "--output", str(output)], cwd=staged,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(output.read_text())["result"] == 358438400
    assert output.read_text() == process.stdout
    collision = subprocess.run(
        [*argv, "--output", str(output)], cwd=staged,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert collision.returncode == 2
    assert output.read_text() == process.stdout
