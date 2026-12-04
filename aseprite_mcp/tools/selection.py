from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.commands import lua_escape
from ..core.contracts import Byte, FrameIndex, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_script
from ..core.lua import FIND_LAYER, LAYER_NAMES, NORMALIZE_CEL, PSET, lua_layer_ref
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

    safe_layer = lua_escape(layer_name)
    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    {NORMALIZE_CEL}
    {PSET}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index " .. idx .. " out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first") return end

    local target = find_layer(spr, {lua_layer_ref(layer_name)})
    if not target then print("ERROR:Layer '{safe_layer}' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).") return end

    app.transaction(function()
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        if not cel then print("ERROR:No cel at that layer/frame; draw pixels with draw_sprite_maps / draw_pixels_at (step 2) first") return end
        local img = cel.image

        local buf = {{}}
        for ry = 0, {height} - 1 do
            buf[ry] = {{}}
            for rx = 0, {width} - 1 do
                local sx = {x} + rx
                local sy = {y} + ry
                if sx >= 0 and sy >= 0 and sx < img.width and sy < img.height then
                    buf[ry][rx] = img:getPixel(sx, sy)
                    img:putPixel(sx, sy, 0)
                else
                    buf[ry][rx] = 0
                end
            end
        end

        for ry = 0, {height} - 1 do
            for rx = 0, {width} - 1 do
                local v = buf[ry][rx]
                if app.pixelColor.rgbaA(v) > 0 then
                    pset(img, {dest_x} + rx, {dest_y} + ry, v)
                end
            end
        end
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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

    safe_layer = lua_escape(layer_name)
    safe_target_layer = lua_escape(target_layer_name or layer_name)
    target_frame = target_frame_index if target_frame_index >= 1 else frame_index

    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    {NORMALIZE_CEL}
    {PSET}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local src_idx = {frame_index}
    local dst_idx = {target_frame}
    if src_idx < 1 or src_idx > #spr.frames then print("ERROR:Source frame index out of range") return end
    if dst_idx < 1 or dst_idx > #spr.frames then print("ERROR:Target frame index out of range") return end

    local src_layer = find_layer(spr, {lua_layer_ref(layer_name)})
    if not src_layer then print("ERROR:Source layer '{safe_layer}' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).") return end
    local dst_layer = find_layer(spr, {lua_layer_ref(target_layer_name or layer_name)})
    if not dst_layer then print("ERROR:Target layer '{safe_target_layer}' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).") return end

    app.transaction(function()
        local src_cel = normalize_cel(spr, src_layer, spr.frames[src_idx], false)
        if not src_cel then print("ERROR:No cel at source layer/frame") return end
        local src_img = src_cel.image

        local buf = {{}}
        for ry = 0, {height} - 1 do
            buf[ry] = {{}}
            for rx = 0, {width} - 1 do
                local sx = {x} + rx
                local sy = {y} + ry
                if sx >= 0 and sy >= 0 and sx < src_img.width and sy < src_img.height then
                    buf[ry][rx] = src_img:getPixel(sx, sy)
                else
                    buf[ry][rx] = 0
                end
            end
        end

        local dst_cel = normalize_cel(spr, dst_layer, spr.frames[dst_idx], true)
        local dst_img = dst_cel.image
        for ry = 0, {height} - 1 do
            for rx = 0, {width} - 1 do
                local v = buf[ry][rx]
                if app.pixelColor.rgbaA(v) > 0 then
                    pset(dst_img, {dest_x} + rx, {dest_y} + ry, v)
                end
            end
        end
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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

    safe_layer = lua_escape(layer_name)
    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    {NORMALIZE_CEL}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index " .. idx .. " out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first") return end

    local target = find_layer(spr, {lua_layer_ref(layer_name)})
    if not target then print("ERROR:Layer '{safe_layer}' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).") return end

    app.transaction(function()
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        if not cel then print("ERROR:No cel at that layer/frame; draw pixels with draw_sprite_maps / draw_pixels_at (step 2) first") return end
        local img = cel.image
        for py = math.max(0, {y}), math.min(img.height - 1, {y} + {height} - 1) do
            for px = math.max(0, {x}), math.min(img.width - 1, {x} + {width} - 1) do
                img:putPixel(px, py, 0)
            end
        end
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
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
    r, g, b = rgb
    if tolerance < 0 or tolerance > 255:
        raise ToolError("Tolerance must be between 0 and 255")

    safe_layer = lua_escape(layer_name)
    script = f"""
    {FIND_LAYER}
    {LAYER_NAMES}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index " .. idx .. " out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first") return end

    local target = find_layer(spr, {lua_layer_ref(layer_name)})
    if not target then print("ERROR:Layer '{safe_layer}' not found. Existing layers: [" .. layer_names(spr) .. "]; call add_layer (step 2) first or check get_sprite_info (step 3).") return end

    local cel = target:cel(spr.frames[idx])
    if not cel then print("ERROR:No cel at that layer/frame; draw pixels with draw_sprite_maps / draw_pixels_at (step 2) first") return end

    local count = 0
    app.transaction(function()
        local img = cel.image
        for py = 0, img.height - 1 do
            for px = 0, img.width - 1 do
                local v = img:getPixel(px, py)
                if app.pixelColor.rgbaA(v) > 0 then
                    local dr = math.abs(app.pixelColor.rgbaR(v) - {r})
                    local dg = math.abs(app.pixelColor.rgbaG(v) - {g})
                    local db = math.abs(app.pixelColor.rgbaB(v) - {b})
                    if dr <= {tolerance} and dg <= {tolerance} and db <= {tolerance} then
                        img:putPixel(px, py, 0)
                        count = count + 1
                    end
                end
            end
        end
    end)

    save_project(spr)
    print("COUNT:" .. count)
    """

    execution = await execute_edit_script(script, filename)
    output = execution.stdout

    count = "?"
    for line in output.splitlines():
        if line.startswith("COUNT:"):
            count = line[len("COUNT:"):]
    return (
        edit_output(f"Erased {count} pixels of {color} on '{layer_name}' "
        f"frame {frame_index} in {filename}", filename, execution, frame_index)
    )
