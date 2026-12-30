import colorsys
from bisect import bisect_left
from pathlib import Path
from struct import iter_unpack
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..core.colors import hex_rgba, hex_rgb, relative_luminance
from ..core.contracts import ColorMapping, FrameIndex, HexColor, LayerRef, NextStep, Region, StoredPaletteColors, ToolOutput
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data, parse_palette_colors
from ..core.file_publication import existing_target
from ..core.operations import run_operation
from ..core.pixel_sample import sample_cels
from ..core.region_read import MAX_REGION_PIXELS
from ..core.results import EditReceipt, PixelEditReceipt
from ..core.state import prepare_filename
from ..core.workflow import edit_project_steps, inspect_project_steps, next_step, safe_next


def _palette_canvas_next(colors: list[str] | None = None) -> list[NextStep]:
    args = {"palette": colors} if colors is not None else {}
    return [next_step(
        "create_canvas",
        when="choose a project path and dimensions for this palette",
        args=args,
        missing=("filename", "width", "height"),
    )]

# Well-known retro/pixel-art palettes.
PALETTE_PRESETS = {
    "gameboy": ["#0F380F", "#306230", "#8BAC0F", "#9BBC0F"],
    "monochrome": ["#000000", "#FFFFFF"],
    "grayscale_4": ["#000000", "#555555", "#AAAAAA", "#FFFFFF"],
    "cga": ["#000000", "#55FFFF", "#FF55FF", "#FFFFFF"],
    "pico8": [
        "#000000", "#1D2B53", "#7E2553", "#008751",
        "#AB5236", "#5F574F", "#C2C3C7", "#FFF1E8",
        "#FF004D", "#FFA300", "#FFEC27", "#00E436",
        "#29ADFF", "#83769C", "#FF77A8", "#FFCCAA",
    ],
    "c64": [
        "#000000", "#FFFFFF", "#880000", "#AAFFEE",
        "#CC44CC", "#00CC55", "#0000AA", "#EEEE77",
        "#DD8855", "#664400", "#FF7777", "#333333",
        "#777777", "#AAFF66", "#0088FF", "#BBBBBB",
    ],
    "dawnbringer16": [
        "#140C1C", "#442434", "#30346D", "#4E4A4E",
        "#854C30", "#346524", "#D04648", "#757161",
        "#597DCE", "#D27D2C", "#8595A1", "#6DAA2C",
        "#D2AA99", "#6DC2CA", "#DAD45E", "#DEEED6",
    ],
    "dawnbringer32": [
        "#000000", "#222034", "#45283C", "#663931",
        "#8F563B", "#DF7126", "#D9A066", "#EEC39A",
        "#FBF236", "#99E550", "#6ABE30", "#37946E",
        "#4B692F", "#524B24", "#323C39", "#3F3F74",
        "#306082", "#5B6EE1", "#639BFF", "#5FCDE4",
        "#CBDBFC", "#FFFFFF", "#9BADB7", "#847E87",
        "#696A6A", "#595652", "#76428A", "#AC3232",
        "#D95763", "#D77BBA", "#8F974A", "#8A6F30",
    ],
}

PalettePreset = Literal[*PALETTE_PRESETS]


async def get_palette(filename: str = "") -> ToolOutput[list[str]]:
    """Read the sprite's stored palette in slot order as hex colors.

    For the colors actually used in a visible frame, call get_color_stats.

    Args:
        filename: Aseprite file to read (optional; defaults to the
            session's active file)
    """
    filename = prepare_filename(filename)

    colors = await run_operation("get_palette", {}, list[str], filename=filename)
    return ToolOutput(
        summary="Stored sprite palette. Use get_color_stats for colors in the visible frame.",
        data=colors,
        next=safe_next(inspect_project_steps, filename),
    )


async def set_palette(filename: str = "", *, colors: StoredPaletteColors) -> ToolOutput[EditReceipt]:
    """Set the active sprite palette using a list of hex colors.

    Tip: when creating a new canvas or submitting sprite maps, pass
    `create_canvas(palette=[...])` or `draw_sprite_maps(..., sync_palette=True)`
    to update the stored palette without a separate subprocess call.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        colors: List of hex colors (#RGB, #RGBA, #RRGGBB or #RRGGBBAA)
    """
    filename = prepare_filename(filename)

    rgba_list = parse_palette_colors(colors)
    execution = await execute_edit_operation("set_palette", {"colors": rgba_list}, filename)
    return edit_output(f"Palette set with {len(colors)} colors in {filename}", filename, execution, None)

