"""Preview compositing, pixel coordinate grids, and contact sheets."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Annotated, Any, Literal
from PIL import Image, ImageDraw, ImageFont
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StrictInt, ValidationError, WrapValidator

from .colors import encode_srgb_channel, parse_hex_color, relative_luminance
from .contracts import Region
from .fonts import FontError, TrueTypeFont, load_font

DEFAULT_PREVIEW_SCALE = 8
AUTO_PREVIEW_MAX_EDGE = 1152
AUTO_PREVIEW_MAX_PIXELS = 1_048_576
_PREVIEW_PADDING = 8
_PREVIEW_HEADER = 13
MAX_SHEET_SCALE = 16


def _validate_preview_scale(value, handler):
    try:
        return handler(value)
    except ValidationError as exc:
        raise ValueError(
            f'Use an integer from 1 to {DEFAULT_PREVIEW_SCALE} or "auto", e.g. '
            f'"preview_scale": {DEFAULT_PREVIEW_SCALE} or "preview_scale": "auto".'
        ) from exc


type PreviewScale = Annotated[
    Annotated[StrictInt, Field(ge=1, le=DEFAULT_PREVIEW_SCALE)] | Literal["auto"],
    WrapValidator(_validate_preview_scale),
]
type SheetScale = Annotated[StrictInt, Field(ge=1, le=MAX_SHEET_SCALE)] | Literal["auto"]
type SheetOverflowPolicy = Literal["wrap", "fit_scale"]
type LayoutAdjustmentReason = Literal["max_edge", "max_pixels"]
type ThumbnailSize = Annotated[StrictInt, Field(ge=1)] | Literal["native"]
type DiagnosticView = Literal["silhouette", "grayscale"]
type PreviewView = Literal["color", "silhouette", "grayscale", "tile"]
_TILE_REPEATS = 3

BACKGROUND_PRESETS: dict[str, tuple[int, int, int, int]] = {
    "mc_hud": (0x30, 0x30, 0x34, 255),
    "mc_slot": (0x8B, 0x8B, 0x8B, 255),
    "mc_dark": (0x0E, 0x16, 0x1C, 255),
    "dark": (0x18, 0x18, 0x1B, 255),
    "light": (0xF0, 0xF0, 0xF0, 255),
    "white": (0xFF, 0xFF, 0xFF, 255),
    "black": (0x00, 0x00, 0x00, 255),
}

_CHROME_BG = (24, 26, 30, 255)
_CHROME_HEADER = (34, 37, 43, 255)
_CHROME_BORDER = (62, 67, 76, 255)
_CHROME_TEXT = (224, 228, 234, 255)
_CHROME_MUTED = (168, 174, 184, 255)

# Compact 3x5 bitmap glyphs for dependency-free crisp labels and pixel rulers.
_GLYPHS_3X5: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "A": ("010", "101", "111", "101", "101"),
    "B": ("110", "101", "110", "101", "110"),
    "C": ("011", "100", "100", "100", "011"),
    "D": ("110", "101", "101", "101", "110"),
    "E": ("111", "100", "110", "100", "111"),
    "F": ("111", "100", "110", "100", "100"),
    "G": ("011", "100", "101", "101", "011"),
    "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"),
    "J": ("001", "001", "001", "101", "010"),
    "K": ("101", "101", "110", "101", "101"),
    "L": ("100", "100", "100", "100", "111"),
    "M": ("101", "111", "111", "101", "101"),
    "N": ("111", "101", "101", "101", "101"),
    "O": ("010", "101", "101", "101", "010"),
    "P": ("110", "101", "110", "100", "100"),
    "Q": ("010", "101", "101", "111", "011"),
    "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"),
    "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"),
    "V": ("101", "101", "101", "101", "010"),
    "W": ("101", "101", "111", "111", "101"),
    "X": ("101", "101", "010", "101", "101"),
    "Y": ("101", "101", "010", "010", "010"),
    "Z": ("111", "001", "010", "100", "111"),
    "#": ("101", "111", "101", "111", "101"),
    "-": ("000", "000", "111", "000", "000"),
    "_": ("000", "000", "000", "000", "111"),
    ".": ("000", "000", "000", "000", "010"),
    ":": ("000", "010", "000", "010", "000"),
    "/": ("001", "001", "010", "100", "100"),
    "+": ("000", "010", "111", "010", "000"),
    "(": ("010", "100", "100", "100", "010"),
    ")": ("010", "001", "001", "001", "010"),
    " ": ("000", "000", "000", "000", "000"),
    "?": ("110", "001", "010", "000", "010"),
}


@dataclass(frozen=True, slots=True)
class ParsedBackground:
    label: str
    kind: str  # "transparent" | "checker" | "solid"
    rgba: tuple[int, int, int, int] | None = None


def parse_background(spec: str) -> ParsedBackground:
    key = spec.strip().lower()
    if key == "transparent":
        return ParsedBackground(label="transparent", kind="transparent")
    if key == "checker":
        return ParsedBackground(label="checker", kind="checker")
    if key in BACKGROUND_PRESETS:
        return ParsedBackground(label=key, kind="solid", rgba=BACKGROUND_PRESETS[key])
    rgba = parse_hex_color(spec)
    if rgba is not None:
        r, g, b, a = rgba
        label = f"#{r:02X}{g:02X}{b:02X}" if a == 255 else f"#{r:02X}{g:02X}{b:02X}{a:02X}"
        return ParsedBackground(label=label, kind="solid", rgba=rgba)
    presets = ", ".join(sorted(BACKGROUND_PRESETS))
    raise ToolError(
        f"Invalid background {spec!r}. Use 'transparent', 'checker', a preset ({presets}), "
        "or a hex color like '#303034'."
    )


def parse_backgrounds(specs: list[str] | None) -> list[ParsedBackground]:
    if not specs:
        return [ParsedBackground(label="transparent", kind="transparent")]
    return [parse_background(item) for item in specs]


def _measure_bitmap_text(text: str) -> int:
    return max(0, len(text) * 4 - 1)


def _draw_bitmap_text(image: Image.Image, x: int, y: int, text: str, color: tuple[int, int, int, int], max_width: int | None = None) -> None:
    pixels = image.load()
    width, height = image.size
    upper = text.upper()
    if max_width is not None and max_width >= 3:
        max_chars = (max_width + 1) // 4
        if len(upper) > max_chars:
            upper = upper[: max(1, max_chars - 1)] + "." if max_chars >= 2 else upper[:1]
    cursor = x
    for ch in upper:
        glyph = _GLYPHS_3X5.get(ch, _GLYPHS_3X5["?"])
        for row_idx, row in enumerate(glyph):
            py = y + row_idx
            if not 0 <= py < height:
                continue
            for col_idx, bit in enumerate(row):
                if bit == "1":
                    px = cursor + col_idx
                    if 0 <= px < width:
                        pixels[px, py] = color
        cursor += 4


def _checker_image(width: int, height: int, tile: int) -> Image.Image:
    light = (204, 204, 204, 255)
    dark = (153, 153, 153, 255)
    bg = Image.new("RGBA", (width, height), light)
    draw = ImageDraw.Draw(bg)
    for y in range(0, height, tile):
        row_parity = (y // tile) & 1
        for x in range(0, width, tile):
            if ((x // tile) & 1) != row_parity:
                draw.rectangle((x, y, min(width - 1, x + tile - 1), min(height - 1, y + tile - 1)), fill=dark)
    return bg


def _is_dark_background(bg: ParsedBackground) -> bool:
    if bg.kind != "solid" or bg.rgba is None:
        return False
    r, g, b, _ = bg.rgba
    return (0.299 * r + 0.587 * g + 0.114 * b) < 110


def _ruler_margins(height: int, y: int) -> tuple[int, int]:
    return max(12, max(len(str(y)), len(str(y + height - 1))) * 4 + 4), 10


def _apply_grid_and_ruler(canvas: Image.Image, size: tuple[int, int], scale: int, bg: ParsedBackground, origin: tuple[int, int]) -> Image.Image:
    art_w, art_h = size
    scaled_w, scaled_h = canvas.size
    overlay = Image.new("RGBA", (scaled_w, scaled_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    if _is_dark_background(bg):
        minor, major = (255, 255, 255, 48), (255, 255, 255, 96)
    else:
        minor, major = (0, 0, 0, 48), (0, 0, 0, 96)

    for col in range(1, art_w):
        x = col * scale
        color = major if (origin[0] + col) % 4 == 0 else minor
        draw.line((x, 0, x, scaled_h - 1), fill=color)
    for row in range(1, art_h):
        y = row * scale
        color = major if (origin[1] + row) % 4 == 0 else minor
        draw.line((0, y, scaled_w - 1, y), fill=color)

    gridded = Image.alpha_composite(canvas, overlay)

    left_margin, top_margin = _ruler_margins(art_h, origin[1])
    framed = Image.new("RGBA", (left_margin + scaled_w + 1, top_margin + scaled_h + 1), _CHROME_HEADER)
    framed.paste(gridded, (left_margin, top_margin))
    fdraw = ImageDraw.Draw(framed)
    fdraw.rectangle((left_margin - 1, top_margin - 1, left_margin + scaled_w, top_margin + scaled_h), outline=_CHROME_BORDER)

    max_x_label = max(len(str(origin[0])), len(str(origin[0] + art_w - 1)))
    label_w = max_x_label * 4 + 1
    x_step = max(1, math.ceil(label_w / max(1, scale)))
    if x_step > 1:
        for candidate in (2, 4, 8, 16):
            if candidate >= x_step:
                x_step = candidate
                break
    for col in range(0, art_w, x_step):
        text = str(origin[0] + col)
        tw = _measure_bitmap_text(text)
        tx = left_margin + col * scale + max(0, (scale - tw) // 2)
        _draw_bitmap_text(framed, tx, 2, text, _CHROME_MUTED)

    y_step = 1 if scale >= 7 else max(2, math.ceil(7 / max(1, scale)))
    for row in range(0, art_h, y_step):
        text = str(origin[1] + row)
        tw = _measure_bitmap_text(text)
        tx = max(1, left_margin - tw - 2)
        ty = top_margin + row * scale + max(0, (scale - 5) // 2)
        _draw_bitmap_text(framed, tx, ty, text, _CHROME_MUTED)

    return framed


def _composite_background(sprite: Image.Image, bg: ParsedBackground, scale: int = 1) -> Image.Image:
    if bg.kind == "checker":
        return Image.alpha_composite(_checker_image(*sprite.size, max(4, scale // 2)), sprite)
    if bg.kind == "solid":
        return Image.alpha_composite(Image.new("RGBA", sprite.size, bg.rgba), sprite)
    return sprite


@dataclass(frozen=True, slots=True)
class FramePreviewLayout:
    view: PreviewView
    source_size: tuple[int, int]
    origin: tuple[int, int]
    backgrounds: tuple[ParsedBackground, ...]
    show_grid: bool
    scale: int
    rows: tuple[tuple[int, int], ...]

    @property
    def size(self) -> tuple[int, int]:
        if len(self.backgrounds) == 1 and len(self.rows) == 1:
            return self.rows[0]
        columns = len(self.backgrounds)
        width = max(width for width, _ in self.rows)
        height = sum(_PREVIEW_HEADER + height + _PREVIEW_PADDING for _, height in self.rows)
        return _PREVIEW_PADDING + columns * (width + _PREVIEW_PADDING), _PREVIEW_PADDING + height

    def render(self, rgba: bytes | None) -> Image.Image:
        sprite = Image.new("RGBA", self.source_size) if rgba is None else Image.frombytes("RGBA", self.source_size, rgba)
        width, height = self.source_size
        if self.view == "grayscale":
            raw = sprite.tobytes()
            values = bytes(
                encode_srgb_channel(relative_luminance(raw[i], raw[i + 1], raw[i + 2]))
                for i in range(0, len(raw), 4)
            )
            gray = Image.frombytes("L", self.source_size, values)
            sprite = Image.merge("RGBA", (gray, gray, gray, sprite.getchannel("A")))
        scaled = sprite.resize((width * self.scale, height * self.scale), Image.Resampling.NEAREST)
        if self.view == "tile":
            tiled = Image.new("RGBA", self.size)
            for y in range(_TILE_REPEATS):
                for x in range(_TILE_REPEATS):
                    tiled.paste(scaled, (x * scaled.width, y * scaled.height))
            return _composite_background(tiled, self.backgrounds[0], self.scale)
        if len(self.backgrounds) == 1 and len(self.rows) == 1:
            return self._main_panel(scaled, self.backgrounds[0])

        strip = Image.new("RGBA", self.size, _CHROME_BG)
        draw = ImageDraw.Draw(strip)
        column_width = max(width for width, _ in self.rows)
        top = _PREVIEW_PADDING
        for index, (width, height) in enumerate(self.rows):
            thumb = sprite.resize((width, height), Image.Resampling.NEAREST) if index else None
            for column, bg in enumerate(self.backgrounds):
                left = _PREVIEW_PADDING + column * (column_width + _PREVIEW_PADDING)
                panel = self._main_panel(scaled, bg) if thumb is None else _composite_background(thumb, bg)
                label = bg.label if index == 0 else f"{width}x{height}"
                draw.rectangle((left, top, left + column_width - 1, top + _PREVIEW_HEADER - 1), fill=_CHROME_HEADER)
                _draw_bitmap_text(strip, left + 3, top + 4, label, _CHROME_TEXT, max_width=column_width - 6)
                if index == 0:
                    draw.rectangle((left, top, left + column_width - 1, top + _PREVIEW_HEADER + height - 1), outline=_CHROME_BORDER)
                strip.paste(panel, (left + (column_width - width) // 2, top + _PREVIEW_HEADER))
            top += _PREVIEW_HEADER + height + _PREVIEW_PADDING
        return strip

    def _main_panel(self, scaled: Image.Image, background: ParsedBackground) -> Image.Image:
        if self.view == "silhouette":
            ink = (255, 255, 255) if _is_dark_background(background) else (0, 0, 0)
            silhouette = Image.new("RGBA", scaled.size, (*ink, 255))
            silhouette.putalpha(scaled.getchannel("A"))
            scaled = silhouette
        canvas = _composite_background(scaled, background, self.scale)
        if self.show_grid:
            return _apply_grid_and_ruler(canvas, self.source_size, self.scale, background, self.origin)
        return canvas


class PreviewBudgetError(ToolError):
    def __init__(self, message: str, metrics: dict[str, Any]):
        super().__init__(message)
        self.metrics = metrics


def plan_frame_preview(
    size: tuple[int, int],
    *,
    scale: PreviewScale,
    backgrounds: list[ParsedBackground],
    show_grid: bool,
    origin: tuple[int, int],
    thumbnails: list[ThumbnailSize] | None,
    image_count: int,
    extra_views: tuple[PreviewView, ...],
) -> dict[PreviewView, FramePreviewLayout]:
    """Fit the complete preview request before allocating any rendered images."""
    def layouts_for(candidate: int) -> dict[PreviewView, FramePreviewLayout]:
        width, height = size
        longest = max(size)
        sizes: dict[tuple[int, int], None] = {}
        for item in thumbnails or ():
            edge = longest if item == "native" else min(item, longest)
            fitted_width = max(1, (width * edge + longest // 2) // longest)
            fitted_height = max(1, (height * edge + longest // 2) // longest)
            sizes[(fitted_width, fitted_height)] = None
        ruler_w, ruler_h = _ruler_margins(height, origin[1]) if show_grid else (0, 0)
        bg_columns = tuple(backgrounds)
        art = (width * candidate, height * candidate)
        main = art
        if show_grid:
            main = (main[0] + ruler_w + 1, main[1] + ruler_h + 1)
        layouts = {"color": FramePreviewLayout("color", size, origin, bg_columns, show_grid, candidate, (main, *sizes))}
        for view in extra_views:
            if view == "tile":
                tiled_size = (art[0] * _TILE_REPEATS, art[1] * _TILE_REPEATS)
                layouts[view] = FramePreviewLayout(view, size, origin, bg_columns[:1], False, candidate, (tiled_size,))
            else:
                layouts[view] = FramePreviewLayout(view, size, origin, bg_columns, False, candidate, (art,))
        return layouts

    def measure(candidate: int) -> tuple[dict[PreviewView, FramePreviewLayout], dict[str, Any]]:
        layouts = layouts_for(candidate)
        dimensions = [layout.size for layout in layouts.values()]
        total_pixels = image_count * sum(w * h for w, h in dimensions)
        largest_width = max(w for w, _ in dimensions)
        largest_height = max(h for _, h in dimensions)
        metrics = {
            "requested_scale": candidate,
            "image_count": image_count,
            "largest_width": largest_width,
            "largest_height": largest_height,
            "total_pixels": total_pixels,
            "max_edge": AUTO_PREVIEW_MAX_EDGE,
            "max_pixels": AUTO_PREVIEW_MAX_PIXELS,
            "edge_exceeded": max(largest_width, largest_height) > AUTO_PREVIEW_MAX_EDGE,
            "pixels_exceeded": total_pixels > AUTO_PREVIEW_MAX_PIXELS,
        }
        return layouts, metrics

    def fits(metrics: dict[str, Any], enforce_edge: bool) -> bool:
        return (not enforce_edge or not metrics["edge_exceeded"]) and not metrics["pixels_exceeded"]

    enforce_edge = scale == "auto" or bool(extra_views)
    candidates = range(DEFAULT_PREVIEW_SCALE, 0, -1) if scale == "auto" else (scale,)
    for candidate in candidates:
        layouts, metrics = measure(candidate)
        if fits(metrics, enforce_edge):
            return layouts
    if scale == "auto":
        measured_scale, layouts, metrics = 1, *measure(1)
        retry_scale = None
    else:
        measured_scale, layouts, metrics = scale, *measure(scale)
        retry_scale = next((candidate for candidate in range(scale - 1, 0, -1)
                            if fits(measure(candidate)[1], enforce_edge)), None)
    metrics = {**metrics, "requested_scale": "auto" if scale == "auto" else measured_scale,
               "retry_preview_scale": retry_scale}
    if retry_scale is not None:
        message = (f"Frame preview exceeds the image budget at {measured_scale}x. "
                   f"Retry with preview_scale={retry_scale}; keep all other arguments unchanged. "
                   f"Largest image {metrics['largest_width']}x{metrics['largest_height']}, "
                   f"total {metrics['total_pixels']} pixels.")
    elif scale == "auto":
        message = ("Frame preview exceeds the image budget even at 1x. Keep 1x and split backgrounds or layers, "
                   "or reduce the region. "
                   f"Largest image {metrics['largest_width']}x{metrics['largest_height']}, "
                   f"total {metrics['total_pixels']} pixels.")
    else:
        message = (f"Frame preview exceeds the image budget at {measured_scale}x and 1x still does not fit. "
                   "Keep 1x and split backgrounds or layers, or reduce the region. "
                   f"Largest image {metrics['largest_width']}x{metrics['largest_height']}, "
                   f"total {metrics['total_pixels']} pixels.")
    raise PreviewBudgetError(message, metrics)


@dataclass(frozen=True, slots=True)
class SheetTitles:
    labels: list[str]
    font: ImageFont.FreeTypeFont | None
    boxes: list[tuple[int, int, int, int]]
    baseline: int
    height: int
    width: int
    numbered: bool

    def draw(self, sheet: Image.Image, index: int, x: int, y: int, width: int) -> None:
        label = self.labels[index]
        left, _, right, _ = self.boxes[index]
        start = x + (width - (right - left)) // 2
        if self.font is not None:
            ImageDraw.Draw(sheet).text(
                (start - left, y + self.baseline), label, font=self.font, anchor="ls", fill=_CHROME_TEXT,
            )
        elif label:
            title = Image.new("RGBA", (_measure_bitmap_text(label), 5), _CHROME_HEADER)
            _draw_bitmap_text(title, 0, 0, label, _CHROME_TEXT)
            sheet.paste(title.resize((right, 10), Image.Resampling.NEAREST), (start, y + 4))


def measure_sheet_titles(labels: list[str], label_font: str | None, *, automatic: bool) -> SheetTitles:
    """Resolve coverage and baseline extents once, independently of sprite magnification."""
    font = None
    numbered = False
    if label_font is not None:
        try:
            face = load_font(label_font)
            if not isinstance(face, TrueTypeFont):
                raise ToolError("label_font requires a TrueType or OpenType font (.ttf, .otf or .ttc)")
            font = face.open(16)
            missing = face.missing_characters("".join(labels))
        except FontError as exc:
            raise ToolError(f"Invalid label_font: {exc}") from exc
        displayed = labels
    else:
        displayed = [label.upper() for label in labels]
        missing = set("".join(displayed)).difference(_GLYPHS_3X5)
        if missing and automatic:
            displayed = [f"#{index}" for index in range(1, len(labels) + 1)]
            numbered = True

    if missing and not numbered:
        unsupported = "".join(sorted(missing)[:12])
        raise ToolError(
            f"Missing label glyphs {unsupported!r}. Set label_font to a .ttf/.otf/.ttc with these characters "
            "or provide labels using letters A-Z and digits."
        )

    if font is None:
        boxes = [(0, -10, 2 * _measure_bitmap_text(label), 0) for label in displayed]
    else:
        boxes = [font.getbbox(label, anchor="ls") for label in displayed]
    top = min(box[1] for box in boxes)
    bottom = max(box[3] for box in boxes)
    width = max(right - left for left, _, right, _ in boxes)
    return SheetTitles(displayed, font, boxes, 4 - top, bottom - top + 8, width + 8, numbered)


@dataclass(frozen=True, slots=True)
class SheetPanel:
    scale: int
    x: int
    header_y: int
    ruler: tuple[int, int]
    content_boxes: list[Region]


@dataclass(frozen=True, slots=True)
class ContactSheetLayout:
    size: tuple[int, int]
    columns: int
    requested_columns: int
    cell_width: int
    cell_height: int
    legend_width: int
    panels: list[SheetPanel]
    titles: SheetTitles
    backgrounds: list[ParsedBackground]
    show_grid: bool
    requested_scale: int | Literal["auto"] | None = None
    layout_adjustment_reason: LayoutAdjustmentReason | None = None

    @property
    def common_scale(self) -> int | None:
        scales = {panel.scale for panel in self.panels}
        return self.panels[0].scale if len(scales) == 1 else None

    def render(self, sprites: list[Image.Image]) -> Image.Image:
        sheet = Image.new("RGBA", self.size, _CHROME_BG)
        draw = ImageDraw.Draw(sheet)
        for index, (sprite, placement) in enumerate(zip(sprites, self.panels, strict=True)):
            x, header_y = placement.x, placement.header_y
            top = header_y + self.titles.height + 1
            draw.rectangle((x - 1, header_y, x + self.cell_width, top - 2), fill=_CHROME_HEADER)
            self.titles.draw(sheet, index, x, header_y, self.cell_width)

            first = placement.content_boxes[0]
            scaled = sprite.convert("RGBA").resize((first.width, first.height), Image.Resampling.NEAREST)
            ruler_x, ruler_y = placement.ruler
            for box, bg in zip(placement.content_boxes, self.backgrounds, strict=True):
                y = box.y + box.height + int(self.show_grid) - self.cell_height
                if self.legend_width and index % self.columns == 0:
                    label_y = y + (self.cell_height - 5) // 2
                    _draw_bitmap_text(sheet, _PREVIEW_PADDING + 3, label_y, bg.label, _CHROME_MUTED)

                # PIL outlines occupy their boundary pixels. Reserve one pixel outside the full panel.
                draw.rectangle(
                    (x - 1, y - 1, x + self.cell_width, y + self.cell_height),
                    fill=bg.rgba if bg.kind == "solid" else _CHROME_BG, outline=_CHROME_BORDER,
                )
                panel = _composite_background(scaled, bg, placement.scale)
                if self.show_grid:
                    panel = _apply_grid_and_ruler(panel, sprite.size, placement.scale, bg, (0, 0))
                sheet.paste(panel, (box.x - ruler_x, box.y - ruler_y))
        return sheet


def _budget_reason(width: int, height: int) -> LayoutAdjustmentReason | None:
    if max(width, height) > AUTO_PREVIEW_MAX_EDGE:
        return "max_edge"
    if width * height > AUTO_PREVIEW_MAX_PIXELS:
        return "max_pixels"
    return None


def plan_contact_sheet(
    sizes: list[tuple[int, int]], *, titles: SheetTitles, backgrounds: list[ParsedBackground],
    show_grid: bool, columns: int | None, scale: SheetScale | None, panel_size: int | None,
    overflow_policy: SheetOverflowPolicy = "wrap",
) -> ContactSheetLayout:
    """Fit the whole sheet, keeping every background of a group aligned."""
    pad = _PREVIEW_PADDING
    legend = 0
    if len(backgrounds) > 1:
        legend = max(_measure_bitmap_text(bg.label) for bg in backgrounds) + 10
    default_columns = len(sizes) if legend else 6
    target_columns = min(len(sizes), columns or default_columns)
    rulers = [_ruler_margins(height, 0) if show_grid else (0, 0) for _, height in sizes]
    rim = 1 if show_grid else 0

    def measure(
        scales: list[int],
        *,
        fixed_columns: bool,
        requested_scale: int | Literal["auto"] | None = None,
        override_reason: LayoutAdjustmentReason | None = None,
    ) -> tuple[ContactSheetLayout | None, LayoutAdjustmentReason | None]:
        cell_w = max(40, titles.width)
        cell_h = 5 if legend else 1
        for (width, height), factor, (left, top) in zip(sizes, scales, rulers, strict=True):
            cell_w = max(cell_w, (panel_size or width * factor) + left + rim)
            cell_h = max(cell_h, (panel_size or height * factor) + top + rim)

        column_pitch, row_pitch = cell_w + 2 + pad, cell_h + 2 + pad
        group_h = titles.height + len(backgrounds) * row_pitch
        candidates = (target_columns,) if fixed_columns else range(target_columns, 0, -1)
        initial_reason: LayoutAdjustmentReason | None = None
        for count in candidates:
            w = pad + legend + count * column_pitch
            h = pad + math.ceil(len(sizes) / count) * group_h
            reason = _budget_reason(w, h)
            if reason is None:
                break
            if initial_reason is None:
                initial_reason = reason
        else:
            return None, initial_reason

        panels = []
        for index, ((width, height), factor, ruler) in enumerate(zip(sizes, scales, rulers, strict=True)):
            group, column = divmod(index, count)
            x = pad + legend + column * column_pitch + 1
            header_y = pad + group * group_h
            art_w, art_h = width * factor, height * factor
            art_x = x + (cell_w - art_w - ruler[0] - rim) // 2 + ruler[0]
            art_y = header_y + titles.height + 1 + cell_h - art_h - rim
            boxes = [
                Region(x=art_x, y=art_y + band * row_pitch, width=art_w, height=art_h)
                for band in range(len(backgrounds))
            ]
            panels.append(SheetPanel(factor, x, header_y, ruler, boxes))
        reason = override_reason if override_reason is not None else (initial_reason if count < target_columns else None)
        return ContactSheetLayout(
            (w, h), count, target_columns, cell_w, cell_h, legend, panels, titles, backgrounds, show_grid,
            requested_scale=requested_scale, layout_adjustment_reason=reason,
        ), reason

    fixed_columns = overflow_policy == "fit_scale"
    if panel_size is not None:
        longest = max(max(size) for size in sizes)
        if longest > panel_size:
            raise ToolError(f"An item cannot fit at 1x. Use panel_size >= {longest} or select a smaller source.")
        factors = [min(MAX_SHEET_SCALE, panel_size // max(size)) for size in sizes]
        layout, _ = measure(factors, fixed_columns=fixed_columns)
        if layout is None:
            if fixed_columns:
                raise ToolError(
                    f"Contact sheet cannot keep {target_columns} columns within the image budget at panel_size={panel_size}. "
                    "Reduce panel_size, split items/backgrounds, or use overflow_policy='wrap'."
                )
            raise ToolError("Contact sheet exceeds the image budget. Reduce panel_size, split items/backgrounds or use scale='auto'.")
        return layout

    requested = DEFAULT_PREVIEW_SCALE if scale is None else scale
    maximum = MAX_SHEET_SCALE if requested == "auto" else requested
    first_reason: LayoutAdjustmentReason | None = None
    for candidate in range(maximum, 0, -1):
        adjusted_reason = first_reason if fixed_columns and requested != "auto" and candidate < requested else None
        layout, reason = measure(
            [candidate] * len(sizes),
            fixed_columns=fixed_columns,
            requested_scale=requested,
            override_reason=adjusted_reason,
        )
        if layout is None:
            if first_reason is None:
                first_reason = reason
            continue
        if requested != "auto" and candidate < requested and not fixed_columns:
            raise ToolError(
                f"Contact sheet exceeds the image budget at {requested}x. Retry with scale={candidate} "
                f"({layout.size[0]}x{layout.size[1]}), use overflow_policy='fit_scale', or split items/backgrounds."
            )
        return layout
    if fixed_columns:
        raise ToolError(
            f"Contact sheet cannot keep {target_columns} columns within the image budget even at 1x. "
            "Reduce columns, split items/backgrounds, omit the grid, or use overflow_policy='wrap'."
        )
    raise ToolError(
        "Contact sheet exceeds the image budget even at 1x. Split items or backgrounds, shorten labels, "
        "omit the grid or use smaller sources."
    )
