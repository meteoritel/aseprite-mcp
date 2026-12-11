"""Sample, compare and render a frame with a shared session snapshot."""

from collections.abc import Awaitable, Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
import os
from os.path import normcase
from pathlib import Path
import shutil
import tempfile
from typing import Annotated, Literal
import uuid

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .colors import parse_hex_color
from .contracts import ContractModel, FrameIndex, LayerPath, LayerRef, Palette, Region, SpriteMapEdit
from .image_read import is_raster_image, read_raster_rgba
from .editing import EditExecution
from .operations import read_operation_result, run_operation
from .preview_render import ParsedBackground, PreviewScale, ThumbnailSize, parse_backgrounds, plan_frame_preview
from .region_read import MAX_REGION_PIXELS, read_region_rgba, region_pixels
from .results import PixelChanges, SpriteMap
from .review_snapshots import ReviewBaseline, ReviewSnapshots
from .sprite_grid import SpriteMapCapacityError, compare_region_pixels, decode_sprite_map, encode_sprite_map, parse_sprite_map
from .state import get_review_directory, prepare_filename, preview_png_path


MAX_REVIEW_LAYERS = 8
MAX_LAYER_REVIEW_PIXELS = 65_536


class ReviewedCel(ContractModel):
    layer_name: LayerPath
    status: Literal["exact", "missing_cel", "palette_capacity", "omitted"]
    edit: SpriteMapEdit | None = Field(description="For an exact grid, pass a copy to draw_sprite_map with the original filename. Transparent cells erase pixels in this rectangle.")


class FrameReviewSnapshot(ContractModel):
    filename: str
    frame: FrameIndex
    region: Region
    map: SpriteMap | None = Field(description="Exact visible composite grid. Null when omitted or when the composite exceeds character capacity.")
    cel: ReviewedCel | None = Field(default=None, description="Original pixels for the selected image layer, independent of layer visibility. Null when no layer was selected.")

    @property
    def layer_paths(self) -> tuple[tuple[str, ...], ...]:
        return (tuple(self.cel.layer_name),) if self.cel is not None else ()


class FrameReviewChanges(ContractModel):
    composite: PixelChanges | None
    cel: PixelChanges | None


class LayerReviewChange(ContractModel):
    layer_name: LayerPath
    change: PixelChanges


class BatchFrameReviewChanges(FrameReviewChanges):
    cel: None = None
    cels: list[LayerReviewChange]


class ReviewPreview(ContractModel):
    kind: Literal["composite", "layer"]
    layer_name: LayerPath | None
    png: str


class FrameReview(FrameReviewSnapshot):
    map_unavailable: Literal["palette_capacity", "omitted"] | None = None
    snapshot_id: str | None = Field(description="Session-local comparison baseline. Null when the snapshot exceeds the cache budget.")
    changes: FrameReviewChanges | BatchFrameReviewChanges | None = Field(default=None, description="RGBA differences against before_id or before, separately for the composite and cels. An entry is null when its exact baseline is unavailable.")
    cels: list[ReviewedCel] = Field(description="Cels in layer_names order. Empty without a batch selection.")
    previews: list[ReviewPreview] = Field(description="Session-local PNGs in the same order as the inline images.")
    preview_png: str = Field(description="Session-local path to the first inline PNG.")
    saved_preview_png: str | None = Field(default=None, description="Persistent path written when save_preview_to is provided.")
    preview_scale: int
    preview_lifetime: Literal["session"] = "session"


type ReviewLayers = Annotated[list[LayerRef], Field(min_length=1, max_length=MAX_REVIEW_LAYERS)]
type ReviewBackgrounds = Annotated[list[str], Field(min_length=1, max_length=6)]
type PreviewMode = Literal["composite", "layer", "both"]
type GridMode = Literal["full", "composite", "none"]


