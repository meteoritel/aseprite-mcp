"""Stateless MCP stdio discovery, pagination, schema budget, and validation contracts."""

import json
from pathlib import Path
import re

from PIL import Image
from jsonschema import Draft202012Validator, validate
import pytest

from aseprite_mcp.tool_catalog import TOOL_CATALOG
from support import call, connected_server

pytestmark = pytest.mark.contract

CHINESE_INTENTS = {
    "导出第一帧": "export_frame",
    "添加分组": "add_group",
    "添加一帧": "add_frames",
    "设置单帧时长": "set_frame_durations",
    "画圆": "draw_ellipse_at",
    "绘制多边形": "draw_geometry",
    "局部修补字符网格": "draw_sprite_maps",
    "提取参考图色板": "extract_palette",
    "动画修复": "animation_sanitize",
    "导出 Minecraft GUI sprites": "export_minecraft_gui_sprites",
    "质量检查": "inspect_pixel_quality",
    "检查平铺接缝": "inspect_pixel_quality",
    "读取合成像素": "get_composite_pixel",
    "查看图层树": "get_sprite_info",
    "对比帧": "compare_frames",
    "快照差异": "review_frame",
    "参考图颜色统计": "get_color_stats",
    "多帧对比": "review_contact_sheet",
    "轮廓加边": "outline_native",
    "亮度": "adjust_brightness_contrast",
    "变暗": "adjust_brightness_contrast",
    "跨文件 复制图层": "copy_layers_between_sprites",
    "拼图": "review_contact_sheet",
    "切片": "create_slice",
    "模糊": "apply_convolution",
    "色阶": "generate_color_ramp",
    "文字": "draw_text",
    "补间": "tween_cel_positions",
    "物品槽": "draw_bevel_panel",
    "瓦片图信息": "get_tilemap_info",
}
ENGLISH_INTENTS = {
    "export first frame": "export_frame",
    "create a layer group": "add_group",
    "new frame": "add_frames",
    "change frame duration": "set_frame_durations",
    "draw a circle": "draw_ellipse_at",
    "draw polyline": "draw_geometry",
    "edit pixel grid": "draw_sprite_maps",
    "extract palette": "extract_palette",
    "sanitize animation": "animation_sanitize",
    "export Minecraft GUI sprites": "export_minecraft_gui_sprites",
    "check repeat tile seams": "inspect_pixel_quality",
    "inspect transparency and edge colors": "inspect_pixel_quality",
    "read raw cel pixel": "get_pixel_color",
    "list layers": "get_sprite_info",
    "compare frames": "compare_frames",
    "snapshot diff": "review_frame",
    "reference image color histogram": "get_color_stats",
    "contact sheet": "review_contact_sheet",
    "copy layer between files": "copy_layers_between_sprites",
    "copy layer across sprites": "copy_layers_between_sprites",
    "side by side compare": "review_contact_sheet",
}
HELD_OUT = {
    "导出第八帧 PNG": "export_frame",
    "新建图层组": "add_group",
    "看一下贴图重复后的接缝": "inspect_pixel_quality",
    "半透明像素检测": "inspect_pixel_quality",
    "append a frame": "add_frames",
    "give me the visible pixel": "get_composite_pixel",
    "check a texture for seamless tiling": "inspect_pixel_quality",
    "examine the project's layer tree": "get_sprite_info",
}
READ_TOOLS = {
    "get_color_stats", "review_contact_sheet", "review_frame", "compare_frames", "get_sprite_info",
    "inspect_pixel_quality", "get_composite_pixel", "get_pixel_color", "get_tilemap_info",
}


def _assert_inline_schema(schema: dict) -> None:
    Draft202012Validator.check_schema(schema)
    serialized = json.dumps(schema)
    assert '"$defs"' not in serialized
    assert '"$ref"' not in serialized


@pytest.fixture(scope="module")
def discovery_session():
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-contract"}) as (send, receive):
        yield send, receive


