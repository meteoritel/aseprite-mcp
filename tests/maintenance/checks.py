"""Explicit maintenance checks for startup instructions."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import pytest

from aseprite_mcp.tool_catalog import TOOL_CATALOG


@pytest.mark.parametrize("resource", ["missing", "blank", "unreadable", "invalid-utf8"])
def test_startup_requires_readable_nonempty_instructions(tmp_path, resource):
    root = Path(__file__).resolve().parents[2]
    package = tmp_path / "aseprite_mcp"
    shutil.copytree(root / "aseprite_mcp", package, ignore=shutil.ignore_patterns("__pycache__"))
    instructions = package / "instructions.md"
    instructions.unlink()
    if resource == "blank":
        instructions.write_text(" \n\t", encoding="utf-8")
    elif resource == "unreadable":
        instructions.mkdir()
    elif resource == "invalid-utf8":
        instructions.write_bytes(b"\xff")
    result = subprocess.run([sys.executable, "-B", "-m", "aseprite_mcp"], cwd=tmp_path,
                            input="", capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode != 0
    assert not result.stdout
    assert str(instructions) in result.stderr
    assert "Restore a readable, nonempty UTF-8 instructions.md" in result.stderr


def test_companion_skill_bundle_is_valid():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "SKILL.md").exists()
    skill = root / "skills" / "aseprite-mcp-use" / "SKILL.md"
    assert skill.is_file()
    skill_text = skill.read_text(encoding="utf-8")
    assert skill_text.startswith("---\n")
    frontmatter = skill_text.split("---\n", 2)[1]
    assert "name: aseprite-mcp-use" in frontmatter
    assert "description:" in frontmatter
    required_tools = {spec.name for spec in TOOL_CATALOG.values() if spec.tier == "core"}
    required_tools.update(("search_tools", "call_tool"))
    missing_tools = required_tools.difference(re.findall(r"\b\w+\b", skill_text))
    assert not missing_tools, f"Tools missing from {skill.name}: {', '.join(sorted(missing_tools))}"

    for reference in (
        "references/pixel-art-craft.md",
        "references/animation-and-spritesheets.md",
        "references/minecraft-textures.md",
    ):
        assert f"]({reference})" in skill_text, f"Missing link in {skill.name}: {reference}"
        reference_path = skill.parent / reference
        assert reference_path.is_file(), f"Missing reference: {reference}"
        reference_text = reference_path.read_text(encoding="utf-8")
        for destination in re.findall(r"\]\(([^\s)]+)\)", reference_text):
            link = urlsplit(destination)
            if link.scheme or link.netloc or not link.path:
                continue
            assert (reference_path.parent / unquote(link.path)).is_file(), f"Broken link in {reference}: {destination}"
