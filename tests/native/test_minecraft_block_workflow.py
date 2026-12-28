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
        def request(tool, *, error=None, envelope=False, **args):
            if tool in ("draw_sprite_maps", "create_canvas", "review_frame", "get_sprite_info"):
                reply = call(*session, tool, args)
            else:
                reply = call(*session, "call_tool", {"name": tool, "arguments": args})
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


def test_model_active_canvas_and_framed_glass(invoke, tmp_path):
    filename = str(tmp_path / "window.aseprite")
    invoke("create_canvas", filename=filename, width=16, height=16,
           layer_groups=[{"name": "colors", "layers": ["base"]}, {"name": "guide", "layers": ["lines"]}])
    invoke("draw_sprite_maps", maps=[
        {"layer_name": ["colors", "base"], "frame_index": 1, "palette": {"x": "#48AACC80"},
         "rows": ["xxxxxxxx"] * 8, "x": 8},
    ])
    first = invoke("review_minecraft_model", envelope=True)
    assert all(key in first["summary"] for key in ("cube", "1.21.1", "auto_relative", "canvas", "checker"))
    assert first["data"]["slots"]["all"]["alpha"]["semi_transparent"] == 64
    for name, x in [("frame", 0), ("glass", 8)]:
        invoke("create_slice", name=name, x=x, y=0, width=8, height=8)
    invoke("draw_sprite_maps", maps=[
        {"layer_name": ["colors", "base"], "frame_index": 1, "slice_name": "frame",
         "palette": {"x": "#BB7744"}, "rows": ["xxxxxxxx"] * 8},
        {"layer_name": ["guide", "lines"], "frame_index": 1, "slice_name": "glass",
         "palette": {"x": "#00FF00"}, "rows": ["x"]},
    ])
    before = digest(filename)
    preview = tmp_path / "glass.png"
    result = invoke(
        "review_minecraft_model", preset="framed_glass", textures={"glass": {"group": "colors"}},
        backgrounds=["dark", "light", "checker", "transparent"], views=["south"],
        save_preview_to=str(preview), envelope=True,
    )
    report = result["data"]
    assert report["slots"]["frame"]["render_layer"] == "solid"
    assert report["slots"]["glass"]["alpha"]["semi_transparent"] == 64
    assert report["slots"]["glass"]["alpha"]["samples"][0] == [8, 0]
    assert report["diagnostics"] == [] and report["detected_render_layer"] == "translucent"
    assert preview.is_file() and all(Path(page["saved_preview_png"]).is_file() for page in report["previews"])
    assert [view for page in report["previews"] for view in page["views"]] == ["SE / above", "NW / below", "south"]
    request = result["next"][-1]["args"]
    assert request["arguments"]["dry_run"]
    args = dict(request["arguments"], block_id="demo:window", output_directory=str(tmp_path / "pack"))
    plan = invoke(request["name"], **args)
    assert not plan["files"] and not (tmp_path / "pack").exists()
    args["dry_run"] = False
    saved = invoke("export_minecraft_model", **args)
    assert saved["geometry"] == report["geometry"] and digest(filename) == before
    assert json.loads(Path(saved["blockstate_file"]).read_text()) == {"variants": {"": {"model": "demo:block/window"}}}
    with Image.open(saved["textures"]["glass"]["texture_file"]) as image:
        assert image.getpixel((0, 0)) == (72, 170, 204, 128)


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


