"""Pure character-grid parsing, mirrored painting and exact RGBA encoding."""

from collections import Counter
from dataclasses import dataclass
import json
from typing import Any, Dict, List
from mcp.server.mcpserver.exceptions import ToolError
from .colors import parse_hex_color
from .contracts import BatchSpriteMapEdit, Region, SpriteLayerRule
from .results import PixelChanges

_AUTO_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_MAX_GRID_DIAGNOSTICS = 5


class SpriteMapCapacityError(ToolError):
    """Exact colors do not fit the available character slots."""


def decode_sprite_map(rows, palette, transparent, region: Region) -> bytes:
    try:
        grid = parse_sprite_map(rows, palette, transparent)
    except ToolError as exc:
        raise ToolError(f"Invalid before grid: {exc}") from exc
    if (grid.width, grid.height) != (region.width, region.height):
        raise ToolError("Before grid dimensions must match the review region")
    pixels = bytearray(grid.width * grid.height * 4)
    for x, y, rgba in grid.cells:
        start = (y * grid.width + x) * 4
        pixels[start:start + 4] = bytes(rgba)
    return bytes(pixels)


def compare_region_pixels(before: bytes, after: bytes, region: Region) -> PixelChanges:
    if before == after:
        return {"changed_pixels": 0, "changed_bounds": None}
    count = 0
    left, top, right, bottom = region.width, region.height, -1, -1
    for start in range(0, max(len(before), len(after)), 4):
        old, new = before[start:start + 4], after[start:start + 4]
        # An absent cel and a fully transparent pixel have the same appearance.
        if old == new or not ((old and old[3]) or (new and new[3])):
            continue
        y, x = divmod(start // 4, region.width)
        count += 1
        left, top = min(left, x), min(top, y)
        right, bottom = max(right, x), max(bottom, y)
    if not count:
        return {"changed_pixels": 0, "changed_bounds": None}
    return {
        "changed_pixels": count,
        "changed_bounds": {"x": region.x + left, "y": region.y + top,
                           "width": right - left + 1, "height": bottom - top + 1},
    }


type RGBA = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class ParsedSpriteMap:
    width: int
    height: int
    colors: dict[str, RGBA]
    cells: list[tuple[int, int, RGBA]]


def parse_grid_palette(palette: dict[str, str], transparent: str) -> dict[str, RGBA]:
    if len(transparent) != 1:
        raise ToolError(f"transparent must be a single character, got {transparent!r}")
    colors = {}
    for char, value in palette.items():
        if len(char) != 1:
            raise ToolError(f"palette keys must be single characters, got {char!r}")
        if char == transparent:
            raise ToolError(f"palette must not contain the transparent character {transparent!r} reserved for empty cells")
        rgba = parse_hex_color(value)
        if rgba is None:
            raise ToolError(f"Invalid colour for palette[{char!r}]: {value!r}")
        colors[char] = rgba
    return colors


def _width_errors(rows: list[str]) -> list[str]:
    counts = Counter(map(len, rows))
    width, count = counts.most_common(1)[0]
    if len(counts) == 1:
        return [] if width else ["rows must be non-empty strings"]

    if count * 2 > len(rows):
        reference = f"{count} of {len(rows)} rows have {width} character(s)"
    else:
        width = len(rows[0])
        reference = f"no majority width, using rows[0] as reference ({width} character(s))"

    errors = []
    for index, row in enumerate(rows):
        if len(row) == width:
            continue
        column = min(width, len(row))
        start, stop = max(0, column - 24), min(len(row), column + 24)
        label = f"rows[{index}][{start}:{stop}] = "
        caret = " " * (len(label) + len(json.dumps(row[start:column])) - 1)
        position = "first missing cell" if len(row) < width else "grid right boundary"
        errors.append(
            f"rows must form a rectangle: {reference} but rows[{index}] has {len(row)}\n"
            f"{label}{json.dumps(row[start:stop])}\n{caret}^ column {column} ({position}, zero-based)"
        )
        if len(errors) == _MAX_GRID_DIAGNOSTICS:
            break

    remaining = len(rows) - counts[width] - len(errors)
    if remaining:
        errors.append(f"... and {remaining} more row width mismatch(es)")
    return errors


def parse_sprite_map(rows: list[str], palette: dict[str, str] | None, transparent: str) -> ParsedSpriteMap:
    """Diagnose independent grid errors before applying any mirror or erase semantics."""
    if not rows:
        raise ToolError("rows must contain at least one row")
    errors = _width_errors(rows)
    if palette is None:
        symbols = dict.fromkeys(char for row in rows for char in row if char != transparent)
        example = dict(zip(symbols, ("#8B5A2B", "#F2C48D")))
        mapping = json.dumps({"palette": example}, ensure_ascii=False)
        errors.append(
            f"Missing palette. Supply a shared top-level palette or a complete palette on this map. "
            f"Example fragment (set colors for all your symbols): {mapping}. "
            "The stored project palette does not define characters."
        )
        raise ToolError("\n".join(errors))

    try:
        colors = parse_grid_palette(palette, transparent)
    except ToolError as exc:
        raise ToolError("\n".join([*errors, str(exc)])) from exc

    cells = []
    unknown: Counter[str] = Counter()
    positions: dict[str, list[str]] = {}
    for y, row in enumerate(rows):
        for x, char in enumerate(row):
            if char == transparent:
                continue
            if char not in colors:
                unknown[char] += 1
                if len(unknown) <= _MAX_GRID_DIAGNOSTICS or char in positions:
                    samples = positions.setdefault(char, [])
                    if len(samples) < _MAX_GRID_DIAGNOSTICS:
                        samples.append(f"row {y}, column {x}")
            elif not errors and not unknown:
                cells.append((x, y, colors[char]))

    if unknown:
        for char, samples in positions.items():
            errors.append(f"Unknown character {char!r} at {', '.join(samples)} ({unknown[char]} occurrence(s))")
        keys = f"Available palette keys: {sorted(colors)}" if colors else "palette is empty"
        errors.append(
            f"{unknown.total()} unknown cell(s) across {len(unknown)} symbol(s), zero-based. "
            f"Add the missing symbols to palette or use {transparent!r} for an empty cell ({keys})."
        )
    if errors:
        raise ToolError("\n".join(errors))

    return ParsedSpriteMap(len(rows[0]), len(rows), colors, cells)


def compile_layered_sprite(rows: list[str], palette: dict[str, str], layers: list[SpriteLayerRule], transparent: str):
    grid = parse_sprite_map(rows, palette, transparent)
    stacks = {}
    for index, layer in enumerate(layers):
        for source, target in layer.mapping.items():
            if source not in palette or target not in palette:
                raise ToolError(f"layers[{index}].mapping[{source!r}] = {target!r}: both must be palette characters distinct from {transparent!r}")
            rgba = grid.colors[target]
            if rgba[3] != 255:
                raise ToolError(f"layers[{index}].mapping[{source!r}]: palette[{target!r}] must be opaque")
            stacks.setdefault(source, []).append((index, rgba))

    pixels_by_layer = [[] for _ in layers]
    for x, y, rgba in grid.cells:
        symbol = rows[y][x]
        stack = stacks.get(symbol)
        if not stack:
            raise ToolError(f"No layer mapping for {symbol!r} at row {y}, column {x}")
        if rgba[3] != 255:
            raise ToolError(f"palette[{symbol!r}] at row {y}, column {x} must be opaque")
        if stack[-1][1] != rgba:
            raise ToolError(f"Top layer mapping for {symbol!r} at row {y}, column {x} must preserve its palette colour")
        for index, colour in stack:
            pixels_by_layer[index].append([x, y, *colour])
    return grid.width, grid.height, pixels_by_layer


def _hex_of(rgba: tuple[int, int, int, int]) -> str:
    """#RRGGBB for opaque colours, #RRGGBBAA when alpha is partial."""
    r, g, b, a = rgba
    if a == 255:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"#{r:02x}{g:02x}{b:02x}{a:02x}"

def _quantise(
    colours: List[tuple[int, int, int, int]],
    counts: Dict[tuple[int, int, int, int], int],
    max_colors: int,
) -> Dict[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Map every colour to one of the `max_colors` most frequent colours.

    Keeps the most-used colours and snaps the rest to the nearest kept one
    by squared RGB distance, so an antialiased sprite reads back as a valid
    map instead of failing on colour-count overflow.
    """
    keep = sorted(colours, key=lambda c: (-counts[c], c))[:max_colors]
    mapping: Dict[tuple[int, int, int, int], tuple[int, int, int, int]] = {}
    for colour in colours:
        if colour in keep:
            mapping[colour] = colour
            continue
        nearest = min(
            keep,
            key=lambda k: (k[0] - colour[0]) ** 2
            + (k[1] - colour[1]) ** 2
            + (k[2] - colour[2]) ** 2,
        )
        mapping[colour] = nearest
    return mapping


def compile_sprite_map(item: BatchSpriteMapEdit, palette: dict[str, str] | None):
    grid = parse_sprite_map(item.rows, palette, item.transparent)
    width, height = grid.width, grid.height
    pixels = {}
    for col, row, rgba in grid.cells:
        positions = {(col, row)}
        if item.mirror_x:
            positions.add((width - 1 - col, row))
        if item.mirror_y:
            positions.add((col, height - 1 - row))
        if item.mirror_x and item.mirror_y:
            positions.add((width - 1 - col, height - 1 - row))
        for position in positions:
            if position in pixels and pixels[position] != rgba:
                raise ToolError(f"Invalid sprite map: conflicting mirrored colours at column {position[0]}, row {position[1]}")
            pixels[position] = rgba
    if item.erase_transparent:
        for row in range(height):
            for col in range(width):
                pixels.setdefault((col, row), (0, 0, 0, 0))
    return width, height, pixels


def encode_sprite_map(cells, *, frame_index, x, y, width, height, palette=None,
                      alpha_threshold=1, max_colors=0, transparent=".", source="composite", layer=None):
    char_to_rgba, rgba_to_char = {}, {}
    for char, value in (palette or {}).items():
        if len(char) != 1 or char == transparent:
            raise ToolError("Palette keys must be single characters distinct from transparent")
        rgba = parse_hex_color(value)
        if rgba is None: raise ToolError(f"Invalid colour for palette[{char!r}]: {value!r}")
        if rgba not in rgba_to_char:
            rgba_to_char[rgba]=char; char_to_rgba[char]=rgba
    is_lossy = any(0 < rgba[3] < alpha_threshold for rgba in cells.values())

    counts: Dict[tuple[int, int, int, int], int] = {}
    for rgba in cells.values():
        if rgba[3] >= alpha_threshold:
            counts[rgba] = counts.get(rgba, 0) + 1

    if max_colors > 0 and len(counts) > max_colors:
        remap = _quantise(list(counts), counts, max_colors)
        is_lossy = is_lossy or any(colour != mapped for colour, mapped in remap.items())
        cells = {
            pos: remap.get(rgba, rgba) for pos, rgba in cells.items()
        }
        counts = {}
        for rgba in cells.values():
            if rgba[3] >= alpha_threshold:
                counts[rgba] = counts.get(rgba, 0) + 1

    # Anything the caller's palette did not cover is auto-assigned from the
    # alphabet that is still free.
    free = [c for c in _AUTO_ALPHABET if c != transparent and c not in char_to_rgba]
    extra = sorted(colour for colour in counts if colour not in rgba_to_char)
    if len(extra) > len(free):
        raise SpriteMapCapacityError(f"Invalid colour count: the region uses {len(counts)} distinct "
            f"colour(s) but only {len(char_to_rgba) + len(free)} "
            f"single-character slot(s) are available — pass max_colors to "
            f"quantise, or a palette covering the colours you care about")
    for rgba, char in zip(extra, free):
        rgba_to_char[rgba] = char
        char_to_rgba[char] = rgba

    rows_out = []
    for row in range(height):
        line = []
        for col in range(width):
            rgba = cells.get((col, row), (0, 0, 0, 0))
            if rgba[3] < alpha_threshold:
                line.append(transparent)
            else:
                line.append(rgba_to_char[rgba])
        rows_out.append("".join(line))

    result: Dict[str, Any] = {
        "source": source,
        "layer": layer,
        "frame": frame_index,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "transparent": transparent,
        "palette": {char: _hex_of(char_to_rgba[char]) for char in sorted(char_to_rgba)},
        "rows": rows_out,
        "lossy": is_lossy,
    }
    # A single-character-per-column ruler only exists while the alphabet
    # lasts; past that the region is wide enough that rows are self-describing.
    if width <= len(_AUTO_ALPHABET):
        result["columns"] = _AUTO_ALPHABET[:width]

    return result
