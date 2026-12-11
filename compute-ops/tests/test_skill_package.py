"""Single-entry discovery and portable, conditional reference contracts."""

from pathlib import Path
import re
import subprocess
import sys

import yaml


SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parent


def test_exactly_one_discoverable_entry():
    assert sorted(p.relative_to(ROOT).as_posix() for p in ROOT.rglob("SKILL.md")) == [
        "compute-ops/SKILL.md"
    ]


def test_entry_is_small_discoverable_and_portable():
    source = (SKILL / "SKILL.md").read_text()
    parts = source.split("---", 2)
    assert parts[0] == "" and len(parts) == 3
    meta = yaml.safe_load(parts[1])
    assert meta["name"] == "compute-ops"
    assert 25 <= len(meta["description"]) <= 500
    assert len(parts[2].split()) <= 500
    for forbidden in ("/Users/", "/home/", ".internal/ris-compute-skill",
                      "read every", "load all skills", "read all references"):
        assert forbidden not in source


def test_local_document_links_resolve_inside_the_skill():
    for path in [SKILL / "SKILL.md", *SKILL.glob("references/*.md")]:
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if target.startswith(("https://", "http://", "#")):
                continue
            resolved = (path.parent / target.split("#", 1)[0]).resolve()
            assert resolved.is_relative_to(SKILL)
            assert resolved.exists(), (path, target)


def test_ui_metadata_enables_implicit_selection():
    data = yaml.safe_load((SKILL / "agents/openai.yaml").read_text())
    assert data.get("policy", {}).get("allow_implicit_invocation", True) is True
    assert "$compute-ops" in data["interface"]["default_prompt"]
    assert 25 <= len(data["interface"]["short_description"]) <= 64


def test_backend_status_references_the_shared_query_contract():
    for backend in ("compute1", "compute2"):
        source = (SKILL / "references" / f"{backend}.md").read_text()
        status = source.split("## Status\n", 1)[1].split("\n## ", 1)[0]
        assert "reporting.md#routine-queries" in status
        assert "accounting" in status
        assert "JobIDRaw" not in status


def test_read_only_requests_do_not_require_execution_approval_fields():
    entry = " ".join((SKILL / "SKILL.md").read_text().split())
    assert "Before new or changed execution" in entry
    assert "Read-only queries do not require an execution budget" in entry


def test_record_examples_use_the_installed_helper_path():
    source = (SKILL / "references/records.md").read_text()
    assert 'python3 receipt.py' not in source
    assert '"$SKILL_ROOT/scripts/receipt.py"' in source
    for cwd in (ROOT, SKILL):
        result = subprocess.run([sys.executable, "-B", str(SKILL / "scripts/receipt.py"), "--help"],
                                cwd=cwd, text=True, capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr


def test_readme_keeps_interactive_payload_support_explicitly_deferred():
    readme = (ROOT / "README.md").read_text()
    assert "non-interactive batch jobs" in readme
    assert "TTY" in readme and "file/pipe input" in readme
    assert "TODO: interactive terminal support" in readme
