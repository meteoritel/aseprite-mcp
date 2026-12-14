"""Load the MCP initialization instructions from their file boundary."""

from pathlib import Path


def load_instructions(path: Path) -> str:
    recovery = f"Restore a readable, nonempty UTF-8 instructions.md at '{path}'."
    try:
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"Cannot read MCP instructions. {recovery}") from exc
    if not content:
        raise RuntimeError(f"MCP instructions are blank. {recovery}")
    return content
