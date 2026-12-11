from typing import Annotated

from pydantic import Field
from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.commands import lua_escape, parse_pixel_xy
from ..core.contracts import FrameIndex, HexColor, LayerRef, NonnegativeInt, Pixel, Point, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_script
from ..core.geometry import GeometryOperation, PathOperation, PolygonOperation, geometry_edit_lua
from ..core.lua import EDIT_TARGET, NORMALIZE_CEL, PSET, lua_layer_ref
from ..core.results import EditReceipt
from ..core.state import prepare_filename
from ..core.ui_panel import (
    CornerStyle, NineSliceFillMode, PanelPreset, render_bevel_panel_image, render_nine_slice_image,
    sample_nine_slice_template, stamp_rgba_patch,
)


async def draw_pixels_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, pixels: list[Pixel], create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw pixels on a specific layer/frame.

    Args:
        filename: Name of the Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name to target
        frame_index: Frame index starting at 1
        pixels: List of pixel data with x/y/color
        create_if_missing: Create the layer (top-level names only) and cel if they don't exist
    """
    filename = prepare_filename(filename)

    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"
    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local img = cel.image
        local cox = cel.position.x
        local coy = cel.position.y
    """
    for pixel in pixels:
        xy = parse_pixel_xy(pixel)
        if xy is None:
            raise ToolError(f"Invalid pixel coordinates: x={pixel.get('x')!r}, "
                f"y={pixel.get('y')!r} — must be integers")
        x, y = xy
        rgb = parse_hex_color(pixel.get("color", "#000000"))
        if rgb is None:
            raise ToolError(f"Invalid color value: {pixel.get('color')}")
        r, g, b, a = rgb
        script += f"""
        img:putPixel({x} - cox, {y} - coy, Color({r}, {g}, {b}, {a}))
        """

    script += """
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Pixels drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def draw_line_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, x1: int, y1: int, x2: int, y2: int, color: str='#000000', thickness: int=1, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a line on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        x1 (int): The x coordinate of the first point of the line.
        y1 (int): The y coordinate of the first point of the line.
        x2 (int): The x coordinate of the second point of the line.
        y2 (int): The y coordinate of the second point of the line.
        color (str, optional): The color to draw the line with. Defaults to "#000000".
        thickness (int, optional): The thickness of the line. Defaults to 1.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)

    rgb = parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    r, g, b, a = rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local function put_thick(img, x, y, color, size)
        local r = math.max(0, math.floor(size / 2))
        for oy = -r, r do
            for ox = -r, r do
                img:putPixel(x + ox, y + oy, color)
            end
        end
    end

    local function draw_line(img, x0, y0, x1, y1, color, size)
        local dx = math.abs(x1 - x0)
        local sx = x0 < x1 and 1 or -1
        local dy = -math.abs(y1 - y0)
        local sy = y0 < y1 and 1 or -1
        local err = dx + dy
        while true do
            if size > 1 then
                put_thick(img, x0, y0, color, size)
            else
                img:putPixel(x0, y0, color)
            end
            if x0 == x1 and y0 == y1 then break end
            local e2 = 2 * err
            if e2 >= dy then err = err + dy; x0 = x0 + sx end
            if e2 <= dx then err = err + dx; y0 = y0 + sy end
        end
    end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local img = cel.image
        local cox = cel.position.x
        local coy = cel.position.y
        local color = Color({r}, {g}, {b}, {a})
        draw_line(img, {x1} - cox, {y1} - coy, {x2} - cox, {y2} - coy, color, {thickness})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Line drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def draw_rectangle_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, color: str='#000000', fill: bool=False, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a rectangle on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        x (int): The x coordinate of the top-left corner of the rectangle.
        y (int): The y coordinate of the top-left corner of the rectangle.
        width (int): The width of the rectangle.
        height (int): The height of the rectangle.
        color (str, optional): The color to draw the rectangle with. Defaults to "#000000".
        fill (bool, optional): Whether to fill the rectangle. Defaults to False.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    rgb = parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    r, g, b, a = rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"
    x2 = x + width - 1
    y2 = y + height - 1

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local color = Color({r}, {g}, {b}, {a})
        local tool = {'"rectangle"' if not fill else '"filled_rectangle"'}
        app.useTool({{
            tool=tool,
            color=color,
            points={{Point({x}, {y}), Point({x2}, {y2})}}
        }})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Rectangle drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def draw_circle_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, center_x: int, center_y: int, radius: int, color: str='#000000', fill: bool=False, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a circle on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        center_x (int): The x coordinate of the center of the circle.
        center_y (int): The y coordinate of the center of the circle.
        radius (int): The radius of the circle.
        color (str, optional): The color to draw the circle with. Defaults to "#000000".
        fill (bool, optional): Whether to fill the circle. Defaults to False.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)

    rgb = parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    r, g, b, a = rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local color = Color({r}, {g}, {b}, {a})
        local tool = {'"ellipse"' if not fill else '"filled_ellipse"'}
        app.useTool({{
            tool=tool,
            color=color,
            points={{
                Point({center_x - radius}, {center_y - radius}),
                Point({center_x + radius}, {center_y + radius})
            }}
        }})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Circle drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def fill_area_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, color: str='#000000', create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Fill an area on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        x (int): The x coordinate of the point to start filling from.
        y (int): The y coordinate of the point to start filling from.
        color (str, optional): The color to fill the area with. Defaults to "#000000".
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)

    rgb = parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    r, g, b, a = rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local color = Color({r}, {g}, {b}, {a})
        app.useTool({{
            tool="paint_bucket",
            color=color,
            points={{Point({x}, {y})}}
        }})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Area filled on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)

async def draw_polygon(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, points: list[Point], color: str='#000000', fill: bool=False, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a polygon on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        points (List[Dict[str, int]]): The list of points to draw the polygon.
        color (str, optional): The color to draw the polygon with. Defaults to "#000000".
        fill (bool, optional): Whether to fill the polygon. Defaults to False.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)
    if len(points) < 3:
        raise ToolError("Polygon requires at least 3 points")
    operation = PolygonOperation(
        kind="polygon", layer_name=layer_name, points=points, color=color,
        fill=fill, create_if_missing=create_if_missing,
    )
    execution = await execute_edit_script(geometry_edit_lua(frame_index, [operation]), filename)
    return edit_output(f"Polygon drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)


async def draw_path(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, points: list[Point], color: str='#000000', thickness: int=1, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a path using a polyline on a specific layer/frame.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        points (List[Dict[str, int]]): The points to draw the path with.
        color (str, optional): The color to draw the path with. Defaults to "#000000".
        thickness (int, optional): The thickness of the path. Defaults to 1.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)
    if len(points) < 2:
        raise ToolError("Path requires at least 2 points")
    operation = PathOperation(
        kind="path", layer_name=layer_name, points=points, color=color,
        thickness=thickness, create_if_missing=create_if_missing,
    )
    execution = await execute_edit_script(geometry_edit_lua(frame_index, [operation]), filename)
    return edit_output(f"Path drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)


async def draw_geometry(
    *, filename: str = "", frame_index: FrameIndex,
    operations: Annotated[list[GeometryOperation], Field(min_length=1)],
) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw polygons and paths in order on one frame with one native commit.

    Args:
        filename: Native project (defaults to the active file).
        frame_index: Frame shared by the operations, starting at 1.
        operations: Ordered polygon and path operations. Set kind to polygon or path, then give a layer and canvas-global points. Later operations can draw over earlier ones.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_script(geometry_edit_lua(frame_index, operations), filename)
    return edit_output("Geometry operations applied in order", filename, execution, frame_index)


async def apply_gradient_rect(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, color_start: str, color_end: str, horizontal: bool=True, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Apply a linear gradient fill to a rectangle.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults to the session's active file).
        layer_name (str): The name of the layer to draw on.
        frame_index (int): The index of the frame to draw on.
        x (int): The x coordinate of the rectangle to draw on.
        y (int): The y coordinate of the rectangle to draw on.
        width (int): The width of the rectangle to draw on.
        height (int): The height of the rectangle to draw on.
        color_start (str): The start color of the gradient.
        color_end (str): The end color of the gradient.
        horizontal (bool, optional): Whether to draw the gradient horizontally. Defaults to True.
        create_if_missing (bool, optional): Create the layer (top-level names only; never group paths) and cel if they don't exist. Defaults to True.
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    start_rgb = parse_hex_color(color_start)
    if start_rgb is None:
        raise ToolError(f"Invalid color_start value: {color_start}")
    end_rgb = parse_hex_color(color_end)
    if end_rgb is None:
        raise ToolError(f"Invalid color_end value: {color_end}")

    sr, sg, sb, sa = start_rgb
    er, eg, eb, ea = end_rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"
    horiz_flag = "true" if horizontal else "false"

    script = f"""
    {NORMALIZE_CEL}
    {PSET}
    {EDIT_TARGET}
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        if not cel then print("ERROR:No cel on the selected layer/frame; draw on it (step 2) or set create_if_missing=true") return end
        local img = cel.image
        local w = {width}
        local h = {height}
        for iy = 0, h - 1 do
            for ix = 0, w - 1 do
                local t = 0
                if {horiz_flag} then
                    t = (w > 1) and (ix / (w - 1)) or 0
                else
                    t = (h > 1) and (iy / (h - 1)) or 0
                end
                local r = math.floor({sr} + ({er} - {sr}) * t + 0.5)
                local g = math.floor({sg} + ({eg} - {sg}) * t + 0.5)
                local b = math.floor({sb} + ({eb} - {sb}) * t + 0.5)
                local a = math.floor({sa} + ({ea} - {sa}) * t + 0.5)
                pset(img, {x} + ix, {y} + iy, Color(r, g, b, a))
            end
        end
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Gradient applied on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)


