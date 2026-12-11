from mcp.server.mcpserver.exceptions import ToolError

from ..core.contracts import PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation
from ..core.operations import run_operation
from ..core.results import EditReceipt, SliceInfo
from ..core.state import prepare_filename

async def create_slice(filename: str = "", *, name: str, x: int, y: int, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Create a named slice (a rectangular region usable by game engines).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name
        x: Left edge of the slice
        y: Top edge of the slice
        width: Slice width
        height: Slice height
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    if not name:
        raise ToolError("Slice name cannot be empty")

    execution = await execute_edit_operation(
        "create_slice", {"name": name, "x": x, "y": y, "width": width, "height": height}, filename,
    )
    return edit_output(f"Slice '{name}' created at ({x},{y}) {width}x{height} in {filename}", filename, execution, None)


async def set_slice_center(filename: str = "", *, name: str, x: int, y: int, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set a slice's 9-patch center rectangle (relative to the slice origin).

    The center defines the stretchable region for 9-patch scaling in
    game engines.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name
        x: Center-rect left edge, relative to the slice
        y: Center-rect top edge, relative to the slice
        width: Center-rect width
        height: Center-rect height
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    execution = await execute_edit_operation(
        "set_slice_center", {"name": name, "x": x, "y": y, "width": width, "height": height}, filename,
    )
    return edit_output(f"Slice '{name}' 9-patch center set to ({x},{y}) {width}x{height} in {filename}", filename, execution, None)


async def set_slice_pivot(filename: str = "", *, name: str, x: int, y: int) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set a slice's pivot point (relative to the slice origin).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name
        x: Pivot x, relative to the slice
        y: Pivot y, relative to the slice
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation(
        "set_slice_pivot", {"name": name, "x": x, "y": y}, filename,
    )
    return edit_output(f"Slice '{name}' pivot set to ({x},{y}) in {filename}", filename, execution, None)


async def list_slices(filename: str = "") -> ToolOutput[list[SliceInfo]]:
    """[Step 3: Inspect — requires Step 1 project] List all slices with their bounds, 9-patch centers, and pivots.

    Args:
        filename: Aseprite file to read (optional; defaults to the
            session's active file)

    Returns:
        JSON array of {name, x, y, width, height, center?, pivot?}.
    """
    filename = prepare_filename(filename)

    slices = await run_operation("list_slices", {}, list[SliceInfo], filename=filename)
    return ToolOutput(summary="List slices completed", data=slices)


async def delete_slice(filename: str = "", *, name: str) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Delete a slice by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name to delete
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("delete_slice", {"name": name}, filename)
    return edit_output(f"Slice '{name}' deleted from {filename}", filename, execution, None)
