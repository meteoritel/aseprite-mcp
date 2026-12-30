"""Static Java block model JSON loader, UV mapping projection, rectangular atlases, and cache invalidation."""

import asyncio
from io import BytesIO
import json
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
from pydantic import TypeAdapter
import pytest

from aseprite_mcp.core.concurrency import path_locks, resource_locks
from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.minecraft import model_loader
from aseprite_mcp.core.minecraft.custom_block import ModelElementSpec, TextureSlotBinding
from aseprite_mcp.core.minecraft.model_loader import infer_resource_root, load_model_json_plan
from aseprite_mcp.core.minecraft.model_project import build_model_canvas_request, plan_model_project
from aseprite_mcp.core.minecraft.model_spec import EmbeddedModelSpec, ModelRequest, parse_embedded_model_spec
from aseprite_mcp.core.state import set_active_file
from aseprite_mcp.tools.review import review_minecraft_model
from support import run

pytestmark = pytest.mark.unit


def _prepared(plan, *args, **kwargs):
    async def discover(locks):
        return plan(locks, *args, **kwargs)

    async def read():
        async with resource_locks.prepare(discover) as result:
            return result

    return run(read())


def _write_json(path: Path, body: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return path


def _write_png(path: Path, size: tuple[int, int], color: tuple[int, int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)
    return path


def test_model_loader_parent_inheritance_variable_chains_and_rectangular_uv_mappings(tmp_path):
    pack = tmp_path / "resources"
    parent_json = _write_json(pack / "assets/demo/models/block/pot_base.json", {
        "textures": {
            "side": "#body",
            "top": "demo:block/pot_top",
            "particle": "#body",
        },
        "display": {"gui": {"rotation": [30, 225, 0]}},
        "elements": [
            {
                "from": [2, 0, 2],
                "to": [14, 12, 14],
                "faces": {
                    "north": {"texture": "#side", "uv": [0, 0, 8, 12], "rotation": 90},
                    "south": {"texture": "#side", "uv": [16, 0, 8, 12]},
                    "up": {"texture": "#top", "tintindex": 0},
                },
            }
        ],
    })
    child_json = _write_json(pack / "assets/demo/models/block/wet_pot.json", {
        "parent": "demo:block/pot_base",
        "textures": {
            "body": "demo:block/wet_pot_atlas",
        },
    })
    body_png = _write_png(pack / "assets/demo/textures/block/wet_pot_atlas.png", (32, 16), (180, 96, 64, 255))
    top_png = _write_png(pack / "assets/demo/textures/block/pot_top.png", (16, 16), (90, 140, 200, 255))

    assert infer_resource_root(child_json) == pack.resolve()
    assert parent_json.is_file()

    set_active_file(str(tmp_path / "unrelated.aseprite"))
    preview_out = tmp_path / "pot_preview.png"
    reviewed = run(review_minecraft_model(
        model_path=str(child_json),
        uv_overlay=True,
        save_preview_to=str(preview_out),
    ))
    report = reviewed.data
    assert report.source_kind == "pack"
    assert report.model_path == str(child_json.resolve())
    assert report.parent_chain == ["demo:block/pot_base"]
    assert set(report.slots) == {"body", "top"}
    assert report.slot_aliases == {"side": "body"}
    assert report.texture_references["body"] == "demo:block/wet_pot_atlas"
    assert report.slots["body"].source == "pack"
    assert report.slots["body"].texture_file == str(body_png.resolve())
    assert report.slots["body"].region == Region(width=32, height=16)
    assert report.slots["top"].texture_file == str(top_png.resolve())

    # Rectangular 32x16 UV projection maps [0,0,8,12] -> (0,0,16,12) and mirrored [16,0,8,12] -> (16,0,16,12).
    body_uv = report.uv_mappings["body"]
    assert (body_uv.width, body_uv.height) == (32, 16)
    assert body_uv.has_overlapping_uv is False
    assert body_uv.has_mirrored_uv is True
    by_dir = {face.direction: face for face in body_uv.faces}
    assert by_dir["north"].pixel_rect == Region(x=0, y=0, width=16, height=12)
    assert by_dir["north"].rotation == 90 and not by_dir["north"].mirrored_x
    assert by_dir["south"].pixel_rect == Region(x=16, y=0, width=16, height=12)
    assert by_dir["south"].mirrored_x is True and by_dir["south"].mirrored_y is False

    # Omitted UV on 'up' falls back to implicit Java projection [2, 2, 14, 14] on 16x16.
    top_face, = report.uv_mappings["top"].faces
    assert top_face.auto_uv is True
    assert top_face.pixel_rect == Region(x=2, y=2, width=12, height=12)

    # Non-fatal unsupported static metadata surfaces as info diagnostics.
    diag_codes = {item.code for item in report.diagnostics}
    assert {"tintindex_ignored", "display_ignored"} <= diag_codes

    # UV overlay renders a separate page and persists with a -uv suffix.
    assert [page.kind for page in report.previews] == ["views", "uv_overlay"]
    assert preview_out.is_file()
    assert (tmp_path / "pot_preview-uv.png").is_file()
    with Image.open(BytesIO(reviewed.pngs[-1])) as uv_sheet:
        assert uv_sheet.width > 0 and uv_sheet.height > 0


def test_repeated_face_reference_is_resolved_once_per_model(tmp_path, monkeypatch):
    parsed = []
    parse = model_loader.parse_block_id

    def record(resource):
        parsed.append(resource)
        return parse(resource)

    monkeypatch.setattr(model_loader, "parse_block_id", record)
    faces = {"north": {"texture": "#panel"}, "east": {"texture": " #panel "}}
    for sprite in ("demo:block/wood", "demo:block/iron"):
        model = _write_json(tmp_path / "panel.json", {
            "textures": {"panel": "#surface", "surface": sprite},
            "elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": faces}],
        })
        plan = _prepared(load_model_json_plan, str(model), minecraft_version="1.21.1")
        assert plan.texture_references == {"surface": sprite}
        assert plan.slot_aliases == {"panel": "surface"}

    assert parsed == ["demo:block/wood", "demo:block/iron"]


