"""MCP entry points for frame and contact-sheet review."""

import json
from pathlib import Path
import shutil
import tempfile
from typing import Annotated, Literal
import uuid

from PIL import Image
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import Field

from ..core.commands import AsepriteCommand, lua_escape
from ..core.composite import COMPOSE_FRAME
from ..core.contracts import ContractModel, FrameIndex, LayerRef, Palette, Region, ToolOutput, image_tool_result
from ..core.frame_review import (
    FrameReview, FrameReviewOptions, FrameReviewSnapshot, GridMode, PreviewMode, ReviewBackgrounds, ReviewLayers,
    prepare_frame_review, publish_preview, render_frame_review, resolve_save_preview_path,
)
from ..core.image_read import is_raster_image, read_raster_rgba
from ..core.preview_render import DEFAULT_PREVIEW_SCALE, ContactSheetItem, PreviewScale, ThumbnailSize, parse_backgrounds, render_contact_sheet
from ..core.review_snapshots import ReviewSnapshots
from ..core.state import get_review_directory, prepare_filename, resolve_filename
from ..core.workflow import build_next_steps


class ContactSheetEntry(ContractModel):
    label: str
    source: str
    frame: int
    slice_name: str | None = None
    width: int
    height: int


class ContactSheetReview(ContractModel):
    entries: list[ContactSheetEntry]
    backgrounds: list[str]
    preview_png: str
    saved_preview_png: str | None = None
    preview_scale: int
    preview_lifetime: Literal["session"] = "session"


async def review_frame(
    *,
    filename: str = "",
    frame_index: FrameIndex,
    region: Region | None = None,
    palette: Palette | None = None,
    layer_name: LayerRef | None = None,
    layer_names: ReviewLayers | None = None,
    preview_mode: PreviewMode = "composite",
    backgrounds: ReviewBackgrounds | None = None,
    preview_scale: PreviewScale = DEFAULT_PREVIEW_SCALE,
    thumbnail_sizes: list[ThumbnailSize] | None = None,
    show_grid: bool = False,
    grid_mode: GridMode = "full",
    save_preview_to: str = "",
    before: FrameReviewSnapshot | None = None,
    before_id: str | None = None,
    ctx: Context[ReviewSnapshots] | None = None,
) -> Annotated[CallToolResult, ToolOutput[FrameReview]]:
    """[Step 3: Review — requires Step 1 project or read-only external image] Render inline PNG previews and optional exact grids/diffs.

    Minimal call (skip reading $defs): {"frame_index": 1} or {"frame_index": 1, "backgrounds": ["dark", "light", "checker"], "grid_mode": "none", "preview_scale": "auto"}.
    Supports multi-background compositing (`backgrounds`, e.g. `["#303034", "#8B8B8B", "checker"]`
    or presets `dark`, `light`, `checker`, `mc_hud`, `mc_slot`, `mc_dark`) and pixel coordinate grids (`show_grid=True`).
    Use `grid_mode="none"` for lightweight visual/diff re-checks with `before_id`, and `save_preview_to` to keep
    a persistent PNG. Also supports read-only inspection of external `.png`/`.bmp`/`.webp` reference
    images without changing the active project. For side-by-side comparison across multiple files,
    frames, or slices, call `review_contact_sheet`. Next: Step 2 (iterate) or Step 4 (export).

    Args:
        filename: Native project (defaulting to the active file) or external raster image (.png/.bmp/.webp, read-only).
        frame_index: Explicit source frame, starting at 1.
        region: Sprite-global pixel rectangle; omitted reads the whole canvas.
        palette: Optional single-character colour mapping to keep characters stable. When omitted with before_id, existing colors keep their baseline characters.
        layer_name: Optional RGB image layer to read as an editable cel in the same region. Use an exact layer path when names are ambiguous.
        layer_names: RGB image layers to read in request order as cels for draw_sprite_maps. Use either layer_name or layer_names.
        preview_mode: Composite shows the visible frame. Layer shows the selected raw cels. Both starts with the composite followed by the selected cels. Layer previews require a layer selection.
        backgrounds: Optional list of 1-6 preview backgrounds ('transparent', 'checker', presets mc_hud/mc_slot/mc_dark/dark/light, or #RRGGBB). Multiple values render as one labeled horizontal strip.
        preview_scale: Integer scale 1-8 (default 8), or 'auto' to fit the preview image budget.
        thumbnail_sizes: Optional thumbnail rows below the main image. Use 'native' or a longest edge in pixels; thumbnails keep aspect ratio and only shrink.
        show_grid: Overlay a 1px pixel grid with 0-based coordinate rulers (default False).
        grid_mode: 'full' returns composite and cel edit grids (default), 'composite' omits cel edit grids, 'none' omits all grids for minimal payload visual/diff checks.
        save_preview_to: Optional persistent PNG path to also save the primary rendered preview.
        before: Inline baseline for a composite or single layer_name. Pass only filename, frame, region, map and cel from the previous data.
        before_id: Snapshot ID from this session for the same project, frame and region. Supports composite-only, subset, or reordered reviews of recorded layers.
    """
    source = resolve_filename(filename)
    filename = prepare_filename(filename, anchor=not (source and is_raster_image(source)))
    options = FrameReviewOptions(
        frame_index=frame_index, region=region, palette=palette, layer_name=layer_name, layer_names=layer_names,
        preview_mode=preview_mode, backgrounds=backgrounds, preview_scale=preview_scale, thumbnail_sizes=thumbnail_sizes,
        show_grid=show_grid, grid_mode=grid_mode, save_preview_to=save_preview_to, before=before, before_id=before_id,
    )
    cache = ctx.request_context.lifespan_context if ctx is not None else None
    rendered = await render_frame_review(prepare_frame_review(filename, options, cache))
    return image_tool_result(
        ToolOutput(
            summary="Frame review",
            data=rendered.frame,
            next=build_next_steps("review_frame", arguments={"filename": filename, "frame_index": frame_index}, data=rendered.frame),
        ),
        rendered.images,
    )


