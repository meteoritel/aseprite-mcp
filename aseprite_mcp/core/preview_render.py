"""Preview compositing, pixel coordinate grids, and contact sheets."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Annotated, Any, Literal
from PIL import Image, ImageDraw, ImageFont
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StrictFloat, StrictInt, ValidationError, WrapValidator

from .colors import encode_srgb_channel, relative_luminance
from .contracts import ContractModel, Region, StructuredToolError
from .sheets import (
    CHROME_BG, CHROME_HEADER, CHROME_TEXT, ParsedBackground, SheetText,
)
from .ui_panel import render_bevel_panel_image

DEFAULT_PREVIEW_SCALE = 8
FRAME_PREVIEW_MAX_EDGE = 2_000
FRAME_PREVIEW_MAX_PIXELS = 1_048_576
_PREVIEW_PADDING = 8
_PREVIEW_HEADER = 13
MAX_SHEET_SCALE = 16
MIN_SHEET_DOWNSCALE = 0.1
CONTACT_SHEET_MAX_EDGE = 2560
CONTACT_SHEET_MAX_PIXELS = 4_194_304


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
    Field(description=(
        f"'auto' (default) chooses the largest fitting scale 1-{DEFAULT_PREVIEW_SCALE}. Integers are exact. "
        f"Auto, diagnostic and tile previews: {FRAME_PREVIEW_MAX_EDGE}px max edge. "
        f"All views combined: {FRAME_PREVIEW_MAX_PIXELS}px total. Use review_contact_sheet for 1-16x."
    )),
]
type SheetScale = (
    Annotated[StrictInt, Field(ge=1, le=MAX_SHEET_SCALE)]
    | Annotated[StrictFloat, Field(ge=MIN_SHEET_DOWNSCALE, lt=1.0)]
    | Literal["auto"]
)
type SheetOverflowPolicy = Literal["wrap", "fit_scale"]
type LayoutAdjustmentReason = Literal["max_edge", "max_pixels"]
type ThumbnailSize = Annotated[StrictInt, Field(ge=1)] | Literal["native"]
type DiagnosticView = Literal["silhouette", "grayscale"]
type PreviewView = Literal["color", "silhouette", "grayscale", "tile"]
_TILE_REPEATS = 3

_CHROME_BORDER = (62, 67, 76, 255)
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
    framed = Image.new("RGBA", (left_margin + scaled_w + 1, top_margin + scaled_h + 1), CHROME_HEADER)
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


def _composite_background(
    sprite: Image.Image, bg: ParsedBackground, scale: int = 1, *, source_size: tuple[int, int] | None = None,
) -> Image.Image:
    if bg.kind == "slot_frame":
        art_w, art_h = source_size if source_size is not None else sprite.size
        frame = bg.slot_frame_for_art(art_w, art_h, scale)
        frame.alpha_composite(sprite, (scale, scale))
        return frame
    if bg.kind != "transparent":
        return Image.alpha_composite(bg.image(*sprite.size, max(4, scale // 2)), sprite)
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
            tiled = Image.new("RGBA", (scaled.width * _TILE_REPEATS, scaled.height * _TILE_REPEATS))
            for y in range(_TILE_REPEATS):
                for x in range(_TILE_REPEATS):
                    tiled.paste(scaled, (x * scaled.width, y * scaled.height))
            return _composite_background(
                tiled, self.backgrounds[0], self.scale,
                source_size=(width * _TILE_REPEATS, height * _TILE_REPEATS),
            )
        if len(self.backgrounds) == 1 and len(self.rows) == 1:
            return self._main_panel(scaled, self.backgrounds[0])

        strip = Image.new("RGBA", self.size, CHROME_BG)
        draw = ImageDraw.Draw(strip)
        column_width = max(width for width, _ in self.rows)
        top = _PREVIEW_PADDING
        for index, (row_width, row_height) in enumerate(self.rows):
            thumb = None
            if index:
                thumb_w, thumb_h = row_width, row_height
                if any(bg.kind == "slot_frame" for bg in self.backgrounds):
                    thumb_w -= 2
                    thumb_h -= 2
                thumb = sprite.resize((thumb_w, thumb_h), Image.Resampling.NEAREST)
            for column, bg in enumerate(self.backgrounds):
                left = _PREVIEW_PADDING + column * (column_width + _PREVIEW_PADDING)
                panel = self._main_panel(scaled, bg) if thumb is None else _composite_background(thumb, bg)
                label = bg.label if index == 0 else f"{thumb.width}x{thumb.height}"
                draw.rectangle((left, top, left + column_width - 1, top + _PREVIEW_HEADER - 1), fill=CHROME_HEADER)
                _draw_bitmap_text(strip, left + 3, top + 4, label, CHROME_TEXT, max_width=column_width - 6)
                if index == 0:
                    draw.rectangle((left, top, left + column_width - 1, top + _PREVIEW_HEADER + row_height - 1), outline=_CHROME_BORDER)
                strip.paste(
                    panel,
                    (left + (column_width - panel.width) // 2, top + _PREVIEW_HEADER + (row_height - panel.height) // 2),
                )
            top += _PREVIEW_HEADER + row_height + _PREVIEW_PADDING
        return strip

    def _main_panel(self, scaled: Image.Image, background: ParsedBackground) -> Image.Image:
        if self.view == "silhouette":
            ink = (255, 255, 255) if _is_dark_background(background) else (0, 0, 0)
            silhouette = Image.new("RGBA", scaled.size, (*ink, 255))
            silhouette.putalpha(scaled.getchannel("A"))
            scaled = silhouette
        if background.kind == "slot_frame" and self.show_grid:
            flat_slot = ParsedBackground(label="mc_slot", kind="solid", rgba=background.rgba)
            canvas = _composite_background(scaled, flat_slot, self.scale)
            return _apply_grid_and_ruler(canvas, self.source_size, self.scale, flat_slot, self.origin)
        canvas = _composite_background(scaled, background, self.scale, source_size=self.source_size)
        if self.show_grid:
            return _apply_grid_and_ruler(canvas, self.source_size, self.scale, background, self.origin)
        return canvas


class PreviewBudgetStatus(ContractModel):
    requested_scale: int | Literal["auto"]
    retry_preview_scale: int | None
    image_count: int
    largest_width: int
    largest_height: int
    total_pixels: int
    max_edge: int
    max_pixels: int
    edge_exceeded: bool
    pixels_exceeded: bool


class PreviewBudgetError(StructuredToolError):
    def __init__(self, message: str, budget: PreviewBudgetStatus):
        super().__init__(message, budget)
        self.budget = budget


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
    enforce_edge = scale == "auto" or bool(extra_views)

    def layouts_for(candidate: int) -> dict[PreviewView, FramePreviewLayout]:
        width, height = size
        longest = max(size)
        has_slot_frame = any(bg.kind == "slot_frame" for bg in backgrounds)
        sizes: dict[tuple[int, int], None] = {}
        for item in thumbnails or ():
            edge = longest if item == "native" else min(item, longest)
            fitted_width = max(1, (width * edge + longest // 2) // longest)
            fitted_height = max(1, (height * edge + longest // 2) // longest)
            if has_slot_frame:
                fitted_width += 2
                fitted_height += 2
            sizes[(fitted_width, fitted_height)] = None
        ruler_w, ruler_h = _ruler_margins(height, origin[1]) if show_grid else (0, 0)
        bg_columns = tuple(backgrounds)
        art = (width * candidate, height * candidate)
        slot_pad = 2 * candidate if has_slot_frame else 0
        main = (art[0] + ruler_w + 1, art[1] + ruler_h + 1) if show_grid else (art[0] + slot_pad, art[1] + slot_pad)
        layouts = {"color": FramePreviewLayout("color", size, origin, bg_columns, show_grid, candidate, (main, *sizes))}
        for view in extra_views:
            if view == "tile":
                tiled_size = (art[0] * _TILE_REPEATS, art[1] * _TILE_REPEATS)
                if bg_columns[0].kind == "slot_frame":
                    tiled_size = (tiled_size[0] + 2 * candidate, tiled_size[1] + 2 * candidate)
                layouts[view] = FramePreviewLayout(view, size, origin, bg_columns[:1], False, candidate, (tiled_size,))
            else:
                layouts[view] = FramePreviewLayout(
                    view, size, origin, bg_columns, False, candidate, ((art[0] + slot_pad, art[1] + slot_pad),),
                )
        return layouts

    def measure(candidate: int) -> tuple[dict[PreviewView, FramePreviewLayout], PreviewBudgetStatus]:
        layouts = layouts_for(candidate)
        dimensions = [layout.size for layout in layouts.values()]
        total_pixels = image_count * sum(w * h for w, h in dimensions)
        largest_width = max(w for w, _ in dimensions)
        largest_height = max(h for _, h in dimensions)
        status = PreviewBudgetStatus(
            requested_scale=candidate,
            retry_preview_scale=None,
            image_count=image_count,
            largest_width=largest_width,
            largest_height=largest_height,
            total_pixels=total_pixels,
            max_edge=FRAME_PREVIEW_MAX_EDGE,
            max_pixels=FRAME_PREVIEW_MAX_PIXELS,
            edge_exceeded=enforce_edge and max(largest_width, largest_height) > FRAME_PREVIEW_MAX_EDGE,
            pixels_exceeded=total_pixels > FRAME_PREVIEW_MAX_PIXELS,
        )
        return layouts, status

    def fits(status: PreviewBudgetStatus) -> bool:
        return not status.edge_exceeded and not status.pixels_exceeded

    measured_scale = DEFAULT_PREVIEW_SCALE if scale == "auto" else scale
    layouts, status = measure(measured_scale)
    while scale == "auto" and not fits(status) and measured_scale > 1:
        measured_scale -= 1
        layouts, status = measure(measured_scale)
    if fits(status):
        return layouts

    retry_scale = next((candidate for candidate in range(measured_scale - 1, 0, -1)
                        if fits(measure(candidate)[1])), None)
    budget = status.model_copy(update={"requested_scale": scale, "retry_preview_scale": retry_scale})
    reasons = []
    if budget.edge_exceeded:
        reasons.append(f"max_edge={FRAME_PREVIEW_MAX_EDGE} exceeded ({budget.largest_width}x{budget.largest_height})")
    if budget.pixels_exceeded:
        reasons.append(f"max_pixels={FRAME_PREVIEW_MAX_PIXELS} exceeded ({budget.total_pixels} total pixels)")
    if retry_scale is not None:
        advice = f"Retry with preview_scale={retry_scale}; keep all other arguments unchanged."
    else:
        advice = "Even 1x does not fit. Reduce the region or split backgrounds or layers."
    raise PreviewBudgetError(
        f"Frame preview exceeds the image budget at {measured_scale}x: {'; '.join(reasons)}. {advice}", budget,
    )


@dataclass(frozen=True, slots=True)
class SheetTitles:
    labels: list[str]
    font: ImageFont.FreeTypeFont
    boxes: list[tuple[int, int, int, int]]
    baseline: int
    height: int
    width: int
    numbered: bool

    def draw(self, sheet: Image.Image, index: int, x: int, y: int, width: int) -> None:
        label = self.labels[index]
        left, _, right, _ = self.boxes[index]
        start = x + (width - (right - left)) // 2
        ImageDraw.Draw(sheet).text(
            (start - left, y + self.baseline), label, font=self.font, anchor="ls", fill=CHROME_TEXT,
        )


def measure_sheet_titles(labels: list[str], label_font: str | None, *, automatic: bool) -> SheetTitles:
    """Resolve coverage and baseline extents once, independently of sprite magnification."""
    text = SheetText.load(label_font, 1, labels)
    missing = text.missing
    numbered = bool(missing and automatic and label_font is None)
    if missing and not numbered:
        raise ToolError(f"Missing label glyphs {missing[:12]!r}. Supply label_font or use shorter ASCII labels.")
    displayed = [f"#{n}" for n in range(1, len(labels) + 1)] if numbered else labels
    font = text.font
    boxes = [font.getbbox(label, anchor="ls") for label in displayed]
    top = min(box[1] for box in boxes)
    bottom = max(box[3] for box in boxes)
    width = max(right - left for left, _, right, _ in boxes)
    return SheetTitles(displayed, font, boxes, 4 - top, bottom - top + 8, width + 8, numbered)


def _scaled_dimensions(width: int, height: int, factor: int | float) -> tuple[int, int]:
    if isinstance(factor, int):
        return width * factor, height * factor
    return max(1, round(width * factor)), max(1, round(height * factor))


def _slot_bevel_width(factor: int | float) -> int:
    return factor if isinstance(factor, int) else 1


def _format_scale(factor: int | float) -> str:
    return f"{factor}x" if isinstance(factor, int) else f"{factor:g}x"


@dataclass(frozen=True, slots=True)
class SheetPanel:
    scale: int | float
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
    requested_scale: int | float | Literal["auto"] | None = None
    layout_adjustment_reason: LayoutAdjustmentReason | None = None

    @property
    def common_scale(self) -> int | float | None:
        scales = {panel.scale for panel in self.panels}
        return self.panels[0].scale if len(scales) == 1 else None

    def render(self, sprites: list[Image.Image]) -> Image.Image:
        sheet = Image.new("RGBA", self.size, CHROME_BG)
        draw = ImageDraw.Draw(sheet)
        for index, (sprite, placement) in enumerate(zip(sprites, self.panels, strict=True)):
            x, header_y = placement.x, placement.header_y
            top = header_y + self.titles.height + 1
            draw.rectangle((x - 1, header_y, x + self.cell_width, top - 2), fill=CHROME_HEADER)
            self.titles.draw(sheet, index, x, header_y, self.cell_width)

            first = placement.content_boxes[0]
            resampling = Image.Resampling.NEAREST if isinstance(placement.scale, int) else Image.Resampling.LANCZOS
            scaled = sprite.convert("RGBA").resize((first.width, first.height), resampling)
            ruler_x, ruler_y = placement.ruler
            bevel = _slot_bevel_width(placement.scale)
            slot_margin = (
                bevel
                if not self.show_grid and any(item.kind == "slot_frame" for item in self.backgrounds)
                else 0
            )
            for box, bg in zip(placement.content_boxes, self.backgrounds, strict=True):
                y = box.y + box.height + int(self.show_grid) + slot_margin - self.cell_height
                if self.legend_width and index % self.columns == 0:
                    label_y = y + (self.cell_height - 5) // 2
                    _draw_bitmap_text(sheet, _PREVIEW_PADDING + 3, label_y, bg.label, _CHROME_MUTED)

                # PIL outlines occupy their boundary pixels. Reserve one pixel outside the full panel.
                draw.rectangle(
                    (x - 1, y - 1, x + self.cell_width, y + self.cell_height),
                    fill=bg.rgba if bg.kind == "solid" else CHROME_BG, outline=_CHROME_BORDER,
                )
                if bg.kind == "slot_frame" and not self.show_grid:
                    if isinstance(placement.scale, int):
                        panel = _composite_background(scaled, bg, placement.scale, source_size=sprite.size)
                    else:
                        panel = render_bevel_panel_image(
                            scaled.width + 2, scaled.height + 2, preset="mc_slot", bevel_width=1,
                        )
                        panel.alpha_composite(scaled, (1, 1))
                    sheet.paste(panel, (box.x - bevel, box.y - bevel))
                else:
                    effective_bg = (
                        ParsedBackground(label="mc_slot", kind="solid", rgba=bg.rgba)
                        if bg.kind == "slot_frame"
                        else bg
                    )
                    bg_tile_scale = placement.scale if isinstance(placement.scale, int) else 1
                    panel = _composite_background(scaled, effective_bg, bg_tile_scale)
                    if self.show_grid:
                        assert isinstance(placement.scale, int)
                        panel = _apply_grid_and_ruler(panel, sprite.size, placement.scale, effective_bg, (0, 0))
                    sheet.paste(panel, (box.x - ruler_x, box.y - ruler_y))
        return sheet


def _budget_reason(width: int, height: int) -> LayoutAdjustmentReason | None:
    if max(width, height) > CONTACT_SHEET_MAX_EDGE:
        return "max_edge"
    if width * height > CONTACT_SHEET_MAX_PIXELS:
        return "max_pixels"
    return None


def plan_contact_sheet(
    sizes: list[tuple[int, int]], *, titles: SheetTitles, backgrounds: list[ParsedBackground],
    show_grid: bool, columns: int | None, scale: SheetScale | None, panel_size: int | None,
    overflow_policy: SheetOverflowPolicy = "wrap",
) -> ContactSheetLayout:
    """Fit the whole sheet within the contact-sheet budget, keeping every background aligned."""
    pad = _PREVIEW_PADDING
    legend = 0
    if len(backgrounds) > 1:
        legend = max(_measure_bitmap_text(bg.label) for bg in backgrounds) + 10
    default_columns = len(sizes) if legend else 6
    target_columns = min(len(sizes), columns or default_columns)
    rulers = [_ruler_margins(height, 0) if show_grid else (0, 0) for _, height in sizes]
    rim = 1 if show_grid else 0
    has_slot_frame = not show_grid and any(bg.kind == "slot_frame" for bg in backgrounds)

    def measure(
        scales: list[int | float],
        *,
        fixed_columns: bool,
        requested_scale: int | float | Literal["auto"] | None = None,
        override_reason: LayoutAdjustmentReason | None = None,
    ) -> tuple[ContactSheetLayout | None, LayoutAdjustmentReason | None, tuple[int, int, int, LayoutAdjustmentReason] | None]:
        cell_w = max(40, titles.width)
        cell_h = 5 if legend else 1
        for (width, height), factor, (left, top) in zip(sizes, scales, rulers, strict=True):
            art_w, art_h = _scaled_dimensions(width, height, factor)
            slot_pad = 2 * _slot_bevel_width(factor) if has_slot_frame else 0
            cell_w = max(cell_w, (panel_size or art_w) + left + rim + slot_pad)
            cell_h = max(cell_h, (panel_size or art_h) + top + rim + slot_pad)

        column_pitch, row_pitch = cell_w + 2 + pad, cell_h + 2 + pad
        group_h = titles.height + len(backgrounds) * row_pitch
        candidates = (target_columns,) if fixed_columns else range(target_columns, 0, -1)
        initial_reason: LayoutAdjustmentReason | None = None
        last_failed: tuple[int, int, int, LayoutAdjustmentReason] | None = None
        for count in candidates:
            w = pad + legend + count * column_pitch
            h = pad + math.ceil(len(sizes) / count) * group_h
            reason = _budget_reason(w, h)
            if reason is None:
                break
            if initial_reason is None:
                initial_reason = reason
            last_failed = (w, h, count, reason)
        else:
            return None, initial_reason, last_failed

        panels = []
        for index, ((width, height), factor, ruler) in enumerate(zip(sizes, scales, rulers, strict=True)):
            group, column = divmod(index, count)
            x = pad + legend + column * column_pitch + 1
            header_y = pad + group * group_h
            art_w, art_h = _scaled_dimensions(width, height, factor)
            slot_margin = _slot_bevel_width(factor) if has_slot_frame else 0
            art_x = x + (cell_w - art_w - ruler[0] - rim) // 2 + ruler[0]
            art_y = header_y + titles.height + 1 + cell_h - art_h - rim - slot_margin
            boxes = [
                Region(x=art_x, y=art_y + band * row_pitch, width=art_w, height=art_h)
                for band in range(len(backgrounds))
            ]
            panels.append(SheetPanel(factor, x, header_y, ruler, boxes))
        reason = override_reason if override_reason is not None else (initial_reason if count < target_columns else None)
        return ContactSheetLayout(
            (w, h), count, target_columns, cell_w, cell_h, legend, panels, titles, backgrounds, show_grid,
            requested_scale=requested_scale, layout_adjustment_reason=reason,
        ), reason, None

    def find_downscale(
        *,
        fixed_columns: bool,
        max_percent: int,
        requested_scale: int | float | Literal["auto"] | None,
        reason: LayoutAdjustmentReason | None,
    ) -> ContactSheetLayout | None:
        if show_grid:
            return None
        lo = round(MIN_SHEET_DOWNSCALE * 100)
        hi = min(99, max_percent)
        best: ContactSheetLayout | None = None
        while lo <= hi:
            mid = (lo + hi) // 2
            factor = mid / 100.0
            candidate_layout, _, _ = measure(
                [factor] * len(sizes),
                fixed_columns=fixed_columns,
                requested_scale=requested_scale,
                override_reason=reason,
            )
            if candidate_layout is not None:
                best = candidate_layout
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def budget_details(
        attempt: tuple[int, int, int, LayoutAdjustmentReason] | None,
        *,
        suggest_downscale: bool,
    ) -> str:
        parts: list[str] = []
        if attempt is not None:
            est_w, est_h, est_cols, reason = attempt
            parts.append(
                f"Estimated {est_w}x{est_h} ({est_w * est_h} px) at {est_cols} column(s) exceeds {reason} "
                f"(limits: max_edge={CONTACT_SHEET_MAX_EDGE}, max_pixels={CONTACT_SHEET_MAX_PIXELS})."
            )
        else:
            parts.append(f"Limits: max_edge={CONTACT_SHEET_MAX_EDGE}, max_pixels={CONTACT_SHEET_MAX_PIXELS}.")
        if suggest_downscale and not show_grid:
            downscaled = find_downscale(
                fixed_columns=fixed_columns, max_percent=99, requested_scale=None, reason=None,
            )
            if downscaled is not None and downscaled.common_scale is not None:
                parts.append(
                    f"Try overflow_policy='fit_scale' or scale={downscaled.common_scale:g} "
                    f"({downscaled.size[0]}x{downscaled.size[1]})."
                )
        return " ".join(parts)

    fixed_columns = overflow_policy == "fit_scale"
    if panel_size is not None:
        longest = max(max(size) for size in sizes)
        if longest > panel_size:
            if not fixed_columns:
                raise ToolError(
                    f"An item cannot fit at 1x. Use panel_size >= {longest}, "
                    "pass overflow_policy='fit_scale' (without show_grid) to downscale oversized items, "
                    "or select a smaller source."
                )
            if show_grid:
                raise ToolError(
                    f"show_grid requires scale >= 1; omit show_grid to downscale into panel_size={panel_size}, "
                    f"or use panel_size >= {longest}."
                )
            min_panel = math.ceil(longest * MIN_SHEET_DOWNSCALE)
            if panel_size < min_panel:
                raise ToolError(
                    f"An item ({longest}px) cannot downscale into panel_size={panel_size} "
                    f"(minimum scale {MIN_SHEET_DOWNSCALE:g}x). Use panel_size >= {min_panel} or select a smaller source."
                )
        factors: list[int | float] = [
            min(MAX_SHEET_SCALE, panel_size // max(size)) if max(size) <= panel_size else panel_size / max(size)
            for size in sizes
        ]
        layout, _, failed = measure(factors, fixed_columns=fixed_columns)
        if layout is None:
            detail = budget_details(failed, suggest_downscale=False)
            if fixed_columns:
                raise ToolError(
                    f"Contact sheet cannot keep {target_columns} columns within the image budget at panel_size={panel_size}. "
                    f"{detail} Reduce panel_size, split items/backgrounds, or use overflow_policy='wrap'."
                )
            raise ToolError(
                f"Contact sheet exceeds the image budget. {detail} "
                "Reduce panel_size, split items/backgrounds or use scale='auto'."
            )
        return layout

    requested: int | float | Literal["auto"] = DEFAULT_PREVIEW_SCALE if scale is None else scale
    if isinstance(requested, float):
        if show_grid:
            raise ToolError("show_grid requires scale >= 1; omit show_grid to downscale large sources.")
        layout, reason, failed = measure(
            [requested] * len(sizes), fixed_columns=fixed_columns, requested_scale=requested,
        )
        if layout is not None:
            return layout
        if fixed_columns:
            downscaled = find_downscale(
                fixed_columns=True,
                max_percent=int(math.floor(requested * 100)) - 1,
                requested_scale=requested,
                reason=reason,
            )
            if downscaled is not None:
                return downscaled
            detail = budget_details(failed, suggest_downscale=False)
            raise ToolError(
                f"Contact sheet cannot keep {target_columns} columns within the image budget even at {MIN_SHEET_DOWNSCALE:g}x. "
                f"{detail} Reduce columns, split items/backgrounds, or use overflow_policy='wrap'."
            )
        detail = budget_details(failed, suggest_downscale=True)
        raise ToolError(
            f"Contact sheet exceeds the image budget at {_format_scale(requested)}. {detail} "
            "Split items or backgrounds, or use a smaller scale."
        )

    maximum = MAX_SHEET_SCALE if requested == "auto" else requested
    first_reason: LayoutAdjustmentReason | None = None
    last_failed: tuple[int, int, int, LayoutAdjustmentReason] | None = None
    for candidate in range(maximum, 0, -1):
        adjusted_reason = first_reason if fixed_columns and requested != "auto" and candidate < requested else None
        layout, reason, failed = measure(
            [candidate] * len(sizes),
            fixed_columns=fixed_columns,
            requested_scale=requested,
            override_reason=adjusted_reason,
        )
        if layout is None:
            if first_reason is None:
                first_reason = reason
            last_failed = failed
            continue
        if requested != "auto" and candidate < requested and not fixed_columns:
            raise ToolError(
                f"Contact sheet exceeds the image budget at {requested}x. Retry with scale={candidate} "
                f"({layout.size[0]}x{layout.size[1]}), use overflow_policy='fit_scale', or split items/backgrounds. "
                f"Limits: max_edge={CONTACT_SHEET_MAX_EDGE}, max_pixels={CONTACT_SHEET_MAX_PIXELS}."
            )
        return layout

    if fixed_columns:
        downscaled = find_downscale(
            fixed_columns=True,
            max_percent=99,
            requested_scale=requested,
            reason=first_reason,
        )
        if downscaled is not None:
            return downscaled
        detail = budget_details(last_failed, suggest_downscale=False)
        hint = "Omit show_grid to allow downscaling below 1x, or reduce columns / split items." if show_grid else (
            "Reduce columns, split items/backgrounds, or use overflow_policy='wrap'."
        )
        raise ToolError(
            f"Contact sheet cannot keep {target_columns} columns within the image budget even at "
            f"{'1x' if show_grid else f'{MIN_SHEET_DOWNSCALE:g}x'}. {detail} {hint}"
        )

    detail = budget_details(last_failed, suggest_downscale=True)
    raise ToolError(
        f"Contact sheet exceeds the image budget even at 1x. {detail} "
        "Split items or backgrounds, shorten labels, omit the grid or use smaller sources."
    )
