"""Read Aseprite JSON sheet metadata produced by batch exports."""

import json
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError


def read_sheet_metadata(path: Path, expected_frames: int) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        frames = data["frames"]
        if not isinstance(frames, (list, dict)) or len(frames) != expected_frames:
            raise ValueError("wrong frame collection")
        return data
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ToolError(f"Aseprite returned invalid sheet metadata: {exc}") from exc
