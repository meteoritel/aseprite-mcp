"""Read native sprite metadata through the Aseprite runtime."""

from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BeforeValidator

from .operations import run_operation
from .results import SpriteInfo


def _restore_root_parents(metadata: object) -> object:
    # Assigning nil to a Lua table field omits the key from its JSON object.
    if isinstance(metadata, dict) and isinstance(metadata.get("layers"), list):
        for layer in metadata["layers"]:
            if isinstance(layer, dict):
                layer.setdefault("parent", None)
    return metadata


_SpriteMetadata = Annotated[SpriteInfo, BeforeValidator(_restore_root_parents)]


async def read_sprite_info(filename: str) -> SpriteInfo:
    return await run_operation("get_sprite_info", {}, _SpriteMetadata, filename=filename)


def select_frames(info: SpriteInfo, frame_index: int | None = None, tag_name: str = "") -> tuple[list[int], str]:
    if frame_index is not None:
        if frame_index > info["frames"]:
            raise ToolError(f"Frame index {frame_index} out of range (sprite has {info['frames']} frames, 1-based)")
        return [frame_index], "forward"
    if tag_name:
        tag = next((tag for tag in info["tags"] if tag["name"] == tag_name), None)
        if tag is None:
            raise ToolError(f"Tag not found: {tag_name}")
        return list(range(tag["from"], tag["to"] + 1)), tag["direction"]
    return list(range(1, info["frames"] + 1)), "forward"
