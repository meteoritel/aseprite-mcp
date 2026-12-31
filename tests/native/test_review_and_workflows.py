"""End-to-end native review, inline write-and-review recovery, workflow guidance, and visual analysis tests."""

from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import time

from PIL import Image
from jsonschema import validate
import pytest

from aseprite_mcp.core import editing, state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.frame_review import EditReview
from aseprite_mcp.tools import (
    analysis, animation, canvas, drawing, pixel_read, quality, review, script, slices, sprite_map, tilemap,
)
from aseprite_mcp.core.contracts import Region
from support import call, connected_server, digest, failure, frame_image, map_edits, payload, run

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


def _decode_grid(grid: dict) -> Image.Image:
    image = Image.new("RGBA", (grid["width"], grid["height"]))
    for y, row in enumerate(grid["rows"]):
        for x, char in enumerate(row):
            if char != grid["transparent"]:
                value = grid["palette"][char].lstrip("#")
                if len(value) == 6:
                    value += "ff"
                image.putpixel((x, y), tuple(bytes.fromhex(value)))
    return image


def test_first_grid_template_atomic_rejection_and_rectangular_erase_over_stdio(tmp_path):
    project = tmp_path / "grid.aseprite"
    other = tmp_path / "active.aseprite"
    layer = ["颜色", "base"]
    with connected_server() as (send, receive):
        def invoke(tool, **arguments):
            reply = call(send, receive, tool, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]

        created = invoke("create_canvas", width=8, height=4, filename=str(project),
                         layer_groups=[{"name": "颜色", "layers": ["base"]}], palette=["#123456"])
        step = created["next"][0]
        assert step["args"]["filename"] == str(project) and step["missing_args"] == ["maps"]
        guidance, template = step["when"].split("\n", 1)
        assert "Template only" in guidance
        request = json.loads(template)
        patch, = request["maps"]
        assert patch["layer_name"] == layer and request["frame_index"] == 1
        assert request["review"] == step["args"]["review"] == {
            "frame_index": 1, "thumbnail_sizes": ["native"], "grid_mode": "none",
        }
        assert request["palette"] == {"A": "#123456"}
        patch["rows"] = ["AAAA"] * 4
        request["palette"]["B"] = "#00ff00"
        repair = {**patch, "x": 4, "rows": ["AB", "A.G"]}
        request["maps"].append(repair)

        invoke("create_canvas", width=1, height=1, filename=str(other))
        before = digest(project), project.stat().st_mtime_ns
        rejected = call(send, receive, step["tool"], request)
        message = rejected["content"][0]["text"]
        assert rejected["isError"] and "maps[1]" in message and "rows[1] has 3" in message
        assert "Unknown character 'G' at row 1, column 2" in message
        assert (digest(project), project.stat().st_mtime_ns) == before
        assert invoke("review_frame", frame_index=1)["data"]["filename"] == str(other)

        repair["rows"][0] = "AB."
        request["palette"]["G"] = "#fedcba"
        written = invoke(step["tool"], **request)["data"]
        assert written["write_status"] == "committed" and written["layer_paths"] == [layer]
        assert written["review"]["snapshot_id"] and written["review"]["map_unavailable"] == "omitted"
        erased = invoke("draw_sprite_maps", frame_index=request["frame_index"], maps=[{
            **patch, "x": 1, "y": 1, "rows": ["..", ".."], "palette": {},
            "erase_transparent": True, "create_if_missing": False,
        }])["data"]
        assert erased["patches"][0]["changed_bounds"] == {"x": 1, "y": 1, "width": 2, "height": 2}
        grid = invoke("get_sprite_map", layer_name=layer, frame_index=1, region=dict(x=0, y=0, width=8, height=4))["data"]
        pixels = _decode_grid(grid)
        assert pixels.getpixel((6, 1)) == (254, 220, 186, 255)
        for y in range(4):
            for x in range(4):
                inside = 1 <= x <= 2 and 1 <= y <= 2
                assert pixels.getpixel((x, y)) == ((0, 0, 0, 0) if inside else (18, 52, 86, 255))


