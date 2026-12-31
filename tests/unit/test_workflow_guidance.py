"""Direct interface tests for thin workflow wrapping, safe_next degradation, and receipt-owned next guidance."""

import json
import logging
from pathlib import Path
import struct

from PIL import Image
import pytest

from aseprite_mcp.core import editing, frame_review, workflow
from aseprite_mcp.core.contracts import NextStep, Region, SpriteMapEdit
from aseprite_mcp.core.frame_review import EditReview, FrameReview, FrameReviewOptions, ReviewFailure, ReviewPreview, ReviewedCel
from aseprite_mcp.core.operations import LuaBatch
from aseprite_mcp.core.pixel_metrics import AlphaCounts, PixelQualityReport
from aseprite_mcp.core.preview_render import PreviewBudgetStatus
from aseprite_mcp.core.review_budget import SamplingBudgetStatus
from aseprite_mcp.tool_catalog import TOOL_CATALOG
from aseprite_mcp.tools import analysis, canvas, native_fx, palette, quality, review, sprite_map, text
from support import map_edits, run

pytestmark = pytest.mark.unit


def _assert_valid_next_steps(steps: list[NextStep]) -> None:
    for step in steps:
        if step.tool == "search_tools":
            assert step.step == 0
            continue
        if step.tool == "call_tool":
            target = step.args["name"]
            spec = TOOL_CATALOG[target]
            assert spec.tier == "extension"
            assert step.step == spec.stage.step
            assert isinstance(step.args["arguments"], dict)
        else:
            spec = TOOL_CATALOG[step.tool]
            assert spec.tier == "core"
            assert step.step == spec.stage.step


def test_thin_workflow_wraps_core_and_extension_targets_and_rejects_unknown():
    core = workflow.next_step("review_frame", when="check result", args={"frame_index": 1})
    assert core.tool == "review_frame" and core.step == 3 and core.args == {"frame_index": 1}

    ext = workflow.next_step(
        "inspect_pixel_quality", when="measure alpha", args={"frame_index": 1}, missing=("filename",),
    )
    assert ext.tool == "call_tool" and ext.step == 3
    assert ext.args == {"name": "inspect_pixel_quality", "arguments": {"frame_index": 1}}
    assert ext.missing_args == ["filename"]

    lookup = workflow.search_step("export_animation_gifs", when="find gif export")
    assert lookup.tool == "search_tools" and lookup.step == 0
    assert lookup.args == {"query": "export_animation_gifs", "detail": "call", "limit": 1}

    with pytest.raises(KeyError):
        workflow.next_step("nonexistent_tool", when="should fail fast")


def test_canvas_suggests_an_inline_color_pass_without_submitting_example_pixels():
    filename = "D:/art/icon.aseprite"
    layer = ["helmet", "base"]
    draw, animate = canvas._create_canvas_next(filename, layer, ["#0000", "#abc", "#456"], 3, 2)
    assert draw.tool == "draw_sprite_maps" and draw.missing_args == ["maps"]
    assert draw.args == {
        "filename": filename, "frame_index": 1,
        "review": {"frame_index": 1, "grid_mode": "none", "thumbnail_sizes": ["native"]},
    }
    guidance, template = draw.when.split("\n", 1)
    assert "silhouette" in guidance and "mc_slot_frame" in guidance and "mc_hud" in guidance
    request = json.loads(template)
    assert request["review"] == draw.args["review"]
    assert request["palette"] == {"A": "#abc", "B": "#456"}
    grid, = request["maps"]
    assert grid["layer_name"] == layer and "frame_index" not in grid
    assert len(grid["rows"]) == 2 and all(len(row) == 3 for row in grid["rows"])
    assert set("".join(grid["rows"])) == {"A", "B"}
    assert animate.tool == "add_frames" and animate.missing_args == ["count"]
    empty, _ = canvas._create_canvas_next(filename, None, None, 1, 1)
    assert empty.tool == "add_layer" and empty.missing_args == ["layer_name"]


