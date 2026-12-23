"""Native project creation, unified PNG/indexed import, atomic grid/layer edits, FX, tilemaps, and UI panels."""

from base64 import b64decode
from io import BytesIO
from pathlib import Path

from PIL import Image
from jsonschema import validate
from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core import editing, state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.tools import (
    animation, canvas, drawing, export, fx, layers, native_fx, palette, pixel_read, quality, scene,
    selection, slices, sprite_map, text, tilemap,
)
from aseprite_mcp.core.contracts import Region
from support import (
    layer_groups, map_edits, sprite_rules,
    FIXTURE_GLYPHS, call, connected_server, digest, failure, frame_image, paint, payload, run,
    write_indexed_png,
)

pytestmark = pytest.mark.native


def _observe_execution(monkeypatch, filename: str | None = None):
    observed = {"processes": 0, "commits": 0}
    execute = AsepriteCommand.run_command
    replace = editing.os.replace

    async def counted(args):
        observed["processes"] += 1
        return await execute(args)

    def committed(source, target):
        if filename is None or str(target) == filename:
            observed["commits"] += 1
        return replace(source, target)

    monkeypatch.setattr(AsepriteCommand, "run_command", staticmethod(counted))
    monkeypatch.setattr(editing.os, "replace", committed)
    return observed


def _indexed_image(path: Path) -> Image.Image:
    palette_rgba = [
        (0, 0, 0, 0),
        (200, 120, 40, 255),
        (17, 34, 51, 255),
        (240, 230, 220, 255),
    ]
    rows = [[0, 1, 2, 3], [3, 2, 1, 0]]
    write_indexed_png(path, 4, 2, 2, palette_rgba, rows)
    with Image.open(path) as image:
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
    assert result["source"]["mode"] == "P" and result["source"]["bit_depth"] == 2
    assert result["target"]["has_cel"] is True
    assert result["overlap"]["source_visible"] == result["overlap"]["target_visible_after"] == 6
    assert result["overlap"]["target_visible_before"] == 0
    assert frame_image(project, 1, tmp_path).tobytes() == expected.tobytes()
    assert digest(source) == source_digest

    before = digest(project)
    repeated = payload(run(export.import_image_as_layer(
        filename=project, image_path=str(source), layer_name="Parchment", frame_index=1, x=0, y=0,
    )))
    assert repeated["write_status"] == "unchanged" and repeated["outcome"] == "unchanged"
    assert repeated["target"]["has_cel"] is True
    assert repeated["overlap"]["source_visible"] == 6
    assert digest(project) == before


def test_import_next_executes_layer_preview_for_high_color_and_omits_when_no_cel_over_stdio(tmp_path):
    project = tmp_path / "gui_import.aseprite"
    high_color_png = tmp_path / "high_color.png"
    high_color = Image.new("RGBA", (10, 8))
    # 80 distinct colors exceed the 62-character grid slot limit!
    for idx in range(80):
        x, y = idx % 10, idx // 10
        high_color.putpixel((x, y), ((idx * 17) % 256, (idx * 43 + 19) % 256, (idx * 71 + 5) % 256, 255))
    high_color.save(high_color_png)

    transparent_png = tmp_path / "transparent.png"
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(transparent_png)

    keyed_png = tmp_path / "keyed.png"
    Image.new("RGBA", (4, 4), (10, 200, 10, 255)).save(keyed_png)

    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            reply = call(send, receive, tool_name, arguments)
            assert not reply["isError"], reply
            return reply

        invoke("create_canvas", width=12, height=8, filename=str(project), initial_layers=["populated", "empty_layer"])
        invoke("draw_sprite_maps", filename=str(project), maps=[{
            "layer_name": "populated", "frame_index": 1, "rows": ["A"], "palette": {"A": "#ff0000"},
        }])

        # 1. High-color import with partial overlap -> next recommends layer-only review_frame with grid_mode="none".
        imported = invoke(
            "import_image_as_layer",
            filename=str(project),
            image_path=str(high_color_png),
            layer_name="gui_sheet",
            frame_index=1,
            x=4,
            y=1,
        )["structuredContent"]
        assert imported["data"]["outcome"] == "imported"
        assert imported["data"]["clipped"] is True
        assert imported["data"]["target"]["has_cel"] is True
        expected_overlap = {"x": 4, "y": 1, "width": 8, "height": 7}
        assert imported["data"]["overlap"]["region"] == expected_overlap
        assert len(imported["next"]) == 1
        step = imported["next"][0]
        assert step["tool"] == "review_frame"
        assert step["args"] == {
            "filename": str(project),
            "frame_index": 1,
            "region": expected_overlap,
            "layer_name": ["gui_sheet"],
            "preview_mode": "layer",
            "preview_scale": "auto",
            "grid_mode": "none",
        }

        # Actually execute `next[0]` over stdio: must succeed without 62-color grid capacity failure!
        preview_reply = invoke(step["tool"], **step["args"])
        preview_doc = preview_reply["structuredContent"]["data"]
        assert preview_doc["map"] is None and preview_doc["map_unavailable"] == "omitted"
        assert preview_doc["cel"] == {"layer_name": ["gui_sheet"], "status": "omitted", "edit": None}
        assert len(preview_doc["previews"]) == 1
        assert preview_doc["previews"][0]["kind"] == "layer"
        assert preview_doc["previews"][0]["layer_name"] == ["gui_sheet"]
        scale = preview_doc["preview_scale"]
        raw_png = b64decode(preview_reply["content"][1]["data"])
        with Image.open(BytesIO(raw_png)) as rendered:
            assert rendered.size == (8 * scale, 7 * scale)
            assert rendered.convert("RGBA").getpixel((0, 0)) == high_color.getpixel((0, 0))
            assert rendered.convert("RGBA").getpixel((7 * scale, 6 * scale)) == high_color.getpixel((7, 6))

        # 2. No-cel boundaries (all-transparent onto new layer, all-transparent onto existing empty layer,
        # cleared by preprocessing, and outside canvas) must emit next == []!
        saved_before_noop = digest(project)
        for case_args, expected_outcome in [
            ({"image_path": str(transparent_png), "layer_name": "new_ghost", "frame_index": 1}, "no_visible_source"),
            ({"image_path": str(transparent_png), "layer_name": "empty_layer", "frame_index": 1}, "no_visible_source"),
            ({"image_path": str(keyed_png), "layer_name": "empty_layer", "frame_index": 1, "chroma_key": "#0AC80A"}, "cleared_by_preprocessing"),
            ({"image_path": str(high_color_png), "layer_name": "outside_layer", "frame_index": 1, "x": 20, "y": 0}, "outside_canvas"),
        ]:
            noop = invoke("import_image_as_layer", filename=str(project), **case_args)["structuredContent"]
            assert noop["data"]["write_status"] == "unchanged"
            assert noop["data"]["outcome"] == expected_outcome
            assert noop["data"]["target"]["has_cel"] is False
            assert noop["next"] == [], (case_args, noop)
        assert digest(project) == saved_before_noop

        # 3. Transparent import overlapping an existing cel ("populated") retains has_cel=True and executable next.
        over_existing = invoke(
            "import_image_as_layer",
            filename=str(project),
            image_path=str(transparent_png),
            layer_name="populated",
            frame_index=1,
        )["structuredContent"]
        assert over_existing["data"]["target"]["has_cel"] is True
        assert len(over_existing["next"]) == 1
        existing_preview = invoke(over_existing["next"][0]["tool"], **over_existing["next"][0]["args"])
        assert existing_preview["structuredContent"]["data"]["previews"][0]["layer_name"] == ["populated"]


