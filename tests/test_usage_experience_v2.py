"""End-to-end tests for concurrency, palette sync, review upgrades, PNG fast paths, and bilingual discovery."""

from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import time

from PIL import Image
import pytest
from jsonschema import validate
from mcp.server.mcpserver.exceptions import ToolError

from aseprite_mcp.core import commands, editing, state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.frame_review import EditReview
from aseprite_mcp.tool_catalog import TOOL_CATALOG
from aseprite_mcp.core.frame_review import EditReview
from aseprite_mcp.tools import analysis, animation, canvas, native_fx, palette, review, script, slices, sprite_map
from support import call, connected_server, digest, failure, frame_image, payload, run


def _observe_processes(monkeypatch):
    observed = {"processes": 0, "commits": 0}
    orig_cmd = AsepriteCommand.run_command
    orig_replace = editing.os.replace

    async def counted_cmd(args):
        observed["processes"] += 1
        return await orig_cmd(args)

    def counted_replace(src, dst):
        observed["commits"] += 1
        return orig_replace(src, dst)

    monkeypatch.setattr(AsepriteCommand, "run_command", staticmethod(counted_cmd))
    monkeypatch.setattr(editing.os, "replace", counted_replace)
    return observed


def test_different_files_run_concurrently_over_stdio(tmp_path):
    """Two calls targeting distinct files must overlap in real time instead of serializing."""
    first = tmp_path / "a.aseprite"
    second = tmp_path / "b.aseprite"
    marker_a = tmp_path / "a.started"
    marker_b = tmp_path / "b.started"
    with connected_server() as (send, receive):
        assert not call(send, receive, "create_canvas", {"width": 4, "height": 4, "filename": str(first)}, 1)["isError"]
        assert not call(send, receive, "create_canvas", {"width": 4, "height": 4, "filename": str(second)}, 2)["isError"]

        def barrier_script(own_marker: Path, peer_marker: Path, r: int, g: int, b: int) -> str:
            return f'''
            local spr = app.activeSprite
            local f = io.open("{own_marker.as_posix()}", "w"); f:write("1"); f:close()
            local deadline = os.clock() + 8.0
            local seen = false
            while os.clock() < deadline do
                local p = io.open("{peer_marker.as_posix()}", "r")
                if p then p:close(); seen = true; break end
            end
            if not seen then error("Peer process did not run concurrently") end
            local cel = spr.layers[1]:cel(spr.frames[1])
            if not cel then cel = spr:newCel(spr.layers[1], spr.frames[1], Image(spr.width, spr.height, spr.colorMode), Point(0, 0)) end
            cel.image:putPixel(0, 0, app.pixelColor.rgba({r}, {g}, {b}, 255))
            spr:saveAs(spr.filename)
            print("OVERLAPPED")
            '''

        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(first), "script": barrier_script(marker_a, marker_b, 255, 0, 0),
        }}, 10)
        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(second), "script": barrier_script(marker_b, marker_a, 0, 0, 255),
        }}, 11)
        res_a = receive(10)
        res_b = receive(11)
        assert not res_a["isError"], res_a
        assert not res_b["isError"], res_b
        assert "OVERLAPPED" in res_a["structuredContent"]["data"]["stdout"]
        assert "OVERLAPPED" in res_b["structuredContent"]["data"]["stdout"]

    assert frame_image(str(first), 1, tmp_path).getpixel((0, 0)) == (255, 0, 0, 255)
    assert frame_image(str(second), 1, tmp_path).getpixel((0, 0)) == (0, 0, 255, 255)


def test_palette_merge_in_create_and_draw_uses_single_process(tmp_path, monkeypatch):
    project = tmp_path / "potion.aseprite"
    observed = _observe_processes(monkeypatch)
    colors = ["#1E1428", "#6DC2CA", "#DEEED6"]
    created = payload(run(canvas.create_canvas(
        16, 16, filename=str(project), initial_layers=["back", "liquid", "front"], palette=colors,
    )))
    assert observed["processes"] == 1 and observed["commits"] == 1
    assert payload(run(palette.get_palette(filename=str(project)))) == colors
    assert created["layer_paths"] == [layer["path"] for layer in payload(run(animation.get_sprite_info(str(project))))["layers"]]
    assert created["palette_size"] == len(colors)

    observed["processes"] = 0
    observed["commits"] = 0
    run(sprite_map.draw_sprite_maps(
        filename=str(project),
        palette={"A": "#112233", "B": "#44556680"},
        sync_palette=True,
        maps=[
            {"layer_name": "back", "frame_index": 1, "rows": ["AB"]},
            {"layer_name": "front", "frame_index": 1, "rows": [".C"], "palette": {"C": "#778899"}},
        ],
    ))
    assert observed["processes"] == 1 and observed["commits"] == 1
    assert payload(run(palette.get_palette(filename=str(project)))) == ["#112233", "#445566", "#778899"]

    layered = tmp_path / "layered.aseprite"
    observed["processes"] = 0
    run(sprite_map.create_layered_sprite(
        filename=str(layered),
        rows=["AB"],
        palette={"A": "#AA1122", "B": "#33BB44"},
        layers=[
            {"name": "base", "mapping": {"A": "A", "B": "A"}},
            {"name": "top", "mapping": {"B": "B"}},
        ],
        sync_palette=True,
    ))
    assert observed["processes"] == 1
    assert payload(run(palette.get_palette(filename=str(layered)))) == ["#AA1122", "#33BB44"]


