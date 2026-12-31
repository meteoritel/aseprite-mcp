"""Sample, compare and render a frame with a shared session snapshot."""

from contextlib import nullcontext
from dataclasses import dataclass, replace
import json
from os.path import normcase
from pathlib import Path
from typing import Annotated, Any, Literal
import uuid

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field

from .colors import parse_hex_color
from .file_publication import (
    FileCondition, FileReplacement, check_paths, input_file, observe_target, publish_files,
)
from .contracts import (
    REVIEW_LAYER_SELECTION,
    ContractModel, FrameIndex, LayerPath, LayerRef, NextStep, Palette, Region, SpriteMapEdit,
)
from .image_read import is_raster_image, read_raster_rgba
from .pixel_sample import (
    LayerSample, ReviewSample, SampleBudgetResult, read_frame_sample, review_sample_arguments, sample_frame,
)
from .sheets import ParsedBackground, parse_backgrounds
from .preview_render import (
    DiagnosticView, PreviewBudgetError, PreviewBudgetStatus, PreviewScale, PreviewView, ThumbnailSize,
)
from .region_read import RegionBudgetError, region_pixels
from .results import PixelChanges, SpriteMap
from .review_budget import (
    PreviewMode, SamplingBudgetError, SamplingBudgetStatus,
    layer_review_pixel_limit, plan_frame_review, plan_quality_followup, sampling_budget_error,
)
from .review_snapshots import ReviewBaseline, ReviewSnapshots
from .sprite_grid import SpriteMapCapacityError, compare_region_pixels, decode_sprite_map, encode_sprite_map, check_transparent_key
from .state import get_review_directory, prepare_filename, preview_png_path
from .workflow import export_frame_step, next_step, reference_steps


MAX_REVIEW_LAYERS = 8


class ReviewedCel(ContractModel):
    layer_name: LayerPath
    status: Literal["exact", "missing_cel", "palette_capacity", "omitted"]
    edit: SpriteMapEdit | None = Field(description="For an exact grid, pass a copy to draw_sprite_maps(maps=[cel.edit]) with the original filename. Transparent cells erase pixels in this rectangle.")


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
    view: PreviewView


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

    @property
    def selected_cels(self) -> list[ReviewedCel]:
        return [self.cel] if self.cel is not None else self.cels


type ReviewLayers = Annotated[list[LayerRef], Field(min_length=1, max_length=MAX_REVIEW_LAYERS)]
type ReviewBackgrounds = Annotated[list[str], Field(min_length=1, max_length=6)]
type GridMode = Literal["full", "composite", "none"]


def _unique_diagnostic_views(views: list[DiagnosticView]) -> list[DiagnosticView]:
    if len(set(views)) != len(views):
        raise ValueError("diagnostic_views must not contain duplicates")
    return views


type DiagnosticViews = Annotated[
    list[DiagnosticView], Field(max_length=2, json_schema_extra={"uniqueItems": True}), AfterValidator(_unique_diagnostic_views),
]


class EditReview(ContractModel):
    frame_index: FrameIndex
    region: Region | None = None
    layer_name: LayerRef | None = None
    layer_names: ReviewLayers | None = None
    preview_mode: PreviewMode = "composite"
    palette: Palette | None = None
    before_id: str | None = Field(default=None, description="Session snapshot ID for the same file, frame, and region.")
    backgrounds: ReviewBackgrounds | None = Field(default=None, description="1-6 presets or #RRGGBB. Items: mc_slot_frame and mc_hud.")
    preview_scale: PreviewScale = "auto"
    thumbnail_sizes: list[ThumbnailSize] | None = None
    diagnostic_views: DiagnosticViews | None = None
    tile_preview: bool = False
    show_grid: bool = False
    grid_mode: GridMode = Field(default="none", description="'none' (default), 'composite', or 'full' (includes cel.edit).")
    save_preview_to: str = Field(default="", description="Optional persistent PNG path.")


class FrameReviewOptions(EditReview):
    before: FrameReviewSnapshot | None = None


class ReviewWarning(ContractModel):
    code: Literal["transparent_composite", "missing_cel", "transparent_cel", "unchanged_on_disk"]
    message: str
    layer_name: LayerPath | None = None


class ReviewFailure(ContractModel):
    error: str
    preview_budget: PreviewBudgetStatus | None = None
    sampling_budget: SamplingBudgetStatus | None = None


type WriteStatus = Literal["committed", "changed_on_disk", "unchanged", "unavailable"]


class EditReviewResult(ContractModel):
    write_status: WriteStatus
    review: FrameReview | ReviewFailure
    warnings: list[ReviewWarning]