def test_new_layer_offers_inline_drawing_but_split_layers_offer_visual_and_grid_reads():
    filename = "D:/art/icon.aseprite"
    layer = ["art", "accent"]
    draw, = canvas._add_layer_next(filename, [layer])
    assert draw.tool == "draw_sprite_maps" and draw.missing_args == ["maps"]
    assert json.dumps(layer) in draw.when
    assert draw.args == {
        "filename": filename, "frame_index": 1,
        "review": {"frame_index": 1, "grid_mode": "none", "thumbnail_sizes": ["native"]},
    }

    visual, read = sprite_map._layered_sprite_next(filename, [["base"], ["accent"]])
    _assert_valid_next_steps([draw, visual, read])
    assert visual.tool == read.tool == "review_frame"
    assert visual.args["grid_mode"] == "none" and visual.args["thumbnail_sizes"] == ["native"]
    assert read.missing_args == ["region"]
    assert read.args == {"filename": filename, "frame_index": 1, "layer_name": ["base"], "grid_mode": "full"}


def test_slot_templates_keep_local_coordinates_and_specialized_reviews():
    filename = "D:/art/block.aseprite"
    slots = {"all": Region(x=8, y=4, width=3, height=2)}
    colors = ["#0000", "#abc", "#456"]
    for steps, name, options in (
        (canvas._minecraft_block_next(filename, "cube_all", slots, colors), "review_minecraft_block", {"template": "cube_all"}),
        (canvas._minecraft_model_next(filename, slots, colors), "review_minecraft_model", {"uv_overlay": True}),
    ):
        _assert_valid_next_steps(steps)
        draw, preview = steps
        assert draw.tool == "draw_sprite_maps" and draw.args == {"filename": filename}
        assert draw.missing_args == ["maps"]
        example = json.loads(draw.when.split("\n", 1)[1])
        assert example["palette"] == {"A": "#abc", "B": "#456"}
        grid, = example["maps"]
        assert grid == {"layer_name": ["all", "base"], "slice_name": "all", "frame_index": 1, "rows": ["AAA", "AAB"]}
        assert preview.tool == "call_tool"
        assert preview.args == {"name": name, "arguments": {"filename": filename, **options}}


def test_safe_next_degrades_to_empty_list_without_failing_committed_write(tmp_path, monkeypatch, caplog):
    def broken_builder():
        raise KeyError("unknown_target")

    with caplog.at_level(logging.WARNING, logger="aseprite_mcp.core.workflow"):
        assert workflow.safe_next(broken_builder) == []
    assert any("degrading next" in record.message for record in caplog.records)

    # Even when a post-commit next builder raises, committed native edits stay committed on disk and return success.
    project = tmp_path / "committed.aseprite"
    original_payload = b"before"
    updated_payload = b"after-commit"
    project.write_bytes(struct.pack("<I4H", 12 + len(original_payload), editing.ASEPRITE_MAGIC, 1, 2, 3) + original_payload)
    updated_bytes = struct.pack("<I4H", 12 + len(updated_payload), editing.ASEPRITE_MAGIC, 1, 2, 3) + updated_payload

    async def fake_batch(batch: LuaBatch) -> str:
        assert batch.project_output is not None
        batch.project_output.write_bytes(updated_bytes)
        batch.result_path.write_text(
            json.dumps({
                "ok": True,
                "value": {
                    "changed": True,
                    "layer_paths": [["ink"]],
                    "data": {
                        "write_status": "committed",
                        "patches": [{
                            "index": 0, "layer_path": ["ink"], "frame_index": 1, "status": "changed",
                            "outside_slice": 0, "transparent_skipped": 0, "outside_canvas": 0,
                            "identical_pixels": 0, "changed_pixels": 1,
                            "changed_bounds": {"x": 0, "y": 0, "width": 1, "height": 1},
                            "structural_changes": [],
                        }],
                        "palette_changed": False,
                    },
                },
            }) + "\n",
            encoding="utf-8",
        )
        return ""

    monkeypatch.setattr(editing, "_default_runner", editing.NativeEditRunner(fake_batch))
    monkeypatch.setattr(sprite_map, "edit_project_steps", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))

    output = run(sprite_map.draw_sprite_maps(
        filename=str(project),
        maps=map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#ff0000"}}]),
    ))
    assert project.read_bytes() == updated_bytes
    assert output.data.write_status == "committed"
    assert output.next == []


