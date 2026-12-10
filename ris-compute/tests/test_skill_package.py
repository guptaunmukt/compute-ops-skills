"""Package/disclosure contracts; behavior is checked separately with fixtures."""

from pathlib import Path
import re

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
NAMES = ("ris-compute", "ris-compatibility", "ris-containers", "ris-job-diagnostics")


@pytest.mark.parametrize("name", NAMES)
def test_entry_is_small_discoverable_and_portable(name):
    source = (ROOT / name / "SKILL.md").read_text()
    parts = source.split("---", 2)
    assert parts[0] == "" and len(parts) == 3
    meta = yaml.safe_load(parts[1])
    assert meta["name"] == name
    assert 25 <= len(meta["description"]) <= 500
    assert len(parts[2].split()) <= 500
    for forbidden in ("/Users/", "/home/", ".internal/ris-compute-skill",
                      "read every", "load all skills", "read all references"):
        assert forbidden not in source


@pytest.mark.parametrize("name", NAMES)
def test_local_document_links_resolve_and_do_not_escape_package(name):
    folder = ROOT / name
    files = [folder / "SKILL.md", *folder.glob("references/*.md")]
    for path in files:
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if target.startswith(("https://", "http://", "#")):
                continue
            resolved = (path.parent / target.split("#", 1)[0]).resolve()
            assert resolved.is_relative_to(ROOT)
            assert resolved.exists(), (path, target)


@pytest.mark.parametrize("name", NAMES)
def test_ui_metadata_keeps_implicit_selection_enabled(name):
    data = yaml.safe_load((ROOT / name / "agents/openai.yaml").read_text())
    assert data.get("policy", {}).get("allow_implicit_invocation", True) is True
    assert f"${name}" in data["interface"]["default_prompt"]

