from pathlib import Path
from typing import Literal
import uuid

from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import Byte, ContractModel, ExportScale, FrameIndex, NonnegativeInt, PositiveInt, ToolOutput
from ..core.frame_review import publish_preview, resolve_save_preview_path
from ..core.image_read import is_raster_image, raster_color_stats
from ..core.operations import run_operation
from ..core.file_publication import check_paths, input_file
from ..core.results import ChangedBounds, ColorStats, ExportReceipt, FrameDifference
from ..core.sheets import AUTO_PREVIEW_MAX_PIXELS
from ..core.state import get_review_directory, prepare_filename
from ..core.workflow import inspect_project_steps, reference_steps, safe_next


class OnionSkinReview(ExportReceipt):
    preview_png: str
    preview_scale: int
    preview_lifetime: Literal["session"] = "session"


async def render_onion_skin(
    filename: str = "", *, frame_index: FrameIndex, save_preview_to: str = "", before: NonnegativeInt = 1,
    after: NonnegativeInt = 1, scale: ExportScale = 4, ghost_opacity: Byte = 100,
) -> ToolOutput[OnionSkinReview]:
    """Review a frame over translucent neighboring frames in an inline PNG.

    Args:
        filename: Aseprite file to read (optional; defaults to the session's active file)
        frame_index: Frame to render, starting at 1
        save_preview_to: Optional persistent PNG path. The inline preview also lives for the session.
        before: Number of previous frames to ghost (default 1)
        after: Number of following frames to ghost (default 1)
        scale: Integer nearest-neighbor scale factor (default 4)
        ghost_opacity: Opacity of ghost frames, 0-255 (default 100)
    """
    filename = prepare_filename(filename)
    project = input_file(Path(filename), "filename")
    saved_preview = resolve_save_preview_path(save_preview_to)
    if saved_preview is not None:
        check_paths([project], [saved_preview])
    preview = Path(get_review_directory()) / f"onion-{uuid.uuid4().hex}.png"
    try:
        await run_operation(
            "render_onion_skin",
            {"frame_index": frame_index, "output": str(preview), "before": before, "after": after,
             "scale": scale, "ghost_opacity": ghost_opacity, "max_pixels": AUTO_PREVIEW_MAX_PIXELS},
            Literal[True], filename=filename,
        )
        if not preview.is_file():
            raise ToolError("Aseprite did not save the onion-skin PNG")
        encoded = preview.read_bytes()
        if saved_preview is not None:
            publish_preview(preview, saved_preview, inputs=[project])
        data = OnionSkinReview(
            files=[str(saved_preview.path if saved_preview is not None else preview)], preview_png=str(preview), preview_scale=scale,
        )
        return ToolOutput(summary=f"Onion-skin review of frame {frame_index} at {scale}x", data=data, pngs=[encoded])
    except BaseException:
        preview.unlink(missing_ok=True)
        raise


class _FrameComparison(ContractModel):
    changed_pixels: int
    total_pixels: int
    changed_bounds: ChangedBounds | None = None


async def compare_frames(filename: str = "", *, frame_a: FrameIndex, frame_b: FrameIndex) -> ToolOutput[FrameDifference]:
    """Compare two frames and report how much they differ.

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
    return ToolOutput(
        summary="Compare frames completed",
        data=result,
        next=safe_next(inspect_project_steps, filename, frame_b),
    )


async def get_color_stats(filename: str = "", frame_index: FrameIndex = 1, top: PositiveInt = 16) -> ToolOutput[ColorStats]:
    """Report the colors used in a frame and how often each appears.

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
    if is_raster_image(filename):
        if frame_index != 1:
            raise ToolError("External raster images only support frame_index=1")
        return ToolOutput(
            summary="Get color stats completed (read-only external image)",
            data=raster_color_stats(filename, frame_index=1, top=top),
            next=safe_next(reference_steps, filename),
        )

    stats = await run_operation(
        "get_color_stats", {"frame_index": frame_index, "top": top}, ColorStats, filename=filename,
    )
    return ToolOutput(
        summary="Get color stats completed",
        data=stats,
        next=safe_next(inspect_project_steps, filename, frame_index),
    )