def test_receipt_owners_emit_data_and_valid_next_directly_without_aseprite(tmp_path):
    # Pure in-memory tools
    ramp_out = run(palette.generate_color_ramp("#d04648", steps=4))
    _assert_valid_next_steps(ramp_out.next)
    assert ramp_out.next[0].tool == "create_canvas" and ramp_out.next[0].args == {"palette": ramp_out.data}

    presets_out = run(palette.list_palette_presets())
    _assert_valid_next_steps(presets_out.next)
    assert presets_out.next[0].tool == "create_canvas" and presets_out.next[0].args == {}

    fonts_out = run(text.list_text_fonts())
    _assert_valid_next_steps(fonts_out.next)
    assert fonts_out.next[0].tool == "call_tool" and fonts_out.next[0].args["name"] == "measure_text"

    matrices_out = run(native_fx.list_convolution_matrices())
    _assert_valid_next_steps(matrices_out.next)
    assert matrices_out.next[0].tool == "get_sprite_info" and matrices_out.next[0].missing_args == ["filename"]

    # External raster tools emit data and guidance directly without MCP wrapper.
    png = tmp_path / "tile.png"
    img = Image.new("RGBA", (16, 16), (40, 80, 120, 128))
    img.save(png)

    reviewed = run(review.review_frame(filename=str(png), frame_index=1, grid_mode="none"))
    _assert_valid_next_steps(reviewed.next)
    assert [step.tool for step in reviewed.next] == ["create_canvas", "review_contact_sheet", "call_tool"]
    assert reviewed.next[0].args == {"width": 16, "height": 16}
    assert reviewed.next[2].args["name"] == "inspect_pixel_quality"

    inspected = run(quality.inspect_pixel_quality(filename=str(png), checks=["alpha"]))
    _assert_valid_next_steps(inspected.next)
    assert len(inspected.next) == 1
    assert inspected.next[0].tool == "review_frame" and inspected.next[0].args["backgrounds"] == ["dark", "light"]

    grid = run(sprite_map.get_sprite_map(filename=str(png), region=Region(x=3, y=4, width=5, height=6), transparent="_"))
    _assert_valid_next_steps(grid.next)
    compare, create, sheet = grid.next
    assert compare.tool == "get_sprite_map" and compare.missing_args == ["filename", "frame_index"]
    assert compare.args == {
        "region": {"x": 3, "y": 4, "width": 5, "height": 6}, "palette": grid.data["palette"],
        "transparent": "_", "alpha_threshold": 1, "composite": True,
    }
    assert create.tool == "create_canvas" and sheet.tool == "review_contact_sheet"
    lossy = run(sprite_map.get_sprite_map(filename=str(png), alpha_threshold=200))
    assert lossy.data["lossy"] and all(step.tool != "get_sprite_map" for step in lossy.next)

    for tool_output in (
        run(analysis.get_color_stats(filename=str(png))),
        run(native_fx.extract_palette(filename=str(png), max_colors=4)),
    ):
        _assert_valid_next_steps(tool_output.next)
        assert [step.tool for step in tool_output.next] == ["create_canvas", "review_contact_sheet"]

    sheet = run(review.review_contact_sheet(filenames=[str(png)]))
    assert sheet.next == []

    block_review = run(review.review_minecraft_block(filename=str(png)))
    _assert_valid_next_steps(block_review.next)
    assert any(step.args.get("name") == "create_minecraft_block" for step in block_review.next)

    model_review = run(review.review_minecraft_model(filename=str(png), preset="cube"))
    _assert_valid_next_steps(model_review.next)
    assert not hasattr(model_review.data, "model_args")
    assert any(step.args.get("name") == "export_minecraft_model" for step in model_review.next)

    plant_review = run(review.review_minecraft_plant(filename=str(png)))
    _assert_valid_next_steps(plant_review.next)
    assert any(step.tool == "create_canvas" for step in plant_review.next)


