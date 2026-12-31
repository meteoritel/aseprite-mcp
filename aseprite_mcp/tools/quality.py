"""Structural and pixel diagnostics, with explicit repairs."""

from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AfterValidator, Field, field_validator

from ..core.contracts import ContractModel, FrameIndex, LayerRef, NextStep, Region, ToolOutput, unique_items
from ..core.editing import edit_output, execute_edit_operation, execute_edit_with_data
from ..core.file_publication import existing_target
from ..core.frame_review import EditReview
from ..core.image_read import is_raster_image, read_raster_rgba
from ..core.operations import run_operation
from ..core.pixel_metrics import (
    DEFAULT_QUALITY_CHECKS,
    PixelGrid, PixelQualityReport, QualityCheck, SymmetryAxis, alpha_counts, connected_components, isolated_pixels,
    isolated_replacements, luminance_values, outline_values, quality_pixel_limit, seam_values, symmetry_values,
)
from ..core.pixel_sample import MAX_LAYER_REVIEW_PIXELS, sample_cels, sample_frame
from ..core.region_read import RegionBudgetError
from ..core.results import AnimationAudit, EditReceipt, PixelEditReceipt, SanitizeReport, SceneValidation
from ..core.review_budget import (
    PreviewMode, check_symmetry_axis, plan_frame_review, plan_quality_read, quality_budget_error,
)
from ..core.sheets import parse_backgrounds
from ..core.state import prepare_filename
from ..core.workflow import edit_project_steps, inspect_project_steps, next_step, safe_next


QualityChecks = Annotated[
    list[QualityCheck], Field(min_length=1, max_length=7, json_schema_extra={"uniqueItems": True}),
    AfterValidator(unique_items),
]


def _pixel_quality_next(report: PixelQualityReport) -> list[NextStep]:
    region = report.region
    target: dict[str, Any] = {"filename": report.filename, "frame_index": report.frame}
    if report.layer_name is not None:
        target["layer_name"] = report.layer_name

    def review(when: str, **options: Any) -> NextStep:
        request = EditReview(frame_index=report.frame, preview_scale="auto", grid_mode="none", **options)
        args = {**target, **request.model_dump(exclude_unset=True)}
        preview_mode: PreviewMode = "layer" if report.layer_name is not None else "composite"
        if report.layer_name is not None:
            args["preview_mode"] = preview_mode
        plan = plan_frame_review(
            region,
            layer_count=1 if report.layer_name is not None else 0,
            preview_mode=preview_mode,
            scale=request.preview_scale,
            backgrounds=parse_backgrounds(request.backgrounds),
            show_grid=request.show_grid,
            thumbnails=request.thumbnail_sizes,
            diagnostic_views=request.diagnostic_views,
            tile_preview=request.tile_preview,
        )
        if not plan.feasible:
            return next_step("review_frame", when=f"choose a smaller region to {when}", args=args, missing=("region",))
        return next_step("review_frame", when=when, args={**args, "region": region.model_dump()})

    steps: list[NextStep] = []
    if report.alpha is not None and report.alpha.semi_transparent:
        steps.append(review("check intended alpha on contrasting backgrounds", backgrounds=["dark", "light"]))
    has_isolated = report.isolated is not None and report.isolated.count > 0
    has_islands = report.components is not None and report.components.count > 1
    if has_isolated or has_islands:
        when = "inspect disconnected islands and single-pixel specks at 1×"
        if has_isolated:
            when = "check isolated.samples at 1× against the source layer; keep intentional highlights and tips"
            if has_islands:
                when += " and check detached islands separately"
        steps.append(review(when, show_grid=True, thumbnail_sizes=["native"]))
    if has_isolated:
        if report.components is None:
            steps.append(next_step(
                "inspect_pixel_quality",
                when="check non-transparent connected components to distinguish floating specks from attached accents",
                args={**target, "region": region.model_dump(), "checks": ["components"]},
            ))
        if report.source == "composite":
            steps.append(next_step("get_sprite_info", when="identify the original cel before patching",
                                   args={"filename": report.filename}))
    if report.seams is not None and (report.seams.left_right.max_delta or report.seams.top_bottom.max_delta):
        steps.append(review("check the appearance of these tile edges in repetition", tile_preview=True))
    if report.symmetry is not None and report.symmetry.deviations:
        steps.append(review("check the silhouette near the reported extent deviations", diagnostic_views=["silhouette"]))
    return steps or [review("review the sampled artwork in context")]