def _unique_labels(raw_labels: list[str]) -> list[str]:
    counts: dict[str, int] = {}
    for label in raw_labels:
        counts[label] = counts.get(label, 0) + 1
    seen: dict[str, int] = {}
    result: list[str] = []
    for label in raw_labels:
        if counts[label] == 1:
            result.append(label)
        else:
            seen[label] = seen.get(label, 0) + 1
            result.append(f"{label}#{seen[label]}")
    return result


async def _render_native_batch(targets: list[tuple[str, int]], staging: Path) -> list[tuple[tuple[int, int], bytes]]:
    """Render multiple (native_project_path, frame_index) entries in one Aseprite process."""
    manifest = []
    out_paths: list[Path] = []
    for index, (src, frame) in enumerate(targets):
        out = staging / f"sheet-item-{index}.png"
        out_paths.append(out)
        manifest.append({"src": Path(src).as_posix(), "frame": frame, "out": out.as_posix()})
    encoded = lua_escape(json.dumps(manifest, ensure_ascii=False))
    script = COMPOSE_FRAME + f'''
    local targets = json.decode("{encoded}")
    local opened = {{}}
    local ok, err = pcall(function()
        for _, entry in ipairs(targets) do
            local spr = opened[entry.src]
            if not spr then
                spr = app.open(entry.src)
                if not spr then error("Could not open sprite: " .. entry.src) end
                opened[entry.src] = spr
            end
            if entry.frame < 1 or entry.frame > #spr.frames then
                error("Frame index " .. entry.frame .. " out of range for " .. entry.src .. " (sprite has " .. #spr.frames .. " frames, 1-based)")
            end
            local img = compose_frame(spr, entry.frame, nil)
            img:saveAs(entry.out)
        end
    end)
    for _, spr in pairs(opened) do spr:close() end
    if not ok then error(err) end
    print("OK")
    '''
    await AsepriteCommand.execute_lua_script_checked(script)
    rendered: list[tuple[tuple[int, int], bytes]] = []
    for out in out_paths:
        if not out.is_file():
            raise ToolError("Aseprite exited successfully but wrote no contact-sheet frame")
        with Image.open(out) as image:
            rgba = image.convert("RGBA")
            rendered.append((rgba.size, rgba.tobytes()))
    return rendered