def test_create_atlas_project_decodes_indexed_trns_and_publishes_only_valid_batches(tmp_path):
    indexed_path = tmp_path / "indexed_atlas.png"
    indexed_project = tmp_path / "indexed_atlas.aseprite"
    # 2-bit indexed PNG with non-zero RGB hidden behind alpha=0 in tRNS, semi-transparent alpha=128, and opaque colors.
    palette_rgba = [
        (99, 88, 77, 0),
        (100, 50, 25, 128),
        (10, 30, 50, 255),
        (240, 210, 180, 255),
    ]
    rows = [
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 1, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 2, 3, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
    ]
    write_indexed_png(indexed_path, 8, 5, 2, palette_rgba, rows)
    source_digest = digest(indexed_path)
    with Image.open(indexed_path) as pil_expected:
        expected_rgba = pil_expected.convert("RGBA")

    regions = [
        {"source": {"x": 1, "y": 0, "width": 3, "height": 3}, "layer_path": ["icons", "first", "base"],
         "slice": {"name": "FIRST", "center": {"x": 1, "y": 1, "width": 1, "height": 1}}},
        {"source": {"x": 4, "y": 1, "width": 3, "height": 3}, "layer_path": ["icons", "second"],
         "slice": {"name": "SECOND"}},
    ]
    arguments = {"image_path": str(indexed_path), "filename": str(indexed_project), "regions": regions}

    with connected_server() as (send, receive):
        def invoke(tool, **kwargs):
            reply = call(send, receive, tool, kwargs)
            assert not reply["isError"], reply
            return reply["structuredContent"]

        def run_import(**options):
            return call(send, receive, "call_tool", {"name": "create_atlas_project", "arguments": arguments | options})

        created = run_import()
        assert not created["isError"], created
        receipt = created["structuredContent"]
        assert receipt["next"][0]["args"]["filename"] == str(indexed_project)
        assert receipt["data"]["layer_paths"] == [["icons", "first", "base"], ["icons", "second"]]
        rendered = frame_image(str(indexed_project), 1, tmp_path)
        expected_visible = [
            (0, 0, 0, 0) if px[3] == 0 else px
            for y in range(5) for x in range(8)
            for px in (expected_rgba.getpixel((x, y)),)
        ]
        actual_visible = [
            (0, 0, 0, 0) if px[3] == 0 else px
            for y in range(5) for x in range(8)
            for px in (rendered.getpixel((x, y)),)
        ]
        assert actual_visible == expected_visible
        assert rendered.getpixel((2, 1)) == (100, 50, 25, 128)
        assert rendered.getpixel((1, 0))[3] == 0
        assert rendered.getpixel((5, 2)) == (10, 30, 50, 255)
        assert rendered.getpixel((6, 2)) == (240, 210, 180, 255)

        info = invoke("get_sprite_info")["data"]
        assert (info["width"], info["height"], info["frames"]) == (8, 5, 1)
        assert [item["path"] for item in info["layers"]] == [
            ["icons"], ["icons", "first"], ["icons", "first", "base"], ["icons", "second"],
        ]
        saved = digest(indexed_project)

        bad_region = regions[1] | {"destination": {"x": 7, "y": 1}}
        failed = run_import(regions=[regions[0], bad_region], overwrite=True)
        assert failed["isError"] and "Region 2" in failed["content"][0]["text"]
        assert digest(indexed_project) == saved
        assert invoke("get_sprite_info")["data"] == info

        # Disguised non-PNG with .png suffix is rejected by unified Python raster decoder without overwriting!
        fake_png = tmp_path / "bmp_in_disguise.png"
        Image.new("RGB", (8, 5), (1, 2, 3)).save(fake_png, format="BMP")
        bad_format = run_import(image_path=str(fake_png), overwrite=True)
        assert bad_format["isError"] and "PNG" in bad_format["content"][0]["text"]
        assert digest(indexed_project) == saved

        moved = regions[1] | {"destination": {"x": 4, "y": 2}}
        moved_project = tmp_path / "moved.aseprite"
        created = run_import(filename=str(moved_project), regions=[regions[0], moved])
        assert not created["isError"], created
        named = invoke("call_tool", name="list_slices", arguments={})["data"]
        assert named[0]["center"] == {"x": 1, "y": 1, "width": 1, "height": 1}
        assert named[1] == {"name": "SECOND", "x": 4, "y": 2, "width": 3, "height": 3}
        assert frame_image(str(moved_project), 1, tmp_path).getpixel((5, 3)) == (10, 30, 50, 255)
        assert digest(indexed_path) == source_digest


def test_batch_maps_report_each_patch_and_only_publish_net_changes(tmp_path):
    project = str(tmp_path / "maps.aseprite")
    run(canvas.create_canvas(6, 2, filename=project, initial_layers=["Parchment", "Lock"]))
    pal = {"A": "#112233"}
    result = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=pal, maps=map_edits([
        {"layer_name": "Parchment", "frame_index": 1, "rows": ["..."]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 9, "y": 0, "rows": ["A"]},
    ]))))
    assert result["write_status"] == "committed"
    assert [patch["status"] for patch in result["patches"]] == [
        "transparent_skipped", "changed", "identical", "outside_canvas",
    ]
    assert result["patches"][0]["transparent_skipped"] == 3
    assert result["patches"][1]["changed_pixels"] == 1 and "created_cel" in result["patches"][1]["structural_changes"]
    assert result["patches"][2]["identical_pixels"] == 1 and not result["patches"][2]["structural_changes"]
    assert result["patches"][3]["outside_canvas"] == 1 and not result["patches"][3]["structural_changes"]

    before = digest(project)
    repeated = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=pal, maps=map_edits([
        {"layer_name": "Parchment", "frame_index": 1, "rows": ["..."]},
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["A"]},
    ]))))
    assert repeated["write_status"] == "unchanged"
    assert [patch["status"] for patch in repeated["patches"]] == ["transparent_skipped", "identical"]
    assert digest(project) == before

    erased = payload(run(sprite_map.draw_sprite_maps(filename=project, palette=pal, maps=map_edits([
        {"layer_name": "Lock", "frame_index": 1, "x": 1, "y": 0, "rows": ["."], "erase_transparent": True},
    ]))))
    assert erased["patches"][0]["status"] == "changed" and erased["patches"][0]["changed_pixels"] == 1
    readback = payload(run(sprite_map.get_sprite_map(
        filename=project, layer_name="Lock", frame_index=1, region=Region(x=1, y=0, width=1, height=1),
    )))
    assert readback["rows"] == ["."]

    before = digest(project)
    cancelled = payload(run(sprite_map.draw_sprite_maps(filename=project, palette={"B": "#ABCDEF"}, maps=map_edits([
        {"layer_name": "Lock", "frame_index": 1, "x": 2, "y": 0, "rows": ["B"]},
        {"layer_name": "Lock", "frame_index": 1, "x": 2, "y": 0, "rows": ["."], "erase_transparent": True},
    ]))))
    assert [patch["status"] for patch in cancelled["patches"]] == ["changed", "changed"]
    assert cancelled["write_status"] == "unchanged"
    assert digest(project) == before


def test_batch_palette_only_change_persists_new_palette_on_disk_without_changing_pixels(tmp_path):
    project = str(tmp_path / "palette.aseprite")
    run(canvas.create_canvas(4, 4, filename=project, initial_layers=["ink"], palette=["#102030"]))
    run(sprite_map.draw_sprite_maps(
        filename=project,
        palette={"P": "#405060"},
        maps=map_edits([{"layer_name": "ink", "frame_index": 1, "x": 1, "y": 2, "rows": ["P"]}]),
    ))
    pixels_before = frame_image(project, 1, tmp_path).tobytes()
    digest_before = digest(project)

    result = payload(run(sprite_map.draw_sprite_maps(
        filename=project,
        palette={"A": "#AABBCC", "B": "#112233"},
        sync_palette=True,
        maps=map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["."]}]),
    )))
    assert result["write_status"] == "committed" and result["palette_changed"] is True
    assert result["patches"][0]["status"] == "transparent_skipped"
    assert result["patches"][0]["changed_pixels"] == 0
    assert digest(project) != digest_before
    assert payload(run(palette.get_palette(filename=project))) == ["#AABBCC", "#112233"]
    assert frame_image(project, 1, tmp_path).tobytes() == pixels_before


