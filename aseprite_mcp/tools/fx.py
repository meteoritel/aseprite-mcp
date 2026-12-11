from mcp.server.mcpserver.exceptions import ToolError

from ..core.colors import parse_hex_color
from ..core.contracts import Byte, FrameIndex, HexColor, LayerRef, PositiveInt, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.results import EditReceipt
from ..core.state import prepare_filename

def _parse_hex_color(value: str) -> tuple[int, int, int] | None:
    """RGB-only parse (alpha dropped); unified via core.colors.parse_hex_color."""
    rgba = parse_hex_color(value)
    return rgba[:3] if rgba else None


async def outline_cel(
    filename: str = "", *, layer_name: LayerRef, frame_index: FrameIndex,
    color: str = "#000000", include_diagonals: bool = False, inner_notch_color: HexColor | None = None,
) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Add a 1px outline around all opaque pixels of a cel.

    Transparent pixels adjacent to opaque pixels are filled with the
    outline color. Great for making sprites read clearly against any
    background.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to outline
        frame_index: Frame index starting at 1
        color: Outline hex color (default black)
        include_diagonals: Also outline diagonal neighbors for a thicker,
            rounded outline (default False)
        inner_notch_color: Optional RGBA color for a transparent pixel with exactly three occupied cardinal neighbors before outlining.
    """
    filename = prepare_filename(filename)

    rgb = _parse_hex_color(color)
    if rgb is None:
        raise ToolError(f"Invalid color value: {color}")
    notch = None
    if inner_notch_color is not None:
        notch = parse_hex_color(inner_notch_color)
        if notch is None:
            raise ToolError(f"Invalid inner_notch_color: {inner_notch_color}")

    execution = await execute_edit_operation(
        "outline_cel",
        {"layer_name": layer_name, "frame_index": frame_index,
         "rgb": rgb, "include_diagonals": include_diagonals, "notch": notch},
        filename,
    )
    return edit_output(f"Outline added to '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)


async def drop_shadow(
    *, filename: str = "", layer_name: LayerRef, frame_index: FrameIndex, shadow_layer: LayerRef,
    dx: int, dy: int, color: HexColor = "#00000080", clip_to_layer: LayerRef | None = None,
) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Generate an offset RGBA shadow on a separate image layer.

    Args:
        filename: RGB native project (defaults to the active file).
        layer_name: Source image layer whose cel supplies the alpha mask.
        frame_index: Source and destination frame, starting at 1.
        shadow_layer: Existing image layer path or a new plain layer name. A new layer is placed just below the source in the same group.
        dx: Horizontal offset in canvas pixels.
        dy: Vertical offset in canvas pixels.
        color: Shadow tint and maximum opacity, as a hex color.
        clip_to_layer: Optional image layer. Its cel alpha multiplies the offset source alpha; a missing mask cel produces an empty shadow.
    """
    filename = prepare_filename(filename)
    tint = parse_hex_color(color)
    if tint is None:
        raise ToolError(f"Invalid shadow color: {color}")
    execution = await execute_edit_operation(
        "drop_shadow",
        {"layer_name": layer_name, "frame_index": frame_index,
         "shadow_layer": shadow_layer, "dx": dx, "dy": dy, "tint": tint, "clip_to_layer": clip_to_layer},
        filename,
    )
    return edit_output("Drop shadow generated", filename, execution, frame_index)