def test_static_model_json_hybrid_review_and_safe_texture_update(invoke, tmp_path):
    pack = tmp_path / "pack"
    tex_dir = pack / "assets/demo/textures/block"
    tex_dir.mkdir(parents=True)
    body_png = tex_dir / "pot_body.png"
    rim_png = tex_dir / "pot_rim.png"
    Image.new("RGBA", (32, 16), (160, 90, 60, 255)).save(body_png)
    Image.new("RGBA", (16, 16), (200, 180, 120, 255)).save(rim_png)

    model_file = pack / "assets/demo/models/block/pot.json"
    model_file.parent.mkdir(parents=True)
    model_file.write_text(json.dumps({
        "textures": {
            "body": "demo:block/pot_body",
            "rim": "demo:block/pot_rim",
            "particle": "#body",
        },
        "elements": [
            {
                "from": [2, 0, 2], "to": [14, 12, 14],
                "faces": {
                    "north": {"texture": "#body", "uv": [0, 0, 8, 12]},
                    "south": {"texture": "#body", "uv": [8, 0, 16, 12]},
                },
            },
            {
                "from": [4, 12, 4], "to": [12, 15, 12],
                "faces": {"up": {"texture": "#rim", "uv": [0, 0, 8, 8]}},
            },
        ],
    }, indent=2), encoding="utf-8")
    model_before = digest(model_file)
    body_before = digest(body_png)

    # Edit only the 'rim' slot in a native .aseprite file; 'body' falls back automatically to pack PNG.
    rim_project = str(tmp_path / "rim_edit.aseprite")
    invoke("create_canvas", filename=rim_project, width=16, height=16, initial_layers=["base"])
    invoke("create_slice", filename=rim_project, name="rim", x=0, y=0, width=16, height=16)
    invoke("draw_sprite_maps", filename=rim_project, maps=[{
        "layer_name": "base", "frame_index": 1, "slice_name": "rim",
        "palette": {"r": "#33CCFF"}, "rows": ["rrrrrrrr"] * 8,
    }])

    reviewed = invoke(
        "review_minecraft_model",
        filename=rim_project,
        model_path=str(model_file),
        uv_overlay=True,
        envelope=True,
    )
    report = reviewed["data"]
    assert report["slots"]["rim"]["source"] == "native"
    assert report["slots"]["body"]["source"] == "pack"
    assert report["uv_mappings"]["body"]["width"] == 32 and report["uv_mappings"]["body"]["height"] == 16
    assert [p["kind"] for p in report["previews"]] == ["views", "uv_overlay"]

    # Next step routes strictly to export_static_textures (never export_minecraft_model) for edited native slots.
    export_step = next(step for step in reviewed["next"] if step["args"].get("name") == "export_static_textures")
    assert all(step["args"].get("name") != "export_minecraft_model" for step in reviewed["next"])
    export_args = dict(export_step["args"]["arguments"])
    assert export_args["slice_names"] == ["rim"]
    assert export_args["filenames"] == ["pot_rim.png"]
    assert export_args["dry_run"] is True

    dry = invoke("export_static_textures", **export_args)
    assert not dry["files"] and dry["changes"][0]["status"] == "modified"
    export_args["dry_run"] = False
    written = invoke("export_static_textures", **export_args)
    assert written["files"] == [str(rim_png)]
    assert digest(model_file) == model_before
    assert digest(body_png) == body_before
    with Image.open(rim_png) as updated:
        assert updated.convert("RGBA").getpixel((0, 0)) == (51, 204, 255, 255)


