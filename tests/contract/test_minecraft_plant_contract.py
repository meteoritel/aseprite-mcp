"""MCP stdio contract tests for review_minecraft_plant and export_minecraft_plant without Aseprite."""

from __future__ import annotations

from base64 import b64decode
from io import BytesIO
from pathlib import Path

from PIL import Image
from jsonschema import validate
import pytest

from support import call, connected_server

pytestmark = pytest.mark.contract


@pytest.fixture(scope="module")
def plant_session():
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-contract"}) as (send, receive):
        yield send, receive


def _search(session, query: str, **options):
    reply = call(*session, "search_tools", {"query": query, **options})
    assert not reply["isError"], reply
    return reply["structuredContent"]


def test_discovery_contracts_distinctions_and_exclusive_frame_selectors(plant_session, tmp_path):
    for query, expected in [
        ("预览植物", "review_minecraft_plant"),
        ("审阅作物", "review_minecraft_plant"),
        ("仅更新贴图", "export_static_textures"),
        ("更新单个槽位", "export_static_textures"),
        ("更新贴图", "export_static_textures"),
        ("审阅植株", "review_minecraft_plant"),
        ("merge projects as frames", "merge_sprites_as_frames"),
        ("merge sprites", "merge_sprites_as_frames"),
        ("copy frames between sprites", "copy_layers_between_sprites"),
        ("纯贴图", "export_static_textures"),
        ("创建方块", "create_minecraft_block"),
        ("方块墙", "review_minecraft_block"),
        ("导出方块", "export_minecraft_block"),
        ("作物预览", "review_minecraft_plant"),
        ("review minecraft plant", "review_minecraft_plant"),
        ("导出植株", "export_minecraft_plant"),
        ("生长阶段导出", "export_minecraft_plant"),
        ("export crop growth stages", "export_minecraft_plant"),
    ]:
        page = _search(plant_session, query)["data"]
        assert page["tools"][0]["name"] == expected, (query, page)

    for query in ("minecraft", "minecraft block", "minecraft 方块", "export minecraft", "方块贴图",
                  "3D预览", "立体预览", "3d preview"):
        page = _search(plant_session, query)["data"]
        assert page["match_kind"] == "ambiguous", (query, page)
        tools = {item["name"] for item in page["tools"]}
        if "预览" in query or "preview" in query:
            assert {"review_minecraft_block", "review_minecraft_plant"} <= tools
        else:
            assert "export_minecraft_block" in tools

    family = _search(plant_session, "minecraft 作物")["data"]
    assert family["match_kind"] == "ambiguous"
    names = {item["name"] for item in family["tools"]}
    assert {"review_minecraft_plant", "export_minecraft_plant"} <= names

    review_def, = _search(plant_session, "review_minecraft_plant", detail="full", limit=1)["data"]["tools"]
    export_def, = _search(plant_session, "export_minecraft_plant", detail="full", limit=1)["data"]["tools"]
    texture_def, = _search(plant_session, "export_minecraft_texture", detail="brief", limit=1)["data"]["tools"]

    assert review_def["invocation"] == "call_tool" and review_def["effect"] == "read"
    assert export_def["invocation"] == "call_tool" and export_def["effect"] == "write_artifact"
    assert review_def["exclusive_constraints"] == [["frame_index", "tag_name"]]
    assert export_def["exclusive_constraints"] == [["frame_index", "tag_name"]]
    assert "png_encoding" in export_def["inputSchema"]["properties"]
    assert set(export_def["inputSchema"]["required"]) == {"model_template", "block_id", "output_directory"}
    assert "growth stages" in export_def["distinction"] and "looping" in texture_def["distinction"]

    # Exclusive frame selectors fail before project lookup on both tools.
    missing = str(tmp_path / "missing.aseprite")
    for tool_name, base_args in [
        ("review_minecraft_plant", {"filename": missing}),
        ("export_minecraft_plant", {
            "filename": missing,
            "model_template": "crop",
            "block_id": "example:tomato",
            "output_directory": str(tmp_path / "out"),
        }),
    ]:
        conflict = call(*plant_session, "call_tool", {
            "name": tool_name,
            "arguments": base_args | {"frame_index": 1, "tag_name": "growth"},
        })
        assert conflict["isError"] and "Select either frame_index or tag_name" in conflict["content"][0]["text"]

        bad_ver = call(*plant_session, "call_tool", {
            "name": tool_name,
            "arguments": base_args | {"minecraft_version": "1.19.4"},
        })
        assert bad_ver["isError"] and "1.21.1" in bad_ver["content"][0]["text"]