def review_failure(exc: Exception) -> ReviewFailure:
    preview_budget = exc.budget if isinstance(exc, PreviewBudgetError) else None
    sampling_budget = exc.budget if isinstance(exc, SamplingBudgetError) else None
    return ReviewFailure(error=str(exc), preview_budget=preview_budget, sampling_budget=sampling_budget)


@dataclass(frozen=True, slots=True)
class PreparedFrameReview:
    filename: str
    project: FileCondition
    options: FrameReviewOptions
    backgrounds: list[ParsedBackground]
    save_target: FileCondition | None
    refs: list[LayerRef]
    baseline: FrameReviewSnapshot | ReviewBaseline | None
    cache: ReviewSnapshots | None

    @property
    def max_layer_pixels(self) -> int | None:
        return layer_review_pixel_limit(
            batch_layers=self.options.layer_names is not None,
            preview_mode=self.options.preview_mode,
        )

    def sample_arguments(self, directory: Path) -> dict[str, object]:
        return review_sample_arguments(
            self.options.frame_index,
            self.options.region,
            self.refs,
            directory,
            max_pixels=self.max_layer_pixels,
        )

    def finish_inline_review(
        self,
        sample_dir: Path,
        *,
        committed: bool,
        sample: ReviewSample | SampleBudgetResult | None,
        error: Exception | None,
        project: FileCondition,
    ) -> "EditReviewOutcome":
        write_status: WriteStatus = "committed" if committed else "unchanged"
        try:
            if error is not None:
                raise error
            if isinstance(sample, SampleBudgetResult):
                raise sampling_budget_error(sample.budget_exceeded)
            assert sample is not None
            raw = read_frame_sample(sample, sample_dir, self.options.region, len(self.refs))
            rendered = render_frame_sample(replace(self, project=project), *raw, diagnose=True)
        except (ToolError, OSError) as exc:
            return EditReviewOutcome(write_status=write_status, review=review_failure(exc), warnings=[], images=[])
        return EditReviewOutcome(
            write_status=write_status, review=rendered.frame, warnings=rendered.warnings, images=rendered.images,
        )


@dataclass(frozen=True, slots=True)
class RenderedFrameReview:
    frame: FrameReview
    images: list[bytes]
    warnings: list[ReviewWarning]


@dataclass(frozen=True, slots=True)
class EditReviewOutcome:
    write_status: WriteStatus
    review: FrameReview | ReviewFailure
    warnings: list[ReviewWarning]
    images: list[bytes]


def resolve_save_preview_path(save_preview_to: str) -> FileCondition | None:
    if not save_preview_to:
        return None
    target = preview_png_path(prepare_filename(save_preview_to, must_exist=False, anchor=False))
    for parent in target.parents:
        if parent.is_dir():
            break
        if parent.exists():
            raise ToolError(f"Preview output parent is not a directory: '{parent}'")
    return observe_target(target, role="save_preview_to")


def publish_preview(source: Path, target: FileCondition, *, inputs: list[FileCondition]) -> None:
    publish_files([FileReplacement(source, target)], inputs=inputs)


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
    refs = layer_names if layer_names is not None else [layer_name] if layer_name is not None else []
    if options.preview_mode != "composite" and not refs:
        raise ToolError("Layer previews require layer_name or layer_names")
    if is_raster_image(filename):
        if refs:
            raise ToolError("External raster images have a single composite layer; omit layer_name/layer_names and use preview_mode='composite'.")
        if options.frame_index != 1:
            raise ToolError("External raster images only support frame_index=1")

    if options.palette is not None:
        check_transparent_key(options.palette, ".")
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

    project = input_file(Path(filename), "filename")
    save_target = resolve_save_preview_path(options.save_preview_to)
    if save_target is not None:
        check_paths([project], [save_target])
    return PreparedFrameReview(
        filename, project, options, parse_backgrounds(options.backgrounds), save_target, refs, baseline, cache,
    )


def prepare_edit_review(filename: str, options: EditReview, cache: ReviewSnapshots | None) -> PreparedFrameReview:
    REVIEW_LAYER_SELECTION.select(dict(options))
    return prepare_frame_review(filename, FrameReviewOptions(**dict(options)), cache)


async def render_frame_review(request: PreparedFrameReview, *, diagnose: bool = False) -> RenderedFrameReview:
    filename, options = request.filename, request.options
    frame_index, region, refs = options.frame_index, options.region, request.refs
    if is_raster_image(filename):
        selected_region, rgba = read_raster_rgba(filename, region)
        sample = ReviewSample(region=selected_region, layers=[])
        cel_rgba: list[bytes | None] = []
    else:
        try:
            sample, rgba, cel_rgba = await sample_frame(
                filename, frame_index, region, refs,
                max_pixels=request.max_layer_pixels,
            )
        except RegionBudgetError as exc:
            if exc.rejection is not None:
                raise sampling_budget_error(exc.rejection) from exc
            raise
    return render_frame_sample(request, sample, rgba, cel_rgba, diagnose=diagnose)


