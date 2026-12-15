"""MCP entry points for frame and contact-sheet review."""

from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Annotated, Literal
import uuid

from PIL import Image
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import Field, StrictInt

from ..core.contracts import (
    CONTACT_SHEET_FILE_PATHS, CONTACT_SHEET_SIZE, CONTACT_SHEET_SOURCE,
    ContractModel, FrameIndex, LayerRef, Palette, Region, ToolOutput, image_tool_result,
)
from ..core.frame_review import (
    DiagnosticViews, FrameReview, FrameReviewOptions, FrameReviewSnapshot, GridMode, PreviewMode, ReviewBackgrounds, ReviewLayers,
    prepare_frame_review, publish_preview, render_frame_review, resolve_save_preview_path,
)
from ..core.gif import is_gif, open_gif
from ..core.image_read import is_raster_image
from ..core.operations import run_operation
from ..core.preview_render import (
    DEFAULT_PREVIEW_SCALE, PreviewScale, SheetScale, ThumbnailSize,
    measure_sheet_titles, parse_backgrounds, plan_contact_sheet,
)
from ..core.region_read import MAX_REGION_PIXELS
from ..core.review_snapshots import ReviewSnapshots
from ..core.state import get_review_directory, prepare_filename, resolve_filename
from ..core.workflow import build_next_steps


class ContactSheetEntry(ContractModel):
    label: str
    display_label: str
    source: str
    frame: int
    slice_name: str | None = None
    width: int
    height: int
    effective_scale: int
    content_boxes: list[Region] = Field(description="Scaled artwork rectangles in PNG pixels, in background order, excluding rulers and borders.")


class ContactSheetReview(ContractModel):
    entries: list[ContactSheetEntry]
    backgrounds: list[str]
    preview_png: str
    saved_preview_png: str | None = None
    preview_scale: int | None = Field(description="Common integer scale, null for mixed scales. See entries[].effective_scale.")
    preview_width: int
    preview_height: int
    columns: int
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


@dataclass(frozen=True, slots=True)
class _SheetTarget:
    source: str
    frame: int
    label: str
    slice_name: str | None = None


def _sheet_targets(
    filenames: list[str] | None, filename: str, frame_index: int,
    frame_indices: list[int] | None, slice_names: list[str] | None,
) -> list[_SheetTarget]:
    CONTACT_SHEET_SOURCE.select({"filenames": filenames, "frame_indices": frame_indices, "slice_names": slice_names})
    CONTACT_SHEET_FILE_PATHS.select({"filenames": filenames, "filename": filename})
    if filenames is not None:
        paths = [prepare_filename(path, anchor=False) for path in filenames]
        labels = _unique_labels([Path(path).stem for path in paths])
        return [
            _SheetTarget(path, 1 if is_raster_image(path) else frame_index, label)
            for path, label in zip(paths, labels, strict=True)
        ]

    source = prepare_filename(filename, anchor=False)
    if frame_indices is not None:
        if is_raster_image(source) and any(index != 1 for index in frame_indices):
            raise ToolError("External raster images only support frame_index=1")
        return [_SheetTarget(source, index, f"F{index}") for index in frame_indices]

    if is_raster_image(source) or is_gif(source):
        raise ToolError("slice_names requires a native .aseprite or .ase project")
    return [_SheetTarget(source, frame_index, name, name) for name in slice_names]


def _check_sheet_source(size: tuple[int, int], path: str) -> None:
    if size[0] * size[1] > MAX_REGION_PIXELS:
        raise ToolError(f"Contact sheet source exceeds the read budget. Use a smaller source: {path}")


async def _sheet_images(targets: list[_SheetTarget], staging: Path, files: ExitStack) -> list[Image.Image]:
    """Keep sources open for layout measurement. Batch all native samples in one process."""
    first = targets[0]
    if first.slice_name is not None:
        output = staging / "slice-frame.png"
        boxes = await run_operation(
            "render_contact_slices",
            {"frame_index": first.frame, "names": [target.slice_name for target in targets], "path": str(output)},
            list[tuple[int, int, int, int]], filename=first.source,
        )
        if len(boxes) != len(targets) or not output.is_file():
            raise ToolError("Aseprite returned incomplete slice previews")
        frame = files.enter_context(Image.open(output))
        _check_sheet_source(frame.size, first.source)
        for left, top, right, bottom in boxes:
            _check_sheet_source((right - left, bottom - top), first.source)
        return [frame.crop(box) for box in boxes]

    images: dict[int, Image.Image] = {}
    manifest = []
    outputs = {}
    for index, target in enumerate(targets):
        path = target.source
        if is_raster_image(path):
            image = files.enter_context(Image.open(path))
        elif is_gif(path):
            image = files.enter_context(open_gif(Path(path)))
            _check_sheet_source(image.size, path)
            try:
                image.seek(target.frame - 1)
            except EOFError as exc:
                raise ToolError(f"GIF frame {target.frame} is out of range: {path}") from exc
        else:
            output = staging / f"sheet-item-{index}.png"
            outputs[index] = output
            manifest.append({"source": path, "frame": target.frame, "path": str(output)})
            continue

        _check_sheet_source(image.size, path)
        images[index] = image

    if manifest:
        await run_operation("render_contact_frames", {"targets": manifest}, Literal[True])
        for index, output in outputs.items():
            if not output.is_file():
                raise ToolError("Aseprite exited successfully but wrote no contact-sheet frame")
            image = files.enter_context(Image.open(output))
            _check_sheet_source(image.size, targets[index].source)
            images[index] = image
    return [images[index] for index in range(len(targets))]