async def inspect_pixel_quality(
    filename: str = "",
    frame_index: FrameIndex = 1,
    *,
    layer_name: LayerRef | None = None,
    region: Region | None = None,
    checks: QualityChecks | None = None,
    symmetry_axis: SymmetryAxis | None = None,
    component_connectivity: Literal[4, 8] = 8,
    sample_limit: Annotated[int, Field(ge=0, le=128)] = 32,
) -> ToolOutput[PixelQualityReport]:
    """Measure a frame or raster: 262144 pixels for alpha/components only, 65536 otherwise.

    Note: `isolated` counts fully opaque (alpha==255) pixels with no same-RGBA 8-neighbor
    (so highlights touching other colors still count). Request `components` to find
    disconnected non-transparent (alpha>0) islands or floating specks. `clean_isolated_pixels`
    uses a separate 4-neighbor dominant-color rule.

    Args:
        filename: Native project (defaults to the active file) or an explicit PNG, BMP or WebP path.
        frame_index: Frame number, starting at 1. Raster references support only frame 1.
        layer_name: Exact image layer path for raw RGB cel pixels. Omit for the visible composite.
        region: Omit for the whole canvas. Width × height includes transparent padding outside the source. Limit: 262144 pixels for alpha and/or components alone; 65536 otherwise. Cropping changes outline edges and connectivity.
        checks: Distinct checks. Defaults to alpha, isolated and outline. Add components for disconnected non-transparent islands, seams for repeat-unit edge jumps with interior baselines, luminance for sRGB perceptual luminance span, or symmetry for symmetric extents.
        symmetry_axis: Required with symmetry. Use a vertical or horizontal axis at an integer or half-integer source coordinate.
        component_connectivity: Neighborhood for the components check: 8 (default, keeps diagonal tips connected) or 4.
        sample_limit: Limits returned samples or components per check/direction, not pixels scanned. For outline, limits top_colors with one location per RGB. Zero keeps aggregates only.
    """
    selected_checks = DEFAULT_QUALITY_CHECKS if checks is None else tuple(checks)
    if ("symmetry" in selected_checks) != (symmetry_axis is not None):
        raise ToolError("Select the symmetry check and provide symmetry_axis together")
    limit = quality_pixel_limit(selected_checks)
    raster = is_raster_image(filename)
    if raster and (layer_name is not None or frame_index != 1):
        raise ToolError("Raster references support only frame_index=1 and no layer_name")
    filename = prepare_filename(filename, anchor=not raster)
    if region is not None:
        plan = plan_quality_read(region, selected_checks, symmetry_axis=symmetry_axis)
        if not plan.feasible:
            raise quality_budget_error(plan)
    try:
        if raster:
            selected, rgba = read_raster_rgba(filename, region, max_pixels=limit)
            report = PixelQualityReport(filename=filename, frame=frame_index, region=selected, source="raster")
        elif layer_name is None:
            sample, rgba, _ = await sample_frame(filename, frame_index, region, [], max_pixels=limit)
            report = PixelQualityReport(filename=filename, frame=frame_index, region=sample.region, source="composite")
        else:
            cels = await sample_cels(filename, layer_name, frame_index, frame_index, region, max_pixels=limit)
            if frame_index not in cels.frames:
                raise ToolError(f"No cel on layer {cels.layer_name!r} at frame {frame_index}")
            rgba = cels.frames[frame_index]
            report = PixelQualityReport(filename=filename, frame=frame_index, region=cels.region,
                                        source="cel", layer_name=cels.layer_name)
    except RegionBudgetError as exc:
        plan = plan_quality_read(exc.region, selected_checks, symmetry_axis=symmetry_axis)
        raise quality_budget_error(plan) from exc

    grid = PixelGrid(report.region, rgba)
    if symmetry_axis is not None:
        check_symmetry_axis(report.region, symmetry_axis)
        report.symmetry = symmetry_values(grid, symmetry_axis, sample_limit)
    if "alpha" in selected_checks:
        report.alpha = alpha_counts(grid, sample_limit)
    if "isolated" in selected_checks:
        report.isolated = isolated_pixels(grid, sample_limit)
    if "outline" in selected_checks:
        report.outline = outline_values(grid, sample_limit)
    if "seams" in selected_checks:
        report.seams = seam_values(grid, sample_limit)
    if "components" in selected_checks:
        report.components = connected_components(grid, component_connectivity, sample_limit)
    if "luminance" in selected_checks:
        report.luminance = luminance_values(grid, sample_limit)
    return ToolOutput(summary="Pixel quality inspection", data=report, next=safe_next(_pixel_quality_next, report))


