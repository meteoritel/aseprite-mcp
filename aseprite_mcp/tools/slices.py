from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import ContractModel, LayerPath, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.operations import run_operation
from ..core.results import EditReceipt, SliceInfo
from ..core.state import prepare_filename


class GroupSliceTarget(ContractModel):
    layer_name: str = Field(min_length=1, description="Exact direct child name within the container.")
    slice_name: str = Field(min_length=1, description="New slice name.")


async def create_group_slices(
    *,
    filename: str = "",
    container_group: LayerPath,
    targets: Annotated[list[GroupSliceTarget], Field(min_length=1)],
) -> ToolOutput[list[SliceInfo]]:
    """Create named slices from the isolated visible bounds of container children.

    Args:
        filename: Single-frame native project, defaulting to the active file.
        container_group: Exact path to the parent group.
        targets: Direct image layers or subgroups and their new slice names.
    """
    filename = prepare_filename(filename)
    _, created = await execute_edit_with_data(
        "create_group_slices",
        {"container_group": container_group, "targets": [target.model_dump() for target in targets]},
        list[SliceInfo], filename=filename,
    )
    return ToolOutput(summary="Created slices from isolated group bounds", data=created)


async def create_slice(filename: str = "", *, name: str, x: int, y: int, width: PositiveInt, height: PositiveInt) -> ToolOutput[EditReceipt]:
    """Create a named slice (a rectangular region usable by game engines).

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
    """Set a slice's 9-patch center rectangle (relative to the slice origin).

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
    """Set a slice's pivot point (relative to the slice origin).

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
    """List all slices with their bounds, 9-patch centers, and pivots.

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
    """Delete a slice by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name to delete
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("delete_slice", {"name": name}, filename)
    return edit_output(f"Slice '{name}' deleted from {filename}", filename, execution, None)
