"""Exercise diagnostic views, pixel inspection and scoped edits through stdio."""

from base64 import b64decode
from io import BytesIO

import pytest
from jsonschema import validate
from PIL import Image

from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.pixel_metrics import PixelGrid, SymmetryAxis, alpha_counts, isolated_pixels, outline_values, seam_values, symmetry_values
from support import call, connected_server, digest


@pytest.fixture
def invoke():
    with connected_server() as (send, receive):
        def request(tool, **arguments):
            return call(send, receive, tool, arguments)
        yield request


def _ok(reply):
    assert not reply.get("isError"), reply
    return reply["structuredContent"]


def _extension(invoke, name, **arguments):
    return _ok(invoke("call_tool", name=name, arguments=arguments))


def _pngs(reply):
    return [Image.open(BytesIO(b64decode(item["data"]))).convert("RGBA")
            for item in reply["content"] if item["type"] == "image"]


def _pixels(invoke, filename, layer, frame, x, y, width, height=1):
    reply = _extension(invoke, "get_pixels_rect", filename=filename, layer_name=layer, frame_index=frame,
                       x=x, y=y, width=width, height=height)
    return [tuple(pixel[key] for key in ("r", "g", "b", "a")) for pixel in reply["data"]]


def test_diagnostic_views_keep_native_diff_and_budget(invoke, tmp_path):
    project = str(tmp_path / "panel.aseprite")
    _ok(invoke("create_canvas", filename=project, width=16, height=8, initial_layers=["panel"]))
    _ok(invoke("draw_sprite_maps", filename=project, palette={"R": "#FF000080", "B": "#0000FF"},
               maps=[{"layer_name": "panel", "frame_index": 1, "x": 2, "y": 3, "rows": ["RB"]}]))
    scope = {"filename": project, "frame_index": 1, "region": {"x": 2, "y": 3, "width": 2, "height": 1}, "layer_name": ["panel"],
             "preview_mode": "both", "grid_mode": "none", "preview_scale": 1}
    baseline = _ok(invoke("review_frame", **scope))["data"]
    saved = tmp_path / "primary.png"
    reply = invoke("review_frame", **scope, before_id=baseline["snapshot_id"], save_preview_to=str(saved),
                   diagnostic_views=["grayscale", "silhouette"], tile_preview=True)
    result = _ok(reply)["data"]
    images = _pngs(reply)
    assert [preview["view"] for preview in result["previews"]] == [
        "color", "color", "grayscale", "silhouette", "tile", "grayscale", "silhouette", "tile",
    ]
    with Image.open(saved) as persisted:
        assert persisted.tobytes() == images[0].tobytes()
    assert images[5].getpixel((0, 0)) == (127, 127, 127, 128)
    assert images[6].getpixel((0, 0)) == (0, 0, 0, 128)
    assert images[-1].size == (6, 3)
    assert [images[-1].getpixel((x, 2)) for x in range(6)] == [(255, 0, 0, 128), (0, 0, 255, 255)] * 3

    edit = _ok(invoke("draw_sprite_maps", filename=project, palette={"A": "#2288FF"},
                      maps=[{"layer_name": "panel", "frame_index": 1, "x": 3, "y": 3, "rows": ["A"]}],
                      review={key: value for key, value in scope.items() if key != "filename"} |
                             {"before_id": baseline["snapshot_id"], "diagnostic_views": ["silhouette"]}))
    assert edit["data"]["write_status"] == "committed"
    assert edit["data"]["review"]["previews"][-1]["view"] == "silhouette"
    plain = _ok(invoke("review_frame", **scope, before_id=baseline["snapshot_id"]))["data"]
    assert plain["changes"] == edit["data"]["review"]["changes"]

    large = tmp_path / "large.png"
    Image.new("RGBA", (128, 128)).save(large)
    all_views = {"tile_preview": True, "diagnostic_views": ["silhouette", "grayscale"]}
    result = _ok(invoke("review_frame", filename=str(large), frame_index=1, preview_scale="auto", **all_views))["data"]
    assert result["preview_scale"] == 2
    oversized = invoke("review_frame", filename=str(large), frame_index=1, preview_scale=8, **all_views)
    assert oversized["isError"] and "image budget" in str(oversized["content"])