def test_create_minecraft_model_end_to_end_with_uv_guide_and_existing_json(invoke, tmp_path):
    pack = tmp_path / "pack"
    tex_dir = pack / "assets/demo/textures/block"
    tex_dir.mkdir(parents=True)
    body_png = tex_dir / "lantern_body.png"
    cap_png = tex_dir / "lantern_cap.png"
    Image.new("RGBA", (32, 16), (120, 80, 50, 255)).save(body_png)
    Image.new("RGBA", (16, 16), (60, 70, 80, 255)).save(cap_png)
    model_file = pack / "assets/demo/models/block/lantern.json"
    model_file.parent.mkdir(parents=True)
    model_file.write_text(json.dumps({
        "textures": {"body": "demo:block/lantern_body", "cap": "demo:block/lantern_cap", "rim": "demo:block/lantern_cap"},
        "elements": [
            {"from": [4, 0, 4], "to": [12, 10, 12],
             "faces": {"north": {"texture": "#body", "uv": [0, 0, 8, 10]}, "south": {"texture": "#body", "uv": [8, 0, 16, 10]}}},
            {"from": [5, 10, 5], "to": [11, 13, 11],
             "faces": {"up": {"texture": "#cap", "uv": [0, 0, 6, 6]},
                       "north": {"texture": "#rim", "uv": [0, 0, 6, 3]}}},
        ],
    }, indent=2), encoding="utf-8")
    model_before = digest(model_file)

    # Pure pack review suggests create_minecraft_model with model_path prefilled.
    pack_review = invoke("review_minecraft_model", model_path=str(model_file), envelope=True)
    init_step = next(step for step in pack_review["next"] if step["args"].get("name") == "create_minecraft_model")
    assert init_step["missing_args"] == ["filename"]
    project = str(tmp_path / "lantern.aseprite")
    init_args = dict(init_step["args"]["arguments"], filename=project)

    created_env = invoke("create_minecraft_model", **init_args, envelope=True)
    created = created_env["data"]
    assert created["width"] == 48 and created["height"] == 16
    assert created["slots"]["body"] == {"x": 0, "y": 0, "width": 32, "height": 16}
    assert created["slots"]["cap"] == {"x": 32, "y": 0, "width": 16, "height": 16}
    assert set(created["imported_slots"]) == {"body", "cap"}
    assert created["slot_aliases"] == {"rim": "cap"}
    assert created["uv_mappings"]["cap"]["has_overlapping_uv"]
    assert any(item["code"] == "non_square_texels" and item["slot"] == "body" for item in created["diagnostics"])
    assert created["uv_guide_layer"] == "uv_guide"
    assert created["first_image_layer"] == ["body", "base"]

    info = invoke("get_sprite_info", filename=project)
    guide_layer = next(layer for layer in info["layers"] if layer["path"] == ["uv_guide"])
    assert guide_layer["visible"] is False

    # Paint a marker pixel in cap slice and verify hidden uv_guide does not pollute 3D review or export.
    invoke("draw_sprite_maps", filename=project, maps=[{
        "layer_name": ["cap", "accents"], "frame_index": 1, "slice_name": "cap",
        "palette": {"g": "#FFEE22"}, "rows": ["gg", "gg"],
    }])
    reviewed = invoke("review_minecraft_model", uv_overlay=True, envelope=True)
    assert reviewed["data"]["spec_source"] == "embedded"
    assert reviewed["data"]["source_kind"] == "native"
    assert reviewed["data"]["filename"] == project
    replay = reviewed["next"][0]["args"]
    invoke("create_canvas", filename=str(tmp_path / "other.aseprite"), width=4, height=4)
    repeated = invoke(replay["name"], **replay["arguments"])
    assert repeated["filename"] == project
    assert repeated["slots"] == reviewed["data"]["slots"]
    assert reviewed["data"]["slot_aliases"] == created["slot_aliases"]
    assert reviewed["data"]["diagnostics"] == created["diagnostics"]
    assert reviewed["data"]["slots"]["cap"]["alpha"]["opaque"] == 256
    assert reviewed["data"]["slots"]["body"]["alpha"]["opaque"] == 512

    export_step = next(step for step in reviewed["next"] if step["args"].get("name") == "export_static_textures")
    export_args = dict(export_step["args"]["arguments"], dry_run=False)
    assert export_args["slice_names"] == ["body", "cap"]
    assert export_args["filenames"] == [body_png.name, cap_png.name]
    exported = invoke("export_static_textures", **export_args)
    assert exported["files"] == [str(cap_png)]
    assert digest(model_file) == model_before
    with Image.open(cap_png) as updated:
        assert updated.convert("RGBA").getpixel((0, 0)) == (255, 238, 34, 255)
        assert updated.convert("RGBA").getpixel((15, 15)) == (60, 70, 80, 255)


