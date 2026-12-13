"""Discover tools, author a project and deliver its pixels through real MCP."""
from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

from PIL import Image
from jsonschema import validate

from support import FIXTURE_GLYPHS, REPO_ROOT, RESPONSE_TIMEOUT_SECONDS, call, connected_server, frame_image

PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"


def _read_response(server: subprocess.Popen[str]) -> dict:
    lines = queue.Queue()
    threading.Thread(
        target=lambda: lines.put(server.stdout.readline()), daemon=True
    ).start()
    line = lines.get(timeout=RESPONSE_TIMEOUT_SECONDS)
    assert line, "stdio server closed before replying"
    return json.loads(line)


def test_specimen_box_layer_review_edit_and_static_delivery(tmp_path):
    project = tmp_path / "specimen_box.aseprite"
    resources = tmp_path / "resources"
    finished = resources / "specimen_box.png"
    layers = ["wood_body", "brass_hardware", "cat_clasp", "outline"]
    request = {"filename": str(project), "frame_index": 1, "layer_names": [[name] for name in layers]}
    with connected_server() as (send, receive):
        send("tools/list", {}, 20)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(20)["tools"]}

        def invoke(tool_name, **arguments):
            result = call(send, receive, tool_name, arguments)
            assert not result["isError"], result
            data = result["structuredContent"]
            validate(data, schemas[tool_name])
            assert data == json.loads(result["content"][0]["text"])
            return data["data"], result["content"][1:]

        listing, _ = invoke("search_tools", query="审阅")
        assert listing["tools"][0]["name"] == "review_frame"
        definition, _ = invoke("search_tools", query="review_frame", detail="full", limit=1)
        assert "layer_names" in definition["tools"][0]["inputSchema"]["properties"]
        invoke("create_canvas", filename=str(project), width=16, height=16, initial_layers=layers)
        invoke("draw_sprite_maps", palette={"W": "#854c30", "B": "#fabc66", "C": "#f4f4f4", "O": "#201517"}, maps=[
            {"layer_name": [layers[0]], "frame_index": 1, "x": 4, "y": 4, "rows": ["WW"]},
            {"layer_name": [layers[1]], "frame_index": 1, "x": 4, "y": 4, "rows": ["B"]},
            {"layer_name": [layers[2]], "frame_index": 1, "x": 7, "y": 7, "rows": ["C"]},
            {"layer_name": [layers[3]], "frame_index": 1, "x": 1, "y": 1, "rows": ["O"]},
        ])
        stats, _ = invoke("get_color_stats", frame_index=1)
        assert stats["unique_colors"] == 4
        first, blocks = invoke("review_frame", **request, preview_mode="both")
        assert [entry["layer_name"] for entry in first["cels"]] == request["layer_names"]
        assert first["cel"] is None and first["changes"] is None and first["snapshot_id"]
        assert len(blocks) == len(first["previews"]) == len(layers) + 1
        for item, block in zip(first["previews"], blocks, strict=True):
            assert b64decode(block["data"]) == Path(item["png"]).read_bytes()
        edits = []
        for index, colour in ((0, "#af6f45"), (2, "#e0b0af")):
            edit = first["cels"][index]["edit"]
            character, = edit["palette"]
            edits.append(edit | {"palette": {character: colour}})
        invoke("draw_sprite_maps", maps=edits)
        baseline = {"before_id": first["snapshot_id"]}
        invoke("add_layer", filename=str(project), layer_name="unrecorded")
        for overrides, fragments in [
            ({"frame_index": 2}, ("same absolute filename and frame",)),
            ({"region": {"width": 4, "height": 4}}, ("same region", "baseline region=")),
            ({"layer_names": [["unrecorded"]]}, ("same layer path", "wood_body", "unrecorded")),
        ]:
            rejected = call(send, receive, "review_frame", request | baseline | overrides)
            assert rejected["isError"] and all(part in rejected["content"][0]["text"] for part in fragments), rejected
        composite_only, _ = invoke("review_frame", filename=str(project), frame_index=1, grid_mode="none", **baseline)
        assert composite_only["map"] is None and composite_only["map_unavailable"] == "omitted"
        assert composite_only["changes"] == {
            "composite": {"changed_pixels": 2, "changed_bounds": {"x": 5, "y": 4, "width": 3, "height": 4}},
            "cel": None,
        }
        reordered, _ = invoke("review_frame", filename=str(project), frame_index=1,
                              layer_names=request["layer_names"][::-1], grid_mode="composite", **baseline)
        assert [entry["layer_name"] for entry in reordered["changes"]["cels"]] == request["layer_names"][::-1]
        assert all(entry["status"] == "omitted" and entry["edit"] is None for entry in reordered["cels"])
        subset, _ = invoke("review_frame", filename=str(project), frame_index=1,
                           layer_name=[layers[0]], **baseline)
        assert subset["changes"]["cel"] == {"changed_pixels": 2, "changed_bounds": {"x": 4, "y": 4, "width": 2, "height": 1}}
        changed, _ = invoke("review_frame", **request, **baseline)
        unchanged = {"changed_pixels": 0, "changed_bounds": None}
        assert changed["changes"] == {
            "composite": {"changed_pixels": 2, "changed_bounds": {"x": 5, "y": 4, "width": 3, "height": 4}},
            "cel": None,
            "cels": [
                {"layer_name": [layers[0]], "change": {"changed_pixels": 2, "changed_bounds": {"x": 4, "y": 4, "width": 2, "height": 1}}},
                {"layer_name": [layers[1]], "change": unchanged},
                {"layer_name": [layers[2]], "change": {"changed_pixels": 1, "changed_bounds": {"x": 7, "y": 7, "width": 1, "height": 1}}},
                {"layer_name": [layers[3]], "change": unchanged},
            ],
        }
        assert invoke("review_frame", **request, **baseline)[0]["changes"] == changed["changes"]
        delivery, _ = invoke("call_tool", name="export_minecraft_texture", arguments=dict(output_filename=str(finished)))
        assert delivery["mcmeta"] is None and list(resources.iterdir()) == [finished]
        with Image.open(finished) as image:
            assert image.size == (16, 16)
            assert image.convert("RGBA").tobytes() == frame_image(str(project), 1, tmp_path).tobytes()
    assert not any(Path(item["png"]).exists() for item in first["previews"] + changed["previews"])
    assert not Path(delivery["preview_png"]).exists()

    with connected_server() as (send, receive):
        expired = call(send, receive, "review_frame", request | baseline)
        assert expired["isError"] and "Review the same target again" in expired["content"][0]["text"]


