"""Regression contracts for import verification, map receipts, shared regions, and preview retry."""

from pathlib import Path

from PIL import Image

from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.frame_review import EditReview, PreviewBudgetStatus, ReviewFailure
from aseprite_mcp.core.workflow import _inline_review_next
from aseprite_mcp.tools import canvas, export, review, sprite_map
from tests.support import digest, failure, frame_image, payload, run


def _indexed_image(path: Path) -> Image.Image:
    image = Image.new("P", (4, 2))
    palette = []
    for index in range(32):
        palette.extend([index * 7 % 256, index * 13 % 256, index * 29 % 256])
    image.putpalette(palette)
    image.putdata([10, 11, 12, 13, 20, 21, 22, 23])
    image.save(path)
    return image.convert("RGBA")


def test_indexed_import_is_pixel_exact_and_repeat_is_unchanged(tmp_path):
    source = tmp_path / "source.png"
    expected = _indexed_image(source)
    source_digest = digest(source)
    project = str(tmp_path / "target.aseprite")
    run(canvas.create_canvas(4, 2, filename=project, initial_layers=["Parchment"], palette=["#112233", "#445566"]))
    result = payload(run(export.import_image_as_layer(
        filename=project, image_path=str(source), layer_name="Parchment", frame_index=1,
    )))
    assert result["write_status"] == "committed" and result["outcome"] == "imported"
    assert result["source"]["mode"] == "P" and result["source"]["bit_depth"] == 8
    assert result["overlap"]["source_visible"] == result["overlap"]["target_visible_after"] == 8
    assert result["overlap"]["target_visible_before"] == 0
    assert frame_image(project, 1, tmp_path).tobytes() == expected.tobytes()
    assert digest(source) == source_digest

    before = digest(project)
    repeated = payload(run(export.import_image_as_layer(
        filename=project, image_path=str(source), layer_name="Parchment", frame_index=1, x=0, y=0,
    )))
    assert repeated["write_status"] == "unchanged" and repeated["outcome"] == "unchanged"
    assert repeated["overlap"]["source_visible"] == 8
    assert digest(project) == before


def test_import_outside_canvas_does_not_publish_or_create_layer(tmp_path):
    source = tmp_path / "source.png"
    _indexed_image(source)
    project = str(tmp_path / "outside.aseprite")
    run(canvas.create_canvas(4, 2, filename=project, initial_layers=["Parchment"]))
    before = digest(project)
    result = payload(run(export.import_image_as_layer(
        filename=project, image_path=str(source), layer_name="Outside", frame_index=1, x=20, y=0,
    )))
    assert result["write_status"] == "unchanged" and result["outcome"] == "outside_canvas"
    assert result["overlap"] is None
    assert result["layer_paths"] == []
    assert digest(project) == before


