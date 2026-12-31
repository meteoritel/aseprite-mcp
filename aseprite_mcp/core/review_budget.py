"""Unified review feasibility, sampling budgets, preview layout planning, and crop suggestions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil, isqrt
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

from .contracts import ContractModel, Region, StructuredToolError
from .pixel_metrics import LARGE_REGION_CHECKS, REVIEW_QUALITY_CHECKS, QualityCheck, SymmetryAxis, quality_pixel_limit
from .pixel_sample import MAX_LAYER_REVIEW_PIXELS, SamplingBudgetRejection
from .preview_render import (
    DiagnosticView, FramePreviewLayout, PreviewBudgetError, PreviewBudgetStatus, PreviewScale, PreviewView,
    ThumbnailSize, plan_frame_preview,
)
from .region_read import MAX_REGION_PIXELS
from .sheets import ParsedBackground, parse_backgrounds

type PreviewMode = Literal["composite", "layer", "both"]


class SamplingBudgetStatus(ContractModel):
    kind: Literal["region_pixels", "layer_pixels", "raw_pixels", "cel_pixels"]
    region: Region
    layer_count: int = 0
    required_pixels: int
    max_pixels: int
    suggested_region: Region | None = None


class QualityBudgetPayload(ContractModel):
    kind: Literal["quality_read_budget"] = "quality_read_budget"
    region: Region
    required_pixels: int
    max_pixels: int
    checks: list[QualityCheck]
    suggested_region: Region | None = None


class SamplingBudgetError(StructuredToolError):
    def __init__(self, message: str, budget: SamplingBudgetStatus):
        super().__init__(message, budget)
        self.budget = budget

    @property
    def suggested_region(self) -> Region | None:
        return self.budget.suggested_region


class QualityBudgetError(StructuredToolError):
    def __init__(self, message: str, plan: "QualityReadPlan"):
        payload = QualityBudgetPayload(
            region=plan.region,
            required_pixels=plan.required_pixels,
            max_pixels=plan.max_pixels,
            checks=list(plan.checks),
            suggested_region=plan.suggested_region,
        )
        super().__init__(message, payload)
        self.plan = plan
        self.budget = payload

    @property
    def suggested_region(self) -> Region | None:
        return self.plan.suggested_region


@dataclass(frozen=True, slots=True)
class FrameReviewPlan:
    region: Region
    layouts: dict[PreviewView, FramePreviewLayout] | None = None
    sampling_budget: SamplingBudgetStatus | None = None
    preview_budget: PreviewBudgetStatus | None = None
    preview_error: str | None = None

    @property
    def feasible(self) -> bool:
        return self.layouts is not None

    @property
    def retry_preview_scale(self) -> int | None:
        if self.preview_budget is None:
            return None
        return self.preview_budget.retry_preview_scale

    @property
    def needs_crop(self) -> bool:
        if self.feasible:
            return False
        if self.sampling_budget is not None:
            return True
        return self.retry_preview_scale is None

    @property
    def suggested_region(self) -> Region | None:
        if self.sampling_budget is None:
            return None
        return self.sampling_budget.suggested_region

    def require_layouts(self) -> dict[PreviewView, FramePreviewLayout]:
        if self.layouts is not None:
            return self.layouts
        if self.sampling_budget is not None:
            raise sampling_budget_error(self.sampling_budget)
        assert self.preview_budget is not None and self.preview_error is not None
        raise PreviewBudgetError(self.preview_error, self.preview_budget)


@dataclass(frozen=True, slots=True)
class QualityReadPlan:
    region: Region
    checks: tuple[QualityCheck, ...]
    max_pixels: int
    required_pixels: int
    suggested_region: Region | None = None

    @property
    def feasible(self) -> bool:
        return self.required_pixels <= self.max_pixels


@dataclass(frozen=True, slots=True)
class QualityFollowupPlan:
    checks: tuple[QualityCheck, ...]
    when: str


def check_symmetry_axis(region: Region, axis: SymmetryAxis) -> None:
    """Validate that a symmetry axis falls inside the sampled region."""
    vertical = axis.orientation == "vertical"
    origin = region.x if vertical else region.y
    length = region.width if vertical else region.height
    if not origin <= axis.coordinate <= origin + length - 1:
        raise ToolError("symmetry_axis.coordinate is outside the sampled region")


def _axis_inside(region: Region, axis: SymmetryAxis) -> bool:
    vertical = axis.orientation == "vertical"
    origin = region.x if vertical else region.y
    length = region.width if vertical else region.height
    return origin <= axis.coordinate <= origin + length - 1


def suggest_crop_region(
    region: Region,
    max_area: int,
    *,
    symmetry_axis: SymmetryAxis | None = None,
) -> Region | None:
    """Compute a bounded sub-region fitting within max_area while preserving symmetry_axis."""
    if symmetry_axis is not None:
        check_symmetry_axis(region, symmetry_axis)
    if max_area < 1:
        return None

    width = min(region.width, isqrt(max_area))
    if width < 1:
        return None
    height = min(region.height, max_area // width)
    if height < 1:
        return None
    width = min(region.width, max_area // height)

    x, y = region.x, region.y
    if symmetry_axis is not None:
        half_pixel = symmetry_axis.coordinate % 1 != 0
        if symmetry_axis.orientation == "vertical":
            if half_pixel and width < 2:
                if region.width < 2 or max_area < 2:
                    return None
                width = 2
                height = min(region.height, max_area // width)
            x = min(max(region.x, ceil(symmetry_axis.coordinate) - width + 1), region.x + region.width - width)
        else:
            if half_pixel and height < 2:
                if region.height < 2 or max_area < 2:
                    return None
                height = 2
                width = min(region.width, max_area // height)
            y = min(max(region.y, ceil(symmetry_axis.coordinate) - height + 1), region.y + region.height - height)

    window = Region(x=x, y=y, width=width, height=height)
    if symmetry_axis is not None and not _axis_inside(window, symmetry_axis):
        return None
    return window


def layer_review_pixel_limit(*, batch_layers: bool, preview_mode: PreviewMode) -> int | None:
    if batch_layers or preview_mode != "composite":
        return MAX_LAYER_REVIEW_PIXELS
    return None


def check_frame_sampling_budget(
    region: Region,
    *,
    layer_count: int,
    batch_layers: bool,
    preview_mode: PreviewMode,
) -> SamplingBudgetStatus | None:
    """Check whether native frame + layer sampling fits within pixel and raw-file budgets."""
    area = region.width * region.height
    max_layer_pixels = layer_review_pixel_limit(batch_layers=batch_layers, preview_mode=preview_mode)
    if max_layer_pixels is not None:
        factor = 1 + layer_count
        required = area * factor
        if required > max_layer_pixels:
            suggested = suggest_crop_region(region, max_layer_pixels // factor)
            return SamplingBudgetStatus(
                kind="region_pixels" if layer_count == 0 else "layer_pixels",
                region=region,
                layer_count=layer_count,
                required_pixels=required,
                max_pixels=max_layer_pixels,
                suggested_region=suggested,
            )

    if layer_count > 0 and area * layer_count > MAX_REGION_PIXELS:
        suggested = suggest_crop_region(region, MAX_REGION_PIXELS // layer_count)
        return SamplingBudgetStatus(
            kind="raw_pixels",
            region=region,
            layer_count=layer_count,
            required_pixels=area * layer_count,
            max_pixels=MAX_REGION_PIXELS,
            suggested_region=suggested,
        )
    return None


def sampling_budget_status(source: SamplingBudgetRejection | SamplingBudgetStatus) -> SamplingBudgetStatus:
    if isinstance(source, SamplingBudgetStatus):
        return source
    if source.kind == "layer_pixels":
        divisor = max(1, 1 + source.layer_count)
    else:
        divisor = max(1, source.layer_count)
    suggested = suggest_crop_region(source.region, source.max_pixels // divisor)
    return SamplingBudgetStatus(
        kind=source.kind,
        region=source.region,
        layer_count=source.layer_count,
        required_pixels=source.required_pixels,
        max_pixels=source.max_pixels,
        suggested_region=suggested,
    )


def sampling_budget_error(source: SamplingBudgetRejection | SamplingBudgetStatus) -> SamplingBudgetError:
    status = sampling_budget_status(source)
    if status.kind == "layer_pixels":
        base = "Layer review exceeds the pixel budget. Choose a smaller region or fewer layers."
    elif status.kind == "raw_pixels":
        base = "Layer review exceeds the pixel file budget. Choose a smaller region or fewer layers."
    elif status.kind == "cel_pixels":
        base = "Cel samples exceed the pixel budget. Choose a smaller region or frame range."
    else:
        base = "Pixel region exceeds the read budget. Choose a smaller region."
    return SamplingBudgetError(base, status)


def plan_frame_review(
    region: Region,
    *,
    layer_count: int = 0,
    batch_layers: bool = False,
    preview_mode: PreviewMode = "composite",
    scale: PreviewScale = "auto",
    backgrounds: list[ParsedBackground] | None = None,
    show_grid: bool = False,
    thumbnails: list[ThumbnailSize] | None = None,
    diagnostic_views: Sequence[DiagnosticView] | None = None,
    tile_preview: bool = False,
    check_sampling: bool = True,
) -> FrameReviewPlan:
    """Plan native sampling and preview rendering feasibility from a single rule source."""
    if preview_mode != "composite" and layer_count == 0:
        raise ToolError("Layer previews require layer_name or layer_names")

    if check_sampling:
        sampling_budget = check_frame_sampling_budget(
            region, layer_count=layer_count, batch_layers=batch_layers, preview_mode=preview_mode,
        )
        if sampling_budget is not None:
            return FrameReviewPlan(region=region, sampling_budget=sampling_budget)

    target_count = (1 if preview_mode != "layer" else 0) + (layer_count if preview_mode != "composite" else 0)
    extra_views: tuple[PreviewView, ...] = tuple(diagnostic_views or ())
    if tile_preview:
        extra_views += ("tile",)
    parsed_backgrounds = parse_backgrounds(None) if backgrounds is None else backgrounds
    try:
        layouts = plan_frame_preview(
            (region.width, region.height),
            scale=scale,
            backgrounds=parsed_backgrounds,
            show_grid=show_grid,
            origin=(region.x, region.y),
            thumbnails=thumbnails,
            image_count=target_count,
            extra_views=extra_views,
        )
    except PreviewBudgetError as exc:
        return FrameReviewPlan(region=region, preview_budget=exc.budget, preview_error=str(exc))
    return FrameReviewPlan(region=region, layouts=layouts)


def plan_quality_read(
    region: Region,
    checks: Sequence[QualityCheck],
    *,
    symmetry_axis: SymmetryAxis | None = None,
) -> QualityReadPlan:
    """Plan pixel quality inspection feasibility and bounded crop recovery."""
    selected = tuple(checks)
    limit = quality_pixel_limit(selected)
    area = region.width * region.height
    if area <= limit:
        if symmetry_axis is not None:
            check_symmetry_axis(region, symmetry_axis)
        return QualityReadPlan(region=region, checks=selected, max_pixels=limit, required_pixels=area)

    suggested = suggest_crop_region(region, limit, symmetry_axis=symmetry_axis)
    return QualityReadPlan(
        region=region, checks=selected, max_pixels=limit, required_pixels=area, suggested_region=suggested,
    )


def quality_budget_error(plan: QualityReadPlan) -> QualityBudgetError:
    region = plan.region
    if plan.suggested_region is not None:
        retry = f"Retry with region={plan.suggested_region.model_dump_json()} for a local result only. "
    else:
        retry = "Choose a smaller region for a local result only. "
    return QualityBudgetError(
        f"Pixel region {region.width}x{region.height} ({plan.required_pixels} pixels) exceeds the read budget "
        f"of {plan.max_pixels} pixels for these checks. {retry}"
        "Reducing sample_limit does not reduce the read area.",
        plan,
    )


def plan_quality_followup(region: Region) -> QualityFollowupPlan | None:
    """Choose the largest feasible inspect_pixel_quality follow-up for a reviewed region."""
    area = region.width * region.height
    if area > quality_pixel_limit(LARGE_REGION_CHECKS):
        return None
    if area > quality_pixel_limit(REVIEW_QUALITY_CHECKS):
        return QualityFollowupPlan(
            checks=LARGE_REGION_CHECKS,
            when="measure alpha and connected components across the full region",
        )
    return QualityFollowupPlan(
        checks=REVIEW_QUALITY_CHECKS,
        when=("check alpha and detached islands (components); review isolated.samples at 1× before editing "
              "because intentional highlights can lack a same-RGBA neighbor"),
    )
