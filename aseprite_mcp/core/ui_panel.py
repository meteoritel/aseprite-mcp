"""Pure-Pillow pixel UI bevel panels, 9-slice rendering, and atomic cel stamping."""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
from typing import Any, Literal

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError

from .colors import parse_hex_color
from .contracts import FrameIndex, LayerRef, Region
from .editing import EditExecution, execute_edit_operation
from .file_publication import FileCondition
from .operations import run_operation

type PanelPreset = Literal["custom", "mc_slot", "mc_panel", "mc_button"]
type CornerStyle = Literal["square", "cut_1px"]
type NineSliceFillMode = Literal["tile", "stretch"]

UI_PANEL_PRESETS: dict[str, dict[str, Any]] = {
    "mc_slot": {
        "fill_color": "#8B8B8B",
        "top_left_color": "#373737",
        "bottom_right_color": "#FFFFFF",
        "border_color": None,
        "bevel_width": 1,
        "corner_style": "square",
    },
    "mc_panel": {
        "fill_color": "#C6C6C6",
        "top_left_color": "#FFFFFF",
        "bottom_right_color": "#555555",
        "border_color": "#000000",
        "bevel_width": 2,
        "corner_style": "cut_1px",
    },
    "mc_button": {
        "fill_color": "#6E6E6E",
        "top_left_color": "#AAAAAA",
        "bottom_right_color": "#484848",
        "border_color": "#000000",
        "bevel_width": 1,
        "corner_style": "square",
    },
    "custom": {
        "fill_color": "#8B8B8B",
        "top_left_color": "#C6C6C6",
        "bottom_right_color": "#4A4A4A",
        "border_color": None,
        "bevel_width": 1,
        "corner_style": "square",
    },
}


def _require_rgba(value: str, label: str) -> tuple[int, int, int, int]:
    parsed = parse_hex_color(value)
    if parsed is None:
        raise ToolError(f"Invalid {label}: {value!r}")
    return parsed


def render_bevel_panel_image(
    width: int,
    height: int,
    *,
    preset: PanelPreset = "custom",
    fill_color: str | None = None,
    top_left_color: str | None = None,
    bottom_right_color: str | None = None,
    border_color: str | None = None,
    bevel_width: int | None = None,
    corner_style: CornerStyle | None = None,
) -> Image.Image:
    """Render a crisp pixel-art beveled panel or recessed slot into an RGBA image."""
    defaults = UI_PANEL_PRESETS.get(preset)
    if defaults is None:
        raise ToolError(f"Unknown panel preset {preset!r}; expected one of: {', '.join(UI_PANEL_PRESETS)}")

    fill_rgba = _require_rgba(fill_color if fill_color is not None else defaults["fill_color"], "fill_color")
    tl_rgba = _require_rgba(top_left_color if top_left_color is not None else defaults["top_left_color"], "top_left_color")
    br_rgba = _require_rgba(bottom_right_color if bottom_right_color is not None else defaults["bottom_right_color"], "bottom_right_color")
    raw_border = border_color if border_color is not None else defaults["border_color"]
    border_rgba = _require_rgba(raw_border, "border_color") if raw_border is not None else None
    has_border = border_rgba is not None and border_rgba[3] > 0

    resolved_bevel = defaults["bevel_width"] if bevel_width is None else bevel_width
    if resolved_bevel < 0:
        raise ToolError("bevel_width must be >= 0")
    resolved_corners = defaults["corner_style"] if corner_style is None else corner_style
    if resolved_corners not in ("square", "cut_1px"):
        raise ToolError("corner_style must be 'square' or 'cut_1px'")

    border_px = 1 if has_border else 0
    min_span = 2 * (border_px + resolved_bevel)
    if resolved_corners == "cut_1px":
        min_span = max(4, min_span)
    if width < max(1, min_span) or height < max(1, min_span):
        raise ToolError(
            f"Panel size {width}x{height} is too small for border={border_px}, "
            f"bevel_width={resolved_bevel}, corner_style={resolved_corners!r} (minimum {max(1, min_span)}x{max(1, min_span)})"
        )

    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pixels = image.load()

    bx0, by0 = border_px, border_px
    bx1, by1 = width - 1 - border_px, height - 1 - border_px
    for py in range(by0, by1 + 1):
        for px in range(bx0, bx1 + 1):
            pixels[px, py] = fill_rgba

    for depth in range(resolved_bevel):
        x0, y0 = bx0 + depth, by0 + depth
        x1, y1 = bx1 - depth, by1 - depth
        for px in range(x0, x1):
            pixels[px, y0] = tl_rgba
        for py in range(y0, y1):
            pixels[x0, py] = tl_rgba
        for px in range(x0 + 1, x1 + 1):
            pixels[px, y1] = br_rgba
        for py in range(y0 + 1, y1 + 1):
            pixels[x1, py] = br_rgba

    if resolved_corners == "square":
        if has_border and border_rgba is not None:
            for px in range(width):
                pixels[px, 0] = border_rgba
                pixels[px, height - 1] = border_rgba
            for py in range(height):
                pixels[0, py] = border_rgba
                pixels[width - 1, py] = border_rgba
    else:
        for cx, cy in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
            pixels[cx, cy] = (0, 0, 0, 0)
        if has_border and border_rgba is not None:
            for px in range(1, width - 1):
                pixels[px, 0] = border_rgba
                pixels[px, height - 1] = border_rgba
            for py in range(1, height - 1):
                pixels[0, py] = border_rgba
                pixels[width - 1, py] = border_rgba
            for cx, cy in ((1, 1), (width - 2, 1), (1, height - 2), (width - 2, height - 2)):
                pixels[cx, cy] = border_rgba

    return image