def test_stored_palette_and_visible_rgb_usage_over_stdio(tmp_path):
    project = tmp_path / "colors.aseprite"
    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            result = call(send, receive, tool_name, arguments)
            assert not result["isError"], result
            return result["structuredContent"]

        invoke("create_canvas", filename=str(project), width=16, height=16, initial_layers=["ink"])
        invoke("draw_sprite_maps", maps=[{
            "layer_name": "ink", "frame_index": 1,
            "rows": ["ABC"], "palette": {"A": "#000", "B": "#abc8", "C": "#f80"},
        }])
        original = project.read_bytes()
        stored = invoke("get_palette")
        assert stored["data"] == ["#000000"] and "get_color_stats" in stored["summary"]
        stats = invoke("get_color_stats", top=3)["data"]
        assert stats["unique_colors"] == stats["opaque_pixels"] == 3
        assert {entry["color"]: entry["count"] for entry in stats["top_colors"]} == {
            "#000000": 1, "#AABBCC": 1, "#FF8800": 1,
        }
        assert project.read_bytes() == original
        ordered = ["#ABCDEF", "#012345", "#000000"]
        invoke("set_palette", colors=ordered)
        assert invoke("get_palette")["data"] == ordered
        invoke("add_frames", count=1)
        invoke("draw_sprite_maps", maps=[{
            "layer_name": "ink", "frame_index": 2, "rows": ["C"], "palette": {"C": "#f80"},
        }])
        invoke("call_tool", name="quantize_to_palette", arguments={"start_frame": 2, "end_frame": 0})
        second = invoke("get_sprite_map", layer_name="ink", frame_index=2, x=0, y=0, width=1, height=1)
        assert list(second["data"]["palette"].values()) == ["#abcdef"]



