from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import FrameIndex, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation
from ..core.results import EditReceipt
from ..core.state import prepare_filename


async def flip_layer(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, direction: Literal['horizontal', 'vertical']='horizontal') -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Flip a layer's image horizontally or vertically.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to flip
        frame_index: Frame index starting at 1
        direction: "horizontal" or "vertical"
    """
    filename = prepare_filename(filename)
    if direction not in ("horizontal", "vertical"):
        raise ToolError("direction must be 'horizontal' or 'vertical'")

    execution = await execute_edit_operation(
        "flip_layer",
        {"layer_name": layer_name, "frame_index": frame_index, "direction": direction},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' flipped {direction}ly in {filename}", filename, execution, frame_index)


async def rotate_layer(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, angle: Literal[90, 180, 270]=90) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Rotate a layer's image 90, 180, or 270 degrees clockwise.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to rotate
        frame_index: Frame index starting at 1
        angle: Rotation angle: 90, 180, or 270 (clockwise)
    """
    filename = prepare_filename(filename)
    if angle not in (90, 180, 270):
        raise ToolError("angle must be 90, 180, or 270")

    execution = await execute_edit_operation(
        "rotate_layer",
        {"layer_name": layer_name, "frame_index": frame_index, "angle": angle},
        filename,
    )
    return edit_output(f"Layer '{layer_name}' rotated {angle}° clockwise in {filename}"
, filename, execution, frame_index)

async def resize_canvas(filename: str = "", *, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Scale the canvas and all its content to new dimensions.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        width: New canvas width in pixels
        height: New canvas height in pixels
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    execution = await execute_edit_operation(
        "resize_canvas",
        {"width": width, "height": height},
        filename,
    )
    return edit_output(f"Canvas resized to {width}x{height} in {filename}", filename, execution, None)


async def crop_canvas(filename: str = "", *, x: int, y: int, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Crop the canvas to the given rectangle, discarding content outside it.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        x: Left edge of the crop area
        y: Top edge of the crop area
        width: Width of the crop area
        height: Height of the crop area
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    execution = await execute_edit_operation(
        "crop_canvas",
        {"x": x, "y": y, "width": width, "height": height},
        filename,
    )
    return edit_output(f"Canvas cropped to ({x},{y}) {width}x{height} in {filename}", filename, execution, None)