@pytest.mark.parametrize("invalid", [[], {}, "  ", None])
def test_invalid_texture_reference_reports_the_face_before_lookup(tmp_path, invalid):
    model = _write_json(tmp_path / "bad.json", {
        "elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": {
            "north": {"texture": "demo:block/wood"}, "south": {"texture": invalid},
        }}],
    })
    with pytest.raises(ToolError) as exc:
        _prepared(load_model_json_plan, str(model), minecraft_version="1.21.1")
    assert str(exc.value) == "elements[0].faces.south.texture must be a non-empty string"


def test_shared_sprite_binding_preserves_each_face_render_pass_and_json_index(tmp_path):
    model_json = _write_json(tmp_path / "assets/demo/models/block/screen.json", {
        "textures": {
            "front": "demo:block/screen",
            "back": {"sprite": "demo:block/screen", "force_translucent": True},
        },
        "elements": [
            {"from": [0, 0, 0], "to": [8, 8, 8], "faces": {}},
            {"from": [2, 3, 8], "to": [14, 7, 8], "faces": {
                "north": {"texture": "#front", "rotation": 90},
                "south": {"texture": "#back"},
            }},
        ],
    })
    alias_binding = TextureSlotBinding(slice_name="screen")
    plan = _prepared(load_model_json_plan, str(model_json), minecraft_version="26.1", textures={"back": alias_binding})
    assert plan.slot_aliases == {"back": "front"}
    assert plan.bindings == {"front": alias_binding}
    assert plan.explicit_slots == {"front"}
    sheet, = plan.elements
    assert sheet.index == 1
    north, south = sheet.faces
    assert north.slot == south.slot == "front"
    assert north.uv == (2, 9, 14, 13)  # Implicit UVs in existing JSON follow Java projection.
    assert not plan.forces_translucency(north) and plan.forces_translucency(south)


def test_unbound_variable_rejects_conflicting_alias_bindings_before_pack_lookup(tmp_path):
    model_json = _write_json(tmp_path / "template.json", {
        "textures": {"top": "#wood"},
        "elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": {"up": {"texture": "#top"}}}],
    })
    with pytest.raises(ToolError, match="Conflicting bindings for shared sprite slot 'wood'"):
        _prepared(load_model_json_plan, str(model_json), minecraft_version="1.21.1", textures={
            "wood": TextureSlotBinding(slice_name="side"), "top": TextureSlotBinding(slice_name="end"),
        })