def test_server_discover_then_tools_list_over_stdio():
    client_meta = {
        PROTOCOL_VERSION_META_KEY: "2026-07-28",
        CLIENT_INFO_META_KEY: {"name": "protocol-test", "version": "1"},
        CLIENT_CAPABILITIES_META_KEY: {},
    }
    env = dict(os.environ)
    env["PYTHONPATH"] = REPO_ROOT
    server = subprocess.Popen(
        [sys.executable, "-m", "aseprite_mcp"],
        cwd=REPO_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    )
    try:
        server.stdin.write(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "server/discover",
            "params": {"_meta": client_meta},
        }) + "\n")
        server.stdin.flush()
        discover_response = _read_response(server)
        assert discover_response["id"] == 1

        server.stdin.write(json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {"_meta": client_meta},
        }) + "\n")
        server.stdin.flush()
        tools_response = _read_response(server)
        assert tools_response["id"] == 2

        discover = discover_response["result"]
        assert "2026-07-28" in discover["supportedVersions"]
        assert discover["resultType"] == "complete"
        assert "tools" in discover["capabilities"]

        tool_names = {tool["name"] for tool in tools_response["result"]["tools"]}
        assert "create_canvas" in tool_names

        server.stdin.close()
        assert server.wait(timeout=RESPONSE_TIMEOUT_SECONDS) == 0
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()


def test_core_je_delivery_and_extension_edit_in_one_session(tmp_path, bitmap_font):
    source, output = tmp_path / "贴图.aseprite", tmp_path / "贴图.png"
    palette = {"A": "#1234567f", "B": "#00ff00", "C": "#0000ff"}
    with connected_server() as (send, receive):
        output_schemas = {}
        def invoke(tool_name, **arguments):
            result = call(send, receive, tool_name, arguments)
            assert result["isError"] is False, result
            if tool_name == "call_tool" and arguments["name"] in output_schemas:
                schema_name = arguments["name"]
            else:
                schema_name = tool_name
            validate(result["structuredContent"], output_schemas[schema_name])
            data = result["structuredContent"]["data"]
            if tool_name == "search_tools":
                output_schemas.update((tool["name"], tool["outputSchema"]) for tool in data["tools"])
            return data

        send("tools/list", {}, 10)
        initial_tools = receive(10)
        output_schemas.update((tool["name"], tool["outputSchema"]) for tool in initial_tools["tools"])
        invoke("create_canvas", width=16, height=16, filename=str(source))
        invoke("add_group", group_name="art")
        invoke("add_layer", layer_name="ink", group="art")
        invoke("draw_sprite_maps", maps=[
            {"layer_name": ["art", "ink"], "frame_index": 1, "rows": ["AB.", "..A"], "palette": palette},
            {"layer_name": "hidden", "frame_index": 1, "x": 15, "y": 15, "rows": ["M"], "palette": {"M": "#ff00ff"}},
        ])
        read_arguments = {"layer_name": "art/ink", "frame_index": 1, "x": 0, "y": 0, "width": 3, "height": 2, "palette": palette}
        first = invoke("get_sprite_map", **read_arguments)
        assert first["rows"] == ["AB.", "..A"]
        assert first["lossy"] is False
        assert first["palette"]["A"].lower() == "#1234567f"
        invoke("search_tools", query="validate_scene", detail="full", limit=1)
        validation = invoke("call_tool", name="validate_scene", arguments={"required_layers": [["art", "ink"]]})
        assert validation["missing_layers"] == [] and validation["missing_cels"] == []
        invoke("set_layer_visibility", layer_name="hidden", visible=False)
        assert invoke("call_tool", name="copy_frame", arguments=dict(source_frame=1))["frame"] == 2
        invoke("draw_sprite_maps", maps=[{
            "layer_name": "art/ink", "frame_index": 2, "x": 1, "y": 0,
            "rows": [".C"], "palette": palette, "erase_transparent": True,
        }])
        assert invoke("get_sprite_map", **read_arguments)["rows"] == ["AB.", "..A"]
        assert invoke("get_sprite_map", **(read_arguments | {"frame_index": 2}))["rows"] == ["A.C", "..A"]
        reviewed = invoke("review_frame", frame_index=2)
        assert reviewed["map"]["source"] == "composite"
        assert reviewed["preview_lifetime"] == "session"
        frame_preview = Path(reviewed["preview_png"])
        with Image.open(frame_preview) as image:
            assert image.size == (128, 128)
            assert image.convert("RGBA").getpixel((16, 0)) == (0, 0, 255, 255)
        hidden = invoke("call_tool", name="get_pixels_rect", arguments=dict(layer_name="hidden", frame_index=2, x=15, y=15, width=1, height=1))
        assert (hidden[0]["r"], hidden[0]["b"], hidden[0]["a"]) == (255, 255, 255)

        definition = invoke("search_tools", query="draw_text", category="text", detail="full", limit=1)["tools"][0]
        assert definition["name"] == "draw_text"
        invoke("call_tool", name="draw_text", arguments={
            "text": "A", "font": bitmap_font, "x": 8, "y": 1,
            "layer_name": "label", "frame_index": 2, "color": "#ffcc00",
        })
        text_pixels = invoke("call_tool", name="get_pixels_rect", arguments=dict(layer_name="label", frame_index=2, x=8, y=1, width=4, height=6))
        assert [(p["r"], p["g"], p["b"], p["a"]) for p in text_pixels] == [
            (255, 204, 0, 255) if cell == "#" else (0, 0, 0, 0)
            for row in FIXTURE_GLYPHS["A"] for cell in row
        ]
        invoke("call_tool", name="set_frame_durations", arguments={"frames": [
            {"frame_index": 1, "duration_ms": 100}, {"frame_index": 2, "duration_ms": 150},
        ]})
        invoke("set_tag", name="loop", from_frame=1, to_frame=2, direction="reverse")
        before_export = source.read_bytes()
        artifacts = invoke("call_tool", name="export_minecraft_texture", arguments=dict(output_filename=str(output), tag_name="loop"))
        assert source.read_bytes() == before_export
        assert [frame["source_frame"] for frame in artifacts["frames"]] == [1, 2]
        metadata = json.loads(Path(artifacts["mcmeta"]).read_text())
        assert metadata == {"animation": {"width": 16, "height": 16, "interpolate": False,
                                           "frames": [{"index": 1, "time": 3}, {"index": 0, "time": 2}]}}
        expected = Image.new("RGBA", (16, 32))
        for offset in (0, 16):
            expected.putpixel((0, offset), (18, 52, 86, 127))
            expected.putpixel((2, offset + 1), (18, 52, 86, 127))
        expected.putpixel((1, 0), (0, 255, 0, 255))
        expected.putpixel((2, 16), (0, 0, 255, 255))
        for y, row in enumerate(FIXTURE_GLYPHS["A"]):
            for x, cell in enumerate(row):
                if cell == "#":
                    expected.putpixel((8 + x, 17 + y), (255, 204, 0, 255))
        with Image.open(output) as png:
            assert png.size == (16, 32)
            assert png.convert("RGBA").tobytes() == expected.tobytes()
        preview = Path(artifacts["preview_png"])
        with Image.open(preview) as png:
            assert png.size == (128, 256)
            assert png.convert("RGBA").tobytes() == expected.resize((128, 256), Image.Resampling.NEAREST).tobytes()
        send("tools/list", {}, 11)
        assert receive(11) == initial_tools
    assert not preview.exists()
    assert not frame_preview.exists()
    assert source.exists() and output.exists() and Path(artifacts["mcmeta"]).exists()


