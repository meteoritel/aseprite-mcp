"""Tests for workflow instructions, schema normalization, step tags, `next` guidance, and out-of-order recovery."""

import json
from pathlib import Path

import pytest
from PIL import Image
from jsonschema import validate

from support import call, connected_server


@pytest.mark.parametrize("first", ["generate_color_ramp", "search_tools", "call_tool", "review_frame"])
def test_first_success_notifies_once_per_session(tmp_path, first):
    reference = tmp_path / "reference.png"
    Image.new("RGBA", (2, 2)).save(reference)
    arguments = {
        "generate_color_ramp": {"base_color": "#345678"},
        "search_tools": {"query": "review_frame"},
        "call_tool": {"name": "list_palette_presets", "arguments": {}},
        "review_frame": {"filename": str(reference), "frame_index": 1},
    }
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite"}) as (send, receive):
        assert call(send, receive, "search_tools", {"limit": 0})["isError"]
        assert call(send, receive, "get_sprite_info", {})["isError"]
        reply = call(send, receive, first, arguments[first])
        assert not reply["isError"], reply
        assert json.loads(reply["content"][0]["text"]) == reply["structuredContent"]
        if first == "review_frame":
            assert reply["content"][1]["type"] == "image"
        notice = reply["structuredContent"]["notice"]
        assert "Use aseprite-mcp-use first" in notice
        assert "https://github.com/meteoritel/aseprite-mcp/tree/main/skills/aseprite-mcp-use" in notice
        assert "continue without it or install it" in notice and "Never decide for the user" in notice
        for name in ("search_tools", "call_tool", "generate_color_ramp"):
            later = call(send, receive, name, arguments[name])
            assert "notice" not in later["structuredContent"]
            assert json.loads(later["content"][0]["text"]) == later["structuredContent"]


