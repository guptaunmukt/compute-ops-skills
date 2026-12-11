"""Run the README recipe with disposable Git blobs/trees, never commits or refs."""

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


README = Path(__file__).resolve().parents[2] / "README.md"


@pytest.fixture
def checkout(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is required for the manual-installation recipe")
    repo, home = tmp_path / "checkout", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull}
    # No user configuration, templates, index, commits, branches or remote.
    def run(*args, input=None):
        result = subprocess.run([git, "-C", str(repo), *args], input=input,
                                text=True, capture_output=True, env=env, timeout=10)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    run("init", "--template=", "--quiet")
    blob = run("hash-object", "-w", "--stdin", input="reviewed skill\n")
    skill_tree = run("mktree", input=f"100644 blob {blob}\tSKILL.md\n")
    tree = run("mktree", input=f"040000 tree {skill_tree}\tcompute-ops\n")
    skill = repo / "compute-ops"
    skill.mkdir()
    (skill / "SKILL.md").write_text("dirty edit, not reviewed\n")
    for name in (".internal/private-plan.md", "__pycache__/local.pyc", "scripts/unreviewed.py"):
        path = skill / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("unreviewed synthetic file\n")
    (repo / ".gitignore").write_text(".internal/\n__pycache__/\n")
    return repo, home, tree, env


def install(checkout, revision=None):
    repo, home, tree, env = checkout
    block = re.search(r"```bash\n(.*?)\n```", README.read_text(), re.S).group(1)
    block = re.sub(r"(?m)^  reviewed_ref=.*$", f"  reviewed_ref={revision or tree}", block)
    return subprocess.run(["/bin/bash", "-c", block], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=10)


def test_manual_install_uses_reviewed_tree_not_working_files(checkout):
    result = install(checkout)
    assert result.returncode == 0, result.stderr
    repo, home, _, _ = checkout
    installed = home / ".agents/skills/compute-ops"
    assert sorted(str(p.relative_to(installed)) for p in installed.rglob("*") if p.is_file()) == ["SKILL.md"]
    assert (installed / "SKILL.md").read_text() == "reviewed skill\n"
    assert not (repo / ".git/index").exists()
    assert not list((repo / ".git/refs/heads").iterdir())


@pytest.mark.parametrize("name", ["compute-ops", "ris-compute", "ris-compatibility", "ris-containers", "ris-job-diagnostics"])
def test_manual_install_preserves_existing_registration(checkout, name):
    _, home, _, _ = checkout
    destination = home / ".agents/skills" / name
    destination.mkdir(parents=True)
    (destination / "local-edit").write_text("preserve me")
    result = install(checkout)
    assert result.returncode != 0
    assert (destination / "local-edit").read_text() == "preserve me"
    assert not (home / ".agents/skills/compute-ops/SKILL.md").exists()


def test_missing_reviewed_revision_does_not_fall_back_to_working_files(checkout):
    result = install(checkout, "missing-reviewed-ref")
    assert result.returncode != 0
    assert not (checkout[1] / ".agents/skills/compute-ops").exists()