@pytest.fixture(scope="module")
def search(discovery_session):
    send, receive = discovery_session

    def lookup(query, **options):
        reply = call(send, receive, "search_tools", {"query": query, **options})
        assert not reply["isError"], reply
        payload = reply["structuredContent"]
        assert json.loads(reply["content"][0]["text"]) == payload
        page = payload["data"]
        if payload["next"]:
            step, = payload["next"]
            assert page["match_kind"] in ("exact", "intent")
            assert options.get("detail", "brief") == "brief"
            assert step["tool"] == "search_tools"
            assert step["args"] == {"query": page["tools"][0]["name"], "detail": "call", "limit": 1}
        return payload

    return lookup


@pytest.mark.parametrize("corpus", [CHINESE_INTENTS, ENGLISH_INTENTS, HELD_OUT], ids=["zh", "en", "held-out"])
def test_intent_top_choice(search, corpus):
    misses = {}
    for query, expected in corpus.items():
        page = search(query)["data"]
        first = page["tools"][0]
        if expected in READ_TOOLS:
            assert first["effect"] == "read", (query, first)
        if first["name"] != expected:
            misses[query] = (expected, first["name"])
    assert len(misses) <= len(corpus) * 0.1, misses


def test_ambiguous_intents_show_choices_before_paging(search):
    panels = {"draw_nine_slice_panel", "set_slice_center", "export_minecraft_gui_sprites"}
    for query, expected, require_distinction in [
        ("九宫格", panels, True),
        ("Minecraft UI 九宫格", panels, True),
        ("nine slice", panels, True),
        ("PNG 预览", {"review_frame", "export_frame"}, True),
        ("PNG preview", {"review_frame", "export_frame"}, True),
        ("描边", {"outline_cel", "outline_native"}, True),
        ("outline", {"outline_cel", "outline_native"}, True),
        ("色相", {"adjust_hsl", "adjust_hsl_native"}, True),
        ("UI面板", {"draw_bevel_panel", "draw_nine_slice_panel"}, False),
        ("抖动", {"draw_dither_detail", "apply_dither_pattern"}, False),
        ("质感", {"draw_dither_detail", "apply_dither_pattern"}, False),
    ]:
        page = search(query)["data"]
        assert page["match_kind"] == "ambiguous", (query, page)
        choices = {item["name"]: item for item in page["tools"]}
        assert expected <= choices.keys(), (query, choices.keys())
        if require_distinction:
            assert all(choices[name]["distinction"] for name in expected), query
        if "PNG" in query:
            assert page["tools"][0]["effect"] == "read"
    assert search("描边", limit=1)["data"]["match_kind"] == "ambiguous"


def test_unmatched_browse_and_conditional_effects(search):
    assert search("")["data"]["match_kind"] == "browse"
    for query in ("drawtexttt", "reviw_frame", "查找不存在的能力xyz", "check zzz", "检查未知项"):
        page = search(query)["data"]
        assert page["match_kind"] == "fallback", (query, page)
        if query.startswith(("check", "检查")):
            assert page["tools"][0]["effect"] == "read"
    scoped = search("drawtexttt", category="slices")["data"]
    assert scoped["tools"] and all(item["category"] == "slices" for item in scoped["tools"])
    for name, condition in (("extract_palette", "native"), ("animation_sanitize", "report_only=true")):
        item, = search(name)["data"]["tools"]
        assert item["effect"] == "conditional_write" and condition in item["effect_note"]