def _map_axis_indices(dst_span: int, src_span: int, fill_mode: NineSliceFillMode) -> list[int]:
    if dst_span <= 0:
        return []
    if fill_mode == "tile":
        return [idx % src_span for idx in range(dst_span)]
    return [min(src_span - 1, math.floor(idx * src_span / dst_span)) for idx in range(dst_span)]


def render_nine_slice_image(
    source: Image.Image,
    center: tuple[int, int, int, int],
    width: int,
    height: int,
    fill_mode: NineSliceFillMode = "tile",
) -> Image.Image:
    """Render a target-sized RGBA image from a 9-slice template and slice-local center rect."""
    if fill_mode not in ("tile", "stretch"):
        raise ToolError("fill_mode must be 'tile' or 'stretch'")
    sw, sh = source.size
    cx, cy, cw, ch = center
    if cx < 0 or cy < 0 or cw < 1 or ch < 1 or cx + cw > sw or cy + ch > sh:
        raise ToolError(f"Invalid 9-slice center {center} for {sw}x{sh} slice")

    left_w, right_w = cx, sw - (cx + cw)
    top_h, bottom_h = cy, sh - (cy + ch)
    if width < left_w + right_w or height < top_h + bottom_h:
        raise ToolError(
            f"Target size {width}x{height} is smaller than 9-slice fixed border margins "
            f"{left_w + right_w}x{top_h + bottom_h}"
        )

    mid_w = width - left_w - right_w
    mid_h = height - top_h - bottom_h
    x_map = (
        list(range(left_w))
        + [cx + offset for offset in _map_axis_indices(mid_w, cw, fill_mode)]
        + [cx + cw + offset for offset in range(right_w)]
    )
    y_map = (
        list(range(top_h))
        + [cy + offset for offset in _map_axis_indices(mid_h, ch, fill_mode)]
        + [cy + ch + offset for offset in range(bottom_h)]
    )

    src_rgba = source.convert("RGBA")
    src_px = src_rgba.load()
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    dst_px = out.load()
    for dy, sy in enumerate(y_map):
        for dx, sx in enumerate(x_map):
            dst_px[dx, dy] = src_px[sx, sy]
    return out


async def sample_nine_slice_template(
    source_filename: str,
    slice_name: str,
    source_frame: FrameIndex,
    source_layer: LayerRef | None,
) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Extract a native slice image and its 9-patch center rect from Aseprite."""
    with tempfile.TemporaryDirectory(prefix="aseprite-9slice-read-") as staging_dir:
        image_path = Path(staging_dir) / "slice.png"
        center = await run_operation(
            "sample_nine_slice",
            {"slice_name": slice_name, "source_frame": source_frame, "source_layer": source_layer,
             "path": str(image_path)},
            Region, filename=source_filename,
        )
        try:
            with Image.open(image_path, formats=["PNG"]) as loaded:
                return loaded.convert("RGBA"), (center.x, center.y, center.width, center.height)
        except OSError as exc:
            raise ToolError(f"Aseprite did not save a readable 9-slice PNG: {exc}") from exc


async def stamp_rgba_patch(
    filename: str,
    layer_name: LayerRef,
    frame_index: FrameIndex,
    x: int,
    y: int,
    image: Image.Image,
    *,
    create_if_missing: bool = True,
    destination: FileCondition | None = None,
    inputs: tuple[FileCondition, ...] = (),
) -> EditExecution:
    """Atomically draw a rendered RGBA patch onto a target layer and frame."""
    with tempfile.TemporaryDirectory(prefix="aseprite-ui-patch-") as staging_dir:
        patch_path = Path(staging_dir) / "patch.png"
        image.save(patch_path)
        return await execute_edit_operation(
            "stamp_ui_patch",
            {"layer_name": layer_name, "frame_index": frame_index, "create_if_missing": create_if_missing,
             "image": str(patch_path), "x": x, "y": y},
            filename, destination=destination, inputs=inputs,
        )
