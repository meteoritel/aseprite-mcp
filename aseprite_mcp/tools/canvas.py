import os
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.commands import lua_escape
from ..core.contracts import FrameIndex, HexColor, LayerGroupSpec, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_script, new_canvas_lua, new_project_path, parse_palette_colors, set_palette_lua
from ..core.lua import FIND_LAYER, LAYER_NAMES, lua_layer_ref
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
    palette_lua = ""
    if palette is not None:
        if not palette:
            raise ToolError("palette must contain at least one color")
        palette_lua = set_palette_lua(parse_palette_colors(palette))
    script = FIND_LAYER + new_canvas_lua(width, height, initial_layers, layer_groups) + palette_lua + """
    local function record_layers(layers)
        for _, layer in ipairs(layers) do
            remember_target(layer)
            if layer.isGroup then record_layers(layer.layers) end
        end
    end
    record_layers(spr.layers)
    save_project(spr)
    """
    if palette is not None:
        script += "\nprint(#spr.palettes[1])\n"

    execution = await execute_edit_script(script, output_filename=filename)

    notice = anchor_created_project(filename)
    receipt = CreateCanvasReceipt(
        filename=filename,
        layer_paths=execution.layer_paths,
        palette_size=int(execution.stdout) if palette is not None else None,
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

    safe_layer_name = lua_escape(layer_name)
    safe_group = lua_escape(group)
    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local parent = nil
    if "{safe_group}" ~= "" then
        parent = find_layer(spr, {lua_layer_ref(group)})
        if not parent then print("ERROR:Group '" .. "{safe_group}" .. "' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_group (step 2) first, or inspect groups with get_sprite_info (step 3).") return end
        if not parent.isGroup then print("ERROR:Target is not a group") return end
    end

    app.transaction(function()
        local lyr = spr:newLayer()
        lyr.name = "{safe_layer_name}"
        if parent then lyr.parent = parent end
        _aseprite_edit_targets = {{}}
        remember_target(lyr)
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)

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

    safe_group = lua_escape(group_name)
    safe_parent = lua_escape(parent_group)
    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local parent = nil
    if "{safe_parent}" ~= "" then
        parent = find_layer(spr, {lua_layer_ref(parent_group)})
        if not parent then print("ERROR:Group '" .. "{safe_parent}" .. "' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_group (step 2) first, or inspect groups with get_sprite_info (step 3).") return end
        if not parent.isGroup then print("ERROR:Target is not a group") return end
    end

    app.transaction(function()
        local grp = spr:newGroup()
        grp.name = "{safe_group}"
        if parent then grp.parent = parent end
        _aseprite_edit_targets = {{}}
        remember_target(grp)
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)

    location = f" inside '{parent_group}'" if parent_group else ""
    return edit_output(f"Group '{group_name}' created{location} in {filename}", filename, execution, None, tool_name="add_group")

async def add_frame(filename: str = "") -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add a new frame to the Aseprite file.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
    """
    filename = prepare_filename(filename)
    
    script = """
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    app.transaction(function()
        spr:newFrame()
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)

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

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then
        print("ERROR:Frame index " .. idx .. " out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame / add_frames (step 2) first") return
    end

    app.transaction(function()
        spr.frames[idx].duration = {duration_ms} / 1000.0
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)

    return edit_output(f"Frame {frame_index} duration set to {duration_ms}ms in {filename}", filename, execution, frame_index)
