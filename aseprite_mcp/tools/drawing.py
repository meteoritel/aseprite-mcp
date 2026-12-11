from typing import Annotated

from pydantic import Field
from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.commands import parse_pixel_xy
from ..core.contracts import FrameIndex, HexColor, LayerRef, NonnegativeInt, Pixel, Point, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation
from ..core.geometry import GeometryOperation, PathOperation, PolygonOperation, apply_geometry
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

    if isinstance(layer_name, list) and (not layer_name or any(not isinstance(segment, str) or not segment for segment in layer_name)):
        raise ToolError("A layer path needs nonempty name segments")

    prepared_pixels = []
    for pixel in pixels:
        xy = parse_pixel_xy(pixel)
        if xy is None:
            raise ToolError(f"Invalid pixel coordinates: x={pixel.get('x')!r}, "
                f"y={pixel.get('y')!r} — must be integers")
        x, y = xy
        rgba = parse_hex_color(pixel.get("color", "#000000"))
        if rgba is None:
            raise ToolError(f"Invalid color value: {pixel.get('color')}")
        prepared_pixels.append({"x": x, "y": y, "rgba": rgba})

    execution = await execute_edit_operation(
        "draw_pixels_at",
        {"layer_name": layer_name, "frame_index": frame_index,
         "create_if_missing": create_if_missing, "pixels": prepared_pixels},
        filename,
    )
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
    execution = await execute_edit_operation(
        "draw_line_at",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "rgba": rgb,
            "x1": x1, "y1": y1, "x2": x2, "y2": y2, "thickness": thickness,
        },
        filename,
    )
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
    execution = await execute_edit_operation(
        "draw_rectangle_at",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "rgba": rgb,
            "x": x, "y": y, "width": width, "height": height, "fill": fill,
        },
        filename,
    )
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
    execution = await execute_edit_operation(
        "draw_ellipse_at",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "rgba": rgb,
            "center_x": center_x, "center_y": center_y,
            "radius_x": radius, "radius_y": radius, "fill": fill,
        },
        filename,
    )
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
    execution = await execute_edit_operation(
        "fill_area_at",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "rgba": rgb,
            "x": x, "y": y,
        },
        filename,
    )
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
    execution = await apply_geometry(filename, frame_index, [operation])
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
    execution = await apply_geometry(filename, frame_index, [operation])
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
    execution = await apply_geometry(filename, frame_index, operations)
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

    execution = await execute_edit_operation(
        "apply_gradient_rect",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "x": x, "y": y, "width": width, "height": height, "horizontal": horizontal,
            "color_start": start_rgb, "color_end": end_rgb,
        },
        filename,
    )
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
    execution = await execute_edit_operation(
        "draw_ellipse_at",
        {
            "layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
            "rgba": rgb,
            "center_x": center_x, "center_y": center_y,
            "radius_x": radius_x, "radius_y": radius_y, "fill": fill,
        },
        filename,
    )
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
