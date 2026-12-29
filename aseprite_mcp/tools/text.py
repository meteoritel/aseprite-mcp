"""Text drawing.

Aseprite exposes no text API to Lua, so glyphs are rasterised here and the
result is blitted into the sprite as an image.
"""

from pathlib import Path
import tempfile
from typing import Literal

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError

from ..core import fonts as fontlib
from ..core.colors import parse_hex_color
from ..core.contracts import FrameIndex, HexColor, LayerRef, NextStep, NonnegativeInt, PositiveInt, ToolOutput
from ..core.editing import execute_edit_operation
from ..core.results import FontDescription, TextMetrics, TextReceipt
from ..core.state import prepare_filename
from ..core.workflow import edit_project_steps, next_step, safe_next


def _list_fonts_next() -> list[NextStep]:
    return [next_step("measure_text", when="choose the text and font to measure", args={}, missing=("text", "font"))]


def _measure_text_next(
    *, text: str, font: str, size: int, letter_spacing: int, bold: int, antialias: bool,
) -> list[NextStep]:
    return [next_step(
        "draw_text",
        when="choose a project, layer, frame and position for the measured text",
        args={
            "text": text, "font": font, "size": size,
            "letter_spacing": letter_spacing, "bold": bold, "antialias": antialias,
        },
        missing=("filename", "layer_name", "frame_index", "x", "y"),
    )]

TextAnchor = Literal[
    "topleft", "top", "topright",
    "left", "center", "right",
    "bottomleft", "bottom", "bottomright",
    "baselineleft", "baseline", "baselineright",
]


def _text_origin(anchor: TextAnchor, x: int, y: int, metrics: dict) -> tuple[int, int]:
    """Map an anchor point to the pen origin the glyph run should start from.

    Ink coordinates run from the pen origin on x and from the baseline on y, so
    the baseline* anchors need no vertical correction at all while the box
    anchors are offset by the ink extents.
    """
    width, height = metrics["width"], metrics["height"]

    if anchor.endswith("right"):
        x -= width
    elif anchor in ("top", "center", "bottom", "baseline"):
        x -= width // 2
    origin_x = x - metrics["left"]

    if anchor.startswith("baseline"):
        return origin_x, y
    if anchor.startswith("bottom"):
        y -= height
    elif anchor in ("left", "center", "right"):
        y -= height // 2
    return origin_x, y - metrics["top"]


async def list_text_fonts() -> ToolOutput[list[FontDescription]]:
    """List fonts that draw_text can use.

    Covers bitmap sprite-sheet fonts and .ttf/.otf files installed under
    ~/.aseprite-mcp/fonts, plus TrueType fonts found in the system font
    directories. Bitmap fonts are the right choice for pixel art: their
    glyphs are already pixels and `size` scales them by whole numbers.
    """
    try:
        found = fontlib.available_fonts()
    except Exception as exc:                                # pragma: no cover
        raise ToolError(f"ERROR: {exc}")
    return ToolOutput(summary='List text fonts completed', data=found, next=safe_next(_list_fonts_next))


async def measure_text(
    text: str,
    font: str,
    size: PositiveInt = 1,
    letter_spacing: int = 0,
    bold: NonnegativeInt = 0,
    antialias: bool = False,
) -> ToolOutput[TextMetrics]:
    """Measure text without drawing it.

    Use this to size a panel or centre a label in one shot instead of
    guessing and re-rendering.

    Args:
        text: The string to measure
        font: Font name from list_text_fonts, or a path to a .ttf/.otf or
            bitmap font directory
        size: Pixel size for TrueType fonts; integer scale factor for bitmap
            fonts (default 1)
        letter_spacing: Extra pixels between glyphs (default 0)
        bold: Faux-bold passes; each grows strokes by 1px (default 0)
        antialias: Keep greyscale edges instead of hard pixels (default False)

    Returns:
        width, height, advance_width, and the ink extents above/below the
        baseline.
    """
    try:
        f = fontlib.load_font(font)
        _, m = fontlib.shape(text, f, size, letter_spacing, bold, antialias)
    except Exception as exc:
        raise ToolError(f"ERROR: {exc}")
    return ToolOutput(
        summary='Measure text completed',
        data={
            'width': m['width'], 'height': m['height'], 'advance_width': m['advance_width'],
            'above_baseline': -m['top'], 'below_baseline': m['bottom'] + 1, 'left_bearing': m['left'],
        },
        next=safe_next(
            _measure_text_next,
            text=text, font=font, size=size, letter_spacing=letter_spacing, bold=bold, antialias=antialias,
        ),
    )


