"""MCP entry points for frame and contact-sheet review."""

from dataclasses import dataclass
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

from ..core.contracts import (
    CONTACT_SHEET_FILE_PATHS, CONTACT_SHEET_SOURCE,
    ContractModel, FrameIndex, LayerRef, Palette, Region, ToolOutput, image_tool_result,
)
from ..core.frame_review import (
    DiagnosticViews, FrameReview, FrameReviewOptions, FrameReviewSnapshot, GridMode, PreviewMode, ReviewBackgrounds, ReviewLayers,
    prepare_frame_review, publish_preview, render_frame_review, resolve_save_preview_path,
)
from ..core.gif import is_gif, open_gif
from ..core.image_read import is_raster_image, read_raster_rgba
from ..core.operations import run_operation
from ..core.preview_render import (
    AUTO_PREVIEW_MAX_PIXELS, DEFAULT_PREVIEW_SCALE, ContactSheetItem, PreviewScale, ThumbnailSize,
    parse_backgrounds, render_contact_sheet,
)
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
    diagnostic_views: DiagnosticViews | None = None,
    tile_preview: bool = False,
    show_grid: bool = False,
    grid_mode: GridMode = "full",
    save_preview_to: str = "",
    before: FrameReviewSnapshot | None = None,
    before_id: str | None = None,
    ctx: Context[ReviewSnapshots] | None = None,
) -> Annotated[CallToolResult, ToolOutput[FrameReview]]:
    """Render inline PNG previews and optional exact grids/diffs.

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
        layer_names: RGB image layers to read in request order as cels for draw_sprite_maps.
        preview_mode: Composite shows the visible frame. Layer shows the selected raw cels. Both starts with the composite followed by the selected cels. Layer previews require a layer selection.
        backgrounds: Optional list of 1-6 preview backgrounds ('transparent', 'checker', presets mc_hud/mc_slot/mc_dark/dark/light, or #RRGGBB). Multiple values render as one labeled horizontal strip.
        preview_scale: Integer scale 1-8 (default 8), or 'auto' to fit the preview image budget.
        thumbnail_sizes: Optional thumbnail rows below the main image. Use 'native' or a longest edge in pixels; thumbnails keep aspect ratio and only shrink.
        diagnostic_views: Optional silhouette and grayscale views of each selected preview target, in request order after the color previews.
        tile_preview: Append a seamless 3x3 repeat of each selected preview target using the first background. Use preview_scale='auto' to fit it within the image budget.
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
        diagnostic_views=diagnostic_views, tile_preview=tile_preview,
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
        manifest.append({"source": src, "frame": frame, "path": str(out)})
    await run_operation("render_contact_frames", {"targets": manifest}, Literal[True])
    rendered: list[tuple[tuple[int, int], bytes]] = []
    for out in out_paths:
        if not out.is_file():
            raise ToolError("Aseprite exited successfully but wrote no contact-sheet frame")
        with Image.open(out) as image:
            rgba = image.convert("RGBA")
            rendered.append((rgba.size, rgba.tobytes()))
    return rendered


async def _render_slice_batch(source: str, frame_index: int, slice_names: list[str], staging: Path) -> list[tuple[tuple[int, int], bytes]]:
    out = staging / "slice-frame.png"
    boxes = await run_operation(
        "render_contact_slices", {"frame_index": frame_index, "names": slice_names, "path": str(out)},
        list[tuple[int, int, int, int]], filename=source,
    )
    if len(boxes) != len(slice_names) or not out.is_file():
        raise ToolError("Aseprite returned incomplete slice previews")
    with Image.open(out) as image:
        rgba = image.convert("RGBA")
        items: list[tuple[tuple[int, int], bytes]] = []
        for box in boxes:
            cropped = rgba.crop(tuple(box))
            items.append((cropped.size, cropped.tobytes()))
        return items


@dataclass(frozen=True, slots=True)
class _SheetFiles:
    paths: list[str]


@dataclass(frozen=True, slots=True)
class _SheetFrames:
    indices: list[int]


@dataclass(frozen=True, slots=True)
class _SheetSlices:
    names: list[str]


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
    """Render a side-by-side labeled contact sheet for sprites, frames, or slices.

    Ideal for aligning proportions, palette harmony, and silhouettes across asset sets
    (e.g. character variants, animation frames, icon sets) or comparing native `.aseprite`
    assets directly next to external `.png` reference sprites across dark/light backgrounds
    in one Aseprite process and one inline image. Does not change the active file.

    Args:
        filenames: Compare 1-12 files side-by-side (may mix native projects, GIFs and external PNG/BMP/WebP references).
        filename: Single source project for frame_indices or slice_names mode (defaults to active file).
        frame_index: Native or decoded GIF frame number (1-based, default 1) used in filenames or slice_names mode.
        frame_indices: Compare 1-16 frames of one project side-by-side.
        slice_names: Compare 1-16 named slices of one project side-by-side.
        labels: Optional custom labels matching the item count.
        scale: Nearest-neighbor integer scale factor, 1..16 (default 8).
        backgrounds: Optional 1-4 backgrounds ('transparent', 'checker', mc_hud/mc_slot/mc_dark/dark/light, or #RRGGBB). Multiple values stack one aligned row per background.
        show_grid: Overlay a 1px pixel grid and coordinate rulers on each panel (default False).
        columns: Maximum panels per row in single-background mode (default up to 6).
        save_preview_to: Optional persistent PNG path to also save the rendered contact sheet.
    """
    selections = {}
    if filenames is not None:
        selections["filenames"] = _SheetFiles(filenames)
    if frame_indices is not None:
        selections["frame_indices"] = _SheetFrames(frame_indices)
    if slice_names is not None:
        selections["slice_names"] = _SheetSlices(slice_names)
    source_mode = selections[CONTACT_SHEET_SOURCE.select(selections)]
    CONTACT_SHEET_FILE_PATHS.select({"filenames": filenames, "filename": filename})

    parsed_bgs = parse_backgrounds(backgrounds)
    save_target = resolve_save_preview_path(save_preview_to)

    entries_meta: list[ContactSheetEntry] = []
    sheet_items: list[ContactSheetItem] = []

    with tempfile.TemporaryDirectory(prefix="aseprite-contact-") as staging_dir:
        staging = Path(staging_dir)
        if isinstance(source_mode, _SheetFiles):
            filenames = source_mode.paths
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
                elif is_gif(path):
                    with open_gif(Path(path)) as gif:
                        if gif.width * gif.height * scale**2 > AUTO_PREVIEW_MAX_PIXELS:
                            raise ToolError(f"Contact sheet GIF exceeds the image budget at {scale}x: {path}")
                        try:
                            gif.seek(frame_index - 1)
                        except EOFError as exc:
                            raise ToolError(f"GIF frame {frame_index} is out of range: {path}") from exc
                        sampled[idx] = (gif.size, gif.convert("RGBA").tobytes())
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

        elif isinstance(source_mode, _SheetFrames):
            frame_indices = source_mode.indices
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
            slice_names = source_mode.names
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
