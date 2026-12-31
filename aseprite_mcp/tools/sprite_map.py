"""Compact character-grid editing and readback."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver import Context
from pydantic import Field

from ..core.contracts import (
    BatchSpriteMapEdit, Byte, Character, ContractModel, FrameIndex, GridRows, LayerPath, LayerRef, NextStep,
    NonEmptyStr, NonnegativeInt, Palette, Region, SpriteLayerRule, ToolOutput,
)
from ..core.editing import compile_canvas_layers, edit_output, execute_edit_operation, execute_edit_with_data, new_project_path, parse_palette_colors
from ..core.file_publication import observe_target
from ..core.frame_review import (
    EditReview, FrameReview, ReviewFailure, ReviewWarning, inline_review_steps, prepare_edit_review,
)
from ..core.image_read import is_raster_image, read_raster_rgba
from ..core.operations import run_operation
from ..core.region_read import MAX_REGION_PIXELS, check_region_budget, read_region_rgba, region_pixels
from ..core.results import EditReceipt, SpriteMap, SpriteMapReceipt, SpriteMapResult
from ..core.session import Session
from ..core.sprite_grid import compile_layered_sprite, compile_sprite_map, encode_sprite_map, check_transparent_key
from ..core.state import anchor_created_project, prepare_filename, set_active_file
from ..core.workflow import (
    edit_project_steps, edit_target_step, inspect_project_steps, next_step, reference_steps, safe_next,
)


def _layered_sprite_next(filename: str, layer_paths: list[LayerPath]) -> list[NextStep]:
    return [
        next_step(
            "review_frame",
            when="check the split composite at 1× on the target backgrounds",
            args={"filename": filename, "frame_index": 1, "preview_scale": "auto", "grid_mode": "none",
                  "thumbnail_sizes": ["native"]},
        ),
        edit_target_step(filename, 1, next(iter(layer_paths), None)),
    ]


def _sprite_map_next(filename: str, data: SpriteMap, alpha_threshold: int) -> list[NextStep]:
    region = {key: data[key] for key in ("x", "y", "width", "height")}
    if data["source"] == "cel" and not data["lossy"]:
        layer = json.dumps(data["layer"], ensure_ascii=False)
        return [
            next_step(
                "review_frame",
                when="capture cel.edit and snapshot_id before patching this layer",
                args={"filename": filename, "frame_index": data["frame"], "layer_name": data["layer"],
                      "region": region, "grid_mode": "full"},
            ),
            next_step(
                "draw_sprite_maps",
                when=f"for a known patch on layer_name={layer}, copy rows, palette, transparent, x and y; "
                     "transparent cells skip unless erase_transparent=true",
                args={"filename": filename, "frame_index": data["frame"],
                      "review": {"frame_index": data["frame"], "region": region, "grid_mode": "none"}},
                missing=("maps",),
            ),
        ]

    raster = is_raster_image(filename)
    steps = reference_steps(filename) if raster else inspect_project_steps(filename, data["frame"])
    if data["source"] == "composite" and not data["lossy"]:
        target = "project frame" if raster else "PNG"
        comparison = {
            "region": region, "palette": data["palette"], "transparent": data["transparent"],
            "alpha_threshold": alpha_threshold,
        }
        if raster:
            comparison["composite"] = True
        else:
            comparison["frame_index"] = 1
        steps.insert(0, next_step(
            "get_sprite_map",
            when=f"supply the {target} and reuse this region and palette. Compare rows for visible differences "
                 "only if both grids have lossy=false",
            args=comparison,
            missing=("filename", "frame_index") if raster else ("filename",),
        ))
    return steps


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
    frame_index: FrameIndex | None = None,
    palette: Palette | None = None,
    sync_palette: bool = False,
    review: EditReview | None = None,
    ctx: Context[Session] | None = None,
) -> ToolOutput[SpriteMapReceipt | ReviewedMapEdit]:
    """Draw grids atomically. Set frame_index at the top level or on every map.

    First pass: silhouette and large color planes with inline `review`.
    `.` skips unless `erase_transparent=true`. Per-map palettes replace the batch palette.

    Args:
        filename: Project (defaults to active). Explicit targets become active on success, including unchanged batches.
        maps: Ordered edits on existing frames. Each map needs frame_index unless shared. New layers follow first effective write.
        frame_index: Shared 1-based frame, required unless every map has its own. Per-map values override it.
        palette: Shared mapping for maps without their own palette.
        sync_palette: Save used palette colors into the project palette (default False).
        review: Inline preview; use thumbnail_sizes=["native"] for 1×. After commit retry only review_frame.
    """
    target = prepare_filename(filename, anchor=False)
    cache = ctx.request_context.lifespan_context.snapshots if ctx is not None else None
    prepared_review = prepare_edit_review(target, review, cache) if review is not None else None
    frame, operation = _compile_sprite_maps(maps, palette, sync_palette, default_frame_index=frame_index)
    execution, result = await execute_edit_with_data(
        "draw_sprite_maps", operation, SpriteMapResult, filename=target, review=prepared_review,
    )
    if filename:
        set_active_file(target)

    summary = "Sprite maps processed in order"
    reviewed = execution.inline_review
    if reviewed is None:
        receipt = SpriteMapReceipt(
            filename=target, layer_paths=execution.layer_paths, frame=frame, **result.model_dump(),
        )
        return ToolOutput(summary=summary, data=receipt, next=safe_next(edit_project_steps, target, frame))

    receipt = ReviewedMapEdit(
        filename=target, frame=frame, layer_paths=execution.layer_paths,
        **result.model_dump(), review=reviewed.review, warnings=reviewed.warnings,
    )
    assert review is not None
    edited_layer = next((
        patch.layer_path for patch in result.patches
        if patch.frame_index == review.frame_index and patch.status == "changed"
    ), None)
    return ToolOutput(
        summary=summary,
        data=receipt,
        next=safe_next(inline_review_steps, reviewed.review, review, target, edited_layer),
        pngs=reviewed.images,
    )


def _compile_sprite_maps(
    maps: list[BatchSpriteMapEdit],
    palette: Palette | None,
    sync_palette: bool,
    *,
    default_frame_index: int | None = None,
) -> tuple[int, dict[str, object]]:
    compiled = []
    errors: list[str] = []
    missing_frames: list[int] = []
    used_palettes: list[Palette] = []
    if palette:
        used_palettes.append(palette)
    for index, item in enumerate(maps):
        effective_frame = item.frame_index if item.frame_index is not None else default_frame_index
        if effective_frame is None:
            missing_frames.append(index)
        effective_palette = item.palette if item.palette is not None else palette
        try:
            width, height, pixels = compile_sprite_map(item, effective_palette)
        except ToolError as exc:
            layer_name = json.dumps(item.layer_name, ensure_ascii=False)
            frame_label = f" frame_index={effective_frame}" if effective_frame is not None else ""
            errors.append(f"maps[{index}] (layer_name={layer_name}){frame_label}: {exc}")
            continue
        if effective_frame is None:
            continue

        if item.palette:
            used_palettes.append(item.palette)
        compiled.append({
            "slice_name": item.slice_name,
            "layer": item.layer_name, "frame": effective_frame, "create": item.create_if_missing,
            "transparent_skipped": width * height - len(pixels),
            "pixels": [[item.x + x, item.y + y, *rgba] for (x, y), rgba in sorted(pixels.items())],
        })
    if missing_frames:
        shown_indices = ", ".join(f"maps[{index}]" for index in missing_frames[:8])
        remainder = f", ... (+{len(missing_frames) - 8} more)" if len(missing_frames) > 8 else ""
        errors.insert(
            0,
            f"Missing frame_index for {len(missing_frames)} map(s) ({shown_indices}{remainder}). "
            "Pass top-level frame_index or set frame_index on each map.",
        )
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
    filename: NonEmptyStr,
    rows: GridRows,
    palette: Palette,
    layers: Annotated[list[SpriteLayerRule], Field(min_length=1)],
    transparent: Character = ".",
    sync_palette: bool = False,
) -> ToolOutput[EditReceipt]:
    """Split one visible composite grid by symbol into top-level RGB layers.

    For semantic groups or overlapping parts, use create_canvas and separate draw_sprite_maps grids.

    Args:
        filename: Path to a new .aseprite or .ase project (absolute, or relative when ASEPRITE_MCP_WORKSPACE is configured). An omitted extension becomes .aseprite.
        rows: Equal-width composite rows, top to bottom. The rows set the canvas size.
        palette: Character-to-hex palette for composite and layer colors. Mapped colors must be opaque.
        layers: Rules listed bottom to top, each with a unique name and character mapping. A symbol may paint on several layers; its topmost mapped color must match the composite.
        transparent: Grid character to leave clear on all layers.
        sync_palette: Write the palette colors into the new sprite's stored palette (default False).
    """
    filename = new_project_path(filename)
    destination = observe_target(Path(filename), "filename", overwrite=False)
    width, height, pixels_by_layer = compile_layered_sprite(rows, palette, layers, transparent)
    layer_tree = compile_canvas_layers([rule.name for rule in layers], None)
    compiled = [
        dict(layer=[rule.name], frame=1, create=True, pixels=pixels)
        for rule, pixels in zip(layers, pixels_by_layer, strict=True)
    ]
    colors = _ordered_sync_palette([palette]) if sync_palette else []
    execution = await execute_edit_operation(
        "create_layered_sprite",
        {"width": width, "height": height, **layer_tree,
         "edits": compiled, "palette": colors},
        destination=destination,
    )
    notice = anchor_created_project(filename)
    return edit_output(
        f"Layered sprite created: {filename} ({notice})",
        filename,
        execution,
        frame=1,
        next_steps=safe_next(_layered_sprite_next, filename, execution.layer_paths),
    )


class _MapSample(ContractModel):
    layer_path: list[str]


async def get_sprite_map(
    *,
    filename: str = "",
    layer_name: LayerRef | None = None,
    frame_index: FrameIndex = 1,
    region: Region | None = None,
    palette: Palette | None = None,
    max_colors: NonnegativeInt = 0,
    alpha_threshold: Byte = 1,
    transparent: Character = ".",
    composite: bool = False,
) -> ToolOutput[SpriteMap]:
    """Read a rectangular region as a character-grid map (or read-only PNG/BMP/WebP).

    For PNG differences, reuse its region and palette on the project with composite=true.

    Args:
        filename: Native project (defaults to active) or read-only PNG/BMP/WebP.
        layer_name: Explicit layer path; omit for composite or external images.
        frame_index: 1-based frame index.
        region: Required for projects; omit for a full raster. Reuse review_frame.region.
        palette: Character-to-hex mapping to reuse.
        max_colors: Quantize to this many colors. Zero keeps exact colors within the grid capacity.
        alpha_threshold: Alpha below this becomes `transparent` (default 1).
        transparent: Empty-cell character (default '.').
        composite: Read flattened visible layers instead of one cel.
    """
    external_raster = bool(filename) and is_raster_image(filename)
    filename = prepare_filename(filename, anchor=not external_raster)
    if palette is not None:
        check_transparent_key(palette, transparent)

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
            summary="Read external image grid",
            data=result,
            next=safe_next(_sprite_map_next, filename, result, alpha_threshold),
        )

    if not composite and not layer_name:
        raise ToolError("Invalid layer_name: specify an explicit layer, or composite=true")
    if region is None:
        raise ToolError("Provide region for native Aseprite projects")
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
        summary="Read sprite grid",
        data=result,
        next=safe_next(_sprite_map_next, filename, result, alpha_threshold),
    )