def test_native_texture_review_edit_and_recheck(tmp_path):
    source = str(tmp_path / "texture.aseprite")
    output = str(tmp_path / "texture.png")
    with connected_server() as (send, receive):
        send("tools/list", {}, 10)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(10)["tools"]}

        def invoke(tool_name, **arguments):
            reply = call(send, receive, tool_name, arguments)
            assert not reply["isError"], reply
            validate(reply["structuredContent"], schemas[tool_name])
            assert json.loads(reply["content"][0]["text"]) == reply["structuredContent"]
            return reply

        for query, expected in [
            ("审阅", {"review_frame"}),
            ("找一个绘制工具", {"draw_sprite_maps"}),
            ("修改", {"draw_sprite_maps"}),
            ("复核", {"review_frame"}),
            ("绘制 审阅 修改 复核", {"draw_sprite_maps", "review_frame"}),
        ]:
            results = invoke("search_tools", query=query)["structuredContent"]["data"]["tools"]
            assert {tool["name"] for tool in results} == expected

        invoke("create_canvas", filename=source, width=16, height=16)
        invoke("draw_sprite_maps", maps=[
            {"layer_name": "base", "frame_index": 1, "x": 4, "y": 5,
             "rows": ["AAA", "AAA"], "palette": {"A": "#553322"}},
            {"layer_name": ["top/ink"], "frame_index": 1, "x": 4, "y": 5,
             "rows": ["BB", ".B"], "palette": {"B": "#ffddaa"}},
        ])
        request = {"filename": source, "frame_index": 1, "layer_name": ["top/ink"],
                   "region": {"x": 5, "y": 5, "width": 2, "height": 2}}
        baseline_reply = invoke("review_frame", **request)
        baseline = baseline_reply["structuredContent"]["data"]
        image_block, = baseline_reply["content"][1:]
        assert image_block["type"] == "image" and image_block["mimeType"] == "image/png"
        inline_png = b64decode(image_block["data"], validate=True)
        first_preview = Path(baseline["preview_png"])
        assert inline_png == first_preview.read_bytes()
        with Image.open(BytesIO(inline_png)) as image:
            assert image.size == (16, 16)
            assert image.convert("RGBA").getpixel((0, 0)) == (255, 221, 170, 255)

        snapshot = {key: baseline[key] for key in ("filename", "frame", "region", "map", "cel")}
        edit = baseline["cel"]["edit"].copy()
        edit["rows"] = ["..", edit["rows"][1]]
        patch = baseline_reply["structuredContent"]["next"][0]
        assert patch["tool"] == "draw_sprite_maps" and patch["missing_args"] == ["maps"]
        assert "maps=[cel.edit]" in patch["when"]
        patched = invoke(patch["tool"], **patch["args"], maps=[edit])["structuredContent"]
        inline = patched["next"][0]["args"]["review"]
        assert inline["region"] == request["region"] and inline["layer_name"] == request["layer_name"]
        assert inline["before_id"] == patched["data"]["review"]["snapshot_id"]
        assert patched["data"]["review"]["changes"]["cel"]["changed_pixels"] == 1
        saved = Path(source).read_bytes()
        checked = invoke("review_frame", before=snapshot, **request)["structuredContent"]["data"]
        assert Path(source).read_bytes() == saved
        delta = {"changed_pixels": 1, "changed_bounds": {"x": 5, "y": 5, "width": 1, "height": 1}}
        assert checked["changes"] == {"composite": delta, "cel": delta}
        delivery = invoke("call_tool", name="export_minecraft_texture", arguments=dict(output_filename=output))["structuredContent"]["data"]
        expected = Image.new("RGBA", (16, 16))
        expected.paste((85, 51, 34, 255), (4, 5, 7, 7))
        expected.putpixel((4, 5), (255, 221, 170, 255))
        expected.putpixel((5, 6), (255, 221, 170, 255))
        assert frame_image(source, 1, tmp_path).tobytes() == expected.tobytes()
        with Image.open(delivery["png"]) as image:
            assert image.convert("RGBA").tobytes() == expected.tobytes()
    assert not first_preview.exists() and not Path(checked["preview_png"]).exists()


