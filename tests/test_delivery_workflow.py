"""Decode delivered images and metadata, preserving projects and previous outputs on failure."""

import base64
from io import BytesIO
import json
from pathlib import Path

import pytest
from jsonschema import validate
from PIL import Image, ImageSequence
from mcp.server.mcpserver.exceptions import ToolError

from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core import state
from aseprite_mcp.tools import animation, canvas, drawing, export, slices, sprite_map
from support import call, connected_server, digest, frame_image, payload, run


def animated_project(new_sprite):
    filename = new_sprite()
    run(animation.add_frames(filename=filename, count=3, duration_ms=100))
    for frame, colour in enumerate(("#ff0000", "#00ff00", "#0000ff", "#ffff00"), 1):
        run(sprite_map.draw_sprite_maps(filename=filename, maps=[{
            "layer_name": "ink", "frame_index": frame, "rows": ["A"], "palette": {"A": colour},
        }]))
    run(animation.set_frame_durations(filename=filename, frames=[
        animation.FrameDurationEdit(frame_index=frame, duration_ms=duration)
        for frame, duration in ((2, 50), (3, 100), (4, 150))
    ]))
    return filename


@pytest.mark.parametrize("direction,indices", [
    ("forward", [0, 1, 2]), ("reverse", [2, 1, 0]),
    ("pingpong", [0, 1, 2, 1]), ("pingpong_reverse", [2, 1, 0, 1]),
])
def test_animation_delivery_maps_tag_frames_and_ticks(new_sprite, tmp_path, direction, indices):
    filename = animated_project(new_sprite)
    run(animation.set_tag(filename=filename, name="clip", from_frame=2, to_frame=4, direction=direction))
    original = digest(filename)
    result = payload(run(export.export_minecraft_texture(
        filename=filename, output_filename=str(tmp_path / "texture.png"), tag_name="clip",
    )))
    metadata = json.loads(Path(result["mcmeta"]).read_text())
    assert metadata["animation"] == {
        "width": 16, "height": 16, "interpolate": False,
        "frames": [{"index": index, "time": [1, 2, 3][index]} for index in indices],
    }
    assert [frame["source_frame"] for frame in result["frames"]] == [2, 3, 4]
    colours = [(0, 255, 0, 255), (0, 0, 255, 255), (255, 255, 0, 255)]
    with Image.open(result["png"]) as image:
        rgba = image.convert("RGBA")
        assert image.size == (16, 48)
        for index, colour in enumerate(colours):
            assert rgba.getpixel((0, index * 16)) == colour
            assert rgba.getpixel((1, index * 16)) == (0, 0, 0, 0)
    with Image.open(result["preview_png"]) as image:
        assert image.size == (128, 384)
        for index, colour in enumerate(colours):
            assert all(image.getpixel((x, y + index * 128)) == colour for x in range(8) for y in range(8))
            assert image.getpixel((8, index * 128)) == (0, 0, 0, 0)
    assert digest(filename) == original


@pytest.mark.parametrize("size", [16, 32])
def test_static_delivery_and_review_lifetime(new_sprite, tmp_path, size):
    filename = new_sprite(size, size)
    run(sprite_map.draw_sprite_maps(filename=filename, maps=[{
        "layer_name": "ink", "frame_index": 1, "rows": ["A"], "palette": {"A": "#1234567f"},
    }]))
    original = digest(filename)
    result = payload(run(export.export_minecraft_texture(
        filename=filename, output_filename=str(tmp_path / "static.png"),
    )))
    assert result["mcmeta"] is None
    assert not (tmp_path / "static.png.mcmeta").exists()
    with Image.open(result["png"]) as image:
        assert image.size == (size, size)
        assert image.convert("RGBA").getpixel((0, 0)) == (18, 52, 86, 127)
    with Image.open(result["preview_png"]) as image:
        assert image.size == (size * 8, size * 8)
        assert image.getpixel((7, 7)) == (18, 52, 86, 127)
    assert digest(filename) == original
    state.cleanup_review_directory()
    assert not Path(result["preview_png"]).exists()
    assert Path(result["png"]).exists()