async def draw_text(
    filename: str = "", *, text: str, x: int, y: int, font: str, size: PositiveInt = 1,
    color: HexColor = "#FFFFFF", layer_name: LayerRef, frame_index: FrameIndex, anchor: TextAnchor = "topleft",
    letter_spacing: int = 0, bold: NonnegativeInt = 0, outline_color: HexColor | Literal[""] | None = None,
    outline_width: PositiveInt = 1, outline_diagonal: bool = True, shadow_color: HexColor | Literal[""] | None = None,
    shadow_dx: int = 1, shadow_dy: int = 1, antialias: bool = False, create_if_missing: bool = True,
) -> ToolOutput[TextReceipt]:
    """Draw text onto a sprite.

    Glyphs are rasterised outside Aseprite and composited in, because the
    Lua API has no text drawing of its own. Normal alpha composition preserves
    existing pixels in transparent glyph holes. stamp_bounds describes the
    unclipped sprite-global stamp, including outline and shadow; the canvas clips it.

    Args:
        filename: Aseprite file to modify (optional; defaults to the session's active file)
        text: String to draw
        x: X coordinate of the anchor point
        y: Y coordinate of the anchor point
        font: Font name from list_text_fonts, or a path to a .ttf/.otf or a
            bitmap font directory
        size: Pixel size for TrueType fonts; integer scale factor for bitmap
            fonts (default 1)
        color: Text colour, #RRGGBB or #RRGGBBAA (default white)
        layer_name: Explicit layer name or group path
        frame_index: Explicit frame index starting at 1
        anchor: Which point of the text (x, y) refers to - one of topleft,
            top, topright, left, center, right, bottomleft, bottom,
            bottomright, baselineleft, baseline, baselineright
            (default topleft)
        letter_spacing: Extra pixels between glyphs (default 0)
        bold: Faux-bold passes; each grows strokes by 1px (default 0)
        outline_color: If set, draw a 1px outline in this colour
        outline_width: Outline thickness in pixels (default 1)
        outline_diagonal: Include diagonal neighbours in the outline, giving a
            rounded corner; False gives a boxier 4-way outline (default True)
        shadow_color: If set, draw a drop shadow in this colour
        shadow_dx: Shadow X offset (default 1)
        shadow_dy: Shadow Y offset (default 1)
        antialias: Keep greyscale edges instead of hard pixels (default False)
        create_if_missing: Create the layer/cel if absent (default True)
    """
    filename = prepare_filename(filename)

    fill = parse_hex_color(color)
    if fill is None:
        raise ToolError(f"Invalid color value: {color}")
    outline_rgba = None
    if outline_color:
        outline_rgba = parse_hex_color(outline_color)
        if outline_rgba is None:
            raise ToolError(f"Invalid outline_color value: {outline_color}")
    shadow_rgba = None
    if shadow_color:
        shadow_rgba = parse_hex_color(shadow_color)
        if shadow_rgba is None:
            raise ToolError(f"Invalid shadow_color value: {shadow_color}")

    try:
        f = fontlib.load_font(font)
        ink, metrics = fontlib.shape(text, f, size, letter_spacing, bold, antialias)
    except Exception as exc:
        raise ToolError(f"ERROR: {exc}")
    if not ink:
        return ToolOutput(
            summary="Nothing to draw (text has no visible glyphs)",
            data=TextReceipt(filename=filename, frame=frame_index),
            next=safe_next(edit_project_steps, filename, frame_index),
        )

    # Build the layers of the stamp, back to front.
    outline = set()
    if outline_rgba:
        outline = set(ink)
        for _ in range(outline_width):
            grown = set(outline)
            for px, py in outline:
                grown.update({(px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)})
                if outline_diagonal:
                    grown.update({(px - 1, py - 1), (px + 1, py - 1),
                                  (px - 1, py + 1), (px + 1, py + 1)})
            outline = grown
        outline -= ink
    shadow = {(px + shadow_dx, py + shadow_dy) for px, py in ink} if shadow_rgba else set()
    shadow -= ink | outline

    everything = ink | outline | shadow
    min_x = min(p[0] for p in everything)
    min_y = min(p[1] for p in everything)
    max_x = max(p[0] for p in everything)
    max_y = max(p[1] for p in everything)
    w, h = max_x - min_x + 1, max_y - min_y + 1

    # The anchor is resolved against the glyph box alone, so adding an outline
    # or a shadow never shifts where the letters themselves land.
    origin_x, origin_y = _text_origin(anchor, x, y, metrics)

    stamp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = stamp.load()
    for group, rgba in ((shadow, shadow_rgba), (outline, outline_rgba), (ink, fill)):
        if not rgba:
            continue
        for gx, gy in group:
            px[gx - min_x, gy - min_y] = rgba

    blit_x = origin_x + min_x
    blit_y = origin_y + min_y
    with tempfile.TemporaryDirectory(prefix="aseprite-text-") as directory:
        stamp_file = Path(directory) / "text.png"
        stamp.save(stamp_file)
        execution = await execute_edit_operation(
            "stamp_text",
            {"layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
             "image": str(stamp_file), "x": blit_x, "y": blit_y},
            filename,
        )

    return ToolOutput(
        summary=f"Drew '{text}' with normal alpha composition",
        data=TextReceipt(
            filename=filename, layer_paths=execution.layer_paths, frame=frame_index,
            stamp_bounds={"x": blit_x, "y": blit_y, "width": w, "height": h},
        ),
        next=safe_next(edit_project_steps, filename, frame_index),
    )
