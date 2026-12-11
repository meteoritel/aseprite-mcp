from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.contracts import Byte, FrameIndex, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.results import EditReceipt
from ..core.state import prepare_filename


def _parse_hex_color(value: str) -> tuple[int, int, int] | None:
    """RGB-only parse (alpha dropped); unified via core.colors.parse_hex_color."""
    rgba = parse_hex_color(value)
    return rgba[:3] if rgba else None


async def move_region(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, dest_x: int, dest_y: int) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Cut a rectangular region of pixels and paste it at a new position.

    Coordinates are sprite-global. The source area is left transparent.
    Pixels moved outside the canvas are discarded. Fully transparent
    source pixels do not overwrite destination pixels.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer to operate on
        frame_index: Frame index starting at 1
        x: Left edge of the source region
        y: Top edge of the source region
        width: Region width
        height: Region height
        dest_x: New left edge for the region
        dest_y: New top edge for the region
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    execution = await execute_edit_operation(
        "move_region",
        {"layer_name": layer_name, "frame_index": frame_index, "x": x, "y": y,
         "width": width, "height": height, "dest_x": dest_x, "dest_y": dest_y},
        filename,
    )
    return (
        edit_output(f"Moved {width}x{height} region from ({x},{y}) to ({dest_x},{dest_y}) "
        f"on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def copy_region(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, dest_x: int, dest_y: int, target_layer_name: LayerRef='', target_frame_index: int=0) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Copy a rectangular region of pixels to another position, layer, or frame.

    Coordinates are sprite-global. Fully transparent source pixels do not
    overwrite destination pixels. The destination cel is created when missing.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Source layer
        frame_index: Source frame index starting at 1
        x: Left edge of the source region
        y: Top edge of the source region
        width: Region width
        height: Region height
        dest_x: Left edge of the destination
        dest_y: Top edge of the destination
        target_layer_name: Destination layer (default: same as source)
        target_frame_index: Destination frame (default: same as source)
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    target_frame = target_frame_index if target_frame_index >= 1 else frame_index
    execution = await execute_edit_operation(
        "copy_region",
        {"layer_name": layer_name, "frame_index": frame_index, "x": x, "y": y,
         "width": width, "height": height, "dest_x": dest_x, "dest_y": dest_y,
         "target_layer_name": target_layer_name or layer_name, "target_frame": target_frame},
        filename,
    )
    return (
        edit_output(f"Copied {width}x{height} region from ({x},{y}) to ({dest_x},{dest_y}) "
        f"in {filename}", filename, execution, frame_index)
    )


async def erase_region(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Erase (make transparent) a rectangular region of pixels.

    Coordinates are sprite-global.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer to operate on
        frame_index: Frame index starting at 1
        x: Left edge of the region
        y: Top edge of the region
        width: Region width
        height: Region height
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    execution = await execute_edit_operation(
        "erase_region",
        {"layer_name": layer_name, "frame_index": frame_index, "x": x, "y": y,
         "width": width, "height": height},
        filename,
    )
    return (
        edit_output(f"Erased {width}x{height} region at ({x},{y}) on '{layer_name}' "
        f"frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def erase_color(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, color: str, tolerance: Byte=0) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Make all pixels of a given color transparent (like a magic eraser).

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer to operate on
        frame_index: Frame index starting at 1
        color: Hex color to erase, e.g. "#FF00FF"
        tolerance: Per-channel tolerance 0-255 (default 0 = exact match)
    """
    filename = prepare_filename(filename)

    rgb = _parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    if tolerance < 0 or tolerance > 255:
        raise ToolError("Tolerance must be between 0 and 255")

    execution, count = await execute_edit_with_data(
        "erase_color",
        {"layer_name": layer_name, "frame_index": frame_index, "rgb": rgb, "tolerance": tolerance},
        int, filename=filename,
    )
    return (
        edit_output(f"Erased {count} pixels of {color} on '{layer_name}' "
        f"frame {frame_index} in {filename}", filename, execution, frame_index)
    )