def test_selected_static_delivery_and_sidecar_policy_over_stdio(new_sprite, tmp_path):
    filename = new_sprite()
    run(animation.add_frames(filename=filename, count=1))
    run(animation.set_tag(filename=filename, name="still", from_frame=2, to_frame=2))
    target, sidecar = tmp_path / "selected.png", tmp_path / "selected.png.mcmeta"
    with connected_server() as (send, receive):
        found = call(send, receive, "search_tools", {
            "query": "export_minecraft_texture", "detail": "full", "limit": 1,
        })
        schema = found["structuredContent"]["data"]["tools"][0]
        assert schema["invocation"] == "call_tool"

        def deliver(**arguments):
            result = call(send, receive, "call_tool", {"name": "export_minecraft_texture", "arguments": {
                "filename": filename, "output_filename": str(target), **arguments,
            }})
            assert not result["isError"], result
            validate(result["structuredContent"], schema["outputSchema"])
            data = result["structuredContent"]["data"]
            assert [frame["source_frame"] for frame in data["frames"]] == [2]
            assert Path(data["preview_png"]).is_file()
            return data

        assert deliver(frame_index=2)["mcmeta"] is None
        assert deliver(tag_name="still")["mcmeta"] is None
        assert not sidecar.exists()
        for existing in (b"{}\r\n", b'{"texture": {"blur": true}}\n'):
            sidecar.write_bytes(existing)
            assert deliver(tag_name="still")["mcmeta"] is None
            assert sidecar.read_bytes() == existing
        target_image = target.read_bytes()
        for existing in (b'{"animation": {}}', b"{bad", b"[]", b"\xff"):
            sidecar.write_bytes(existing)
            bad = call(send, receive, "call_tool", {"name": "export_minecraft_texture", "arguments": {
                "filename": filename, "output_filename": str(target), "frame_index": 2,
            }})
            assert bad["isError"], bad
            assert sidecar.name in bad["content"][0]["text"] and "emit_mcmeta='always'" in bad["content"][0]["text"]
            assert target.read_bytes() == target_image and sidecar.read_bytes() == existing
        for _ in range(2):
            data = deliver(frame_index=2, emit_mcmeta="always")
            assert Path(data["mcmeta"]) == sidecar and json.loads(sidecar.read_bytes()) == {}
    assert not Path(data["preview_png"]).exists()


def test_unrepresentable_timing_preserves_existing_outputs(new_sprite, tmp_path):
    filename = new_sprite()
    run(animation.add_frames(filename=filename, count=1, duration_ms=127))
    target = tmp_path / "texture.png"
    sidecar = tmp_path / "texture.png.mcmeta"
    target.write_bytes(b"old image")
    sidecar.write_bytes(b"old metadata")
    with pytest.raises(ToolError, match="Frame 2 duration 127.*set_frame_durations"):
        run(export.export_minecraft_texture(filename=filename, output_filename=str(target)))
    assert target.read_bytes() == b"old image"
    assert sidecar.read_bytes() == b"old metadata"


def test_export_without_new_artifact_does_not_move_reference(new_sprite, tmp_path, monkeypatch):
    filename = new_sprite()
    target = tmp_path / "texture.png"
    reference = tmp_path / "texture_reference.png"
    target.write_bytes(b"old image")
    reference.write_bytes(b"reference")
    original = AsepriteCommand.run_command

    async def no_artifact(args):
        if "--save-as" in args:
            return ""
        return await original(args)

    monkeypatch.setattr(AsepriteCommand, "run_command", staticmethod(no_artifact))
    with pytest.raises(ToolError, match="no output file"):
        run(export.export_frame(filename=filename, frame_index=1, output_filename=str(target)))
    assert target.read_bytes() == b"old image"
    assert reference.read_bytes() == b"reference"


def test_publish_failure_restores_existing_pair(new_sprite, tmp_path, monkeypatch):
    filename = new_sprite()
    target, sidecar = tmp_path / "texture.png", tmp_path / "texture.png.mcmeta"
    target.write_bytes(b"old image")
    sidecar.write_bytes(b"old metadata")
    original = export.os.replace

    def fail_metadata(source, destination):
        if Path(destination) == sidecar:
            raise OSError("metadata destination locked")
        return original(source, destination)

    monkeypatch.setattr(export.os, "replace", fail_metadata)
    with pytest.raises(ToolError, match="Could not publish"):
        run(export.export_minecraft_texture(filename=filename, output_filename=str(target), emit_mcmeta="always"))
    assert target.read_bytes() == b"old image"
    assert sidecar.read_bytes() == b"old metadata"