async def replace_color(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, from_color: str, to_color: str, tolerance: Byte=0) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Replace one color with another in a cel, preserving alpha.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to operate on
        frame_index: Frame index starting at 1
        from_color: Hex color to replace, e.g. "#FF0000"
        to_color: Replacement hex color
        tolerance: Per-channel tolerance 0-255 (default 0 = exact match)
    """
    filename = prepare_filename(filename)

    src = _parse_hex_color(from_color)
    dst = _parse_hex_color(to_color)
    if src is None or dst is None:
        raise ToolError("Colors must use #RRGGBB values")
    if tolerance < 0 or tolerance > 255:
        raise ToolError("Tolerance must be between 0 and 255")
    execution, count = await execute_edit_with_data(
        "replace_color",
        {"layer_name": layer_name, "frame_index": frame_index,
         "source": src, "destination": dst, "tolerance": tolerance},
        int, filename=filename,
    )
    return (
        edit_output(f"Replaced {count} pixels {from_color} -> {to_color} on '{layer_name}' "
        f"frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def adjust_hsl(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, hue_shift: float=0, saturation_shift: float=0, lightness_shift: float=0) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Shift hue, saturation, and lightness of all opaque pixels in a cel.

    Useful for creating palette-swapped variants and shading: e.g. darken
    a duplicated layer for shadows or hue-shift toward blue for night
    scenes.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to adjust
        frame_index: Frame index starting at 1
        hue_shift: Degrees to rotate hue, -360 to 360
        saturation_shift: Saturation delta, -100 to 100
        lightness_shift: Lightness delta, -100 to 100
    """
    filename = prepare_filename(filename)
    if not (-360 <= hue_shift <= 360):
        raise ToolError("hue_shift must be between -360 and 360")
    if not (-100 <= saturation_shift <= 100):
        raise ToolError("saturation_shift must be between -100 and 100")
    if not (-100 <= lightness_shift <= 100):
        raise ToolError("lightness_shift must be between -100 and 100")

    execution = await execute_edit_operation(
        "adjust_hsl",
        {"layer_name": layer_name, "frame_index": frame_index,
         "hue_shift": hue_shift, "saturation_shift": saturation_shift, "lightness_shift": lightness_shift},
        filename,
    )
    return (
        edit_output(f"Adjusted HSL (h{hue_shift:+g}, s{saturation_shift:+g}, l{lightness_shift:+g}) "
        f"on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def apply_dither_gradient(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, color_start: str, color_end: str, horizontal: bool=False, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Fill a rectangle with a two-color gradient using Bayer 4x4 ordered dithering.

    This is the classic pixel-art way to blend two colors without
    introducing new intermediate colors. The gradient runs from
    color_start (top/left) to color_end (bottom/right).

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to draw on
        frame_index: Frame index starting at 1
        x: Left edge of the rectangle
        y: Top edge of the rectangle
        width: Rectangle width
        height: Rectangle height
        color_start: Hex color at the start of the gradient
        color_end: Hex color at the end of the gradient
        horizontal: Run the gradient left-to-right instead of top-to-bottom
        create_if_missing: Create the layer (top-level names only; never group
            paths) and cel if they don't exist
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")

    start = _parse_hex_color(color_start)
    end = _parse_hex_color(color_end)
    if start is None or end is None:
        raise ToolError("Colors must use #RRGGBB values")
    execution = await execute_edit_operation(
        "apply_dither_gradient",
        {"layer_name": layer_name, "frame_index": frame_index,
         "x": x, "y": y, "width": width, "height": height, "horizontal": horizontal,
         "start": start, "finish": end, "create_if_missing": create_if_missing},
        filename,
    )
    direction = "horizontal" if horizontal else "vertical"
    return (
        edit_output(f"Dithered {direction} gradient {color_start} -> {color_end} applied at "
        f"({x},{y}) {width}x{height} on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def apply_dither_pattern(filename: str='', *, layer_name: LayerRef, frame_index: FrameIndex, x: int, y: int, width: PositiveInt, height: PositiveInt, color_a: str, color_b: str, density: float=0.5, create_if_missing: bool=True) -> ToolOutput[EditReceipt]:
    """[Step 2: Draw — requires Step 1 project] Fill a rectangle with a uniform Bayer-dithered mix of two colors.

    density controls the ratio: 0.0 = all color_a, 0.5 = checkerboard,
    1.0 = all color_b. Useful for textures (stone, grass) and flat
    mid-tones between two palette colors.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Layer to draw on
        frame_index: Frame index starting at 1
        x: Left edge of the rectangle
        y: Top edge of the rectangle
        width: Rectangle width
        height: Rectangle height
        color_a: Base hex color
        color_b: Mixed-in hex color
        density: Fraction of color_b, 0.0-1.0 (default 0.5)
        create_if_missing: Create the layer (top-level names only; never group
            paths) and cel if they don't exist
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    if not (0 <= density <= 1):
        raise ToolError("density must be between 0.0 and 1.0")

    a = _parse_hex_color(color_a)
    b = _parse_hex_color(color_b)
    if a is None or b is None:
        raise ToolError("Colors must use #RRGGBB values")
    execution = await execute_edit_operation(
        "apply_dither_pattern",
        {"layer_name": layer_name, "frame_index": frame_index,
         "x": x, "y": y, "width": width, "height": height, "density": density,
         "first": a, "second": b, "create_if_missing": create_if_missing},
        filename,
    )
    return (
        edit_output(f"Dither pattern ({color_a}/{color_b}, density {density}) applied at "
        f"({x},{y}) {width}x{height} on '{layer_name}' frame {frame_index} in {filename}", filename, execution, frame_index)
    )


async def draw_dither_detail(
    filename: str='',
    *,
    layer_name: LayerRef,
    frame_index: FrameIndex,
    x: int,
    y: int,
    width: PositiveInt,
    height: PositiveInt,
    color: str,
    density: float=0.5,
) -> ToolOutput[EditReceipt]:
    """[Step 2: Edit — requires Step 1 project] Overlay a Bayer-dithered accent on opaque pixels in an existing cel.

    The pattern follows sprite coordinates. Unselected pixels and
    transparency stay unchanged, and selected pixels keep their alpha.

    Args:
        filename: Aseprite file to modify (optional; defaults to the active file)
        layer_name: Existing image layer to edit
        frame_index: Frame index starting at 1
        x: Left edge of the detail region
        y: Top edge of the detail region
        width: Region width
        height: Region height
        color: Accent color as #RGB or #RRGGBB; existing alpha is retained
        density: Fraction of opaque pixels to recolor, from 0.0 to 1.0
    """
    filename = prepare_filename(filename)
    if width <= 0 or height <= 0:
        raise ToolError("Width and height must be > 0")
    if not (0 <= density <= 1):
        raise ToolError("density must be between 0.0 and 1.0")

    color_digits = color.strip().removeprefix("#")
    if len(color_digits) not in (3, 6):
        raise ToolError("Color must contain 3 or 6 RGB hex digits")

    rgb = _parse_hex_color(color)
    if rgb is None:
        raise ToolError("Color must be a valid RGB hex value")
    execution = await execute_edit_operation(
        "draw_dither_detail",
        {"layer_name": layer_name, "frame_index": frame_index,
         "x": x, "y": y, "width": width, "height": height, "density": density, "rgb": rgb},
        filename,
    )
    return edit_output(
        f"Dither detail {color} at ({x},{y}) {width}x{height}, density {density} "
        f"on '{layer_name}' frame {frame_index} in {filename}",
        filename, execution, frame_index,
    )