class EditReview(ContractModel):
    frame_index: FrameIndex
    region: Region | None = None
    layer_name: LayerRef | None = None
    layer_names: ReviewLayers | None = None
    preview_mode: PreviewMode = "composite"
    palette: Palette | None = None
    before_id: str | None = None
    backgrounds: ReviewBackgrounds | None = None
    preview_scale: PreviewScale = "auto"
    thumbnail_sizes: list[ThumbnailSize] | None = None
    show_grid: bool = False
    grid_mode: GridMode = "none"
    save_preview_to: str = ""


class FrameReviewOptions(EditReview):
    before: FrameReviewSnapshot | None = None


class ReviewWarning(ContractModel):
    code: Literal["transparent_composite", "missing_cel", "transparent_cel", "unchanged_on_disk"]
    message: str
    layer_name: LayerPath | None = None


class ReviewFailure(ContractModel):
    error: str


type WriteStatus = Literal["committed", "changed_on_disk", "unchanged", "unavailable"]


class EditReviewResult(ContractModel):
    write_status: WriteStatus
    review: FrameReview | ReviewFailure
    warnings: list[ReviewWarning]


@dataclass(frozen=True, slots=True)
class PreparedFrameReview:
    filename: str
    options: FrameReviewOptions
    backgrounds: list[ParsedBackground]
    save_target: Path | None
    refs: list[LayerRef]
    baseline: FrameReviewSnapshot | ReviewBaseline | None
    cache: ReviewSnapshots | None


@dataclass(frozen=True, slots=True)
class RenderedFrameReview:
    frame: FrameReview
    images: list[bytes]
    warnings: list[ReviewWarning]


class _LayerSample(ContractModel):
    layer_name: LayerPath
    has_cel: bool


class _ReviewSample(ContractModel):
    region: Region
    layers: list[_LayerSample] = Field(default_factory=list)


def resolve_save_preview_path(save_preview_to: str) -> Path | None:
    if not save_preview_to:
        return None
    target = preview_png_path(prepare_filename(save_preview_to, must_exist=False, anchor=False))
    if target.is_dir():
        raise ToolError(f"Preview output is a directory: '{target}'")
    for parent in target.parents:
        if parent.is_dir():
            break
        if parent.exists():
            raise ToolError(f"Preview output parent is not a directory: '{parent}'")
    return target


def publish_preview(source: Path, destination: Path) -> None:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".aseprite-preview-", dir=destination.parent) as staging:
            staged = Path(staging) / destination.name
            shutil.copyfile(source, staged)
            os.replace(staged, destination)
    except OSError as exc:
        raise ToolError(f"Could not save preview to '{destination}': {exc}") from exc


def _seed_palette_for_cells(previous: dict[str, str] | None, cells: dict[tuple[int, int], tuple[int, int, int, int]]) -> dict[str, str] | None:
    if not previous:
        return None
    present = {rgba for rgba in cells.values() if rgba[3] >= 1}
    if not present:
        return None
    retained: dict[str, str] = {}
    for char, hex_value in previous.items():
        rgba = parse_hex_color(hex_value)
        if rgba is not None and rgba in present:
            retained[char] = hex_value
    return retained or None