def test_named_indexed_slices_export_in_requested_order_over_stdio(tmp_path):
    source = tmp_path / "indexed.aseprite"
    run(AsepriteCommand.execute_user_script(f"""
        local spr = Sprite(4, 1, ColorMode.INDEXED)
        local palette = Palette(3)
        palette:setColor(0, Color{{r=0, g=0, b=0, a=0}})
        palette:setColor(1, Color{{r=255, g=153, b=34}})
        palette:setColor(2, Color{{r=1, g=2, b=3}})
        spr:setPalette(palette)
        local image = Image(4, 1, ColorMode.INDEXED)
        image:putPixel(0, 0, 1)
        image:putPixel(2, 0, 2)
        spr:newCel(spr.layers[1], 1, image, Point(0, 0))
        local hidden = spr:newLayer()
        local upper = image:clone()
        upper:putPixel(0, 0, 2)
        spr:newCel(hidden, 1, upper, Point(0, 0))
        hidden.isVisible = false
        spr:newSlice(Rectangle(0, 0, 2, 1)).name = "left"
        spr:newSlice(Rectangle(2, 0, 2, 1)).name = "right"
        spr:newSlice(Rectangle(3, 0, 2, 1)).name = "outside"
        spr:saveAs([=[{source.as_posix()}]=])
    """))
    expected = frame_image(str(source), 1, tmp_path)
    assert expected.getpixel((0, 0)) == (255, 153, 34, 255)
    assert expected.getpixel((2, 0)) == (1, 2, 3, 255)
    original = digest(source)

    with connected_server(env={"ASERITE_MCP_WORKSPACE": str(tmp_path)}) as (send, receive):
        discovery = call(send, receive, "search_tools", {"query": "套装纹理", "limit": 1, "detail": "full"})
        definition, = discovery["structuredContent"]["data"]["tools"]
        assert definition["name"] == "export_slices_to_minecraft" and definition["invocation"] == "call_tool"
        by_export = call(send, receive, "search_tools", {"query": "切片导出", "limit": 1})
        assert by_export["structuredContent"]["data"]["tools"][0]["name"] == definition["name"]

        def export_slices(names, directory):
            return call(send, receive, "call_tool", {"name": definition["name"], "arguments": {
                "filename": source.name, "slice_names": names, "output_directory": directory,
            }})

        result = export_slices(["right", "left"], "textures")
        assert result["isError"] is False, result
        validate(result["structuredContent"], definition["outputSchema"])
        deliveries = result["structuredContent"]["data"]
        assert [entry["slice_name"] for entry in deliveries] == ["right", "left"]
        for entry, offset in zip(deliveries, (2, 0)):
            assert Path(entry["png"]) == tmp_path / "textures" / f"{entry['slice_name']}.png"
            with Image.open(entry["png"]) as image:
                assert image.size == (2, 1)
                assert image.convert("RGBA").tobytes() == expected.crop((offset, 0, offset + 2, 1)).tobytes()
            assert json.loads(Path(entry["mcmeta"]).read_text(encoding="utf-8")) == {}

        result = export_slices(["left"], "subset")
        assert result["isError"] is False, result
        assert sorted(path.name for path in (tmp_path / "subset").iterdir()) == ["left.png", "left.png.mcmeta"]

        for names, message in [
            (["left", "missing"], "Slice not found: missing"),
            (["left", "outside"], "Slice outside the canvas: outside"),
            (["right", "right"], "unique"),
            (["left", "../escape"], "Invalid slice name"),
            (["con"], "Invalid slice name"),
        ]:
            failed = export_slices(names, "rejected")
            assert failed["isError"] is True, failed
            assert message in failed["content"][0]["text"], failed
            assert not (tmp_path / "rejected").exists()
        assert digest(source) == original

        assert call(send, receive, "add_frames", {"filename": source.name, "count": 1})["isError"] is False
        failed = export_slices(["left"], "animated")
        assert failed["isError"] is True, failed
        assert "single-frame" in failed["content"][0]["text"], failed
        assert not (tmp_path / "animated").exists()


