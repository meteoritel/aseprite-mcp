"""Pure planning matrix and execution-consistency tests for unified review and quality budgets."""

from PIL import Image
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.pixel_metrics import DEFAULT_QUALITY_CHECKS, LARGE_REGION_CHECKS, SymmetryAxis
from aseprite_mcp.core.pixel_sample import MAX_LAYER_REVIEW_PIXELS, SamplingBudgetRejection
from aseprite_mcp.core.preview_render import PreviewBudgetError
from aseprite_mcp.core.region_read import MAX_REGION_PIXELS
from aseprite_mcp.core.review_budget import (
    QualityBudgetError,
    SamplingBudgetError,
    layer_review_pixel_limit,
    plan_frame_review,
    plan_quality_followup,
    plan_quality_read,
    quality_budget_error,
    sampling_budget_error,
    suggest_crop_region,
)
from aseprite_mcp.core.sheets import parse_backgrounds
from aseprite_mcp.tools import quality, review
from support import run

pytestmark = pytest.mark.unit


def _contains_region(outer: Region, inner: Region) -> bool:
    return (
        inner.x >= outer.x
        and inner.y >= outer.y
        and inner.x + inner.width <= outer.x + outer.width
        and inner.y + inner.height <= outer.y + outer.height
    )


def test_frame_review_plan_matrix_covers_feasible_downscale_preview_crop_and_sampling_crop():
    # Auto scale fits wide diagnostic strip by choosing largest fitting integer scale (3x).
    fitted = plan_frame_review(
        Region(width=256, height=54),
        scale="auto",
        backgrounds=parse_backgrounds(["light", "#ebd8af"]),
        diagnostic_views=("grayscale",),
    )
    assert fitted.feasible and not fitted.needs_crop and fitted.retry_preview_scale is None
    assert fitted.require_layouts()["color"].scale == 3

    # Explicit integer scale never silently downgrades and reports exact retry_preview_scale.
    explicit_over = plan_frame_review(
        Region(width=256, height=54),
        scale=4,
        backgrounds=parse_backgrounds(["light", "#ebd8af"]),
        diagnostic_views=("grayscale",),
    )
    assert not explicit_over.feasible
    assert not explicit_over.needs_crop
    assert explicit_over.retry_preview_scale == 3
    with pytest.raises(PreviewBudgetError) as exc_info:
        explicit_over.require_layouts()
    assert exc_info.value.budget.retry_preview_scale == 3

    # Even 1x exceeds max_edge -> requires cropping, no retry scale.
    uncropped_edge = plan_frame_review(Region(width=2001, height=1), scale="auto")
    assert not uncropped_edge.feasible and uncropped_edge.needs_crop and uncropped_edge.retry_preview_scale is None
    assert uncropped_edge.preview_budget is not None and uncropped_edge.preview_budget.edge_exceeded

    # Layer preview enforces area * (1 + layer_count) <= MAX_LAYER_REVIEW_PIXELS.
    exact_layer_fit = plan_frame_review(
        Region(width=256, height=128), layer_count=1, preview_mode="layer", scale="auto",
    )
    assert exact_layer_fit.feasible

    over_layer = plan_frame_review(
        Region(x=10, y=20, width=256, height=129), layer_count=1, preview_mode="layer", scale="auto",
    )
    assert not over_layer.feasible and over_layer.needs_crop
    assert over_layer.sampling_budget is not None
    assert over_layer.sampling_budget.kind == "layer_pixels"
    assert over_layer.sampling_budget.required_pixels == 256 * 129 * 2
    assert over_layer.sampling_budget.max_pixels == MAX_LAYER_REVIEW_PIXELS
    crop = over_layer.suggested_region
    assert crop is not None and _contains_region(over_layer.region, crop)
    assert plan_frame_review(crop, layer_count=1, preview_mode="layer", scale="auto").feasible
    with pytest.raises(SamplingBudgetError) as sampling_exc:
        over_layer.require_layouts()
    assert sampling_exc.value.suggested_region == crop

    # Single layer_name with composite preview skips layer pixel cap, but still respects MAX_REGION_PIXELS.
    assert layer_review_pixel_limit(batch_layers=False, preview_mode="composite") is None
    assert layer_review_pixel_limit(batch_layers=True, preview_mode="composite") == MAX_LAYER_REVIEW_PIXELS
    assert layer_review_pixel_limit(batch_layers=False, preview_mode="layer") == MAX_LAYER_REVIEW_PIXELS
    raw_over = plan_frame_review(
        Region(width=2048, height=2049), layer_count=1, batch_layers=False, preview_mode="composite",
    )
    assert not raw_over.feasible and raw_over.sampling_budget is not None
    assert raw_over.sampling_budget.kind == "raw_pixels"
    assert raw_over.sampling_budget.max_pixels == MAX_REGION_PIXELS
    assert raw_over.suggested_region is not None
    assert raw_over.suggested_region.width * raw_over.suggested_region.height <= MAX_REGION_PIXELS

    # Non-composite preview without any selected layer is invalid.
    with pytest.raises(ToolError, match="require layer_name or layer_names"):
        plan_frame_review(Region(width=16, height=16), layer_count=0, preview_mode="layer")