def test_custom_beam_keeps_face_crops_from_project_through_published_json(invoke, tmp_path):
    project = str(tmp_path / "beam.aseprite")
    created = invoke(
        "create_minecraft_model", filename=project, minecraft_version="1.21.11", uv_mode="auto_size",
        elements=[{
            "from": [2, 4, 6], "to": [14, 8, 9], "texture": "grain",
            "faces": {"east": {"texture": "end"}, "west": {"texture": "end"},
                      "north": {"rotation": 270}, "down": None},
        }], envelope=True,
    )
    end_faces = created["data"]["uv_mappings"]["end"]["faces"]
    assert {face["direction"] for face in end_faces} == {"east", "west"}
    assert all(face["pixel_rect"] == {"x": 0, "y": 0, "width": 3, "height": 4} for face in end_faces)
    invoke("draw_sprite_maps", filename=project, frame_index=1, maps=[
        {"slice_name": slot, "layer_name": [slot, "base"], "rows": ["x" * 16] * 16, "palette": {"x": color}}
        for slot, color in [("grain", "#925F3E"), ("end", "#BC8953")]
    ])
    review = created["next"][1]["args"]
    reviewed = invoke(review["name"], **review["arguments"], envelope=True)
    assert reviewed["data"]["diagnostics"] == []
    publish = reviewed["next"][-1]["args"]
    args = dict(
        publish["arguments"],
        block_id="demo:beam",
        output_directory=str(tmp_path / "pack"),
        uv_detail="full",
        dry_run=False,
    )
    saved = invoke(publish["name"], **args)
    assert saved["minecraft_version"] == "1.21.11"
    assert saved["spec_source"] == "embedded"
    assert saved["uv_mappings"] == created["data"]["uv_mappings"]
    faces = json.loads(Path(saved["model_file"]).read_text())["elements"][0]["faces"]
    assert "down" not in faces
    assert faces["north"] == {"texture": "#grain", "uv": [0, 0, 4, 12], "rotation": 270}
    assert faces["east"] == {"texture": "#end", "uv": [0, 0, 3, 4]}