def test_pixel_quality_next_uses_unified_frame_review_planner_for_layer_and_edge_crops():
    # Layer quality report on 256x129 (area * 2 = 66048 > 65536) requires cropping for review_frame(preview_mode="layer").
    layer_report = PixelQualityReport(
        filename="D:/art/hero.aseprite",
        frame=1,
        region=Region(width=256, height=129),
        source="cel",
        layer_name=["ink"],
        alpha=AlphaCounts(transparent=0, semi_transparent=5, opaque=10, samples=[(0, 0)]),
    )
    steps = quality._pixel_quality_next(layer_report)
    _assert_valid_next_steps(steps)
    assert len(steps) == 1
    assert steps[0].missing_args == ["region"] and "region" not in steps[0].args
    assert steps[0].args["preview_mode"] == "layer"

    # Composite quality report on 2001x1 exceeds preview max_edge -> requires crop.
    wide_report = PixelQualityReport(
        filename="D:/art/strip.png",
        frame=1,
        region=Region(width=2001, height=1),
        source="raster",
        alpha=AlphaCounts(transparent=0, semi_transparent=1, opaque=2000, samples=[(0, 0)]),
    )
    wide_steps = quality._pixel_quality_next(wide_report)
    assert wide_steps[0].missing_args == ["region"] and "region" not in wide_steps[0].args


def test_failed_inline_reviews_retry_only_the_preview_for_scale_crop_sampling_and_generic_errors():
    filename = "D:/art/icon.aseprite"
    requested = EditReview(
        frame_index=1, region=Region(width=256, height=54), preview_scale=4,
        before_id="snap-1", save_preview_to="D:/out/p.png",
    )

    # 1. Retryable preview scale preserves before_id and strips save_preview_to.
    scale_failure = ReviewFailure(
        error="budget",
        preview_budget=PreviewBudgetStatus(
            requested_scale=4, retry_preview_scale=3, image_count=1,
            largest_width=2072, largest_height=200, total_pixels=414_400,
            max_edge=2000, max_pixels=1_048_576, edge_exceeded=True, pixels_exceeded=False,
        ),
    )
    scale_steps = frame_review.inline_review_steps(scale_failure, requested, filename)
    _assert_valid_next_steps(scale_steps)
    assert scale_steps[0].args["preview_scale"] == 3
    assert scale_steps[0].args["before_id"] == "snap-1"
    assert "save_preview_to" not in scale_steps[0].args

    # 2. Unfittable preview budget strips region/before_id/save_preview_to and marks region missing.
    crop_failure = ReviewFailure(
        error="even 1x does not fit",
        preview_budget=PreviewBudgetStatus(
            requested_scale="auto", retry_preview_scale=None, image_count=1,
            largest_width=2001, largest_height=1, total_pixels=2001,
            max_edge=2000, max_pixels=1_048_576, edge_exceeded=True, pixels_exceeded=False,
        ),
    )
    crop_steps = frame_review.inline_review_steps(crop_failure, requested, filename)
    assert crop_steps[0].missing_args == ["region"]
    assert crop_steps[0].args["preview_scale"] == "auto"
    assert not {"region", "before_id", "save_preview_to"} & crop_steps[0].args.keys()

    # 3. Sampling budget rejection strips region/before_id and requests a smaller region.
    sampling_failure = ReviewFailure(
        error="Layer review exceeds the pixel budget.",
        sampling_budget=SamplingBudgetStatus(
            kind="layer_pixels", region=Region(width=512, height=512), layer_count=1,
            required_pixels=512 * 512 * 2, max_pixels=65_536,
            suggested_region=Region(width=181, height=181),
        ),
    )
    sampling_steps = frame_review.inline_review_steps(sampling_failure, requested, filename)
    assert sampling_steps[0].missing_args == ["region"]
    assert not {"region", "before_id", "save_preview_to"} & sampling_steps[0].args.keys()

    # 4. Generic review failure keeps region, strips before_id and save_preview_to.
    generic_steps = frame_review.inline_review_steps(ReviewFailure(error="Lua error"), requested, filename)
    assert generic_steps[0].missing_args == []
    assert generic_steps[0].args["region"] == {"x": 0, "y": 0, "width": 256, "height": 54}
    assert not {"before_id", "save_preview_to"} & generic_steps[0].args.keys()
    for steps in (scale_steps, crop_steps, sampling_steps, generic_steps):
        assert [step.tool for step in steps] == ["review_frame"]