def test_quality_plan_crop_bounds_symmetry_and_unfeasible_edge_cases():
    # Asymmetric region with negative origin preserves bounds and area cap.
    outer = Region(x=-12, y=-8, width=600, height=200)
    plan = plan_quality_read(outer, DEFAULT_QUALITY_CHECKS)
    assert not plan.feasible and plan.max_pixels == 65_536 and plan.required_pixels == 120_000
    assert plan.suggested_region is not None
    assert _contains_region(outer, plan.suggested_region)
    assert plan_quality_read(plan.suggested_region, DEFAULT_QUALITY_CHECKS).feasible

    # Large-region checks fit the same 600x200 area without cropping.
    large = plan_quality_read(outer, LARGE_REGION_CHECKS)
    assert large.feasible and large.suggested_region is None

    # Symmetry axis at extreme right/bottom boundary stays inside both outer and cropped regions.
    for orientation, coordinate in [
        ("vertical", outer.x + outer.width - 1),
        ("vertical", outer.x + outer.width - 1.5),
        ("vertical", outer.x + 0.5),
        ("horizontal", outer.y + outer.height - 1),
        ("horizontal", outer.y + outer.height - 1.5),
    ]:
        axis = SymmetryAxis(orientation=orientation, coordinate=coordinate)
        sym_plan = plan_quality_read(outer, ("symmetry",), symmetry_axis=axis)
        assert not sym_plan.feasible and sym_plan.suggested_region is not None
        assert _contains_region(outer, sym_plan.suggested_region)
        assert plan_quality_read(sym_plan.suggested_region, ("symmetry",), symmetry_axis=axis).feasible

    # Half-pixel symmetry axis cannot fit inside a 1-pixel budget -> returns None instead of invalid crop.
    half_axis = SymmetryAxis(orientation="vertical", coordinate=2.5)
    assert suggest_crop_region(Region(x=0, y=0, width=10, height=10), 1, symmetry_axis=half_axis) is None
    assert suggest_crop_region(Region(x=0, y=0, width=10, height=10), 0) is None

    # Out-of-bounds symmetry axis still fails fast.
    with pytest.raises(ToolError, match="outside the sampled region"):
        plan_quality_read(outer, ("symmetry",), symmetry_axis=SymmetryAxis(orientation="vertical", coordinate=999))

    # Follow-up check selection matches quality limits.
    small_follow = plan_quality_followup(Region(width=256, height=256))
    assert small_follow is not None and small_follow.checks == ("alpha", "isolated", "components")
    large_follow = plan_quality_followup(Region(width=512, height=512))
    assert large_follow is not None and large_follow.checks == LARGE_REGION_CHECKS
    assert plan_quality_followup(Region(width=513, height=512)) is None


def test_lua_sampling_rejection_converts_to_structured_error_with_bounded_crop():
    rejection = SamplingBudgetRejection(
        kind="layer_pixels",
        region=Region(x=4, y=6, width=400, height=300),
        layer_count=3,
        required_pixels=400 * 300 * 4,
        max_pixels=MAX_LAYER_REVIEW_PIXELS,
    )
    err = sampling_budget_error(rejection)
    assert isinstance(err, SamplingBudgetError)
    assert err.suggested_region is not None
    assert _contains_region(rejection.region, err.suggested_region)
    assert err.suggested_region.width * err.suggested_region.height * 4 <= MAX_LAYER_REVIEW_PIXELS


def test_planner_agrees_with_real_raster_review_and_quality_execution(tmp_path):
    # Feasible plan -> review_frame succeeds with the exact planned scale.
    wide = tmp_path / "wide.png"
    Image.new("RGBA", (256, 54), (40, 80, 120, 255)).save(wide)
    region = Region(width=256, height=54)
    backgrounds = ["light", "#ebd8af"]
    planned = plan_frame_review(
        region, scale="auto", backgrounds=parse_backgrounds(backgrounds), diagnostic_views=("grayscale",),
    )
    assert planned.feasible
    reviewed = run(review.review_frame(
        filename=str(wide), frame_index=1, preview_scale="auto", backgrounds=backgrounds,
        diagnostic_views=["grayscale"], grid_mode="none",
    ))
    assert reviewed.data.preview_scale == planned.require_layouts()["color"].scale

    # Rejected plan -> review_frame raises PreviewBudgetError with identical structured budget.
    rejected_plan = plan_frame_review(
        region, scale=4, backgrounds=parse_backgrounds(backgrounds), diagnostic_views=("grayscale",),
    )
    assert not rejected_plan.feasible and rejected_plan.preview_budget is not None
    with pytest.raises(PreviewBudgetError) as review_err:
        run(review.review_frame(
            filename=str(wide), frame_index=1, preview_scale=4, backgrounds=backgrounds,
            diagnostic_views=["grayscale"], grid_mode="none",
        ))
    assert review_err.value.budget == rejected_plan.preview_budget

    # Rejected quality plan -> inspect_pixel_quality raises QualityBudgetError whose suggested_region executes cleanly.
    big = tmp_path / "big.png"
    Image.new("RGBA", (300, 300), (10, 20, 30, 128)).save(big)
    expected_plan = plan_quality_read(Region(width=300, height=300), DEFAULT_QUALITY_CHECKS)
    assert not expected_plan.feasible and expected_plan.suggested_region is not None
    with pytest.raises(QualityBudgetError) as qual_err:
        run(quality.inspect_pixel_quality(filename=str(big)))
    assert qual_err.value.budget == quality_budget_error(expected_plan).budget
    retried = run(quality.inspect_pixel_quality(filename=str(big), region=qual_err.value.suggested_region))
    assert retried.data.region == expected_plan.suggested_region