def test_pixel_metrics_distinguish_holes_touching_edges_and_half_axes():
    width, height = 4, 4
    clear, hidden, black, semi = (0, 0, 0, 0), (200, 80, 20, 0), (10, 10, 10, 255), (10, 10, 10, 128)
    pixels = [black, black, black, black, black, clear, black, black,
              black, black, clear, black, hidden, clear, semi, clear]
    grid = PixelGrid(Region(x=6, y=2, width=width, height=height),
                     bytes(channel for pixel in pixels for channel in pixel))
    assert alpha_counts(grid, 1).samples == [(8, 5)]
    assert isolated_pixels(grid, 1).count == 0
    outline = outline_values(grid, 1)
    assert outline.count == 10 and outline.unique_colors == 1
    assert outline.top_colors[0].count == 10
    seams = seam_values(grid, 1)
    assert seams.left_right.max_delta == 0
    assert seams.top_bottom.max_delta == 1
    assert seam_values(PixelGrid(Region(width=1, height=1), bytes(hidden)), 1).left_right.mean_delta is None
    symmetry = symmetry_values(grid, SymmetryAxis(orientation="vertical", coordinate=7.5), 1)
    assert symmetry.deviations == 1 and symmetry.samples == [((8, 5), (8, 5))]


def test_empty_outline_ignores_hidden_rgb():
    grid = PixelGrid(Region(width=2, height=1), bytes([30, 40, 50, 0, 0, 0, 0, 0]))
    outline = outline_values(grid, 2)
    assert outline.unique_colors == 0 and outline.top_colors == []
    for group in (outline, outline.up, outline.down, outline.left, outline.right):
        assert group.count == 0 and group.mean_value is None


def test_outline_counts_corners_once_and_ranks_rgb_across_alpha_levels():
    red, green = (255, 0, 0, 255), (0, 51, 0, 255)
    blue, faint_blue = (0, 0, 102, 255), (0, 0, 102, 1)
    grid = PixelGrid(Region(x=4, y=-1, width=2, height=2), bytes(red + blue + faint_blue + green))
    outline = outline_values(grid, 2)
    assert outline.count == 4 and outline.mean_value == pytest.approx(0.5)
    assert outline.unique_colors == 3
    assert outline.model_dump()["top_colors"] == [
        {"color": "#000066", "count": 2, "sample": (5, -1)},
        {"color": "#FF0000", "count": 1, "sample": (4, -1)},
    ]
    for side in (outline.up, outline.left):
        assert side.count == 2 and side.mean_value == pytest.approx(0.7)
    for side in (outline.down, outline.right):
        assert side.count == 2 and side.mean_value == pytest.approx(0.3)


def test_outline_measures_the_cropped_window_and_publishes_its_schema(invoke, tmp_path):
    raster = tmp_path / "inset.png"
    image = Image.new("RGB", (3, 3), (0, 0, 0))
    image.putpixel((1, 1), (255, 255, 255))
    image.save(raster)

    discovery = _ok(invoke("search_tools", query="inspect_pixel_quality", detail="full", limit=1))
    definition, = discovery["data"]["tools"]
    request = {"filename": str(raster), "checks": ["outline"]}
    full = _extension(invoke, definition["name"], **request)
    validate(full, definition["outputSchema"])
    outline = full["data"]["outline"]
    assert outline["count"] == 8 and outline["unique_colors"] == 1
    assert outline["top_colors"] == [{"color": "#000000", "count": 8, "sample": [0, 0]}]

    center = {"x": 1, "y": 1, "width": 1, "height": 1}
    cropped = _extension(invoke, definition["name"], **request, region=center, sample_limit=0)
    inset = cropped["data"]["outline"]
    assert inset["count"] == 1 and inset["mean_value"] == 1
    assert inset["unique_colors"] == 1 and inset["top_colors"] == []