def test_workspace_env_precedence_and_relative_project_creation(tmp_path, monkeypatch):
    preferred = tmp_path / "preferred"
    legacy = tmp_path / "legacy"
    preferred.mkdir()
    legacy.mkdir()

    # Without configured workspace, relative create_canvas is still rejected.
    monkeypatch.delenv("ASEPRITE_MCP_WORKSPACE", raising=False)
    monkeypatch.delenv("ASERITE_MCP_WORKSPACE", raising=False)
    assert "ABSOLUTE" in failure(canvas.create_canvas(8, 8, filename="rel/item.aseprite"))

    # Legacy spelling continues to work.
    monkeypatch.setenv("ASERITE_MCP_WORKSPACE", str(legacy))
    receipt_legacy = payload(run(canvas.create_canvas(8, 8, filename="sub/legacy_item.aseprite")))
    assert Path(receipt_legacy["filename"]) == legacy / "sub" / "legacy_item.aseprite"
    assert (legacy / "sub" / "legacy_item.aseprite").is_file()

    # Correct spelling takes precedence over legacy spelling.
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(preferred))
    receipt_pref = payload(run(canvas.create_canvas(8, 8, filename="sub/new_item")))
    assert Path(receipt_pref["filename"]) == preferred / "sub" / "new_item.aseprite"
    assert (preferred / "sub" / "new_item.aseprite").is_file()

    # Traversal is still blocked.
    assert "traversal" in failure(canvas.create_canvas(8, 8, filename="../escape.aseprite"))


def test_review_backgrounds_grid_stable_palette_and_persistent_preview(tmp_path):
    project = tmp_path / "catfooted.aseprite"
    saved_preview = tmp_path / "reports" / "catfooted_preview.png"
    with connected_server() as (send, receive):
        def invoke(name, **arguments):
            res = call(send, receive, name, arguments)
            assert not res["isError"], res
            return res["structuredContent"]["data"], res["content"][1:]

        invoke("create_canvas", width=4, height=4, filename=str(project), initial_layers=["aura", "body"])
        invoke("draw_sprite_maps", filename=str(project), maps=[
            {"layer_name": "aura", "frame_index": 1, "rows": ["A...", "....", "....", "...."], "palette": {"A": "#3D1A7080"}},
            {"layer_name": "body", "frame_index": 1, "rows": [".B..", "....", "....", "...."], "palette": {"B": "#FF0000"}},
        ])

        # Multi-background preview strip + grid + persistent save.
        multi, blocks = invoke(
            "review_frame",
            filename=str(project),
            frame_index=1,
            backgrounds=["#303034", "mc_slot", "checker"],
            show_grid=True,
            save_preview_to=str(saved_preview),
        )
        assert len(blocks) == 1
        assert Path(multi["saved_preview_png"]) == saved_preview
        assert saved_preview.read_bytes() == b64decode(blocks[0]["data"])
        with Image.open(saved_preview) as strip:
            assert strip.width > 3 * 32  # 3 panels + margins + rulers
            assert strip.height > 32

        # Single solid background verifies exact alpha compositing over #303034.
        hud_only, _ = invoke(
            "review_frame",
            filename=str(project),
            frame_index=1,
            backgrounds=["#303034"],
            grid_mode="none",
        )
        assert hud_only["map"] is None and hud_only["map_unavailable"] == "omitted"
        with Image.open(hud_only["preview_png"]) as img:
            assert img.size == (32, 32)
            # Pixel (0,0) is #3D1A70 with alpha 0x80 (~50.2%) over #303034 -> ~(54, 37, 82, 255)
            r, g, b, a = img.getpixel((0, 0))
            assert a == 255 and 52 <= r <= 57 and 35 <= g <= 39 and 80 <= b <= 84
            # Pixel (1,0) is opaque red #FF0000
            assert img.getpixel((8, 0)) == (255, 0, 0, 255)
            # Pixel (2,0) is fully transparent -> pure #303034
            assert img.getpixel((16, 0)) == (0x30, 0x30, 0x34, 255)

        # Stable character palette across edits when passing before_id without manual palette.
        base_review, _ = invoke("review_frame", filename=str(project), frame_index=1)
        base_palette = base_review["map"]["palette"]
        red_key = next(k for k, v in base_palette.items() if v.lower() == "#ff0000")
        # Add a brand new color (#000001 sorts before existing colors!) and verify red keeps its key.
        invoke("draw_sprite_maps", filename=str(project), maps=[{
            "layer_name": "body", "frame_index": 1, "rows": ["..C."], "palette": {"C": "#000001"},
        }])
        next_review, _ = invoke("review_frame", filename=str(project), frame_index=1, before_id=base_review["snapshot_id"])
        assert next_review["map"]["palette"][red_key].lower() == "#ff0000"
        assert "#000001" in [v.lower() for v in next_review["map"]["palette"].values()]
        assert next_review["changes"]["composite"]["changed_pixels"] == 1
        session_preview = Path(multi["preview_png"])

    # Persistent preview survives session shutdown while session preview is cleaned up.
    assert saved_preview.is_file()
    assert not session_preview.exists()