def test_model_multi_slot_slices_pure_groups_export_and_sorted_slices(invoke, tmp_path):
    # 1) Single-slot default slice matching ("all") and alphabetical list_slices ordering.
    single = str(tmp_path / "single.aseprite")
    invoke("create_canvas", filename=single, width=16, height=16, initial_layers=["paint"])
    invoke("draw_sprite_maps", filename=single, frame_index=1, palette={"a": "#44AA66"}, maps=[
        {"layer_name": "paint", "rows": ["a" * 16] * 16},
    ])
    for name in ("zebra", "all", "alpha"):
        invoke("create_slice", filename=single, name=name, x=0, y=0, width=16, height=16)
    listed = invoke("list_slices", filename=single)
    assert [item["name"] for item in listed] == ["all", "alpha", "zebra"]
    single_review = invoke("review_minecraft_model", filename=single, preset="cube")
    assert single_review["slots"]["all"]["slice_name"] == "all"
    assert single_review["slots"]["all"]["alpha"]["opaque"] == 256

    # 2) Pure top-level layer groups with NO slices: verify pixel isolation in 3D preview and multi-slot export.
    grouped = str(tmp_path / "groups_only.aseprite")
    invoke("create_canvas", filename=grouped, width=16, height=16, layer_groups=[
        {"name": "mat_a", "layers": ["base"]},
        {"name": "alt_group_b", "layers": ["base"]},
    ])
    invoke("draw_sprite_maps", filename=grouped, frame_index=1, maps=[
        {"layer_name": ["mat_a", "base"], "palette": {"r": "#FF0000"}, "rows": ["r" * 16] * 16},
        {"layer_name": ["alt_group_b", "base"], "palette": {"b": "#0000FF"}, "rows": ["b" * 16] * 16},
    ])
    boxes = [
        {"from": [0, 0, 0], "to": [8, 16, 16], "texture": "mat_a"},
        {"from": [8, 0, 0], "to": [16, 16, 16], "texture": "mat_b"},
    ]
    group_bindings = {"mat_a": {"group": "mat_a"}, "mat_b": {"group": "alt_group_b"}}
    group_review = invoke(
        "review_minecraft_model",
        filename=grouped,
        elements=boxes,
        textures=group_bindings,
        views=["south"],
        include_default_corners=False,
        bare=True,
        panel_size=128,
        backgrounds=["transparent"],
    )
    assert group_review["slots"]["mat_a"]["slice_name"] is None
    assert group_review["slots"]["mat_b"]["group"] == "alt_group_b"
    with Image.open(group_review["previews"][0]["preview_png"]) as rendered:
        # Left half is mat_a (red * 0.8 = 204,0,0), right half is mat_b (blue * 0.8 = 0,0,204).
        left_colors = {px[:3] for _, px in rendered.crop((0, 0, 64, 128)).getcolors() if px[3] > 0}
        right_colors = {px[:3] for _, px in rendered.crop((64, 0, 128, 128)).getcolors() if px[3] > 0}
        assert left_colors == {(204, 0, 0)}
        assert right_colors == {(0, 0, 204)}

    # 3) Multi-slice explicit textures + export_minecraft_model producing per-slot PNGs and #slot JSON bindings.
    sliced = str(tmp_path / "atlas_slices.aseprite")
    invoke("create_canvas", filename=sliced, width=32, height=16, initial_layers=["paint"])
    invoke("create_slice", filename=sliced, name="wood_tile", x=0, y=0, width=16, height=16)
    invoke("create_slice", filename=sliced, name="brass_tile", x=16, y=0, width=16, height=16)
    invoke("draw_sprite_maps", filename=sliced, frame_index=1, maps=[
        {"layer_name": "paint", "slice_name": "wood_tile", "palette": {"w": "#8B5A2B"}, "rows": ["w" * 16] * 16},
        {"layer_name": "paint", "slice_name": "brass_tile", "palette": {"g": "#D4AF37"}, "rows": ["g" * 16] * 16},
    ])
    slice_bindings = {"mat_a": {"slice_name": "wood_tile"}, "mat_b": {"slice_name": "brass_tile"}}
    slice_review = invoke("review_minecraft_model", filename=sliced, elements=boxes, textures=slice_bindings)
    assert slice_review["diagnostics"] == []
    pack_root = tmp_path / "exported_pack"
    exported = invoke(
        "export_minecraft_model",
        filename=sliced,
        block_id="demo:bench",
        output_directory=str(pack_root),
        elements=boxes,
        textures=slice_bindings,
        blockstate="facing",
    )
    model_doc = json.loads(Path(exported["model_file"]).read_text(encoding="utf-8"))
    assert model_doc["textures"]["mat_a"] == "demo:block/bench_mat_a"
    assert model_doc["textures"]["mat_b"] == "demo:block/bench_mat_b"
    assert model_doc["elements"][0]["faces"]["south"]["texture"] == "#mat_a"
    assert model_doc["elements"][1]["faces"]["south"]["texture"] == "#mat_b"
    with Image.open(exported["textures"]["mat_a"]["texture_file"]) as wood_img:
        assert wood_img.convert("RGBA").getpixel((0, 0)) == (139, 90, 43, 255)
    with Image.open(exported["textures"]["mat_b"]["texture_file"]) as brass_img:
        assert brass_img.convert("RGBA").getpixel((0, 0)) == (212, 175, 55, 255)