def test_workflow_next_steps_and_in_project_corrective_errors(tmp_path):
    project = tmp_path / "sprite.aseprite"
    exported = tmp_path / "sprite.png"

    with connected_server() as (send, receive):
        send("tools/list", {}, 10)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(10)["tools"]}

        def invoke(tool, **arguments):
            reply = call(send, receive, tool, arguments)
            assert not reply["isError"], reply
            payload_doc = reply["structuredContent"]
            validate(payload_doc, schemas[tool])
            assert json.loads(reply["content"][0]["text"]) == payload_doc
            return payload_doc

        lua_err = call(send, receive, "run_lua_script", {"script": "print(app.activeSprite.width)"})
        assert lua_err["isError"] and "create_canvas (step 1)" in lua_err["content"][0]["text"]

        step1 = invoke("create_canvas", width=8, height=8, filename=str(project), initial_layers=["base", "detail"])
        edit = step1["next"][0]
        assert edit["tool"] == "draw_sprite_maps" and edit["step"] == 2
        assert edit["args"]["filename"] == str(project) and edit["missing_args"] == ["maps"]
        assert edit["args"]["frame_index"] == edit["args"]["review"]["frame_index"] == 1
        assert '["base"]' in edit["when"] and step1["next"][1]["missing_args"] == ["count"]

        step2 = invoke("draw_sprite_maps", palette={"A": "#ff0000"}, maps=[
            {"layer_name": "base", "frame_index": 1, "rows": ["AA", "AA"]},
        ])
        assert step2["next"][0]["tool"] == "review_frame" and step2["next"][0]["args"]["frame_index"] == 1
        assert step2["next"][1]["args"] == {"filename": str(project), "frame_index": 1}

        step3 = invoke("review_frame", frame_index=1)
        snap_id = step3["data"]["snapshot_id"]
        assert [(item["tool"], item["step"]) for item in step3["next"]] == [
            ("get_sprite_info", 3), ("review_frame", 3), ("call_tool", 3), ("export_frame", 4),
        ]
        assert step3["next"][1]["args"]["before_id"] == snap_id

        step2_reviewed = invoke(
            "draw_sprite_maps",
            palette={"B": "#00ff00"},
            maps=[{"layer_name": "detail", "frame_index": 1, "rows": ["B"]}],
            review={"frame_index": 1, "before_id": snap_id, "grid_mode": "none", "show_grid": True},
        )
        new_snap = step2_reviewed["data"]["review"]["snapshot_id"]
        assert step2_reviewed["next"][0]["args"]["review"]["before_id"] == new_snap
        assert step2_reviewed["next"][1]["args"]["name"] == "inspect_pixel_quality"
        assert step2_reviewed["next"][2]["tool"] == "export_frame"

        step2_layer_reviewed = invoke(
            "draw_sprite_maps",
            palette={"B": "#00ff00"},
            maps=[{"layer_name": "detail", "frame_index": 1, "rows": ["B"]}],
            review={"frame_index": 1, "layer_name": ["detail"], "preview_mode": "both", "palette": {"B": "#00ff00"}, "grid_mode": "full"},
        )
        assert step2_layer_reviewed["data"]["review"]["cel"]["edit"] is not None
        assert len(step2_layer_reviewed["data"]["review"]["previews"]) == 2

        lua_reviewed = invoke("run_lua_script", filename=str(project), script='print("ok")', review={"frame_index": 1, "grid_mode": "composite"})
        assert lua_reviewed["data"]["review"]["map"] is not None

        second_project = tmp_path / "second.aseprite"
        grouped = invoke("create_canvas", width=16, height=16, filename=str(second_project), layer_groups=[{"name": "helmet", "layers": ["base", "outline"]}])
        grouped_filename = str(second_project)
        assert str(project) in grouped["summary"] and grouped["next"][0]["args"]["filename"] == grouped_filename

        opened_group = invoke("add_group", filename=grouped_filename, group_name="empty")
        group_step = opened_group["next"][0]
        added = invoke(group_step["tool"], **group_step["args"], layer_name="outline")
        assert '["empty", "outline"]' in added["next"][0]["when"]

        inspected = invoke("get_sprite_info", filename=grouped_filename)
        read, visual = inspected["next"]
        assert read["tool"] == "review_frame" and read["missing_args"] == ["region"]
        assert read["args"]["layer_name"] == ["helmet", "base"] and read["args"]["grid_mode"] == "full"
        assert visual["args"]["grid_mode"] == "none"
        region = {"x": 1, "y": 2, "width": 3, "height": 4}
        for layer_selection in ({"layer_name": ["helmet", "outline"]}, {"layer_names": [["helmet", "outline"], ["helmet", "base"]]}):
            reviewed = invoke("review_frame", filename=grouped_filename, frame_index=1, region=region, **layer_selection)
            patch, follow = reviewed["next"][:2]
            assert patch["args"]["review"]["before_id"] == reviewed["data"]["snapshot_id"]
            assert invoke(follow["tool"], **follow["args"])["data"]["changes"]["composite"]["changed_pixels"] == 0

        invoke("add_frames", filename=grouped_filename, count=1)
        batch = invoke(
            "draw_sprite_maps", filename=grouped_filename, frame_index=1, palette={"A": "#fe0"},
            maps=[
                {"layer_name": ["helmet", "base"], "rows": ["AA"]},
                {"layer_name": ["helmet", "outline"], "frame_index": 2, "rows": [".."]},
                {"layer_name": ["empty", "outline"], "frame_index": 2, "rows": ["AA"]},
            ],
            review={"frame_index": 2, "backgrounds": ["dark"], "thumbnail_sizes": ["native"]},
        )
        refine, check, export = batch["next"]
        assert refine["tool"] == "draw_sprite_maps" and '["empty", "outline"]' in refine["when"]
        assert refine["args"]["frame_index"] == refine["args"]["review"]["frame_index"] == 2
        assert refine["args"]["review"]["before_id"] == batch["data"]["review"]["snapshot_id"]
        assert check["args"]["arguments"]["frame_index"] == export["args"]["frame_index"] == 2
        sheet = invoke("review_contact_sheet", filename=grouped_filename, frame_indices=[2])
        assert sheet["next"][0]["args"] == {"filename": grouped_filename, "frame_index": 2, "grid_mode": "none"}

        copy_target = str(tmp_path / "copy.aseprite")
        for name, arguments in [
            ("create_slice", {"name": "icon", "x": 1, "y": 2, "width": 8, "height": 8}),
            ("set_slice_center", {"name": "icon", "x": 1, "y": 2, "width": 4, "height": 4}),
            ("set_slice_pivot", {"name": "icon", "x": 3, "y": 4}),
        ]:
            invoke("call_tool", name=name, arguments={"filename": grouped_filename, **arguments})
        copied = invoke("call_tool", name="copy_sprite", arguments={"filename": grouped_filename, "output_filename": copy_target})
        assert copied["next"][1]["args"] == {"filename": copy_target}
        assert invoke("call_tool", name="list_slices", arguments={"filename": copy_target})["data"] == [
            {"name": "icon", "x": 1, "y": 2, "width": 8, "height": 8,
             "center": {"x": 1, "y": 2, "width": 4, "height": 4}, "pivot": {"x": 3, "y": 4}}
        ]
        deleted = invoke("call_tool", name="delete_frame", arguments={"filename": copy_target, "frame_index": 2})
        assert deleted["next"][0]["tool"] == "get_sprite_info"

        for tool_name, args, expected_tokens in [
            ("review_frame", {"frame_index": 2}, ("add_frames", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "base", "frame_index": 2, "rows": ["A"]}]}, ("add_frames", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "missing/child", "frame_index": 1, "rows": ["A"]}]}, ("add_group / add_layer (step 2)",)),
            ("get_sprite_map", {"layer_name": "detail", "frame_index": 2, "region": {"x": 0, "y": 0, "width": 1, "height": 1}}, ("add_frames (step 2)",)),
            ("review_frame", {"frame_index": 1, "before_id": "expired-id"}, ("review_frame (step 3)",)),
        ]:
            args["filename"] = str(project)
            err = call(send, receive, tool_name, args)
            assert err["isError"] and all(tok in err["content"][0]["text"] for tok in expected_tokens)

        step4 = invoke("export_frame", filename=str(project), frame_index=1, output_filename=str(exported))
        assert step4["next"] == []
        area = {"x": 0, "y": 0, "width": 4, "height": 3}
        composite = invoke("get_sprite_map", filename=str(project), frame_index=1, composite=True,
                           region=area, transparent="_", alpha_threshold=2)
        compare = composite["next"][0]
        assert compare["tool"] == "get_sprite_map" and compare["missing_args"] == ["filename"]
        assert compare["args"] == {
            "frame_index": 1, "region": area, "palette": composite["data"]["palette"],
            "transparent": "_", "alpha_threshold": 2,
        }
        png = invoke(compare["tool"], filename=str(exported), **compare["args"])
        assert not png["data"]["lossy"] and png["data"]["rows"] == composite["data"]["rows"]