def test_model_waits_for_parent_and_pack_png_before_probing_missing_files(tmp_path):
    child = _write_json(tmp_path / "assets/demo/models/block/child.json", {"parent": "demo:block/base"})
    parent = child.with_name("base.json")
    texture = tmp_path / "assets/demo/textures/block/base.png"

    async def scenario():
        async with asyncio.timeout(5):
            async with resource_locks.acquire(path_locks(writes=[texture])):
                async with resource_locks.acquire(path_locks(writes=[parent])):
                    task = asyncio.create_task(review_minecraft_model(model_path=str(child)))
                    await asyncio.sleep(0)
                    assert not task.done()
                    _write_json(parent, {
                        "parent": "minecraft:block/cube_all", "textures": {"all": "demo:block/base"},
                    })
                await asyncio.sleep(0)
                assert not task.done()
                _write_png(texture, (16, 16), (120, 10, 10, 255))
            report = (await task).data
        assert report.parent_chain == ["demo:block/base", "minecraft:block/cube_all"]
        assert report.slots["all"].texture_file == str(texture.resolve())

    run(scenario())


def test_model_loader_builtin_vanilla_parent_and_cache_invalidation(tmp_path):
    pack = tmp_path / "mod_pack"
    model_json = _write_json(pack / "assets/example/models/block/crate.json", {
        "parent": "minecraft:block/cube_all",
        "textures": {"all": "example:block/crate"},
    })
    tex = _write_png(pack / "assets/example/textures/block/crate.png", (16, 16), (255, 0, 0, 255))

    first = run(review_minecraft_model(model_path=str(model_json))).data
    assert first.render_layer == "solid"
    assert any(item.code == "builtin_vanilla_parent" for item in first.diagnostics)

    # Rewrite texture with partial alpha and different file size to verify fingerprint cache invalidation.
    translucent = Image.new("RGBA", (16, 16), (0, 255, 0, 128))
    translucent.putpixel((0, 0), (10, 20, 30, 128))
    translucent.save(tex)
    second = run(review_minecraft_model(model_path=str(model_json))).data
    assert second.render_layer == "translucent"

    # Rewrite model JSON with an explicit UV to verify model JSON cache invalidation.
    _write_json(model_json, {
        "textures": {"all": "example:block/crate"},
        "elements": [{
            "from": [0, 0, 0], "to": [16, 16, 8],
            "faces": {"north": {"texture": "#all", "uv": [4, 4, 12, 12]}},
        }],
    })
    third = run(review_minecraft_model(model_path=str(model_json))).data
    assert third.geometry.faces == 1
    assert third.uv_mappings["all"].face_count == 1
    assert third.uv_mappings["all"].faces is None
    third_full = run(review_minecraft_model(model_path=str(model_json), uv_detail="full")).data
    assert third_full.uv_mappings["all"].faces[0].pixel_rect == Region(x=4, y=4, width=8, height=8)


def test_model_loader_rejects_cycles_non_static_parents_and_bad_rotations(tmp_path):
    pack = tmp_path / "bad_pack"

    # Cyclic parent chain
    a = _write_json(pack / "assets/demo/models/block/a.json", {"parent": "demo:block/b"})
    _write_json(pack / "assets/demo/models/block/b.json", {"parent": "demo:block/a"})
    with pytest.raises(ToolError, match="Cyclic parent"):
        _prepared(load_model_json_plan, str(a), minecraft_version="1.21.1")

    # Cyclic texture variable chain
    tex_cycle = _write_json(pack / "assets/demo/models/block/tex_cycle.json", {
        "textures": {"a": "#b", "b": "#a"},
        "elements": [{"from": [0, 0, 0], "to": [16, 16, 16], "faces": {"up": {"texture": "#a"}}}],
    })
    with pytest.raises(ToolError, match="Cyclic texture variable"):
        _prepared(load_model_json_plan, str(tex_cycle), minecraft_version="1.21.1")

    # Non-static parent
    item_model = _write_json(pack / "assets/demo/models/block/sword.json", {
        "parent": "minecraft:item/generated",
        "textures": {"layer0": "demo:item/sword"},
    })
    with pytest.raises(ToolError, match="non-static parent"):
        _prepared(load_model_json_plan, str(item_model), minecraft_version="1.21.1")

    # Multi-axis rotation rejected on 1.21.1, allowed on 1.21.11
    rotated = _write_json(pack / "assets/demo/models/block/tilted.json", {
        "textures": {"all": "demo:block/crate"},
        "elements": [{
            "from": [2, 2, 2], "to": [14, 14, 14],
            "rotation": {"origin": [8, 8, 8], "x": 15, "y": 30},
            "faces": {"up": {"texture": "#all"}},
        }],
    })
    with pytest.raises(ToolError, match="1.21.11"):
        _prepared(load_model_json_plan, str(rotated), minecraft_version="1.21.1")
    ok_plan = _prepared(load_model_json_plan, str(rotated), minecraft_version="1.21.11")
    assert ok_plan.elements[0].rotation is not None

    # Path traversal rejected
    with pytest.raises(ToolError, match="traversal"):
        _prepared(load_model_json_plan, "../escape.json", minecraft_version="1.21.1")


