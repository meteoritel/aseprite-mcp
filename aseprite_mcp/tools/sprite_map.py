"""Compact character-grid editing and readback."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver import Context
from mcp.types import CallToolResult
from pydantic import Field, ValidationError

from ..core.contracts import BatchSpriteMapEdit, Byte, Character, ContractModel, FrameIndex, LayerRef, NonnegativeInt, Palette, PositiveInt, Region, SpriteLayerRule, ToolOutput, image_tool_result
from ..core.editing import compile_canvas_layers, edit_output, execute_edit_operation, execute_edit_with_data, new_project_path, parse_palette_colors
from ..core.frame_review import EditReview, FrameReview, ReviewFailure, ReviewWarning, edit_and_sample, prepare_edit_review
from ..core.image_read import is_raster_image, read_raster_rgba
from ..core.operations import run_operation
from ..core.region_read import MAX_REGION_PIXELS, check_region_budget, read_region_rgba, region_pixels
from ..core.results import EditReceipt, SpriteMap, SpriteMapReceipt, SpriteMapResult
from ..core.review_snapshots import ReviewSnapshots
from ..core.sprite_grid import compile_layered_sprite, compile_sprite_map, encode_sprite_map, parse_sprite_map
from ..core.state import anchor_created_project, prepare_filename
from ..core.workflow import build_next_steps

def _ordered_sync_palette(palettes: list[Palette]) -> list[tuple[int, int, int, int]]:
    colors: list[tuple[int, int, int, int]] = []
    seen: set[tuple[int, int, int, int]] = set()
    for mapping in palettes:
        for rgba in parse_palette_colors(mapping.values()):
            if rgba not in seen:
                seen.add(rgba)
                colors.append(rgba)
    return colors


class ReviewedMapEdit(SpriteMapReceipt):
    review: FrameReview | ReviewFailure
    warnings: list[ReviewWarning]


async def draw_sprite_maps(
    *,
    filename: str = "",
    maps: Annotated[list[BatchSpriteMapEdit], Field(min_length=1)],
    palette: Palette | None = None,
    sync_palette: bool = False,
    review: EditReview | None = None,
    ctx: Context[ReviewSnapshots] | None = None,
) -> Annotated[CallToolResult, ToolOutput[SpriteMapReceipt | ReviewedMapEdit]]:
    """Draw ordered character-grid maps across layers/frames in one atomic commit.

    For one patch, pass maps=[cel.edit] from review_frame with the same filename.
    Pass `sync_palette=True` to write the used palette colors into the project's
    stored palette in the same process. For 1px outlines, HSL/brightness
    tuning, or two-color Bayer dither fills/gradients, call `search_tools` with
    category `fx` or `native_fx`. Next: Step 3 (`review_frame`).

    Args:
        filename: Project, defaulting to the active file.
        maps: Ordered grid edits. All frames must exist. New top-level layers follow first occurrence order.
        palette: Required for maps without their own palette. A map palette replaces the shared one.
        sync_palette: Write the batch's ordered palette colors into the sprite's stored palette in the same commit (default False).
        review: Optional inline review of the saved frame. If review fails after writing, retry review_frame using the same target.
    """
    filename = prepare_filename(filename)
    cache = ctx.request_context.lifespan_context if ctx is not None else None
    prepared_review = prepare_edit_review(filename, review, cache) if review is not None else None
    frame, operation = _compile_sprite_maps(maps, palette, sync_palette)
    summary = "Sprite maps processed in order"
    if prepared_review is None:
        execution, result = await execute_edit_with_data(
            "draw_sprite_maps", operation, SpriteMapResult, filename=filename,
        )
        receipt = SpriteMapReceipt(
            filename=filename, layer_paths=execution.layer_paths, frame=frame, **result.model_dump(),
        )
        steps = build_next_steps("draw_sprite_maps", arguments={"filename": filename}, data=receipt)
        return image_tool_result(ToolOutput(summary=summary, data=receipt, next=steps), [])

    captured = {}
    async def edit(options):
        execution, result = await execute_edit_with_data(
            "draw_sprite_maps", operation, SpriteMapResult, filename=filename, review=options,
        )
        captured["result"] = result
        return execution

    execution, reviewed, images = await edit_and_sample(
        prepared_review,
        edit,
    )
    receipt = ReviewedMapEdit(
        filename=filename, frame=frame, layer_paths=execution.layer_paths,
        **captured["result"].model_dump(), review=reviewed.review, warnings=reviewed.warnings,
    )
    steps = build_next_steps("draw_sprite_maps", arguments={"review": review}, data=receipt)
    return image_tool_result(ToolOutput(summary=summary, data=receipt, next=steps), images)


def _compile_sprite_maps(
    maps: list[BatchSpriteMapEdit], palette: Palette | None, sync_palette: bool,
) -> tuple[int, dict[str, object]]:
    if not maps:
        raise ToolError("maps must contain at least one map")
    compiled = []
    errors: list[str] = []
    used_palettes: list[Palette] = []
    if palette:
        used_palettes.append(palette)
    for index, item in enumerate(maps):
        if not isinstance(item, BatchSpriteMapEdit):
            try:
                item = BatchSpriteMapEdit.model_validate(item)
            except ValidationError as exc:
                raw_layer = item.get("layer_name") if isinstance(item, dict) else None
                prefix = f"maps[{index}] (layer_name={json.dumps(raw_layer, ensure_ascii=False)})" if raw_layer is not None else f"maps[{index}]"
                errors.append(f"{prefix}: {exc}")
                continue
        effective_palette = item.palette if item.palette is not None else palette
        if effective_palette is None:
            layer_name = json.dumps(item.layer_name, ensure_ascii=False)
            errors.append(f"maps[{index}].palette (layer_name={layer_name}) is required without a shared palette")
            continue
        if item.palette:
            used_palettes.append(item.palette)
        try:
                width, height, pixels = compile_sprite_map(item.rows, effective_palette, item.transparent,
                                                           item.mirror_x, item.mirror_y, item.erase_transparent)
        except ToolError as exc:
            layer_name = json.dumps(item.layer_name, ensure_ascii=False)
            errors.append(f"maps[{index}] (layer_name={layer_name}): {exc}")
            continue
        compiled.append(dict(layer=item.layer_name, frame=item.frame_index, create=item.create_if_missing,
                             transparent_skipped=width * height - len(pixels),
                             pixels=[[item.x+x, item.y+y, *rgba] for (x,y),rgba in sorted(pixels.items())]))
    if errors:
        if len(errors) == 1:
            raise ToolError(errors[0])
        shown = errors[:8]
        extra = f"\n- ... and {len(errors) - len(shown)} more map error(s)" if len(errors) > len(shown) else ""
        raise ToolError(f"Invalid sprite maps ({len(errors)} error(s)):\n- " + "\n- ".join(shown) + extra)
    colors = _ordered_sync_palette(used_palettes) if sync_palette else []
    return compiled[0]["frame"], {"edits": compiled, "palette": colors}


async def create_layered_sprite(
    *,
    filename: str,
    rows: Annotated[list[str], Field(min_length=1)],
    palette: Palette,
    layers: Annotated[list[SpriteLayerRule], Field(min_length=1)],
    transparent: Character = ".",
    sync_palette: bool = False,
) -> ToolOutput[EditReceipt]:
    """Create one RGB frame with editable layers expanded from a composite character grid.

    Args:
        filename: Path to a new .aseprite or .ase project (absolute, or relative when ASEPRITE_MCP_WORKSPACE is configured). An omitted extension becomes .aseprite.
        rows: Equal-width composite rows, top to bottom. The rows set the canvas size.
        palette: Character-to-hex palette for composite and layer colors. Mapped colors must be opaque.
        layers: Rules listed bottom to top, each with a unique name and character mapping. A symbol may paint on several layers; its topmost mapped color must match the composite.
        transparent: Grid character to leave clear on all layers.
        sync_palette: Write the palette colors into the new sprite's stored palette (default False).
    """
    filename = new_project_path(filename)
    target = Path(filename)
    if target.exists() or target.is_symlink():
        raise ToolError(f"Project already exists: {filename}; choose a new project filename")
    rules = [layer if isinstance(layer, SpriteLayerRule) else SpriteLayerRule.model_validate(layer) for layer in layers]
    width, height, pixels_by_layer = compile_layered_sprite(rows, palette, rules, transparent)
    layer_tree = compile_canvas_layers([rule.name for rule in rules], None)
    compiled = [
        dict(layer=[rule.name], frame=1, create=True, pixels=pixels)
        for rule, pixels in zip(rules, pixels_by_layer)
    ]
    colors = _ordered_sync_palette([palette]) if sync_palette else []
    execution = await execute_edit_operation(
        "create_layered_sprite",
        {"width": width, "height": height, **layer_tree,
         "edits": compiled, "palette": colors},
        output_filename=filename,
    )
    notice = anchor_created_project(filename)
    return edit_output(f"Layered sprite created: {filename} ({notice})", filename, execution, frame=1, tool_name="create_layered_sprite")


class _MapSample(ContractModel):
    layer_path: list[str]


async def get_sprite_map(
    *,
    filename: str = "",
    layer_name: LayerRef = "",
    frame_index: FrameIndex = 1,
    region: Region | None = None,
    x: int | None = None,
    y: int | None = None,
    width: PositiveInt | None = None,
    height: PositiveInt | None = None,
    palette: Palette | None = None,
    max_colors: NonnegativeInt = 0,
    alpha_threshold: Byte = 1,
    transparent: Character = ".",
    composite: bool = False,
) -> ToolOutput[SpriteMap]:
    """Read a rectangular region back as a character-grid map.

    RGB cel reads preserve RGBA with the default settings. Also reads external
    `.png`/`.bmp`/`.webp` reference images directly in read-only mode without
    starting Aseprite or changing the active file (omit `width`/`height` to read
    the full reference image).

    Reuse rows, palette, transparent and the origin in draw_sprite_maps(maps=[...]).
    Set erase_transparent=true to round-trip removed pixels. To compare
    successive grids, pass the previous palette to keep character assignments.

    Args:
        filename: Native project (defaults to active file) or external raster reference image (.png/.bmp/.webp, read-only)
        layer_name: Explicit layer name; may be empty for composite reads or external raster images
        frame_index: Frame index starting at 1
        region: Shared rectangular region accepted by review_frame; may be passed back unchanged
        x: Left edge of the region when using flat fields (default 0)
        y: Top edge of the region when using flat fields (default 0)
        width: Region width when using flat fields (optional with height omitted to read the full external image)
        height: Region height when using flat fields (optional with width omitted to read the full external image)
        palette: Optional character -> hex colour map to reuse for the output
        max_colors: Quantise to at most this many colours (0 = no limit)
        alpha_threshold: Alpha below this becomes `transparent` (default 1)
        transparent: Character emitted for empty cells (default ".")
        composite: Read the visible flattened composite instead of a single layer
    """
    external_raster = bool(filename) and is_raster_image(filename)
    filename = prepare_filename(filename, anchor=not external_raster)
    if region is not None and not isinstance(region, Region):
        region = Region.model_validate(region)
    flat_region = {"x": x, "y": y, "width": width, "height": height}
    supplied = {name: value for name, value in flat_region.items() if value is not None}
    if region is not None and supplied:
        conflicts = [name for name, value in supplied.items() if getattr(region, name) != value]
        if conflicts:
            raise ToolError(
                "Conflicting region fields: " + ", ".join(
                    f"region.{name}={getattr(region, name)} vs {name}={supplied[name]}" for name in conflicts
                )
            )
    elif region is None:
        if (width is None) != (height is None):
            raise ToolError("Specify both width and height, or omit both to read the full image")
        if width is not None and height is not None:
            region = Region(x=x or 0, y=y or 0, width=width, height=height)
    if max_colors < 0:
        raise ToolError("max_colors must be >= 0")
    if not 0 <= alpha_threshold <= 255:
        raise ToolError("alpha_threshold must be between 0 and 255")
    if not isinstance(transparent, str) or len(transparent) != 1:
        raise ToolError(f"Invalid transparent: must be a single character, got {transparent!r}")

    _, error = parse_sprite_map([transparent], palette or {}, transparent)
    if error:
        raise ToolError(error)

    if is_raster_image(filename):
        if frame_index != 1:
            raise ToolError("External raster images only support frame_index=1")
        if layer_name:
            raise ToolError("External raster images have a single composite layer; omit layer_name")
        selected, rgba = read_raster_rgba(filename, region)
        cells = region_pixels(rgba, selected.width)
        result = encode_sprite_map(
            cells,
            frame_index=1,
            x=selected.x,
            y=selected.y,
            width=selected.width,
            height=selected.height,
            palette=palette,
            max_colors=max_colors,
            alpha_threshold=alpha_threshold,
            transparent=transparent,
            source="composite",
            layer=None,
        )
        return ToolOutput(
            summary="Read exact sprite map (read-only external image)",
            data=result,
            next=build_next_steps("get_sprite_map", arguments={"filename": filename}, data=result),
        )

    if not composite and not layer_name:
        raise ToolError("Invalid layer_name: specify an explicit layer, or composite=true")
    if region is None:
        raise ToolError("Provide region, or both width and height, for native Aseprite projects")
    check_region_budget(region, MAX_REGION_PIXELS)
    with TemporaryDirectory(prefix="aseprite-map-") as directory:
        path = Path(directory) / "grid.rgba"
        sample = await run_operation(
            "get_sprite_map",
            {"frame_index": frame_index, "layer_name": layer_name, "region": region.model_dump(),
             "composite": composite, "path": str(path)},
            _MapSample, filename=filename,
        )
        cells = region_pixels(read_region_rgba(path, region), region.width)
    result = encode_sprite_map(cells, frame_index=frame_index, x=region.x, y=region.y, width=region.width, height=region.height,
                               palette=palette, max_colors=max_colors, alpha_threshold=alpha_threshold,
                               transparent=transparent, source="composite" if composite else "cel",
                               layer=None if composite else sample.layer_path)
    return ToolOutput(
        summary="Read exact sprite map",
        data=result,
        next=build_next_steps("get_sprite_map", arguments={"filename": filename, "frame_index": frame_index}, data=result),
    )