def prepare_frame_review(
    filename: str, options: FrameReviewOptions, cache: ReviewSnapshots | None,
) -> PreparedFrameReview:
    """Validate what can be known before sampling or editing the resolved project."""
    layer_names, layer_name = options.layer_names, options.layer_name
    if layer_names is not None and layer_name is not None:
        raise ToolError("Choose either layer_name or layer_names")
    if options.before is not None and options.before_id is not None:
        raise ToolError("Choose either before or before_id")
    if options.before is not None and layer_names is not None:
        raise ToolError("Use before_id with layer_names")
    refs = layer_names if layer_names is not None else [layer_name] if layer_name is not None else []
    if options.preview_mode != "composite" and not refs:
        raise ToolError("Layer previews require layer_name or layer_names")
    if is_raster_image(filename):
        if refs:
            raise ToolError("External raster images have a single composite layer; omit layer_name/layer_names and use preview_mode='composite'.")
        if options.frame_index != 1:
            raise ToolError("External raster images only support frame_index=1")

    if options.palette is not None:
        _, error = parse_sprite_map(["."], options.palette, ".")
        if error:
            raise ToolError(error)
    baseline: FrameReviewSnapshot | ReviewBaseline | None = options.before
    if options.before_id is not None:
        if cache is None:
            raise ToolError("Use before_id within an MCP session")
        baseline = cache.get(options.before_id)
    if baseline is not None:
        if normcase(baseline.filename) != normcase(filename) or baseline.frame != options.frame_index:
            raise ToolError(
                "Before snapshot must use the same absolute filename and frame as this review "
                f"(baseline={baseline.filename!r} frame={baseline.frame}, requested={filename!r} frame={options.frame_index})"
            )
        if options.region is not None:
            _require_baseline_region(baseline, options.region)
        explicit_paths = [tuple(ref) for ref in refs if isinstance(ref, list)]
        _require_baseline_layers(baseline, explicit_paths)

    return PreparedFrameReview(
        filename, options, parse_backgrounds(options.backgrounds), resolve_save_preview_path(options.save_preview_to),
        refs, baseline, cache,
    )


def prepare_edit_review(filename: str, options: EditReview, cache: ReviewSnapshots | None) -> PreparedFrameReview:
    return prepare_frame_review(filename, FrameReviewOptions(**dict(options)), cache)


async def render_frame_review(request: PreparedFrameReview, *, diagnose: bool = False) -> RenderedFrameReview:
    filename, options = request.filename, request.options
    frame_index, region, refs = options.frame_index, options.region, request.refs
    if is_raster_image(filename):
        selected_region, rgba = read_raster_rgba(filename, region)
        sample = _ReviewSample(region=selected_region, layers=[])
        cel_rgba: list[bytes | None] = []
    else:
        sample, rgba, cel_rgba = await _sample_frame(
            filename, frame_index, region, refs,
            bounded=options.layer_names is not None or options.preview_mode != "composite",
        )
    return _render_sample(request, sample, rgba, cel_rgba, diagnose=diagnose)