def test_batch_maps_report_each_patch_and_only_publish_net_changes(tmp_path):
    project = str(tmp_path / "maps.aseprite")
    run(canvas.create_canvas(6, 2, filename=project, initial_layers=["Parchment", "Lock"]))
    palette = {"A": "#112233"}
    result = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=palette, maps=[
        {"layer_name": "Parchment", "frame_index": 1, "rows": ["..."]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 9, "y": 0, "rows": ["A"]},
    ])))
    assert result["write_status"] == "committed"
    assert [patch["status"] for patch in result["patches"]] == [
        "transparent_skipped", "changed", "identical", "outside_canvas",
    ]
    assert result["patches"][0]["transparent_skipped"] == 3
    assert result["patches"][1]["changed_pixels"] == 1 and "created_cel" in result["patches"][1]["structural_changes"]
    assert result["patches"][2]["identical_pixels"] == 1 and not result["patches"][2]["structural_changes"]
    assert result["patches"][3]["outside_canvas"] == 1 and not result["patches"][3]["structural_changes"]

    before = digest(project)
    repeated = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=palette, maps=[
        {"layer_name": "Parchment", "frame_index": 1, "rows": ["..."]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
    ])))
    assert repeated["write_status"] == "unchanged"
    assert [patch["status"] for patch in repeated["patches"]] == ["transparent_skipped", "identical"]
    assert digest(project) == before

    erased = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=palette, maps=[
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["."], "erase_transparent": True},
    ])))
    assert erased["patches"][0]["status"] == "changed"
    assert erased["patches"][0]["changed_pixels"] == 1
    readback = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="Lock", frame_index=1, x=1, y=0, width=1, height=1,
    )))
    assert readback["rows"] == ["."]

    before = digest(project)
    cancelled = payload(run(sprite_map.draw_sprite_maps(filename=project, palette={"B": "#ABCDEF"}, maps=[
        {"layer_name": "Lock", "frame_index": 1, "x": 2, "y": 0, "rows": ["B"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 2, "y": 0, "rows": ["."], "erase_transparent": True},
    ])))
    assert [patch["status"] for patch in cancelled["patches"]] == ["changed", "changed"]
    assert cancelled["write_status"] == "unchanged"
    assert digest(project) == before


def test_batch_palette_only_change_is_separate_from_pixels(tmp_path):
    project = str(tmp_path / "palette.aseprite")
    run(canvas.create_canvas(4, 4, filename=project, initial_layers=["ink"]))
    result = payload(run(sprite_map.draw_sprite_maps(
        filename=project, palette={"A": "#AABBCC"}, sync_palette=True,
        maps=[{"layer_name": "ink", "frame_index": 1, "rows": ["."]}],
    )))
    assert result["write_status"] == "committed" and result["palette_changed"] is True
    assert result["patches"][0]["status"] == "transparent_skipped"
    assert result["patches"][0]["changed_pixels"] == 0


def test_get_sprite_map_accepts_review_region_and_reports_conflicts(tmp_path):
    project = str(tmp_path / "region.aseprite")
    run(canvas.create_canvas(4, 2, filename=project, initial_layers=["ink"]))
    run(sprite_map.draw_sprite_maps(filename=project, palette={"A": "#112233"}, maps=[
        {"layer_name": "ink", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
    ]))
    region = Region(x=1, y=0, width=2, height=1)
    flat = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="ink", frame_index=1, x=1, y=0, width=2, height=1,
    )))
    shared = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="ink", frame_index=1, region=region,
    )))
    assert shared == flat
    equal = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="ink", frame_index=1, region=region, x=1, y=0, width=2, height=1,
    )))
    assert equal == flat
    message = failure(sprite_map.get_sprite_map(
        filename=project, layer_name="ink", frame_index=1, region=region, x=2,
    ))
    assert "Conflicting region fields" in message and "region.x=1" in message and "x=2" in message
    reviewed = payload(run(review.review_frame(
        filename=project, frame_index=1, region=region, grid_mode="none", show_grid=False,
    )))
    through_review = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="ink", frame_index=1, region=reviewed["region"],
    )))
    assert through_review == flat


def test_preview_budget_returns_one_scale_retry_and_preserves_inline_baseline(tmp_path):
    project = str(tmp_path / "wide.aseprite")
    run(canvas.create_canvas(144, 54, filename=project, initial_layers=["ink"]))
    options = {
        "filename": project, "frame_index": 1, "backgrounds": ["light", "#ebd8af"],
        "diagnostic_views": ["grayscale"], "grid_mode": "none", "show_grid": False,
    }
    message = failure(review.review_frame(**options, preview_scale=4))
    assert "preview_scale=3" in message and "1176" in message
    retried = payload(run(review.review_frame(**options, preview_scale=3)))
    assert retried["preview_scale"] == 3
    fixed_single_view = payload(run(review.review_frame(
        filename=project, frame_index=1, backgrounds=["light", "#ebd8af"],
        diagnostic_views=None, grid_mode="none", show_grid=False, preview_scale=4,
    )))
    assert fixed_single_view["preview_scale"] == 4
    auto = payload(run(review.review_frame(**options, preview_scale="auto")))
    assert auto["preview_scale"] == 3

    requested = EditReview(
        frame_index=1, preview_scale=4, backgrounds=["light", "#ebd8af"],
        diagnostic_views=["grayscale"], grid_mode="none", before_id="baseline",
    )
    budget = PreviewBudgetStatus(
        requested_scale=4, retry_preview_scale=3, image_count=1, largest_width=1176,
        largest_height=320, total_pixels=664440, max_edge=1152, max_pixels=1048576,
        edge_exceeded=True, pixels_exceeded=False,
    )
    steps = _inline_review_next(ReviewFailure(error="budget", preview_budget=budget), requested, project)
    assert len(steps) == 1 and steps[0].tool == "review_frame"
    assert steps[0].args["preview_scale"] == 3 and steps[0].args["before_id"] == "baseline"