def test_geometry_override_keeps_project_settings_through_review_export_and_update(invoke, tmp_path):
    project = str(tmp_path / "tile.aseprite")
    invoke(
        "create_minecraft_model", filename=project, preset="stairs",
        uv_mode="stretch", minecraft_version="1.21.11", front_facing="east",
    )
    reviewed = invoke("review_minecraft_model", preset="slab", envelope=True)
    report = reviewed["data"]
    assert report["spec_source"] == "explicit"
    assert "model_args" not in report
    exported = invoke(
        "export_minecraft_model", filename=project, preset="slab", block_id="demo:tile",
        output_directory=str(tmp_path / "output"), dry_run=True,
    )
    updated = invoke("update_minecraft_model", filename=project, preset="slab")
    for receipt in (report, exported, updated):
        assert receipt["preset"] == "slab"
        assert receipt["minecraft_version"] == "1.21.11"
        assert receipt["front_facing"] == "east"
        assert receipt["uv_mode"] == "stretch"
    assert report["uv_mappings"] == exported["uv_mappings"]

    north = invoke("review_minecraft_model", preset="pane", front_facing="north", envelope=True)
    invoke("create_canvas", filename=str(tmp_path / "other.aseprite"), width=4, height=4)
    repeat, publish = north["next"]
    replayed = invoke(repeat["args"]["name"], **repeat["args"]["arguments"])
    previewed = invoke(
        publish["args"]["name"], **publish["args"]["arguments"],
        block_id="demo:pane", output_directory=str(tmp_path / "output"),
    )
    for receipt in (replayed, previewed):
        assert receipt["filename"] == project
        assert receipt["front_facing"] == "north"
        assert receipt["uv_mappings"] == north["data"]["uv_mappings"]


def test_partial_png_binding_keeps_active_model_for_other_slots_and_replay(invoke, tmp_path):
    project = str(tmp_path / "window.aseprite")
    invoke("create_minecraft_model", filename=project, preset="framed_glass", front_facing="west")
    glass = tmp_path / "glass.png"
    Image.new("RGBA", (16, 16), (60, 120, 160, 128)).save(glass)
    textures = {"glass": {"png_path": str(glass)}}

    reviewed = invoke("review_minecraft_model", textures=textures, envelope=True)
    report = reviewed["data"]
    assert report["spec_source"] == "embedded"
    assert report["filename"] == project
    assert report["slots"]["frame"]["source"] == "native"
    assert report["slots"]["glass"]["source"] == "png"
    repeat, publish = reviewed["next"]
    assert repeat["args"]["arguments"]["filename"] == project
    assert publish["args"]["arguments"]["textures"] == textures

    explicit = invoke("review_minecraft_model", preset="framed_glass", textures=textures)
    assert explicit["spec_source"] == "explicit"
    assert explicit["front_facing"] == "west"
    assert explicit["slots"] == report["slots"]


