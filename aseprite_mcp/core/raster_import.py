"""Decode external raster inputs into pixel-verified RGBA before native import."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from mcp.server.mcpserver.exceptions import ToolError

from .contracts import Region
from .file_publication import FileCondition, read_file
from .pixel_metrics import PixelGrid, isolated_replacements

SUPPORTED_IMPORT_FORMATS = ("PNG", "BMP", "WEBP")
_RASTER_MODES = frozenset({"1", "L", "LA", "P", "PA", "RGB", "RGBA"})


@dataclass(frozen=True, slots=True)
class SourceImage:
    format: str
    mode: str
    bit_depth: int
    width: int
    height: int
    visible_pixels: int


@dataclass(frozen=True, slots=True)
class PreparedImport:
    input_file: FileCondition
    image: Image.Image
    source: SourceImage
    transforms: tuple[str, ...]
    prepared_visible_pixels: int


def _visible_pixels(image: Image.Image) -> int:
    return sum(1 for alpha in image.tobytes()[3::4] if alpha)


def _source_bit_depth(path: Path, header: bytes, image_format: str) -> int:
    if image_format == "PNG":
        if len(header) < 25 or header[:8] != b"\x89PNG\r\n\x1a\n":
            raise ToolError(f"Could not read PNG header for import image '{path}'")
        return header[24]
    if image_format == "BMP":
        if len(header) >= 30 and header[:2] == b"BM":
            bpp = int.from_bytes(header[28:30], "little")
            if bpp == 16:
                return 16
    return 8


def prepare_import_image(
    path: str,
    *,
    allowed_formats: tuple[str, ...] = SUPPORTED_IMPORT_FORMATS,
    resize_to: tuple[int, int] | None = None,
    key: tuple[int, int, int] | None = None,
    tolerance: int = 0,
    threshold: int | None = None,
    preserve_alpha: bool = True,
    remove_isolated: bool = False,
) -> PreparedImport:
    source_path = Path(path)
    source_file, content = read_file(source_path, "image_path")
    try:
        with Image.open(BytesIO(content)) as raster:
            image_format = (raster.format or "").upper()
            if image_format not in allowed_formats:
                formats_hint = "PNG" if allowed_formats == ("PNG",) else "PNG, BMP, or WebP"
                raise ToolError(
                    "Unsupported import format for pixel-verified import: "
                    f"{image_format or source_path.suffix}. Use a single-frame 8-bit {formats_hint}.",
                )
            if getattr(raster, "n_frames", 1) != 1:
                raise ToolError(
                    "Import requires a single-frame image; export one frame before importing.",
                )
            if raster.mode not in _RASTER_MODES:
                raise ToolError(
                    f"Import requires 8-bit per-channel pixel data; got mode {raster.mode}. Convert it to 8-bit RGBA first.",
                )
            bit_depth = _source_bit_depth(source_path, content[:30], image_format)
            if bit_depth > 8:
                raise ToolError(
                    f"Import requires 8-bit per-channel pixel data; got {bit_depth}-bit {image_format}. Convert it to 8-bit RGBA first.",
                )
            raw = raster.convert("RGBA")
    except ToolError:
        raise
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Could not read import image '{path}': {exc}") from exc

    raw_visible = _visible_pixels(raw)
    source = SourceImage(
        format=image_format, mode=raster.mode, bit_depth=bit_depth,
        width=raster.width, height=raster.height, visible_pixels=raw_visible,
    )
    image = raw
    transforms: list[str] = []
    if key is not None or threshold is not None:
        rgba = bytearray(image.tobytes())
        for offset in range(0, len(rgba), 4):
            alpha = rgba[offset + 3]
            matches_key = key is not None and all(abs(rgba[offset + i] - channel) <= tolerance for i, channel in enumerate(key))
            if matches_key or (threshold is not None and alpha < threshold):
                rgba[offset + 3] = 0
            elif not preserve_alpha:
                rgba[offset + 3] = 255
        image = Image.frombytes("RGBA", image.size, bytes(rgba))
        if key is not None:
            transforms.append("chroma_key")
        if threshold is not None:
            transforms.append("alpha_threshold")
            if not preserve_alpha:
                transforms.append("opaque")
    if resize_to is not None:
        image = image.resize(resize_to, Image.Resampling.NEAREST)
        transforms.append("resize")
    if remove_isolated:
        region = Region(width=image.width, height=image.height)
        grid = PixelGrid(region, image.tobytes())
        for x, y, replacement in isolated_replacements(grid, region, protect_diagonals=True):
            image.putpixel((x, y), replacement)
        transforms.append("remove_isolated")
    return PreparedImport(
        input_file=source_file, image=image, source=source, transforms=tuple(transforms),
        prepared_visible_pixels=_visible_pixels(image),
    )
