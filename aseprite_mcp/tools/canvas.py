import os
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.contracts import FrameIndex, HexColor, LayerGroupSpec, LayerRef, PositiveInt, ToolOutput
from ..core.editing import (
    compile_canvas_layers, edit_output, execute_edit_operation, execute_edit_with_data, new_project_path,
    parse_palette_colors,
)
from ..core.results import CreateCanvasReceipt, EditReceipt
from ..core.state import anchor_created_project, prepare_filename
from ..core.workflow import build_next_steps

async def create_canvas(
    width: PositiveInt,
    height: PositiveInt,
    *,
    filename: str,
    overwrite: bool = False,
    initial_layers: Annotated[list[str], Field(min_length=1)] | None = None,
    layer_groups: Annotated[list[LayerGroupSpec], Field(min_length=1)] | None = None,
    palette: Annotated[list[HexColor], Field(min_length=1)] | None = None,
) -> ToolOutput[CreateCanvasReceipt]:
    """[Step 1: Init] Create and anchor a new .aseprite/.ase project (call BEFORE Step 2/3/4 tools).

    Minimal call: {"width": 16, "height": 16, "filename": "D:/art/sprite.aseprite", "initial_layers": ["base", "detail"]}.
    Pass `initial_layers`, `layer_groups`, and `palette` to build a multi-layer or grouped project
    with its stored palette in one invocation. To split a composite ASCII grid into editable
    layers in one step, use `call_tool("create_layered_sprite", ...)`.
    Next: Step 2 (`draw_sprite_maps` / `draw_sprite_map`).

    Args:
        width: Width of the canvas in pixels
        height: Height of the canvas in pixels
        filename: Project path ending in .aseprite or .ase (absolute, or relative when ASEPRITE_MCP_WORKSPACE is configured).
            An omitted extension becomes .aseprite. The saved project becomes the active file.
        overwrite: Replace an existing native project (default False)
        initial_layers: Unique top-level layer names, listed bottom to top. Omit when using only layer_groups or Aseprite's default layer.
        layer_groups: Optional top-level layer groups with nested child layers or subgroups, listed bottom to top (e.g. [{"name": "helmet", "layers": ["base", "shade", "outline"]}]).
        palette: Optional ordered list of hex colors (#RGB, #RGBA, #RRGGBB or #RRGGBBAA) stored as the project palette.
    """
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    filename = new_project_path(filename)
    if os.path.exists(filename) and not overwrite:
        raise ToolError(f"Project already exists: {filename}; pass overwrite=true to replace it")
    if palette is not None and not palette:
        raise ToolError("palette must contain at least one color")
    colors = parse_palette_colors(palette) if palette is not None else None
    layer_tree = compile_canvas_layers(initial_layers, layer_groups)
    execution, palette_size = await execute_edit_with_data(
        "create_canvas", {"width": width, "height": height, **layer_tree, "palette": colors},
        int, output_filename=filename,
    )

    notice = anchor_created_project(filename)
    receipt = CreateCanvasReceipt(
        filename=filename,
        layer_paths=execution.layer_paths,
        palette_size=palette_size if palette is not None else None,
    )
    return ToolOutput(
        summary=f"Canvas created: {filename} ({notice}).",
        data=receipt,
        next=build_next_steps("create_canvas", data=receipt),
    )

async def add_layer(filename: str = "", *, layer_name: str, group: LayerRef = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add a new layer to the Aseprite file.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Name of the new layer
        group: Optional group to place the new layer inside, by name or
            "group/subgroup" path (default: top level)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("add_layer", {"layer_name": layer_name, "group": group}, filename)

    location = f" inside group '{group}'" if group else ""
    return edit_output(f"Layer '{layer_name}' added{location} to {filename}", filename, execution, None, tool_name="add_layer")

async def add_group(filename: str = "", *, group_name: str, parent_group: LayerRef = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add a new, empty group layer.

    Combine with add_layer(group=...) / duplicate_layer(group=...) to build a
    grouped layer structure.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        group_name: Name of the new group
        parent_group: Optional existing group to nest the new group inside, by
            name or "group/subgroup" path (default: top level)
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("add_group", {"group_name": group_name, "parent_group": parent_group}, filename)

    location = f" inside '{parent_group}'" if parent_group else ""
    return edit_output(f"Group '{group_name}' created{location} in {filename}", filename, execution, None, tool_name="add_group")

async def add_frame(filename: str = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add a new frame to the Aseprite file.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
    """
    filename = prepare_filename(filename)
    
    execution = await execute_edit_operation("add_frame", {}, filename)

    return edit_output(f"New frame added successfully to {filename}", filename, execution, None, tool_name="add_frame")


async def set_frame_duration(filename: str = "", *, frame_index: FrameIndex, duration_ms: PositiveInt) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Set the duration of a frame in milliseconds.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        frame_index: Frame index starting at 1
        duration_ms: Duration in milliseconds
    """
    filename = prepare_filename(filename)
    if duration_ms <= 0:
        raise ToolError("Duration must be > 0")

    execution = await execute_edit_operation("set_frame_duration", {"frame_index": frame_index, "duration_ms": duration_ms}, filename)

    return edit_output(f"Frame {frame_index} duration set to {duration_ms}ms in {filename}", filename, execution, frame_index)