def test_quality_reports_same_source_coordinates_through_next(invoke, tmp_path):
    project = str(tmp_path / "target.aseprite")
    _ok(invoke("create_canvas", filename=project, width=12, height=8, initial_layers=["tile"]))
    _ok(invoke("draw_sprite_maps", filename=project, palette={"A": "#AA2244", "B": "#22AA4480"},
               maps=[{"layer_name": "tile", "frame_index": 1, "x": 6, "y": 3, "rows": ["A..B", "A..."]}]))
    region = {"x": 6, "y": 3, "width": 4, "height": 2}
    reviewed = _ok(invoke("review_frame", filename=project, frame_index=1, region=region, layer_name=["tile"], preview_mode="layer"))
    inspect = next(step for step in reviewed["next"] if step["tool"] == "call_tool")
    request = inspect["args"]["arguments"]
    original = digest(project)
    basic = _ok(invoke(inspect["tool"], **inspect["args"]))["data"]
    assert basic["source"] == "cel" and basic["alpha"]["samples"] == [[9, 3]]
    assert basic["outline"]["top_colors"] == [
        {"color": "#AA2244", "count": 2, "sample": [6, 3]},
        {"color": "#22AA44", "count": 1, "sample": [9, 3]},
    ]
    assert "seams" not in basic and "symmetry" not in basic
    measured = _extension(invoke, "inspect_pixel_quality", **request, checks=["seams", "symmetry"], sample_limit=0,
                          symmetry_axis={"orientation": "vertical", "coordinate": 7.5})
    assert measured["data"]["symmetry"]["deviations"] == 1
    assert measured["data"]["seams"]["left_right"]["samples"] == []
    tile = next(step for step in measured["next"] if step["args"].get("tile_preview"))
    assert _ok(invoke(tile["tool"], **tile["args"]))["data"]["region"] == region
    assert digest(project) == original

    raster = tmp_path / "reference.bmp"
    Image.new("RGB", (2, 2), (1, 2, 3)).save(raster)
    external = _extension(invoke, "inspect_pixel_quality", filename=str(raster), checks=["alpha"],
                          region={"x": -1, "y": 0, "width": 2, "height": 2})
    assert external["data"]["alpha"] == {"opaque": 2, "transparent": 2, "semi_transparent": 0, "samples": []}
    assert external["data"]["source"] == "raster"
    assert all(step["tool"] == "review_frame" for step in external["next"])
    invalid = invoke("call_tool", name="inspect_pixel_quality", arguments={"checks": ["symmetry"]})
    assert invalid["isError"] and "symmetry_axis" in str(invalid["content"])