def test_edit_review_reports_saved_result_and_recovers_inline_budget_retry_over_stdio(tmp_path):
    project, saved = tmp_path / "icon.aseprite", tmp_path / "review.png"
    wide = tmp_path / "wide_budget.aseprite"
    with connected_server() as (send, receive):
        send("tools/list", {}, 98)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(98)["tools"] if "outputSchema" in tool}

        def invoke_doc(name, **args):
            result = call(send, receive, name, args)
            assert not result["isError"], result
            validate(result["structuredContent"], schemas[name])
            return result["structuredContent"]

        def invoke(name, **args):
            return invoke_doc(name, **args)["data"]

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
        invoke("create_canvas", filename=str(wide), width=256, height=54, initial_layers=["ink"])
        after_write = invoke_doc("draw_sprite_maps", filename=str(project), maps=[seed], review={"frame_index": 2})
        assert after_write["data"]["write_status"] == "committed"
        assert "out of range" in after_write["data"]["review"]["error"]
        assert after_write["next"][0]["tool"] == "review_frame"

        no_change = invoke("draw_sprite_maps", maps=[seed | {"rows": ["."]}], review={
            "frame_index": 1, "layer_names": [["ink"]], "region": {"x": 2, "y": 2, "width": 1, "height": 1},
        })
        assert no_change["write_status"] == "unchanged"
        assert no_change["filename"] == str(project) and no_change["layer_paths"] == []
        assert {item["code"] for item in no_change["warnings"]} == {"transparent_composite", "transparent_cel"}

        # Real batch edit triggers inline preview budget failure -> execute returned read-only `next` retry!
        selected = invoke("draw_sprite_maps", filename=str(wide), maps=[seed | {"rows": ["."]}])
        assert selected["write_status"] == "unchanged"
        baseline = invoke("review_frame", frame_index=1, grid_mode="none", preview_scale=1)
        assert baseline["filename"] == str(wide)
        baseline_id = baseline["snapshot_id"]
        assert baseline_id
        before_edit_digest = digest(wide)

        budget_failed_doc = invoke_doc(
            "draw_sprite_maps",
            filename=str(wide),
            palette={"R": "#ff2244"},
            maps=[{"layer_name": "ink", "frame_index": 1, "x": 10, "y": 5, "rows": ["RR", "RR"]}],
            review={
                "frame_index": 1,
                "before_id": baseline_id,
                "preview_scale": 4,
                "backgrounds": ["light", "#ebd8af"],
                "diagnostic_views": ["grayscale"],
                "grid_mode": "none",
            },
        )
        budget_data = budget_failed_doc["data"]
        assert budget_data["write_status"] == "committed"
        committed_digest = digest(wide)
        assert committed_digest != before_edit_digest
        assert "preview_scale=3" in budget_data["review"]["error"]
        assert budget_data["review"]["preview_budget"]["retry_preview_scale"] == 3

        assert len(budget_failed_doc["next"]) == 1
        retry_step = budget_failed_doc["next"][0]
        assert retry_step["tool"] == "review_frame"
        assert retry_step["args"]["preview_scale"] == 3
        assert retry_step["args"]["before_id"] == baseline_id

        recovered = invoke(retry_step["tool"], **retry_step["args"])
        assert recovered["preview_scale"] == 3
        assert recovered["changes"]["composite"] == {
            "changed_pixels": 4,
            "changed_bounds": {"x": 10, "y": 5, "width": 2, "height": 2},
        }
        assert digest(wide) == committed_digest

        no_fit = invoke_doc("draw_sprite_maps", filename=str(wide), frame_index=1,
                            maps=[{"layer_name": "ink", "rows": ["B"], "palette": {"B": "#0000ff"}}],
                            review={"frame_index": 1, "region": {"width": 2001, "height": 1}})
        assert no_fit["data"]["write_status"] == "committed"
        crop, = no_fit["next"]
        assert crop["tool"] == "review_frame" and crop["missing_args"] == ["region"]
        assert not {"before_id", "region"} & crop["args"].keys()
        assert invoke("review_frame", **crop["args"], region={"width": 16, "height": 16})["preview_scale"] == 8