async def remap_colors_in_cel_range(
    filename: str = "", *, layer_name: LayerRef, start_frame: FrameIndex, end_frame: FrameIndex,
    mappings: Annotated[list[ColorMapping], Field(min_length=1)], create_missing_cels: bool = False,
    source_frame_index: FrameIndex | None = None,
) -> ToolOutput[EditReceipt]:
    """Remap colors in a layer across a frame range using explicit mappings.

    Args:
        filename (str): The path to the Aseprite file (optional; defaults
            to the session's active file).
        layer_name (str): The name of the layer to remap colors in.
        start_frame (int): The start frame index to remap colors in.
        end_frame (int): The end frame index to remap colors in.
        mappings (List[dict]): The color mappings to use.
        create_missing_cels (bool, optional): Whether to create missing cels. Defaults to False.
        source_frame_index (int | None, optional): The source frame index to use for remapping. Defaults to None.
    """
    filename = prepare_filename(filename)

    parsed = []
    for m in mappings:
        src = hex_rgb(m["from"])
        dst = hex_rgb(m["to"])
        sr, sg, sb = src
        dr, dg, db = dst
        parsed.append((sr, sg, sb, dr, dg, db))

    execution = await execute_edit_operation(
        "remap_colors_in_cel_range",
        {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame,
         "mappings": parsed, "create_missing_cels": create_missing_cels, "source_frame_index": source_frame_index},
        filename,
    )
    return (
        edit_output(f"Remapped colors on '{layer_name}' frames {start_frame}-{end_frame} in {filename}", filename, execution, frame=start_frame)
    )


async def list_palette_presets() -> ToolOutput[dict[str, list[str]]]:
    """List the built-in retro palette presets with their colors.

    Returns:
        JSON object mapping preset name to its list of hex colors.
    """
    return ToolOutput(
        summary='List palette presets completed',
        data=PALETTE_PRESETS,
        next=safe_next(_palette_canvas_next),
    )


async def apply_palette_preset(filename: str = "", *, preset: PalettePreset) -> ToolOutput[EditReceipt]:
    """Set the sprite palette to a built-in retro preset.

    This only sets the palette; existing pixels keep their colors.
    Use quantize_to_palette afterwards to snap pixels to the new palette.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        preset: One of: gameboy, monochrome, grayscale_4, cga, pico8, c64,
            dawnbringer16, dawnbringer32
    """
    filename = prepare_filename(filename)

    colors = PALETTE_PRESETS[preset]
    await set_palette(filename, colors=colors)
    return edit_output(f"Palette preset '{preset}' ({len(colors)} colors) applied to {filename}", filename, None, None)


def _cool_hue_direction(hue_degrees: float) -> float:
    """Return +1 or -1 for the shortest angular path toward cool blue (~240 deg) from warm yellow (~52 deg)."""
    return 1.0 if 52.0 < hue_degrees < 240.0 else -1.0


def _distribute_ramp_lightness(
    lightness: float,
    steps: int,
    lightness_range: float,
    preserve_endpoint_contrast: bool,
) -> list[tuple[float, float]]:
    """Compute (u in [-1, 1], target_lightness) per ramp step."""
    mid = (steps - 1) / 2.0
    if not preserve_endpoint_contrast or lightness_range <= 0:
        pairs: list[tuple[float, float]] = []
        for index in range(steps):
            u = (index - mid) / mid if mid > 0 else 0.0
            nl = min(1.0, max(0.0, lightness + (u * 0.5) * lightness_range))
            pairs.append((u, nl))
        return pairs

    max_hi = max(0.0, max(lightness, 0.985) - lightness) if lightness < 1.0 else 0.0
    max_lo = max(0.0, lightness - min(lightness, 0.06)) if lightness > 0.0 else 0.0
    hi_span = min(0.5 * lightness_range, max_hi)
    lo_span = min(max_lo, lightness_range - hi_span)
    if lo_span < 0.5 * lightness_range:
        hi_span = min(max_hi, lightness_range - lo_span)

    pairs = []
    for index in range(steps):
        if hi_span <= 1e-6 and lo_span > 1e-6 and steps > 1:
            frac = index / (steps - 1)
            pairs.append((frac - 1.0, (lightness - lo_span) + frac * lo_span))
        elif lo_span <= 1e-6 and hi_span > 1e-6 and steps > 1:
            frac = index / (steps - 1)
            pairs.append((frac, lightness + frac * hi_span))
        else:
            u = (index - mid) / mid if mid > 0 else 0.0
            nl = lightness if u == 0.0 else (lightness + u * lo_span if u < 0.0 else lightness + u * hi_span)
            pairs.append((u, nl))
    return pairs