async def clean_isolated_pixels(
    filename: str = "",
    *,
    layer_name: LayerRef,
    frame_index: FrameIndex = 1,
    region: Region | None = None,
    protect_diagonals: bool = True,
) -> ToolOutput[PixelEditReceipt]:
    """Replace isolated opaque pixels with a uniquely dominant adjacent color in one RGB cel.

    Args:
        filename: Native project, defaulting to the active file.
        layer_name: Existing leaf image layer or exact path segments.
        frame_index: Target frame, starting at 1.
        region: Optional edit rectangle in canvas coordinates. Adjacent pixels can inform the edit without being changed.
        protect_diagonals: Keep isolated pixels connected to a same-color diagonal neighbor.
    """
    filename = prepare_filename(filename)
    destination = existing_target(Path(filename))
    sampled = await sample_cels(filename, layer_name, frame_index, frame_index, region,
                                max_pixels=MAX_LAYER_REVIEW_PIXELS, margin=1)
    if frame_index not in sampled.frames:
        raise ToolError(f"No cel on layer {sampled.layer_name!r} at frame {frame_index}")
    grid = PixelGrid(sampled.sampled_region, sampled.frames[frame_index])
    replacements = isolated_replacements(grid, sampled.region, protect_diagonals=protect_diagonals)
    count = 0
    if replacements:
        _, count = await execute_edit_with_data("clean_isolated_pixels", {
            "layer_name": sampled.layer_name, "frame_index": frame_index, "replacements": replacements,
        }, int, filename=filename, destination=destination)
    return ToolOutput(
        summary=f"Cleaned {count} isolated pixels",
        data=PixelEditReceipt(filename=filename, layer_paths=[sampled.layer_name], frame=frame_index, changed_pixels=count),
        next=safe_next(edit_project_steps, filename, frame_index),
    )