def test_palette_merge_workspace_creation_and_layer_groups_in_single_process(tmp_path, monkeypatch):
    project = tmp_path / "potion.aseprite"
    observed = _observe_execution(monkeypatch)
    colors = ["#1E1428", "#6DC2CA", "#DEEED6"]
    created = payload(run(canvas.create_canvas(
        16, 16, filename=str(project), initial_layers=["back", "liquid", "front"], palette=colors,
    )))
    assert observed == {"processes": 1, "commits": 1}
    assert payload(run(palette.get_palette(filename=str(project)))) == colors
    assert created["layer_paths"] == [layer["path"] for layer in payload(run(animation.get_sprite_info(str(project))))["layers"]]
    assert created["palette_size"] == len(colors)

    observed["processes"] = observed["commits"] = 0
    run(sprite_map.draw_sprite_maps(
        filename=str(project),
        palette={"A": "#112233", "B": "#44556680"},
        sync_palette=True,
        maps=map_edits([
            {"layer_name": "back", "frame_index": 1, "rows": ["AB"]},
            {"layer_name": "front", "frame_index": 1, "rows": [".C"], "palette": {"C": "#778899"}},
        ]),
    ))
    assert observed == {"processes": 1, "commits": 1}
    assert payload(run(palette.get_palette(filename=str(project)))) == ["#112233", "#445566", "#778899"]

    layered = tmp_path / "layered.aseprite"
    observed["processes"] = 0
    run(sprite_map.create_layered_sprite(
        filename=str(layered),
        rows=["AB"],
        palette={"A": "#AA1122", "B": "#33BB44"},
        layers=sprite_rules([
            {"name": "base", "mapping": {"A": "A", "B": "A"}},
            {"name": "top", "mapping": {"B": "B"}},
        ]),
        sync_palette=True,
    ))
    assert observed["processes"] == 1
    assert payload(run(palette.get_palette(filename=str(layered)))) == ["#AA1122", "#33BB44"]

    armor = tmp_path / "armor_set.aseprite"
    observed["processes"] = observed["commits"] = 0
    grouped = payload(run(canvas.create_canvas(
        16, 32, filename=str(armor),
        initial_layers=["bg"],
        layer_groups=layer_groups([
            {"name": "helmet", "layers": ["base", "outline"]},
            {"name": "armor", "layers": ["trim"], "groups": [{"name": "chest", "layers": ["base"]}]},
        ]),
    )))
    assert observed == {"processes": 1, "commits": 1}
    assert grouped["layer_paths"] == [
        ["bg"], ["helmet"], ["helmet", "base"], ["helmet", "outline"],
        ["armor"], ["armor", "trim"], ["armor", "chest"], ["armor", "chest", "base"],
    ]
    run(sprite_map.draw_sprite_maps(
        filename=str(armor),
        palette={"A": "#f4e6d6", "B": "#6dc2ca"},
        maps=map_edits([
            {"layer_name": ["helmet", "base"], "frame_index": 1, "x": 4, "y": 4, "rows": ["AA"]},
            {"layer_name": ["armor", "chest", "base"], "frame_index": 1, "x": 4, "y": 20, "rows": ["BB"]},
        ]),
    ))
    run(fx.outline_cel(filename=str(armor), layer_name=["helmet", "base"], frame_index=1, color="#554455"))
    img = frame_image(str(armor), 1, tmp_path)
    assert img.getpixel((3, 4)) == (0x55, 0x44, 0x55, 255)
    assert img.getpixel((3, 20)) == (0, 0, 0, 0)

    preferred = tmp_path / "preferred"
    preferred.mkdir()
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(preferred))
    rel_created = payload(run(canvas.create_canvas(8, 8, filename="sub/new_item")))
    assert Path(rel_created["filename"]) == preferred / "sub" / "new_item.aseprite"
    assert (preferred / "sub" / "new_item.aseprite").is_file()


def test_initialized_canvas_request_palette_and_create_layered_sprite_over_stdio(tmp_path):
    first = tmp_path / "shared.aseprite"
    second = tmp_path / "local.aseprite"
    named_layers = ["base", '上色/亮"点']
    pal = {"A": "#f00", "B": "#0f0"}
    maps = [
        {"layer_name": ["base"], "frame_index": 1, "rows": ["AB"]},
        {"layer_name": [named_layers[1]], "frame_index": 1, "rows": [".A"], "palette": {"A": "#00f"}},
        {"layer_name": ["base"], "frame_index": 1, "rows": [".."], "palette": {}},
    ]
    target = tmp_path / "new.aseprite"
    other = tmp_path / "other.ase"
    layered_palette = {"A": "#a41", "B": "#fc8", "O": "#234"}
    rules = [
        {"name": "base", "mapping": {"A": "A", "B": "A"}},
        {"name": "shade", "mapping": {"B": "B"}},
        {"name": "outline", "mapping": {"O": "O"}},
        {"name": "notes", "mapping": {}},
    ]
    layered_args = {"filename": str(target.with_suffix("")), "rows": ["AB.", ".O."], "palette": layered_palette, "layers": rules}

    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            result = call(send, receive, tool_name, arguments)
            assert result["isError"] is False, result
            return result["structuredContent"]["data"]

        for filename, arguments in [
            (first, {"maps": maps, "palette": pal}),
            (second, {"maps": [maps[0] | {"palette": pal}, *maps[1:]]}),
        ]:
            invoke("create_canvas", filename=str(filename), width=2, height=1, initial_layers=named_layers)
            invoke("draw_sprite_maps", **arguments)
            info = invoke("get_sprite_info")
            assert [layer["path"] for layer in info["layers"]] == [[name] for name in named_layers]

        before = digest(second)
        original_first = digest(first)
        for initial_layers in ([], [""], ["same", "same"]):
            bad = call(send, receive, "create_canvas", {
                "filename": str(first), "width": 4, "height": 3, "overwrite": True, "initial_layers": initial_layers,
            })
            assert bad["isError"] is True and digest(first) == original_first
            assert Path(invoke("review_frame", frame_index=1)["filename"]) == second
        assert digest(second) == before

        definition, = invoke("search_tools", query="分层绘制", detail="full", limit=1)["tools"]
        assert definition["name"] == "create_layered_sprite"
        created = call(send, receive, "call_tool", {"name": "create_layered_sprite", "arguments": layered_args})
        assert not created["isError"], created
        validate(created["structuredContent"], definition["outputSchema"])
        receipt = created["structuredContent"]["data"]
        assert receipt["layer_paths"] == [[rule["name"]] for rule in rules]
        assert Path(receipt["filename"]) == target

        base = invoke("get_sprite_map", layer_name=["base"], region=dict(x=0, y=0, width=3, height=2), palette=layered_palette)
        assert base["rows"] == ["AA.", "..."]
        expected = (
            (170, 68, 17, 255), (255, 204, 136, 255), (0, 0, 0, 0),
            (0, 0, 0, 0), (34, 51, 68, 255), (0, 0, 0, 0),
        )
        assert frame_image(str(target), 1, tmp_path).tobytes() == bytes(v for px in expected for v in px)

        original_target = digest(target)
        for changes, message in [
            ({}, "already exists"),
            ({"filename": str(other), "layers": [rules[0], rules[0], *rules[1:]]}, "unique"),
        ]:
            failed = call(send, receive, "call_tool", {"name": "create_layered_sprite", "arguments": layered_args | changes})
            assert failed["isError"] and message in failed["content"][0]["text"]
            assert not other.exists() and digest(target) == original_target

        invoke("call_tool", name="create_layered_sprite", arguments={
            "filename": str(other), "rows": [".."], "palette": {},
            "layers": [{"name": "sketch", "mapping": {}}],
        })
        assert frame_image(str(other), 1, tmp_path).getbbox() is None

    rendered_first = frame_image(first.as_posix(), 1, tmp_path)
    assert rendered_first.tobytes() == frame_image(second.as_posix(), 1, tmp_path).tobytes()
    assert tuple(rendered_first.getpixel((x, 0)) for x in range(2)) == ((255, 0, 0, 255), (0, 0, 255, 255))