def test_discover_and_execute_extensions_without_aseprite(bitmap_font):
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-for-discovery-test"}) as (send, receive):
        send("tools/list", {}, 1)
        initial = receive(1)
        names = {tool["name"] for tool in initial["tools"]}
        assert {"draw_sprite_maps", "get_sprite_map", "search_tools", "call_tool"} <= names
        assert "export_minecraft_texture" not in names
        assert not names.intersection({"draw_text", "measure_text", "list_text_fonts"})

        measured = call(send, receive, "call_tool", {
            "name": "measure_text", "arguments": {"text": "A", "font": bitmap_font},
        })
        assert measured["isError"] is False
        assert measured["structuredContent"]["data"]["width"] == 4
        assert measured["structuredContent"]["data"]["height"] == 5
        assert measured["structuredContent"] == json.loads(measured["content"][0]["text"])
        assert call(send, receive, "measure_text", {"text": "A", "font": bitmap_font})["isError"] is True

        result = call(send, receive, "search_tools", {"query": "DRAW_TEXT frame_index", "category": "text", "detail": "full"})
        definition = result["structuredContent"]["data"]["tools"][0]
        assert definition["name"] == "draw_text"
        schema = definition["inputSchema"]
        assert set(schema["required"]) == {"text", "x", "y", "font", "layer_name", "frame_index"}
        assert schema["properties"]["text"]["type"] == "string"
        assert schema["properties"]["frame_index"]["type"] == "integer"

        page_names, offset = [], 0
        while offset is not None:
            result = call(send, receive, "search_tools", {"category": "text", "limit": 1, "offset": offset})
            page = result["structuredContent"]["data"]
            assert page == json.loads(result["content"][0]["text"])["data"]
            page_names.extend(tool["name"] for tool in page["tools"])
            offset = page["next_offset"]
        assert page_names == ["list_text_fonts", "measure_text", "draw_text"]
        assert call(send, receive, "search_tools", {"limit": 0})["isError"] is True
        send("tools/list", {}, 2)
        assert receive(2) == initial


