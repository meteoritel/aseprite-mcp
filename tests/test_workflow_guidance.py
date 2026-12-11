"""Tests for workflow instructions, schema normalization, step tags, `next` guidance, and out-of-order recovery."""

import json
from pathlib import Path

from PIL import Image
from jsonschema import Draft202012Validator, validate

from support import call, connected_server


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
        assert by_name["draw_sprite_map"]["description"].splitlines()[0].startswith("[Step 2: Draw")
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

        for tool in listed:
            Draft202012Validator.check_schema(tool["inputSchema"])
            Draft202012Validator.check_schema(tool["outputSchema"])
            assert "next" in tool["outputSchema"]["properties"]
            assert "$defs" not in tool["outputSchema"]
            assert set(tool["outputSchema"]["properties"]) == {"summary", "data", "next"}

        # `instructions` channel is domain-neutral, imperative, and has explicit prohibition + cheat sheet.
        instructions_path = Path(__file__).resolve().parents[1] / "aseprite_mcp" / "instructions.md"
        instructions = instructions_path.read_text(encoding="utf-8")
        assert "NEVER pre-compute" in instructions
        assert 'detail="full"' in instructions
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
        assert brief["structuredContent"]["next"][0]["args"]["detail"] == "full"

        full_ext = call(send, receive, "search_tools", {"query": "outline_native", "detail": "full", "limit": 1})
        assert full_ext["structuredContent"]["next"][0]["tool"] == "call_tool"
        assert full_ext["structuredContent"]["next"][0]["args"]["name"] == "outline_native"

        full_direct = call(send, receive, "search_tools", {"query": "create_canvas", "detail": "full", "limit": 1})
        assert full_direct["structuredContent"]["next"][0]["tool"] == "create_canvas"
        assert full_direct["structuredContent"]["next"][0]["step"] == 1

        measured = call(send, receive, "call_tool", {"name": "measure_text", "arguments": {"text": "A", "font": bitmap_font}})
        assert not measured["isError"]
        assert measured["structuredContent"]["next"][0]["tool"] == "call_tool"
        assert measured["structuredContent"]["next"][0]["args"]["name"] == "draw_text"

        ramp = call(send, receive, "generate_color_ramp", {"base_color": "#6DC2CA"})
        validate(ramp["structuredContent"], by_name["generate_color_ramp"]["outputSchema"])
        assert ramp["structuredContent"]["next"][0]["tool"] == "create_canvas"

        # Out-of-order calls with no active project give step 1 corrective recovery.
        for tool_name, args in [
            ("draw_sprite_maps", {"maps": [{"layer_name": "base", "frame_index": 1, "rows": ["A"]}], "palette": {"A": "#ff0000"}}),
            ("draw_sprite_map", {"layer_name": "base", "frame_index": 1, "rows": ["A"], "palette": {"A": "#ff0000"}}),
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

        def invoke(name, **arguments):
            reply = call(send, receive, name, arguments)
            assert not reply["isError"], reply
            payload_doc = reply["structuredContent"]
            validate(payload_doc, schemas[name])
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
        assert step1["next"][0]["args"]["maps"][0]["layer_name"] == "base"

        # Step 2 -> next points to Step 3 review_frame.
        step2 = invoke("draw_sprite_maps", palette={"A": "#ff0000"}, maps=[
            {"layer_name": "base", "frame_index": 1, "rows": ["AA", "AA"]},
        ])
        assert step2["next"][0]["tool"] == "review_frame"
        assert step2["next"][0]["step"] == 3
        assert step2["next"][0]["args"]["frame_index"] == 1

        # Step 3 (native) -> next gives Step 2 iterate, Step 3 diff with before_id, and Step 4 export.
        step3 = invoke("review_frame", frame_index=1)
        snap_id = step3["data"]["snapshot_id"]
        assert snap_id
        assert [(item["tool"], item["step"]) for item in step3["next"]] == [
            ("draw_sprite_maps", 2),
            ("review_frame", 3),
            ("export_frame", 4),
        ]
        assert step3["next"][1]["args"]["before_id"] == snap_id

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
        assert grouped["next"][0]["args"]["maps"][0]["layer_name"] == ["helmet", "base"]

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
            ("review_frame", {"frame_index": 2}, ("add_frame", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "base", "frame_index": 2, "rows": ["A"]}]}, ("add_frame", "step 2")),
            ("draw_sprite_maps", {"palette": {"A": "#fff"}, "maps": [{"layer_name": "missing/child", "frame_index": 1, "rows": ["A"]}]}, ("add_group / add_layer (step 2)",)),
            ("call_tool", {"name": "draw_dither_detail", "arguments": {
                "layer_name": "empty", "frame_index": 1, "x": 0, "y": 0, "width": 2, "height": 2, "color": "#fff",
            }}, ("step 2",)),
            ("get_sprite_map", {"layer_name": "detail", "frame_index": 2, "x": 0, "y": 0, "width": 1, "height": 1}, ("add_frames (step 2)",)),
            ("review_frame", {"frame_index": 1, "before_id": "expired-id"}, ("review_frame (step 3)",)),
        ]:
            err = call(send, receive, tool_name, args)
            assert err["isError"] is True, (tool_name, args, err)
            msg = err["content"][0]["text"]
            assert all(tok in msg for tok in expected_tokens), (tool_name, msg)

        # External PNG read-only review points to Step 1 create_canvas and contact sheet.
        ext_review = invoke("review_frame", filename=str(ref_png), frame_index=1)
        assert [(item["tool"], item["step"]) for item in ext_review["next"]] == [
            ("create_canvas", 1),
            ("review_contact_sheet", 3),
        ]

        # Step 4 terminal export returns empty next list.
        step4 = invoke("export_frame", filename=str(project), frame_index=1, output_filename=str(exported))
        assert step4["next"] == []
