"""End-to-end native Aseprite + MCP stdio tests for Minecraft Java plant review and export."""

from __future__ import annotations

from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
from jsonschema import validate
import pytest

from aseprite_mcp.core.contracts import BatchSpriteMapEdit, LayerGroupSpec
from aseprite_mcp.tools import animation, canvas, sprite_map
from support import call, connected_server, digest, run

pytestmark = pytest.mark.native


def _build_crop_project(path: Path) -> str:
    """Create a 6-frame 16x16 crop project with hidden draft layer, reverse tag, and non-tick durations."""
    filename = str(path)
    run(canvas.create_canvas(
        16, 16,
        filename=filename,
        layer_groups=[LayerGroupSpec(name="plant", layers=["stem", "top"])],
        initial_layers=["hidden_draft"],
    ))
    run(animation.add_frames(filename=filename, count=5, duration_ms=77))
    run(animation.set_layer_visibility(filename=filename, layer_name="hidden_draft", visible=False))

    # Paint bright magenta on the hidden layer across all frames — must never leak into review or export.
    hidden_maps = [
        BatchSpriteMapEdit(layer_name="hidden_draft", frame_index=frame, x=0, y=0, rows=["MMMM"] * 4)
        for frame in range(1, 7)
    ]
    run(sprite_map.draw_sprite_maps(filename=filename, palette={"M": "#ff00ff"}, maps=hidden_maps))

    # Frames 2..5 are the tagged "growth" sequence (frames 1 and 6 are outside the tag):
    # - Frame 2: short sprout with 1px bottom gap (rows y=13..14, empty y=15)
    # - Frame 3: medium stem + 1 semi-transparent pixel at (6, 9)
    # - Frame 4: taller leafy stage touching bottom
    # - Frame 5: mature flowering stage touching bottom
    run(sprite_map.draw_sprite_maps(
        filename=filename,
        palette={
            "G": "#2e8b3c",
            "L": "#5cc95c",
            "R": "#e04038",
            "S": "#ffaa2280",
        },
        maps=[
            BatchSpriteMapEdit(layer_name=["plant", "stem"], frame_index=2, x=7, y=13, rows=["GG", "GG"]),
            BatchSpriteMapEdit(layer_name=["plant", "stem"], frame_index=3, x=7, y=10, rows=["GG"] * 6),
            BatchSpriteMapEdit(layer_name=["plant", "top"], frame_index=3, x=6, y=9, rows=["S"]),
            BatchSpriteMapEdit(layer_name=["plant", "stem"], frame_index=4, x=7, y=7, rows=["GG"] * 9),
            BatchSpriteMapEdit(layer_name=["plant", "top"], frame_index=4, x=5, y=8, rows=["LL..LL"]),
            BatchSpriteMapEdit(layer_name=["plant", "stem"], frame_index=5, x=7, y=4, rows=["GG"] * 12),
            BatchSpriteMapEdit(layer_name=["plant", "top"], frame_index=5, x=6, y=3, rows=["RRRR", "R..R", "RRRR"]),
        ],
    ))
    # Set tag with reverse direction and non-50ms durations to confirm plant tools ignore both.
    run(animation.set_tag(filename=filename, name="growth", from_frame=2, to_frame=5, direction="reverse"))
    run(animation.set_frame_durations(
        filename=filename,
        frames=[animation.FrameDurationEdit(frame_index=frame, duration_ms=63 + frame * 7) for frame in range(1, 7)],
    ))
    return filename