async def draw_ellipse_at(*, filename: str='', layer_name: LayerRef, frame_index: FrameIndex, center_x: int, center_y: int, radius_x: PositiveInt, radius_y: PositiveInt, color: str='#000000', fill: bool=False, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw an ellipse on a specific layer/frame.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer to draw on
        frame_index: Frame index starting at 1
        center_x: Ellipse center x
        center_y: Ellipse center y
        radius_x: Horizontal radius in pixels
        radius_y: Vertical radius in pixels
        color: Hex color code (default "#000000")
        fill: Fill the ellipse instead of outlining it
        create_if_missing: Create the layer (top-level names only) and cel if they don't exist
    """
    filename = prepare_filename(filename)
    if radius_x <= 0 or radius_y <= 0:
        raise ToolError("radius_x and radius_y must be > 0")

    rgb = parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    r, g, b, a = rgb
    safe_layer_name = lua_escape(layer_name)
    create_flag = "true" if create_if_missing else "false"

    script = f"""
    local spr = app.activeSprite
    if not spr then print("ERROR:No active sprite") return end

    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then print("ERROR:Frame index {frame_index} out of range (sprite has " .. #spr.frames .. " frame(s), 1-based); call add_frame (step 2) first.") return end

    {EDIT_TARGET}
    {NORMALIZE_CEL}
    local target = require_layer(spr, {lua_layer_ref(layer_name)} , {create_flag})

    app.transaction(function()
        app.activeLayer = target
        app.activeFrame = spr.frames[idx]
        require_cel(spr, target, idx, {create_flag})
        local cel = normalize_cel(spr, target, spr.frames[idx], false)
        local color = Color({r}, {g}, {b}, {a})
        local tool = {'"filled_ellipse"' if fill else '"ellipse"'}
        app.useTool({{
            tool=tool,
            color=color,
            points={{
                Point({center_x - radius_x}, {center_y - radius_y}),
                Point({center_x + radius_x}, {center_y + radius_y})
            }}
        }})
    end)

    save_project(spr)
    print("OK")
    """

    execution = await execute_edit_script(script, filename)
    return edit_output(f"Ellipse drawn on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)


async def draw_bevel_panel(
    *,
    filename: str = "",
    layer_name: LayerRef,
    frame_index: FrameIndex = 1,
    x: int = 0,
    y: int = 0,
    width: PositiveInt,
    height: PositiveInt,
    preset: PanelPreset = "custom",
    fill_color: HexColor | None = None,
    top_left_color: HexColor | None = None,
    bottom_right_color: HexColor | None = None,
    border_color: HexColor | None = None,
    bevel_width: NonnegativeInt | None = None,
    corner_style: CornerStyle | None = None,
    create_if_missing: bool = True,
) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Draw a pixel-art beveled UI panel or recessed slot.

    Supports domain-neutral pixel bevel panels and built-in Minecraft UI presets
    (`mc_slot`, `mc_panel`, `mc_button`). Any explicit color, bevel_width, or
    corner_style parameter overrides the selected preset.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        layer_name: Layer name or group path to draw on
        frame_index: Frame index starting at 1 (default 1)
        x: Top-left x of the panel in canvas pixels (default 0)
        y: Top-left y of the panel in canvas pixels (default 0)
        width: Total panel width including border and bevel
        height: Total panel height including border and bevel
        preset: Palette/bevel preset: 'custom', 'mc_slot', 'mc_panel', or 'mc_button'
        fill_color: Interior fill hex color (overrides preset)
        top_left_color: Top and left bevel edge hex color (overrides preset)
        bottom_right_color: Bottom and right bevel edge hex color (overrides preset)
        border_color: Optional 1px outer border hex color (pass #00000000 to suppress a preset border)
        bevel_width: Bevel edge thickness in pixels >= 0 (overrides preset)
        corner_style: Outer corner treatment: 'square' or 'cut_1px' (overrides preset)
        create_if_missing: Create a missing top-level layer and cel (default True)
    """
    filename = prepare_filename(filename)
    patch = render_bevel_panel_image(
        width,
        height,
        preset=preset,
        fill_color=fill_color,
        top_left_color=top_left_color,
        bottom_right_color=bottom_right_color,
        border_color=border_color,
        bevel_width=bevel_width,
        corner_style=corner_style,
    )
    execution = await stamp_rgba_patch(
        filename, layer_name, frame_index, x, y, patch, create_if_missing=create_if_missing,
    )
    return edit_output(
        f"Bevel panel ({preset}) drawn at ({x},{y}) {width}x{height} on '{layer_name}' frame {frame_index} in {filename}",
        filename,
        execution,
        frame_index,
    )


async def draw_nine_slice_panel(
    *,
    filename: str = "",
    layer_name: LayerRef,
    frame_index: FrameIndex = 1,
    x: int = 0,
    y: int = 0,
    width: PositiveInt,
    height: PositiveInt,
    slice_name: str,
    source_filename: str = "",
    source_frame: FrameIndex = 1,
    source_layer: LayerRef | None = None,
    fill_mode: NineSliceFillMode = "tile",
    create_if_missing: bool = True,
) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Render an arbitrary-size panel from a 9-slice template with slice.center set.

    Reads an existing named slice and its 9-patch center rectangle (created via
    create_slice + set_slice_center), preserves the four corners at 1:1 pixel scale,
    and tiles or stretches edges and center into the target rectangle.

    Args:
        filename: Target Aseprite file to draw on (optional; defaults to the session's active file)
        layer_name: Target layer name or group path
        frame_index: Target frame index starting at 1 (default 1)
        x: Target top-left x in canvas pixels (default 0)
        y: Target top-left y in canvas pixels (default 0)
        width: Target panel width (must be at least left + right fixed corner widths)
        height: Target panel height (must be at least top + bottom fixed corner heights)
        slice_name: Name of the template slice whose center rect defines the 9-patch regions
        source_filename: Optional template Aseprite file (defaults to target filename)
        source_frame: Source frame index in template project, starting at 1 (default 1)
        source_layer: Optional source image layer in template project (omit for visible composite)
        fill_mode: How edges and center expand: 'tile' (pixel-exact repeat, default) or 'stretch'
        create_if_missing: Create a missing top-level target layer and cel (default True)
    """
    target_file = prepare_filename(filename)
    template_file = prepare_filename(source_filename, anchor=False) if source_filename else target_file
    if not slice_name:
        raise ToolError("slice_name cannot be empty")
    source_img, center = await sample_nine_slice_template(template_file, slice_name, source_frame, source_layer)
    rendered = render_nine_slice_image(source_img, center, width, height, fill_mode=fill_mode)
    execution = await stamp_rgba_patch(
        target_file, layer_name, frame_index, x, y, rendered, create_if_missing=create_if_missing,
    )
    return edit_output(
        f"9-slice panel '{slice_name}' ({fill_mode}) drawn at ({x},{y}) {width}x{height} on '{layer_name}' frame {frame_index} in {target_file}",
        target_file,
        execution,
        frame_index,
    )