def test_native_quality_limits_on_composite_and_cel_with_implicit_canvas(tmp_path):
    path = str(tmp_path / "quality.aseprite")
    with connected_server() as (send, receive):
        def invoke(tool, **arguments):
            result = call(send, receive, tool, arguments)
            assert not result["isError"], result
            return result["structuredContent"]

        invoke("create_canvas", filename=path, width=512, height=512, initial_layers=["ink"])
        invoke("add_frames", count=1)
        receipt = invoke("draw_sprite_maps", frame_index=1, palette={"A": "#ffaa0080"}, maps=[
            {"layer_name": "ink", "x": 255, "y": 255, "rows": ["AA", "AA"]},
            {"layer_name": "ink", "frame_index": 2, "rows": ["A"]},
        ])
        assert [p["frame_index"] for p in receipt["data"]["patches"]] == [1, 2]
        for layer in (None, ["ink"]):
            source = {"filename": path, "frame_index": 1, "layer_name": layer}
            request = {"name": "inspect_pixel_quality", "arguments": source}
            failed = call(send, receive, "call_tool", request)
            assert failed["isError"]
            message = failed["content"][0]["text"]
            assert "512x512 (262144 pixels)" in message and "65536" in message
            crop = failed["structuredContent"]["suggested_region"]
            local = invoke("call_tool", name=request["name"], arguments={**source, "region": crop})
            assert local["data"]["alpha"]["semi_transparent"] == 1
            doc = invoke("call_tool", name=request["name"], arguments={**source, "checks": ["alpha", "components"]})
            assert doc["data"]["alpha"]["semi_transparent"] == 4
            assert doc["data"]["components"]["largest_area"] == 4
            oversized = {**source, "checks": ["alpha"], "region": {"width": 262145, "height": 1}}
            over = call(send, receive, "call_tool", {"name": request["name"], "arguments": oversized})
            assert over["isError"] and "262145x1 (262145 pixels)" in over["content"][0]["text"]
            assert over["structuredContent"]["suggested_region"] == {"x": 0, "y": 0, "width": 262144, "height": 1}
            preview, = doc["next"]
            if layer:
                assert preview["missing_args"] == ["region"] and "region" not in preview["args"]
                layer_over = call(send, receive, "review_frame", {
                    "filename": path, "frame_index": 1, "layer_name": layer, "preview_mode": "layer",
                })
                assert layer_over["isError"]
                layer_budget = layer_over["structuredContent"]
                assert layer_budget["kind"] == "layer_pixels"
                assert layer_budget["required_pixels"] == 512 * 512 * 2
                assert layer_budget["max_pixels"] == 65_536
                assert layer_budget["suggested_region"]["width"] * layer_budget["suggested_region"]["height"] <= 32_768
                preview["args"]["region"] = {"x": 250, "y": 250, "width": 12, "height": 12}
            assert invoke(preview["tool"], **preview["args"])["data"]["frame"] == 1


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

        reviewed = first_reply["structuredContent"]["data"]["review"]
        assert reviewed["changes"]["composite"]["changed_bounds"] == {"x": 1, "y": 2, "width": 1, "height": 1}
        assert second_reply["structuredContent"]["data"]["filename"] == str(first)
        assert invoke("review_frame", frame_index=1)["filename"] == str(second)
        delta = invoke("review_frame", filename=str(first), frame_index=1, before_id=reviewed["snapshot_id"])
        assert delta["changes"]["composite"]["changed_bounds"] == {"x": 3, "y": 1, "width": 1, "height": 1}


def test_inline_review_user_lua_path_isolation_and_stdout_preservation(new_sprite, monkeypatch, tmp_path):
    filename = new_sprite()
    (tmp_path / "review.lua").write_text('return {review_source = "user module"}', encoding="utf-8")
    monkeypatch.setenv("LUA_PATH", f"{tmp_path / '?.lua'};;")

    grid = run(sprite_map.draw_sprite_maps(
        filename=filename,
        maps=map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#f00"}}]),
        review=EditReview(frame_index=1),
    ))
    grid_data = payload(grid)
    assert grid_data["write_status"] == "committed"
    assert grid_data["review"]["frame"] == 1
    assert frame_image(filename, 1, tmp_path).getpixel((0, 0)) == (255, 0, 0, 255)

    user_output = ["ERROR:user text", "EDIT_TARGETS:user text", "PROJECT_UNCHANGED"]
    user_script = (
        'assert(require("review").review_source == "user module")\n'
        'local s = app.activeSprite\n'
        'local img = Image(1, 1, s.colorMode)\n'
        'img:putPixel(0, 0, app.pixelColor.rgba(0, 255, 0, 255))\n'
        's:newCel(s.layers[1], s.frames[1], img, Point(1, 0))\n'
        + "\n".join(f"print({json.dumps(line)})" for line in user_output)
    )
    reviewed = run(script.run_lua_script(user_script, filename=filename, auto_save=True, review=EditReview(frame_index=1)))
    reviewed_data = payload(reviewed)
    assert reviewed_data["write_status"] == "committed"
    assert reviewed_data["review"]["frame"] == 1
    assert reviewed_data["stdout"].splitlines() == user_output
    assert frame_image(filename, 1, tmp_path).getpixel((1, 0)) == (0, 255, 0, 255)