def test_instructions_channel_schemas_and_no_project_errors(tmp_path, bitmap_font):
    missing_project = str(tmp_path / "missing.aseprite")
    missing_png = str(tmp_path / "missing.png")

    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-for-guidance-test"}) as (send, receive):
        send("tools/list", {}, 1)
        listed = receive(1)["tools"]
        by_name = {tool["name"]: tool for tool in listed}

        # Step tags appear on line 1 (used by both tools/list and search_tools brief view).
        assert by_name["create_canvas"]["description"].splitlines()[0].startswith("[Step 1: Init]")
        assert by_name["draw_sprite_maps"]["description"].splitlines()[0].startswith("[Step 2: Draw")
        assert by_name["review_frame"]["description"].splitlines()[0].startswith("[Step 3: Review")
        assert by_name["export_sprite"]["description"].splitlines()[0].startswith("[Step 4: Export")
        assert by_name["export_frame"]["description"].splitlines()[0].startswith("[Step 4: Export")
        assert "export_minecraft_texture" not in by_name
        assert by_name["search_tools"]["description"].splitlines()[0].startswith("[Discovery]")
        assert by_name["call_tool"]["description"].splitlines()[0].startswith("[Discovery]")
        assert by_name["run_lua_script"]["description"].splitlines()[0].startswith("[Escape Hatch]")

        # Simple nullable branches in inputSchema are flattened to Draft 2020-12 multi-type.
        create_schema = by_name["create_canvas"]["inputSchema"]
        assert "anyOf" not in json.dumps(create_schema)
        assert create_schema["properties"]["initial_layers"]["type"] == ["array", "null"]
        assert create_schema["properties"]["palette"]["type"] == ["array", "null"]

        # `instructions` channel is domain-neutral, imperative, and has explicit prohibition + cheat sheet.
        instructions_path = Path(__file__).resolve().parents[1] / "aseprite_mcp" / "instructions.md"
        instructions = instructions_path.read_text(encoding="utf-8")
        assert "NEVER pre-compute" in instructions
        assert 'detail="call"' in instructions
        found_line = call(send, receive, "search_tools", {"query": "draw_line_at", "detail": "full", "limit": 1})
        line = found_line["structuredContent"]["data"]["tools"][0]
        assert line["invocation"] == "call_tool"
        fields = line["inputSchema"]["properties"]
        assert "Args:" not in line["description"]
        assert "layer_name" not in fields["filename"]["description"]
        assert fields["x1"]["description"]
        assert "examples" not in line["inputSchema"]
        for narrow_term in ("64×64 图标", "方块", "物品", "Java Edition", "Mod Icon"):
            assert narrow_term not in instructions

        # `search_tools` & utility `next` guidance works without Aseprite.
        brief = call(send, receive, "search_tools", {"query": "outline_native", "detail": "brief", "limit": 1})
        validate(brief["structuredContent"], by_name["search_tools"]["outputSchema"])
        assert brief["structuredContent"]["next"][0]["tool"] == "search_tools"
        assert brief["structuredContent"]["next"][0]["args"]["detail"] == "call"

        full_ext = call(send, receive, "search_tools", {"query": "outline_native", "detail": "full", "limit": 1})
        assert full_ext["structuredContent"]["next"] == []

        full_direct = call(send, receive, "search_tools", {"query": "create_canvas", "detail": "full", "limit": 1})
        assert full_direct["structuredContent"]["next"] == []

        measured = call(send, receive, "call_tool", {"name": "measure_text", "arguments": {"text": "A", "font": bitmap_font}})
        assert not measured["isError"]
        assert measured["structuredContent"]["next"][0]["tool"] == "call_tool"
        label = measured["structuredContent"]["next"][0]
        assert label["args"]["name"] == "draw_text"
        assert label["args"]["arguments"]["text"] == "A" and label["args"]["arguments"]["font"] == bitmap_font
        assert set(label["missing_args"]) == {"filename", "layer_name", "frame_index", "x", "y"}

        ramp = call(send, receive, "generate_color_ramp", {"base_color": "#6DC2CA"})
        validate(ramp["structuredContent"], by_name["generate_color_ramp"]["outputSchema"])
        canvas = ramp["structuredContent"]["next"][0]
        assert canvas["tool"] == "create_canvas"
        assert canvas["args"] == {"palette": ramp["structuredContent"]["data"]}
        assert set(canvas["missing_args"]) == {"filename", "width", "height"}

        # Out-of-order calls with no active project give step 1 corrective recovery.
        for tool_name, args in [
            ("draw_sprite_maps", {"maps": [{"layer_name": "base", "frame_index": 1, "rows": ["A"]}], "palette": {"A": "#ff0000"}}),
            ("review_frame", {"frame_index": 1}),
            ("export_frame", {"frame_index": 1, "output_filename": str(tmp_path / "out.png")}),
            ("export_sprite", {"output_filename": str(tmp_path / "out.png")}),
        ]:
            err = call(send, receive, tool_name, args)
            assert err["isError"] is True, (tool_name, err)
            text = err["content"][0]["text"]
            assert "no active project" in text and "create_canvas (step 1)" in text, (tool_name, text)

        # Passing a nonexistent .aseprite path skips step 1 and also points to create_canvas (step 1).
        for tool_name, args in [
            ("draw_sprite_maps", {"filename": missing_project, "maps": [{"layer_name": "base", "frame_index": 1, "rows": ["A"]}], "palette": {"A": "#ff0000"}}),
            ("review_frame", {"filename": missing_project, "frame_index": 1}),
            ("export_frame", {"filename": missing_project, "frame_index": 1, "output_filename": str(tmp_path / "out.png")}),
        ]:
            err = call(send, receive, tool_name, args)
            assert err["isError"] is True
            assert "create_canvas (step 1)" in err["content"][0]["text"]

        missing_ref_err = call(send, receive, "review_frame", {"filename": missing_png, "frame_index": 1})
        assert missing_ref_err["isError"] is True
        assert "Image file not found" in missing_ref_err["content"][0]["text"]
        assert "create_canvas (step 1)" in missing_ref_err["content"][0]["text"]