def test_atlas_export_publishes_matching_png_and_named_slice_geometry(tmp_path):
    source = str(tmp_path / "atlas.aseprite")
    png, manifest = tmp_path / "atlas.png", tmp_path / "atlas.json"
    with connected_server() as (send, receive):
        def invoke(tool, **arguments):
            reply = call(send, receive, tool, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]

        def extension(tool, **arguments):
            return invoke("call_tool", name=tool, arguments={"filename": source, **arguments})

        invoke("create_canvas", width=256, height=160, filename=source)
        invoke("draw_sprite_maps", filename=source, maps=[{
            "layer_name": "Layer 1", "frame_index": 1, "x": 3, "y": 4,
            "rows": ["A"], "palette": {"A": "#9A342180"},
        }])
        extension("create_slice", name="WIDE", x=1, y=2, width=23, height=13)
        extension("create_slice", name="MARK", x=3, y=4, width=1, height=1)
        extension("set_slice_center", name="WIDE", x=4, y=2, width=14, height=8)
        extension("set_slice_pivot", name="WIDE", x=5, y=2)
        arguments = {"output_filename": str(png), "data_filename": str(manifest), "slice_names": ["WIDE", "MARK"]}

        definition, = invoke("search_tools", query="export_atlas", detail="full", limit=1)["data"]["tools"]
        result = extension("export_atlas", **arguments)
        validate(result, definition["outputSchema"])
        assert result["data"]["files"] == [str(png), str(manifest)]
        mapping = json.loads(manifest.read_bytes())
        assert (mapping["schema_version"], mapping["width"], mapping["height"]) == (1, 256, 160)
        assert mapping["sha256"] == digest(png).hex()
        assert list(mapping["sprites"]) == ["MARK", "WIDE"]
        assert mapping["sprites"]["WIDE"] == {
            "x": 1, "y": 2, "width": 23, "height": 13,
            "center": {"x": 4, "y": 2, "width": 14, "height": 8}, "pivot": {"x": 5, "y": 2},
        }
        with Image.open(png) as image:
            rgba = image.convert("RGBA")
            assert rgba.getpixel((3, 4)) == (154, 52, 33, 128)
            assert rgba.getpixel((1, 2))[3] == 0

        extension("delete_slice", name="MARK")
        extension("create_slice", name="MARK", x=11, y=12, width=1, height=1)
        extension("export_atlas", **arguments)
        assert json.loads(manifest.read_bytes())["sprites"]["MARK"] == {"x": 11, "y": 12, "width": 1, "height": 1}
        previous = digest(png), digest(manifest)

        extension("set_slice_center", name="WIDE", x=22, y=2, width=4, height=4)
        failed = call(send, receive, "call_tool", {"name": "export_atlas", "arguments": {"filename": source, **arguments}})
        assert failed["isError"] and "WIDE" in failed["content"][0]["text"] and "center" in failed["content"][0]["text"]
        assert (digest(png), digest(manifest)) == previous


def test_minecraft_gui_sprites_publish_native_nine_slice_metadata(tmp_path):
    project = str(tmp_path / "gui.aseprite")
    output = tmp_path / "assets" / "minecraft" / "textures" / "gui" / "sprites"
    with connected_server() as (send, receive):
        def invoke(tool, **arguments):
            result = call(send, receive, tool, arguments)
            assert not result["isError"], result
            return result["structuredContent"]

        def extension(tool, **arguments):
            return invoke("call_tool", name=tool, arguments={"filename": project, **arguments})

        invoke("create_canvas", width=32, height=28, filename=project)
        for name, width, height, center in (
            ("SYMMETRIC", 22, 22, {"x": 4, "y": 4, "width": 14, "height": 14}),
            ("ASYMMETRIC", 9, 8, {"x": 1, "y": 2, "width": 5, "height": 3}),
            ("EDGELESS", 8, 8, {"x": 0, "y": 0, "width": 8, "height": 8}),
            ("UNSET", 6, 6, None),
        ):
            extension("create_slice", name=name, x=0, y=0, width=width, height=height)
            if center is not None:
                extension("set_slice_center", name=name, **center)
        targets = [
            {"slice_name": "SYMMETRIC", "resource_path": "widget/button"},
            {"slice_name": "ASYMMETRIC", "resource_path": "widget/panel"},
            {"slice_name": "EDGELESS", "resource_path": "standalone"},
        ]
        definition, = invoke("search_tools", query="export_minecraft_gui_sprites", detail="full", limit=1)["data"]["tools"]
        result = extension(definition["name"], output_directory=str(output), targets=targets)
        validate(result, definition["outputSchema"])
        for delivery, dims, border in zip(result["data"], ((22, 22), (9, 8), (8, 8)), (
            4, {"left": 1, "right": 3, "top": 2, "bottom": 3}, {"left": 0, "right": 0, "top": 0, "bottom": 0},
        ), strict=True):
            with Image.open(delivery["png"]) as image:
                assert image.size == dims
            metadata = json.loads(Path(delivery["mcmeta"]).read_bytes())
            assert metadata == {"gui": {"scaling": {
                "type": "nine_slice", "width": dims[0], "height": dims[1], "border": border,
            }}}
        published = output / "widget" / "button.png.mcmeta"
        assert published.stat().st_size > 0
        before = digest(published)
        for invalid, message in (
            (targets[1] | {"resource_path": "widget/button"}, "distinct paths"),
            (targets[1] | {"resource_path": "../escape"}, "resource path"),
            (targets[1] | {"slice_name": "UNSET"}, "UNSET"),
        ):
            failure = call(send, receive, "call_tool", {"name": definition["name"], "arguments": {
                "filename": project, "output_directory": str(output), "targets": [targets[0], invalid],
            }})
            assert failure["isError"] and message in failure["content"][0]["text"], failure
            assert digest(published) == before


