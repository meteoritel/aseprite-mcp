import os
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import Byte, ContractModel, FrameIndex, NonnegativeInt, PositiveInt, ToolOutput
from ..core.image_read import is_raster_image, raster_color_stats
from ..core.operations import run_operation
from ..core.results import ChangedBounds, ColorStats, ExportReceipt, FrameDifference
from ..core.state import prepare_filename


async def render_onion_skin(filename: str = "", *, frame_index: FrameIndex, output_filename: str, before: NonnegativeInt = 1, after: NonnegativeInt = 1, scale: int = 4, ghost_opacity: Byte = 100) -> ToolOutput[ExportReceipt]:
    """[Step 3: Review — requires Step 1 project] Render a frame with neighboring frames as translucent onion-skin ghosts.

    Produces a PNG of the given frame composited over ghosted copies of
    the surrounding frames — the batch-mode equivalent of Aseprite's
    onion skinning. Essential for checking motion continuity while
    animating: export it, open the PNG, and verify the in-between
    positions line up.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        frame_index: Frame to render, starting at 1
        output_filename: Output PNG path
        before: Number of previous frames to ghost (default 1)
        after: Number of following frames to ghost (default 1)
        scale: Integer nearest-neighbor scale factor (default 4)
        ghost_opacity: Opacity of ghost frames, 0-255 (default 100)
    """
    filename = prepare_filename(filename)
    if not output_filename:
        raise ToolError("output_filename is required")
    output_filename = prepare_filename(output_filename, must_exist=False, anchor=False)
    if scale < 1 or scale > 64:
        raise ToolError("scale must be between 1 and 64")
    if not (0 <= ghost_opacity <= 255):
        raise ToolError("ghost_opacity must be between 0 and 255")
    if before < 0 or after < 0:
        raise ToolError("before and after must be >= 0")
    if not output_filename.lower().endswith(".png"):
        output_filename = f"{output_filename}.png"

    await run_operation(
        "render_onion_skin",
        {"frame_index": frame_index, "output": os.path.abspath(output_filename), "before": before,
         "after": after, "scale": scale, "ghost_opacity": ghost_opacity},
        Literal[True], filename=filename,
    )
    if not os.path.isfile(output_filename):
        raise ToolError("Aseprite did not save the onion-skin PNG")
    return ToolOutput(summary=f"Onion-skin render of frame {frame_index} "
                      f"(-{before}/+{after} ghosts) saved to {output_filename} at {scale}x",
                      data=ExportReceipt(files=[output_filename]))


class _FrameComparison(ContractModel):
    changed_pixels: int
    total_pixels: int
    changed_bounds: ChangedBounds | None = None


async def compare_frames(filename: str = "", *, frame_a: FrameIndex, frame_b: FrameIndex) -> ToolOutput[FrameDifference]:
    """[Step 3: Inspect — requires Step 1 project] Compare two frames and report how much they differ.

    Composites the *visible* layers (non-destructively) and diffs the two
    frames pixel by pixel. Use while animating to confirm a frame actually
    changed, or that it did not change too much. Hidden layers do not
    count as a change.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        frame_a: First frame index, starting at 1
        frame_b: Second frame index, starting at 1

    Returns:
        JSON with changed pixel count, total pixels, percent changed,
        and the bounding box of the changed region.
    """
    filename = prepare_filename(filename)

    difference = await run_operation(
        "compare_frames", {"frame_a": frame_a, "frame_b": frame_b}, _FrameComparison, filename=filename,
    )
    changed, total = difference.changed_pixels, difference.total_pixels
    result: FrameDifference = {
        "frame_a": frame_a,
        "frame_b": frame_b,
        "changed_pixels": changed,
        "total_pixels": total,
        "percent_changed": round(changed / total * 100, 2) if total else 0,
    }
    if difference.changed_bounds is not None:
        result["changed_bounds"] = difference.changed_bounds
    return ToolOutput(summary="Compare frames completed", data=result)


async def get_color_stats(filename: str = "", frame_index: FrameIndex = 1, top: PositiveInt = 16) -> ToolOutput[ColorStats]:
    """[Step 3: Inspect — requires Step 1 project or read-only external image] Report the colors used in a frame and how often each appears.

    Composites the visible layers and counts pixels with alpha above zero,
    grouped by RGB. Use get_palette to inspect the sprite's stored palette.
    Also reads external `.png`/`.bmp`/`.webp` reference images directly in
    read-only mode without starting Aseprite or changing the active file.

    Args:
        filename: Native project (optional; defaults to active file) or external raster reference image (.png/.bmp/.webp).
        frame_index: Frame to analyze, starting at 1 (default 1)
        top: How many of the most-used colors to list (default 16)

    Returns:
        JSON with unique RGB count, opaque_pixels (including partial alpha),
        and the top colors with usage counts.
    """
    external_raster = bool(filename) and is_raster_image(filename)
    filename = prepare_filename(filename, anchor=not external_raster)
    if top < 1:
        raise ToolError("top must be >= 1")
    if is_raster_image(filename):
        if frame_index != 1:
            raise ToolError("External raster images only support frame_index=1")
        return ToolOutput(
            summary="Get color stats completed (read-only external image)",
            data=raster_color_stats(filename, frame_index=1, top=top),
        )

    stats = await run_operation(
        "get_color_stats", {"frame_index": frame_index, "top": top}, ColorStats, filename=filename,
    )
    return ToolOutput(summary="Get color stats completed", data=stats)