def test_external_png_review_single_model_cluster_save_and_diagnostics(plant_session, tmp_path):
    review_def, = _search(plant_session, "review_minecraft_plant", detail="full", limit=1)["data"]["tools"]

    png_path = tmp_path / "herb.png"
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for y in range(4, 14):  # leaves 2 transparent rows at bottom (y=14, 15)
        img.putpixel((7, y), (40, 150, 50, 255))
        img.putpixel((8, y), (30, 120, 40, 255))
    img.putpixel((6, 5), (220, 80, 80, 120))  # semi-transparent pixel
    img.save(png_path)

    # Default review renders both cross & crop with 4 views; diagnostics report bottom_gap and semi-transparent coords.
    reply = call(*plant_session, "call_tool", {
        "name": "review_minecraft_plant",
        "arguments": {"filename": str(png_path)},
    })
    assert not reply["isError"], reply
    validate(reply["structuredContent"], review_def["outputSchema"])
    data = reply["structuredContent"]["data"]
    assert data["minecraft_version"] == "1.21.1"
    assert data["model_templates"] == ["cross", "crop"]
    assert data["views"] == ["isometric", "front", "side", "top"]
    assert data["source_kind"] == "png"
    assert data["preview_lifetime"] == "session"

    stage, = data["stages"]
    assert stage["frame_index"] == 1 and stage["stage_index"] == 0 and stage["age_range"] is None
    assert stage["visible_bounds"] == {"x": 6, "y": 4, "width": 3, "height": 10}
    assert stage["bottom_gap"] == 2
    assert stage["semi_transparent_pixels"] == 1
    assert stage["semi_transparent_samples"] == [[6, 5]]

    diag_codes = {item["code"]: item["level"] for item in data["diagnostics"]}
    assert diag_codes == {"bottom_gap": "info", "semi_transparent_pixels": "warning"}

    images = [b64decode(block["data"]) for block in reply["content"] if block["type"] == "image"]
    assert len(images) == len(data["previews"]) == 1
    assert data["previews"][0]["kind"] == "overview"
    assert data["previews"][0]["saved_preview_png"] is None
    with Image.open(BytesIO(images[0])) as decoded:
        assert decoded.size == (data["previews"][0]["width"], data["previews"][0]["height"])

    # Next steps include review_frame for semi-transparent inspection and create_canvas for external PNG.
    next_tools = [step["tool"] for step in reply["structuredContent"]["next"]]
    assert "review_frame" in next_tools and "create_canvas" in next_tools

    # Explicit single model + cluster + save_preview_to persists distinct overview and cluster PNGs.
    save_target = tmp_path / "saved" / "herb_review.png"
    single = call(*plant_session, "call_tool", {
        "name": "review_minecraft_plant",
        "arguments": {
            "filename": str(png_path),
            "minecraft_version": "1.20.1",
            "model_templates": ["crop"],
            "ground": "dirt",
            "cluster": True,
            "save_preview_to": str(save_target),
        },
    })
    assert not single["isError"], single
    validate(single["structuredContent"], review_def["outputSchema"])
    single_data = single["structuredContent"]["data"]
    assert single_data["minecraft_version"] == "1.20.1"
    assert single_data["resource_pack_format"] == 15
    assert single_data["model_templates"] == ["crop"]
    assert [item["kind"] for item in single_data["previews"]] == ["overview", "cluster"]
    saved_paths = [Path(item["saved_preview_png"]) for item in single_data["previews"]]
    assert saved_paths == [save_target, save_target.with_name("herb_review-cluster.png")]
    assert all(path.is_file() for path in saved_paths)
    # Single-model overview sheet is shorter vertically than the 2-model default sheet.
    assert single_data["previews"][0]["height"] < data["previews"][0]["height"]

    # Reject non-square PNG, invalid PNG selectors, cluster_frame_index without cluster, and PNG export.
    rect_png = tmp_path / "rect.png"
    Image.new("RGBA", (16, 32), (10, 200, 10, 255)).save(rect_png)
    for tool_name, arguments, diagnostic in [
        ("review_minecraft_plant", {"filename": str(rect_png)}, "square"),
        ("review_minecraft_plant", {"filename": str(png_path), "frame_index": 2}, "frame_index=1"),
        ("review_minecraft_plant", {"filename": str(png_path), "tag_name": "grow"}, "animation tags"),
        ("review_minecraft_plant", {"filename": str(png_path), "cluster_frame_index": 1}, "cluster=true"),
        ("review_minecraft_plant", {"filename": str(png_path), "model_templates": ["cross", "cross"]}, "duplicates"),
        ("export_minecraft_plant", {
            "filename": str(png_path),
            "model_template": "cross",
            "block_id": "example:herb",
            "output_directory": str(tmp_path / "mod"),
        }, ".aseprite"),
    ]:
        rejected = call(*plant_session, "call_tool", {"name": tool_name, "arguments": arguments})
        assert rejected["isError"] and diagnostic in rejected["content"][0]["text"], (arguments, rejected)