def test_specimen_box_palette_usage_and_je_authoring_workflows(tmp_path, bitmap_font):
    project = tmp_path / "specimen_box.aseprite"
    resources = tmp_path / "resources"
    finished = resources / "specimen_box.png"
    layers_list = ["wood_body", "brass_hardware", "cat_clasp", "outline"]
    request = {"filename": str(project), "frame_index": 1, "layer_names": [[name] for name in layers_list]}

    colors_proj = tmp_path / "colors.aseprite"
    je_source = tmp_path / "贴图.aseprite"
    je_palette = {"A": "#1234567f", "B": "#00ff00", "C": "#0000ff"}

    with connected_server() as (send, receive):
        send("tools/list", {}, 20)
        schemas = {tool["name"]: tool["outputSchema"] for tool in receive(20)["tools"]}

        def invoke(tool_name, **arguments):
            result = call(send, receive, tool_name, arguments)
            assert not result["isError"], result
            doc = result["structuredContent"]
            if tool_name in schemas:
                validate(doc, schemas[tool_name])
            return doc["data"], result["content"][1:]

        # 1. Specimen box multi-layer review, reorder/subset diff, and static delivery.
        invoke("create_canvas", filename=str(project), width=16, height=16, initial_layers=layers_list)
        invoke("draw_sprite_maps", palette={"W": "#854c30", "B": "#fabc66", "C": "#f4f4f4", "O": "#201517"}, maps=[
            {"layer_name": [layers_list[0]], "frame_index": 1, "x": 4, "y": 4, "rows": ["WW"]},
            {"layer_name": [layers_list[1]], "frame_index": 1, "x": 4, "y": 4, "rows": ["B"]},
            {"layer_name": [layers_list[2]], "frame_index": 1, "x": 7, "y": 7, "rows": ["C"]},
            {"layer_name": [layers_list[3]], "frame_index": 1, "x": 1, "y": 1, "rows": ["O"]},
        ])
        first, blocks = invoke("review_frame", **request, preview_mode="both")
        assert len(blocks) == len(first["previews"]) == len(layers_list) + 1
        edits = []
        for idx, colour in ((0, "#af6f45"), (2, "#e0b0af")):
            edit = first["cels"][idx]["edit"]
            ch, = edit["palette"]
            edits.append(edit | {"palette": {ch: colour}})
        invoke("draw_sprite_maps", maps=edits)
        baseline = {"before_id": first["snapshot_id"]}
        invoke("add_layer", filename=str(project), layer_name="unrecorded")
        for overrides, fragments in [
            ({"frame_index": 2}, ("same absolute filename and frame",)),
            ({"region": {"width": 4, "height": 4}}, ("same region",)),
            ({"layer_names": [["unrecorded"]]}, ("same layer path", "unrecorded")),
        ]:
            rejected = call(send, receive, "review_frame", request | baseline | overrides)
            assert rejected["isError"] and all(part in rejected["content"][0]["text"] for part in fragments)

        reordered, _ = invoke("review_frame", filename=str(project), frame_index=1, layer_names=request["layer_names"][::-1], grid_mode="composite", **baseline)
        assert [entry["layer_name"] for entry in reordered["changes"]["cels"]] == request["layer_names"][::-1]
        delivery, _ = invoke("call_tool", name="export_minecraft_texture", arguments=dict(filename=str(project), output_filename=str(finished)))
        with Image.open(finished) as img:
            assert img.convert("RGBA").tobytes() == frame_image(str(project), 1, tmp_path).tobytes()

        # 2. Stored palette vs visible RGB usage & quantize_to_palette.
        invoke("create_canvas", filename=str(colors_proj), width=16, height=16, initial_layers=["ink"])
        invoke("draw_sprite_maps", filename=str(colors_proj), maps=[{
            "layer_name": "ink", "frame_index": 1, "rows": ["ABC"], "palette": {"A": "#000", "B": "#abc8", "C": "#f80"},
        }])
        ordered = ["#ABCDEF", "#012345", "#000000"]
        invoke("set_palette", filename=str(colors_proj), colors=ordered)
        assert invoke("get_palette", filename=str(colors_proj))[0] == ordered
        invoke("add_frames", filename=str(colors_proj), count=1)
        invoke("draw_sprite_maps", filename=str(colors_proj), maps=[{"layer_name": "ink", "frame_index": 2, "rows": ["C"], "palette": {"C": "#f80"}}])
        invoke("call_tool", name="quantize_to_palette", arguments={"filename": str(colors_proj), "start_frame": 2})
        second_map, _ = invoke("get_sprite_map", filename=str(colors_proj), layer_name="ink", frame_index=2, region=dict(x=0, y=0, width=1, height=1))
        assert list(second_map["palette"].values()) == ["#abcdef"]

        # 3. Unicode project path, native text, and a hidden layer stay independent of delivery.
        invoke("create_canvas", width=16, height=16, filename=str(je_source))
        invoke("add_group", group_name="art")
        invoke("add_layer", layer_name="ink", group="art")
        invoke("draw_sprite_maps", maps=[
            {"layer_name": ["art", "ink"], "frame_index": 1, "rows": ["AB.", "..A"], "palette": je_palette},
            {"layer_name": "hidden", "frame_index": 1, "x": 15, "y": 15, "rows": ["M"], "palette": {"M": "#ff00ff"}},
        ])
        invoke("set_layer_visibility", layer_name="hidden", visible=False)
        invoke("call_tool", name="copy_frame", arguments=dict(source_frame=1))
        invoke("draw_sprite_maps", maps=[{
            "layer_name": "art/ink", "frame_index": 2, "x": 1, "y": 0,
            "rows": [".C"], "palette": je_palette, "erase_transparent": True,
        }])
        invoke("call_tool", name="draw_text", arguments={
            "text": "A", "font": bitmap_font, "x": 8, "y": 1,
            "layer_name": "label", "frame_index": 2, "color": "#ffcc00",
        })

    assert delivery["files"] == [str(finished)]
    rendered = frame_image(str(je_source), 2, tmp_path)
    assert rendered.getpixel((15, 15))[3] == 0
    assert any(rendered.getpixel((x, y)) == (255, 204, 0, 255) for x in range(8, 13) for y in range(8))


