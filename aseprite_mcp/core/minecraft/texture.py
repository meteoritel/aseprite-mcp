"""Validate and build the Minecraft Java texture metadata contract."""

from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ..playback import playback_indices
from ..results import SliceTextureDelivery, TextureFrame
from ..sheet_metadata import read_sheet_metadata
from ..static_delivery import Publication

MILLISECONDS_PER_TICK = 50


class TextureDelivery(Publication):
    png: str
    mcmeta: str | None
    frames: list[TextureFrame]


class SliceDelivery(Publication):
    textures: list[SliceTextureDelivery]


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