def test_successful_reviews_keep_the_scene_and_offer_quality_before_export():
    filename = "D:/art/icon.aseprite"
    requested = EditReview(
        frame_index=1, backgrounds=["mc_slot_frame", "mc_hud"], thumbnail_sizes=["native"],
        before_id="snap-1", save_preview_to="D:/out/p.png",
    )
    ok_review = FrameReview(
        filename=filename, frame=1, region=Region(width=8, height=8), map=None, map_unavailable="omitted",
        cels=[],
        previews=[ReviewPreview(kind="composite", layer_name=None, png="D:/tmp/p.png", view="color")],
        preview_png="D:/tmp/p.png", preview_scale=8, snapshot_id="snap-2",
    )
    ok_steps = frame_review.inline_review_steps(ok_review, requested, filename, ["ink"])
    _assert_valid_next_steps(ok_steps)
    assert [step.tool for step in ok_steps] == ["draw_sprite_maps", "call_tool", "export_frame"]
    refine, inspect, export = ok_steps
    assert refine.missing_args == ["maps"] and refine.args["frame_index"] == 1
    target = refine.args["review"]
    assert target["before_id"] == "snap-2" and "save_preview_to" not in target
    assert target["backgrounds"] == requested.backgrounds and target["thumbnail_sizes"] == ["native"]
    assert inspect.args["name"] == "inspect_pixel_quality"
    assert inspect.args["arguments"] == {
        "filename": filename, "frame_index": 1, "region": ok_review.region.model_dump(),
        "checks": ["alpha", "isolated", "components"],
    }
    assert export.missing_args == ["output_filename"] and "dry_run=true" in export.when

    standalone = FrameReviewOptions(**requested.model_dump())
    info, compare, check, _ = frame_review.frame_review_steps(ok_review, standalone)
    assert info.tool == "get_sprite_info" and compare.args == {"filename": filename, **target}
    assert check == inspect


@pytest.mark.parametrize(("grid_mode", "snapshot"), [("none", "current"), ("composite", None)])
def test_standalone_visual_review_reads_the_selected_grid_before_patching(grid_mode, snapshot):
    layer = ["art", "ink"]
    request = FrameReviewOptions(
        frame_index=2, layer_name="ink", preview_mode="layer", grid_mode=grid_mode, preview_scale=2,
        backgrounds=["dark"], thumbnail_sizes=["native"], show_grid=True, save_preview_to="out.png",
    )
    frame = FrameReview(
        filename="D:/art/icon.aseprite", frame=2, region=Region(x=4, y=5, width=3, height=2), map=None,
        snapshot_id=snapshot, cel=ReviewedCel(layer_name=layer, status="omitted", edit=None), cels=[],
        previews=[ReviewPreview(kind="layer", layer_name=layer, png="p.png", view="color")],
        preview_png="p.png", preview_scale=2,
    )
    read, check, export = frame_review.frame_review_steps(frame, request)
    _assert_valid_next_steps([read, check, export])
    assert read.tool == "review_frame" and not read.missing_args
    expected = {
        "filename": frame.filename, "frame_index": 2, "region": frame.region.model_dump(), "layer_name": layer,
        "grid_mode": "full", "preview_mode": "layer", "preview_scale": 2, "show_grid": True,
        "backgrounds": ["dark"], "thumbnail_sizes": ["native"],
    }
    if snapshot is not None:
        expected["before_id"] = snapshot
    assert read.args == expected
    assert check.args["arguments"]["layer_name"] == layer and export.tool == "export_frame"

    frame.cel = ReviewedCel(layer_name=layer, status="palette_capacity", edit=None)
    read, check, export = frame_review.frame_review_steps(frame, request.model_copy(update={"grid_mode": "full"}))
    assert read.tool == "review_frame" and read.missing_args == ["region"]
    assert read.args == {key: value for key, value in expected.items() if key not in ("region", "before_id")}
    assert check.args["arguments"]["region"] == frame.region.model_dump()