async def _render_slice_batch(source: str, frame_index: int, slice_names: list[str], staging: Path) -> list[tuple[tuple[int, int], bytes]]:
    requested = lua_escape(json.dumps(slice_names, ensure_ascii=False))
    out = staging / "slice-frame.png"
    script = COMPOSE_FRAME + f'''
    local spr = app.activeSprite
    if not spr then error("No active sprite") end
    local idx = {frame_index}
    if idx < 1 or idx > #spr.frames then error("Frame index " .. idx .. " out of range (1-based)") end
    local requested = json.decode("{requested}")
    local slices, dupes = {{}}, {{}}
    for _, slice in ipairs(spr.slices) do
        if slices[slice.name] then dupes[slice.name] = true end
        slices[slice.name] = slice
    end
    local boxes = {{}}
    for _, name in ipairs(requested) do
        if dupes[name] then error("Ambiguous slice name: " .. name) end
        local slice = slices[name]
        if not slice then error("Slice not found: " .. name) end
        local b = slice.bounds
        if not b or b.x < 0 or b.y < 0 or b.width < 1 or b.height < 1 or b.x + b.width > spr.width or b.y + b.height > spr.height then
            error("Slice outside the canvas: " .. name)
        end
        table.insert(boxes, {{b.x, b.y, b.x + b.width, b.y + b.height}})
    end
    local img = compose_frame(spr, idx, nil)
    img:saveAs("{lua_escape(out.as_posix())}")
    print("BOXES:" .. json.encode(boxes))
    '''
    stdout = await AsepriteCommand.execute_lua_script_checked(script, source)
    boxes_line = next((line.removeprefix("BOXES:") for line in stdout.splitlines() if line.startswith("BOXES:")), None)
    if boxes_line is None:
        raise ToolError("Aseprite returned incomplete slice metadata")
    boxes = json.loads(boxes_line)
    with Image.open(out) as image:
        rgba = image.convert("RGBA")
        items: list[tuple[tuple[int, int], bytes]] = []
        for box in boxes:
            cropped = rgba.crop(tuple(box))
            items.append((cropped.size, cropped.tobytes()))
        return items