def render_frame_sample(
    request: PreparedFrameReview, sample: ReviewSample, rgba: bytes, cel_rgba: list[bytes | None], *, diagnose: bool,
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
        preview_targets: list[tuple[LayerPath | None, bytes | None]] = []
        if preview_mode != "layer":
            preview_targets.append((None, rgba))
        if preview_mode != "composite":
            preview_targets.extend((layer.layer_name, raw) for layer, raw in zip(sample.layers, cel_rgba, strict=True))

        layouts = plan_frame_review(
            selected,
            layer_count=len(sample.layers),
            batch_layers=layer_names is not None,
            preview_mode=preview_mode,
            scale=options.preview_scale,
            backgrounds=request.backgrounds,
            show_grid=options.show_grid,
            thumbnails=options.thumbnail_sizes,
            diagnostic_views=options.diagnostic_views,
            tile_preview=options.tile_preview,
        ).require_layouts()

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

        targets: list[tuple[PreviewView, LayerPath | None, bytes | None]] = [
            ("color", path, raw) for path, raw in preview_targets
        ]
        for layer_path, raw in preview_targets:
            targets.extend((view, layer_path, raw) for view in layouts if view != "color")
        images: list[bytes] = []
        for index, (view, layer_path, raw) in enumerate(targets):
            layout = layouts[view]
            preview = directory / f"{review_id}-{index}-{layout.scale}x.png"
            previews.append(ReviewPreview(kind="composite" if layer_path is None else "layer",
                                          layer_name=layer_path, png=str(preview), view=view))
            layout.render(raw).save(preview)
            images.append(preview.read_bytes())

        saved_preview: str | None = None
        if save_target is not None:
            publish_preview(Path(previews[0].png), save_target, inputs=[request.project])
            saved_preview = str(save_target.path)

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
                preview_scale=layouts["color"].scale, snapshot_id=snapshot_id,
            )
            warnings = _review_warnings(rgba, sample.layers, cel_rgba) if diagnose else []
            return RenderedFrameReview(frame, images, warnings)
    except BaseException:
        for preview in previews:
            Path(preview.png).unlink(missing_ok=True)
        raise


async def review_after_write(
    request: PreparedFrameReview, write_status: WriteStatus,
) -> EditReviewOutcome:
    try:
        current = request
        if request.save_target is not None:
            project = input_file(Path(request.filename), "filename")
            check_paths([project], [request.save_target])
            current = replace(request, project=project)
        rendered = await render_frame_review(current, diagnose=True)
    except (ToolError, OSError) as exc:
        return EditReviewOutcome(write_status=write_status, review=review_failure(exc), warnings=[], images=[])
    return EditReviewOutcome(
        write_status=write_status, review=rendered.frame, warnings=rendered.warnings, images=rendered.images,
    )


def _review_warnings(rgba: bytes, layers: list[LayerSample], cels: list[bytes | None]) -> list[ReviewWarning]:
    warnings = []
    if not any(rgba[3::4]):
        warnings.append(ReviewWarning(code="transparent_composite", message="The visible composite is transparent in the reviewed region."))
    for layer, raw in zip(layers, cels, strict=True):
        if raw is None:
            warnings.append(ReviewWarning(code="missing_cel", layer_name=layer.layer_name, message="This layer has no cel on the reviewed frame."))
        elif not any(raw[3::4]):
            warnings.append(ReviewWarning(code="transparent_cel", layer_name=layer.layer_name, message="This cel is transparent in the reviewed region. Check the edited layer and region."))
    return warnings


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


def review_target_args(review: FrameReview, requested: EditReview) -> dict[str, Any]:
    target: dict[str, Any] = {
        **requested.model_dump(
            include={"backgrounds", "thumbnail_sizes", "preview_mode", "diagnostic_views", "show_grid", "tile_preview"},
            exclude_defaults=True,
        ),
        "frame_index": review.frame,
        "region": review.region.model_dump(),
        "grid_mode": "none",
        "preview_scale": requested.preview_scale,
    }
    if review.cel is not None:
        target["layer_name"] = review.cel.layer_name
    elif review.cels:
        target["layer_names"] = [cel.layer_name for cel in review.cels]
    if review.snapshot_id is not None:
        target["before_id"] = review.snapshot_id
    return target


