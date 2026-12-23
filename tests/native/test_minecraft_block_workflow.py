"""Project-level acceptance for independent slots, resource bindings and editable timelines."""

import json
from pathlib import Path

from PIL import Image
import pytest

from support import call, connected_server, digest

pytestmark = pytest.mark.native


@pytest.fixture(scope="module")
def invoke():
    with connected_server() as session:
        def request(name, *, error=None, envelope=False, **args):
            if name in ("draw_sprite_maps", "create_canvas", "review_frame", "get_sprite_info"):
                reply = call(*session, name, args)
            else:
                reply = call(*session, "call_tool", {"name": name, "arguments": args})
            if error:
                assert reply["isError"] and error in reply["content"][0]["text"], reply
                return
            assert not reply["isError"], reply["content"][0]["text"]
            payload = reply["structuredContent"]
            return payload if envelope else payload["data"]
        yield request


@pytest.mark.parametrize("template,slots,particle", [
    ("cube_all", "all all all all all all", "all"),
    ("cube_column", "end end side side side side", "side"),
    ("cube_bottom_top", "top bottom side side side side", "side"),
    ("orientable", "top top front side side side", "front"),
    ("orientable_with_bottom", "top bottom front side side side", "bottom"),
    ("cube", "up down north south east west", "south"),
])
def test_default_variant_resolves_to_each_marked_face(invoke, tmp_path, template, slots, particle):
    filename = str(tmp_path / "press.aseprite")
    root = tmp_path / "pack"
    resource = root / "assets" / "mod"
    response = invoke("create_minecraft_block", template=template, filename=filename, face_size=4, envelope=True)
    created = response["data"]
    edit = response["next"][0]
    assert edit["missing_args"] == ["maps"] and "Template only" in edit["when"]
    assert edit["args"] == {"filename": filename}
    expected = dict(zip(("up", "down", "north", "south", "east", "west"), slots.split(), strict=True))
    assert set(created["slots"]) == set(expected.values())
    colors = {name: 40 + i*25 for i, name in enumerate(created["slots"])}
    edits = [
        {"layer_name": [name, "base"], "frame_index": 1, "slice_name": name,
         "palette": {"a": f"#{red:02x}0033", "b": "#11FF22"}, "rows": ["baaa", "aaaa", "aaaa", "aaaa"]}
        for name, red in colors.items()
    ]
    if template == "cube":
        edits.extend([
            {"layer_name": ["south", "base"], "frame_index": 1, "slice_name": "south", "x": 4,
             "palette": {"x": "#FF0000"}, "rows": ["x"]},
            {"layer_name": ["south", "shade"], "frame_index": 1, "x": 8, "y": 4,
             "palette": {"x": "#00FF00"}, "rows": ["x"]},
        ])
    painted = invoke("draw_sprite_maps", filename=filename, maps=edits)
    if template == "cube":
        assert painted["patches"][-2]["outside_slice"] == 1
        review = invoke("review_minecraft_block", filename=filename, views=list(expected), seam_preview=True,
                        wall_modes=["tile", "array"], save_preview_to=str(tmp_path / "cube.png"))
        assert review["template"] == "cube"
        assert {p["kind"] for p in review["previews"]} == {"overview", "views", "wall-tile", "wall-array", "seams"}
        assert all(Path(p["saved_preview_png"]).exists() for p in review["previews"])
        assert any(d["code"] == "slot_overflow" and d["samples"] == [[8, 4]] for d in review["diagnostics"])
        pairs = {key: pair["reversed"] for pair in review["edge_seams"] for key in pair["edges"]}
        assert len(pairs) == 12
        assert pairs["up.right - east.top"] and pairs["down.left - west.bottom"]
        assert not pairs["up.bottom - south.top"]
        wall = next(p for p in review["previews"] if p["kind"] == "wall-tile")
        with Image.open(wall["saved_preview_png"]) as image:
            marker = (17, 255, 34, 255)
            x, y = next((i, j) for j in range(image.height) for i in range(image.width)
                        if image.getpixel((i, j)) == marker)
            size = int(wall["scale"] * 4)
            assert all(image.getpixel((x + i*size, y + j*size)) == marker for i in range(3) for j in range(3))
            assert image.getpixel((x + size - 1, y))[0] == colors["up"]
    if template == "orientable_with_bottom":
        review = invoke("review_minecraft_block", filename=filename, wall_modes=["mixed"],
                        backgrounds=["light", "#141318"], save_preview_to=str(tmp_path / "views.png"))
        assert "North" in review["previews"][0]["views"][1]
        assert review["previews"][1]["kind"] == "wall-mixed"
        assert [page["background"] for page in review["previews"]] == ["light", "light", "#141318", "#141318"]
        assert len({page["saved_preview_png"] for page in review["previews"]}) == 4

    args = dict(filename=filename, template=template, block_id="mod:machines/press", output_directory=str(root))
    if template == "orientable_with_bottom":
        args["particle_slot"] = particle
    plan = invoke("export_minecraft_block", **args, dry_run=True)
    assert not root.exists() and not plan["files"] and all(c["status"] == "created" for c in plan["changes"])
    saved = invoke("export_minecraft_block", **args)
    state_path = resource / "blockstates/machines/press.json"
    state = json.loads(state_path.read_text())
    assert state["variants"] == {"": {"model": "mod:block/machines/press"}}
    model_path = resource / "models" / (state["variants"][""]["model"].split(":")[1] + ".json")
    model = json.loads(model_path.read_text())
    assert model["parent"] == f"minecraft:block/{template}"
    assert saved["faces"] == expected and saved["particle_slot"] == particle
    if template in ("cube", "orientable_with_bottom"):
        assert model["textures"]["particle"] == "#" + particle
    for face, slot in expected.items():
        ref = model["textures"][slot]
        suffix = "" if slot == "all" else "_" + slot
        assert ref == "mod:block/machines/press" + suffix, face
        with Image.open(resource / "textures" / (ref.split(":")[1] + ".png")) as png:
            assert png.size == (4, 4)
            assert png.getpixel((0, 0)) == (17, 255, 34, 255)
            assert png.getpixel((3, 3)) == (colors[slot], 0, 51, 255)
    if template == "cube":
        model_before = digest(model_path)
        invoke("draw_sprite_maps", filename=filename, maps=[{
            "layer_name": ["east", "base"], "slice_name": "east", "frame_index": 1, "rows": ["c"],
            "palette": {"c": "#ABCDEF"},
        }])
        updated = invoke("export_static_textures", filename=filename, block_template=template,
                         slice_names=["east"], output_directory=str(resource / "textures/block/machines"),
                         filename_pattern="press_{slice_name}.png", overwrite="textures", png_encoding="indexed")
        assert updated["files"] == [saved["textures"]["east"]["texture_file"]]
        with Image.open(updated["files"][0]) as image:
            assert image.mode == "P" and image.convert("RGBA").getpixel((0, 0)) == (171, 205, 239, 255)
        assert digest(model_path) == model_before