def test_frame_preview_budget_and_thumbnail_rows_over_stdio(tmp_path):
    project = tmp_path / "icon.aseprite"
    saved = tmp_path / "review.png"
    raster = tmp_path / "reference.png"
    Image.new("RGBA", (64, 32), "#12345680").save(raster)

    with connected_server() as (send, receive):
        def invoke(name, **args):
            result = call(send, receive, name, args)
            assert not result["isError"], result
            return result["structuredContent"]["data"], [
                b64decode(block["data"]) for block in result["content"] if block["type"] == "image"
            ]

        created, _ = invoke("create_canvas", filename=str(project), width=64, height=64)
        assert created["layer_paths"] == [["Layer 1"]]
        invoke("draw_sprite_maps", filename=str(project), maps=[
            {"layer_name": "Layer 1", "frame_index": 1, "rows": ["X"], "palette": {"X": "#ff0000"}},
        ])
        request = {"filename": str(project), "frame_index": 1}
        original, _ = invoke("review_frame", **request)
        for scale in (1, 4, 8):
            data, images = invoke("review_frame", **request, preview_scale=scale)
            assert data["preview_scale"] == scale
            with Image.open(BytesIO(images[0])) as image:
                assert image.size == (64 * scale, 64 * scale)

        backgrounds = ["mc_dark", "mc_slot", "light", "checker"]
        _, images = invoke("review_frame", **request, preview_scale=1, backgrounds=backgrounds)
        with Image.open(BytesIO(images[0])) as image:
            assert image.getpixel((8, 21)) == (255, 0, 0, 255)
        compact, images = invoke("review_frame", **request, preview_scale="auto",
                                 thumbnail_sizes=["native", 32, 64, 128], backgrounds=backgrounds,
                                 before_id=original["snapshot_id"], save_preview_to=str(saved))
        assert compact["preview_scale"] == 4
        assert compact["map"] == original["map"]
        assert compact["changes"]["composite"]["changed_pixels"] == 0
        assert saved.read_bytes() == images[0]
        with Image.open(BytesIO(images[0])) as image:
            assert image.size == (1064, 423)
            assert image.getpixel((104, 298)) == (255, 0, 0, 255)

        layers, images = invoke("review_frame", **request, preview_scale="auto", show_grid=True,
                                preview_mode="both", layer_names=[["Layer 1"]], backgrounds=backgrounds,
                                thumbnail_sizes=["native", 32])
        assert len(images) == 2
        assert layers["preview_scale"] == 4

        _, images = invoke("review_frame", filename=str(raster), frame_index=1, preview_scale=1,
                           thumbnail_sizes=[32], region={"x": 4, "y": 2, "width": 48, "height": 24})
        with Image.open(BytesIO(images[0])) as image:
            assert image.size == (64, 90)
            assert image.getpixel((16, 66)) == (18, 52, 86, 128)


