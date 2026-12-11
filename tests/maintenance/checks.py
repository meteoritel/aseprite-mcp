"""Explicit maintenance checks for startup instructions."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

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


def test_companion_skill_bundle_is_valid(tmp_path):
    root = Path(__file__).resolve().parents[2]
    assert not (root / "SKILL.md").exists()
    skill = root / "skills" / "aseprite-mcp-use" / "SKILL.md"
    assert skill.is_file()
    text = skill.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    frontmatter = text.split("---\n", 2)[1]
    assert "name: aseprite-mcp-use" in frontmatter
    assert "description:" in frontmatter
    for reference in ("references/pixel-art-craft.md", "references/minecraft-textures.md"):
        assert f"]({reference})" in text
        assert (skill.parent / reference).is_file()
