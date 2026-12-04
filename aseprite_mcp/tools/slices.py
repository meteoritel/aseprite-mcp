import json

from mcp.server.mcpserver.exceptions import ToolError

from ..core.commands import AsepriteCommand, lua_escape
from ..core.contracts import PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_script
from ..core.results import EditReceipt, SliceInfo
from ..core.state import prepare_filename

_FIND_SLICE = """
local function find_slice(spr, name)
    for _, slice in ipairs(spr.slices) do
        if slice.name == name then return slice end
    end
    return nil
end
"""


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

    safe_name = lua_escape(name)
    script = f"""
    {_FIND_SLICE}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    if find_slice(spr, "{safe_name}") then print("ERROR:Slice with that name already exists") return end

    app.transaction(function()
        local slice = spr:newSlice(Rectangle({x}, {y}, {width}, {height}))
        slice.name = "{safe_name}"
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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

    safe_name = lua_escape(name)
    script = f"""
    {_FIND_SLICE}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local slice = find_slice(spr, "{safe_name}")
    if not slice then print("ERROR:Slice not found; call create_slice (step 2) first or check list_slices (step 3)") return end

    app.transaction(function()
        slice.center = Rectangle({x}, {y}, {width}, {height})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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

    safe_name = lua_escape(name)
    script = f"""
    {_FIND_SLICE}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local slice = find_slice(spr, "{safe_name}")
    if not slice then print("ERROR:Slice not found; call create_slice (step 2) first or check list_slices (step 3)") return end

    app.transaction(function()
        slice.pivot = Point({x}, {y})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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

    # Emit one JSON object per slice (name via Lua %q) instead of a
    # '|'-delimited line, so a '|' (or comma/colon) in a slice name can no
    # longer break the parse for the whole sprite.
    script = """
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    for _, slice in ipairs(spr.slices) do
        local b = slice.bounds
        local parts = {}
        parts[#parts + 1] = string.format('"name":%s', string.format("%q", slice.name))
        parts[#parts + 1] = string.format('"x":%d,"y":%d,"width":%d,"height":%d', b.x, b.y, b.width, b.height)
        if slice.center then
            local c = slice.center
            parts[#parts + 1] = string.format('"center":{"x":%d,"y":%d,"width":%d,"height":%d}', c.x, c.y, c.width, c.height)
        end
        if slice.pivot then
            parts[#parts + 1] = string.format('"pivot":{"x":%d,"y":%d}', slice.pivot.x, slice.pivot.y)
        end
        print("SLICE:{" .. table.concat(parts, ",") .. "}")
    end
    print("DONE")
    """

    output = await AsepriteCommand.execute_lua_script_checked(script, filename)

    slices = []
    for line in output.splitlines():
        if not line.startswith("SLICE:"):
            continue
        slices.append(json.loads(line[len("SLICE:"):]))
    return ToolOutput(summary='List slices completed', data=slices)


async def delete_slice(filename: str = "", *, name: str) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Delete a slice by name.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        name: Slice name to delete
    """
    filename = prepare_filename(filename)

    safe_name = lua_escape(name)
    script = f"""
    {_FIND_SLICE}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local slice = find_slice(spr, "{safe_name}")
    if not slice then print("ERROR:Slice not found; call create_slice (step 2) first or check list_slices (step 3)") return end

    app.transaction(function()
        spr:deleteSlice(slice)
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Slice '{name}' deleted from {filename}", filename, execution, None)