def test_call_contracts_choices_and_short_contract_fidelity(search):
    rules = {
        "review_contact_sheet": (
            [["filenames", "frame_indices", "slice_names"]], [["filenames", "filename"], ["scale", "panel_size"]],
        ),
        "review_frame": ([], [["layer_name", "layer_names"], ["before", "before_id"], ["before", "layer_names"]]),
        "offset_cel_positions": ([["layer_name", "layer_names"]], []),
    }
    for name, (required, exclusive) in rules.items():
        for view in ("brief", "call"):
            item, = search(name, detail=view)["data"]["tools"]
            assert item.get("required_choices", []) == required
            assert item.get("exclusive_constraints", []) == exclusive

    for query in ("", "描边", "drawtexttt"):
        page = search(query, detail="call")
        assert "exact tool name" in page["summary"] and page["data"]["tools"]
        for item in page["data"]["tools"]:
            assert "required" in item and "inputSchema" not in item and "outputSchema" not in item

    lookup = search("画圆")
    assert lookup["data"]["match_kind"] == "intent"
    step, = lookup["next"]
    assert step["args"]["query"] == "draw_ellipse_at"
    item, = search("画圆", detail="call")["data"]["tools"]
    assert item["name"] == "draw_ellipse_at" and "inputSchema" in item

    for name in ("review_frame", "draw_sprite_maps", "inspect_pixel_quality", "export_minecraft_gui_sprites"):
        short = search(name, detail="call", limit=1)
        full = search(name, detail="full", limit=1)
        contract, = short["data"]["tools"]
        complete, = full["data"]["tools"]
        assert "outputSchema" not in contract and "examples" not in contract
        assert contract["example"] == complete["examples"][0]
        assert contract["inputSchema"] == complete["inputSchema"]
        assert complete["outputSchema"] and short["next"] == full["next"] == []


def test_drawing_recipes_match_published_extension_contracts(search):
    reference = Path(__file__).resolve().parents[2] / "skills/aseprite-mcp-use/references/drawing-recipes.md"
    examples = re.findall(r"```json\n(.*?)\n```", reference.read_text(encoding="utf-8"), re.DOTALL)
    contracts = {}
    geometry_kinds = set()
    for example in examples:
        recipe = json.loads(example)
        name, arguments = recipe["name"], recipe["arguments"]
        if name not in contracts:
            contract, = search(name, detail="call", limit=1)["data"]["tools"]
            assert contract["name"] == name and contract["invocation"] == "call_tool"
            assert contract["effect"] == "edit_project"
            contracts[name] = contract["inputSchema"]
        assert arguments in TOOL_CATALOG[name].examples
        validate(arguments, contracts[name])
        for choice in TOOL_CATALOG[name].exclusive_arguments:
            choice.select(arguments)
        if name == "draw_geometry":
            geometry_kinds.update(op["kind"] for op in arguments["operations"])
    assert contracts.keys() == {"draw_geometry", "draw_ellipse_at", "draw_pixels_at", "apply_dither_gradient", "outline_native"}
    assert geometry_kinds == {"polygon", "path"}


def test_skill_documented_json_examples_match_published_contracts(search, discovery_session):
    send, receive = discovery_session
    send("tools/list", {}, 150)
    direct_schemas = {tool["name"]: tool["inputSchema"] for tool in receive(150)["tools"]}
    extension_schemas: dict[str, dict] = {}
    header_pattern = re.compile(r"^\*\*Example \((?:(`call_tool`) -> )?`([a-z0-9_]+)`\)\*\*:$")

    skill_root = Path(__file__).resolve().parents[2] / "skills/aseprite-mcp-use"
    docs = [skill_root / "SKILL.md", *(path for path in sorted((skill_root / "references").glob("*.md")) if path.name != "drawing-recipes.md")]
    validated_direct = 0
    validated_extension = 0
    for doc in docs:
        text = doc.read_text(encoding="utf-8")
        for match in re.finditer(r"```json\n(.*?)\n```", text, re.DOTALL):
            preceding = [line.strip() for line in text[:match.start()].splitlines() if line.strip()]
            assert preceding, f"Missing example label before JSON block in {doc.name}"
            header = header_pattern.match(preceding[-1])
            assert header, f"Untagged JSON block in {doc.name}: preceded by {preceding[-1]!r}"
            is_extension, tool_name = bool(header.group(1)), header.group(2)
            payload = json.loads(match.group(1))
            spec = TOOL_CATALOG[tool_name]
            if is_extension:
                assert spec.invocation == "call_tool", (doc.name, tool_name)
                assert set(payload) == {"name", "arguments"} and payload["name"] == tool_name
                if tool_name not in extension_schemas:
                    contract, = search(tool_name, detail="call", limit=1)["data"]["tools"]
                    extension_schemas[tool_name] = contract["inputSchema"]
                arguments = payload["arguments"]
                validate(arguments, extension_schemas[tool_name])
                validated_extension += 1
            else:
                assert spec.invocation == "direct", (doc.name, tool_name)
                arguments = payload
                validate(arguments, direct_schemas[tool_name])
                validated_direct += 1
            for choice in spec.exclusive_arguments:
                choice.select(arguments)
    assert validated_direct > 0 and validated_extension > 0