def test_edit_review_uses_the_committed_version_and_pins_implicit_target(tmp_path):
    first, second = (tmp_path / f"{name}.aseprite" for name in ("ink", "other"))
    started, release = (tmp_path / name for name in ("started", "release"))
    with connected_server() as (send, receive):
        def invoke(name, **args):
            result = call(send, receive, name, args)
            assert not result["isError"], result
            return result["structuredContent"]["data"]

        for project in (second, first):
            invoke("create_canvas", filename=str(project), width=8, height=8, initial_layers=["ink"])
        baseline = invoke("review_frame", frame_index=1, layer_names=[["ink"]])
        send("tools/call", {"name": "run_lua_script", "arguments": {
            "filename": str(first), "auto_save": True, "review": {"frame_index": 1, "before_id": baseline["snapshot_id"]},
            "script": f'''
            local f = assert(io.open("{started.as_posix()}", "w")); f:close()
            local deadline = os.clock() + 8
            while true do
              local gate = io.open("{release.as_posix()}", "r")
              if gate then gate:close(); break end
              if os.clock() > deadline then error("Review barrier timed out") end
            end
            local s = app.activeSprite
            local img = Image(1, 1, s.colorMode)
            img:putPixel(0, 0, app.pixelColor.rgba(255, 0, 0, 255))
            s:newCel(s.layers[1], 1, img, Point(1, 2))
            print("first edit")
            ''',
        }}, 100)
        deadline = time.monotonic() + 5
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started.exists()
        send("tools/call", {"name": "draw_sprite_maps", "arguments": {
            "maps": [{"layer_name": "ink", "frame_index": 1, "x": 3, "y": 1, "rows": ["B"], "palette": {"B": "#00f"}}],
            "review": {"frame_index": 1},
        }}, 101)
        invoke("get_sprite_info", filename=str(second))
        release.touch()
        first_reply, second_reply = receive(100), receive(101)
        for result in (first_reply, second_reply):
            assert not result["isError"], result
            assert result["structuredContent"]["data"]["write_status"] == "committed"
            assert len([part for part in result["content"] if part["type"] == "image"]) == 1

        reviewed = first_reply["structuredContent"]["data"]["review"]
        assert reviewed["changes"]["composite"]["changed_bounds"] == {"x": 1, "y": 2, "width": 1, "height": 1}
        png = next(part for part in first_reply["content"] if part["type"] == "image")
        with Image.open(BytesIO(b64decode(png["data"]))) as image:
            assert image.getpixel((8, 16)) == (255, 0, 0, 255)
            assert image.getpixel((24, 8))[3] == 0
        assert second_reply["structuredContent"]["data"]["filename"] == str(first)
        assert invoke("review_frame", frame_index=1)["filename"] == str(second)
        delta = invoke("review_frame", filename=str(first), frame_index=1, before_id=reviewed["snapshot_id"])
        assert delta["changes"]["composite"]["changed_bounds"] == {"x": 3, "y": 1, "width": 1, "height": 1}


def test_edit_review_reports_saved_result_and_review_failures_separately(tmp_path):
    project, saved = tmp_path / "icon.aseprite", tmp_path / "review.png"
    with connected_server() as (send, receive):
        send("tools/list", {}, 98)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(98)["tools"] if "outputSchema" in tool}

        def invoke(name, **args):
            result = call(send, receive, name, args)
            assert not result["isError"], result
            validate(result["structuredContent"], schemas[name])
            return result["structuredContent"]["data"]

        invoke("create_canvas", filename=str(project), width=8, height=8, initial_layers=["ink", "empty"])
        options = {"frame_index": 1, "layer_names": [["ink"], ["empty"]], "save_preview_to": str(saved.with_suffix(""))}
        original = digest(project)
        rejected = call(send, receive, "run_lua_script", {
            "script": "error('unexpected execution')", "auto_save": True, "review": options | {"before_id": "missing"},
        })
        assert rejected["isError"] and "expired before_id" in rejected["content"][0]["text"]
        rolled_back = call(send, receive, "run_lua_script", {
            "script": "local s = app.activeSprite; s.layers[1].name = 'discard'; s:saveAs(s.filename); error('failure')",
            "auto_save": True, "review": options,
        })
        assert rolled_back["isError"] and digest(project) == original
        unchanged = invoke("run_lua_script", script='app.activeSprite.layers[1].name = "unsaved"; print("OK")', review=options)
        assert unchanged["write_status"] == "unchanged" and digest(project) == original
        assert {item["code"] for item in unchanged["warnings"]} == {
            "unchanged_on_disk", "transparent_composite", "transparent_cel", "missing_cel",
        }
        assert Path(unchanged["review"]["saved_preview_png"]) == saved and saved.is_file()

        seed = {"layer_name": "ink", "frame_index": 1, "rows": ["X"], "palette": {"X": "#ff0000"}}
        after_write = invoke("draw_sprite_maps", maps=[seed], review={"frame_index": 2})
        assert after_write["write_status"] == "committed"
        assert "out of range" in after_write["review"]["error"]
        assert invoke("review_frame", frame_index=1)["map"]["rows"][0][0] != "."
        no_change = invoke("draw_sprite_maps", maps=[seed | {"rows": ["."]}], review={
            "frame_index": 1, "layer_names": [["ink"]], "region": {"x": 2, "y": 2, "width": 1, "height": 1},
        })
        assert no_change["write_status"] == "unchanged"
        assert {item["code"] for item in no_change["warnings"]} == {"transparent_composite", "transparent_cel"}

    direct = TOOL_CATALOG["review_frame"].resources({"filename": str(project), "save_preview_to": str(saved)})
    combined = TOOL_CATALOG["draw_sprite_maps"].resources({"filename": str(project), "review": EditReview.model_validate(options)})
    preview_key = next(key for key, write in direct if write)
    assert (preview_key, True) in combined