class LayerFrameRange(ContractModel):
    layer: LayerRef
    ranges: Annotated[list[tuple[FrameIndex, FrameIndex]], Field(min_length=1)]

    @field_validator("ranges")
    @classmethod
    def ordered_ranges(cls, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if any(start > end for start, end in ranges):
            raise ValueError("A layer frame range must end at or after its start")
        return ranges


class OverlapPair(ContractModel):
    a: LayerRef
    b: LayerRef


def _audit_options(
    start: int, end: int | None, layers: list[LayerRef] | None, ranges: list[LayerFrameRange] | None,
    pairs: list[OverlapPair] | None, report_bounds: bool, max_overlaps: int,
) -> dict:
    return {
        "start_frame": start, "end_frame": end, "layer_names": layers,
        "ranges": [entry.model_dump() for entry in ranges] if ranges is not None else [],
        "pairs": [entry.model_dump() for entry in pairs] if pairs is not None else [],
        "report_bounds": report_bounds, "max_overlaps": max_overlaps,
    }


async def ensure_layers_present(filename: str = "", *, layer_names: Annotated[list[LayerRef], Field(min_length=1)], start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None) -> ToolOutput[EditReceipt]:
    """Create missing cels on existing image layers; every requested layer must resolve.

    Args:
        filename: Project, defaulting to the active file.
        layer_names: Existing leaf image layer names or exact path arrays. No layers are created.
        start_frame: First frame, 1-based.
        end_frame: Last frame, inclusive; omitted means the final frame.
    """
    filename = prepare_filename(filename)
    execution = await execute_edit_operation(
        "ensure_layers_present", {"layer_names": layer_names, "start_frame": start_frame, "end_frame": end_frame}, filename,
    )
    return edit_output("Ensured cels on every requested layer", filename, execution, frame=start_frame)


async def validate_scene(filename: str = "", *, required_layers: Annotated[list[LayerRef], Field(min_length=1)], start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None) -> ToolOutput[SceneValidation]:
    """Check requested layers and cels, including exact nested paths.

    Args:
        filename: Project, defaulting to the active file.
        required_layers: Explicit layer requirements; this checks structure, not artistic quality.
        start_frame: First frame, 1-based.
        end_frame: Last inclusive frame, or the end of the timeline.
    """
    filename = prepare_filename(filename)
    result = await run_operation(
        "validate_scene", {"required_layers": required_layers, "start_frame": start_frame, "end_frame": end_frame},
        SceneValidation, filename=filename,
    )
    return ToolOutput(
        summary="Scene layer and cel requirements checked",
        data=result,
        next=safe_next(inspect_project_steps, filename, start_frame),
    )


async def audit_animation(filename: str = "", start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None,
                          layer_names: list[LayerRef] | None = None,
                          overlap_pairs: list[OverlapPair] | None = None,
                          layer_frame_ranges: list[LayerFrameRange] | None = None,
                          report_cels: bool = False, report_bounds: bool = False,
                          max_overlaps: Annotated[int, Field(ge=0)] = 200,
                          max_out_of_range: Annotated[int, Field(ge=0)] = 200) -> ToolOutput[AnimationAudit]:
    """Audit leaf-layer cel bounds and activity across an inclusive frame range.

    Args:
        filename: Project to audit. Defaults to the active project.
        start_frame: First frame to audit.
        end_frame: Last frame to audit, inclusive. Defaults to the last project frame.
        layer_names: Exact targets; omitted selects all nested leaf layers.
        overlap_pairs: Pairs of layer references in fields a and b.
        layer_frame_ranges: Each entry names a layer and its inclusive frame ranges.
        report_cels: Include cel entries per frame.
        report_bounds: Include cel bounds; overlaps compare bounding rectangles.
        max_overlaps: Maximum overlap samples.
        max_out_of_range: Maximum out-of-range samples.
    """
    filename = prepare_filename(filename)
    opts = _audit_options(start_frame, end_frame, layer_names, layer_frame_ranges, overlap_pairs, report_bounds, max_overlaps)
    opts.update(report_cels=report_cels, max_out_of_range=max_out_of_range)
    result = await run_operation("audit_animation", opts, AnimationAudit, filename=filename)
    return ToolOutput(
        summary="Animation structure audited",
        data=result.model_dump(exclude_unset=True),
        next=safe_next(inspect_project_steps, filename, start_frame),
    )


async def animation_sanitize(filename: str = "", start_frame: FrameIndex = 1, end_frame: FrameIndex | None = None,
                             layer_names: list[LayerRef] | None = None, layer_order: list[LayerRef] | None = None,
                             layer_frame_ranges: list[LayerFrameRange] | None = None,
                             ensure_layers: list[LayerRef] | None = None, overlap_pairs: list[OverlapPair] | None = None,
                             report_bounds: bool = False, max_overlaps: Annotated[int, Field(ge=0)] = 200,
                             ignore_full_canvas_overlaps: bool = True,
                             out_of_range_action: Literal["set_opacity_zero", "delete_cels", "none"] = "set_opacity_zero",
                             out_of_range_opacity: Annotated[int, Field(ge=0, le=255)] = 0,
                             report_only: bool = False, include_stats: bool = True) -> ToolOutput[SanitizeReport]:
    """Repair cel activity and optionally reorder sibling layers, or report proposed effects.

    Args:
        filename: Project to inspect or edit. Defaults to the active project.
        start_frame: First frame to inspect.
        end_frame: Last frame to inspect, inclusive. Defaults to the last project frame.
        layer_names: Targets; omitted selects every nested leaf layer.
        layer_order: Existing sibling leaf layers in bottom-to-top order; mixed parents fail.
        layer_frame_ranges: Each entry names a layer and its inclusive frame ranges.
        ensure_layers: Existing image layers whose missing cels should be created.
        overlap_pairs: Pairs of layer references in fields a and b.
        report_bounds: Include both cel bounding rectangles in overlap samples.
        max_overlaps: Maximum number of overlap samples in the report.
        ignore_full_canvas_overlaps: Skip comparisons involving full-canvas cels.
        out_of_range_action: Action for cels outside their allowed activity ranges.
        out_of_range_opacity: Replacement opacity (0-255) for the set_opacity_zero action.
        report_only: Report effects without saving or changing the project.
        include_stats: Include per-layer cel and frame counts in layer_stats.
    """
    filename = prepare_filename(filename)
    opts = _audit_options(start_frame, end_frame, layer_names, layer_frame_ranges, overlap_pairs, report_bounds, max_overlaps)
    opts.update(
        layer_order=layer_order, ensure_layers=ensure_layers,
        report_only=report_only, include_stats=include_stats,
        ignore_full_canvas_overlaps=ignore_full_canvas_overlaps,
        out_of_range_action=out_of_range_action, out_of_range_opacity=out_of_range_opacity,
    )
    _, result = await execute_edit_with_data("animation_sanitize", opts, SanitizeReport, filename=filename)
    return ToolOutput(
        summary="Animation repair report" if report_only else "Animation consistency processed",
        data=result.model_dump(exclude_unset=True),
        next=safe_next(edit_project_steps, filename, start_frame),
    )