def test_ordered_batch_uses_one_process_and_commit_and_preserves_on_failure(new_sprite, tmp_path, monkeypatch):
    filename = new_sprite(8, 8)
    run(animation.add_frames(filename=filename, count=1))
    observed = _observe_execution(monkeypatch, filename)
    maps = [
        {"layer_name": "base", "frame_index": 1, "rows": ["A..."], "palette": {"A": "#1234567f"}, "mirror_x": True},
        {"layer_name": "top", "frame_index": 2, "rows": ["BB"], "palette": {"B": "#00ff00"}},
        {"layer_name": ["base"], "frame_index": 1, "rows": [".C"], "palette": {"C": "#0000ff"}, "erase_transparent": True, "create_if_missing": False},
    ]
    receipt = payload(run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits(maps))))
    assert observed == {"processes": 1, "commits": 1}
    assert receipt["layer_paths"] == [["base"], ["top"]]
    image = frame_image(filename, 1, tmp_path)
    assert [image.getpixel((x, 0)) for x in range(4)] == [(0, 0, 0, 0), (0, 0, 255, 255), (0, 0, 0, 0), (18, 52, 86, 127)]
    before = digest(filename)
    for invalid, diagnostic in [
        (maps[:1] + [{"layer_name": "top", "frame_index": 99, "rows": ["A"], "palette": {"A": "#fff"}}], "maps[1]"),
        (maps[:1] + [{"layer_name": "missing/child", "frame_index": 1, "rows": ["A"], "palette": {"A": "#fff"}}], "maps[1]"),
        ([{"layer_name": "empty", "frame_index": 1, "rows": ["."], "palette": {}},
          {"layer_name": "empty", "frame_index": 1, "rows": ["A"], "palette": {"A": "#fff"}, "create_if_missing": False}], "maps[1]"),
    ]:
        assert diagnostic in failure(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits(invalid)))
        assert digest(filename) == before
    assert not list(tmp_path.glob(".aseprite-edit-*"))


def test_literal_layer_names_and_nested_path_read_distinct_pixels(tmp_path):
    project = tmp_path / "literal-names.aseprite"
    literal = '["UI","Button"]'
    path = ["UI", "Button"]
    run(canvas.create_canvas(
        2, 2, filename=str(project), initial_layers=[literal, "null"],
        layer_groups=layer_groups([{"name": "UI", "layers": ["Button"]}]),
    ))
    # Seed by exact paths so the lookup under test cannot also choose where to write.
    run(sprite_map.draw_sprite_maps(
        filename=str(project), palette={"R": "#ff0000", "G": "#00ff00", "B": "#0000ff"},
        maps=map_edits([
            {"layer_name": [literal], "frame_index": 1, "rows": ["R"]},
            {"layer_name": ["null"], "frame_index": 1, "rows": ["G"]},
            {"layer_name": path, "frame_index": 1, "rows": ["B"]},
        ]),
    ))
    original = digest(project)
    with connected_server() as (send, receive):
        for layer, expected in [
            (literal, (255, 0, 0, 255)),
            ("null", (0, 255, 0, 255)),
            (path, (0, 0, 255, 255)),
        ]:
            reply = call(send, receive, "call_tool", {
                "name": "get_pixel_color",
                "arguments": {"filename": str(project), "layer_name": layer, "frame_index": 1, "x": 0, "y": 0},
            })
            assert not reply["isError"], (layer, reply)
            pixel = reply["structuredContent"]["data"]
            assert (pixel["r"], pixel["g"], pixel["b"], pixel["a"]) == expected, layer
    assert digest(project) == original


def test_batch_keeps_preflight_targets_when_a_new_name_shadows_a_nested_layer(new_sprite):
    filename = new_sprite()
    run(canvas.add_group(filename=filename, group_name="art"))
    run(canvas.add_layer(filename=filename, layer_name="ink", group=["art"]))
    result = payload(run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([
        {"layer_name": ["ink"], "frame_index": 1, "rows": ["A"], "palette": {"A": "#f00"}},
        {"layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#0f0"}},
    ]))))
    assert result["layer_paths"] == [["ink"], ["art", "ink"]]
    for ref, expected in [(["ink"], "#ff0000"), (["art", "ink"], "#00ff00")]:
        grid = payload(run(sprite_map.get_sprite_map(filename=filename, layer_name=ref, region=Region(x=0, y=0, width=1, height=1))))
        assert list(grid["palette"].values()) == [expected]


def test_mirror_erase_and_exact_grid_alpha_round_trip(new_sprite, tmp_path):
    filename = new_sprite(16, 16)
    run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([{
        "layer_name": "ink", "frame_index": 1,
        "rows": ["A..."], "palette": {"A": "#ff0000"}, "mirror_x": True, "erase_transparent": True,
    }])))
    image = frame_image(filename, 1, tmp_path)
    assert [image.getpixel((x, 0)) for x in range(4)] == [
        (255, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 0), (255, 0, 0, 255),
    ]
    run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([{
        "layer_name": "ink", "frame_index": 1, "x": 1, "y": 2,
        "rows": ["ABCD"],
        "palette": {"A": "#ff000001", "B": "#ff00007f", "C": "#ff000080", "D": "#ff0000ff"},
    }])))
    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=1,
        pixels=[{"x": 15, "y": 15, "color": "#123456"}],
    ))
    read = payload(run(sprite_map.get_sprite_map(
        filename=filename, layer_name="ink", frame_index=1,
        region=Region(x=1, y=2, width=4, height=1), transparent="0",
    )))
    assert read["lossy"] is False and "0" not in read["palette"]
    read["palette"] = {char: colour.replace("ff0000", "00ff00") for char, colour in read["palette"].items()}
    run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([{
        "layer_name": "ink", "frame_index": 1, "x": 1, "y": 2,
        "rows": read["rows"], "palette": read["palette"], "transparent": read["transparent"],
        "erase_transparent": True,
    }])))
    image = frame_image(filename, 1, tmp_path)
    assert [image.getpixel((x, 2)) for x in range(1, 5)] == [
        (0, 255, 0, 1), (0, 255, 0, 127), (0, 255, 0, 128), (0, 255, 0, 255),
    ]
    assert image.getpixel((15, 15)) == (18, 52, 86, 255)