def reviewed_edit_step(review: FrameReview, target: dict[str, Any], fallback_layer: LayerPath | None = None) -> NextStep:
    selections = review.selected_cels
    if not selections and fallback_layer is None:
        return next_step(
            "get_sprite_info",
            when="choose a drawable layer in the project",
            args={"filename": review.filename},
        )

    args: dict[str, Any] = {"filename": review.filename, "review": target}
    if review.cel is not None and review.cel.edit is not None:
        when = "modify a copy of cel.edit with its palette; preserve unchanged pixels because dots erase in this rectangle"
    elif any(cel.edit is not None for cel in review.cels):
        when = "modify copies of non-null cels[].edit grids with their palettes; dots erase inside each rectangle"
    else:
        args["frame_index"] = review.frame
        layer = next((cel.layer_name for cel in selections if cel.status != "missing_cel"), fallback_layer)
        action = "refine the large shapes before details"
        if layer is None:
            layer = selections[0].layer_name
            action = "create a new cel"
        when = (
            f"{action} on layer_name={json.dumps(layer, ensure_ascii=False)}. "
            "Supply rows, position and character palette; dots skip unless erase_transparent=true."
        )
    return next_step("draw_sprite_maps", when=when, args=args, missing=("maps",))


def inline_review_steps(
    review: FrameReview | ReviewFailure,
    requested: EditReview,
    filename: str,
    edited_layer: LayerPath | None = None,
) -> list[NextStep]:
    if isinstance(review, ReviewFailure):
        if review.preview_budget is not None and review.preview_budget.retry_preview_scale is not None:
            target = requested.model_dump(exclude_none=True, exclude={"save_preview_to"})
            target["preview_scale"] = review.preview_budget.retry_preview_scale
            return [next_step(
                "review_frame",
                when="retry only the failed preview at the recommended scale",
                args={"filename": filename, **target},
            )]
        target = requested.model_dump(exclude_none=True, exclude={"save_preview_to", "before_id"})
        if review.preview_budget is not None:
            target.pop("region", None)
            return [next_step(
                "review_frame",
                when="choose a smaller region and review separately without the previous baseline",
                args={"filename": filename, **target, "preview_scale": "auto"},
                missing=("region",),
            )]
        if review.sampling_budget is not None:
            target.pop("region", None)
            return [next_step(
                "review_frame",
                when="choose a smaller region or fewer layers and review separately without the previous baseline",
                args={"filename": filename, **target},
                missing=("region",),
            )]
        return [next_step(
            "review_frame",
            when="correct the failed inline review target and retry separately",
            args={"filename": filename, **target},
        )]

    return [
        reviewed_edit_step(review, review_target_args(review, requested), edited_layer),
        *_quality_steps(review),
        export_frame_step(filename, review.frame),
    ]


def _quality_steps(review: FrameReview) -> list[NextStep]:
    followup = plan_quality_followup(review.region)
    if followup is None:
        return []
    args: dict[str, Any] = {
        "filename": review.filename, "frame_index": review.frame,
        "region": review.region.model_dump(), "checks": list(followup.checks),
    }
    layer = review.previews[0].layer_name
    if layer is not None:
        if not any(cel.layer_name == layer and cel.status != "missing_cel" for cel in review.selected_cels):
            return []
        args["layer_name"] = layer
    return [next_step("inspect_pixel_quality", when=followup.when, args=args)]


def frame_review_steps(review: FrameReview, requested: FrameReviewOptions) -> list[NextStep]:
    filename, frame, region = review.filename, review.frame, review.region
    inspections = _quality_steps(review)
    if is_raster_image(filename):
        size = {"width": region.width, "height": region.height}
        return [*reference_steps(filename, size), *inspections]

    target = review_target_args(review, requested)
    steps: list[NextStep] = []
    selections = review.selected_cels
    unread = [cel for cel in selections if cel.status in ("omitted", "palette_capacity")]
    if unread:
        grid = {"filename": filename, **target, "grid_mode": "full"}
        if review.cels:
            grid["layer_names"] = [cel.layer_name for cel in unread]
        if any(cel.status == "palette_capacity" for cel in unread):
            del grid["region"]
            grid.pop("before_id", None)
            steps.append(next_step(
                "review_frame", args=grid, missing=("region",),
                when="choose a smaller region for an exact edit grid and a fresh baseline before patching",
            ))
        else:
            steps.append(next_step(
                "review_frame", args=grid,
                when="read the full cel edit grids and their palettes before patching these layers",
            ))
    if not unread or any(cel.edit is not None for cel in selections):
        steps.append(reviewed_edit_step(review, target))
        if review.snapshot_id:
            steps.append(next_step(
                "review_frame",
                when="verify pixel changes against this baseline after editing",
                args={"filename": filename, **target},
            ))
    return [*steps, *inspections, export_frame_step(filename, frame)]