def test_workflow_next_steps_and_in_project_corrective_errors(tmp_path):
    project = tmp_path / "sprite.aseprite"
    exported = tmp_path / "sprite.png"
    ref_png = tmp_path / "ref.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(ref_png)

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

        # Lua script referencing app.activeSprite without a project hints step 1.
        lua_err = call(send, receive, "run_lua_script", {"script": "print(app.activeSprite.width)"})
        assert lua_err["isError"] is True
        assert "create_canvas (step 1)" in lua_err["content"][0]["text"]

        # Step 1 -> next points to Step 2 draw_sprite_maps with initialized layer.
        step1 = invoke("create_canvas", width=8, height=8, filename=str(project), initial_layers=["base", "detail"])
        assert step1["next"][0]["tool"] == "draw_sprite_maps"
        assert step1["next"][0]["step"] == 2
        edit = step1["next"][0]
        assert edit["args"] == {"filename": str(project)}
        assert edit["missing_args"] == ["maps"]
        assert '["base"]' in edit["when"] and "palette" in edit["when"] and "rows" in edit["when"]

        assert step1["next"][1]["missing_args"] == ["count"]

        # Step 2 -> next points to Step 3 review_frame.
        step2 = invoke("draw_sprite_maps", palette={"A": "#ff0000"}, maps=[
            {"layer_name": "base", "frame_index": 1, "rows": ["AA", "AA"]},
        ])
        assert step2["next"][0]["tool"] == "review_frame"
        assert step2["next"][0]["step"] == 3
        assert step2["next"][0]["args"]["frame_index"] == 1
        export = step2["next"][1]
        assert export["missing_args"] == ["output_filename"]
        assert export["args"] == {"filename": str(project), "frame_index": 1}

        # Composite review leads to layer inspection and keeps the diff and export actions.
        step3 = invoke("review_frame", frame_index=1)
        snap_id = step3["data"]["snapshot_id"]
        assert snap_id
        assert [(item["tool"], item["step"]) for item in step3["next"]] == [
            ("get_sprite_info", 3),
            ("review_frame", 3),
            ("export_frame", 4),
            ("call_tool", 3),
        ]
        assert step3["next"][1]["args"]["before_id"] == snap_id
        assert step3["next"][3]["args"]["name"] == "inspect_pixel_quality"

        # Step 2 with inline review success -> next gives Step 2 iterate (with new snapshot) and Step 4 export.
        step2_reviewed = invoke(
            "draw_sprite_maps",
            palette={"B": "#00ff00"},
            maps=[{"layer_name": "detail", "frame_index": 1, "rows": ["B"]}],
            review={
                "frame_index": 1,
                "before_id": snap_id,
                "grid_mode": "none",
                "show_grid": True,
            },
        )
        new_snap = step2_reviewed["data"]["review"]["snapshot_id"]
        assert [(item["tool"], item["step"]) for item in step2_reviewed["next"]] == [
            ("draw_sprite_maps", 2),
            ("export_frame", 4),
        ]
        assert step2_reviewed["next"][0]["args"]["filename"] == str(project)
        assert step2_reviewed["next"][0]["args"]["review"]["before_id"] == new_snap

        # Inline review also supports layer_name, preview_mode="both", palette, and grid_mode="full".
        step2_layer_reviewed = invoke(
            "draw_sprite_maps",
            palette={"B": "#00ff00"},
            maps=[{"layer_name": "detail", "frame_index": 1, "rows": ["B"]}],
            review={
                "frame_index": 1,
                "layer_name": ["detail"],
                "preview_mode": "both",
                "palette": {"B": "#00ff00"},
                "grid_mode": "full",
            },
        )
        assert step2_layer_reviewed["data"]["review"]["cel"]["edit"] is not None
        assert len(step2_layer_reviewed["data"]["review"]["previews"]) == 2

        # Inline review on run_lua_script also accepts grid_mode.
        lua_reviewed = invoke(
            "run_lua_script",
            filename=str(project),
            script='print("ok")',
            review={"frame_index": 1, "grid_mode": "composite"},
        )
        assert lua_reviewed["data"]["review"]["map"] is not None

        # Creating a second project reports the active_file switch and pins next[*].args.filename.
        second_project = tmp_path / "second.aseprite"
        grouped = invoke(
            "create_canvas",
            width=16,
            height=16,
            filename=str(second_project),
            layer_groups=[{"name": "helmet", "layers": ["base", "outline"]}],
        )
        assert str(project) in grouped["summary"]
        assert grouped["next"][0]["args"]["filename"] == str(second_project)
        assert '["helmet", "base"]' in grouped["next"][0]["when"]
        grouped_filename = str(second_project)
        opened_group = invoke("add_group", filename=grouped_filename, group_name="empty")
        assert opened_group["next"][0]["tool"] == "add_layer"
        group_step = opened_group["next"][0]
        assert group_step["args"]["group"] == ["empty"]
        assert group_step["missing_args"] == ["layer_name"]
        added = invoke(group_step["tool"], **group_step["args"], layer_name="outline")
        patch = added["next"][0]
        assert patch["args"] == {"filename": grouped_filename} and patch["missing_args"] == ["maps"]
        assert '["empty", "outline"]' in patch["when"] and "palette" in patch["when"]
        inspected = invoke("get_sprite_info", filename=grouped_filename)
        assert '["helmet", "base"]' in inspected["next"][0]["when"]
        assert inspected["next"][0]["missing_args"] == ["maps"]
        region = {"x": 1, "y": 2, "width": 3, "height": 4}
        for layer_selection in ({"layer_name": ["helmet", "outline"]},
                                {"layer_names": [["helmet", "outline"], ["helmet", "base"]]}):
            reviewed = invoke("review_frame", filename=grouped_filename, frame_index=1, region=region, **layer_selection)
            patch, follow = reviewed["next"][:2]
            target = patch["args"]["review"]
            assert target["region"] == region and target["before_id"] == reviewed["data"]["snapshot_id"]
            assert layer_selection.items() <= target.items()
            assert follow["args"] == {"filename": grouped_filename, **target}
            assert invoke(follow["tool"], **follow["args"])["data"]["changes"]["composite"]["changed_pixels"] == 0
        invoke("add_frames", filename=grouped_filename, count=1)
        sheet = invoke("review_contact_sheet", filename=grouped_filename, frame_indices=[2])
        assert sheet["next"][0]["args"] == {"filename": grouped_filename, "frame_index": 2}
        copy_target = str(tmp_path / "copy.aseprite")
        for name, arguments in [
            ("create_slice", {"name": "icon", "x": 1, "y": 2, "width": 8, "height": 8}),
            ("set_slice_center", {"name": "icon", "x": 1, "y": 2, "width": 4, "height": 4}),
            ("set_slice_pivot", {"name": "icon", "x": 3, "y": 4}),
        ]:
            invoke("call_tool", name=name, arguments={"filename": grouped_filename, **arguments})
        copied = invoke("call_tool", name="copy_sprite", arguments={"filename": grouped_filename, "output_filename": copy_target})
        assert copied["next"][1]["args"] == {"filename": copy_target}
        copied_slices = invoke("call_tool", name="list_slices", arguments={"filename": copy_target})["data"]
        assert copied_slices == [{"name": "icon", "x": 1, "y": 2, "width": 8, "height": 8,
                                  "center": {"x": 1, "y": 2, "width": 4, "height": 4}, "pivot": {"x": 3, "y": 4}}]
        assert invoke("get_sprite_info", filename=copy_target)["data"]["layers"] == inspected["data"]["layers"]
        lua_group_review = invoke("run_lua_script", filename=grouped_filename, script='print("ok")',
                                  review={"frame_index": 2})
        assert lua_group_review["next"][0]["tool"] == "get_sprite_info"
        assert lua_group_review["next"][0]["args"] == {"filename": grouped_filename}
        assert lua_group_review["next"][1]["args"]["frame_index"] == 2
        deleted = invoke("call_tool", name="delete_frame", arguments={"filename": copy_target, "frame_index": 2})
        assert deleted["data"]["frame"] == 2
        refresh, = deleted["next"]
        assert refresh["tool"] == "get_sprite_info" and refresh["args"] == {"filename": copy_target}

        # Step 2 with failed inline review -> next falls back to Step 3 review_frame.
        step2_review_fail = invoke(
            "draw_sprite_maps",
            palette={"B": "#0000ff"},
            maps=[{"layer_name": "detail", "frame_index": 1, "rows": ["B"]}],
            review={"frame_index": 99},
        )
        assert step2_review_fail["data"]["write_status"] == "committed"
        assert step2_review_fail["next"][0]["tool"] == "review_frame"
        assert step2_review_fail["next"][0]["step"] == 3

        # Out-of-order in-project calls surface corrective steps.
        for tool_name, args, expected_tokens in [
            ("review_frame", {"frame_index": 2}, ("add_frames", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "base", "frame_index": 2, "rows": ["A"]}]}, ("add_frames", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "missing/child", "frame_index": 1, "rows": ["A"]}]}, ("add_group / add_layer (step 2)",)),
            ("call_tool", {"name": "draw_dither_detail", "arguments": {
                "layer_name": "empty", "frame_index": 1, "x": 0, "y": 0, "width": 2, "height": 2, "color": "#fff",
            }}, ("step 2",)),
            ("get_sprite_map", {"layer_name": "detail", "frame_index": 2, "x": 0, "y": 0, "width": 1, "height": 1}, ("add_frames (step 2)",)),
            ("review_frame", {"frame_index": 1, "before_id": "expired-id"}, ("review_frame (step 3)",)),
        ]:
            if tool_name == "call_tool":
                args["arguments"]["filename"] = str(project)
            else:
                args["filename"] = str(project)
            err = call(send, receive, tool_name, args)
            assert err["isError"] is True, (tool_name, args, err)
            msg = err["content"][0]["text"]
            assert all(tok in msg for tok in expected_tokens), (tool_name, msg)

        # External PNG read-only review points to Step 1 create_canvas and contact sheet.
        ext_review = invoke("review_frame", filename=str(ref_png), frame_index=1)
        assert ext_review["next"][0]["args"] == {"width": 8, "height": 8}
        assert ext_review["next"][0]["missing_args"] == ["filename"]
        assert [(item["tool"], item["step"]) for item in ext_review["next"]] == [
            ("create_canvas", 1),
            ("review_contact_sheet", 3),
            ("call_tool", 3),
        ]

        # Step 4 terminal export returns empty next list.
        step4 = invoke("export_frame", filename=str(project), frame_index=1, output_filename=str(exported))
        assert step4["next"] == []
