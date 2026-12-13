"""Exercise discovery through the same stdio interface used by MCP clients."""

import json
from statistics import median

import pytest

from support import call, connected_server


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
    "inspect_pixel_quality", "get_composite_pixel", "get_pixel_color",
}


@pytest.fixture(scope="module")
def search():
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-discovery"}) as (send, receive):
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

        yield lookup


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
    for query, expected in [
        ("九宫格", panels), ("Minecraft UI 九宫格", panels), ("nine slice", panels),
        ("PNG 预览", {"review_frame", "export_frame"}),
        ("PNG preview", {"review_frame", "export_frame"}),
        ("描边", {"outline_cel", "outline_native"}), ("outline", {"outline_cel", "outline_native"}),
    ]:
        page = search(query)["data"]
        assert page["match_kind"] == "ambiguous", (query, page)
        choices = {item["name"]: item for item in page["tools"]}
        assert expected <= choices.keys(), query
        assert all(choices[name]["distinction"] for name in expected)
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


def test_call_contracts_and_choices(search):
    rules = {
        "review_contact_sheet": ([["filenames", "frame_indices", "slice_names"]], [["filenames", "filename"]]),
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


def test_short_contract_size_and_input_fidelity(search):
    def size(payload):
        return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    savings = {}
    for name in ("review_frame", "draw_sprite_maps", "inspect_pixel_quality", "export_minecraft_gui_sprites"):
        short = search(name, detail="call", limit=1)
        full = search(name, detail="full", limit=1)
        contract, = short["data"]["tools"]
        complete, = full["data"]["tools"]
        assert "outputSchema" not in contract and "examples" not in contract
        assert contract["example"] == complete["examples"][0]
        assert contract["inputSchema"] == complete["inputSchema"]
        assert complete["outputSchema"] and short["next"] == full["next"] == []
        savings[name] = 1 - size(short) / size(full)
    assert median(savings.values()) >= 0.35, savings
