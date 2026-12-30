"""Losslessly re-encode staged PNG exports as indexed PNG-3 files."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import struct
from typing import Literal
import zlib

from PIL import Image, UnidentifiedImageError
from mcp.server.mcpserver.exceptions import ToolError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
COLOR_INTERPRETATION_CHUNKS = (b"iCCP", b"sRGB", b"gAMA", b"cHRM")
MAX_PALETTE_ENTRIES = 256

type PngEncoding = Literal["default", "auto", "indexed"]


@dataclass(frozen=True, slots=True)
class PngEncodingResult:
    encoding: str
    applied: bool
    palette_entries: int | None
    bit_depth: int | None
    baseline_bytes: int
    final_bytes: int
    candidate_bytes: int | None = None
    kept_reason: str | None = None


def _read_metadata_chunks(raw: bytes) -> list[tuple[bytes, bytes]]:
    if not raw.startswith(PNG_SIGNATURE):
        raise ToolError("Staged PNG is not a valid PNG file")
    cursor = len(PNG_SIGNATURE)
    chunks: list[tuple[bytes, bytes]] = []
    while cursor + 8 <= len(raw):
        length, chunk_type = struct.unpack_from(">I4s", raw, cursor)
        cursor += 8
        data = raw[cursor:cursor + length]
        cursor += length + 4
        if chunk_type == b"IEND":
            break
        if chunk_type in COLOR_INTERPRETATION_CHUNKS:
            chunks.append((chunk_type, data))
    return chunks


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _indexed_rgba(image: Image.Image) -> Image.Image:
    # A single palette entry represents all fully transparent colors.
    rgba = image.convert("RGBA")
    transparent = rgba.getchannel("A").point([255] + [0] * 255)
    rgba.paste((0, 0, 0, 0), mask=transparent)
    return rgba


def matches_png(content: bytes, candidate: Image.Image, encoding: PngEncoding) -> bool:
    """Compare decoded pixels without re-encoding or modifying either input."""
    with Image.open(BytesIO(content)) as existing:
        if existing.format != "PNG" or existing.n_frames != 1 or existing.size != candidate.size:
            return False
        # Auto may have kept RGBA. Only an existing indexed PNG warrants normalization.
        if existing.mode == "P" and encoding != "default":
            expected = _indexed_rgba(candidate)
        else:
            expected = candidate.convert("RGBA")
        return existing.convert("RGBA").tobytes() == expected.tobytes()


def _palette(rgba: Image.Image, encoding: PngEncoding) -> list[tuple[int, int, int, int]]:
    colors = set(struct.iter_unpack("4B", rgba.tobytes()))
    entries = [pixel for pixel in colors if pixel[3] == 0]
    entries.extend(sorted(pixel for pixel in colors if 0 < pixel[3] < 255))
    entries.extend(sorted(pixel for pixel in colors if pixel[3] == 255))
    count = len(entries)
    if encoding == "indexed" and count > MAX_PALETTE_ENTRIES:
        raise ToolError(
            f"Cannot encode PNG losslessly as indexed: the image has {count} distinct RGBA entries, "
            f"exceeding the {MAX_PALETTE_ENTRIES}-entry PNG-3 palette limit. "
            "Use png_encoding='auto' or 'default' to keep the RGBA output.",
        )
    return entries


def require_indexable(image: Image.Image) -> None:
    _palette(_indexed_rgba(image), "indexed")


def _bit_depth(entries: int) -> int:
    if entries <= 2:
        return 1
    if entries <= 4:
        return 2
    if entries <= 16:
        return 4
    return 8


def _scanlines(rgba: Image.Image, entries: list[tuple[int, int, int, int]], bit_depth: int) -> bytes:
    mapping = {color: index for index, color in enumerate(entries)}
    index_bytes = rgba.tobytes()
    width, height = rgba.size
    stride = width * 4
    scanlines = bytearray()
    per_byte = 8 // bit_depth
    for y in range(height):
        scanlines.append(0)
        row: list[int] = []
        base = y * stride
        for x in range(width):
            offset = base + x * 4
            pixel = struct.unpack_from("4B", index_bytes, offset)
            row.append(mapping[pixel])
        if bit_depth == 8:
            scanlines.extend(row)
        else:
            for start in range(0, width, per_byte):
                packed = 0
                for position in range(per_byte):
                    index = start + position
                    if index < width:
                        packed |= row[index] << (8 - bit_depth * (position + 1))
                scanlines.append(packed)
    return bytes(scanlines)


def _indexed_png(
    rgba: Image.Image,
    entries: list[tuple[int, int, int, int]],
    bit_depth: int,
    metadata: list[tuple[bytes, bytes]],
) -> bytes:
    width, height = rgba.size
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, 3, 0, 0, 0)
    parts = [PNG_SIGNATURE, _chunk(b"IHDR", ihdr)]
    parts.extend(_chunk(chunk_type, data) for chunk_type, data in metadata)
    parts.append(_chunk(b"PLTE", bytes(channel for r, g, b, _ in entries for channel in (r, g, b))))
    alphas = [alpha for *_, alpha in entries]
    while alphas and alphas[-1] == 255:
        alphas.pop()
    if alphas:
        parts.append(_chunk(b"tRNS", bytes(alphas)))
    parts.append(_chunk(b"IDAT", zlib.compress(_scanlines(rgba, entries, bit_depth), 9)))
    parts.append(_chunk(b"IEND", b""))
    return b"".join(parts)


def apply_png_encoding(path: Path, encoding: PngEncoding) -> PngEncodingResult:
    """Apply the requested lossless PNG encoding to one staged PNG file."""
    if encoding not in ("default", "auto", "indexed"):
        raise ToolError(f"Unsupported png_encoding '{encoding}': use default, auto or indexed")
    try:
        baseline = path.read_bytes()
    except OSError as exc:
        raise ToolError(f"Could not read staged PNG '{path}': {exc}") from exc
    if encoding == "default":
        return PngEncodingResult(encoding, False, None, None, len(baseline), len(baseline))
    try:
        with Image.open(path) as image:
            rgba = _indexed_rgba(image)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ToolError(f"Could not read staged PNG '{path}': {exc}") from exc
    metadata = _read_metadata_chunks(baseline)
    entries = _palette(rgba, encoding)
    count = len(entries)
    if count > MAX_PALETTE_ENTRIES:
        return PngEncodingResult(encoding, False, count, None, len(baseline), len(baseline), kept_reason="over-256")
    bit_depth = _bit_depth(count)
    candidate = _indexed_png(rgba, entries, bit_depth, metadata)
    if encoding == "auto" and len(candidate) >= len(baseline):
        return PngEncodingResult(
            encoding, False, count, bit_depth, len(baseline), len(baseline), len(candidate), kept_reason="not-smaller",
        )
    try:
        path.write_bytes(candidate)
    except OSError as exc:
        raise ToolError(f"Could not write indexed PNG '{path}': {exc}") from exc
    return PngEncodingResult(encoding, True, count, bit_depth, len(baseline), len(candidate), len(candidate))


def describe_png_encoding(result: PngEncodingResult) -> str:
    """Render a concise receipt note for non-default PNG encoding results."""
    if result.encoding == "default":
        return ""
    if result.applied:
        return (
            f"png_encoding={result.encoding}: indexed {result.palette_entries} entries at {result.bit_depth}-bit, "
            f"{result.baseline_bytes} -> {result.final_bytes} bytes"
        )
    if result.kept_reason == "over-256":
        return (
            f"png_encoding={result.encoding}: kept baseline PNG, "
            f"{result.palette_entries} entries exceed the {MAX_PALETTE_ENTRIES}-entry palette limit"
        )
    return (
        f"png_encoding={result.encoding}: kept baseline PNG, indexed {result.palette_entries} entries at "
        f"{result.bit_depth}-bit would be {result.candidate_bytes} bytes (baseline {result.baseline_bytes} bytes)"
    )