def test_group_slices_and_pngs_use_isolated_visible_composites(tmp_path):
    project = str(tmp_path / "icons.aseprite")
    png = tmp_path / "icon.png"
    with connected_server() as (send, receive):
        def invoke(tool, **arguments):
            reply = call(send, receive, tool, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]

        def call_extension(tool, **arguments):
            return call(send, receive, "call_tool", {"name": tool, "arguments": {"filename": project, **arguments}})

        def extension(tool, **arguments):
            reply = call_extension(tool, **arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]

        invoke("create_canvas", width=12, height=10, filename=project, layer_groups=[
            {"name": "icons", "layers": ["standalone", "empty"], "groups": [
                {"name": "button", "layers": ["base", "accent", "hidden"]},
            ]},
            {"name": "overlay", "layers": ["paint"]},
        ])
        for path, x, y, color in [
            (["icons", "standalone"], 5, 6, "#0000FF"),
            (["icons", "button", "base"], 2, 3, "#FF0000"),
            (["icons", "button", "accent"], 3, 4, "#00FF0080"),
            (["icons", "button", "hidden"], 0, 0, "#FFFFFF"),
            (["overlay", "paint"], 2, 3, "#FFFF00"),
        ]:
            invoke("draw_sprite_maps", filename=project, maps=[{
                "layer_name": path, "frame_index": 1, "x": x, "y": y, "rows": ["A"], "palette": {"A": color},
            }])
        invoke("set_layer_visibility", filename=project, layer_name=["icons", "button", "hidden"], visible=False)
        container = {"container_group": ["icons"]}
        created = extension("create_group_slices", **container, targets=[
            {"layer_name": "button", "slice_name": "BUTTON"},
            {"layer_name": "standalone", "slice_name": "STANDALONE"},
        ])
        assert created["data"] == [
            {"name": "BUTTON", "x": 2, "y": 3, "width": 2, "height": 2},
            {"name": "STANDALONE", "x": 5, "y": 6, "width": 1, "height": 1},
        ]
        saved = digest(project)
        for name, slice_name, reason in [("empty", "NO_PIXELS", "No visible pixels"), ("button", "BUTTON", "already exists")]:
            failure = call_extension("create_group_slices", **container, targets=[
                {"layer_name": name, "slice_name": slice_name},
            ])
            assert failure["isError"] and reason in failure["content"][0]["text"]
            assert digest(project) == saved

        result = extension("export_group_sprites", **container, targets=[{"layer_name": "button", "output_filename": str(png)}])
        assert result["data"]["files"] == [str(png)]
        with Image.open(png) as image:
            assert image.size == (2, 2)
            assert image.convert("RGBA").getpixel((0, 0)) == (255, 0, 0, 255)
            assert image.convert("RGBA").getpixel((1, 1)) == (0, 255, 0, 128)
        assert digest(project) == saved
        png_digest = digest(png)
        collision = call_extension("export_group_sprites", **container, targets=[
            {"layer_name": "button", "output_filename": str(png)},
            {"layer_name": "standalone", "output_filename": str(png)},
        ])
        assert collision["isError"] and str(png) in collision["content"][0]["text"]
        assert digest(project) == saved and digest(png) == png_digest

        extension("delete_slice", name="BUTTON")
        extension("create_slice", name="BUTTON", x=1, y=3, width=3, height=3)
        manifest = tmp_path / "icons.json"
        extension("export_atlas", output_filename=str(tmp_path / "icons.png"), data_filename=str(manifest), slice_names=["BUTTON"])
        assert json.loads(manifest.read_bytes())["sprites"]["BUTTON"] == {"x": 1, "y": 3, "width": 3, "height": 3}