def test_inline_review_uses_one_process_and_preserves_user_stdout(new_sprite, monkeypatch, tmp_path):
    filename = new_sprite()
    (tmp_path / "review.lua").write_text('return {review_source = "user module"}', encoding="utf-8")
    monkeypatch.setenv("LUA_PATH", f"{tmp_path / '?.lua'};;")
    observed = _observe_processes(monkeypatch)
    grid = run(sprite_map.draw_sprite_maps(
        filename=filename,
        maps=[{"layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#f00"}}],
        review=EditReview(frame_index=1),
    ))
    assert observed == {"processes": 1, "commits": 1}
    assert payload(grid)["write_status"] == "committed"
    assert any(part.type == "image" for part in grid.content)

    user_output = ["ERROR:user text", "EDIT_TARGETS:user text", "PROJECT_UNCHANGED"]
    user_script = 'assert(require("review").review_source == "user module")\n'
    user_script += "\n".join(f"print({json.dumps(line)})" for line in user_output)
    reviewed = run(script.run_lua_script(
        user_script,
        filename=filename, auto_save=True, review=EditReview(frame_index=1),
    ))
    assert observed == {"processes": 2, "commits": 2}
    data = payload(reviewed)
    assert data["stdout"].splitlines() == user_output
    assert data["write_status"] == "committed"
    assert any(part.type == "image" for part in reviewed.content)


def test_inline_review_timeout_preserves_completed_edit(new_sprite, monkeypatch, tmp_path):
    filename = new_sprite()
    monkeypatch.setattr(commands, "PROCESS_TIMEOUT_SECONDS", 3)
    execute = AsepriteCommand.run_command
    call_paths = []

    async def track_outputs(args):
        path = Path(next(arg.removeprefix("request=") for arg in args if arg.startswith("request=")))
        request = json.loads(path.read_bytes())
        call_paths.append((path, Path(request["project_output"]), Path(request["review"]["directory"])))
        return await execute(args)

    monkeypatch.setattr(AsepriteCommand, "run_command", track_outputs)
    result = run(script.run_lua_script(
        """
        local sprite = app.activeSprite
        local image = Image(1, 1, sprite.colorMode)
        image:putPixel(0, 0, app.pixelColor.rgba(255, 0, 0, 255))
        sprite:newCel(sprite.layers[1], sprite.frames[1], image, Point(0, 0))
        require("lua_runtime.review").sample = function() while true do end end
        """,
        filename=filename, auto_save=True, review=EditReview(frame_index=1),
    ))
    data = payload(result)
    assert data["write_status"] == "committed"
    assert "Aseprite timed out" in data["review"]["error"]
    assert all(part.type != "image" for part in result.content)
    assert len(call_paths) == 1 and all(not path.exists() for path in call_paths[0])
    assert frame_image(filename, 1, tmp_path).getpixel((0, 0)) == (255, 0, 0, 255)