def test_luminance_recolor_preserves_linked_and_unselected_pixels(invoke, tmp_path):
    project = str(tmp_path / "variants.aseprite")
    _ok(invoke("create_canvas", filename=project, width=8, height=6, initial_layers=["material", "mark"]))
    _ok(invoke("run_lua_script", filename=project, auto_save=True, script="""
local sprite = app.activeSprite
local layer = sprite.layers[1]
local image = Image(4, 1, ColorMode.RGB)
image:putPixel(0, 0, app.pixelColor.rgba(16, 16, 16, 255))
image:putPixel(1, 0, app.pixelColor.rgba(18, 18, 18, 128))
image:putPixel(2, 0, app.pixelColor.rgba(225, 225, 225, 255))
image:putPixel(3, 0, app.pixelColor.rgba(99, 40, 27, 255))
sprite:newCel(layer, 1, image, Point(2, 3))
app.activeLayer = layer
app.activeFrame = sprite.frames[1]
app.command.NewFrame{ content = "cellinked" }
app.command.NewFrame{ content = "cellinked" }
assert(layer:cel(1).image.id == layer:cel(3).image.id)
local marker = Image(1, 1, ColorMode.RGB)
marker:putPixel(0, 0, app.pixelColor.rgba(33, 66, 99, 255))
sprite:newCel(sprite.layers[2], 1, marker, Point(2, 3))
"""))
    parameters = {"filename": project, "layer_name": ["material"], "end_frame": 2,
                  "target_palette": ["#A0F0FF", "#001033"], "region": {"x": 2, "y": 3, "width": 3, "height": 1}}
    result = _extension(invoke, "recolor_by_luminance", **parameters)
    assert result["data"]["changed_pixels"] == 6
    expected = [(0, 16, 51, 255), (0, 16, 51, 128), (160, 240, 255, 255), (99, 40, 27, 255)]
    assert _pixels(invoke, project, "material", 1, 2, 3, 4) == expected
    assert _pixels(invoke, project, "material", 2, 2, 3, 4) == expected
    assert _pixels(invoke, project, "material", 3, 2, 3, 4)[0] == (16, 16, 16, 255)
    assert _pixels(invoke, project, "mark", 1, 2, 3, 1) == [(33, 66, 99, 255)]
    saved = digest(project)
    assert _extension(invoke, "recolor_by_luminance", **parameters)["data"]["changed_pixels"] == 0
    assert digest(project) == saved


def test_quantize_cleanup_and_import_use_explicit_edit_scopes(invoke, tmp_path):
    project = str(tmp_path / "edits.aseprite")
    _ok(invoke("create_canvas", filename=project, width=8, height=8, initial_layers=["quantize", "clean", "import"],
               palette=["#006400", "#6E0000", "#C86400", "#C86600"]))
    _ok(invoke("draw_sprite_maps", filename=project,
               palette={"Q": "#00000080", "T": "#C86500", "R": "#BB0000", "B": "#0044BB"},
               maps=[{"layer_name": "quantize", "frame_index": 1, "rows": ["QT"]},
                     {"layer_name": "clean", "frame_index": 1, "x": 2, "y": 2, "rows": ["RBB", "BRB", "BBB"]}]))
    _extension(invoke, "quantize_to_palette", filename=project, layer_name="quantize")
    assert _pixels(invoke, project, "quantize", 1, 0, 0, 2) == [(110, 0, 0, 128), (200, 100, 0, 255)]
    region = {"x": 3, "y": 3, "width": 1, "height": 1}
    cleanup = {"filename": project, "layer_name": "clean", "region": region}
    assert _extension(invoke, "clean_isolated_pixels", **cleanup)["data"]["changed_pixels"] == 0
    assert _extension(invoke, "clean_isolated_pixels", **cleanup, protect_diagonals=False)["data"]["changed_pixels"] == 1
    assert _pixels(invoke, project, "clean", 1, 2, 2, 3, 2)[::4] == [(187, 0, 0, 255), (0, 68, 187, 255)]

    source = tmp_path / "source.png"
    image = Image.new("RGBA", (3, 1))
    image.putdata([(10, 200, 10, 255), (255, 20, 30, 120), (2, 20, 240, 70)])
    image.save(source)
    original = digest(source)
    options = {"filename": project, "image_path": str(source), "layer_name": "import", "frame_index": 1, "x": 1, "y": 5}
    _ok(invoke("import_image_as_layer", **options, target_width=6, target_height=2, chroma_key="#0AC80A",
               alpha_threshold=100, preserve_alpha=False))
    expected = [(10, 200, 10, 0)] * 2 + [(255, 20, 30, 255)] * 2 + [(2, 20, 240, 0)] * 2
    assert _pixels(invoke, project, "import", 1, 1, 5, 6, 2) == expected * 2
    before_error = digest(project)
    broken = invoke("import_image_as_layer", **options, target_width=2)
    assert broken["isError"] and digest(project) == before_error
    _ok(invoke("import_image_as_layer", **(options | {"y": 0})))
    assert _pixels(invoke, project, "import", 1, 1, 0, 1) == [(10, 200, 10, 255)]
    assert digest(source) == original