def test_native_plant_review_and_export_lifecycle_over_stdio(tmp_path):
    project = _build_crop_project(tmp_path / "tomato.aseprite")
    original_digest = digest(project)

    mod_resources = tmp_path / "mod" / "src" / "main" / "resources"
    mod_resources.mkdir(parents=True)
    pack_mcmeta = mod_resources / "pack.mcmeta"
    pack_mcmeta.write_text('{"pack": {"pack_format": 34, "description": "example"}}\n', encoding="utf-8")

    with connected_server() as (send, receive):
        review_schema = call(send, receive, "search_tools", {
            "query": "review_minecraft_plant", "detail": "full", "limit": 1,
        })["structuredContent"]["data"]["tools"][0]["outputSchema"]
        export_schema = call(send, receive, "search_tools", {
            "query": "export_minecraft_plant", "detail": "full", "limit": 1,
        })["structuredContent"]["data"]["tools"][0]["outputSchema"]

        age_ranges = [[0, 1], [2, 3], [4, 6], [7, 7]]
        review_reply = call(send, receive, "call_tool", {
            "name": "review_minecraft_plant",
            "arguments": {
                "filename": project,
                "tag_name": "growth",
                "age_ranges": age_ranges,
                "cluster": True,
                "cluster_frame_index": 4,
            },
        })
        assert not review_reply["isError"], review_reply
        validate(review_reply["structuredContent"], review_schema)
        review_data = review_reply["structuredContent"]["data"]

        assert review_data["minecraft_version"] == "1.21.1"
        assert review_data["model_templates"] == ["cross", "crop"]
        assert review_data["views"] == ["isometric"]
        assert review_data["growth_property"] == "age"
        assert [(s["frame_index"], s["stage_index"], s["age_range"]) for s in review_data["stages"]] == [
            (2, 0, [0, 1]),
            (3, 1, [2, 3]),
            (4, 2, [4, 6]),
            (5, 3, [7, 7]),
        ]
        assert review_data["stages"][0]["bottom_gap"] == 1
        assert review_data["stages"][1]["semi_transparent_pixels"] == 1
        assert review_data["stages"][1]["semi_transparent_samples"] == [[6, 9]]
        assert [p["kind"] for p in review_data["previews"]] == ["overview", "cluster"]
        assert review_data["previews"][1]["frame_indices"] == [4]

        inline_pngs = [b64decode(block["data"]) for block in review_reply["content"] if block["type"] == "image"]
        assert len(inline_pngs) == 2
        with Image.open(BytesIO(inline_pngs[0])) as overview_img:
            assert overview_img.size == (review_data["previews"][0]["width"], review_data["previews"][0]["height"])
            # Hidden magenta layer must never appear in the rendered review image.
            colors = {rgba for _, rgba in (overview_img.convert("RGBA").getcolors(maxcolors=1_048_576) or [])}
            assert (255, 0, 255, 255) not in colors

        # Next steps carry forward known review params and flag missing export args.
        export_next = next(
            step for step in review_reply["structuredContent"]["next"]
            if step["tool"] == "call_tool" and step["args"]["name"] == "export_minecraft_plant"
        )
        assert export_next["args"]["arguments"] == {
            "filename": project,
            "minecraft_version": "1.21.1",
            "tag_name": "growth",
            "age_ranges": age_ranges,
            "dry_run": True,
        }
        assert export_next["missing_args"] == ["model_template", "block_id", "output_directory"]

        # Single-model review pre-fills model_template in the export next step.
        crop_review = call(send, receive, "call_tool", {
            "name": "review_minecraft_plant",
            "arguments": {"filename": project, "tag_name": "growth", "model_templates": ["crop"]},
        })
        assert not crop_review["isError"], crop_review
        crop_export_next = next(
            step for step in crop_review["structuredContent"]["next"]
            if step["tool"] == "call_tool" and step["args"]["name"] == "export_minecraft_plant"
        )
        assert crop_export_next["args"]["arguments"]["model_template"] == "crop"
        assert crop_export_next["missing_args"] == ["block_id", "output_directory"]

        # Export multi-stage crop with shared age ranges and custom growth_property on 1.21.4.
        # Warnings (semi-transparent pixel) and info (bottom gap) are reported without blocking export.
        export_reply = call(send, receive, "call_tool", {
            "name": "export_minecraft_plant",
            "arguments": {
                "filename": project,
                "model_template": "crop",
                "block_id": "example:crops/tomato",
                "output_directory": str(mod_resources),
                "minecraft_version": "1.21.4",
                "tag_name": "growth",
                "age_ranges": age_ranges,
                "growth_property": "maturity",
            },
        })
        assert not export_reply["isError"], export_reply
        validate(export_reply["structuredContent"], export_schema)
        assert export_reply["structuredContent"]["next"] == []
        receipt = export_reply["structuredContent"]["data"]

        assert receipt["block_id"] == "example:crops/tomato"
        assert receipt["minecraft_version"] == "1.21.4"
        assert receipt["resource_pack_format"] == 46
        assert receipt["growth_property"] == "maturity"
        assert any(d["code"] == "semi_transparent_pixels" and d["level"] == "warning" for d in receipt["diagnostics"])
        assert len(receipt["stages"]) == 4
        assert len(receipt["files"]) == 9  # 4 PNGs + 4 models + 1 blockstate

        for idx, stage in enumerate(receipt["stages"]):
            assert stage["stage_index"] == idx
            assert stage["frame_index"] == idx + 2
            assert stage["texture"] == f"example:block/crops/tomato_stage{idx}"
            assert stage["model"] == f"example:block/crops/tomato_stage{idx}"
            model_json = json.loads(Path(stage["model_file"]).read_text(encoding="utf-8"))
            assert model_json == {
                "parent": "minecraft:block/crop",
                "textures": {"crop": f"example:block/crops/tomato_stage{idx}"},
            }
            assert not Path(f"{stage['texture_file']}.mcmeta").exists()
            with Image.open(stage["texture_file"]) as tex:
                rgba = tex.convert("RGBA")
                assert rgba.size == (16, 16)
                assert rgba.getpixel((0, 0)) == (0, 0, 0, 0)  # hidden layer excluded

        # Stage 1 (frame 3) preserves original semi-transparent pixel verbatim on disk.
        with Image.open(receipt["stages"][1]["texture_file"]) as stage1_tex:
            assert stage1_tex.convert("RGBA").getpixel((6, 9)) == (255, 170, 34, 128)

        blockstate = json.loads(Path(receipt["blockstate_file"]).read_text(encoding="utf-8"))
        assert blockstate == {
            "variants": {
                "maturity=0": {"model": "example:block/crops/tomato_stage0"},
                "maturity=1": {"model": "example:block/crops/tomato_stage0"},
                "maturity=2": {"model": "example:block/crops/tomato_stage1"},
                "maturity=3": {"model": "example:block/crops/tomato_stage1"},
                "maturity=4": {"model": "example:block/crops/tomato_stage2"},
                "maturity=5": {"model": "example:block/crops/tomato_stage2"},
                "maturity=6": {"model": "example:block/crops/tomato_stage2"},
                "maturity=7": {"model": "example:block/crops/tomato_stage3"},
            }
        }
        assert pack_mcmeta.read_text(encoding="utf-8") == '{"pack": {"pack_format": 34, "description": "example"}}\n'

        # Single-frame export with explicit age_ranges maps multiple game ages to stage0.
        single_range = call(send, receive, "call_tool", {
            "name": "export_minecraft_plant",
            "arguments": {
                "filename": project,
                "model_template": "cross",
                "block_id": "example:bush",
                "output_directory": str(mod_resources),
                "frame_index": 5,
                "age_ranges": [[0, 2]],
            },
        })
        assert not single_range["isError"], single_range
        bush_state = json.loads(Path(single_range["structuredContent"]["data"]["blockstate_file"]).read_text(encoding="utf-8"))
        assert bush_state == {
            "variants": {
                "age=0": {"model": "example:block/bush_stage0"},
                "age=1": {"model": "example:block/bush_stage0"},
                "age=2": {"model": "example:block/bush_stage0"},
            }
        }

        static_args = {
            "filename": project, "model_template": "cross", "block_id": "example:crops/tomato",
            "output_directory": str(mod_resources), "frame_index": 5,
        }
        protected = call(send, receive, "call_tool", {"name": "export_minecraft_plant", "arguments": static_args})
        assert protected["isError"] and "overwrite='all'" in protected["content"][0]["text"]
        assert not (mod_resources / "assets/example/textures/block/crops/tomato.png").exists()
        static_replace = call(send, receive, "call_tool", {
            "name": "export_minecraft_plant", "arguments": {**static_args, "overwrite": "all"},
        })
        assert not static_replace["isError"], static_replace
        static_data = static_replace["structuredContent"]["data"]
        assert static_data["growth_property"] is None
        assert static_data["stages"][0]["texture"] == "example:block/crops/tomato"
        assert json.loads(Path(static_data["blockstate_file"]).read_text(encoding="utf-8")) == {
            "variants": {"": {"model": "example:block/crops/tomato"}}
        }
        for old_stage in receipt["stages"]:
            assert Path(old_stage["texture_file"]).is_file()
            assert Path(old_stage["model_file"]).is_file()

    # Source project remained completely untouched across all review & export operations.
    assert digest(project) == original_digest
    # Session preview PNGs expire after stdio session exits.
    for preview in review_data["previews"]:
        assert not Path(preview["preview_png"]).exists()