def test_review_backgrounds_diagnostics_quality_next_and_persistent_preview(tmp_path):
    project = tmp_path / "catfooted.aseprite"
    saved_preview = tmp_path / "reports" / "catfooted_preview.png"
    icon = tmp_path / "icon64.aseprite"
    tile_proj = tmp_path / "tile.aseprite"

    with connected_server() as (send, receive):
        def invoke_reply(tool_name, **arguments):
            res = call(send, receive, tool_name, arguments)
            assert not res["isError"], res
            return res

        def invoke(tool_name, **arguments):
            res = invoke_reply(tool_name, **arguments)
            return res["structuredContent"]["data"], res["content"][1:]

        invoke("create_canvas", width=4, height=4, filename=str(project), initial_layers=["aura", "body"])
        invoke("draw_sprite_maps", filename=str(project), maps=[
            {"layer_name": "aura", "frame_index": 1, "rows": ["A...", "....", "....", "...."], "palette": {"A": "#3D1A7080"}},
            {"layer_name": "body", "frame_index": 1, "rows": [".B..", "....", "....", "...."], "palette": {"B": "#FF0000"}},
        ])
        multi, blocks = invoke(
            "review_frame", filename=str(project), frame_index=1,
            backgrounds=["#303034", "mc_slot", "checker"], show_grid=True, save_preview_to=str(saved_preview),
        )
        assert Path(multi["saved_preview_png"]) == saved_preview
        assert saved_preview.read_bytes() == b64decode(blocks[0]["data"])
        session_preview = Path(multi["preview_png"])

        hud_only, _ = invoke("review_frame", filename=str(project), frame_index=1, backgrounds=["#303034"], grid_mode="none")
        with Image.open(hud_only["preview_png"]) as img:
            r, g, b, a = img.getpixel((0, 0))
            assert a == 255 and 52 <= r <= 57 and 35 <= g <= 39 and 80 <= b <= 84
            assert img.getpixel((8, 0)) == (255, 0, 0, 255)

        # Stable character palette across edits when passing before_id.
        base_review, _ = invoke("review_frame", filename=str(project), frame_index=1)
        red_key = next(k for k, v in base_review["map"]["palette"].items() if v.lower() == "#ff0000")
        invoke("draw_sprite_maps", filename=str(project), maps=[{"layer_name": "body", "frame_index": 1, "rows": ["..C."], "palette": {"C": "#000001"}}])
        next_review, _ = invoke("review_frame", filename=str(project), frame_index=1, before_id=base_review["snapshot_id"])
        assert next_review["map"]["palette"][red_key].lower() == "#ff0000"

        # Diagnostic views + thumbnails on 64x64 native project.
        invoke("create_canvas", filename=str(icon), width=64, height=64, initial_layers=["panel"])
        invoke("draw_sprite_maps", filename=str(icon), palette={"R": "#FF000080", "B": "#0000FF"}, maps=[
            {"layer_name": "panel", "frame_index": 1, "x": 0, "y": 0, "rows": ["RB"]},
        ])
        compact, images = invoke(
            "review_frame", filename=str(icon), frame_index=1, preview_scale="auto",
            thumbnail_sizes=["native", 32, 64, 128], backgrounds=["mc_dark", "mc_slot", "light", "checker"],
        )
        assert compact["preview_scale"] == 6
        with Image.open(BytesIO(b64decode(images[0]["data"]))) as strip:
            assert strip.size == (1576, 551)

        diag, diag_imgs = invoke(
            "review_frame", filename=str(icon), frame_index=1, region={"x": 0, "y": 0, "width": 2, "height": 1},
            layer_name=["panel"], preview_mode="both", grid_mode="none", preview_scale=1,
            diagnostic_views=["grayscale", "silhouette"], tile_preview=True,
        )
        assert [p["view"] for p in diag["previews"]] == [
            "color", "color", "grayscale", "silhouette", "tile", "grayscale", "silhouette", "tile",
        ]
        assert len(diag_imgs) == 8

        # Quality inspection coordinates chained through `review_frame` -> `next`.
        invoke("create_canvas", filename=str(tile_proj), width=12, height=8, initial_layers=["tile"])
        invoke("draw_sprite_maps", filename=str(tile_proj), palette={"A": "#AA2244", "B": "#22AA4480"}, maps=[
            {"layer_name": "tile", "frame_index": 1, "x": 6, "y": 3, "rows": ["A..B", "A..."]},
        ])
        reviewed_doc = invoke_reply(
            "review_frame", filename=str(tile_proj), frame_index=1,
            region={"x": 6, "y": 3, "width": 4, "height": 2}, layer_name=["tile"], preview_mode="layer",
        )["structuredContent"]
        inspect_step = next(s for s in reviewed_doc["next"] if s["tool"] == "call_tool")
        basic, _ = invoke(inspect_step["tool"], **inspect_step["args"])
        assert basic["source"] == "cel" and basic["alpha"]["samples"] == [[9, 3]]
        measured_doc = invoke_reply("call_tool", name="inspect_pixel_quality", arguments={
            **inspect_step["args"]["arguments"], "checks": ["seams", "symmetry"], "sample_limit": 0,
            "symmetry_axis": {"orientation": "vertical", "coordinate": 7.5},
        })["structuredContent"]
        tile_step = next(s for s in measured_doc["next"] if s["args"].get("tile_preview"))
        assert invoke(tile_step["tool"], **tile_step["args"])[0]["region"] == {"x": 6, "y": 3, "width": 4, "height": 2}

    assert saved_preview.is_file() and not session_preview.exists()