async def generate_color_ramp(
    base_color: HexColor,
    steps: Annotated[int, Field(ge=2, le=16)] = 5,
    hue_shift_degrees: float = 20,
    lightness_range: Annotated[float, Field(ge=0, le=1)] = 0.5,
    tone_mode: Literal["cool_shadow", "warm_shadow", "linear"] = "cool_shadow",
    preserve_endpoint_contrast: bool = True,
) -> ToolOutput[list[str]]:
    """Generate a shading ramp (dark to light) from a base color.

    In `cool_shadow` mode (default), shadows rotate along the shortest color-wheel
    arc toward cool blue/plum while highlights warm toward golden ivory, keeping
    chroma controlled on light/pastel colors so off-whites do not turn muddy yellow.
    Use `warm_shadow` to invert the temperature arc or `linear` for legacy direct hue rotation.

    Args:
        base_color: Hex color the ramp is built around, e.g. "#D04648" or "#F4E6D6"
        steps: Number of colors in the ramp, 2-16 (default 5)
        hue_shift_degrees: Hue rotation span across the ramp (default 20; negative flips direction)
        lightness_range: Total lightness span across the ramp, 0-1 (default 0.5)
        tone_mode: Temperature strategy: "cool_shadow" (default), "warm_shadow", or "linear"
        preserve_endpoint_contrast: Redistribute highlight/shadow headroom on very light or dark bases so endpoints stay distinct instead of clamping repeatedly to #FFFFFF or #000000 (default True)

    Returns:
        JSON array of hex colors ordered darkest to lightest.
    """
    rgb = hex_rgb(base_color)

    r, g, b = (c / 255 for c in rgb)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    base_chroma = (1.0 - abs(2.0 * l - 1.0)) * s
    lightness_steps = _distribute_ramp_lightness(l, steps, lightness_range, preserve_endpoint_contrast)

    ramp = []
    if tone_mode == "linear":
        for u, nl in lightness_steps:
            t = u * 0.5
            nh = (h - t * (hue_shift_degrees / 360)) % 1.0
            ns = min(1.0, max(0.0, s - t * 0.15))
            nr, ng, nb = colorsys.hls_to_rgb(nh, nl, ns)
            ramp.append("#{:02X}{:02X}{:02X}".format(
                round(nr * 255), round(ng * 255), round(nb * 255)))
        return ToolOutput(
            summary="Generate color ramp completed",
            data=ramp,
            next=safe_next(_palette_canvas_next, ramp),
        )

    cool_sign = _cool_hue_direction(h * 360.0)
    if tone_mode == "warm_shadow":
        cool_sign = -cool_sign
    ambient_hue = 245.0 / 360.0 if tone_mode == "cool_shadow" else 42.0 / 360.0

    for u, nl in lightness_steps:
        t = u * 0.5
        if base_chroma < 0.02:
            if hue_shift_degrees == 0:
                nh, nc = h, 0.0
            else:
                warm_neutral = (45.0 / 360.0) if tone_mode == "cool_shadow" else (230.0 / 360.0)
                cool_neutral = (230.0 / 360.0) if tone_mode == "cool_shadow" else (45.0 / 360.0)
                nh = cool_neutral if u < 0 else warm_neutral
                nc = min(0.08, abs(u) * 0.06)
        else:
            nh = (h + (-t) * cool_sign * (hue_shift_degrees / 360.0)) % 1.0
            nc = max(0.0, base_chroma * (1.0 - 0.10 * u) + (-0.04 * u if u < 0 else 0.0))

        max_c = 1.0 - abs(2.0 * nl - 1.0)
        ns = min(1.0, max(0.0, min(nc, max_c) / max_c)) if max_c > 1e-6 else 0.0
        nr, ng, nb = colorsys.hls_to_rgb(nh, nl, ns)

        if u < 0 and hue_shift_degrees > 0:
            pull = min(0.28, (-u) * (hue_shift_degrees / 60.0) * (1.0 - 0.5 * base_chroma))
            ar, ag, ab = colorsys.hls_to_rgb(ambient_hue, nl, min(0.25, ns + 0.1))
            nr = nr * (1.0 - pull) + ar * pull
            ng = ng * (1.0 - pull) + ag * pull
            nb = nb * (1.0 - pull) + ab * pull

        ramp.append("#{:02X}{:02X}{:02X}".format(
            round(nr * 255), round(ng * 255), round(nb * 255)))
    return ToolOutput(
        summary="Generate color ramp completed",
        data=ramp,
        next=safe_next(_palette_canvas_next, ramp),
    )


