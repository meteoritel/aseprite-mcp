from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import FrameIndex, LayerRef, PositiveInt, Region, ToolOutput
from ..core.operations import run_operation
from ..core.region_read import check_region_budget, read_region_rgba
from ..core.results import PixelColor
from ..core.state import prepare_filename


type RGBA = tuple[int, int, int, int]

# Rectangular pixel tools expand each sample into an individual MCP object.
MAX_RECT_PIXELS = 1_000_000


def _pixel(x: int, y: int, rgba: RGBA) -> PixelColor:
    red, green, blue, alpha = rgba
    return {"x": x, "y": y, "hex": f"#{red:02x}{green:02x}{blue:02x}", "r": red, "g": green, "b": blue, "a": alpha}


def _requested_region(x: int, y: int, width: int, height: int) -> Region:
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    return Region(x=x, y=y, width=width, height=height)


async def _read_rectangle(
    operation: str, filename: str, region: Region, frame_index: int, layer_name: LayerRef | None = None,
) -> list[PixelColor]:
    check_region_budget(region, MAX_RECT_PIXELS)
    with TemporaryDirectory(prefix="aseprite-region-") as directory:
        path = Path(directory) / "pixels.rgba"
        await run_operation(
            operation, {"region": region.model_dump(), "frame_index": frame_index, "layer_name": layer_name,
                        "path": str(path)},
            Literal[True], filename=filename,
        )
        rgba = read_region_rgba(path, region)
    pixels = []
    for index, start in enumerate(range(0, len(rgba), 4)):
        y, x = divmod(index, region.width)
        red, green, blue, alpha = rgba[start:start + 4]
        pixels.append(_pixel(region.x + x, region.y + y, (red, green, blue, alpha)))
    return pixels


async def get_pixel_color(filename: str='', *, x: int, y: int, layer_name: LayerRef, frame_index: FrameIndex) -> ToolOutput[PixelColor]:
    """[Step 3: Inspect — requires Step 1 project] Read the RGBA color of a single pixel from one layer's cel.

    This is a single-cel read: it ignores layer visibility and everything
    drawn above or below. For "what the player sees", use
    get_composite_pixel instead. Tilemap layers cannot be read this way —
    their cel stores tile indexes, so the call is refused with a hint.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        x: X coordinate (sprite-global)
        y: Y coordinate (sprite-global)
        layer_name: Explicit layer name or group path
        frame_index: Frame index starting at 1
    """
    filename = prepare_filename(filename)
    if not layer_name:
        raise ToolError("Invalid layer_name: specify an explicit layer")
    rgba = await run_operation(
        "get_pixel_color", {"x": x, "y": y, "layer_name": layer_name, "frame_index": frame_index},
        RGBA, filename=filename,
    )
    return ToolOutput(summary="Get pixel color completed", data=_pixel(x, y, rgba))


async def get_pixels_rect(filename: str='', *, x: int, y: int, width: PositiveInt, height: PositiveInt, layer_name: LayerRef, frame_index: FrameIndex) -> ToolOutput[list[PixelColor]]:
    """[Step 3: Inspect — requires Step 1 project] Read all pixel colors in a rectangular region from one layer's cel.

    Single-cel read: layer visibility is ignored and nothing above or below
    is composited in. For "what the player sees", use get_composite_rect.
    Tilemap layers are refused — their cel stores tile indexes, not pixels.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        x: Top-left x coordinate (sprite-global)
        y: Top-left y coordinate (sprite-global)
        width: Width of the region
        height: Height of the region
        layer_name: Explicit layer name or group path
        frame_index: Frame index starting at 1

    Returns:
        JSON array of {x, y, hex, r, g, b, a} objects
    """
    filename = prepare_filename(filename)
    region = _requested_region(x, y, width, height)
    if not layer_name:
        raise ToolError("Invalid layer_name: specify an explicit layer")
    pixels = await _read_rectangle("get_pixels_rect", filename, region, frame_index, layer_name)
    return ToolOutput(summary="Get pixels rect completed", data=pixels)


async def get_composite_pixel(filename: str = "", *, x: int, y: int, frame_index: FrameIndex = 1) -> ToolOutput[PixelColor]:
    """[Step 3: Inspect — requires Step 1 project] Read the RGBA colour VISIBLE at a pixel (flattened composite of all layers).

    Unlike get_pixel_color (which reads a single cel), this composites every
    visible layer — "what the player actually sees" — by flattening a throwaway
    clone. Essential for value/CVD QA on grouped/multi-layer scenes.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        x: X coordinate (sprite-global)
        y: Y coordinate (sprite-global)
        frame_index: Frame index starting at 1
    """
    filename = prepare_filename(filename)
    rgba = await run_operation(
        "get_composite_pixel", {"x": x, "y": y, "frame_index": frame_index}, RGBA, filename=filename,
    )
    return ToolOutput(summary="Get composite pixel completed", data=_pixel(x, y, rgba))


async def get_composite_rect(filename: str = "", *, x: int, y: int, width: PositiveInt, height: PositiveInt, frame_index: FrameIndex = 1) -> ToolOutput[list[PixelColor]]:
    """[Step 3: Inspect — requires Step 1 project] Read VISIBLE RGBA over a rectangle (flattened composite of all layers).

    The rectangular counterpart of get_composite_pixel — reads the composited
    pixels every visible layer produces, not a single cel.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        x: Top-left x (sprite-global)
        y: Top-left y (sprite-global)
        width: Region width
        height: Region height
        frame_index: Frame index starting at 1

    Returns:
        JSON array of {x, y, hex, r, g, b, a} objects
    """
    filename = prepare_filename(filename)
    region = _requested_region(x, y, width, height)
    pixels = await _read_rectangle("get_composite_rect", filename, region, frame_index)
    return ToolOutput(summary="Get composite rect completed", data=pixels)