async def review_contact_sheet(
    *,
    filenames: Annotated[list[str], Field(min_length=1, max_length=12)] | None = None,
    filename: str = "",
    frame_index: FrameIndex = 1,
    frame_indices: Annotated[list[FrameIndex], Field(min_length=1, max_length=16)] | None = None,
    slice_names: Annotated[list[str], Field(min_length=1, max_length=16)] | None = None,
    labels: list[str] | None = None,
    scale: Annotated[int, Field(ge=1, le=16)] = 8,
    backgrounds: Annotated[list[str], Field(min_length=1, max_length=4)] | None = None,
    show_grid: bool = False,
    columns: Annotated[int, Field(ge=1, le=12)] | None = None,
    save_preview_to: str = "",
) -> Annotated[CallToolResult, ToolOutput[ContactSheetReview]]:
    """[Step 3: Review — requires Step 1 project(s) or external images] Render a side-by-side labeled contact sheet for sprites, frames, or slices.

    Ideal for aligning proportions, palette harmony, and silhouettes across asset sets
    (e.g. character variants, animation frames, icon sets) or comparing native `.aseprite`
    assets directly next to external `.png` reference sprites across dark/light backgrounds
    in one Aseprite process and one inline image. Does not change the active file.

    Args:
        filenames: Compare 1-12 files side-by-side (may mix .aseprite/.ase and external .png/.bmp/.webp reference images). Mutually exclusive with filename/frame_indices/slice_names.
        filename: Single source project for frame_indices or slice_names mode (defaults to active file).
        frame_index: Frame number (1-based, default 1) used in filenames or slice_names mode.
        frame_indices: Compare 1-16 frames of one project side-by-side. Mutually exclusive with filenames and slice_names.
        slice_names: Compare 1-16 named slices of one project side-by-side. Mutually exclusive with filenames and frame_indices.
        labels: Optional custom labels matching the item count.
        scale: Nearest-neighbor integer scale factor, 1..16 (default 8).
        backgrounds: Optional 1-4 backgrounds ('transparent', 'checker', mc_hud/mc_slot/mc_dark/dark/light, or #RRGGBB). Multiple values stack one aligned row per background.
        show_grid: Overlay a 1px pixel grid and coordinate rulers on each panel (default False).
        columns: Maximum panels per row in single-background mode (default up to 6).
        save_preview_to: Optional persistent PNG path to also save the rendered contact sheet.
    """
    modes = sum(x is not None for x in (filenames, frame_indices, slice_names))
    if modes != 1:
        raise ToolError("Specify exactly one of filenames, frame_indices, or slice_names")
    if filenames is not None and filename:
        raise ToolError("Do not pass filename together with filenames")

    parsed_bgs = parse_backgrounds(backgrounds)
    save_target = resolve_save_preview_path(save_preview_to)

    entries_meta: list[ContactSheetEntry] = []
    sheet_items: list[ContactSheetItem] = []

    with tempfile.TemporaryDirectory(prefix="aseprite-contact-") as staging_dir:
        staging = Path(staging_dir)
        if filenames is not None:
            resolved_paths = [prepare_filename(path, anchor=False) for path in filenames]
            item_labels = labels if labels is not None else _unique_labels([Path(path).stem for path in resolved_paths])
            if len(item_labels) != len(resolved_paths):
                raise ToolError(f"labels count ({len(item_labels)}) must match filenames count ({len(resolved_paths)})")

            native_slots: list[int] = []
            native_targets: list[tuple[str, int]] = []
            sampled: list[tuple[tuple[int, int], bytes] | None] = [None] * len(resolved_paths)
            for idx, path in enumerate(resolved_paths):
                if is_raster_image(path):
                    selected_region, rgba = read_raster_rgba(path)
                    sampled[idx] = ((selected_region.width, selected_region.height), rgba)
                else:
                    native_slots.append(idx)
                    native_targets.append((path, frame_index))
            if native_targets:
                native_results = await _render_native_batch(native_targets, staging)
                for slot, result in zip(native_slots, native_results, strict=True):
                    sampled[slot] = result

            for path, label, item in zip(resolved_paths, item_labels, sampled, strict=True):
                assert item is not None
                (width, height), rgba = item
                entries_meta.append(ContactSheetEntry(
                    label=label, source=path, frame=1 if is_raster_image(path) else frame_index,
                    width=width, height=height,
                ))
                sheet_items.append(ContactSheetItem(label=label, size=(width, height), rgba=rgba))

        elif frame_indices is not None:
            source = prepare_filename(filename, anchor=False)
            item_labels = labels if labels is not None else [f"F{idx}" for idx in frame_indices]
            if len(item_labels) != len(frame_indices):
                raise ToolError(f"labels count ({len(item_labels)}) must match frame_indices count ({len(frame_indices)})")
            if is_raster_image(source):
                if any(idx != 1 for idx in frame_indices):
                    raise ToolError("External raster images only support frame_index=1")
                selected_region, rgba = read_raster_rgba(source)
                rendered_frames = [((selected_region.width, selected_region.height), rgba) for _ in frame_indices]
            else:
                rendered_frames = await _render_native_batch([(source, idx) for idx in frame_indices], staging)
            for idx, label, ((width, height), rgba) in zip(frame_indices, item_labels, rendered_frames, strict=True):
                entries_meta.append(ContactSheetEntry(label=label, source=source, frame=idx, width=width, height=height))
                sheet_items.append(ContactSheetItem(label=label, size=(width, height), rgba=rgba))

        else:
            assert slice_names is not None
            source = prepare_filename(filename, anchor=False)
            if is_raster_image(source):
                raise ToolError("slice_names requires a native .aseprite or .ase project")
            item_labels = labels if labels is not None else list(slice_names)
            if len(item_labels) != len(slice_names):
                raise ToolError(f"labels count ({len(item_labels)}) must match slice_names count ({len(slice_names)})")
            rendered_slices = await _render_slice_batch(source, frame_index, slice_names, staging)
            for name, label, ((width, height), rgba) in zip(slice_names, item_labels, rendered_slices, strict=True):
                entries_meta.append(ContactSheetEntry(
                    label=label, source=source, frame=frame_index, slice_name=name, width=width, height=height,
                ))
                sheet_items.append(ContactSheetItem(label=label, size=(width, height), rgba=rgba))

    preview = Path(get_review_directory()) / f"contact-{uuid.uuid4().hex}-{scale}x.png"
    try:
        sheet = render_contact_sheet(
            sheet_items,
            scale=scale,
            backgrounds=parsed_bgs,
            show_grid=show_grid,
            columns=columns,
        )
        sheet.save(preview)
        saved_preview: str | None = None
        if save_target is not None:
            publish_preview(preview, save_target)
            saved_preview = str(save_target)
        data = ContactSheetReview(
            entries=entries_meta,
            backgrounds=[bg.label for bg in parsed_bgs],
            preview_png=str(preview),
            saved_preview_png=saved_preview,
            preview_scale=scale,
        )
        output = ToolOutput(
            summary=f"Contact sheet rendered ({len(entries_meta)} items)",
            data=data,
            next=build_next_steps("review_contact_sheet", data=data),
        )
        return image_tool_result(output, [preview.read_bytes()])
    except BaseException:
        preview.unlink(missing_ok=True)
        raise