def test_slice_batch_preserves_outputs_on_collision_and_publish_failure(new_sprite, tmp_path, monkeypatch):
    source = new_sprite(2, 1)
    run(slices.create_slice(filename=source, name="fresh", x=0, y=0, width=1, height=1))
    run(slices.create_slice(filename=source, name="saved", x=1, y=0, width=1, height=1))
    original = digest(source)
    saved_png, saved_metadata = tmp_path / "saved.png", tmp_path / "saved.png.mcmeta"
    saved_png.write_bytes(b"previous image")
    saved_metadata.write_bytes(b"previous metadata")
    fresh_png = tmp_path / "fresh.png"

    def export_batch():
        return run(export.export_slices_to_minecraft(
            filename=source, output_directory=str(tmp_path), slice_names=["fresh", "saved"],
        ))

    resolve = Path.resolve
    with monkeypatch.context() as patch:
        def resolve_alias(path, *args, **kwargs):
            return resolve(saved_png if path == fresh_png else path, *args, **kwargs)

        patch.setattr(Path, "resolve", resolve_alias)
        with pytest.raises(ToolError, match="distinct paths"):
            export_batch()

    replace = export.os.replace

    def fail_last_replacement(source_path, destination):
        if Path(destination) == saved_metadata:
            raise OSError("metadata destination locked")
        return replace(source_path, destination)

    monkeypatch.setattr(export.os, "replace", fail_last_replacement)
    with pytest.raises(ToolError, match="Could not publish"):
        export_batch()
    assert saved_png.read_bytes() == b"previous image"
    assert saved_metadata.read_bytes() == b"previous metadata"
    assert not fresh_png.exists() and not (tmp_path / "fresh.png.mcmeta").exists()
    assert digest(source) == original


@pytest.mark.parametrize("corruption", ["png", "json", "layout"])
def test_corrupt_delivery_is_rejected_before_publication(new_sprite, tmp_path, monkeypatch, corruption):
    filename = new_sprite()
    target, sidecar = tmp_path / "texture.png", tmp_path / "texture.png.mcmeta"
    target.write_bytes(b"old image")
    sidecar.write_bytes(b"old metadata")
    original = AsepriteCommand.run_command

    async def corrupt_output(args):
        output = await original(args)
        if "--sheet" in args:
            sheet = Path(args[args.index("--sheet") + 1])
            data = Path(args[args.index("--data") + 1])
            if corruption == "png":
                sheet.write_bytes(b"not a PNG")
            elif corruption == "json":
                data.write_text("{broken", encoding="utf-8")
            else:
                data.write_text(json.dumps({"frames": [{}]}), encoding="utf-8")
        return output
    monkeypatch.setattr(AsepriteCommand, "run_command", corrupt_output)
    with pytest.raises(ToolError):
        run(export.export_minecraft_texture(filename=filename, output_filename=str(target), emit_mcmeta="always"))
    assert target.read_bytes() == b"old image"
    assert sidecar.read_bytes() == b"old metadata"
    assert not list(tmp_path.glob(".aseprite-*-*"))


def test_numbered_png_export_publishes_only_this_sequence(new_sprite, tmp_path):
    filename = animated_project(new_sprite)
    reference = tmp_path / "texture_reference.png"
    reference.write_bytes(b"reference")
    result = run(export.export_sprite(filename=filename, output_filename=str(tmp_path / "texture.png")))
    outputs = sorted(path for path in tmp_path.glob("texture*.png") if path != reference)
    assert len(outputs) == 4
    for path, colour in zip(outputs, [(255,0,0,255), (0,255,0,255), (0,0,255,255), (255,255,0,255)]):
        assert str(path) in payload(result)["files"]
        with Image.open(path) as image:
            assert image.convert("RGBA").getpixel((0, 0)) == colour
    assert reference.read_bytes() == b"reference"


def test_export_tag_gif(sprite, tmp_path):
    run(animation.add_frames(filename=sprite, count=1, duration_ms=150))
    run(drawing.draw_pixels_at(filename=sprite, layer_name="body", frame_index=2,
        pixels=[{"x": 0, "y": 0, "color": "#00ff00"}]))
    run(animation.set_tag(filename=sprite, name="clip", from_frame=1, to_frame=2))
    out = tmp_path / "clip.gif"
    run(export.export_tag(filename=sprite, tag_name="clip", output_filename=str(out), scale=4))
    with Image.open(out) as image:
        assert image.size == (128, 128)
        assert image.n_frames == 2
        assert image.info["duration"] == 100
        image.seek(1)
        assert image.info["duration"] == 150
        assert image.convert("RGBA").getpixel((0, 0)) == (0, 255, 0, 255)