def test_review_independent_render_layer_previews_capacity_and_hidden_cels(new_sprite, tmp_path, monkeypatch):
    # 1. Composite review matches independent CLI render (including group opacity, hidden group, and tilemap).
    filename = new_sprite(8, 8)
    run(canvas.add_group(filename=filename, group_name="visible"))
    run(canvas.add_layer(filename=filename, layer_name="ink", group=["visible"]))
    run(sprite_map.draw_sprite_maps(filename=filename, maps=map_edits([{
        "layer_name": ["visible", "ink"], "frame_index": 1, "rows": ["AB"], "palette": {"A": "#1234567f", "B": "#ff0000"},
    }])))
    run(animation.set_cel_position(filename=filename, layer_name=["visible", "ink"], frame_index=1, x=1, y=2))
    run(animation.set_layer_opacity(filename=filename, layer_name=["visible"], opacity=128))
    run(tilemap.create_tilemap_layer(filename=filename, layer_name="tiles", tile_width=2, tile_height=2))
    run(tilemap.draw_on_tile(filename=filename, layer_name=["tiles"], tile_index=1, pixels=[{"x": 0, "y": 0, "color": "#00ff007f"}]))
    run(tilemap.set_tiles(filename=filename, layer_name=["tiles"], frame_index=1, tiles=[{"col": 3, "row": 3, "tile_index": 1}]))
    expected = frame_image(filename, 1, tmp_path)
    observed = _observe_execution(monkeypatch, filename)
    result = payload(run(review.review_frame(filename=filename, frame_index=1)))
    assert observed == {"processes": 1, "commits": 0}
    assert _decode_grid(result["map"]).tobytes() == expected.tobytes()
    assert "image layers" in failure(quality.ensure_layers_present(filename=filename, layer_names=[["tiles"]]))

    # 2. Layer review previews, over-capacity (>62 colors) diff fallback, and hidden cel RGBA comparison.
    layered = new_sprite(8, 8)
    run(canvas.add_group(filename=layered, group_name="art"))
    run(canvas.add_layer(filename=layered, layer_name="ink", group=["art"]))
    run(canvas.add_layer(filename=layered, layer_name="empty"))
    run(sprite_map.draw_sprite_maps(filename=layered, palette={"A": "#f00", "B": "#1234567f"}, maps=map_edits([
        {"layer_name": "base", "frame_index": 1, "rows": ["A"]},
        {"layer_name": ["art", "ink"], "frame_index": 1, "rows": ["B"], "x": 1, "y": 1},
    ])))
    run(animation.set_layer_visibility(filename=layered, layer_name=["art"], visible=False))
    req = {"filename": layered, "frame_index": 1, "layer_names": [["art", "ink"], "base", "empty"],
           "region": {"x": -1, "y": 0, "width": 4, "height": 3}}
    both = payload(run(review.review_frame(**req, preview_mode="both")))
    assert [cel["status"] for cel in both["cels"]] == ["exact", "exact", "missing_cel"]

    hidden_req = dict(filename=layered, frame_index=1, layer_name=["art", "ink"], region={"x": 0, "y": 1, "width": 3, "height": 1})
    before_hidden = payload(run(review.review_frame(**hidden_req)))
    snap = {key: before_hidden[key] for key in ("filename", "frame", "region", "map", "cel")}
    run(sprite_map.draw_sprite_maps(filename=layered, maps=map_edits([before_hidden["cel"]["edit"] | {"rows": ["..."]}])))
    hidden_diff = payload(run(review.review_frame(**hidden_req, before=snap)))
    assert hidden_diff["changes"] == {
        "composite": {"changed_pixels": 0, "changed_bounds": None},
        "cel": {"changed_pixels": 1, "changed_bounds": {"x": 1, "y": 1, "width": 1, "height": 1}},
    }