def test_batch_timeline_edits_validate_all_frames_and_layer_paths(tmp_path):
    source = str(tmp_path / "variants.aseprite")
    paths = [["calico", "head"], ["tabby", "head"]]
    run(canvas.create_canvas(8, 8, filename=source, layer_groups=layer_groups([
        {"name": name, "layers": ["head"]} for name, _ in paths
    ])))
    run(animation.add_frames(filename=source, count=7, duration_ms=100))
    run(sprite_map.draw_sprite_maps(filename=source, maps=map_edits([
        {"layer_name": path, "frame_index": frame, "x": x, "y": 1, "rows": ["X"]}
        for x, path in zip((1, 4), paths, strict=True) for frame in (3, 4, 6)
    ]), palette={"X": "#ff0000"}))
    durations = [240, 100, 90, 170, 210, 100, 100, 150]
    with connected_server() as (send, receive):
        def extension(name, **arguments):
            return call(send, receive, "call_tool", {"name": name, "arguments": {"filename": source} | arguments})

        edits = [{"frame_index": index, "duration_ms": duration} for index, duration in enumerate(durations, 1)]
        batch = extension("set_frame_durations", frames=edits[:-1])
        assert batch["structuredContent"]["data"]["frame"] == 1
        changed = extension("set_frame_durations", frames=[edits[-1]])["structuredContent"]
        assert changed["data"]["frame"] == 8
        follow = changed["next"][0]
        replay = call(send, receive, follow["tool"], follow["args"])
        assert replay["structuredContent"]["data"]["frame"] == 8
        info = call(send, receive, "get_sprite_info", {"filename": source})
        assert info["structuredContent"]["data"]["durations_ms"] == durations

        offset = {"start_frame": 4, "end_frame": 5, "dx": 0, "dy": 1}
        result = extension("offset_cel_positions", layer_names=paths, **offset)
        assert result["structuredContent"]["data"]["layer_paths"] == paths
        for frame, y in [(3, 1), (4, 2), (6, 1)]:
            image = frame_image(source, frame, tmp_path)
            assert image.getpixel((1, y)) == image.getpixel((4, y)) == (255, 0, 0, 255)
            assert image.getpixel((1, 3 - y))[3] == 0
        assert not frame_image(source, 5, tmp_path).getbbox()

        original = digest(source)
        for result, message in [
            (extension("set_frame_durations", frames=[edits[0], {"frame_index": 9, "duration_ms": 100}]), "out of range"),
            (extension("set_frame_durations", frames=[edits[0]] * 2), "Duplicate frame index"),
            (extension("offset_cel_positions", layer_names=[paths[0], ["missing"]], **offset), "not found"),
            (extension("offset_cel_positions", layer_names=[paths[0], "head"], **offset), "Duplicate layer"),
        ]:
            assert result["isError"] and message in result["content"][0]["text"]
        assert digest(source) == original
        legacy = extension("offset_cel_positions", layer_name=paths[0], **offset)
        assert legacy["structuredContent"]["data"]["layer_paths"] == paths[:1]


def test_frame_copies_cel_isolation_regions_and_create_overwrite(new_sprite, sprite, tmp_path):
    # Same-frame copy & appended copy overwriting inherited last-frame cels.
    filename = new_sprite()
    paint(filename)
    original = digest(filename)
    run(animation.copy_frame(filename=filename, source_frame=1, target_frame=1))
    assert digest(filename) == original
    run(animation.copy_frame(filename=filename, source_frame=1))
    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=2,
        pixels=[{"x": 0, "y": 0, "color": "#0000ff"}],
    ))
    result = payload(run(animation.copy_frame(filename=filename, source_frame=1, replace=False)))
    assert result["frame"] == 3
    assert frame_image(filename, 3, tmp_path).tobytes() == frame_image(filename, 1, tmp_path).tobytes()

    # Explicit draw changes only selected cel; create_canvas requires overwrite=True.
    with pytest.raises(ToolError, match="already exists"):
        run(canvas.create_canvas(8, 8, filename=filename))
    with pytest.raises(ToolError, match="editable project"):
        run(canvas.create_canvas(8, 8, filename=str(tmp_path / "wrong.png")))
    run(canvas.create_canvas(8, 8, filename=filename, overwrite=True))
    assert payload(run(animation.get_sprite_info(filename=filename)))["width"] == 8
    unicode_target = tmp_path / "新目录" / "新工程"
    run(canvas.create_canvas(16, 16, filename=str(unicode_target)))
    assert unicode_target.with_suffix(".aseprite").exists()
    assert state.get_active_file() == str(unicode_target.with_suffix(".aseprite"))

    # Copy, move, erase regions & erase_color on `sprite`.
    run(selection.copy_region(filename=sprite, layer_name="body", frame_index=1, x=8, y=8, width=4, height=4, dest_x=0, dest_y=0))
    run(selection.move_region(filename=sprite, layer_name="body", frame_index=1, x=0, y=0, width=4, height=4, dest_x=24, dest_y=24))
    image = frame_image(sprite, 1, tmp_path)
    red, clear = (208, 70, 72, 255), (0, 0, 0, 0)
    assert image.getpixel((0, 0)) == clear and image.getpixel((24, 24)) == red and image.getpixel((8, 8)) == red
    run(selection.erase_region(filename=sprite, layer_name="body", frame_index=1, x=24, y=24, width=4, height=4))
    assert frame_image(sprite, 1, tmp_path).getpixel((24, 24)) == clear
    run(selection.erase_color(filename=sprite, layer_name="body", frame_index=1, color="#D04648", tolerance=0))
    assert frame_image(sprite, 1, tmp_path).getbbox() is None


def test_grouped_copies_ambiguous_paths_quality_repairs_and_cross_project_copy(new_sprite):
    filename = new_sprite()
    run(canvas.add_group(filename=filename, group_name="outer"))
    run(canvas.add_group(filename=filename, group_name="inner", parent_group="outer"))
    run(canvas.add_layer(filename=filename, layer_name="ink", group="outer/inner"))
    run(AsepriteCommand.execute_user_script('''
        local spr = app.activeSprite
        local group = spr.layers[2]; group.isVisible = false
        local layer = group.layers[1].layers[1]
        for index = 2, 7 do spr:newFrame() end
        local image = Image(2, 1, spr.colorMode)
        image:putPixel(0, 0, app.pixelColor.rgba(12, 34, 56, 255))
        local cel = spr:newCel(layer, spr.frames[2], image, Point(3, 4))
        cel.opacity = 127; cel.zIndex = 1
        for index, frame in ipairs(spr.frames) do frame.duration = index * 0.05 end
        local tag = spr:newTag(spr.frames[1], spr.frames[7]); tag.name = "keep"
        spr:saveAs(spr.filename)
    ''', filename))
    run(animation.copy_frame(filename=filename, source_frame=2, target_frame=1))
    run(animation.copy_cel(filename=filename, layer_name="outer/inner/ink", source_frame=2, target_frame=3))
    run(animation.propagate_frame_to_range(filename=filename, source_frame=2, start_frame=4, end_frame=5))
    run(animation.propagate_cels(filename=filename, layer_names=["outer/inner/ink"], source_frame=2, start_frame=6, end_frame=7))
    run(animation.duplicate_frame_range(filename=filename, start_frame=2, end_frame=2, times=2))
    output = run(AsepriteCommand.execute_user_script('''
        local spr = app.activeSprite
        local group = spr.layers[2]; local layer = group.layers[1].layers[1]
        assert(not group.isVisible)
        assert(#spr.tags == 1 and spr.tags[1].name == "keep" and #spr.frames == 9)
        for index, frame in ipairs(spr.frames) do
            local duration = index <= 7 and index * 0.05 or 0.1
            assert(math.abs(frame.duration - duration) < 0.001)
            local cel = layer:cel(frame)
            assert(cel.position == Point(3, 4) and cel.opacity == 127 and cel.zIndex == 1)
        end
        print("VERIFIED")
    ''', filename))
    assert output.strip() == "VERIFIED"

    # Slash-named group vs nested hierarchy, animation_sanitize, and cross-project copy.
    second = new_sprite()
    group = '组/带斜杠:"'
    assert payload(run(canvas.add_group(filename=second, group_name=group)))["layer_paths"] == [[group]]
    for parent in ([group], None):
        receipt = payload(run(canvas.add_layer(filename=second, layer_name="ink", group=parent)))
        assert receipt["layer_paths"] == ([[group, "ink"]] if parent else [["ink"]])
    run(canvas.add_layer(filename=second, layer_name="literal/ink"))
    maps = [{"layer_name": ref, "frame_index": 1, "rows": ["A"], "palette": {"A": color}}
            for ref, color in [([group, "ink"], "#f00"), (["ink"], "#0f0"), (["literal/ink"], "#00f")]]
    run(sprite_map.draw_sprite_maps(filename=second, maps=map_edits(maps)))
    run(canvas.add_layer(filename=second, layer_name="empty", group=[group]))
    validation = payload(run(quality.validate_scene(filename=second, required_layers=[[group, "empty"], [group, "absent"]])))
    assert validation["missing_layers"] == [[group, "absent"]]
    assert validation["missing_cels"] == [{"layer": [group, "empty"], "frame": 1}]
    run(quality.ensure_layers_present(filename=second, layer_names=[[group, "empty"]]))
    run(animation.add_frames(filename=second, count=1))
    options = dict(
        filename=second,
        layer_names=[[group, "ink"]],
        layer_frame_ranges=[quality.LayerFrameRange(layer=[group, "ink"], ranges=[(1, 1)])],
        layer_order=[[group, "empty"], [group, "ink"]],
        out_of_range_action="delete_cels",
    )
    before = digest(second)
    assert payload(run(quality.animation_sanitize(**options, report_only=True)))["out_of_range"] == 1
    assert digest(second) == before
    assert payload(run(quality.animation_sanitize(**options)))["deleted"] == 1

    target = new_sprite()
    run(canvas.add_group(filename=target, group_name=group))
    copied = payload(run(scene.copy_layers_between_sprites(source_filename=second, target_filename=target, layer_names=[[group, "ink"]])))
    assert copied["layer_paths"] == [[group, "ink"]]
    renamed = payload(run(layers.rename_layer(filename=target, layer_name=[group, "ink"], new_name="final")))
    assert renamed["layer_paths"] == [[group, "final"]]
    duplicate = payload(run(layers.duplicate_layer(filename=target, layer_name=[group, "final"])))
    assert duplicate["layer_paths"] == [[group, "final copy"]]
    run(canvas.add_layer(filename=target, layer_name="final", group=[group]))
    assert "Ambiguous" in failure(sprite_map.get_sprite_map(filename=target, layer_name=[group, "final"], region=Region(x=0, y=0, width=1, height=1)))