def test_batch_review_only_rereads_over_capacity_layers_and_keeps_exact_edits():
    layers = [["empty"], ["colors"], ["ink"]]
    request = FrameReviewOptions(frame_index=1, layer_names=layers, grid_mode="full")
    edit = SpriteMapEdit(
        layer_name=["ink"], frame_index=1, rows=["A......."] * 8, palette={"A": "#abc"},
        erase_transparent=True, create_if_missing=False,
    )
    frame = FrameReview(
        filename="D:/art/icon.aseprite", frame=1, region=Region(width=8, height=8), map=None, snapshot_id="new",
        cels=[
            ReviewedCel(layer_name=["empty"], status="missing_cel", edit=None),
            ReviewedCel(layer_name=["colors"], status="palette_capacity", edit=None),
            ReviewedCel(layer_name=["ink"], status="exact", edit=edit),
        ],
        previews=[ReviewPreview(kind="composite", layer_name=None, png="p.png", view="color")],
        preview_png="p.png", preview_scale=8,
    )
    read, patch, compare, check, export = frame_review.frame_review_steps(frame, request)
    assert read.tool == "review_frame" and read.missing_args == ["region"]
    assert read.args["layer_names"] == [["colors"]] and read.args["grid_mode"] == "full"
    assert not {"region", "before_id"} & read.args.keys()
    assert patch.tool == "draw_sprite_maps" and patch.missing_args == ["maps"]
    assert "non-null" in patch.when and "dots erase" in patch.when
    assert patch.args["review"]["layer_names"] == layers and patch.args["review"]["before_id"] == "new"
    assert compare.args == {"filename": frame.filename, **patch.args["review"]}
    assert check.tool == "call_tool" and export.tool == "export_frame"


def test_inline_layer_quality_respects_missing_cels_and_region_budget():
    filename = "D:/art/project.aseprite"
    request = EditReview(frame_index=2, layer_name="ink", preview_mode="layer")
    frame = FrameReview(
        filename=filename, frame=2, region=Region(width=8, height=8), map=None, snapshot_id=None,
        cel=ReviewedCel(layer_name=["art", "ink"], status="missing_cel", edit=None), cels=[],
        previews=[ReviewPreview(kind="layer", layer_name=["art", "ink"], png="p.png", view="color")],
        preview_png="p.png", preview_scale=8,
    )
    assert all(step.tool != "call_tool" for step in frame_review.inline_review_steps(frame, request, filename))
    create, export = frame_review.frame_review_steps(frame, FrameReviewOptions(**request.model_dump()))
    assert create.tool == "draw_sprite_maps" and "create a new cel" in create.when
    assert "before_id" not in create.args["review"] and export.tool == "export_frame"
    frame.cel = ReviewedCel(layer_name=["art", "ink"], status="omitted", edit=None)
    refine, check, _ = frame_review.inline_review_steps(frame, request, filename)
    assert refine.tool == "draw_sprite_maps" and refine.missing_args == ["maps"]
    assert refine.args["review"]["preview_mode"] == "layer"
    assert check.args["arguments"]["layer_name"] == ["art", "ink"]
    frame.cel = None
    frame.previews = [ReviewPreview(kind="composite", layer_name=None, png="p.png", view="color")]
    frame.region = Region(width=512, height=512)
    _, check, _ = frame_review.inline_review_steps(frame, EditReview(frame_index=2), filename)
    assert check.args["arguments"]["checks"] == ["alpha", "components"]
    frame.region = Region(width=513, height=512)
    assert all(step.tool != "call_tool" for step in frame_review.inline_review_steps(frame, EditReview(frame_index=2), filename))