def _render_sample(
    request: PreparedFrameReview, sample: _ReviewSample, rgba: bytes, cel_rgba: list[bytes | None], *, diagnose: bool,
) -> RenderedFrameReview:
    filename, options, baseline, cache = request.filename, request.options, request.baseline, request.cache
    frame_index = options.frame_index
    layer_name, layer_names = options.layer_name, options.layer_names
    palette, grid_mode, preview_mode = options.palette, options.grid_mode, options.preview_mode
    save_target = request.save_target
    review_id = uuid.uuid4().hex
    directory = Path(get_review_directory())

    previews: list[ReviewPreview] = []
    try:
        selected = sample.region
        size = selected.width, selected.height
        baseline_comp_palette = baseline.composite_palette if isinstance(baseline, ReviewBaseline) else None
        baseline_cel_palettes = baseline.cel_palettes if isinstance(baseline, ReviewBaseline) else {}

        cels: list[ReviewedCel] = []
        recorded_cel_palettes: dict[tuple[str, ...], dict[str, str]] = {}
        for layer, raw in zip(sample.layers, cel_rgba, strict=True):
            path_key = tuple(layer.layer_name)
            if raw is None:
                cel = ReviewedCel(layer_name=layer.layer_name, status="missing_cel", edit=None)
            elif grid_mode != "full":
                cel = ReviewedCel(layer_name=layer.layer_name, status="omitted", edit=None)
                if path_key in baseline_cel_palettes:
                    recorded_cel_palettes[path_key] = dict(baseline_cel_palettes[path_key])
            else:
                cells = region_pixels(raw, selected.width)
                effective_palette = palette if palette is not None else _seed_palette_for_cells(baseline_cel_palettes.get(path_key), cells)
                cel = _editable_cel(cells, layer.layer_name, frame_index, selected, effective_palette)
                if cel.edit is not None:
                    recorded_cel_palettes[path_key] = dict(cel.edit.palette)
            cels.append(cel)

        map_unavailable: Literal["palette_capacity", "omitted"] | None = None
        if grid_mode == "none":
            grid = None
            map_unavailable = "omitted"
            recorded_comp_palette = dict(baseline_comp_palette) if baseline_comp_palette else {}
        else:
            composite_cells = region_pixels(rgba, selected.width)
            effective_comp_palette = palette if palette is not None else _seed_palette_for_cells(baseline_comp_palette, composite_cells)
            try:
                grid = encode_sprite_map(composite_cells, frame_index=frame_index,
                                         palette=effective_comp_palette, **selected.model_dump())
                recorded_comp_palette = dict(grid["palette"])
            except SpriteMapCapacityError:
                grid = None
                map_unavailable = "palette_capacity"
                recorded_comp_palette = dict(baseline_comp_palette) if baseline_comp_palette else {}

        single_cel = cels[0] if layer_name is not None else None
        layer_paths = tuple(tuple(layer.layer_name) for layer in sample.layers)
        current_cels = tuple(b"" if raw is None else raw for raw in cel_rgba)
        changes = None
        if baseline is not None:
            changes = _review_changes(baseline, selected, layer_paths, rgba, current_cels, batch=layer_names is not None)

        preview_targets: list[tuple[LayerPath | None, bytes | None]] = []
        if preview_mode != "layer":
            preview_targets.append((None, rgba))
        if preview_mode != "composite":
            preview_targets.extend((layer.layer_name, raw) for layer, raw in zip(sample.layers, cel_rgba, strict=True))

        layout = plan_frame_preview(
            size, scale=options.preview_scale, backgrounds=request.backgrounds, show_grid=options.show_grid,
            origin=(selected.x, selected.y), thumbnails=options.thumbnail_sizes, image_count=len(preview_targets),
        )
        images: list[bytes] = []
        for index, (layer_path, raw) in enumerate(preview_targets):
            preview = directory / f"{review_id}-{index}-{layout.scale}x.png"
            previews.append(ReviewPreview(kind="composite" if layer_path is None else "layer",
                                          layer_name=layer_path, png=str(preview)))
            layout.render(raw).save(preview)
            images.append(preview.read_bytes())

        saved_preview: str | None = None
        if save_target is not None:
            publish_preview(Path(previews[0].png), save_target)
            saved_preview = str(save_target)

        snapshot = ReviewBaseline(
            filename,
            frame_index,
            selected,
            layer_paths,
            rgba,
            current_cels,
            composite_palette=recorded_comp_palette,
            cel_palettes=recorded_cel_palettes,
        )
        with (cache.record(snapshot) if cache is not None else nullcontext()) as snapshot_id:
            frame = FrameReview(
                filename=filename, frame=frame_index, region=selected, map=grid,
                map_unavailable=map_unavailable,
                cel=single_cel, cels=cels if layer_names is not None else [], changes=changes,
                previews=previews, preview_png=previews[0].png, saved_preview_png=saved_preview,
                preview_scale=layout.scale, snapshot_id=snapshot_id,
            )
            warnings = _review_warnings(rgba, sample.layers, cel_rgba) if diagnose else []
            return RenderedFrameReview(frame, images, warnings)
    except BaseException:
        for preview in previews:
            Path(preview.png).unlink(missing_ok=True)
        raise


async def review_after_write(
    request: PreparedFrameReview, write_status: WriteStatus,
) -> tuple[EditReviewResult, list[bytes]]:
    try:
        rendered = await render_frame_review(request, diagnose=True)
    except (ToolError, OSError) as exc:
        return EditReviewResult(write_status=write_status, review=ReviewFailure(error=str(exc)), warnings=[]), []
    return EditReviewResult(write_status=write_status, review=rendered.frame, warnings=rendered.warnings), rendered.images