@pytest.mark.skipif(os.name != "nt", reason="Windows path spellings")
def test_snapshot_id_over_capacity_and_windows_path_variants(new_sprite, tmp_path):
    project = Path(new_sprite(8, 8))
    other = new_sprite(8, 8)
    run(sprite_map.draw_sprite_maps(filename=str(project), maps=map_edits([{
        "layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#f00"},
    }])))
    with connected_server(env={"ASERITE_MCP_WORKSPACE": str(tmp_path)}) as (send, receive):
        target = {"frame_index": 1, "layer_name": ["ink"]}
        first = call(send, receive, "review_frame", target | {"filename": str(project)})["structuredContent"]["data"]
        before = {key: first[key] for key in ("filename", "frame", "region", "map", "cel")}
        variant = project.as_posix()
        variant = variant[0].swapcase() + variant[1:]
        unchanged = {"changed_pixels": 0, "changed_bounds": None}
        for path in (variant, project.name, ""):
            res = call(send, receive, "review_frame", target | {"filename": path, "before": before})
            assert res["structuredContent"]["data"]["changes"] == {"composite": unchanged, "cel": unchanged}
        mismatch = call(send, receive, "review_frame", target | {"filename": other, "before": before})
        assert mismatch["isError"] and "same absolute filename" in mismatch["content"][0]["text"]

        filled = call(send, receive, "call_tool", {"name": "draw_pixels_at", "arguments": {
            "filename": str(project), **target,
            "pixels": [{"x": i % 8, "y": i // 8, "color": f"#{i:02x}1234"} for i in range(64)],
        }})
        assert not filled["isError"]
        over = call(send, receive, "review_frame", target | {"filename": str(project)})["structuredContent"]["data"]
        assert over["cel"]["status"] == "palette_capacity"
        call(send, receive, "draw_sprite_maps", {
            "filename": str(project), "maps": [{**target, "rows": ["A"], "palette": {"A": "#fff"}}],
        })
        compared = call(send, receive, "review_frame", target | {"filename": str(project), "before_id": over["snapshot_id"]})
        assert compared["structuredContent"]["data"]["changes"]["cel"]["changed_pixels"] == 1


def test_contact_sheet_visible_readback_onion_skin_and_large_pixel_budget(new_sprite, tmp_path, monkeypatch):
    first = tmp_path / "normal_potion.aseprite"
    second = tmp_path / "splash_potion.aseprite"
    ref_png = tmp_path / "vanilla_potion.png"
    gif = tmp_path / "animated.gif"
    saved_sheet = tmp_path / "set_sheet.png"

    run(canvas.create_canvas(4, 4, filename=str(first), initial_layers=["ink"]))
    run(animation.add_frames(filename=str(first), count=1))
    run(sprite_map.draw_sprite_maps(filename=str(first), maps=map_edits([
        {"layer_name": "ink", "frame_index": 1, "rows": ["AA"], "palette": {"A": "#ff0000"}},
        {"layer_name": "ink", "frame_index": 2, "rows": [".B"], "palette": {"B": "#00ff00"}},
    ])))
    run(slices.create_slice(filename=str(first), name="left", x=0, y=0, width=2, height=4))
    run(slices.create_slice(filename=str(first), name="right", x=2, y=0, width=2, height=4))
    run(canvas.create_canvas(4, 4, filename=str(second), initial_layers=["ink"]))
    run(sprite_map.draw_sprite_maps(filename=str(second), maps=map_edits([{"layer_name": "ink", "frame_index": 1, "rows": ["CC"], "palette": {"C": "#0000ff"}}])))
    Image.new("RGBA", (4, 4), (255, 255, 0, 255)).save(ref_png)
    Image.new("RGB", (4, 4), "#123456").save(gif)

    state.set_active_file(str(first))
    observed = _observe_execution(monkeypatch)
    multi = payload(run(review.review_contact_sheet(
        filenames=[str(first), str(second), str(ref_png), str(gif)],
        backgrounds=["mc_hud", "mc_slot"], scale="auto", save_preview_to=str(saved_sheet),
    )))
    assert observed["processes"] == 1 and state.get_active_file() == str(first)
    assert [e["label"] for e in multi["entries"]] == ["normal_potion", "splash_potion", "vanilla_potion", "animated"]
    assert Path(multi["saved_preview_png"]) == saved_sheet and saved_sheet.is_file()
    assert multi["preview_scale"] == 16
    with Image.open(saved_sheet) as sheet:
        for entry, rgb in zip(multi["entries"], ["ff0000", "0000ff", "ffff00", "123456"], strict=True):
            for box in entry["content_boxes"]:
                assert sheet.getpixel((box["x"], box["y"])) == (*bytes.fromhex(rgb), 255)

    observed["processes"] = 0
    assert [e["frame"] for e in payload(run(review.review_contact_sheet(filename=str(first), frame_indices=[1, 2], scale=4)))["entries"]] == [1, 2]
    assert observed["processes"] == 1

    observed["processes"] = 0
    assert [e["slice_name"] for e in payload(run(review.review_contact_sheet(filename=str(first), slice_names=["left", "right"], scale=4)))["entries"]] == ["left", "right"]
    assert observed["processes"] == 1

    # Visible readback, compare_frames, and render_onion_skin.
    onion = tmp_path / "onion.png"
    diff = payload(run(analysis.compare_frames(filename=str(first), frame_a=1, frame_b=2)))
    assert diff["changed_pixels"] == 2 and diff["changed_bounds"] == {"x": 0, "y": 0, "width": 2, "height": 1}
    onion_res = payload(run(analysis.render_onion_skin(filename=str(first), frame_index=2, before=0, after=0, scale=1, save_preview_to=str(onion))))
    assert onion_res["files"] == [str(onion)] and onion.is_file()

    # Large 256x256 pixel read fits output budget.
    big = new_sprite(256, 256)
    run(drawing.draw_rectangle_at(filename=big, layer_name="ink", frame_index=1, x=0, y=0, width=256, height=256, color="#123456", fill=True))
    pixels = payload(run(pixel_read.get_pixels_rect(filename=big, layer_name="ink", frame_index=1, region=Region(x=0, y=0, width=256, height=256))))
    assert len(pixels) == 256 * 256
