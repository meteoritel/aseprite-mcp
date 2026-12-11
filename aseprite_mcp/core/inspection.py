"""Read native sprite metadata through the Aseprite runtime."""

from typing import Annotated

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