async def review_contact_sheet(
    *,
    filenames: Annotated[list[str], Field(min_length=1, max_length=12)] | None = None,
    filename: str = "",
    frame_index: FrameIndex = 1,
    frame_indices: Annotated[list[FrameIndex], Field(min_length=1, max_length=16)] | None = None,
    slice_names: Annotated[list[str], Field(min_length=1, max_length=16)] | None = None,
    labels: list[str] | None = None,
    label_font: str | None = None,
    scale: SheetScale | None = None,
    panel_size: Annotated[StrictInt, Field(ge=1)] | None = None,
    backgrounds: Annotated[list[str], Field(min_length=1, max_length=4)] | None = None,
    show_grid: bool = False,
    columns: Annotated[int, Field(ge=1, le=12)] | None = None,
    save_preview_to: str = "",
) -> Annotated[CallToolResult, ToolOutput[ContactSheetReview]]:
    """Compare sprites, frames or slices in one labeled PNG. Keeps the active project unchanged.

    Args:
        filenames: 1-12 native projects, GIFs or PNG/BMP/WebP references in display order.
        filename: Single project for frames or slices (defaults to active).
        frame_index: 1-based native/GIF frame for files or slices.
        frame_indices: 1-16 frames from one source.
        slice_names: 1-16 named slices from one project.
        labels: One title per item. Unsupported automatic titles use numbered keys.
        label_font: Font name or .ttf/.otf/.ttc path for mixed case and CJK. Default is uppercase bitmap text.
        scale: Common integer 1-16 (default 8), or 'auto' for the largest fit.
        panel_size: Square display area in pixels. Fit each item independently at 1-16x.
        backgrounds: 1-4 backgrounds, one aligned row per background in each group.
        show_grid: Overlay pixel grid and rulers.
        columns: Maximum items per group across all backgrounds.
        save_preview_to: Persistent PNG path.
    """
    CONTACT_SHEET_SIZE.select({"scale": scale, "panel_size": panel_size})
    targets = _sheet_targets(filenames, filename, frame_index, frame_indices, slice_names)
    if labels is not None and len(labels) != len(targets):
        raise ToolError(f"labels count ({len(labels)}) must match item count ({len(targets)})")
    originals = labels if labels is not None else [target.label for target in targets]
    titles = measure_sheet_titles(originals, label_font, automatic=labels is None)
    parsed_bgs = parse_backgrounds(backgrounds)
    save_target = resolve_save_preview_path(save_preview_to)
    if save_target is not None and any(save_target.resolve() == Path(target.source).resolve() for target in targets):
        raise ToolError("Choose a save_preview_to path distinct from every contact sheet source")

    with tempfile.TemporaryDirectory(prefix="aseprite-contact-") as staging_dir, ExitStack() as files:
        try:
            sprites = await _sheet_images(targets, Path(staging_dir), files)
            sizes = [image.size for image in sprites]
            layout = plan_contact_sheet(
                sizes, titles=titles, backgrounds=parsed_bgs, show_grid=show_grid,
                columns=columns, scale=scale, panel_size=panel_size,
            )
            sheet = layout.render(sprites)
        except (OSError, Image.DecompressionBombError) as exc:
            raise ToolError(f"Could not read contact sheet source: {exc}") from exc

    entries = [
        ContactSheetEntry(
            label=label, display_label=displayed, source=target.source, frame=target.frame, slice_name=target.slice_name,
            width=width, height=height, effective_scale=panel.scale, content_boxes=panel.content_boxes,
        )
        for target, label, displayed, (width, height), panel in zip(
            targets, originals, titles.labels, sizes, layout.panels, strict=True,
        )
    ]
    summary = f"Contact sheet rendered ({len(entries)} items)"
    if titles.numbered:
        summary += ". Missing title glyphs. Match entries[].display_label to label or pass label_font for the original titles."
    preview = Path(get_review_directory()) / f"contact-{uuid.uuid4().hex}.png"
    try:
        sheet.save(preview)
        if save_target is not None:
            publish_preview(preview, save_target)
        data = ContactSheetReview(
            entries=entries, backgrounds=[bg.label for bg in parsed_bgs],
            preview_png=str(preview), saved_preview_png=str(save_target) if save_target is not None else None,
            preview_scale=layout.common_scale,
            preview_width=sheet.width, preview_height=sheet.height, columns=layout.columns,
        )
        output = ToolOutput(summary=summary, data=data, next=build_next_steps("review_contact_sheet", data=data))
        return image_tool_result(output, [preview.read_bytes()])
    except BaseException:
        preview.unlink(missing_ok=True)
        raise