def test_plan_model_project_layout_imported_textures_and_guide_name_collision(tmp_path):
    pack = tmp_path / "pack"
    model_json = _write_json(pack / "assets/demo/models/block/clash.json", {
        "textures": {"uv_guide": "demo:block/atlas", "trim": "demo:block/missing_trim"},
        "elements": [{
            "from": [0, 0, 0], "to": [16, 16, 16],
            "faces": {
                "north": {"texture": "#uv_guide", "uv": [0, 0, 8, 16]},
                "up": {"texture": "#trim", "uv": [0, 0, 16, 16]},
            },
        }],
    })
    atlas = _write_png(pack / "assets/demo/textures/block/atlas.png", (32, 16), (20, 40, 80, 255))

    async def plan():
        async def prepare(locks):
            return ModelRequest(model_path=str(model_json)).resolve(locks)

        async with resource_locks.prepare(prepare) as resolved:
            return plan_model_project(resolved, texture_size=16, import_existing_textures=True, include_uv_guide=True)

    planned = run(plan())
    assert (planned.width, planned.height) == (48, 16)
    assert planned.slots["uv_guide"] == Region(x=0, y=0, width=32, height=16)
    assert planned.slots["trim"] == Region(x=32, y=0, width=16, height=16)
    assert planned.imported_slots == {"uv_guide": str(atlas.resolve())}
    assert planned.uv_guide_layer == "_uv_guide"

    staging = tmp_path / "staging"
    staging.mkdir()
    request = build_model_canvas_request(planned, staging, palette=["#112233"])
    assert request["overlay_layers"] == ["_uv_guide"]
    assert request["hidden_layers"] == [["_uv_guide"]]
    assert isinstance(request["model_spec"], str)
    assert len(request["stamps"]) == 2
    assert all(Path(stamp["image_path"]).is_file() for stamp in request["stamps"])


@pytest.mark.parametrize("overrides, source, version, facing, uv_mode", [
    ({}, "embedded", "1.21.11", "east", "stretch"),
    ({"preset": "slab"}, "explicit", "1.21.11", "east", "stretch"),
    ({"elements": [{"from": [0, 3, 0], "faces": {"up": None}}]}, "explicit", "1.21.11", "east", "stretch"),
    ({"preset": "pane", "front_facing": "north"}, "explicit", "1.21.11", "north", "stretch"),
    ({"elements": [{}], "uv_mode": "auto_relative"}, "explicit", "1.21.11", "east", "auto_relative"),
    ({"minecraft_version": "1.21.1"}, "embedded", "1.21.1", "east", "stretch"),
    ({"uv_mode": "auto_size", "front_facing": "north"}, "embedded", "1.21.11", "north", "auto_size"),
])
def test_model_overrides_round_trip_through_replay_and_project(overrides, source, version, facing, uv_mode):
    embedded = EmbeddedModelSpec(
        source_kind="preset", preset="stairs", minecraft_version="1.21.11", front_facing="east", uv_mode="stretch",
    )
    adapter = TypeAdapter(ModelRequest)
    request = adapter.validate_json(json.dumps(overrides), strict=True)
    resolved = _prepared(request.resolve, embedded)
    plan = resolved.plan
    assert plan.spec_source == source
    assert (plan.version.version, plan.front_facing, plan.uv_mode) == (version, facing, uv_mode)
    if request.has_shape:
        assert plan.preset == request.preset
        assert request.known_slots == tuple(plan.bindings)
    else:
        assert plan.preset == embedded.preset

    replay = adapter.validate_json(json.dumps(resolved.replay_arguments()), strict=True)
    assert _prepared(replay.resolve, embedded).plan == plan
    stored = resolved.for_project(texture_size=32, uv_guide_layer="guide")
    restored = parse_embedded_model_spec(stored.model_dump_json(by_alias=True, exclude_none=True))
    reopened = _prepared(ModelRequest().resolve, restored)
    assert reopened.for_project(texture_size=32, uv_guide_layer="guide") == stored
    assert reopened.plan.elements == plan.elements


