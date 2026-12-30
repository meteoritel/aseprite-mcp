"""Shared preview backgrounds, label fonts and bounded comparison sheets."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from typing import Annotated

from fontTools.ttLib import TTFont
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image, ImageDraw, ImageFont
from pydantic import Field

from .colors import parse_hex_color
from .fonts import FontError, TrueTypeFont, load_font
from .ui_panel import render_bevel_panel_image

AUTO_PREVIEW_MAX_EDGE = 1152
AUTO_PREVIEW_MAX_PIXELS = 1_048_576
BACKGROUND_PRESETS: dict[str, tuple[int, int, int, int]] = {
    "mc_hud": (0x30, 0x30, 0x34, 255),
    "mc_slot": (0x8B, 0x8B, 0x8B, 255),
    "mc_dark": (0x0E, 0x16, 0x1C, 255),
    "dark": (0x18, 0x18, 0x1B, 255),
    "light": (0xF0, 0xF0, 0xF0, 255),
    "white": (0xFF, 0xFF, 0xFF, 255),
    "black": (0x00, 0x00, 0x00, 255),
}

CHROME_BG = (24, 26, 30, 255)
CHROME_HEADER = (34, 37, 43, 255)
CHROME_TEXT = (224, 228, 234, 255)


@dataclass(frozen=True, slots=True)
class ParsedBackground:
    label: str
    kind: str  # "transparent" | "checker" | "solid" | "slot_frame"
    rgba: tuple[int, int, int, int] | None = None

    def image(self, width: int, height: int, tile: int = 12) -> Image.Image:
        if self.kind == "checker":
            return checker_image(width, height, tile)
        if self.kind == "slot_frame":
            bevel = max(1, min(tile // 2 if tile >= 2 else 1, width // 4, height // 4))
            if width >= 2 * bevel and height >= 2 * bevel:
                return render_bevel_panel_image(width, height, preset="mc_slot", bevel_width=bevel)
            return Image.new("RGBA", (width, height), BACKGROUND_PRESETS["mc_slot"])
        return Image.new("RGBA", (width, height), self.rgba)

    def slot_frame_for_art(self, art_width: int, art_height: int, scale: int) -> Image.Image:
        """Render a pixel-authentic 1-texel recessed MC inventory slot around art_width x art_height."""
        slot = render_bevel_panel_image(art_width + 2, art_height + 2, preset="mc_slot")
        if scale <= 1:
            return slot
        return slot.resize((slot.width * scale, slot.height * scale), Image.Resampling.NEAREST)


def parse_background(spec: str) -> ParsedBackground:
    key = spec.strip().lower()
    if key == "transparent":
        return ParsedBackground(label="transparent", kind="transparent")
    if key == "checker":
        return ParsedBackground(label="checker", kind="checker")
    if key == "mc_slot_frame":
        return ParsedBackground(label="mc_slot_frame", kind="slot_frame", rgba=BACKGROUND_PRESETS["mc_slot"])
    if key in BACKGROUND_PRESETS:
        return ParsedBackground(label=key, kind="solid", rgba=BACKGROUND_PRESETS[key])
    rgba = parse_hex_color(spec)
    if rgba is not None:
        r, g, b, a = rgba
        label = f"#{r:02X}{g:02X}{b:02X}" if a == 255 else f"#{r:02X}{g:02X}{b:02X}{a:02X}"
        return ParsedBackground(label=label, kind="solid", rgba=rgba)
    presets = ", ".join(sorted((*BACKGROUND_PRESETS, "mc_slot_frame")))
    raise ToolError(
        f"Invalid background {spec!r}. Use 'transparent', 'checker', a preset ({presets}), "
        "or a hex color like '#303034'."
    )


def parse_backgrounds(specs: list[str] | None) -> list[ParsedBackground]:
    if not specs:
        return [ParsedBackground(label="transparent", kind="transparent")]
    return [parse_background(item) for item in specs]


def checker_image(width: int, height: int, tile: int) -> Image.Image:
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


LabelScale = Annotated[float, Field(ge=0.75, le=3)]
PAD = 8


@dataclass(frozen=True, slots=True)
class SheetText:
    font: ImageFont.FreeTypeFont
    face: TrueTypeFont | None
    characters: set[str]
    _widths: dict[str, int] = field(default_factory=dict, init=False, repr=False, compare=False)

    @classmethod
    def load(cls, name: str | None, scale: float, labels: Sequence[str] = ()) -> "SheetText":
        size = round(16 * scale)
        characters = set("".join(labels))
        if name is None:
            return cls(ImageFont.load_default(size=size), None, characters)
        try:
            face = load_font(name)
            if not isinstance(face, TrueTypeFont):
                raise ToolError("label_font requires a TrueType or OpenType font")
            return cls(face.open(size), face, characters)
        except FontError as exc:
            raise ToolError(f"Invalid label_font: {exc}") from exc

    @property
    def missing(self) -> str:
        text = "".join(self.characters)
        if self.face is not None:
            try:
                missing = self.face.missing_characters(text)
            except FontError as exc:
                raise ToolError(f"Invalid label_font: {exc}") from exc
        elif text.isascii():
            return ""
        else:
            with TTFont(BytesIO(self.font.font_bytes), lazy=True) as face:
                cmap = face.getBestCmap()
                missing = {letter for letter in text if ord(letter) not in cmap}
        return "".join(sorted(missing))

    @property
    def height(self) -> int:
        return sum(self.font.getmetrics()) + PAD

    def width(self, text: str) -> int:
        if text not in self._widths:
            self._widths[text] = round(self.font.getlength(text)) + 2 * PAD
        return self._widths[text]

    def draw(self, image: Image.Image, x: int, y: int, w: int, h: int, text: str) -> None:
        draw = ImageDraw.Draw(image)
        draw.rectangle((x, y, x + w - 1, y + h - 1), fill=CHROME_HEADER)
        font = self.font
        needed = self.width(text)
        if needed > w:
            font = font.font_variant(size=max(10, int(font.size * (w - PAD) / needed)))
            if font.getlength(text) > w - PAD:
                while text and font.getlength(text + "...") > w - PAD:
                    text = text[:-1]
                text += "..."
        self.characters.update(text)
        draw.text((x + w // 2, y + h // 2), text, font=font, fill=CHROME_TEXT, anchor="mm")


def sheet_pages(
    title: str, text: SheetText, count: int, *, left: int, top: int, col_pitch: int, row_pitch: int,
    columns: int, rows: int,
) -> Iterator[tuple[Image.Image, range, int]]:
    """Fit complete cells within both the edge and area budgets."""
    max_width = min(AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS // (top + row_pitch))
    columns = min(count, columns, (max_width - left) // col_pitch)
    width = min(max_width, max(left + columns * col_pitch, text.width(title) + 2 * PAD))
    max_height = min(AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS // width)
    rows = min(rows, (max_height - top) // row_pitch)
    if columns < 1 or rows < 1:
        raise ToolError("Review grid exceeds preview budget. Choose a smaller label_scale or fewer views.")
    capacity = rows * columns
    for start in range(0, count, capacity):
        group = range(start, min(count, start + capacity))
        height = top + ((len(group) + columns - 1) // columns) * row_pitch
        sheet = Image.new("RGBA", (width, height), CHROME_BG)
        heading = title if count <= capacity else f"{title}   Page {start // capacity + 1}"
        text.draw(sheet, PAD, PAD, width - 2 * PAD, text.height, heading)
        yield sheet, group, columns


@dataclass(frozen=True, slots=True)
class GridTilePlacement:
    row: int
    column: int
    x: int
    y: int
    width: int
    height: int


def grid_pages_with_placements(
    title: str, columns: Sequence[str], rows: Sequence[str], text: SheetText,
    panel: Callable[[int, int, int], Image.Image], *, preferred: int = 192,
) -> Iterator[tuple[Image.Image, range, int, list[GridTilePlacement]]]:
    left = max((text.width(label) for label in rows), default=0) + 2 * PAD
    top = 2 * text.height + 3 * PAD
    edge = min(preferred, (AUTO_PREVIEW_MAX_EDGE - top) // len(rows) - PAD)
    cell_width = max(edge, min(max(map(text.width, columns)), 360))
    for sheet, group, _ in sheet_pages(
        title, text, len(columns), left=left, top=top, col_pitch=cell_width + PAD,
        row_pitch=len(rows) * (edge + PAD), columns=len(columns), rows=1,
    ):
        for row, label in enumerate(rows):
            text.draw(sheet, PAD, top + row * (edge + PAD), left - 2 * PAD, edge, label)
        placements: list[GridTilePlacement] = []
        for position, column in enumerate(group):
            x = left + position * (cell_width + PAD)
            text.draw(sheet, x, top - text.height - PAD, cell_width, text.height, columns[column])
            for row in range(len(rows)):
                tile = panel(row, column, edge)
                tile_x = x + (cell_width - edge) // 2
                tile_y = top + row * (edge + PAD)
                sheet.paste(tile, (tile_x, tile_y))
                placements.append(GridTilePlacement(row, column, tile_x, tile_y, edge, edge))
        yield sheet, group, edge, placements


def grid_pages(
    title: str, columns: Sequence[str], rows: Sequence[str], text: SheetText,
    panel: Callable[[int, int, int], Image.Image], *, preferred: int = 192,
) -> Iterator[tuple[Image.Image, range, int]]:
    for sheet, group, edge, _ in grid_pages_with_placements(
        title, columns, rows, text, panel, preferred=preferred,
    ):
        yield sheet, group, edge