def test_slice_animation_gifs_use_fixed_bounds_and_tag_playback(new_sprite, tmp_path):
    source = animated_project(new_sprite)
    run(slices.create_slice(filename=source, name="left", x=0, y=0, width=2, height=2))
    run(slices.create_slice(filename=source, name="right", x=2, y=0, width=2, height=2))
    run(drawing.draw_pixels_at(filename=source, layer_name="ink", frame_index=3,
                               pixels=[{"x": 2, "y": 0, "color": "#ff00ff"}]))
    colors = ["#00ff00", "#0000ff", "#ffff00"]
    durations = [50, 100, 150]
    left, right = tmp_path / "left.gif", tmp_path / "right.gif"
    arguments = {"filename": source, "targets": [
        {"slice_name": "left", "output_filename": str(left)},
        {"slice_name": "right", "output_filename": str(right)},
    ]}

    with connected_server() as (send, receive):
        def extension(name, **kwargs):
            return call(send, receive, "call_tool", {"name": name, "arguments": kwargs})

        for direction, order in [
            ("forward", [0, 1, 2]), ("reverse", [2, 1, 0]),
            ("pingpong", [0, 1, 2, 1]), ("pingpong_reverse", [2, 1, 0, 1]),
        ]:
            edited = call(send, receive, "set_tag", {
                "filename": source, "name": "clip", "from_frame": 2, "to_frame": 4, "direction": direction,
            })
            assert not edited.get("isError"), edited
            assert edited["structuredContent"]["next"][1]["args"]["query"] == "export_animation_gifs"
            tagged = digest(source)
            exported = extension("export_animation_gifs", **arguments, tag_name="clip")
            assert not exported.get("isError"), exported
            data = exported["structuredContent"]["data"]
            assert data["files"] == [str(left), str(right)]
            artifact, other = data["gif_artifacts"]
            assert artifact["loop"] == 0 and artifact["has_transparency"]
            assert (other["width"], other["height"]) == (2, 2)
            with Image.open(left) as gif:
                assert gif.size == (2, 2)
                frames = [frame.convert("RGBA") for frame in ImageSequence.Iterator(gif)]
            pixels = [frame.getpixel((0, 0)) for frame in frames]
            assert ["#%02x%02x%02x" % pixel[:3] for pixel in pixels] == [colors[index] for index in order]
            assert all(frame.getpixel((1, 0))[3] == 0 for frame in frames)
            assert artifact["durations_ms"] == [durations[index] for index in order]
            assert digest(source) == tagged
        with Image.open(right) as gif:
            assert [frame.convert("RGBA").getpixel((0, 0))[3] for frame in ImageSequence.Iterator(gif)] == [0, 255, 0, 255]

        default = extension("export_animation_gifs", **arguments)
        assert default["structuredContent"]["data"]["gif_artifacts"][0]["frame_count"] == 4
        ranged = extension("export_animation_gifs", **arguments, start_frame=2, end_frame=3)
        actual = ranged["structuredContent"]["data"]["gif_artifacts"][0]
        assert actual["durations_ms"] == [50, 100]
        inspected = extension("inspect_gif", filename=str(left))
        assert inspected["structuredContent"]["data"] == actual

        existing = digest(left), digest(right)
        invalid_targets = [arguments["targets"][0], {"slice_name": "missing", "output_filename": str(right)}]
        for bad_targets, reason in [(invalid_targets, "Slice not found"), ([arguments["targets"][0]] * 2, "distinct paths")]:
            rejected = extension("export_animation_gifs", filename=source, targets=bad_targets)
            assert rejected["isError"] and reason in rejected["content"][0]["text"]
            assert (digest(left), digest(right)) == existing
        assert digest(source) == tagged