def test_native_hd_square_plant_and_empty_duplicate_diagnostics(tmp_path):
    hd_path = tmp_path / "hd_flower.aseprite"
    filename = str(hd_path)
    run(canvas.create_canvas(32, 32, filename=filename, initial_layers=["art"]))
    run(animation.add_frames(filename=filename, count=2, duration_ms=100))
    # Frame 1: completely transparent (warning: empty_frame)
    # Frames 2 and 3: identical visible pixels (info: duplicate_adjacent_stage)
    run(sprite_map.draw_sprite_maps(
        filename=filename,
        palette={"A": "#44bb55"},
        maps=[
            BatchSpriteMapEdit(layer_name="art", frame_index=2, x=15, y=20, rows=["AA"] * 12),
            BatchSpriteMapEdit(layer_name="art", frame_index=3, x=15, y=20, rows=["AA"] * 12),
        ],
    ))

    out_root = tmp_path / "hd_mod"
    with connected_server() as (send, receive):
        reply = call(send, receive, "call_tool", {
            "name": "export_minecraft_plant",
            "arguments": {
                "filename": filename,
                "model_template": "cross",
                "block_id": "example:hd_flower",
                "output_directory": str(out_root),
            },
        })
        assert not reply["isError"], reply
        data = reply["structuredContent"]["data"]
        codes = {(d["code"], d["level"], d["frame_index"]) for d in data["diagnostics"]}
        assert ("empty_frame", "warning", 1) in codes
        assert ("duplicate_adjacent_stage", "info", 3) in codes

        for stage in data["stages"]:
            with Image.open(stage["texture_file"]) as exported:
                assert exported.size == (32, 32)