def test_review_contact_sheet_multi_file_with_png_frames_and_slices(tmp_path, monkeypatch):
    first = tmp_path / "normal_potion.aseprite"
    second = tmp_path / "splash_potion.aseprite"
    ref_png = tmp_path / "vanilla_potion.png"
    saved = tmp_path / "set_sheet.png"

    run(canvas.create_canvas(4, 4, filename=str(first), initial_layers=["ink"]))
    run(sprite_map.draw_sprite_maps(filename=str(first), maps=[{
        "layer_name": "ink", "frame_index": 1, "rows": ["AA"], "palette": {"A": "#ff0000"},
    }]))
    run(animation.add_frames(filename=str(first), count=1))
    run(sprite_map.draw_sprite_maps(filename=str(first), maps=[{
        "layer_name": "ink", "frame_index": 2, "rows": [".B"], "palette": {"B": "#00ff00"},
    }]))
    run(slices.create_slice(filename=str(first), name="left", x=0, y=0, width=2, height=4))
    run(slices.create_slice(filename=str(first), name="right", x=2, y=0, width=2, height=4))

    run(canvas.create_canvas(4, 4, filename=str(second), initial_layers=["ink"]))
    run(sprite_map.draw_sprite_maps(filename=str(second), maps=[{
        "layer_name": "ink", "frame_index": 1, "rows": ["CC"], "palette": {"C": "#0000ff"},
    }]))

    ref = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    ref.putpixel((0, 0), (255, 255, 0, 255))
    ref.save(ref_png)

    # Anchor `first` as active file and verify contact sheet never changes it.
    state.set_active_file(str(first))
    observed = _observe_processes(monkeypatch)

    result = run(review.review_contact_sheet(
        filenames=[str(first), str(second), str(ref_png)],
        backgrounds=["mc_hud", "mc_slot"],
        scale=4,
        save_preview_to=str(saved),
    ))
    data = payload(result)
    assert observed["processes"] == 1  # Both native .aseprite files rendered in ONE Aseprite process!
    assert state.get_active_file() == str(first)
    assert [entry["label"] for entry in data["entries"]] == ["normal_potion", "splash_potion", "vanilla_potion"]
    assert data["backgrounds"] == ["mc_hud", "mc_slot"]
    assert Path(data["saved_preview_png"]) == saved and saved.is_file()
    assert len(result.content) == 2 and result.content[1].type == "image"

    # Multi-frame mode.
    observed["processes"] = 0
    frames_sheet = payload(run(review.review_contact_sheet(
        filename=str(first), frame_indices=[1, 2], backgrounds=["checker"], scale=4,
    )))
    assert observed["processes"] == 1
    assert [entry["frame"] for entry in frames_sheet["entries"]] == [1, 2]

    # Multi-slice mode.
    observed["processes"] = 0
    slices_sheet = payload(run(review.review_contact_sheet(
        filename=str(first), slice_names=["left", "right"], scale=4,
    )))
    assert observed["processes"] == 1
    assert [(e["slice_name"], e["width"], e["height"]) for e in slices_sheet["entries"]] == [
        ("left", 2, 4), ("right", 2, 4),
    ]
    state.cleanup_review_directory()


def test_external_png_read_fast_path_zero_subprocesses_and_preserves_active_file(tmp_path, monkeypatch):
    project = tmp_path / "work.aseprite"
    run(canvas.create_canvas(4, 4, filename=str(project)))
    assert state.get_active_file() == str(project)

    ref_png = tmp_path / "reference.png"
    img = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    img.putpixel((0, 0), (255, 0, 0, 255))
    img.putpixel((1, 0), (255, 0, 0, 255))
    img.putpixel((2, 0), (0, 255, 0, 128))
    img.save(ref_png)
    before_bytes = digest(ref_png)

    observed = _observe_processes(monkeypatch)

    stats = payload(run(analysis.get_color_stats(filename=str(ref_png))))
    assert stats["unique_colors"] == 2 and stats["opaque_pixels"] == 3
    assert stats["top_colors"][0] == {"color": "#FF0000", "count": 2}

    grid = payload(run(sprite_map.get_sprite_map(filename=str(ref_png))))
    assert grid["source"] == "composite" and grid["width"] == 4 and grid["height"] == 2
    assert len(grid["palette"]) == 2

    reviewed = payload(run(review.review_frame(filename=str(ref_png), frame_index=1, backgrounds=["mc_hud"])))
    assert reviewed["region"] == {"x": 0, "y": 0, "width": 4, "height": 2}

    extracted = payload(run(native_fx.extract_palette(filename=str(ref_png), max_colors=8)))
    assert extracted["count"] == 2 and set(extracted["colors"]) == {"#FF0000", "#00FF00"}
    assert extracted["transparent_index"] == 0

    assert observed["processes"] == 0  # Zero Aseprite subprocesses!
    assert digest(ref_png) == before_bytes
    assert state.get_active_file() == str(project)
    state.cleanup_review_directory()