def _luminance_mapping(frames: list[bytes], target: set[tuple[int, int, int]]) -> list[tuple[int, ...]]:
    solid = set()
    translucent = set()
    for rgba in frames:
        for red, green, blue, alpha in iter_unpack("BBBB", rgba):
            if alpha == 255:
                solid.add((red, green, blue))
            elif alpha > 0:
                translucent.add((red, green, blue))

    def order(color):
        return relative_luminance(*color), color

    source_colors = sorted(solid or translucent, key=order)
    target_colors = sorted(target, key=order)
    source_count, target_count = len(source_colors), len(target_colors)
    if source_count == 1:
        mapped = {source_colors[0]: target_colors[(target_count - 1) // 2]}
    else:
        mapped = {}
        for rank, color in enumerate(source_colors):
            index, remainder = divmod(rank * (target_count - 1), source_count - 1)
            if remainder * 2 > source_count - 1:
                index += 1
            mapped[color] = target_colors[index]

    if solid:
        levels = [relative_luminance(*color) for color in source_colors]
        for color in translucent - solid:
            level = relative_luminance(*color)
            upper = bisect_left(levels, level)
            index = min(upper, len(levels) - 1)
            if upper > 0 and (upper == len(levels) or level - levels[upper - 1] <= levels[upper] - level):
                index = bisect_left(levels, levels[upper - 1])
            mapped[color] = mapped[source_colors[index]]
    return [(*source, *replacement) for source, replacement in sorted(mapped.items()) if source != replacement]


async def recolor_by_luminance(
    filename: str = "",
    *,
    layer_name: LayerRef,
    target_palette: StoredPaletteColors,
    start_frame: FrameIndex = 1,
    end_frame: FrameIndex | None = None,
    region: Region | None = None,
) -> ToolOutput[PixelEditReceipt]:
    """Recolor an RGB image layer using a consistent luminance rank across selected frames.

    Args:
        filename: Native project, defaulting to the active file.
        layer_name: Existing leaf image layer or exact path segments.
        target_palette: Target RGB colors, such as the list from generate_color_ramp.
        start_frame: First frame, starting at 1.
        end_frame: Final frame inclusive. Omit for the final frame.
        region: Canvas-coordinate rectangle, defaulting to the canvas. Pixels and alpha outside the RGB mapping are preserved.
    """
    target = set()
    for color in target_palette:
        rgba = hex_rgba(color)
        if rgba[3] != 255:
            raise ToolError(f"target_palette must contain opaque RGB colors: {color!r}")
        target.add(rgba[:3])
    filename = prepare_filename(filename)
    destination = existing_target(Path(filename))
    sampled = await sample_cels(filename, layer_name, start_frame, end_frame, region, max_pixels=MAX_REGION_PIXELS)
    mappings = _luminance_mapping(list(sampled.frames.values()), target)
    count = 0
    if mappings:
        _, count = await execute_edit_with_data("recolor_by_luminance", {
            "layer_name": sampled.layer_name, "region": sampled.region.model_dump(), "mappings": mappings,
            "start_frame": start_frame, "end_frame": end_frame,
        }, int, filename=filename, destination=destination)
    return ToolOutput(
        summary=f"Recolored {count} pixels by luminance",
        data=PixelEditReceipt(filename=filename, layer_paths=[sampled.layer_name], frame=start_frame, changed_pixels=count),
        next=safe_next(edit_project_steps, filename, start_frame),
    )


async def quantize_to_palette(
    filename: str = "",
    layer_name: LayerRef | None = None,
    start_frame: FrameIndex = 1,
    end_frame: FrameIndex | None = None,
) -> ToolOutput[EditReceipt]:
    """Snap every pixel to the nearest color in the sprite's palette.

    Walks the chosen cels and maps visible RGB to the closest palette color
    by Redmean distance, preserving alpha. Run after apply_palette_preset
    or set_palette to make existing art conform to the palette.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        layer_name: Image layer to quantize. Omit for all top-level image layers.
        start_frame: First frame to process (default 1)
        end_frame: Last frame, inclusive. Omit for the final frame.
    """
    filename = prepare_filename(filename)

    execution, count = await execute_edit_with_data(
        "quantize_to_palette", {"layer_name": layer_name, "start_frame": start_frame, "end_frame": end_frame}, int, filename=filename,
    )
    return edit_output(f"Quantized {count} pixels to the palette in {filename}", filename, execution, frame=start_frame)


async def set_color_mode(
    filename: str = "", *, mode: Literal["rgb", "grayscale", "indexed"],
) -> ToolOutput[EditReceipt]:
    """Convert the sprite's color mode.

    Args:
        filename: Aseprite file to modify (optional; defaults to the
            session's active file)
        mode: "rgb", "grayscale", or "indexed"
    """
    filename = prepare_filename(filename)

    execution = await execute_edit_operation("set_color_mode", {"mode": mode}, filename)
    return edit_output(f"Color mode set to {mode} in {filename}", filename, execution, None)