async def edit_and_sample(
    request: PreparedFrameReview,
    edit: Callable[[Mapping[str, object]], Awaitable[EditExecution]],
) -> tuple[EditExecution, EditReviewResult, list[bytes]]:
    options = request.options
    with tempfile.TemporaryDirectory(prefix="aseprite-frame-sample-") as staging:
        directory = Path(staging)
        arguments = review_sample_arguments(
            options.frame_index, options.region, request.refs, directory,
            bounded=options.layer_names is not None or options.preview_mode != "composite",
        )
        execution = await edit(arguments)
        status: WriteStatus = "committed" if execution.committed else "unchanged"
        try:
            if execution.review_error is not None:
                raise execution.review_error
            sample = read_operation_result(directory / "review.json", _ReviewSample, "sample_frame")
            raw = read_frame_sample(sample, directory, options.region, len(request.refs))
            rendered = _render_sample(request, *raw, diagnose=True)
        except (ToolError, OSError) as exc:
            return execution, EditReviewResult(write_status=status, review=ReviewFailure(error=str(exc)), warnings=[]), []
    return execution, EditReviewResult(write_status=status, review=rendered.frame, warnings=rendered.warnings), rendered.images


def _review_warnings(rgba: bytes, layers: list[_LayerSample], cels: list[bytes | None]) -> list[ReviewWarning]:
    warnings = []
    if not any(rgba[3::4]):
        warnings.append(ReviewWarning(code="transparent_composite", message="The visible composite is transparent in the reviewed region."))
    for layer, raw in zip(layers, cels, strict=True):
        if raw is None:
            warnings.append(ReviewWarning(code="missing_cel", layer_name=layer.layer_name, message="This layer has no cel on the reviewed frame."))
        elif not any(raw[3::4]):
            warnings.append(ReviewWarning(code="transparent_cel", layer_name=layer.layer_name, message="This cel is transparent in the reviewed region. Check the edited layer and region."))
    return warnings


def review_sample_arguments(
    frame_index: int, region: Region | None, refs: list[LayerRef], directory: Path, *, bounded: bool,
) -> dict[str, object]:
    return {
        "frame_index": frame_index,
        "region": region.model_dump() if region is not None else None,
        "refs": refs,
        "directory": str(directory),
        "max_layer_pixels": MAX_LAYER_REVIEW_PIXELS if bounded else None,
        "max_raw_pixels": MAX_REGION_PIXELS,
    }


def read_frame_sample(
    sample: _ReviewSample, directory: Path, expected_region: Region | None, layer_count: int,
) -> tuple[_ReviewSample, bytes, list[bytes | None]]:
    if expected_region is not None and sample.region != expected_region:
        raise ToolError("Aseprite returned an unexpected sample region")
    if len(sample.layers) != layer_count:
        raise ToolError("Aseprite returned incomplete frame review metadata")
    cels = [
        read_region_rgba(directory / f"cel-{index}.rgba", sample.region) if layer.has_cel else None
        for index, layer in enumerate(sample.layers, 1)
    ]
    try:
        with Image.open(directory / "composite.png", formats=["PNG"]) as image:
            if image.size != (sample.region.width, sample.region.height):
                raise ToolError("Aseprite returned unexpected composite dimensions")
            return sample, image.convert("RGBA").tobytes(), cels
    except OSError as exc:
        raise ToolError(f"Aseprite did not save a readable composite PNG: {exc}") from exc


async def _sample_frame(
    filename: str, frame_index: int, region: Region | None, refs: list[LayerRef], *, bounded: bool,
) -> tuple[_ReviewSample, bytes, list[bytes | None]]:
    with tempfile.TemporaryDirectory(prefix="aseprite-frame-sample-") as staging:
        directory = Path(staging)
        arguments = review_sample_arguments(frame_index, region, refs, directory, bounded=bounded)
        sample = await run_operation("sample_frame", arguments, _ReviewSample, filename=filename)
        return read_frame_sample(sample, directory, region, len(refs))