def test_commit_and_operation_faults_preserve_source_and_clean_staging(new_sprite, tmp_path, monkeypatch):
    filename = new_sprite()
    paint(filename)
    original = digest(filename)
    replace = editing.os.replace

    def fail_commit(source, destination):
        if str(destination) == filename:
            raise OSError("project destination locked")
        return replace(source, destination)

    with monkeypatch.context() as fault:
        fault.setattr(editing.os, "replace", fail_commit)
        with pytest.raises(ToolError, match="destination locked"):
            run(drawing.draw_pixels_at(
                filename=filename, layer_name="ink", frame_index=1,
                pixels=[{"x": 0, "y": 0, "color": "#ffffff"}],
            ))
    assert digest(filename) == original
    assert not list(Path(filename).parent.glob(".aseprite-edit-*"))

    run_command = AsepriteCommand.run_command
    for fault_kind, message in [
        ("missing result", "readable result"),
        ("invalid result", "invalid result"),
        ("missing project", "saved no project"),
    ]:
        operation_paths = []

        async def corrupt_op(args, kind=fault_kind):
            stdout = await run_command(args)
            params = dict(args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "--script-param")
            request, result_file = Path(params["request"]), Path(params["result"])
            operation_paths.append(request.parent)
            if kind == "missing result":
                result_file.unlink()
            elif kind == "invalid result":
                result_file.write_text('{"ok":true,"value":{"changed":true}}', encoding="utf-8")
            else:
                next(Path(filename).parent.glob(".aseprite-edit-*/*.aseprite")).unlink()
            return stdout + "\nERROR:script output is not a result"

        with monkeypatch.context() as patch:
            patch.setattr(AsepriteCommand, "run_command", corrupt_op)
            with pytest.raises(ToolError, match=message):
                run(drawing.draw_pixels_at(
                    filename=filename, layer_name="ink", frame_index=1,
                    pixels=[{"x": 1, "y": 1, "color": "#fff"}],
                ))
        assert digest(filename) == original
        assert operation_paths and all(not path.exists() for path in operation_paths)
        assert not list(Path(filename).parent.glob(".aseprite-edit-*"))

    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=1,
        pixels=[{"x": 0, "y": 0, "color": "#ffffff"}],
    ))
    assert frame_image(filename, 1, tmp_path).getpixel((0, 0)) == (255, 255, 255, 255)


def test_packaged_runtime_error_recovery_and_special_paths_over_stdio(tmp_path):
    source = tmp_path / "精灵" / "画 布=角色.aseprite"
    output = tmp_path / "审阅.png"
    layer_name = '纹理"\\details\'s'
    with connected_server(cwd=tmp_path, env={"ASERITE_MCP_WORKSPACE": str(tmp_path)}) as (send, receive):
        without_sprite = call(send, receive, "run_lua_script", {"script": 'print("无工程")'})
        assert not without_sprite["isError"] and without_sprite["structuredContent"]["data"]["stdout"].strip() == "无工程"
        assert call(send, receive, "create_canvas", {"width": 0, "height": 16, "filename": str(source)})["isError"]
        assert not source.exists()
        assert not call(send, receive, "create_canvas", {"width": 16, "height": 16, "filename": str(source)})["isError"]
        original = source.read_bytes()

        for name, arguments, diagnostic in [
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "missing", "frame_index": 1, "create_if_missing": False,
                "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
            }}, "Existing layers:"),
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "Layer 1", "frame_index": 2,
                "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
            }}, "cels.lua:"),
            ("run_lua_script", {"script": "local x = nil; print(x.y)"}, "attempt to index a nil value"),
        ]:
            result = call(send, receive, name, arguments)
            assert result["isError"] and diagnostic in result["content"][0]["text"]
            assert source.read_bytes() == original

        drawn = call(send, receive, "call_tool", {"name": "draw_pixels_at", "arguments": {
            "filename": "精灵/画 布=角色.aseprite", "layer_name": [layer_name], "frame_index": 1,
            "pixels": [{"x": 2, "y": 3, "color": "#ff0000"}, {"x": 2, "y": 3, "color": "#12345680"}],
        }})
        assert not drawn["isError"] and drawn["structuredContent"]["data"]["layer_paths"] == [[layer_name]]
        assert not call(send, receive, "export_frame", {"frame_index": 1, "output_filename": str(output), "scale": 2})["isError"]
        with Image.open(output) as image:
            assert image.size == (32, 32)
            assert image.convert("RGBA").getpixel((4, 6)) == (18, 52, 86, 128)
    assert not list(source.parent.glob(".aseprite-edit-*"))