def test_local_geometry_shadow_and_outline(invoke, tmp_path):
    filename = str(tmp_path / "local.aseprite")
    invoke("create_minecraft_block", template="cube_column", filename=filename, face_size=4)
    base = ["side", "base"]
    args = dict(filename=filename, frame_index=1, slice_name="side")
    stroke = invoke("draw_geometry", **args, operations=[{
        "kind": "path", "points": [{"x": 1, "y": -2}, {"x": 1, "y": 0}], "layer_name": base, "color": "#aa0000",
    }])
    assert stroke["outside_slice"] == 2
    outline = invoke("outline_cel", **args, layer_name=base)
    assert outline["outside_slice"] == 1
    shadow = invoke("drop_shadow", **args, layer_name=base, shadow_layer=["side", "shade"], dx=0, dy=-1)
    assert shadow["outside_slice"] == 3
    ordinary = invoke("export_static_textures", filename=filename, slice_names=["end", "side"],
                      filenames=["a.png", "b.png"], output_directory=str(tmp_path))
    with Image.open(ordinary["files"][0]) as image:
        assert image.getbbox() is None
    with Image.open(ordinary["files"][1]) as image:
        assert image.convert("RGBA").getpixel((1, 0))[3] == 255


def test_editable_merge_and_mapped_missing_layers(invoke, tmp_path):
    sources = []
    for i, leaves in enumerate([["stem"], ["stem", "flower"]]):
        project = str(tmp_path / f"source{i}.aseprite")
        invoke("create_canvas", filename=project, width=4, height=4, layer_groups=[{"name": "plant", "layers": leaves}])
        invoke("draw_sprite_maps", filename=project, palette={"A": "#55CC11"}, maps=[
            {"layer_name": ["plant", name], "frame_index": 1, "rows": ["A"], "x": x, "y": i}
            for x, name in enumerate(leaves)
        ])
        sources.append({"filename": project})
    merged = str(tmp_path / "plants.aseprite")
    merged_response = invoke("merge_sprites_as_frames", sources=sources, filename=merged, tag_name="growth", envelope=True)
    result = merged_response["data"]
    assert merged_response["next"][0]["tool"] == "review_contact_sheet"
    assert merged_response["next"][0]["args"] == {"filename": merged, "frame_indices": [1, 2]}
    assert [t["reason"] for t in result["transfers"]] == ["source_cel", "missing_layer", "source_cel", "source_cel"]
    args = dict(source_filename=sources[1]["filename"], target_filename=merged, layer_names=[["plant", "flower"]],
                source_frame_indices=[1], target_start_frame=3)
    invoke("copy_layers_between_sprites", **args, create_missing_frames=False, error="Target timeline")
    args.pop("source_frame_indices")
    copied = invoke("copy_layers_between_sprites", **args, envelope=True)
    assert copied["next"][0]["args"] == {"filename": merged, "frame_indices": [3]}
    created = copied["data"]
    assert created["transfers"][0]["action"] == "created"
    args["source_filename"] = sources[0]["filename"]
    assert invoke("copy_layers_between_sprites", **args)["transfers"][0]["action"] == "skipped"
    cleared = invoke("copy_layers_between_sprites", **args, missing_layer="clear")
    assert cleared["transfers"][0]["action"] == "cleared"
    static = dict(filename=merged, frame_indices=[2, 3], output_directory=str(tmp_path / "out"))
    invoke("export_static_textures", **static, filename_pattern="same.png", error="Duplicate destination")
    output = invoke("export_static_textures", **static, filename_pattern="{stem}_{frame_index:02d}.png")
    assert [Path(path).name for path in output["files"]] == ["plants_02.png", "plants_03.png"]
    with Image.open(output["files"][0]) as frame:
        assert frame.getpixel((1, 1))[3] == 255
    with Image.open(output["files"][1]) as frame:
        assert frame.getbbox() is None