def _require_baseline_region(before: FrameReviewSnapshot | ReviewBaseline, region: Region) -> None:
    if before.region != region:
        raise ToolError(
            "Before snapshot must use the same region as this review "
            f"(baseline region={before.region.model_dump()}, requested region={region.model_dump()})"
        )


def _require_baseline_layers(
    before: FrameReviewSnapshot | ReviewBaseline, paths: list[tuple[str, ...]] | tuple[tuple[str, ...], ...],
) -> None:
    missing = [list(path) for path in paths if path not in before.layer_paths]
    if missing:
        recorded = [list(path) for path in before.layer_paths]
        raise ToolError(
            "Before snapshot must use the same layer path or a superset of requested layers "
            f"(missing={missing}, baseline layer_paths={recorded}, baseline region={before.region.model_dump()})"
        )


def _review_changes(before: FrameReviewSnapshot | ReviewBaseline, region: Region,
                    layer_paths: tuple[tuple[str, ...], ...], rgba: bytes, cels: tuple[bytes, ...],
                    *, batch: bool) -> FrameReviewChanges:
    _require_baseline_region(before, region)
    _require_baseline_layers(before, layer_paths)

    if isinstance(before, ReviewBaseline):
        old_composite: bytes | None = before.composite
        old_cels: tuple[bytes | None, ...] = before.cels
    else:
        old_composite, old_cels = _decode_baseline(before)

    baseline_layers = dict(zip(before.layer_paths, old_cels, strict=True))

    composite = compare_region_pixels(old_composite, rgba, region) if old_composite is not None else None
    if not layer_paths:
        return FrameReviewChanges(composite=composite, cel=None)
    if batch:
        return BatchFrameReviewChanges(
            composite=composite,
            cels=[
                LayerReviewChange(
                    layer_name=list(path),
                    change=compare_region_pixels(baseline_layers[path] or b"", current, region),
                )
                for path, current in zip(layer_paths, cels, strict=True)
            ],
        )
    old_single = baseline_layers[layer_paths[0]]
    cel = compare_region_pixels(old_single, cels[0], region) if old_single is not None else None
    return FrameReviewChanges(composite=composite, cel=cel)


def _decode_baseline(before: FrameReviewSnapshot) -> tuple[bytes | None, tuple[bytes | None, ...]]:
    region = before.region
    composite = None
    if before.map is not None:
        grid = before.map
        if grid["lossy"] or grid["source"] != "composite" or grid["layer"] is not None:
            raise ToolError("Before map must be an exact composite grid")
        if grid["frame"] != before.frame or any(grid[key] != value for key, value in region.model_dump().items()):
            raise ToolError("Before map must match the snapshot frame and region")
        composite = decode_sprite_map(grid["rows"], grid["palette"], grid["transparent"], region)

    cel = None
    if before.cel is not None:
        if before.cel.status == "missing_cel":
            cel = b""
        elif before.cel.status == "exact":
            edit = before.cel.edit
            if edit is None:
                raise ToolError("Before exact cel must include its edit grid")
            if (edit.layer_name, edit.frame_index, edit.x, edit.y) != (before.cel.layer_name, before.frame, region.x, region.y):
                raise ToolError("Before cel grid must match the snapshot layer, frame and region")
            cel = decode_sprite_map(edit.rows, edit.palette, edit.transparent, region)
    return composite, (cel,) if before.cel is not None else ()


def _editable_cel(cells, layer_path, frame_index, region, palette) -> ReviewedCel:
    try:
        grid = encode_sprite_map(cells, frame_index=frame_index, palette=palette, **region.model_dump())
    except SpriteMapCapacityError:
        return ReviewedCel(layer_name=layer_path, status="palette_capacity", edit=None)
    edit = SpriteMapEdit(
        layer_name=layer_path, frame_index=frame_index, x=region.x, y=region.y,
        rows=grid["rows"], palette=grid["palette"], transparent=grid["transparent"],
        erase_transparent=True, create_if_missing=False,
    )
    return ReviewedCel(layer_name=layer_path, status="exact", edit=edit)