def test_fx_dither_shadow_outline_geometry_recolor_quantize_and_text(new_sprite, tmp_path, bitmap_font):
    # Dither detail (including offset cel), outline notch/hole, text stamp.
    dither_proj = new_sprite(12, 12)
    run(sprite_map.draw_sprite_maps(filename=dither_proj, maps=map_edits([{
        "layer_name": "ink", "frame_index": 1, "x": 5, "y": 5,
        "rows": ["A..A", "ABAA", "AAAA", "A..A"], "palette": {"A": "#123456", "B": "#00FF0080"},
    }])))
    run(fx.draw_dither_detail(filename=dither_proj, layer_name="ink", frame_index=1, x=5, y=5, width=4, height=4, color="#FF0000", density=0.5))
    pixels = payload(run(pixel_read.get_pixels_rect(filename=dither_proj, layer_name="ink", frame_index=1, region=Region(x=5, y=5, width=4, height=2))))
    assert [(p["r"], p["g"], p["b"], p["a"]) for p in pixels] == [
        (255, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 0), (18, 52, 86, 255),
        (18, 52, 86, 255), (255, 0, 0, 128), (18, 52, 86, 255), (255, 0, 0, 255),
    ]

    run(drawing.draw_pixels_at(filename=dither_proj, layer_name="offset", frame_index=1, pixels=[{"x": 1, "y": 1, "color": "#123456"}]))
    run(animation.set_cel_position(filename=dither_proj, layer_name="offset", frame_index=1, x=3, y=2))
    run(fx.draw_dither_detail(filename=dither_proj, layer_name="offset", frame_index=1, x=4, y=3, width=1, height=1, color="#00FF00", density=1))
    assert payload(run(pixel_read.get_pixel_color(filename=dither_proj, layer_name="offset", frame_index=1, x=4, y=3)))["hex"].lower() == "#00ff00"

    notch_proj = new_sprite(7, 7)
    rows = [".X.X...", ".XXX...", ".......", ".....X.", "....X.X", ".....X."]
    run(sprite_map.draw_sprite_maps(filename=notch_proj, maps=map_edits([{"layer_name": "soft", "frame_index": 1, "rows": rows, "palette": {"X": "#ffffff"}}])))
    run(fx.outline_cel(notch_proj, layer_name="soft", frame_index=1, inner_notch_color="#78889880"))
    soft_px = payload(run(pixel_read.get_pixel_color(filename=notch_proj, layer_name="soft", frame_index=1, x=2, y=0)))
    assert (soft_px["hex"].lower(), soft_px["a"]) == ("#788898", 128)
    hole_px = payload(run(pixel_read.get_pixel_color(filename=notch_proj, layer_name="soft", frame_index=1, x=5, y=4)))
    assert (hole_px["hex"].lower(), hole_px["a"]) == ("#000000", 255)

    # Text stamp holes, alpha compositing, and canvas clipping.
    label_proj = new_sprite(8, 8)
    run(drawing.draw_rectangle_at(filename=label_proj, layer_name="label", frame_index=1, x=0, y=0, width=8, height=8, color="#0000ff", fill=True))
    stamped = payload(run(text.draw_text(filename=label_proj, text="O", x=-1, y=1, font=bitmap_font, layer_name=["label"], frame_index=1, color="#ff000080")))
    assert stamped["stamp_bounds"] == {"x": -1, "y": 1, "width": 4, "height": 5}
    rendered_label = frame_image(label_proj, 1, tmp_path)
    for y in range(8):
        for x in range(8):
            covered = 1 <= y < 6 and x < 3 and FIXTURE_GLYPHS["O"][y - 1][x + 1] == "#"
            assert rendered_label.getpixel((x, y)) == ((128, 0, 127, 255) if covered else (0, 0, 255, 255))

    # Native colour processing (extract_palette, invert_colors, replace_color).
    colour_proj = new_sprite(8, 8)
    colours = ["#000000", "#ff0000", "#00ff00", "#0000ff", "#ffff00"]
    run(drawing.draw_pixels_at(filename=colour_proj, layer_name="ink", frame_index=1, pixels=[{"x": x, "y": 0, "color": c} for x, c in enumerate(colours)]))
    extracted = payload(run(native_fx.extract_palette(filename=colour_proj, max_colors=8)))
    assert sorted(extracted["colors"]) == ["#000000", "#0000FF", "#00FF00", "#FF0000", "#FFFF00"]
    run(native_fx.invert_colors(filename=colour_proj, layer_name="ink", frame_index=1))
    run(fx.replace_color(filename=colour_proj, layer_name="ink", frame_index=1, from_color="#00ffff", to_color="#123456", tolerance=0))
    assert frame_image(colour_proj, 1, tmp_path).getpixel((1, 0)) == (18, 52, 86, 255)


def test_geometry_shadow_recolor_quantize_cleanup_and_import_transforms_over_stdio(tmp_path):
    geometry = tmp_path / "geometry.aseprite"
    quill = tmp_path / "quill.aseprite"
    variants = tmp_path / "variants.aseprite"

    def points(*pairs):
        return [{"x": x, "y": y} for x, y in pairs]

    operations = [
        {"kind": "polygon", "points": points((1, 1), (10, 1), (6, 10)), "color": "#112233", "fill": True, "layer_name": "ink"},
        {"kind": "path", "points": points((11, 3), (6, 3), (4, 7)), "color": "#CC8844", "thickness": 2, "layer_name": "ink"},
        {"kind": "path", "points": points((-100_000_000, 5), (100_000_000, 5)), "color": "#00cc00", "layer_name": "ink"},
    ]

    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            reply = call(send, receive, tool_name, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]["data"]

        invoke("create_canvas", filename=str(geometry), width=12, height=12)
        invoke("call_tool", name="draw_geometry", arguments={"filename": str(geometry), "frame_index": 1, "operations": operations})
        committed = digest(geometry)
        failed = call(send, receive, "call_tool", {"name": "draw_geometry", "arguments": {
            "filename": str(geometry), "frame_index": 1,
            "operations": [operations[0] | {"color": "#ff0000"}, operations[1] | {"layer_name": ["missing", "leaf"]}],
        }})
        assert failed["isError"] and "operations[1]" in failed["content"][0]["text"] and digest(geometry) == committed

        # Clipped drop_shadow.
        invoke("create_canvas", filename=str(quill), width=8, height=8, initial_layers=["body", "quill"])
        invoke("draw_sprite_maps", filename=str(quill), maps=[
            {"layer_name": "body", "frame_index": 1, "x": 3, "y": 3, "rows": ["M.M"], "palette": {"M": "#ffffff80"}},
            {"layer_name": "quill", "frame_index": 1, "x": 2, "y": 2, "rows": ["OO"], "palette": {"O": "#ffffffff"}},
        ])
        shadow_args = {"filename": str(quill), "layer_name": ["quill"], "frame_index": 1, "shadow_layer": "shadow",
                       "dx": 1, "dy": 1, "color": "#12345680", "clip_to_layer": ["body"]}
        invoke("call_tool", name="drop_shadow", arguments=shadow_args)
        shadow = invoke("call_tool", name="get_pixel_color", arguments=dict(filename=str(quill), layer_name="shadow", frame_index=1, x=3, y=3))
        assert (shadow["r"], shadow["g"], shadow["b"], shadow["a"]) == (18, 52, 86, 64)
        invoke("call_tool", name="drop_shadow", arguments=shadow_args | {"dx": -8})
        assert invoke("review_frame", filename=str(quill), frame_index=1, layer_names=[["shadow"]], grid_mode="none")["cels"][0]["status"] == "missing_cel"

        # Recolor linked cels, quantize, clean_isolated_pixels, and import preprocessing transforms.
        invoke("create_canvas", filename=str(variants), width=8, height=8, initial_layers=["material", "clean", "import"],
               palette=["#006400", "#6E0000", "#C86400", "#C86600"])
        invoke("run_lua_script", filename=str(variants), auto_save=True, script="""
            local sprite = app.activeSprite
            local layer = sprite.layers[1]
            local image = Image(4, 1, ColorMode.RGB)
            image:putPixel(0, 0, app.pixelColor.rgba(16, 16, 16, 255))
            image:putPixel(1, 0, app.pixelColor.rgba(18, 18, 18, 128))
            image:putPixel(2, 0, app.pixelColor.rgba(225, 225, 225, 255))
            image:putPixel(3, 0, app.pixelColor.rgba(99, 40, 27, 255))
            sprite:newCel(layer, 1, image, Point(2, 3))
            app.activeLayer = layer; app.activeFrame = sprite.frames[1]
            app.command.NewFrame{ content = "cellinked" }
            app.command.NewFrame{ content = "cellinked" }
        """)
        recolored = invoke("call_tool", name="recolor_by_luminance", arguments={
            "filename": str(variants), "layer_name": ["material"], "end_frame": 2,
            "target_palette": ["#A0F0FF", "#001033"], "region": {"x": 2, "y": 3, "width": 3, "height": 1},
        })
        assert recolored["changed_pixels"] == 6
        invoke("draw_sprite_maps", filename=str(variants), palette={"R": "#BB0000", "B": "#0044BB"}, maps=[
            {"layer_name": "clean", "frame_index": 1, "x": 2, "y": 2, "rows": ["RBB", "BRB", "BBB"]},
        ])
        cleanup = {"filename": str(variants), "layer_name": "clean", "region": {"x": 3, "y": 3, "width": 1, "height": 1}}
        assert invoke("call_tool", name="clean_isolated_pixels", arguments=cleanup)["changed_pixels"] == 0
        assert invoke("call_tool", name="clean_isolated_pixels", arguments=cleanup | {"protect_diagonals": False})["changed_pixels"] == 1

        src_png = tmp_path / "source.png"
        img = Image.new("RGBA", (3, 1))
        img.putdata([(10, 200, 10, 255), (255, 20, 30, 120), (2, 20, 240, 70)])
        img.save(src_png)
        invoke("import_image_as_layer", filename=str(variants), image_path=str(src_png), layer_name="import",
               frame_index=1, x=1, y=5, target_width=6, target_height=2, chroma_key="#0AC80A",
               alpha_threshold=100, preserve_alpha=False)
        rect = invoke("call_tool", name="get_pixels_rect", arguments={
            "filename": str(variants), "layer_name": "import", "frame_index": 1, "region": {"x": 1, "y": 5, "width": 6, "height": 1},
        })
        assert [(p["r"], p["g"], p["b"], p["a"]) for p in rect] == [
            (10, 200, 10, 0), (10, 200, 10, 0), (255, 20, 30, 255), (255, 20, 30, 255), (2, 20, 240, 0), (2, 20, 240, 0),
        ]

    actual = frame_image(geometry, 1, tmp_path)
    assert actual.getpixel((0, 0)) == (0, 0, 0, 0)
    assert actual.getpixel((5, 9)) == (17, 34, 51, 255)
    assert actual.getpixel((10, 3)) == (204, 136, 68, 255)
    assert [actual.getpixel((x, 5)) for x in range(12)] == [(0, 204, 0, 255)] * 12