def test_failed_calls_preserve_project_and_allow_editing_again(tmp_path):
    source = tmp_path / "精灵" / "角色.aseprite"
    output = tmp_path / "审阅.png"
    layer_name = '画师\'s "ink"'
    with connected_server(env={"ASERITE_MCP_WORKSPACE": str(tmp_path)}) as (send, receive):
        assert call(send, receive, "get_sprite_info", {})["isError"] is True
        without_sprite = call(send, receive, "run_lua_script", {"script": 'print("无工程")'})
        assert without_sprite["isError"] is False
        assert without_sprite["structuredContent"]["data"]["stdout"].strip() == "无工程"
        assert call(send, receive, "create_canvas", {"width": 0, "height": 16, "filename": str(source)})["isError"] is True
        assert not source.exists()
        assert not call(send, receive, "create_canvas", {"width": 16, "height": 16, "filename": str(source)})["isError"]
        original = source.read_bytes()

        for name, arguments, diagnostic in [
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "missing", "frame_index": 1, "create_if_missing": False,
                "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
            }}, "Existing layers:"),
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "Layer 1", "frame_index": 999,
                "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
            }}, "1-based"),
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "Layer 1", "frame_index": 1,
                "pixels": [{"x": "0); error('injected') --", "y": 0, "color": "#ff0000"}],
            }}, "pixels.0.x"),
            ("call_tool", {"name": "draw_pixels_at", "arguments": {
                "layer_name": "missing/child", "frame_index": 1,
                "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
            }}, "not found"),
            ("get_sprite_info", {"filename": "../角色.aseprite"}, "traversal"),
            ("create_canvas", {"width": 8, "height": 8, "filename": str(source)}, "already exists"),
            ("call_tool", {"name": "create_canvas", "arguments": {}}, "create_canvas"),
            ("call_tool", {"name": "measure_text", "arguments": {}}, "measure_text"),
            ("call_tool", {"name": "measure_text", "arguments": {"text": "A", "font": "missing-font-for-test"}}, "measure_text"),
            ("run_lua_script", {"script": "local x = nil; print(x.y)"}, "attempt to index a nil value"),
        ]:
            result = call(send, receive, name, arguments)
            assert result["isError"] is True, (name, result)
            assert diagnostic in result["content"][0]["text"], result
            assert source.read_bytes() == original

        drawn = call(send, receive, "call_tool", {"name": "draw_pixels_at", "arguments": {
            "filename": "精灵/角色.aseprite", "layer_name": layer_name, "frame_index": 1,
            "pixels": [{"x": 2, "y": 3, "color": "#1234567f"}],
        }})
        assert drawn["isError"] is False, drawn
        printed = call(send, receive, "run_lua_script", {
            "script": 'local spr = app.activeSprite; print("中文:" .. spr.width .. "x" .. spr.height)',
        })
        assert printed["isError"] is False
        assert printed["structuredContent"]["data"]["stdout"].strip() == "中文:16x16"
        assert not call(send, receive, "export_frame", {
            "frame_index": 1, "output_filename": str(output), "scale": 2,
        })["isError"]
        with Image.open(output) as image:
            assert image.size == (32, 32)
            assert image.convert("RGBA").getpixel((4, 6)) == (18, 52, 86, 127)
        assert call(send, receive, "export_frame", {
            "frame_index": 999, "output_filename": str(tmp_path / "bad.png"),
        })["isError"] is True
        assert not (tmp_path / "bad.png").exists()
        assert not call(send, receive, "call_tool", {"name": "draw_pixels_at", "arguments": {
            "layer_name": layer_name, "frame_index": 1,
            "pixels": [{"x": 0, "y": 0, "color": "#ff0000"}],
        }})["isError"]
    assert source.exists()
    assert not list(source.parent.glob(".aseprite-edit-*"))
