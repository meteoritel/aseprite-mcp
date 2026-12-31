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
    "预览玻璃": "review_minecraft_model",
    "共面重叠": "review_minecraft_model",
    "导出非完整方块": "export_minecraft_model",
    "导出半透明玻璃": "export_minecraft_model",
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
    "补间": "tween_cel_positions_eased",
    "物品槽": "draw_bevel_panel",
    "瓦片图信息": "get_tilemap_info",
}
ENGLISH_INTENTS = {
    "preview minecraft model": "review_minecraft_model",
    "export glass": "export_minecraft_model",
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


def test_inventory_appearance_and_item_quality_are_distinct_read_paths(search):
    for query in ("预览物品栏", "在物品栏里看看图标", "preview an item in an inventory slot"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "review_frame" and first["effect"] == "read", query
        backgrounds = set(re.findall(r"\bmc_\w+", first["distinction"]))
        assert {"mc_slot_frame", "mc_slot", "mc_hud", "mc_dark"} <= backgrounds
        assert "save_preview_to" in first["effect_note"]

    for query in ("检查物品贴图", "帮我检查一下物品贴图质量", "check item texture quality"):
        choices = search(query, limit=2)["data"]["tools"]
        assert [item["name"] for item in choices] == ["inspect_pixel_quality", "review_frame"], query
        assert all(item["effect"] == "read" for item in choices)

    assert search("绘制物品槽")["data"]["tools"][0]["name"] == "draw_bevel_panel"


def test_layered_authoring_is_distinct_from_splitting_a_visible_grid(search):
    for query in ("分层绘制", "语义分层", "layered sprite", "covered pixels"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "create_canvas" and "draw_sprite_maps" in first["distinction"], query
    for query in ("拆分复合网格", "split by symbol"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "create_layered_sprite" and "create_canvas" in first["distinction"], query


def test_write_and_preview_leads_to_an_inline_first_pass(search):
    for query in ("画完直接预览", "写入并预览", "粗稿预览", "draw and preview"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "draw_sprite_maps" and first["effect"] == "edit_project", query
        assert "review" in first["distinction"]

    for query in ("写入色块后马上预览", "paint a rough sprite and preview it"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "draw_sprite_maps" or "draw_sprite_maps.review" in first["distinction"], query


def test_pixel_inspection_does_not_prescribe_removing_accents(search):
    for query in ("检查孤立像素", "查看无同色邻居的像素", "检查独立像素岛"):
        first = search(query)["data"]["tools"][0]
        assert first["name"] == "inspect_pixel_quality" and first["effect"] == "read", query
        for term in ("isolated", "RGBA", "highlights", "components", "islands"):
            assert term in first["distinction"]

    cleanup = search("替换孤立噪声")["data"]["tools"][0]
    assert cleanup["name"] == "clean_isolated_pixels" and cleanup["effect"] == "edit_project"
    assert "4-neighbor" in cleanup["distinction"] and "protect_diagonals" in cleanup["distinction"]


def test_png_target_preflight_and_pixel_location_are_separate_choices(search):
    exporters = {"export_minecraft_texture", "export_static_textures"}
    for query in ("对比 PNG 和工程像素是否一致", "对比工程与已有 PNG 的像素"):
        choices = search(query, limit=2)["data"]["tools"]
        by_name = {item["name"]: item for item in choices}
        grid = by_name["get_sprite_map"]
        assert grid["effect"] == "read" and "composite=true" in grid["distinction"]
        assert exporters.intersection(by_name), query

    for query in ("导出预检", "dry run"):
        choices = search(query, limit=2)["data"]["tools"]
        assert {item["name"] for item in choices} == exporters
        for item in choices:
            assert item["effect"] == "write_artifact"
            for term in ("dry_run=true", "created", "modified", "unchanged", "conflict", "get_sprite_map"):
                assert term in item["distinction"]
    for name in exporters:
        contract, = search(name, detail="call")["data"]["tools"]
        assert contract["example"]["dry_run"] is True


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
    for query in ("drawtexttt", "查找不存在的能力xyz", "check zzz", "检查未知项"):
        page = search(query)["data"]
        assert page["match_kind"] == "fallback", (query, page)
        if query.startswith(("check", "检查")):
            assert page["tools"][0]["effect"] == "read"
    for missing_name in ("reviw_frame", "create_minecraft_cube"):
        result = search(missing_name)
        assert result["data"]["match_kind"] == "not_found", (missing_name, result)
        assert f"No tool named '{missing_name}' is registered" in result["summary"] and result["data"]["tools"]
        call_view = search(missing_name, detail="call", limit=1)
        assert call_view["data"]["match_kind"] == "not_found"
        assert "inputSchema" not in call_view["data"]["tools"][0]
    wrong_cat = search("create_canvas", category="slices")
    assert wrong_cat["data"]["match_kind"] == "not_found"
    assert wrong_cat["data"]["tools"][0]["name"] == "create_canvas"
    assert "category 'canvas'" in wrong_cat["summary"]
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
        "export_minecraft_texture": ([], [["frame_index", "tag_name"]]),
        "export_animation_gifs": ([], [["tag_name", "start_frame"], ["tag_name", "end_frame"]]),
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


def test_preview_and_quality_defaults_and_shared_frame_guidance(search):
    def contract(name):
        return search(name, detail="call", limit=1)["data"]["tools"][0]

    draw = contract("draw_sprite_maps")
    assert "frame_index" in draw["description"] and "every map" in draw["description"]
    assert draw["example"]["frame_index"] == 1
    assert "frame_index" not in draw["example"]["maps"][0]
    review = draw["example"]["review"]
    assert review["frame_index"] == 1 and review["grid_mode"] == "none"
    assert "native" in review["thumbnail_sizes"]
    assert {"mc_slot_frame", "mc_hud"} <= set(review["backgrounds"])
    validate(draw["example"], draw["inputSchema"])
    preview = contract("review_frame")
    assert preview["example"] == review
    validate(preview["example"], preview["inputSchema"])
    assert preview["inputSchema"]["properties"]["preview_scale"]["default"] == "auto"
    quality = contract("inspect_pixel_quality")
    assert {"isolated", "components"} <= set(quality["example"]["checks"])
    fields = quality["inputSchema"]["properties"]
    for text in (quality["description"], fields["region"]["description"]):
        assert "262144" in text and "65536" in text
    assert "not pixels scanned" in fields["sample_limit"]["description"]


def test_exact_quality_workflow_and_budget_error_recovery_over_stdio(tmp_path):
    path = tmp_path / "angles.png"
    image = Image.new("RGBA", (512, 512))
    image.paste("#ffffff80", (254, 254, 258, 258))
    image.save(path)
    with connected_server() as (send, receive):
        reviewed = call(send, receive, "review_frame", {
            "filename": str(path), "frame_index": 1, "grid_mode": "none",
        })["structuredContent"]
        step = next(item for item in reviewed["next"] if item["tool"] == "call_tool")
        assert step["args"]["arguments"]["checks"] == ["alpha", "components"]
        args = {"name": "inspect_pixel_quality", "arguments": {"filename": str(path), "sample_limit": 4}}
        failed = call(send, receive, "call_tool", args)
        assert failed["isError"]
        message = failed["content"][0]["text"]
        assert message.count("Error executing tool") == 1
        assert "Error executing tool inspect_pixel_quality:" in message
        assert "call_tool →" not in message
        assert "512x512 (262144 pixels)" in message
        assert "65536" in message and "local result only" in message
        budget = failed["structuredContent"]
        assert budget["kind"] == "quality_read_budget"
        assert budget["required_pixels"] == 262_144 and budget["max_pixels"] == 65_536
        crop = budget["suggested_region"]
        args["arguments"]["region"] = crop
        assert call(send, receive, "call_tool", args)["structuredContent"]["data"]["region"] == crop

        for request in (step["args"], {"name": args["name"], "arguments": {
            "filename": str(path), "checks": ["alpha", "components"], "sample_limit": 4,
        }}):
            document = call(send, receive, "call_tool", request)["structuredContent"]
            report = document["data"]
            assert report["alpha"]["semi_transparent"] == 16
            assert report["components"]["count"] == 1 and report["components"]["largest_area"] == 16
        preview, = document["next"]
        assert preview["tool"] == "review_frame" and preview["args"]["backgrounds"] == ["dark", "light"]
        assert not call(send, receive, preview["tool"], preview["args"])["isError"]

        long_strip = {"filename": str(path), "checks": ["alpha"], "region": {"width": 2001, "height": 1}}
        result = call(send, receive, "call_tool", {"name": args["name"], "arguments": long_strip})
        crop_step, = result["structuredContent"]["next"]
        assert crop_step["missing_args"] == ["region"] and "region" not in crop_step["args"]


def test_discovery_ranking_and_slice_export_distinctions(search):
    export_slices = search("export_slices")["data"]
    assert export_slices["tools"][0]["name"] == "export_static_textures"
    assert "PNG" in export_slices["tools"][0]["distinction"]
    assert "Preserve JSON" in export_slices["tools"][0]["distinction"]

    crop_sprite = search("crop_sprite")["data"]
    assert any(item["name"] == "crop_canvas" for item in crop_sprite["tools"])

    zh_export_slice = search("导出切片")["data"]
    assert zh_export_slice["tools"][0]["effect"] == "write_artifact"
    assert zh_export_slice["tools"][0]["name"] != "create_slice"

    project_slice = search("按切片导出工程")["data"]
    assert project_slice["tools"][0]["name"] == "export_slice_project"
    assert ".aseprite" in project_slice["tools"][0]["distinction"]

    fixed, = search("create_slice")["data"]["tools"]
    grouped, = search("create_group_slices")["data"]["tools"]
    assert "fixed" in fixed["distinction"].lower() and "padding" in fixed["distinction"].lower()
    assert "visible" in grouped["distinction"].lower() and "drops transparent padding" in grouped["distinction"].lower()

    gif_card, = search("export_animation_gifs")["data"]["tools"]
    assert "GIF" in gif_card["distinction"] and "no layers" in gif_card["distinction"]
    copy_card, = search("copy_sprite")["data"]["tools"]
    assert "entire .aseprite" in copy_card["distinction"]


def test_skill_documented_json_examples_match_published_contracts(search, discovery_session):
    send, receive = discovery_session
    send("tools/list", {}, 150)
    direct_schemas = {tool["name"]: tool["inputSchema"] for tool in receive(150)["tools"]}
    extension_schemas: dict[str, dict] = {}
    header_pattern = re.compile(r"^\*\*Example \((?:(`call_tool`) -> )?`([a-z0-9_]+)`\)\*\*:$")

    skill_root = Path(__file__).resolve().parents[2] / "skills/aseprite-mcp-use"
    docs = [skill_root / "SKILL.md", *sorted((skill_root / "references").rglob("*.md"))]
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
    assert listed_bytes <= 56_150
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

    envelope = schemas["search_tools"]["outputSchema"]
    _assert_inline_schema(envelope)
    assert set(envelope["properties"]) == {"summary", "data", "next"}
    assert envelope["properties"]["data"] == {}
    assert all(tool["outputSchema"] == envelope for tool in schemas.values())
    for name in ("search_tools", "call_tool"):
        _assert_inline_schema(schemas[name]["inputSchema"])
        assert not schemas[name]["inputSchema"].keys() & {"oneOf", "allOf", "not"}

    create_schema = schemas["create_canvas"]["inputSchema"]
    assert "anyOf" not in json.dumps(create_schema)
    assert create_schema["properties"]["initial_layers"]["type"] == ["array", "null"]
    assert create_schema["properties"]["palette"]["type"] == ["array", "null"]
    group = create_schema["properties"]["layer_groups"]["items"]
    for _ in range(2):
        assert group["required"] == ["name"]
        assert group["additionalProperties"] is False
        group = group["properties"]["groups"]["items"]
    assert group == {"type": "object"}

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
        assert set(tool["outputSchema"]["properties"]) == {"summary", "data", "next"}, name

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


def _assert_tool_error(reply, diagnostic):
    assert reply["isError"] is True, reply
    error = reply["content"][0]["text"]
    assert diagnostic in error and "executable" not in error.lower(), error


def test_core_input_boundaries(discovery_session, tmp_path):
    send, receive = discovery_session
    send("tools/list", {}, 101)
    schemas = {tool["name"]: Draft202012Validator(tool["inputSchema"]) for tool in receive(101)["tools"]}

    def reject(name, arguments, field):
        errors = list(schemas[name].iter_errors(arguments))
        assert any(error.path[0] == field for error in errors), (name, arguments, errors)
        _assert_tool_error(call(send, receive, name, arguments), field)

    ramp = {"base_color": "#abc"}
    for steps, span in ((2, 0), (16, 1)):
        arguments = ramp | {"steps": steps, "lightness_range": span}
        schemas["generate_color_ramp"].validate(arguments)
        reply = call(send, receive, "generate_color_ramp", arguments)
        assert not reply["isError"] and len(reply["structuredContent"]["data"]) == steps
    for steps in (1, 17):
        reject("generate_color_ramp", ramp | {"steps": steps}, "steps")
    for span in (-0.01, 1.01):
        reject("generate_color_ramp", ramp | {"lightness_range": span}, "lightness_range")

    reference = tmp_path / "palette.png"
    Image.new("RGB", (2, 2), "#123456").save(reference)
    for count in (1, 256):
        arguments = {"filename": str(reference), "max_colors": count}
        schemas["extract_palette"].validate(arguments)
        reply = call(send, receive, "extract_palette", arguments)
        assert not reply["isError"], reply
        palette = reply["structuredContent"]["data"]
        assert palette["colors"] == ["#123456"] and palette["transparent_index"] is None
    for count in (0, 257):
        reject("extract_palette", {"max_colors": count}, "max_colors")

    tag = {"name": "walk", "from_frame": 1, "to_frame": 2, "filename": str(tmp_path / "missing.aseprite")}
    for direction in ("forward", "reverse", "pingpong", "pingpong_reverse"):
        arguments = tag | {"direction": direction}
        schemas["set_tag"].validate(arguments)
        _assert_tool_error(call(send, receive, "set_tag", arguments), "missing.aseprite")
    reject("set_tag", tag | {"direction": "backward"}, "direction")

    for name, field, other in [
        ("set_tag", "name", tag),
        ("create_canvas", "filename", {"width": 1, "height": 1}),
        ("add_layer", "layer_name", {}),
        ("add_group", "group_name", {}),
        ("rename_layer", "new_name", {"layer_name": "ink"}),
        ("run_lua_script", "script", {}),
        ("import_image_as_layer", "image_path", {"frame_index": 1, "layer_name": "ink"}),
        ("export_tag", "tag_name", {"output_filename": "out.gif"}),
        ("export_tag", "output_filename", {"tag_name": "walk"}),
        ("export_frame", "output_filename", {"frame_index": 1}),
        ("export_sprite", "output_filename", {}),
    ]:
        reject(name, other | {field: ""}, field)
    _assert_tool_error(call(send, receive, "run_lua_script", {"script": "   "}), "Script cannot be empty")


def test_review_preserves_literal_strings(discovery_session, tmp_path):
    reference = tmp_path / "reference.png"
    Image.new("RGBA", (2, 3), "#123456").save(reference)
    target = {"filename": str(reference), "frame_index": 1}
    for name in ("null", "[]", '["UI","Button"]', "UI"):
        reply = call(*discovery_session, "review_frame", target | {"layer_name": name})
        _assert_tool_error(reply, "External raster images have a single composite layer")

    for selection in ({}, {"layer_name": None}):
        reply = call(*discovery_session, "review_frame", target | selection)
        assert not reply["isError"], reply
        assert reply["structuredContent"]["data"]["region"] == {"x": 0, "y": 0, "width": 2, "height": 3}

    baseline = call(*discovery_session, "review_frame", target | {"before_id": "null"})
    _assert_tool_error(baseline, "Unknown or expired before_id")
    font = call(*discovery_session, "review_contact_sheet", {"filenames": [str(reference)], "label_font": "{}"})
    _assert_tool_error(font, "Invalid label_font")
    chroma = call(*discovery_session, "import_image_as_layer", {
        "image_path": str(reference), "frame_index": 1, "layer_name": "ink", "chroma_key": "null",
    })
    _assert_tool_error(chroma, "chroma_key")


@pytest.mark.parametrize(("tool", "arguments", "diagnostic"), [
    pytest.param("generate_color_ramp", {"base_color": "#abc", "steps": "5"}, "steps", id="string-int"),
    pytest.param("review_frame", {"frame_index": True}, "frame_index", id="bool-int"),
    ("generate_color_ramp", {"base_color": "#abc", "steps": 5.0}, "steps"),
    ("generate_color_ramp", {"base_color": "#abc", "lightness_range": "0.5"}, "lightness_range"),
    ("generate_color_ramp", {"base_color": "#abc", "lightness_range": True}, "lightness_range"),
    ("generate_color_ramp", {"base_color": "#abc", "hue_shift_degrees": float("nan")}, "JSON compliant"),
    ("generate_color_ramp", {"base_color": "#abc", "hue_shift_degrees": float("inf")}, "JSON compliant"),
    ("generate_color_ramp", {"base_color": "#abc", "tone_mode": '"linear"'}, "tone_mode"),
    ("review_frame", {"frame_index": 1, "show_grid": "true"}, "show_grid"),
    ("review_frame", {"frame_index": 1, "show_grid": 1}, "show_grid"),
    ("review_frame", {"frame_index": 1, "region": '{"width":1,"height":1}'}, "region"),
    ("review_contact_sheet", {"frame_indices": "[1]"}, "frame_indices"),
    ("get_sprite_map", {"x": 0}, "x"),
    ("call_tool", {"name": "invert_colors", "arguments": {"layer_name": "", "frame_index": 1}}, "layer_name"),
    ("call_tool", {"name": "copy_region", "arguments": {
        "layer_name": "ink", "frame_index": 1, "x": 0, "y": 0, "width": 1, "height": 1,
        "dest_x": 1, "dest_y": 1, "target_frame_index": -1,
    }}, "target_frame_index"),
    ("call_tool", {"name": "export_static_textures", "arguments": {
        "output_directory": "output", "overwrite": "all",
    }}, "overwrite"),
    ("call_tool", {"name": "review_minecraft_block", "arguments": {"wall_modes": ["tile", "tile"]}}, "wall_modes"),
    ("search_tools", {"limit": "1"}, "limit"),
    ("call_tool", {"name": "list_palette_presets", "arguments": "{}"}, "arguments"),
    ("call_tool", {"name": "draw_pixels_at", "arguments": {
        "layer_name": "ink", "frame_index": 1, "pixels": [{"x": 0.0, "y": 0, "color": "#fff"}],
    }}, "pixels.0.x"),
    ("call_tool", {"name": "copy_frame", "arguments": {"source_frame": True}}, "source_frame"),
    ("call_tool", {"name": "copy_frame", "arguments": {"source_frame": 1, "replace": 1}}, "replace"),
    ("call_tool", {"name": "quantize_to_palette", "arguments": {"end_frame": False}}, "end_frame"),
    ("call_tool", {"name": "rotate_layer", "arguments": {
        "layer_name": "ink", "frame_index": 1, "angle": 90.0,
    }}, "angle"),
    ("call_tool", {"name": "quantize_to_palette", "arguments": {"unknown": 1}}, "Unknown argument(s): unknown"),
    ("get_sprite_info", {"unknown": 1}, "Unknown argument(s): unknown"),
])
def test_strict_wire_arguments(discovery_session, tool, arguments, diagnostic):
    _assert_tool_error(call(*discovery_session, tool, arguments), diagnostic)


def test_exclusive_arguments(discovery_session, tmp_path):
    reference = tmp_path / "source.png"
    Image.new("RGB", (2, 2)).save(reference)
    files = {"filenames": [str(reference)]}
    for sources in ({}, files | {"frame_indices": [1]}):
        _assert_tool_error(call(*discovery_session, "review_contact_sheet", sources), "Specify exactly one")

    conflict = call(*discovery_session, "review_contact_sheet", files | {"filename": str(reference)})
    _assert_tool_error(conflict, "Do not pass filename together with filenames")
    sheet = call(*discovery_session, "review_contact_sheet", files | {
        "frame_indices": None, "slice_names": None, "filename": "",
    })
    assert not sheet["isError"], sheet
    entry, = sheet["structuredContent"]["data"]["entries"]
    assert Path(entry["source"]) == reference

    review = call(*discovery_session, "review_frame", {"frame_index": 1, "layer_name": "a", "layer_names": ["b"]})
    _assert_tool_error(review, "Choose either layer_name or layer_names")
    for selection in ({}, {"layer_name": "a", "layer_names": ["b"]}):
        offset = call(*discovery_session, "call_tool", {
            "name": "offset_cel_positions",
            "arguments": {"start_frame": 1, "end_frame": 2, "dx": 1, "dy": 0, **selection},
        })
        _assert_tool_error(offset, "Specify exactly one of layer_name or layer_names")


def test_extension_input_boundaries(search, discovery_session, tmp_path):
    missing = str(tmp_path / "missing.aseprite")
    cel = {"layer_name": "ink", "frame_index": 1}
    tween = {"layer_name": "ink", "start_frame": 1, "end_frame": 2}
    rect = cel | {"x": 0, "y": 0, "width": 1, "height": 1}
    pixel = {"x": 0, "y": 0, "color": "#abc"}
    tile = {"col": 0, "row": 0, "tile_index": 0}
    for name, valid, invalid in [
        ("tween_cel_scale_eased", tween | {"start_scale": 0.5, "end_scale": 1, "easing": "ease_in", "anchor": "topleft"},
         {"start_scale": 0, "end_scale": -1, "easing": "slow", "anchor": "bottom"}),
        ("propagate_cels", {"source_frame": 1, "start_frame": 2, "end_frame": 3, "layer_names": ["ink"]},
         {"layer_names": []}),
        ("adjust_hsl", cel | {"hue_shift": -360, "saturation_shift": 100, "lightness_shift": -100},
         {"hue_shift": -361, "saturation_shift": 101, "lightness_shift": -101}),
        ("adjust_hsl_native", cel | {"hue": 180, "saturation": -100, "lightness": 100},
         {"hue": 181, "saturation": -101, "lightness": 101}),
        ("adjust_brightness_contrast", cel | {"brightness": -100, "contrast": 100}, {"brightness": -101, "contrast": 101}),
        ("draw_dither_detail", rect | {"density": 0, "color": "#fff"}, {"density": -0.01}),
        ("apply_dither_pattern", rect | {"density": 1, "color_a": "#abc", "color_b": "#def"}, {"density": 1.01}),
        ("outline_native", cel | {"place": "inside", "matrix": "square"}, {"place": "both", "matrix": "diamond"}),
        ("apply_convolution", cel | {"matrix": "blur-3x3"}, {"matrix": "blur-2x2"}),
        ("apply_palette_preset", {"preset": "pico8"}, {"preset": "missing"}),
        ("set_color_mode", {"mode": "rgb"}, {"mode": "RGB"}),
        ("set_layer_blend_mode", {"layer_name": "ink", "mode": "multiply"}, {"mode": "unknown"}),
        ("draw_text", cel | {"x": 0, "y": 0, "text": "A", "font": "font.ttf", "anchor": "baseline"},
         {"anchor": "middle", "size": 0, "bold": -1, "outline_width": 0}),
        ("rotate_layer", cel | {"angle": 270}, {"angle": 45}),
        ("draw_line_at", cel | {"x1": 0, "y1": 0, "x2": 1, "y2": 1}, {"thickness": 0}),
        ("draw_pixels_at", cel | {"pixels": [pixel]}, {"pixels": []}),
        ("draw_on_tile", {"layer_name": "tiles", "tile_index": 1, "pixels": [pixel]}, {"pixels": []}),
        ("set_tiles", cel | {"tiles": [tile]}, {"tiles": []}),
        ("draw_nine_slice_panel", rect | {"slice_name": "panel"}, {"slice_name": ""}),
        ("export_spritesheet", {"output_filename": "sheet.png", "padding": 0}, {"padding": -1}),
    ]:
        card, = search(name, detail="call")["data"]["tools"]
        assert card["name"] == name and card["invocation"] == "call_tool"
        schema = Draft202012Validator(card["inputSchema"])
        arguments = valid | {"filename": missing}
        schema.validate(arguments)
        accepted = call(*discovery_session, "call_tool", {"name": name, "arguments": arguments})
        _assert_tool_error(accepted, missing)
        for field, value in invalid.items():
            rejected = arguments | {field: value}
            assert not schema.is_valid(rejected), (name, rejected)
            reply = call(*discovery_session, "call_tool", {"name": name, "arguments": rejected})
            _assert_tool_error(reply, field)


def test_export_exclusions_before_project_lookup(search, discovery_session, tmp_path):
    missing = str(tmp_path / "missing.aseprite")
    texture = {"filename": missing, "output_filename": "strip.png"}
    gif = {"filename": missing, "targets": [{"slice_name": "ink", "output_filename": "ink.gif"}]}
    for name, base, selector, message in [
        ("export_minecraft_texture", texture, "frame_index", "Select either frame_index or tag_name"),
        ("export_animation_gifs", gif, "start_frame", "Choose either tag_name or start_frame"),
        ("export_animation_gifs", gif, "end_frame", "Choose either tag_name or end_frame"),
    ]:
        card, = search(name, detail="call")["data"]["tools"]
        for field in ("tag_name", selector):
            assert message in card["inputSchema"]["properties"][field]["description"]
        conflict = base | {"tag_name": "walk", selector: 1}
        reply = call(*discovery_session, "call_tool", {"name": name, "arguments": conflict})
        _assert_tool_error(reply, message)

    for name, arguments, diagnostic in [
        ("export_minecraft_texture", texture | {"frame_index": 1, "tag_name": ""}, missing),
        ("export_animation_gifs", gif | {"tag_name": "", "start_frame": 1, "end_frame": 2}, missing),
        ("export_animation_gifs", gif | {"start_frame": 1}, "Provide both start_frame and end_frame"),
    ]:
        reply = call(*discovery_session, "call_tool", {"name": name, "arguments": arguments})
        _assert_tool_error(reply, diagnostic)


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
        ("draw_sprite_maps", {"maps": [{"layer_name": "ink", "frame_index": 1, "rows": ["A"]}],
                              "review": {"frame_index": 1, "preview_scale": 13}}, "review.preview_scale"),
    ]:
        reply = call(send, receive, tool, arguments)
        error = reply["content"][0]["text"]
        assert reply["isError"] and location in error and "write_status=not_started" in error
        assert '"preview_scale": 8' in error and '"preview_scale": "auto"' in error
        structured = reply["structuredContent"]
        assert structured["write_status"] == "not_started"
        assert structured["stage"] == "validation"
        assert structured["tool"] == tool
        assert any(issue["field"] == location for issue in structured["issues"])

    frame_scale = schemas["review_frame"]["inputSchema"]["properties"]["preview_scale"]
    assert "1-8" in frame_scale["description"] and "review_contact_sheet" in frame_scale["description"]
    assert "2000px" in frame_scale["description"] and "1048576px" in frame_scale["description"]
    for name in ("draw_sprite_maps", "run_lua_script"):
        assert schemas[name]["inputSchema"]["properties"]["review"]["properties"]["preview_scale"] == frame_scale

    deep_group = {
        "filename": str(tmp_path / "nested.aseprite"),
        "width": 8,
        "height": 8,
        "layer_groups": [{"name": "root", "groups": [{"name": "child", "groups": [{"name": "grand", "unknown": True}]}]}],
    }
    for name, arguments, diagnostic in [
        ("search_tools", {"limit": 0}, "limit"),
        ("create_canvas", deep_group, "unknown"),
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
        _assert_tool_error(result, diagnostic)

    err = call(send, receive, "draw_sprite_maps", {
        "filename": missing_project,
        "frame_index": 1,
        "maps": [{"layer_name": "base", "rows": ["A"]}],
        "palette": {"A": "#ff0000"},
    })
    assert err["isError"] is True
    assert "create_canvas (step 1)" in err["content"][0]["text"]

    # Missing frame_index across many maps collapses into one readable error when no top-level default is supplied.
    existing_dummy = tmp_path / "dummy.aseprite"
    existing_dummy.write_bytes(b"placeholder")
    missing_frames = call(send, receive, "draw_sprite_maps", {
        "filename": str(existing_dummy),
        "palette": {"A": "#ff0000"},
        "maps": [{"layer_name": "base", "rows": ["A"]} for _ in range(10)],
    })
    assert missing_frames["isError"] is True
    assert "Missing frame_index for 10 map(s)" in missing_frames["content"][0]["text"]
    assert "+2 more" in missing_frames["content"][0]["text"]

    partial = call(send, receive, "draw_sprite_maps", {
        "filename": str(existing_dummy), "palette": {"A": "#ff0000"},
        "maps": [{"layer_name": "base", "frame_index": 1, "rows": ["A"]}, {"layer_name": "top", "rows": ["A"]}],
    })
    message = partial["content"][0]["text"]
    assert partial["isError"] and "maps[1]" in message and "maps[0]" not in message

    missing_ref_err = call(send, receive, "review_frame", {"filename": missing_png, "frame_index": 1})
    assert missing_ref_err["isError"] is True
    assert "Image file not found" in missing_ref_err["content"][0]["text"]
    assert "create_canvas (step 1)" in missing_ref_err["content"][0]["text"]

    # Utility and external raster tools execute over stdio without Aseprite.
    error = call(send, receive, "measure_text", {"text": "A", "font": bitmap_font}, expect_error=True)
    assert error["code"] == -32602 and "call_tool" in error["message"]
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


def test_model_contracts_and_followable_custom_uvs(search, discovery_session, tmp_path):
    create, = search("create_minecraft_model", detail="full")["data"]["tools"]
    update, = search("update_minecraft_model", detail="full")["data"]["tools"]
    review, = search("review_minecraft_model", detail="full")["data"]["tools"]
    export, = search("export_minecraft_model", detail="full")["data"]["tools"]
    assert create["invocation"] == "call_tool" and create["inputSchema"]["required"] == ["filename"]
    assert create["exclusive_constraints"] == [["preset", "elements", "model_path"]]
    assert update["invocation"] == "call_tool" and not update["inputSchema"].get("required")
    assert update["exclusive_constraints"] == [["preset", "elements", "model_path"]]
    assert search("创建模型")["data"]["tools"][0]["name"] == "create_minecraft_model"
    assert search("更新模型")["data"]["tools"][0]["name"] == "update_minecraft_model"
    assert review["invocation"] == "call_tool" and not review["inputSchema"].get("required")
    assert "model_args" not in json.dumps(review["outputSchema"])
    assert set(export["inputSchema"]["required"]) == {"block_id", "output_directory"}
    assert review["exclusive_constraints"] == [["preset", "elements", "model_path"]]
    assert export["exclusive_constraints"] == [["preset", "elements"]]

    def invoke(**args):
        return call(*discovery_session, "call_tool", {"name": review["name"], "arguments": args})

    for args, hint in [
        ({"elements": [{}], "preset": "pane"}, "Choose at most one"),
        ({"preset": "slab", "model_path": str(tmp_path / "m.json")}, "Choose at most one"),
        ({"resource_roots": [str(tmp_path)]}, "resource_roots requires model_path"),
        ({"texture_size": 64}, "project slices or PNGs"),
        ({"elements": [{"from": [-17, 2, 3]}]}, "from"),
        ({"elements": [{"to": [0, 0, 2]}]}, "positive dimensions"),
        ({"elements": [{"faces": {"up": {"rotation": False}}}]}, "rotation"),
        ({"elements": [{"faces": {"top": {}}}]}, "faces"),
        ({"elements": [{"texture": "../bad"}]}, "texture"),
        ({"elements": [{"rotation": {"x": 45, "y": 45}}]}, "1.21.11"),
        ({"textures": {"all": {"force_translucent": True}}}, "26.1"),
        ({"textures": {"other": {}}}, "Unused textures"),
    ]:
        _assert_tool_error(invoke(**args), hint)

    export_bad = call(*discovery_session, "call_tool", {
        "name": export["name"],
        "arguments": {"block_id": "demo:box", "output_directory": str(tmp_path), "texture_size": 64},
    })
    _assert_tool_error(export_bad, "project slices or PNGs")

    source = tmp_path / "trellis.png"
    image = Image.new("RGBA", (4, 4), "red")
    image.putpixel((0, 0), (0, 0, 0, 0))
    image.save(source)
    elements = [{"from": [1, 0, 7], "to": [15, 16, 9], "faces": {"up": None, "north": {"rotation": 90}}}]
    textures = {"all": {"render_layer": "solid"}}
    reply = invoke(filename=str(source), elements=elements, textures=textures, uv_mode="auto_size", uv_overlay=True)
    assert not reply["isError"], reply
    # Verify call_tool forwards standard MCP ImageContent blocks for extension review tools.
    image_blocks = reply["content"][1:]
    assert len(image_blocks) == 2
    assert all(block["type"] == "image" and block["mimeType"] == "image/png" and block["data"] for block in image_blocks)
    payload = reply["structuredContent"]
    validate(payload, review["outputSchema"])
    assert "model_args" not in payload["data"]
    assert payload["data"]["detected_render_layer"] == "cutout"
    assert payload["data"]["diagnostics"][0]["code"] == "render_layer_mismatch"
    assert [p["kind"] for p in payload["data"]["previews"]] == ["views", "uv_overlay"]
    assert payload["data"]["uv_mappings"]["all"]["width"] == 4
    north = next(face for face in payload["data"]["uv_mappings"]["all"]["faces"] if face["direction"] == "north")
    assert north["uv"] == [0, 0, 16, 14]
    assert north["texel_aspect_ratio"] == 1
    inspect, again, publish = payload["next"]
    assert inspect["tool"] == "review_frame"
    assert again["args"]["arguments"]["elements"] == elements
    assert again["args"]["arguments"]["uv_overlay"] is True
    handoff = publish["args"]
    assert handoff["name"] == export["name"]
    assert handoff["arguments"]["textures"] == textures and handoff["arguments"]["uv_mode"] == "auto_size"
    handoff["arguments"].update(block_id="test:trellis", output_directory=str(tmp_path / "pack"))
    result = call(*discovery_session, "call_tool", handoff)
    assert not result["isError"], result
    validate(result["structuredContent"], export["outputSchema"])
    assert result["structuredContent"]["data"]["dry_run"]


def test_model_review_keeps_png_override_separate_from_json_source(discovery_session, tmp_path):
    model_path = tmp_path / "sign.json"
    model_path.write_text(json.dumps({
        "textures": {"main": "demo:block/sign", "plate": "#main"},
        "elements": [{"from": [0, 0, 7], "to": [16, 8, 9], "faces": {"north": {"texture": "#plate"}}}],
    }), encoding="utf-8")
    png = tmp_path / "replacement.png"
    Image.new("RGBA", (16, 16), (100, 100, 100, 128)).save(png)
    textures = {"plate": {"png_path": str(png), "render_layer": "solid"}}
    reply = call(*discovery_session, "call_tool", {
        "name": "review_minecraft_model",
        "arguments": {"model_path": str(model_path), "textures": textures, "views": ["north"], "bare": True},
    })
    assert not reply["isError"], reply
    inspect, again = reply["structuredContent"]["next"]
    assert inspect["args"]["filename"] == str(png)
    replay = again["args"]["arguments"]
    assert "filename" not in replay
    assert replay["model_path"] == str(model_path) and replay["textures"] == textures
    assert replay["bare"] and replay["views"] == ["north"]


def test_pure_png_export_tools_share_png_encoding_contract(search, discovery_session):
    pure_png = (
        "export_frame", "export_minecraft_texture", "export_slices_to_minecraft",
        "export_minecraft_gui_sprites", "export_atlas", "export_spritesheet",
        "export_layers", "export_group_sprites",
        "export_static_textures", "export_minecraft_block", "export_minecraft_plant", "export_minecraft_model",
    )
    excluded = ("export_sprite", "export_tag", "export_animation_gifs", "copy_sprite", "export_slice_project")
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


def test_optional_layers_and_quality_constraints(search, discovery_session):
    for name, key in [
        ("add_layer", "group"), ("add_group", "parent_group"), ("duplicate_layer", "group"),
        ("quantize_to_palette", "layer_name"), ("get_sprite_map", "layer_name"),
    ]:
        definition, = search(query=name, detail="call")["data"]["tools"]
        field = definition["inputSchema"]["properties"][key]
        assert field["default"] is None
        assert any(option.get("type") == "null" for option in field["anyOf"])

    for name, args, key in [
        ("inspect_pixel_quality", {"checks": ["alpha", "alpha"]}, "checks"),
        ("inspect_pixel_quality", {"checks": ["symmetry"], "symmetry_axis": {
            "orientation": "vertical", "coordinate": 1.25,
        }}, "coordinate"),
        ("export_static_textures", {"output_directory": "out", "filenames": ["../escape.png"]}, "filenames"),
    ]:
        reply = call(*discovery_session, "call_tool", {"name": name, "arguments": args})
        assert reply["isError"] and key in reply["content"][0]["text"]
        assert reply["structuredContent"]["write_status"] == "not_started"


def test_core_and_extension_error_parity_over_stdio(discovery_session, tmp_path):
    for tool_name, arguments, expected_tool, expected_code in [
        ("review_frame", {"unknown": 1}, "review_frame", "unknown_argument"),
        ("generate_color_ramp", {"base_color": "#abc", "hue_shift_degrees": float("nan")}, "generate_color_ramp", "non_finite_number"),
        ("call_tool", {"name": "inspect_pixel_quality", "arguments": {"unknown": 1}}, "inspect_pixel_quality", "unknown_argument"),
        ("call_tool", {"name": "inspect_pixel_quality", "arguments": {"sample_limit": float("nan")}}, "inspect_pixel_quality", "non_finite_number"),
        ("call_tool", {"name": "inspect_pixel_quality", "arguments": {}, "extra": 1}, "call_tool", "unknown_argument"),
        ("call_tool", {"name": "list_palette_presets", "arguments": "{}"}, "call_tool", "dict_type"),
    ]:
        reply = call(*discovery_session, tool_name, arguments)
        assert reply["isError"] is True, reply
        text = reply["content"][0]["text"]
        assert text.count("Error executing tool") == 1
        assert f"Error executing tool {expected_tool}:" in text
        assert "call_tool →" not in text
        structured = reply["structuredContent"]
        assert structured["write_status"] == "not_started"
        assert structured["stage"] == "validation"
        assert structured["tool"] == expected_tool
        assert any(issue["code"] == expected_code for issue in structured["issues"])

    missing = str(tmp_path / "missing_parity.png")
    for tool_name, arguments, expected_tool in [
        ("review_frame", {"filename": missing, "frame_index": 1}, "review_frame"),
        ("call_tool", {"name": "inspect_pixel_quality", "arguments": {"filename": missing}}, "inspect_pixel_quality"),
    ]:
        reply = call(*discovery_session, tool_name, arguments)
        assert reply["isError"] is True, reply
        text = reply["content"][0]["text"]
        assert text.count("Error executing tool") == 1
        assert f"Error executing tool {expected_tool}:" in text
        assert "call_tool →" not in text
        assert "structuredContent" not in reply