def test_batch_grid_diagnostics_aggregate_errors_and_majority_width(new_sprite):
    filename = new_sprite(8, 8)
    # rows[0] has typo (3 chars) while rows[1..3] have 4 chars -> majority width is 4, blames rows[0]!
    err = failure(sprite_map.draw_sprite_maps(
        filename=filename,
        palette={"A": "#ff0000", "B": "#00ff00"},
        maps=[
            {"layer_name": "base", "frame_index": 1, "rows": ["AAA", "AAAA", "AAAA", "AAAA"]},
            {"layer_name": "top", "frame_index": 1, "rows": ["AZB", "ABQ"]},
        ],
    ))
    assert "2 error(s)" in err
    assert 'maps[0] (layer_name="base")' in err
    assert "3 of 4 rows have 4 character(s) but rows[0] has 3" in err
    assert 'maps[1] (layer_name="top")' in err
    assert "Unknown character 'Z' at row 0, column 1" in err
    assert "Unknown character 'Q' at row 1, column 2" in err
    assert "Available palette keys: ['A', 'B']" in err


def test_bilingual_intent_discovery_and_guidance_bootstrapping():
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-discovery"}) as (send, receive):
        send("tools/list", {}, 1)
        tools = {tool["name"]: tool for tool in receive(1)["tools"]}
        assert "review_contact_sheet" in tools
        assert "outline_native" in tools["search_tools"]["description"]
        assert "copy_layers_between_sprites" in tools["search_tools"]["description"]
        assert "search_tools" in tools["run_lua_script"]["description"]

        for query, expected_any in [
            ("描边", {"outline_native", "outline_cel"}),
            ("轮廓加边", {"outline_native"}),
            ("亮度", {"adjust_brightness_contrast"}),
            ("变暗", {"adjust_brightness_contrast"}),
            ("跨文件 复制图层", {"copy_layers_between_sprites"}),
            ("copy layer between files", {"copy_layers_between_sprites"}),
            ("copy layer across sprites", {"copy_layers_between_sprites"}),
            ("拼图", {"review_contact_sheet"}),
            ("contact sheet", {"review_contact_sheet"}),
            ("side by side compare", {"review_contact_sheet"}),
            ("参考图", {"review_contact_sheet", "get_color_stats", "get_sprite_map", "extract_palette"}),
            ("切片", {"create_slice", "export_slices_to_minecraft"}),
            ("模糊", {"apply_convolution"}),
            ("色阶", {"generate_color_ramp"}),
            ("文字", {"draw_text"}),
            ("补间", {"tween_cel_positions"}),
            ("九宫格", {"create_slice", "set_slice_center", "draw_nine_slice_panel"}),
            ("物品槽", {"draw_bevel_panel"}),
            ("UI面板", {"draw_bevel_panel", "draw_nine_slice_panel"}),
        ]:
            reply = call(send, receive, "search_tools", {"query": query, "limit": 5})
            assert not reply["isError"], (query, reply)
            found = {item["name"] for item in reply["structuredContent"]["data"]["tools"]}
            assert found & expected_any, f"query={query!r} expected one of {expected_any}, got {found}"


def test_create_canvas_layer_groups_and_isolation(tmp_path, monkeypatch):
    project = tmp_path / "armor_set.aseprite"
    observed = _observe_processes(monkeypatch)
    created = payload(run(canvas.create_canvas(
        16, 32, filename=str(project),
        initial_layers=["bg"],
        layer_groups=[
            {"name": "helmet", "layers": ["base", "outline"]},
            {"name": "armor", "layers": ["trim"], "groups": [{"name": "chest", "layers": ["base"]}]},
        ],
    )))
    assert observed["processes"] == 1 and observed["commits"] == 1
    info = payload(run(animation.get_sprite_info(str(project))))
    assert created["layer_paths"] == [layer["path"] for layer in info["layers"]]
    assert created["layer_paths"] == [
        ["bg"],
        ["helmet"],
        ["helmet", "base"],
        ["helmet", "outline"],
        ["armor"],
        ["armor", "trim"],
        ["armor", "chest"],
        ["armor", "chest", "base"],
    ]

    run(sprite_map.draw_sprite_maps(
        filename=str(project),
        palette={"A": "#f4e6d6", "B": "#6dc2ca"},
        maps=[
            {"layer_name": ["helmet", "base"], "frame_index": 1, "x": 4, "y": 4, "rows": ["AA"]},
            {"layer_name": ["armor", "chest", "base"], "frame_index": 1, "x": 4, "y": 20, "rows": ["BB"]},
        ],
    ))
    from aseprite_mcp.tools import fx
    run(fx.outline_cel(filename=str(project), layer_name=["helmet", "base"], frame_index=1, color="#554455"))
    img = frame_image(str(project), 1, tmp_path)
    assert img.getpixel((3, 4)) == (0x55, 0x44, 0x55, 255)
    assert img.getpixel((3, 20)) == (0, 0, 0, 0)

    assert "Duplicate" in failure(canvas.create_canvas(
        8, 8, filename=str(tmp_path / "dup.aseprite"),
        initial_layers=["helmet"],
        layer_groups=[{"name": "helmet", "layers": ["base"]}],
    ))


