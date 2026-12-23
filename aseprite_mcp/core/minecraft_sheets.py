"""Measured English labels and bounded comparison sheets for Minecraft previews."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Annotated

from fontTools.ttLib import TTFont
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image, ImageDraw, ImageFont
from pydantic import Field

from .fonts import FontError, TrueTypeFont, load_font
from .preview_render import AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS, _CHROME_BG, _CHROME_HEADER, _CHROME_TEXT

LabelScale = Annotated[float, Field(ge=0.75, le=3)]
PAD = 8


@dataclass(frozen=True, slots=True)
class SheetText:
    font: ImageFont.FreeTypeFont
    missing: str = ""

    @classmethod
    def load(cls, name: str | None, scale: float, labels: Sequence[str] = ()) -> "SheetText":
        size = round(16 * scale)
        text = "".join(labels)
        if name is None:
            font = ImageFont.load_default(size=size)
            missing = set()
            if not text.isascii():
                with TTFont(BytesIO(font.font_bytes), lazy=True) as face:
                    cmap = face.getBestCmap()
                    missing = {letter for letter in text if ord(letter) not in cmap}
        else:
            try:
                face = load_font(name)
                if not isinstance(face, TrueTypeFont):
                    raise ToolError("label_font requires a TrueType or OpenType font")
                font = face.open(size)
                missing = face.missing_characters(text)
            except FontError as exc:
                raise ToolError(f"Invalid label_font: {exc}") from exc
        return cls(font, "".join(sorted(missing)))

    @property
    def height(self) -> int:
        return sum(self.font.getmetrics()) + PAD

    def width(self, text: str) -> int:
        return round(self.font.getlength(text)) + 2 * PAD

    def draw(self, image: Image.Image, x: int, y: int, w: int, h: int, text: str) -> None:
        draw = ImageDraw.Draw(image)
        draw.rectangle((x, y, x + w - 1, y + h - 1), fill=_CHROME_HEADER)
        font = self.font
        needed = self.width(text)
        if needed > w:
            font = font.font_variant(size=max(10, int(font.size * (w - PAD) / needed)))
        if font.getlength(text) > w - PAD:
            while text and font.getlength(text + "...") > w - PAD:
                text = text[:-1]
            text += "..."
        draw.text((x + w // 2, y + h // 2), text, font=font, fill=_CHROME_TEXT, anchor="mm")


def fits_page(width: int, height: int) -> bool:
    return max(width, height) <= AUTO_PREVIEW_MAX_EDGE and width * height <= AUTO_PREVIEW_MAX_PIXELS


def grid_pages(
    title: str, columns: Sequence[str], rows: Sequence[str], text: SheetText,
    panel: Callable[[int, int, int], Image.Image], *, preferred: int = 192,
) -> Iterator[tuple[Image.Image, range, int]]:
    left = max((text.width(label) for label in rows), default=0) + 2 * PAD
    top = 2 * text.height + 3 * PAD
    edge = min(preferred, (AUTO_PREVIEW_MAX_EDGE - top) // len(rows) - PAD)
    cell_width = max(edge, min(max(map(text.width, columns)), 360))
    height = top + len(rows) * (edge + PAD)
    max_width = min(AUTO_PREVIEW_MAX_EDGE, AUTO_PREVIEW_MAX_PIXELS // height)
    count = max(1, (max_width - left) // (cell_width + PAD))
    if not fits_page(left + cell_width + PAD, height):
        raise ToolError("Review grid exceeds preview budget. Choose a smaller label_scale or fewer views.")
    for start in range(0, len(columns), count):
        group = range(start, min(len(columns), start + count))
        width = min(max_width, max(left + len(group) * (cell_width + PAD), text.width(title) + 2 * PAD))
        sheet = Image.new("RGBA", (width, height), _CHROME_BG)
        heading = title if count >= len(columns) else f"{title}   Page {start // count + 1}"
        text.draw(sheet, PAD, PAD, width - 2 * PAD, text.height, heading)
        for row, label in enumerate(rows):
            text.draw(sheet, PAD, top + row * (edge + PAD), left - 2 * PAD, edge, label)
        for position, column in enumerate(group):
            x = left + position * (cell_width + PAD)
            text.draw(sheet, x, top - text.height - PAD, cell_width, text.height, columns[column])
            for row in range(len(rows)):
                tile = panel(row, column, edge)
                sheet.paste(tile, (x + (cell_width - edge) // 2, top + row * (edge + PAD)))
        yield sheet, group, edge