def test_group_animation_gifs_isolate_paths_and_keep_crop_origin(tmp_path):
    source = str(tmp_path / "groups.aseprite")
    run(canvas.create_canvas(
        8, 4, filename=source,
        layer_groups=[
            {"name": "top", "layers": ["paint", "hidden"]},
            {"name": "left", "groups": [{"name": "piece", "layers": ["ink"]}]},
            {"name": "right", "groups": [{"name": "piece", "layers": ["ink"]}]},
            {"name": "empty", "layers": ["ink"]},
        ],
    ))
    run(animation.add_frames(filename=source, count=2, duration_ms=80))
    run(sprite_map.draw_sprite_maps(filename=source, maps=[
        {"layer_name": ["top", "paint"], "frame_index": 1, "x": 1, "y": 1, "rows": ["R"]},
        {"layer_name": ["top", "paint"], "frame_index": 3, "x": 3, "y": 1, "rows": ["R"]},
        {"layer_name": ["top", "hidden"], "frame_index": 1, "x": 0, "y": 1, "rows": ["G"]},
        {"layer_name": ["left", "piece", "ink"], "frame_index": 1, "x": 1, "y": 1, "rows": ["B"]},
        {"layer_name": ["right", "piece", "ink"], "frame_index": 1, "x": 1, "y": 1, "rows": ["G"]},
    ], palette={"R": "#ff0000", "G": "#00ff00", "B": "#0000ff"}))
    run(animation.set_layer_visibility(filename=source, layer_name=["top", "hidden"], visible=False))
    run(slices.create_slice(filename=source, name="margin", x=0, y=0, width=4, height=3))
    top, preview, left, right, composite = [
        tmp_path / f"{name}.gif" for name in ("top", "preview", "left", "right", "composite")
    ]
    inputs = {"filename": source, "targets": [
        {"group_path": ["top"], "output_filename": str(top), "preview": {"output_filename": str(preview)}},
        {"group_path": ["left", "piece"], "slice_name": "margin", "output_filename": str(left)},
        {"group_path": ["right", "piece"], "output_filename": str(right)},
        {"slice_name": "margin", "output_filename": str(composite)},
    ]}
    original = digest(source)
    with connected_server() as (send, receive):
        for query in ("export gif slice", "按切片导出 GIF", "按图层组导出 GIF"):
            discovery = call(send, receive, "search_tools", {"query": query, "limit": 1})
            assert discovery["structuredContent"]["data"]["tools"][0]["name"] == "export_animation_gifs"
        result = call(send, receive, "call_tool", {"name": "export_animation_gifs", "arguments": inputs})
        assert not result.get("isError"), result
        data = result["structuredContent"]["data"]
        assert data["files"] == [str(path) for path in (top, preview, left, right, composite)]
        assert data["targets"][0]["preview_filename"] == str(preview)
        original_info, preview_info, *_ = data["gif_artifacts"]
        assert original_info["durations_ms"] == preview_info["durations_ms"] == [100, 80, 80]
        assert original_info["loop"] == preview_info["loop"] == 0
        with Image.open(top) as gif, Image.open(preview) as zoom:
            assert gif.size == (3, 1)
            assert zoom.size == (12, 4)
            frames = [frame.convert("RGBA") for frame in ImageSequence.Iterator(gif)]
            assert [frame.getbbox() for frame in frames] == [(0, 0, 1, 1), None, (2, 0, 3, 1)]
            for frame, enlarged in zip(frames, ImageSequence.Iterator(zoom), strict=True):
                assert enlarged.convert("RGBA").tobytes() == frame.resize(zoom.size, Image.Resampling.NEAREST).tobytes()
        contact = call(send, receive, "review_contact_sheet", {"filenames": [str(preview)], "frame_index": 3, "scale": 2})
        assert not contact.get("isError"), contact
        assert contact["structuredContent"]["data"]["entries"][0]["frame"] == 3
        [panel] = [base64.b64decode(item["data"]) for item in contact["content"] if item["type"] == "image"]
        with Image.open(BytesIO(panel)) as sheet:
            assert sheet.getpixel((36, 25)) == (255, 0, 0, 255)
            assert sheet.getpixel((20, 25))[3] == 0
        missing_frame = call(send, receive, "review_contact_sheet", {"filenames": [str(preview)], "frame_index": 4})
        assert missing_frame["isError"] and "out of range" in missing_frame["content"][0]["text"]
        collision = call(send, receive, "call_tool", {"name": "export_animation_gifs", "arguments": {
            "filename": source, "targets": [inputs["targets"][0] | {"preview": {"output_filename": str(top)}}],
        }})
        assert collision["isError"] and "distinct paths" in collision["content"][0]["text"]
        for path, size, point, color in [
            (left, (4, 3), (1, 1), (0, 0, 255, 255)),
            (right, (1, 1), (0, 0), (0, 255, 0, 255)),
            (composite, (4, 3), (1, 1), (0, 255, 0, 255)),
        ]:
            with Image.open(path) as gif:
                assert gif.size == size
                assert gif.convert("RGBA").getpixel(point) == color
        before_failure = digest(top)
        rejected = call(send, receive, "call_tool", {"name": "export_animation_gifs", "arguments": {
            "filename": source, "targets": [inputs["targets"][0], {"group_path": ["empty"], "output_filename": str(left)}],
        }})
        assert rejected["isError"] and "No visible pixels" in rejected["content"][0]["text"]
        assert digest(top) == before_failure
        assert digest(source) == original