def test_color_ramp_cool_shadows_and_endpoint_contrast():
    cream = payload(run(palette.generate_color_ramp("#F4E6D6", steps=5)))
    assert len(cream) == 5
    assert cream[2] == "#F4E6D6"
    # Highlight steps stay distinct instead of clamping repeatedly to #FFFFFF.
    assert cream[3] != cream[4] and cream[3] != "#FFFFFF"
    # Shadow step cools toward taupe/mauve instead of turning dirty yellow (#E6CB88 where B << G).
    sr, sg, sb = (int(cream[0][i:i + 2], 16) for i in (1, 3, 5))
    assert sb >= sg - 8

    white_ramp = payload(run(palette.generate_color_ramp("#FFFFFF", steps=5)))
    assert white_ramp[-1] == "#FFFFFF" and len(set(white_ramp)) == 5

    black_ramp = payload(run(palette.generate_color_ramp("#000000", steps=5)))
    assert black_ramp[0] == "#000000" and len(set(black_ramp)) == 5

    cool = payload(run(palette.generate_color_ramp("#6DC2CA", steps=5, tone_mode="cool_shadow")))
    warm = payload(run(palette.generate_color_ramp("#6DC2CA", steps=5, tone_mode="warm_shadow")))
    assert cool != warm and cool[2] == warm[2] == "#6DC2CA"

    legacy = payload(run(palette.generate_color_ramp(
        "#F4E6D6", steps=5, hue_shift_degrees=22, tone_mode="linear", preserve_endpoint_contrast=False,
    )))
    assert legacy[3] == legacy[4] == "#FFFFFF"


def test_ui_bevel_and_nine_slice_panels_and_locks(tmp_path):
    from aseprite_mcp.tools import drawing, pixel_read

    template = tmp_path / "ui_template.aseprite"
    target = tmp_path / "hud.aseprite"
    run(canvas.create_canvas(16, 16, filename=str(template), initial_layers=["panel"]))
    run(drawing.draw_bevel_panel(
        filename=str(template), layer_name="panel", frame_index=1,
        x=0, y=0, width=8, height=8, preset="mc_panel",
    ))
    run(slices.create_slice(filename=str(template), name="box", x=0, y=0, width=8, height=8))
    run(slices.set_slice_center(filename=str(template), name="box", x=3, y=3, width=2, height=2))

    run(canvas.create_canvas(64, 48, filename=str(target), initial_layers=["window", "slots"]))
    run(drawing.draw_nine_slice_panel(
        filename=str(target), layer_name="window", frame_index=1,
        x=2, y=2, width=32, height=24, slice_name="box", source_filename=str(template), fill_mode="tile",
    ))
    run(drawing.draw_bevel_panel(
        filename=str(target), layer_name="slots", frame_index=1,
        x=6, y=5, width=18, height=18, preset="mc_slot",
    ))

    # Window outer corner at (2, 2) is cut_1px transparent; stepped corner (3, 3) is black border.
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="window", frame_index=1, x=2, y=2)))["a"] == 0
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="window", frame_index=1, x=3, y=3)))["hex"].lower() == "#000000"
    # MC slot recessed top-left (#373737), bottom-right (#FFFFFF), interior (#8B8B8B), top-right corner (#8B8B8B).
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="slots", frame_index=1, x=6, y=5)))["hex"].lower() == "#373737"
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="slots", frame_index=1, x=23, y=5)))["hex"].lower() == "#8b8b8b"
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="slots", frame_index=1, x=23, y=22)))["hex"].lower() == "#ffffff"
    assert payload(run(pixel_read.get_pixel_color(filename=str(target), layer_name="slots", frame_index=1, x=10, y=10)))["hex"].lower() == "#8b8b8b"

    from os.path import normcase
    locks = TOOL_CATALOG["draw_nine_slice_panel"].resources({"filename": str(target), "source_filename": str(template)})
    assert locks == sorted([(normcase(str(target)), True), (normcase(str(template)), False)])

    assert "smaller than 9-slice fixed border" in failure(drawing.draw_nine_slice_panel(
        filename=str(target), layer_name="window", frame_index=1,
        x=0, y=0, width=4, height=4, slice_name="box", source_filename=str(template),
    ))