def test_embedded_model_spec_non_destructive_update_and_front_facing_workflow(invoke, tmp_path):
    project = str(tmp_path / "cabinet.aseprite")
    initial_elements = [
        {"from": [1, 0, 2], "to": [15, 14, 14], "texture": "walnut"},
        {"from": [2, 2, 14], "to": [14, 12, 15], "texture": "linen"},
    ]
    created_env = invoke(
        "create_minecraft_model",
        filename=project,
        elements=initial_elements,
        uv_mode="auto_size",
        minecraft_version="1.21.11",
        front_facing="south",
        texture_size=32,
        envelope=True,
    )
    created = created_env["data"]
    assert created["front_facing"] == "south"
    assert (created["width"], created["height"]) == (64, 32)
    # Next step for an embedded-spec project omits the bulky elements array.
    next_review = created_env["next"][1]["args"]["arguments"]
    assert next_review == {"filename": project, "uv_overlay": True}

    # Paint distinct markers in both initial slots.
    invoke("draw_sprite_maps", filename=project, frame_index=1, maps=[
        {"slice_name": "walnut", "layer_name": ["walnut", "base"], "palette": {"w": "#5A3820", "m": "#EECC33"},
         "rows": ["mm" + "w" * 30] + ["w" * 32] * 31},
        {"slice_name": "linen", "layer_name": ["linen", "base"], "palette": {"l": "#DDD6C8"},
         "rows": ["l" * 32] * 32},
    ])

    # Review directly from filename without repeating elements, uv_mode, minecraft_version, or front_facing.
    reviewed_env = invoke(
        "review_minecraft_model",
        filename=project,
        views=["front", "front_right_3q"],
        custom_views=[{"azimuth": 16, "elevation": 12, "label": "shelf"}],
        include_default_corners=False,
        envelope=True,
    )
    reviewed = reviewed_env["data"]
    assert reviewed["spec_source"] == "embedded"
    assert reviewed["front_facing"] == "south"
    assert reviewed["minecraft_version"] == "1.21.11"
    assert reviewed["uv_mode"] == "auto_size"
    assert "faces" not in reviewed["uv_mappings"]["walnut"]
    assert reviewed["previews"][0]["views"] == ["Front (S)", "Front-Right 3/4 (S)", "shelf"]
    replay_args = reviewed_env["next"][0]["args"]["arguments"]
    assert "elements" not in replay_args
    assert replay_args["custom_views"] == [{"azimuth": 16.0, "elevation": 12.0, "label": "shelf"}]

    # Non-destructive update: revise walnut geometry, add a new brass slot, leave linen unused (preserved by default).
    revised_elements = [
        {"from": [1, 0, 2], "to": [15, 16, 14], "texture": "walnut"},
        {"from": [3, 14, 14], "to": [13, 15, 15], "texture": "brass"},
    ]
    updated = invoke(
        "update_minecraft_model",
        filename=project,
        elements=revised_elements,
        texture_size=16,
    )
    assert updated["preserved_slots"] == ["walnut"]
    assert updated["added_slots"] == ["brass"]
    assert updated["unused_slots"] == ["linen"]
    assert updated["removed_slots"] == []
    assert updated["front_facing"] == "south"
    assert (updated["width"], updated["height"]) == (80, 32)
    assert updated["slots"]["walnut"] == {"x": 0, "y": 0, "width": 32, "height": 32}
    assert updated["slots"]["brass"] == {"x": 64, "y": 0, "width": 16, "height": 16}
    assert any(item["code"] == "unused_slots_preserved" for item in updated["diagnostics"])

    # Verify hidden uv_guide stayed hidden and walnut's painted marker pixels survived untouched.
    info = invoke("get_sprite_info", filename=project)
    guide = next(layer for layer in info["layers"] if layer["path"] == ["uv_guide"])
    assert guide["visible"] is False

    # Paint the new brass slot and clean up unused linen slice explicitly.
    invoke("draw_sprite_maps", filename=project, frame_index=1, maps=[
        {"slice_name": "brass", "layer_name": ["brass", "base"], "palette": {"b": "#D4AF37"},
         "rows": ["b" * 16] * 16},
    ])
    cleaned = invoke("update_minecraft_model", filename=project, remove_unused_slots=True)
    assert cleaned["removed_slots"] == ["linen"]
    assert {item["name"] for item in invoke("list_slices", filename=project)} == {"walnut", "brass"}

    # Export without repeating geometry or front_facing: inherits updated embedded spec and front_facing="south".
    pack_root = tmp_path / "exported_cabinet"
    exported = invoke(
        "export_minecraft_model",
        filename=project,
        block_id="demo:cabinet",
        output_directory=str(pack_root),
        blockstate="facing",
        dry_run=False,
    )
    assert exported["spec_source"] == "embedded"
    assert exported["front_facing"] == "south"
    assert any("front faces south" in hint for hint in exported["rendering_hints"])
    state_doc = json.loads(Path(exported["blockstate_file"]).read_text(encoding="utf-8"))
    assert state_doc["variants"] == {
        "facing=north": {"model": "demo:block/cabinet", "y": 180},
        "facing=east": {"model": "demo:block/cabinet", "y": 270},
        "facing=south": {"model": "demo:block/cabinet"},
        "facing=west": {"model": "demo:block/cabinet", "y": 90},
    }
    model_doc = json.loads(Path(exported["model_file"]).read_text(encoding="utf-8"))
    assert model_doc["elements"][0]["to"] == [15.0, 16.0, 14.0]
    with Image.open(exported["textures"]["walnut"]["texture_file"]) as walnut_img:
        assert walnut_img.convert("RGBA").getpixel((0, 0)) == (238, 204, 51, 255)
        assert walnut_img.convert("RGBA").getpixel((2, 0)) == (90, 56, 32, 255)
    with Image.open(exported["textures"]["brass"]["texture_file"]) as brass_img:
        assert brass_img.convert("RGBA").getpixel((0, 0)) == (212, 175, 55, 255)
