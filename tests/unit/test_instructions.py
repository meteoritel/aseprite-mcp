"""Startup instructions are a real file boundary with explicit recovery failures."""

import pytest

from aseprite_mcp.core.instructions import load_instructions

pytestmark = pytest.mark.unit


def test_load_instructions_reads_trimmed_utf8_text(tmp_path):
    instructions = tmp_path / "instructions.md"
    instructions.write_text("\nUse the discovery tools.\n", encoding="utf-8")
    assert load_instructions(instructions) == "Use the discovery tools."


@pytest.mark.parametrize("case", ["missing", "directory", "invalid-utf8"])
def test_load_instructions_rejects_unreadable_sources(tmp_path, case):
    instructions = tmp_path / "instructions.md"
    if case == "directory":
        instructions.mkdir()
    elif case == "invalid-utf8":
        instructions.write_bytes(b"\xff")

    with pytest.raises(RuntimeError) as error:
        load_instructions(instructions)
    message = str(error.value)
    assert "Cannot read MCP instructions" in message
    assert str(instructions) in message and "Restore a readable, nonempty UTF-8 instructions.md" in message


def test_load_instructions_rejects_blank_content(tmp_path):
    instructions = tmp_path / "instructions.md"
    instructions.write_text(" \n\t", encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        load_instructions(instructions)
    assert "MCP instructions are blank" in str(error.value)
    assert str(instructions) in str(error.value)
