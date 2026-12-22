"""Validate and build the Minecraft Java texture metadata contract."""

import json
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from .playback import playback_indices
from .sheet_metadata import read_sheet_metadata

MILLISECONDS_PER_TICK = 50


DEFAULT_STATIC_SIDECAR_ADVICE = (
    "Choose a new output filename, or use emit_mcmeta='always' to replace the metadata."
)


def check_static_sidecar(sidecar: Path, *, advice: str = DEFAULT_STATIC_SIDECAR_ADVICE) -> None:
    try:
        content = sidecar.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        if not sidecar.is_symlink():
            return
        raise ToolError(f"Could not read existing metadata '{sidecar}'. {advice}") from exc
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Could not read existing metadata '{sidecar}': {exc}. {advice}") from exc
    try:
        metadata = json.loads(content)
    except ValueError as exc:
        raise ToolError(f"Invalid JSON metadata in '{sidecar}': {exc}. {advice}") from exc
    if not isinstance(metadata, dict):
        raise ToolError(f"Expected a JSON object in '{sidecar}'. {advice}")
    if "animation" in metadata:
        raise ToolError(f"Static PNG conflicts with existing animation metadata in '{sidecar}'. {advice}")


def read_strip_metadata(path: Path, width: int, height: int, durations: list[int]) -> None:
    sheet = read_sheet_metadata(path, len(durations))
    frames = sheet["frames"]
    if not isinstance(frames, list):
        raise ToolError("Aseprite returned invalid Minecraft frame metadata")
    for index, frame in enumerate(frames):
        rect = {"x": 0, "y": index * height, "w": width, "h": height}
        if (not isinstance(frame, dict) or frame.get("frame") != rect
                or frame.get("duration") != durations[index]
                or frame.get("rotated") is not False or frame.get("trimmed") is not False):
            raise ToolError("Aseprite returned an invalid Minecraft frame layout or duration")


def build_animation_metadata(width: int, height: int, durations: list[int], direction: str) -> dict:
    return {"animation": {
        "width": width, "height": height, "interpolate": False,
        "frames": [{"index": index, "time": durations[index] // MILLISECONDS_PER_TICK}
                   for index in playback_indices(len(durations), direction)],
    }}