def test_model_defaults_and_known_slots_follow_visible_faces():
    cube = _prepared(ModelRequest().resolve).plan
    assert (cube.preset, cube.version.version, cube.front_facing, cube.uv_mode) == (
        "cube", "1.21.1", "north", "auto_relative",
    )
    request = ModelRequest(elements=[ModelElementSpec.model_validate({
        "to": [8, 8, 0], "texture": "panel",
        "faces": {"north": {"texture": "front"}, "up": {"texture": "edge"}},
    })])
    assert request.known_slots == tuple(_prepared(request.resolve).plan.bindings) == ("front", "panel")
    with pytest.raises(ToolError, match="resource_roots requires model_path"):
        _prepared(ModelRequest(preset="slab", resource_roots=["pack"]).resolve)


def test_model_json_roots_belong_to_the_selected_geometry(tmp_path):
    model = _write_json(tmp_path / "crate.json", {
        "parent": "minecraft:block/cube_all", "textures": {"all": "demo:block/crate"},
    })
    original, replacement = tmp_path / "first", tmp_path / "second"
    for root in (original, replacement):
        _write_png(root / "assets/demo/textures/block/crate.png", (2, 2), (20, 40, 60, 255))
    embedded = EmbeddedModelSpec(
        source_kind="model_json", model_path=str(model), resource_roots=[str(original)],
        minecraft_version="1.21.11", front_facing="west",
    )
    for request, root in [
        (ModelRequest(), original),
        (ModelRequest(resource_roots=[str(replacement)]), replacement),
        (ModelRequest(model_path=str(model), uv_mode="stretch"), None),
        (ModelRequest(model_path=str(model), resource_roots=[str(replacement)]), replacement),
    ]:
        resolved = _prepared(request.resolve, embedded)
        plan = resolved.plan
        assert (plan.version.version, plan.front_facing, plan.uv_mode) == ("1.21.11", "west", "auto_relative")
        assert plan.pack_textures["all"] == (root / "assets/demo/textures/block/crate.png" if root else None)
        saved = resolved.for_project(texture_size=16, uv_guide_layer=None)
        assert saved.resource_roots == ([str(root)] if root else None)
        replay = ModelRequest(**resolved.replay_arguments())
        assert _prepared(replay.resolve, embedded).plan == plan

    preset = _prepared(ModelRequest(preset="pane").resolve, embedded)
    assert preset.plan.preset == "pane" and preset.resource_roots is None
    assert preset.plan.front_facing == "west"


def test_standalone_bindings_do_not_consult_an_unrelated_active_project(tmp_path):
    set_active_file(str(tmp_path / "unrelated.aseprite"))
    png = _write_png(tmp_path / "tile.png", (2, 2), (10, 20, 30, 255))
    textures = {"all": TextureSlotBinding(png_path=str(png))}
    for preset in (None, "slab"):
        result = run(review_minecraft_model(preset=preset, textures=textures))
        assert result.data.filename == str(png)
        assert result.data.source_kind == "png"


def test_json_with_native_binding_requires_a_project_even_when_pack_has_png(tmp_path):
    model = _write_json(tmp_path / "assets/demo/models/block/crate.json", {
        "parent": "minecraft:block/cube_all", "textures": {"all": "demo:block/crate"},
    })
    _write_png(tmp_path / "assets/demo/textures/block/crate.png", (2, 2), (20, 40, 60, 255))
    with pytest.raises(ToolError, match="no active project"):
        run(review_minecraft_model(model_path=str(model), textures={"all": TextureSlotBinding(group="paint")}))


def test_parse_embedded_model_spec_boundary_validation():
    valid = parse_embedded_model_spec(json.dumps({
        "schema_version": 1,
        "source_kind": "elements",
        "minecraft_version": "1.21.1",
        "uv_mode": "auto_size",
        "front_facing": "south",
        "elements": [{"from": [0, 0, 0], "to": [16, 8, 16], "texture": "wood"}],
        "texture_size": 64,
        "uv_guide_layer": "uv_guide",
    }))
    assert valid.front_facing == "south" and valid.texture_size == 64
    assert valid.elements is not None and valid.elements[0].start == (0, 0, 0)

    with pytest.raises(ToolError, match="schema_version"):
        parse_embedded_model_spec(json.dumps({"schema_version": 2}))
    with pytest.raises(ToolError, match="not valid JSON"):
        parse_embedded_model_spec("{broken")