def test_tilemap_slices_and_ui_bevel_nine_slice_tile_and_stretch(new_sprite, sprite, tmp_path):
    # Tilemap paint, place, read, composite render & recovery.
    terrain_file = new_sprite(32, 32)
    run(tilemap.create_tilemap_layer(filename=terrain_file, layer_name="terrain", tile_width=8, tile_height=8))
    for index, height, colour in [(1, 8, "#3e8948"), (2, 4, "#743f39")]:
        run(tilemap.draw_on_tile(
            filename=terrain_file, layer_name="terrain", tile_index=index,
            pixels=[{"x": x, "y": y, "color": colour} for y in range(height) for x in range(8)],
        ))
    run(tilemap.set_tiles(
        filename=terrain_file, layer_name="terrain", frame_index=1,
        tiles=[{"col": 0, "row": 0, "tile_index": 1}, {"col": 1, "row": 0, "tile_index": 2}],
    ))
    assert payload(run(tilemap.get_tilemap_info(filename=terrain_file, layer_name="terrain"))) == {
        "tile_width": 8, "tile_height": 8, "tile_count": 2, "map_cols": 4, "map_rows": 4,
    }
    assert payload(run(tilemap.get_tile_at(filename=terrain_file, layer_name="terrain", frame_index=1, col=1, row=0)))["tile_index"] == 2
    original_terrain = digest(terrain_file)
    assert "get_tile_at" in failure(pixel_read.get_pixels_rect(filename=terrain_file, layer_name="terrain", frame_index=1, region=Region(x=0, y=0, width=1, height=1)))
    assert "out of range" in failure(tilemap.set_tiles(filename=terrain_file, layer_name="terrain", frame_index=1, tiles=[{"col": 0, "row": 0, "tile_index": 99}]))
    assert digest(terrain_file) == original_terrain

    # Slice metadata with pipe/comma delimiters.
    weird_name = "weird|name,x"
    run(slices.create_slice(filename=sprite, name=weird_name, x=1, y=2, width=16, height=16))
    run(slices.set_slice_center(filename=sprite, name=weird_name, x=4, y=4, width=8, height=8))
    run(slices.set_slice_pivot(filename=sprite, name=weird_name, x=8, y=6))
    assert payload(run(slices.list_slices(filename=sprite))) == [{
        "name": weird_name, "x": 1, "y": 2, "width": 16, "height": 16,
        "center": {"x": 4, "y": 4, "width": 8, "height": 8}, "pivot": {"x": 8, "y": 6},
    }]
    run(slices.delete_slice(filename=sprite, name=weird_name))
    assert payload(run(slices.list_slices(filename=sprite))) == []

    # UI bevel & nine-slice panels (both cross-file `tile` and same-file `stretch` verified via independent `frame_image`).
    template = tmp_path / "ui_template.aseprite"
    target = tmp_path / "hud.aseprite"
    run(canvas.create_canvas(16, 16, filename=str(template), initial_layers=["panel"]))
    run(drawing.draw_bevel_panel(filename=str(template), layer_name="panel", frame_index=1, x=0, y=0, width=8, height=8, preset="mc_panel"))
    run(slices.create_slice(filename=str(template), name="box", x=0, y=0, width=8, height=8))
    run(slices.set_slice_center(filename=str(template), name="box", x=3, y=3, width=2, height=2))

    run(canvas.create_canvas(64, 64, filename=str(target), initial_layers=["window", "stretched", "slots"]))
    run(drawing.draw_nine_slice_panel(
        filename=str(target), layer_name="window", frame_index=1,
        x=2, y=2, width=32, height=24, slice_name="box", source_filename=str(template), fill_mode="tile",
    ))
    run(drawing.draw_nine_slice_panel(
        filename=str(target), layer_name="stretched", frame_index=1,
        x=2, y=30, width=24, height=20, slice_name="box", source_filename=str(template), fill_mode="stretch",
    ))
    run(drawing.draw_bevel_panel(
        filename=str(target), layer_name="slots", frame_index=1,
        x=6, y=5, width=18, height=18, preset="mc_slot",
    ))
    rendered = frame_image(str(target), 1, tmp_path)
    assert rendered.getpixel((2, 2)) == (0, 0, 0, 0)
    assert rendered.getpixel((3, 3)) == (0, 0, 0, 255)
    assert rendered.getpixel((2, 30)) == (0, 0, 0, 0)
    assert rendered.getpixel((3, 31)) == (0, 0, 0, 255)
    assert rendered.getpixel((6, 5)) == (0x37, 0x37, 0x37, 255)
    assert rendered.getpixel((23, 22)) == (255, 255, 255, 255)
    assert rendered.getpixel((10, 10)) == (0x8B, 0x8B, 0x8B, 255)

    assert "smaller than 9-slice fixed border" in failure(drawing.draw_nine_slice_panel(
        filename=str(target), layer_name="window", frame_index=1,
        x=0, y=0, width=4, height=4, slice_name="box", source_filename=str(template),
    ))


def test_linear_tween_and_reordered_static_frames(animated_project, tmp_path):
    run(animation.tween_cel_positions_eased(
        filename=animated_project, layer_name="ink", start_frame=1, end_frame=4,
        start_x=0, start_y=3, end_x=6, end_y=0, easing="linear",
    ))
    output = tmp_path / "timing"
    result = payload(run(export.export_static_textures(
        filename=animated_project, output_directory=str(output), frame_indices=[3, 2],
        filenames=["blue.png", "green.png"],
    )))
    assert [entry["frame_index"] for entry in result["textures"]] == [3, 2]
    for name, pos, color in [("blue", (4, 1), (0, 0, 255, 255)), ("green", (2, 2), (0, 255, 0, 255))]:
        with Image.open(output / f"{name}.png") as png:
            assert png.getpixel(pos) == color