def test_square_png_wall_review_reports_projection_scale_and_no_native_delivery(plant_session, tmp_path):
    source = tmp_path / "panel.png"
    Image.new("RGBA", (32, 32), (100, 120, 140, 255)).save(source)
    reply = call(*plant_session, "call_tool", {
        "name": "review_minecraft_block",
        "arguments": {"filename": str(source), "views": ["south"], "wall_modes": ["array"], "shading": "flat"},
    })
    assert not reply["isError"], reply["content"][0]["text"]
    result = reply["structuredContent"]
    assert result["data"]["template"] == "cube_all"
    overview, face, wall = result["data"]["previews"]
    assert overview["scale"] == int(overview["scale"])
    assert face["scale"] == pytest.approx(284 / 32)
    # The projected vertical span comprises the tilted height and depth of the wall.
    projected_span = 3 * (3 ** 0.5 / 2) + 4 * (2 ** 0.5 / 4)
    assert wall["scale"] == pytest.approx(624 / (32 * projected_span))
    assert all("export" not in step["args"].get("name", "") for step in result["next"])


def test_glass_cube_routes_to_alpha_model(plant_session, tmp_path):
    source = tmp_path / "glass.png"
    Image.new("RGBA", (8, 8), (70, 110, 140, 80)).save(source)
    reply = call(*plant_session, "call_tool", {
        "name": "review_minecraft_block", "arguments": {"filename": str(source)},
    })
    first = reply["structuredContent"]["next"][0]["args"]
    assert first == {"name": "review_minecraft_model",
                     "arguments": {"filename": str(source), "minecraft_version": "1.21.1"}}


def test_block_selectors_and_review_effect(plant_session):
    block, = _search(plant_session, "review_minecraft_block", detail="full")["data"]["tools"]
    assert block["category"] == "minecraft" and "save_preview_to" in block["effect_note"]
    static, = _search(plant_session, "export_static_textures", detail="full")["data"]["tools"]
    for key, value in (("frame_index", 1), ("frame_indices", [1]), ("tag_name", "growth")):
        assert any(set(group) == {"block_template", key} for group in static["exclusive_constraints"])
        reply = call(*plant_session, "call_tool", {
            "name": "export_static_textures", "arguments": {
                "block_template": "cube_all", key: value, "output_directory": "output", "filename_pattern": "test.png",
            },
        })
        assert reply["isError"] and "block_template" in reply["content"][0]["text"]