def test_core_tools_list_byte_budget_step_tags_and_full_pagination(discovery_session):
    send, receive = discovery_session
    send("tools/list", {}, 100)
    initial = receive(100)
    schemas = {tool["name"]: tool for tool in initial["tools"]}

    listed_bytes = len(json.dumps(initial, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    assert listed_bytes <= 56_000
    assert schemas.keys() == {
        "create_canvas", "draw_sprite_maps", "add_layer", "add_group",
        "delete_layer", "rename_layer", "import_image_as_layer", "add_frames", "set_frame_duration_all",
        "set_tag", "set_layer_visibility", "set_palette", "review_frame", "review_contact_sheet",
        "get_sprite_info", "get_sprite_map", "get_palette", "get_color_stats", "extract_palette",
        "export_frame", "export_sprite", "export_tag", "generate_color_ramp", "run_lua_script",
        "search_tools", "call_tool",
    }

    assert schemas["create_canvas"]["description"].startswith("[Step 1: Init]")
    assert schemas["search_tools"]["description"].startswith("[Discovery]")
    assert schemas["run_lua_script"]["description"].startswith("[Escape Hatch]")

    create_schema = schemas["create_canvas"]["inputSchema"]
    assert "anyOf" not in json.dumps(create_schema)
    assert create_schema["properties"]["initial_layers"]["type"] == ["array", "null"]
    assert create_schema["properties"]["palette"]["type"] == ["array", "null"]

    definitions, offset = {}, 0
    while offset is not None:
        result = call(send, receive, "search_tools", {"limit": 20, "offset": offset, "detail": "full"})
        validate(result["structuredContent"], schemas["search_tools"]["outputSchema"])
        page = result["structuredContent"]["data"]
        brief_result = call(send, receive, "search_tools", {"limit": 20, "offset": offset})
        validate(brief_result["structuredContent"], schemas["search_tools"]["outputSchema"])
        brief = brief_result["structuredContent"]["data"]
        assert brief["next_offset"] == page["next_offset"]
        assert brief["available_categories"] == page["available_categories"]
        for card, tool in zip(brief["tools"], page["tools"], strict=True):
            assert card["name"] == tool["name"]
            assert not {"inputSchema", "outputSchema", "examples"} & card.keys()
        if offset == 0:
            full_bytes = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
            brief_bytes = len(json.dumps(brief_result, ensure_ascii=False).encode("utf-8"))
            assert brief_bytes * 4 <= full_bytes
        for tool in page["tools"]:
            assert tool["name"] not in definitions
            definitions[tool["name"]] = tool
        offset = page["next_offset"]

    core_names = {name for name, spec in TOOL_CATALOG.items() if spec.tier == "core"}
    extension_names = {name for name, spec in TOOL_CATALOG.items() if spec.tier == "extension"}
    assert definitions.keys() == core_names | extension_names
    for name in core_names:
        assert schemas[name]["inputSchema"] == definitions[name]["inputSchema"]
    for name, tool in definitions.items():
        input_schema = tool["inputSchema"]
        assert input_schema["additionalProperties"] is False, name
        _assert_inline_schema(input_schema)
        assert not input_schema.keys() & {"oneOf", "allOf", "not"}, name
        assert all(field.get("description", "").strip() for field in input_schema["properties"].values()), name
        _assert_inline_schema(tool["outputSchema"])
        assert set(tool["outputSchema"]["properties"]) == {"summary", "data", "next", "notice"}, name

    # Category-filtered single-item pagination and representative exact lookups.
    text_pages, text_offset = [], 0
    while text_offset is not None:
        page = call(send, receive, "search_tools", {"category": "text", "limit": 1, "offset": text_offset})["structuredContent"]["data"]
        text_pages.extend(item["name"] for item in page["tools"])
        text_offset = page["next_offset"]
    assert text_pages == ["list_text_fonts", "measure_text", "draw_text"]

    for exact_name in ("create_canvas", "outline_native", "draw_text"):
        exact_brief = call(send, receive, "search_tools", {"query": exact_name})["structuredContent"]
        assert exact_brief["data"]["match_kind"] == "exact"
        assert [item["name"] for item in exact_brief["data"]["tools"]] == [exact_name]
        assert exact_brief["next"][0]["args"] == {"query": exact_name, "detail": "call", "limit": 1}
        exact_full = call(send, receive, "search_tools", {"query": exact_name, "detail": "full", "limit": 1})["structuredContent"]
        assert exact_full["next"] == []


def test_contract_validation_failures_extensions_and_no_project_recovery(discovery_session, tmp_path, bitmap_font):
    send, receive = discovery_session
    send("tools/list", {}, 200)
    initial = receive(200)
    schemas = {tool["name"]: tool for tool in initial["tools"]}

    reference = tmp_path / "reference.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(reference)
    missing_project = str(tmp_path / "missing.aseprite")
    missing_png = str(tmp_path / "missing.png")

    for tool, arguments, location in [
        ("review_frame", {"frame_index": 1, "preview_scale": "8"}, "preview_scale"),
        ("draw_sprite_maps", {"maps": [{"layer_name": "ink", "frame_index": 1, "rows": ["A"]}],
                              "review": {"frame_index": 1, "preview_scale": "8"}}, "review.preview_scale"),
    ]:
        reply = call(send, receive, tool, arguments)
        error = reply["content"][0]["text"]
        assert reply["isError"] and location in error
        assert '"preview_scale": 8' in error and '"preview_scale": "auto"' in error

    deep_group = {
        "filename": str(tmp_path / "nested.aseprite"),
        "width": 8,
        "height": 8,
        "layer_groups": [{"name": "root", "groups": [{"name": "child", "groups": [{"name": "grand", "unknown": True}]}]}],
    }
    for name, arguments, diagnostic in [
        ("search_tools", {"limit": 0}, "limit"),
        ("create_canvas", deep_group, "unknown"),
        ("review_contact_sheet", {"filenames": ["sprite.png"], "slice_names": ["panel"]}, "Specify exactly one"),
        ("export_frame", {"frame_index": 1, "output_filename": "sprite.png", "scale": 65}, "scale"),
        ("call_tool", {"name": "draw_line_at", "arguments": {
            "layer_name": "ink", "frame_index": 1, "x1": 0, "y1": 0, "x2": 1, "y2": 1, "color": "red",
        }}, "color"),
        ("call_tool", {"name": "draw_pixels_at", "arguments": {"layer_name": "ink", "frame_index": 1, "pixels": [{"x": 1, "color": "#fff"}]}}, "y"),
        ("get_sprite_info", {"filename": "../escape.aseprite"}, "traversal"),
        ("call_tool", {"name": "get_scene_info", "arguments": {}}, "get_sprite_info"),
        ("call_tool", {"name": "inspect_pixel_quality", "arguments": {"checks": ["symmetry"]}}, "symmetry_axis"),
    ]:
        result = call(send, receive, name, arguments)
        assert result["isError"] is True, (name, result)
        assert diagnostic in result["content"][0]["text"], (name, result)
        assert "executable" not in result["content"][0]["text"].lower(), result

    err = call(send, receive, "draw_sprite_maps", {
        "filename": missing_project,
        "maps": [{"layer_name": "base", "frame_index": 1, "rows": ["A"]}],
        "palette": {"A": "#ff0000"},
    })
    assert err["isError"] is True
    assert "create_canvas (step 1)" in err["content"][0]["text"]

    missing_ref_err = call(send, receive, "review_frame", {"filename": missing_png, "frame_index": 1})
    assert missing_ref_err["isError"] is True
    assert "Image file not found" in missing_ref_err["content"][0]["text"]
    assert "create_canvas (step 1)" in missing_ref_err["content"][0]["text"]

    # Utility and external raster tools execute over stdio without Aseprite.
    assert call(send, receive, "measure_text", {"text": "A", "font": bitmap_font})["isError"] is True
    measured = call(send, receive, "call_tool", {"name": "measure_text", "arguments": {"text": "A", "font": bitmap_font}})
    assert not measured["isError"]
    assert measured["structuredContent"]["data"]["width"] == 4
    label = measured["structuredContent"]["next"][0]
    assert label["tool"] == "call_tool" and label["args"]["name"] == "draw_text"
    assert set(label["missing_args"]) == {"filename", "layer_name", "frame_index", "x", "y"}

    ramp = call(send, receive, "generate_color_ramp", {"base_color": "#6DC2CA"})
    validate(ramp["structuredContent"], schemas["generate_color_ramp"]["outputSchema"])
    canvas_step = ramp["structuredContent"]["next"][0]
    assert canvas_step["tool"] == "create_canvas"
    assert set(canvas_step["missing_args"]) == {"filename", "width", "height"}

    ext_review = call(send, receive, "review_frame", {"filename": str(reference), "frame_index": 1})
    assert not ext_review["isError"]
    assert ext_review["structuredContent"]["next"][0]["args"] == {"width": 8, "height": 8}
    assert [(item["tool"], item["step"]) for item in ext_review["structuredContent"]["next"]] == [
        ("create_canvas", 1),
        ("review_contact_sheet", 3),
        ("call_tool", 3),
    ]

    send("tools/list", {}, 201)
    assert receive(201) == initial


def test_pure_png_export_tools_share_png_encoding_contract(search, discovery_session):
    pure_png = (
        "export_frame", "export_minecraft_texture", "export_slices_to_minecraft",
        "export_minecraft_gui_sprites", "export_atlas", "export_spritesheet",
        "export_layers", "export_group_sprites",
    )
    excluded = ("export_sprite", "export_tag", "export_animation_gifs", "copy_sprite")
    for name in pure_png:
        schema = search(query=name, detail="full", limit=1)["data"]["tools"][0]["inputSchema"]
        encoding = schema["properties"]["png_encoding"]
        assert encoding["enum"] == ["default", "auto", "indexed"]
        assert encoding["default"] == "default"
        assert "256" in encoding["description"]
        assert "png_encoding" not in schema.get("required", [])
    for name in excluded:
        schema = search(query=name, detail="full", limit=1)["data"]["tools"][0]["inputSchema"]
        assert "png_encoding" not in schema["properties"]

    send, receive = discovery_session
    direct = call(send, receive, "export_frame", {
        "frame_index": 1, "output_filename": "out.png", "png_encoding": "jpeg",
    })
    assert direct["isError"] and "png_encoding" in direct["content"][0]["text"]
    extended = call(send, receive, "call_tool", {"name": "export_atlas", "arguments": {
        "filename": "sprite.aseprite", "output_filename": "atlas.png", "data_filename": "atlas.json",
        "slice_names": ["icon"], "png_encoding": "jpeg",
    }})
    assert extended["isError"] and "png_encoding" in extended["content"][0]["text"]
